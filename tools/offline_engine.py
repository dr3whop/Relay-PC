"""Private CPU-only llama.cpp instance for an already isolated Windows trial."""
from contextlib import contextmanager
import ctypes
import json
import os
from pathlib import Path
import secrets
import socket
import struct
import subprocess
import tempfile
import time

from model import Studio
from tools import offline_assets as assets


def _verified_files(kit, model_id):
    manifest = json.loads(assets._file(kit, "manifest.json").read_text("utf-8-sig"),
                          object_pairs_hook=assets._unique)
    inventory = assets.check_bundle(kit, _candidate=manifest)
    if not inventory.ready:
        raise ValueError("Engine inventory failed. " + inventory.report())
    roles = manifest["models"]
    vision = roles["vision"]
    if (inventory.models != {"chat":model_id, "vision":model_id}
            or roles["chat"]["weights"] != vision["weights"] or not assets._ID.fullmatch(model_id)):
        raise ValueError("The offline engine needs one matching Chat and Vision model.")
    files = {key:assets._file(kit, item["path"]) for key, item in manifest["assets"].items()
             if item.get("location", "kit") == "kit"}
    try:
        exe, weights, projector = files["runtime"], files[vision["weights"]], files[vision["projector"]]
    except KeyError:
        raise ValueError("Stage the native runtime, weights and projector inside the test kit.") from None
    if (exe.name.lower() != "llama-server.exe" or weights.suffix.lower() != ".gguf"
            or projector.suffix.lower() != ".gguf"):
        raise ValueError("Expected the staged llama.cpp server and both GGUF files.")
    dirs = {exe.parent, *(p.parent for p in files.values() if p.suffix.lower() == ".dll")}
    known = set(files.values())
    for directory in dirs:
        if ";" in str(directory) or any(p not in known for p in directory.iterdir()
                                         if p.suffix.lower() in (".dll", ".exe", ".node")):
            raise ValueError("Unexpected native file or unsafe runtime directory.")
    return exe, weights, projector, sorted(dirs)


def windows_listener(port):
    """Return the PID of the one loopback listener, or None while starting."""
    table = ctypes.WinDLL("iphlpapi").GetExtendedTcpTable
    size = ctypes.c_ulong()
    for _ in range(4):
        buf = ctypes.create_string_buffer(size.value) if size.value else None
        # AF_INET, TCP_TABLE_OWNER_PID_LISTENER. Each row is six DWORDs.
        status = table(buf, ctypes.byref(size), False, socket.AF_INET, 3, 0)
        if status == 122:  # ERROR_INSUFFICIENT_BUFFER
            continue
        if status != 0 or not buf:
            break
        owners = []
        for i in range(struct.unpack_from("<I", buf)[0]):
            _, address, local, _, _, pid = struct.unpack_from("<6I", buf, 4 + 24*i)
            if socket.ntohs(local & 65535) == port:
                if address != 0x0100007f or owners:
                    raise ValueError("The engine port has an unexpected listener.")
                owners.append(pid)
        return owners[0] if owners else None
    raise ValueError("Cannot verify local engine port ownership.")


def _exchange_file(operation, *args, **kwargs):
    """Tolerate a short Windows file lock only for disposable observer files."""
    for attempt in range(8):
        try:
            return operation(*args, **kwargs)
        except PermissionError:
            if attempt==7:
                raise
            time.sleep(.025*(attempt+1))


def _listener(port):
    # The isolated process cannot enumerate Windows TCP listeners. Ask the
    # controlling test to attest only the current engine's PID and port.
    if not os.getenv("RELAY_TEST_OWNER"):
        return windows_listener(port)
    challenge = secrets.token_hex(8)
    # Windows may hold a deleted path open briefly. Each observation gets
    # fresh names. The disposable job directory owns their lifetime.
    request = Path(f"owner-{challenge}.request")
    response = request.with_suffix(".answer")
    tmp = request.with_suffix(".tmp")
    _exchange_file(tmp.write_text,json.dumps([challenge,port]),encoding="ascii")
    _exchange_file(tmp.replace,request)
    for _ in range(200):
        if _exchange_file(response.exists):
            nonce,pid=json.loads(_exchange_file(response.read_text,"ascii"))
            if nonce==challenge:
                return pid
            raise ValueError("Mismatched listener observation.")
        time.sleep(0.025)
    raise TimeoutError("No response from the Windows listener observer.")


class _Engine(Studio):
    """Reuse Relay's streaming protocol with a separate private loopback transport."""
    def __init__(self, process, port, model_id, token):
        super().__init__()
        self.process, self.port, self.model_id = process, port, model_id
        self.offline, self.token = True, ""
        # The regular offline transport deliberately accepts only LM Studio on
        # port 1234. This adapter has its own route, PID and port restrictions.
        self._transport = Studio()
        self._transport.offline = False
        self._transport.port, self._transport.token = port, token

    def interrupt(self):
        self._transport.interrupt()

    def review_client(self):
        """Keep cancellation private to this request and retain the pinned listener."""
        return _Engine(self.process, self.port, self.model_id, self._transport.token)

    def http(self, route, payload=None, timeout=5, cancelled=None):
        if route == "/v1/chat/completions" and isinstance(payload, dict) and payload.get("model") == self.model_id:
            # The server already has --reasoning off.
            payload = {k:v for k,v in payload.items() if k != "reasoning_effort"}
        elif route != "/v1/models" or payload is not None:
            raise ValueError("Unsupported isolated engine request.")
        if (self.port != self._transport.port or self.process.poll() is not None
                or _listener(self.port) != self.process.pid):
            raise ValueError("The local engine no longer owns its port.")
        return self._transport.http(route, payload, timeout, cancelled)

    def offline_catalog(self):
        conn, res = self.http("/v1/models")
        try:
            entries = json.loads(res.read(1_000_000))["data"]
        finally:
            conn.close()
        if not isinstance(entries, list) or len(entries) != 1 or entries[0].get("id") != self.model_id:
            raise ValueError("The engine returned an unexpected model ID.")
        return [dict(key=self.model_id, type="llm", format="gguf", capabilities={"vision":True},
                     loaded_instances=[{"id":self.model_id, "config":{"context_length":8192}}])]


def _wait_for_model(studio):
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        if studio.process.poll() is not None:
            raise ValueError("The isolated engine stopped before startup completed.")
        owner = _listener(studio.port)
        if owner is not None:
            if owner != studio.process.pid:
                raise ValueError("A different process owns the engine port.")
            try:
                studio.offline_catalog()
                return
            except ValueError as error:
                if not str(error).startswith("LM Studio returned 503."):
                    raise
            except (ConnectionError, TimeoutError):
                pass
        time.sleep(0.25)
    raise TimeoutError("The isolated engine did not become ready.")


@contextmanager
def local_engine(kit, model_id):
    """Use only in the isolated test child after the offline bootstrap."""
    if os.name != "nt" or os.environ.get("RELAY_OFFLINE") != "1":
        raise ValueError("Use the verified Windows offline test environment.")
    exe, weights, projector, dirs = _verified_files(assets._local(kit), model_id)
    env = {k:os.environ[k] for k in ("SystemRoot", "WINDIR", "TEMP", "TMP") if k in os.environ}
    env.update(PATH=os.pathsep.join(map(str, dirs)), CUDA_VISIBLE_DEVICES="-1",
               HF_HUB_OFFLINE="1", LLAMA_ARG_OFFLINE="1")
    with tempfile.TemporaryDirectory(prefix="relay-engine-") as temp:
        secret = secrets.token_hex(32)
        key = Path(temp) / "access.txt"
        key.write_text(secret + "\n", encoding="ascii", newline="\n")
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reservation:
            reservation.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        cmd = [str(exe), "--offline", "--host", "127.0.0.1", "--port", str(port),
               "-m", str(weights), "--mmproj", str(projector), "--alias", model_id,
               "-c", "8192", "--parallel", "1", "--reasoning", "off", "--no-webui",
               "-ngl", "0", "--no-mmproj-offload", "--threads", "10", "--api-key-file", str(key)]
        proc = subprocess.Popen(cmd, cwd=exe.parent, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            studio = _Engine(proc, port, model_id, secret)
            _wait_for_model(studio)
            key.unlink()
            yield studio
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=15)
