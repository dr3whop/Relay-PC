"""Owner-selected feature packs and private, isolated Windows provisioning."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

from desk import check

ROOT = Path(__file__).resolve().parent
PREF = "feature_packs"
WIZARD_DONE = "feature_pack_setup_done"
PACKS = {
    "maker": ("3D Printing & Maker", "About 150 MB", ("trimesh>=5.2.6,<6", "networkx>=3.5,<3.6", "shapely>=2.1,<3"),
              "Configure the Bambu printer in Connections for printer status or controls."),
    "voice": ("Voice & Document OCR", "About 1.2–2.5 GB",
              ("pywhispercpp>=1.5.1,<2", "faster-whisper==1.2.1", "rapidocr>=3,<4",
               "onnxruntime>=1.20,<2", "playwright==1.66.1"),
              "Pack setup can install Whisper and Chromium. Optional voice runtimes have separate setup."),
    "media": ("Media Studio", "About 40–75 GB with external models", ("av>=16,<20",),
              "Install ComfyUI and the LTX or Wan weights, and set up ACE Music separately."),
    "desktop": ("Desktop Vision & Smart-Home", "About 50 MB", (),
                "Configure Home Assistant and any approved MCP connection. For optional noca_win, follow the Desktop setup guide."),
}
MODEL_SHA = "bfdff4894dcb76bbf647d56263ea2a96645423f1669176f4844a1bf8e478ad30"
MODEL_URL = ("https://huggingface.co/ggerganov/whisper.cpp/resolve/"
             "fb5ed9369c26eaf08392504d8446da431e0fffb9/ggml-small.en-q5_1.bin")
MODEL_LIMIT = 220_000_000

MODES = {"desktop": "desktop", "launch": "desktop", "comfy": "media", "music": "media"}
ACTIONS = {
    "desktop_resume": "desktop", "live_game": "desktop", "desktop_access": "desktop",
    "desktop_windows": "desktop", "local_form": "desktop",
    "voice_settings": "voice",
}
MCP_EXPORTS = {"desktop_windows": "desktop", "print_inspect": "maker", "media_preview": "media"}


def lean_install():
    return (Path(sys.prefix) / "relay-core-only").is_file()


def enabled(core):
    value = getattr(core, "pref", lambda _: "")(PREF)
    if not isinstance(value, str) or not value:
        return frozenset() if lean_install() else frozenset(PACKS)
    try:
        selected = json.loads(value)
    except (ValueError, TypeError):
        return frozenset()
    return frozenset(pack for pack in PACKS if isinstance(selected, list) and pack in selected)


def require(core, pack):
    if pack:
        check(pack in enabled(core), f"Enable {PACKS[pack][0]} in Settings → Feature Packs.")


def pack_root():
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "RelayPC" / "FeaturePacks"


def environment(pack):
    version = f"py{sys.version_info.major}{sys.version_info.minor}"
    return pack_root() / pack / version


def provisioned_python(pack):
    from bootstrap import interpreter
    env = environment(pack)
    python = interpreter(env)
    return python if (env / "relay-complete").is_file() and python.is_file() else None


def activate(pack):
    if not provisioned_python(pack):
        return
    env = environment(pack)
    site = env / "Lib/site-packages" if os.name == "nt" else env / "lib" / (
        f"python{sys.version_info.major}.{sys.version_info.minor}") / "site-packages"
    if str(site) not in sys.path:
        sys.path.append(str(site))
    if pack == "voice":
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(env / "relay-browsers"))


def _verify_model(model):
    with model.open("rb") as existing:
        return hashlib.file_digest(existing, "sha256").hexdigest() == MODEL_SHA


def download_whisper(model):
    if model.is_file():
        if _verify_model(model):
            return
        raise ValueError("The existing Whisper file has a different checksum. Back it up and retry with that filename available.")
    model.parent.mkdir(parents=True, exist_ok=True)
    staged = None
    try:
        digest = hashlib.sha256()
        total = 0
        with tempfile.NamedTemporaryFile(dir=model.parent, suffix=".part", delete=False) as output:
            staged = Path(output.name)
            with build_opener(ProxyHandler({})).open(MODEL_URL, timeout=20) as response:
                while chunk := response.read(1024 * 1024):
                    total += len(chunk)
                    if total > MODEL_LIMIT:
                        raise ValueError("The Whisper download exceeded its expected size.")
                    output.write(chunk)
                    digest.update(chunk)
        if digest.hexdigest() != MODEL_SHA:
            raise ValueError("The Whisper download failed its SHA-256 check. Retry from Feature Packs.")
        try:
            os.link(staged, model)
        except FileExistsError:
            if not _verify_model(model):
                raise ValueError("Another file occupies the Whisper destination.")
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def _install(pack):
    from bootstrap import interpreter
    from speech import MODEL

    target = environment(pack)
    requirements = PACKS[pack][2]
    if requirements and not provisioned_python(pack):
        if target.exists():
            raise ValueError("A pack setup is already in progress or was interrupted. Close the other setup or rename its private pack folder before retrying.")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.mkdir()
        env = {key: value for key, value in os.environ.items()
               if not key.upper().startswith(("PIP_", "PLAYWRIGHT_", "PYTHON"))}
        env.update(PIP_CONFIG_FILE=os.devnull, PLAYWRIGHT_BROWSERS_PATH=str(target / "relay-browsers"))
        try:
            subprocess.run([sys.executable, "-I", "-m", "venv", str(target)], check=True,
                           capture_output=True, timeout=120, env=env)
            python = str(interpreter(target))
            subprocess.run([python, "-I", "-m", "pip", "install", "--disable-pip-version-check",
                            "--only-binary=:all:", *requirements], check=True, capture_output=True,
                           env=env, timeout=900)
            if pack == "voice":
                subprocess.run([python, "-I", "-m", "playwright", "install", "chromium"], check=True,
                               capture_output=True, env=env, timeout=900)
            (target / "relay-complete").touch()
        except (OSError, subprocess.SubprocessError):
            shutil.rmtree(target, ignore_errors=True)
            raise ValueError("The isolated setup failed. Check your internet access, available disk space and Python version, then retry.") from None
    if pack == "voice":
        try:
            download_whisper(MODEL)
        except (OSError, URLError):
            raise ValueError("The Whisper download could not finish. Check internet access and space in AI Model, then retry.") from None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_SERVICES = {
    "LM Studio": (1234, "/v1/models", "data", list, "Start the local server in LM Studio and load the Relay model."),
    "Ollama": (11434, "/api/tags", "models", list, "Start Ollama and pull a supported local model."),
    "ComfyUI": (8188, "/system_stats", "system", dict, "Start ComfyUI and check its Models folder."),
    "ACE Music": (23765, "/api/identity", "service", str, "Start the configured ACE Music worker from Media Studio."),
}


def probe_services(names=None):
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    rows = []
    for name, (port, path, key, shape, hint) in _SERVICES.items():
        if names is not None and name not in names:
            continue
        if name == "ComfyUI":
            from comfy_runtime import external_port

            try:
                port = external_port()
            except ValueError:
                rows.append(dict(name=name, port=None, ready=False, status="invalid_port",
                                 hint="Check the configured external ComfyUI port."))
                continue
        try:
            with opener.open(f"http://127.0.0.1:{port}{path}", timeout=1) as reply:
                payload = reply.read(512_001)
            data = json.loads(payload) if len(payload) <= 512_000 else None
            ready = isinstance(data, dict) and isinstance(data.get(key), shape)
            if ready and name == "ACE Music":
                ready = data[key] == "acemusic"
            if ready and name == "ComfyUI":
                ready = isinstance(data[key].get("comfyui_version"), str)
            if ready and name in ("LM Studio", "Ollama"):
                field = "id" if name == "LM Studio" else "name"
                ready = all(isinstance(item, dict) and isinstance(item.get(field), str) for item in data[key])
            status = "responded" if ready else "unexpected"
        except (HTTPError, ValueError, RecursionError):
            status = "unexpected"
        except OSError as error:
            cause = error.reason if isinstance(error, URLError) else error
            if isinstance(cause, ConnectionRefusedError):
                status = "refused"
            elif isinstance(cause, TimeoutError):
                status = "timeout"
            else:
                status = "unconfirmed"
        rows.append(dict(name=name, port=port, ready=status == "responded", status=status, hint=hint))
    return rows


def pack_readiness(core, selected):
    """Collect evidence without installing packages, starting services or running jobs."""
    from connections import _package_status, device_cards
    from speech import MODEL

    def packages(label, modules):
        missing, unknown = [], []
        for module in modules:
            found = _package_status(module, module)["installed"]
            if found is None:
                unknown.append(module)
            elif not found:
                missing.append(module)
        if missing:
            detail = "Missing from the active environment: " + ", ".join(missing)
        elif unknown:
            detail = "Detection inconclusive for " + ", ".join(unknown)
        else:
            detail = "Packages detected"
        return dict(label=label, detail=detail)

    cards = {row["id"]: row for row in device_cards(core)}
    saved = {"connected": "Last saved check passed", "offline": "Last saved check failed",
             "needs_setup": "Needs setup"}
    def device(provider, label):
        return dict(label=label, detail=saved.get(cards.get(provider, {}).get("status"), "No verified check"))

    windows = os.name == "nt"
    media = [packages("Media processing", ("av",))]
    if "media" in selected and not (core.offline or os.getenv("RELAY_OFFLINE") == "1"):
        from comfy_runtime import stock_endpoint_status

        external, ace = probe_services(("ComfyUI", "ACE Music"))
        port, stock = stock_endpoint_status()
        statuses = {
            "responded": "Compatible local API responded. Models and jobs were not tested.",
            "refused": "Connection refused.",
            "timeout": "The endpoint did not respond in time.",
            "unexpected": "The response did not confirm compatibility.",
            "unconfirmed": "The endpoint could not be verified.",
            "invalid_port": "Invalid port setting.",
            "setup": "Set a valid local ComfyUI installation folder.",
        }
        stock_detail = statuses[stock]
        if stock == "refused":
            stock_detail += " Relay can try to start the worker when a render is queued."
        for label, number, detail in (
            ("External ComfyUI workflow endpoint", external["port"], statuses[external["status"]]),
            ("Relay stock ComfyUI worker", port, stock_detail),
            ("ACE Music worker", ace["port"], statuses[ace["status"]]),
        ):
            port_label = f"{label} (port {number})" if number is not None else label
            media.append(dict(label=port_label, detail=detail))
    else:
        media.extend(dict(label=name, detail="Not checked") for name in
                     ("External ComfyUI workflow endpoint", "Relay stock ComfyUI worker", "ACE Music worker"))
    return {
        "maker": [packages("Local mesh tools", ("trimesh", "networkx", "shapely")), device("bambu", "Bambu printer")],
        "voice": [packages("Dictation packages", ("pywhispercpp",)),
                  dict(label="Whisper model file", detail="Detected" if MODEL.is_file() else "Missing"),
                  dict(label="Windows PDF OCR", detail="Windows detected. OCR language and worker not tested"
                       if windows else "Requires Windows"),
                  packages("Browser support", ("playwright",))],
        "media": media,
        "desktop": [dict(label="Desktop tools", detail="Windows detected. Desktop permissions not tested"
                         if windows else "Requires Windows"),
                    device("home-assistant", "Home Assistant")],
    }


class FeaturePacks:
    def __init__(self, core):
        self.core = core
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="relay-pack")
        self.jobs = {}
        for pack in enabled(core):
            activate(pack)

    def first_launch(self):
        return lean_install() and self.core.pref(WIZARD_DONE) != "1"

    def status(self):
        selected = enabled(self.core)
        readiness = pack_readiness(self.core, selected)
        rows = []
        for pack, (name, size, requirements, hint) in PACKS.items():
            job = self.jobs.get(pack)
            error = job.exception() if job and job.done() and not job.cancelled() else None
            rows.append(dict(id=pack, name=name, size=size, hint=hint, enabled=pack in selected,
                             readiness=readiness[pack],
                             installable=bool(requirements),
                             installed=bool(provisioned_python(pack)) and (
                                 pack != "voice" or (ROOT / "AI Model/ggml-small.en-q5_1.bin").is_file()),
                             busy=bool(job and not job.done()), error=str(error) if isinstance(error, ValueError)
                             else "Setup stopped. Retry from Feature Packs." if error else ""))
        return dict(packs=rows, firstLaunch=self.first_launch())

    def _set(self, pack, on):
        selected = enabled(self.core)
        self.core.persist(PREF, json.dumps(sorted(selected | {pack} if on else selected - {pack})))
        if on:
            activate(pack)

    def _install(self, pack):
        _install(pack)
        with self.core.lock:
            if not self.core.stopping.is_set():
                self._set(pack, True)

    def describe(self):
        rows = self.status()["packs"]
        return ["Feature Packs",
                *[f'**{row["name"]} · {"Enabled" if row["enabled"] else "Disabled"}**\n' +
                  "\n".join(f'- {item["label"]} · {item["detail"]}.' for item in row["readiness"])
                  for row in rows]]

    def close(self):
        self.worker.shutdown(wait=False, cancel_futures=True)

    def dispatch(self, session, pc, project, data):
        import projects

        check(pc and session and project == projects.OWNER and not self.core.offline,
              "Manage feature packs in Personal on the signed-in PC.")
        op = data.get("op", "status")
        if op == "probe":
            check(set(data) == {"op"}, "Choose Check local services.")
            return {"services": probe_services()}
        import project_spaces
        with self.core.lock:
            project_spaces.require_current(self.core, session, projects.OWNER, session.get("_version", 0))
            if op in ("status", "finish"):
                check(set(data) <= {"op"}, "Open Feature Packs.")
                if op == "finish":
                    self.core.persist(WIZARD_DONE, "1")
            else:
                pack = data.get("pack")
                check(set(data) == {"op", "pack"} and isinstance(pack, str) and pack in PACKS
                      and op in ("enable", "disable", "install"), "Choose an available feature pack.")
                job = self.jobs.get(pack)
                check(not job or job.done(), "Wait for this pack setup to finish.")
                if op == "install":
                    check(bool(PACKS[pack][2]), "Follow the external setup directions for this pack.")
                    check(not self.core.stopping.is_set(), "Relay is closing.")
                    self.jobs[pack] = self.worker.submit(self._install, pack)
                else:
                    self._set(pack, op == "enable")
        return self.status()
