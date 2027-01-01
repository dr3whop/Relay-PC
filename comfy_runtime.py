"""Start a local stock-only ComfyUI worker and compile one automatic request."""
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
from io import BytesIO
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
from threading import Lock
import time

from PIL import Image, ImageOps

import comfy_auto
import comfy_assets
from desk import check
from gpu_queue import Cancelled, has_vram_headroom
from model import ORA, Studio
import projects
from vision_images import IMAGE_TYPES, validate_image


OPTIONS = {"auto-image":"image","auto-video":"video","auto-animate":"animate","auto-movie":"movie"}
_PROBE_SECONDS = 5  # A refused loopback connection on Windows can take just over two seconds.
_START_SECONDS = 150
_STARTING = Lock()
_CHILDREN = {}
_DISCONNECTED = "Lost the connection to local ComfyUI before submission. Check its server and try again."
_OCCUPIED = ("The automatic port is not serving Relay's local, offline ComfyUI worker. "
             "Check the port and server settings. No render was submitted.")


def port():
    value = os.environ.get("RELAY_COMFY_AUTO_PORT","8197")
    check(re.fullmatch("[0-9]{1,5}",value) and 1<=int(value)<=65535,"Check the automatic ComfyUI port.")
    return int(value)


def external_port():
    value = os.getenv("RELAY_COMFY_PORT", "8188")
    check(re.fullmatch("[0-9]{1,5}", value) and 1 <= int(value) <= 65535, "Check the local ComfyUI port.")
    return int(value)


def home():
    base = Path(os.environ.get("LOCALAPPDATA",""))
    check(base.is_absolute(),"Start Relay from your Windows account.")
    return base/"RelayDevelopment"


def configured_root():
    configured = os.getenv("RELAY_COMFY_ROOT")
    location = home()/"comfy-root.txt"
    if not configured and location.is_file() and location.stat().st_size<2048:
        configured = location.read_text(encoding="utf-8-sig").strip()
    return Path(configured or "")


def root():
    path = configured_root()
    check(path.is_absolute() and path.drive and not str(path).startswith("\\\\")
          and (path/"main.py").is_file() and (path/"models").is_dir(),
          "Set the local ComfyUI installation folder in RELAY_COMFY_ROOT.")
    return path.resolve(strict=True)


def request(path,*,body=None,mime="application/json",timeout=8):
    check(os.getenv("RELAY_OFFLINE")!="1","ComfyUI is unavailable in offline mode.")
    conn = HTTPConnection("127.0.0.1",port(),timeout=timeout)
    try:
        return _exchange(conn,path,body,mime)
    finally:
        conn.close()


def _exchange(conn,path,body=None,mime="application/json"):
    conn.request("POST" if body is not None else "GET",path,body,{"Content-Type":mime})
    with conn.getresponse() as r:
        check(r.status==200,"ComfyUI could not handle the request. Check its local server.")
        raw = r.read(16_000_001)
        check(len(raw)<=16_000_000,"ComfyUI returned too much metadata.")
        if path=="/free" and body is not None and not raw:
            return {}
        try:
            value = json.loads(raw)
        except (ValueError,RecursionError):
            raise ValueError("Invalid response from local ComfyUI. Check the automatic port.") from None
        check(type(value) is dict,"ComfyUI did not return a valid response.")
        return value


def _worker_args(stats):
    system = stats.get("system")
    check(isinstance(system,dict) and isinstance(system.get("comfyui_version"),str),_OCCUPIED)
    args = system.get("argv")
    check(isinstance(args,list) and all(isinstance(a,str) for a in args),_OCCUPIED)
    check({"--offline","--disable-all-custom-nodes","--disable-metadata"}.issubset(args)
          and not any(a.startswith("--whitelist-custom-nodes") for a in args),_OCCUPIED)
    listeners = [a.partition("=")[2] if "=" in a else args[i+1] if i+1<len(args) else ""
                 for i,a in enumerate(args) if a=="--listen" or a.startswith("--listen=")]
    check(listeners==["127.0.0.1"],_OCCUPIED)
    return args


def _probe(timeout):
    # Reject accidental port collisions before uploading a starting frame. This
    # checks ComfyUI's reported configuration, not the process's identity.
    _worker_args(request("/system_stats",timeout=timeout))


def _runtime_args(number, *, create):
    folder = home()/"ComfyRuntime"
    check(not str(folder).startswith("\\\\"),"Choose a local ComfyUI workspace.")
    args = ["main.py","--listen","127.0.0.1","--port",str(number),
            "--disable-auto-launch","--disable-all-custom-nodes","--offline","--disable-metadata","--lowvram"]
    for d in ("user","input","output","temp"):
        path = folder/d
        if create:
            path.mkdir(exist_ok=True,parents=True)
        check(path.is_dir() and path.resolve()==path,"Choose a local ComfyUI workspace without links.")
        args.extend(["--"+d+"-directory",str(path)])
    return args


def release_idle():
    """Request asynchronous cache release only from Relay's idle, dedicated worker."""
    if os.getenv("RELAY_OFFLINE")=="1" or not _STARTING.acquire(blocking=False):
        return False
    try:
        number = port()
        expected = _runtime_args(number,create=False)
        conn = HTTPConnection("127.0.0.1",number,timeout=.6)
        try:
            # A replacement server on the same port must never receive the POST.
            conn.connect()
            conn.auto_open = 0
            if _worker_args(_exchange(conn,"/system_stats"))!=expected:
                return False
            queue = _exchange(conn,"/prompt").get("exec_info")
            remaining = queue.get("queue_remaining") if isinstance(queue,dict) else None
            if type(remaining) is not int or remaining!=0 or os.getenv("RELAY_OFFLINE")=="1":
                return False
            return _exchange(conn,"/free",b'{"unload_models":true,"free_memory":true}')=={}
        finally:
            conn.close()
    except (OSError,HTTPException,ValueError,RuntimeError):
        return False
    finally:
        _STARTING.release()


def stock_endpoint_status():
    """Read only the stock endpoint for Settings, without starting a worker."""
    try:
        root()
    except (OSError, ValueError):
        return None, "setup"
    try:
        number = port()
    except ValueError:
        return None, "invalid_port"
    try:
        _worker_args(request("/system_stats", timeout=1))
    except ConnectionRefusedError:
        return number, "refused"
    except TimeoutError:
        return number, "timeout"
    except ValueError:
        return number, "unexpected"
    except (OSError, HTTPException):
        return number, "unconfirmed"
    return number, "responded"


def worker_status():
    """Read the loopback worker identity and queue depth without starting it."""
    if os.getenv("RELAY_OFFLINE") == "1":
        return {"state": "unavailable"}
    number = port()
    conn = HTTPConnection("127.0.0.1", number, timeout=.6)
    try:
        _worker_args(_exchange(conn, "/system_stats"))
        queue = _exchange(conn, "/prompt")["exec_info"]["queue_remaining"]
        check(type(queue) is int and queue >= 0, "Invalid ComfyUI queue depth.")
        return {"state": "busy" if queue else "idle", "queued_or_running": queue}
    except ConnectionRefusedError:
        return {"state": "stopped"}
    except (OSError, HTTPException, ValueError, TypeError, KeyError):
        return {"state": "unavailable"}
    finally:
        conn.close()


def release_render(number):
    """Confirm that a completed ComfyUI job has released its CUDA allocations."""
    if os.getenv("RELAY_OFFLINE")=="1":
        return False
    conn = HTTPConnection("127.0.0.1",number,timeout=_PROBE_SECONDS)
    try:
        try:
            conn.connect()
        except ConnectionRefusedError:
            child = _CHILDREN.get(number)
            return number==port() and (child is None or child.poll() is not None)
        conn.auto_open = 0
        stats = _exchange(conn,"/system_stats")
        system = stats.get("system")
        if not isinstance(system,dict) or not isinstance(system.get("comfyui_version"),str):
            return False
        owned = None
        if number==port():
            args = _worker_args(stats)
            child = _CHILDREN.get(number)
            if child is not None and child.poll() is None and args == _runtime_args(number, create=False):
                owned = child
        def idle():
            queue = _exchange(conn,"/prompt").get("exec_info")
            return isinstance(queue,dict) and type(queue.get("queue_remaining")) is int and queue["queue_remaining"]==0

        if not idle():
            return False
        _exchange(conn,"/free",b'{"unload_models":true,"free_memory":true}')
        deadline = time.monotonic()+5
        while True:
            devices = _exchange(conn,"/system_stats").get("devices")
            if isinstance(devices,list) and devices and all(
                isinstance(d,dict) and (d.get("type")=="cpu" or d.get("type")=="cuda"
                and type(d.get("torch_vram_total")) is int
                and type(d.get("torch_vram_free")) is int
                and d["torch_vram_total"]==d["torch_vram_free"]>=0) for d in devices
            ):
                return idle()
            if time.monotonic()>=deadline:
                break
            time.sleep(.15)
        # Some backends retain live CUDA allocations after unloading models.
        # Close only the dedicated worker we started, and still require a
        # refused connection before restoring the language model.
        if owned is not None:
            with _STARTING:
                if _CHILDREN.get(number) is not owned or owned.poll() is not None or not idle():
                    return False
                owned.terminate()
                owned.wait(timeout=_PROBE_SECONDS)
                for attempt in range(2):
                    try:
                        _probe(_PROBE_SECONDS)
                        return False  # A successful response may be a replacement worker.
                    except ConnectionRefusedError:
                        return True
                    except (ConnectionResetError, TimeoutError):
                        if attempt == 0:
                            # Windows can reset a late connection during socket teardown.
                            # Wait once for an explicit refusal before restoring VRAM.
                            time.sleep(.15)
        return False
    except (OSError, HTTPException, ValueError, subprocess.TimeoutExpired):
        return False
    finally:
        conn.close()


@contextmanager
def resume_model(studio, stage, *, lease=None):
    if isinstance(studio, Studio):
        report = stage or (lambda message: None)
        if studio.media_cleanup:
            deadline = time.monotonic()+90
            while True:
                try:
                    studio.media_cleanup(report)
                    break
                except MediaMemoryBusy:
                    if lease is None or time.monotonic()>=deadline:
                        raise
                    if lease.cancelled():
                        raise Cancelled()
                    report("Waiting for the media worker to release GPU memory")
                    time.sleep(.5)
        if studio.warm_releases and not may_keep_media_warm(studio):
            _release_warm(studio,report)
        if (studio.manage_ora and studio.primary_model == ORA and lease
                and lease.kind in ("chat", "agent", "vision", "document", "desktop", "movie")):
            from qwen_runtime import ensure_resident
            ensure_resident(studio, lease.cancelled, report)
    yield


class MediaMemoryBusy(ValueError):
    pass


def _release_warm(studio, stage):
    for kind, release in list(studio.warm_releases.items()):
        stage("Releasing an idle media worker")
        if not release():
            raise MediaMemoryBusy("Media GPU memory release is unverified. Check ComfyUI or ACE Music and retry.")
        del studio.warm_releases[kind]


def may_keep_media_warm(studio, extra_mib=0):
    limits = getattr(studio,"hardware_limits",None)
    return bool(limits and limits["warm"] and has_vram_headroom(limits["reserve"]+extra_mib))


@contextmanager
def media_vram(studio, cancelled, stage, *, release=None, required_mib=None, kind=None):
    """Make room for a media backend while its caller owns the GPU queue."""
    if not isinstance(studio,Studio):
        yield
        return
    if studio.media_cleanup:
        studio.media_cleanup(stage)
    attempted = {}
    release_pending = False

    def finish(report):
        nonlocal release_pending
        if release_pending:
            if not release():
                raise MediaMemoryBusy("Media GPU memory release is unverified. Check ComfyUI or ACE Music and retry.")
            release_pending = False
        if attempted:
            report("Restoring LM Studio model memory")
            current = studio.loaded_instances()
            for name, settings in list(attempted.items()):
                if name not in current:
                    studio.restore_instance(name, settings)
                del attempted[name]
        studio.media_cleanup = None

    try:
        if cancelled():
            raise Cancelled()
        check(studio.active is None, "Wait for the LM Studio request to finish before rendering.")
        if studio.warm_releases and required_mib is not None and not has_vram_headroom(required_mib):
            _release_warm(studio,stage)
        keep_loaded = required_mib is not None and has_vram_headroom(required_mib)
        loaded = {} if keep_loaded else studio.loaded_instances()
        check(all(name==settings["model"] for name, settings in loaded.items()),
              "Unload LM Studio models with custom instance names before rendering.")
        if loaded:
            stage("Freeing LM Studio model memory")
            for name, settings in loaded.items():
                if cancelled():
                    raise Cancelled()
                attempted[name] = settings
                studio.unload_instance(name)
            check(not studio.loaded_instances(), "LM Studio still has models loaded. No render was started.")
        if cancelled():
            raise Cancelled()
        release_pending = release is not None
        yield
        if release_pending and kind and keep_loaded and not cancelled() and may_keep_media_warm(studio):
            studio.warm_releases[kind] = release
            release_pending = False
            stage("Keeping the media worker warm")
    finally:
        if attempted or release_pending:
            studio.media_cleanup = finish
            try:
                finish(stage)
            except (OSError, HTTPException, ValueError, RecursionError):
                stage("LM Studio restoration pending GPU cleanup")


def interpreter(app):
    python = app/"venv"/"Scripts"/"python.exe"
    if not python.is_file():
        python = app/".venv"/"Scripts"/"python.exe"
    check(python.is_file() and os.name=="nt","Check the Windows ComfyUI environment.")
    return python


def _launch(guard,stage):
    app = root()
    python = interpreter(app)
    args = [str(python),"-E","-s","-B",*_runtime_args(port(),create=True)]
    stage("Starting local ComfyUI")
    guard()
    env = dict(os.environ,HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1")
    try:
        return subprocess.Popen(args,cwd=app,env=env,creationflags=subprocess.CREATE_NO_WINDOW,
                                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    except OSError:
        raise ValueError("Could not start local ComfyUI. Check its Windows Python environment.") from None


def ready(guard,stage):
    guard()
    check(os.getenv("RELAY_OFFLINE")!="1","ComfyUI is unavailable in offline mode.")
    number = port()
    deadline = time.monotonic()+_START_SECONDS
    # Keep the handle across a cancelled wait. A live process may still be
    # importing Torch for the next job, even though its port refuses connections.
    with _STARTING:
        guard()
        try:
            _probe(_PROBE_SECONDS)
            return
        except ConnectionRefusedError:
            child = _CHILDREN.get(number)
            if child is None or child.poll() is not None:
                try:
                    child = _CHILDREN[number] = _launch(guard,stage)
                except ValueError as error:
                    raise ValueError("ComfyUI is offline on your PC. Start it or check Settings → Connections. "
                                     + str(error)) from None
        except (OSError,HTTPException):
            # A timeout or reset can mean a busy listener. Retry only the
            # read-only probe, never start another server on an ambiguous port.
            guard()
            stage("Rechecking the local ComfyUI connection")
            try:
                _probe(_PROBE_SECONDS)
                return
            except (OSError,HTTPException):
                raise ValueError(_DISCONNECTED) from None
    while (remaining:=deadline-time.monotonic())>0:
        guard()
        check(child.poll() is None,"ComfyUI exited during startup. Check its environment and the automatic port.")
        try:
            _probe(min(_PROBE_SECONDS,remaining))
            return
        except (OSError,HTTPException):
            time.sleep(max(0,min(.6,deadline-time.monotonic())))
    raise ValueError("Local ComfyUI did not finish starting. No render was submitted.")


def restart_owned_idle(guard):
    """Restart only the known Relay child after querying its own idle queue."""
    number = port()
    with _STARTING:
        guard()
        child = _CHILDREN.get(number)
        check(child is not None and child.poll() is None, "No Relay-owned media worker is running.")
        conn = HTTPConnection("127.0.0.1", number, timeout=_PROBE_SECONDS)
        try:
            conn.connect()
            conn.auto_open = 0
            stats = _exchange(conn, "/system_stats")
            check(_worker_args(stats) == _runtime_args(number, create=False),
                  "The listener does not match Relay's automatic worker.")
            queue = _exchange(conn, "/prompt").get("exec_info", {})
            check(type(queue.get("queue_remaining")) is int and queue["queue_remaining"] == 0,
                  "Finish the media queue before restarting the worker.")
            guard()
            check(child.poll() is None, "The media worker already stopped.")
            child.terminate()
            child.wait(timeout=_PROBE_SECONDS)
        finally:
            conn.close()
        try:
            _probe(_PROBE_SECONDS)
        except ConnectionRefusedError:
            pass
        except (ConnectionResetError, TimeoutError):
            time.sleep(.15)
            try:
                _probe(_PROBE_SECONDS)
            except ConnectionRefusedError:
                pass
            else:
                raise ValueError("Another media listener appeared. Check Connections.")
        else:
            raise ValueError("Another media listener appeared. Check Connections.")
        launched = _CHILDREN[number] = _launch(guard, lambda *_: None)
    ready(guard, lambda *_: None)
    check(launched.poll() is None and _worker_args(request("/system_stats", timeout=_PROBE_SECONDS)) == _runtime_args(number, create=False),
          "Could not verify the restarted media worker.")

def _metadata(path,**options):
    try:
        return request(path,**options)
    except (OSError,HTTPException):
        # The outer workspace wrapper would otherwise report a drive error.
        raise ValueError(_DISCONNECTED) from None


def _source(raw,ext):
    validate_image(raw,ext)
    data = BytesIO()
    with Image.open(BytesIO(raw)) as im:
        image = ImageOps.exif_transpose(im).convert("RGB")
        image.thumbnail((1536,1536))
        image.save(data,format="PNG")
    name = "Relay_"+secrets.token_hex(16)+".png"
    boundary = secrets.token_hex(32)
    prefix = (f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\n'
              'Content-Type: image/png\r\n\r\n').encode()
    body = prefix+data.getvalue()+f"\r\n--{boundary}--\r\n".encode()
    result = _metadata("/upload/image",body=body,mime="multipart/form-data; boundary="+boundary)
    check(result.get("name")==name and result.get("type")=="input" and not result.get("subfolder"),
          "ComfyUI did not confirm the selected starting frame.")
    return name


def prepare(core,job,guard,stage,cancelled):
    kind = OPTIONS[job["option"]]
    seconds = comfy_auto.validate_video_seconds(kind,job["context"].get("videoSeconds"))
    settings=job["context"].get("creativeRender")
    if settings is not None:
        from creative_presets import VERSION, compile_graph, recheck_stock_inventory

        check(settings.get("version")==VERSION,"This Studio preset changed. Review and start a new render.")
        guard()
        recheck_stock_inventory(settings)
    ready(guard,stage)
    guard()
    stage("Matching installed models and built-in ComfyUI nodes")
    source = None
    if job["files"]:
        name, = job["files"]
        raw = projects.read(core,name,job.get("project",projects.OWNER))
        check(kind=="animate" and sha256(raw).hexdigest()==job["context"].get("initialFrame"),
              "The starting image changed. Choose the image again.")
        ext = Path(name).suffix.lower()
        check(ext in IMAGE_TYPES,"Choose an image as the starting frame.")
        guard()
        source = _source(raw,ext)
    if settings is not None:
        stage("Compiling the reviewed stock preset")
        info=_metadata("/object_info",timeout=20)
        guard()
        recheck_stock_inventory(settings)
        seed=settings["seed"] if settings["seed"] is not None else secrets.randbits(53)
        graph=compile_graph(info,dict(settings,seed=seed),source)
        guard()
        return graph,seed
    return _compile(kind,job["prompt"],source,seconds,guard,stage,cancelled,job["context"].get("movieQuality"),
                    **({"install_missing":False} if job.get("origin")=="paired" else {}))


def prepare_still(core,prompt,guard,stage,stopped,*,quality=None):
    """Prepare one landscape Wan reference. Only the movie worker can request this kind."""
    ready(guard,stage)
    return _compile("keyframe",prompt,None,None,guard,stage,stopped,"wan" if quality else None)


def prepare_motion(core,prompt,png_bytes,guard,stage,stopped,*,quality=None):
    """Animate the movie worker's verified frame without adding it to Relay Files."""
    check(isinstance(png_bytes,bytes),"The movie starting frame must be a PNG.")
    ready(guard,stage)
    guard()
    source = _source(png_bytes,".png")
    limits = getattr(getattr(core,"studio",None),"hardware_limits",None)
    return _compile("animate",prompt,source,5,guard,stage,stopped,quality,
                    compact=bool(limits and limits["tier"]=="compact"))


def default_movie_quality(hardware=None):
    """Prefer the complete local LTX pair without starting ComfyUI or downloading anything."""
    import ltx_auto
    if hardware and hardware["tier"]=="compact":
        return ""
    try:
        models = root()/"models"
        for folder, name, size in ltx_auto.DEFAULT_FILES:
            path = models/folder/name
            if not path.is_file() or path.stat().st_size != size:
                return ""
    except (OSError, ValueError, RuntimeError):
        return ""
    return "ltx"


def require_ltx(info):
    import ltx_auto
    check(ltx_auto.CHECKPOINT in comfy_auto._choices(info,"CheckpointLoaderSimple","ckpt_name")
          and ltx_auto.ENCODER in comfy_auto._choices(info,"LTXAVTextEncoderLoader","text_encoder"),
          "Install the LTX-2.3 distilled FP8 checkpoint and Gemma encoder in ComfyUI. See the movie setup guide.")


def _compile(kind,prompt,source,seconds,guard,stage,cancelled,quality=None,*,compact=False,install_missing=True):
    seed = secrets.randbits(53)
    for attempt in range(2):
        guard()
        info = _metadata("/object_info",timeout=20)
        try:
            if quality=="ltx":
                import ltx_auto
                check(kind=="animate" and source and seconds==5, "LTX requires a five-second image-guided shot.")
                graph = ltx_auto.build(info,prompt,seed,source,**({"compact":True} if compact else {}))
            else:
                graph = comfy_auto.build(info,kind,prompt,seed,source,video_seconds=seconds,
                                         **({"cinema":quality} if quality else {}))
            guard()
            return graph,seed
        except comfy_auto.MissingModels as exc:
            if not install_missing:
                raise ValueError("Install the required ComfyUI image models on your PC, then try again.") from None
            if attempt:
                raise
            guard()
            stage("Checking the official catalog for missing model files")
            comfy_assets.ensure(root(),exc.roles,stage,cancelled)
            stage("Rechecking ComfyUI after model setup")
