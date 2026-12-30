"""Local offline restore drill for a verified, locally generated snapshot."""
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory
import time
from urllib.request import ProxyHandler, build_opener

import source_update as source


def drill(slot):
    from recovery_center import verify

    started = time.monotonic()
    manifest = verify(slot)
    with TemporaryDirectory(dir=slot, prefix="drill-") as tmp:
        root = Path(tmp)
        profile = root / "profile"
        source.restore_profile(profile, slot)
        app = slot / "app"
        env = {name: str(root) for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP")}
        if os.name == "nt":
            env.update(SystemRoot=os.environ["SystemRoot"], WINDIR=os.environ["SystemRoot"], ProgramData=str(root))
        env.update(RELAY_OFFLINE="1", RELAY_NO_BROWSER="1", RELAY_NO_TRAY="1")
        code = "import sys,runpy; sys.path[:0]=[sys.argv[2],*sys.argv[4:]]; runpy.run_path(sys.argv[1])['_serve']()"
        child = subprocess.Popen([sys.executable, "-I", "-B", "-S", "-c", code, str(Path(__file__).resolve()),
                                  str(app), str(profile), sysconfig.get_path("purelib"), sysconfig.get_path("platlib")],
                                 cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            marker = root / "ready.json"
            deadline = time.monotonic() + 25
            while not marker.is_file():
                source.require(child.poll() is None and time.monotonic() < deadline, "The isolated offline Relay did not start.")
                time.sleep(.05)
            ready = source.read(marker)
            opener = build_opener(ProxyHandler({}))
            with opener.open(f"http://127.0.0.1:{ready['port']}/api/health", timeout=3) as reply:
                source.require(reply.status == 200 and json.load(reply)["instance"] == ready["instance"])
            return {"verified": True, "revision": manifest["revision"], "files": ready["files"],
                    "seconds": round(time.monotonic() - started, 3), "http": 200}
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=5)


def _serve():
    profile = Path(sys.argv[3])
    listener = socket.socket()
    # Windows implements the async wake-up pipe with a private socket pair.
    # Construct it before denying all outbound connects.
    loop = asyncio.new_event_loop()

    def audit(event, args):
        if event.startswith(("subprocess.", "os.startfile", "os.exec", "os.spawn", "os.system",
                             "socket.connect", "socket.getaddrinfo", "socket.gethost", "socket.sendto")):
            raise PermissionError("External actions are disabled during recovery drills.")
        if event == "socket.bind" and (args[0] is not listener or args[1] != ("127.0.0.1", 0)):
            raise PermissionError("Only the disposable loopback listener is permitted.")

    sys.addaudithook(audit)
    import relay
    import space_files
    from recovery_center import schema

    app = Path(sys.argv[2])
    source.require(Path(relay.__file__).resolve() == app / "relay.py")
    expected = schema(profile)
    with listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        source.require(port != 8765)
        relay.PORT = port
        relay.LOCAL = f"http://127.0.0.1:{port}"
        core = relay.Relay(profile)
        try:
            source.require(core.offline and not core.thread and schema(profile) == expected)
            mapped = core.many("SELECT project,name,sha256,size FROM space_files")
            for row in mapped:
                raw = space_files.read(core, row["project"], row["name"])
                source.require(len(raw) == row["size"] and source.digest(raw) == row["sha256"])
            server = relay.uvicorn.Server(relay.uvicorn.Config(
                relay.make_app(core), http="h11", ws="none", proxy_headers=False, access_log=False,
                log_level="critical"))
            start = server.startup
            async def ready_after_start(sockets=None):
                await start(sockets)
                source.require(server.started)
                source.record(profile.parent / "ready.json", {"port": port, "instance": core.desktop_epoch,
                                                              "files": len(mapped)})
            server.startup = ready_after_start
            loop.run_until_complete(server.serve(sockets=[listener]))
        finally:
            loop.close()
            core.close()
