"""Local ACE Music V1 Flash adapter. No model downloads or shell commands from a request."""
from contextlib import contextmanager, suppress
from http.client import HTTPConnection, HTTPException
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import time
import wave

from desk import check


_PORT = 23765
_SETUP = ("Set up ACE Music V1 Flash on this PC. Start its local service on port 23765 "
          "or set RELAY_ACE_MUSIC_EXE to the installed acemusic.exe and restart Relay.")
_SERVER = "Check the local ACE Music service and select Flash. No other service can handle this request."
_FAILED = "ACE Music could not finish. Check the local model, free GPU memory and try again."
_AUDIO = "ACE Music returned missing, silent or damaged audio. Check the song in ACE Music."
_STOP = "Stopped working on the music."
_RATE = 48000
_probe = (0, False)
_idle_child = None


def _executable():
    configured = os.environ.get("RELAY_ACE_MUSIC_EXE")
    if configured:
        path = Path(configured)
    else:
        path = Path(os.environ.get("LOCALAPPDATA", "")) / "RelayDevelopment" / "ACE-Music" / "acemusic.exe"
    if (path.is_absolute() and path.name.lower() == "acemusic.exe"
            and not str(path).startswith("\\") and path.is_file()):
        return path
    return None


def _call(path, body=None, *, timeout=5, wav_limit=None):
    """Direct IPv4 loopback only. Never follow redirects or include upstream errors in a job."""
    conn = HTTPConnection("127.0.0.1", _PORT, timeout=timeout)
    try:
        payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        conn.request("GET" if payload is None else "POST", "/api/"+path, payload,
                     {"Content-Type": "application/json"})
        with conn.getresponse() as reply:
            check(reply.status in (200, 201, 202), _FAILED)
            limit = wav_limit or 512*1024
            check(reply.length is None or reply.length <= limit, _AUDIO if wav_limit else _SERVER)
            raw = reply.read(limit+1)
            check(len(raw) <= limit and not reply.length, _AUDIO if wav_limit else _SERVER)
            if wav_limit:
                return raw
            try:
                obj = json.loads(raw)
            except (ValueError, RecursionError):
                raise ValueError(_SERVER) from None
            check(isinstance(obj, dict), _SERVER)
            return obj
    finally:
        conn.close()


def _identity(timeout=.25):
    try:
        check(_call("identity", timeout=timeout).get("service") == "acemusic", _SERVER)
        return True
    except (ConnectionRefusedError, TimeoutError):
        return False


def available():
    """A setup hint for Home. Never start a model during polling."""
    global _probe
    if os.getenv("RELAY_OFFLINE") == "1":
        return False
    try:
        if _executable():
            return True
        now = time.monotonic()
        if now >= _probe[0]:
            _probe = (now+15, False)
            _probe = (now+15, _identity(.08))
        return _probe[1]
    except (ValueError, OSError, HTTPException):
        return False


def _flash():
    config = _call("service/config")
    check(config.get("model") == "flash" and not config.get("audiocpp")
          and not config.get("upstream-port"), _SERVER)


def preflight():
    check(os.getenv("RELAY_OFFLINE") != "1", _SETUP)
    try:
        if _identity():
            _flash()
        else:
            check(_executable(), _SETUP)
    except (OSError, HTTPException):
        raise ValueError(_SETUP) from None


def _guard(stopped):
    check(not stopped() and os.getenv("RELAY_OFFLINE") != "1", _STOP)


def _environment():
    env = dict(os.environ, UV_OFFLINE="1", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
               HF_HUB_DISABLE_TELEMETRY="1")
    env.pop("ACEMUSIC_HOST", None)
    return env


def _shortage(report, plan):
    """Use only numeric fields from ACE. The startup share is a floor, not a peak estimate."""
    hardware, settings = report["hardware"], report[plan]
    gpus = hardware["gpus"]
    if (hardware.get("simulated") is not False or not isinstance(gpus, list) or len(gpus) != 1
            or gpus[0]["vendor"] != "nvidia"):
        return None
    if plan == "recommended" and (settings["runtime"] != "vllm" or settings["supported"] is not True):
        return None
    total, free = gpus[0]["total_bytes"], gpus[0]["free_bytes"]
    share = settings["gpu_memory_utilization"]
    if (type(total) is not int or type(free) is not int or not 0 <= free <= total < 2**64
            or type(share) not in (int, float) or not 0 < share <= 1 or free >= total*share):
        return None
    required, available = total*share/2**30, free/2**30
    return (f"ACE Music needs {required:.2f} GiB of free GPU memory to start. "
            f"Only {available:.2f} GiB is free. Wait for other GPU work to finish, close an unused "
            "GPU app or free memory in LM Studio, then retry.")


def _memory_warning(cli, env):
    """A missing probe or custom configuration must not block the normal launch."""
    if env.get("ACEMUSIC_AUTO_CONFIG") == "0" or "CUDA_VISIBLE_DEVICES" in env:
        return None
    try:
        # Match ACE 0.4's config_dir. The hardware command reports defaults even in manual mode.
        home = env.get("HOME") or env.get("USERPROFILE")
        config = Path(env["XDG_CONFIG_HOME"]) if "XDG_CONFIG_HOME" in env else Path(home)/".config"
        if not config.is_absolute() or str(config).startswith("\\"):
            return None
        settings = config/"acemusic"/"settings.json"
        if settings.exists():
            with settings.open("rb") as stream:
                saved = json.loads(stream.read(64*1024))
            if saved.get("launch", {}).get("mode", "auto") != "auto":
                return None
        result = subprocess.run([str(cli), "hardware", "--json"], cwd=cli.parent, env=env, timeout=2,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return _shortage(json.loads(result.stdout), "recommended")
    except (OSError, subprocess.SubprocessError, AttributeError, KeyError, TypeError, ValueError, RecursionError):
        return None


def _needs_launch(cli, env, stopped, stage):
    """Give idle video models time to release memory. A service that starts meanwhile wins."""
    for attempt in range(3):
        _guard(stopped)
        warning = _memory_warning(cli, env)
        _guard(stopped)
        if _identity():
            return False
        if not warning:
            return True
        if attempt == 2:
            raise ValueError(warning)
        if not attempt:
            stage("Waiting for free GPU memory for ACE Music")
        for _ in range(4):
            _guard(stopped)
            time.sleep(.5)


def _launch(cli, env):
    # The foreground process owns its worker tree. Avoid auto-installation on a job.
    library = Path(os.environ.get("LOCALAPPDATA", "")) / "RelayDevelopment" / "ACE-Music" / "library"
    check(library.is_absolute() and not str(library).startswith("\\"), _SETUP)
    return subprocess.Popen([str(cli), "serve", "--port", str(_PORT), "--model", "flash", "--staged",
                             "--out", str(library)],
                            cwd=cli.parent, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _release(child, sid):
    """Only a service launched for this job may be stopped. Leave user-started ACE alone."""
    if child.poll() is not None:
        return
    with suppress(ValueError, OSError, HTTPException):
        if _identity() and child.poll() is None:
            info = _call("info")
            if (info.get("queued") or (info.get("busy") and
                    (not sid or info.get("running") != [sid]))):
                return
            if child.poll() is None:
                _call("shutdown", {})
    try:
        child.wait(timeout=15)
    except subprocess.TimeoutExpired:
        child.terminate()
        child.wait(timeout=10)


@contextmanager
def _service(stopped, stage, *, owned=False):
    global _idle_child
    _guard(stopped)
    child = None
    session = {}
    try:
        if not _identity():
            cli = _executable()
            check(cli, _SETUP)
            env = _environment()
            stage("Checking GPU memory for ACE Music")
            if _needs_launch(cli, env, stopped, stage):
                stage("Loading ACE Music V1 Flash")
                _guard(stopped)
                child = _launch(cli, env)
        deadline = time.monotonic()+900
        while True:
            _guard(stopped)
            check(time.monotonic() < deadline, _FAILED)
            if child:
                check(child.poll() is None, _SETUP)
            if _identity():
                check(not owned or child is not None,
                      "ACE Music is already running outside this production.")
                _flash()
                info = _call("info", timeout=15)
                if info.get("readiness") == "ready":
                    check(not info.get("busy") and not info.get("queued"),
                          "ACE Music is busy. Wait for it to finish and try again.")
                    break
                if child and info.get("readiness") == "failed":
                    # The GPU can fill between our probe and ACE's own startup snapshot.
                    warning = None
                    with suppress(OSError, HTTPException, ValueError, TypeError, KeyError, AttributeError):
                        warning = _shortage(_call("launch"), "applied")
                    raise ValueError(warning or _FAILED)
                check(info.get("readiness") == "warming", _FAILED)
            time.sleep(.5)
        yield session
    finally:
        if child:
            try:
                _release(child, session.get("id"))
            finally:
                _idle_child = child if child.poll() is None else None


def worker_status():
    """Read readiness and work state from an identified loopback service."""
    if os.getenv("RELAY_OFFLINE") == "1":
        return {"state": "unavailable"}
    try:
        if not _identity():
            return {"state": "stopped_or_unreachable"}
        info = _call("info", timeout=.6)
        readiness = info.get("readiness")
        state = ("busy" if info.get("busy") or info.get("queued") else
                 "idle" if readiness == "ready" else "unavailable")
        return {"state": state, "retained_relay_worker": bool(_idle_child and _idle_child.poll() is None)}
    except (OSError, HTTPException, ValueError, AttributeError):
        return {"state": "unavailable"}


def release_idle_owned():
    """Release a retained Relay child only. Caller holds an idle GPU reservation."""
    global _idle_child
    child = _idle_child
    if not child or child.poll() is not None:
        _idle_child = None
        return False
    if worker_status()["state"] != "idle":
        return False
    try:
        _release(child, None)
    except (OSError, subprocess.SubprocessError):
        return False
    if child.poll() is None:
        return False
    _idle_child = None
    return True


def _wav(raw, seconds):
    """Flash 0.4 exports PCM24. Keep the high 16 bits and return a metadata-free stereo WAV."""
    check(len(raw) >= 44 and int.from_bytes(raw[4:8], "little") == len(raw)-8, _AUDIO)
    try:
        with wave.open(BytesIO(raw), "rb") as song:
            width, count = song.getsampwidth(), song.getnframes()
            check(song.getnchannels() == 2 and song.getframerate() == _RATE and width in (2, 3)
                  and _RATE <= count <= (seconds+1)*_RATE, _AUDIO)
            pcm = song.readframes(count)
            check(len(pcm) == count*2*width, _AUDIO)
    except (wave.Error, EOFError, OSError):
        raise ValueError(_AUDIO) from None
    frames = min(count, seconds*_RATE)
    if width == 3:
        data = bytearray(frames*4)
        data[0::2] = pcm[1:frames*6:3]
        data[1::2] = pcm[2:frames*6:3]
    else:
        data = pcm[:frames*4]
    check(data.count(0) != len(data), _AUDIO)
    output = BytesIO()
    with wave.open(output, "wb") as result:
        result.setparams((2, 2, _RATE, frames, "NONE", ""))
        result.writeframes(data)
    return output.getvalue()


def released():
    """A reused ACE service can keep its model resident after the song ends."""
    try:
        _call("identity", timeout=4)
    except ConnectionRefusedError:
        return True
    except (OSError, HTTPException, ValueError):
        return False
    return False


def generate(caption, seconds, lyrics, stopped, stage, *, seed=None, owned=False):
    """Submit once, poll a validated song ID, return only a complete, bounded WAV."""
    check(isinstance(caption, str) and 0 < len(caption.strip()) <= 2000
          and isinstance(lyrics, str) and len(lyrics) <= 6000
          and type(seconds) is int and 5 <= seconds <= 600
          and (seed is None or type(seed) is int and 0 <= seed < 2**31),
          "Check the ACE Music description, lyrics and duration.")
    options = dict(caption=caption, duration=seconds, max_duration=seconds, lyrics=lyrics)
    if seed is not None:
        options["seed"] = seed
    try:
        with _service(stopped, stage, **({"owned": True} if owned else {})) as session:
            stage(f"Creating {seconds} seconds of music with ACE Music")
            _guard(stopped)
            song = _call("sessions", options, timeout=15)
            sid = song.get("id")
            check(isinstance(sid, str) and re.fullmatch("[0-9a-f]{32}", sid), _SERVER)
            session["id"] = sid
            path = "sessions/"+sid
            deadline = time.monotonic()+max(600, seconds*5)
            try:
                while song.get("status") != "complete":
                    _guard(stopped)
                    check(song.get("status") in ("queued", "running") and time.monotonic() < deadline, _FAILED)
                    time.sleep(.75)
                    song = _call(path)
                    check(song.get("id") == sid, _SERVER)
                _guard(stopped)
                stage("Checking the ACE Music recording")
                raw = _call(path+"/wav", timeout=60, wav_limit=(seconds+1)*_RATE*6+65536)
                _guard(stopped)
                return _wav(raw, seconds)
            finally:
                if song.get("status") in ("queued", "running"):
                    with suppress(OSError, HTTPException, ValueError):
                        _call(path+"/stop", {})
    except (OSError, HTTPException, subprocess.SubprocessError):
        raise ValueError(_FAILED) from None
