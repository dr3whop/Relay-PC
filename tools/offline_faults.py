"""Rehearse two offline launch failures without altering the working kit or app."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import offline_assets as assets


# Install this probe in the disposable tools package only. The copied launcher,
# bootstrap and kit checker run unchanged. Unexpected installer/Relay attempts
# cannot proceed past the Python process boundary, even on a broken build.
_PROBE = """import sys
from pathlib import Path
marker = Path(__file__).parent / 'audit.txt'
marker.write_text('armed', encoding='ascii')
def watch(event, args):
    if event.startswith(('socket.', 'os.spawn', 'os.exec')) or event in (
            'subprocess.Popen', 'os.system', 'os.startfile'):
        marker.write_text('attempted', encoding='ascii')
        raise RuntimeError('Unexpected action during offline preflight')
sys.addaudithook(watch)
"""


def _copy(source, target, name):
    original = assets._file(source, name)
    destination = target / name
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(original, destination)


def _verify(kit):
    result = assets.check_bundle(kit)
    if not result.ready:
        raise ValueError("The original offline kit failed verification. " + result.report())
    return result.fingerprint


def _launch(app, kit, missing):
    profile = app.parent / "isolated-profile"
    marker = app / "tools" / "audit.txt"
    marker.unlink(missing_ok=True)
    env = dict(os.environ, LOCALAPPDATA=str(profile), RELAY_PYTHON=sys.executable,
               RELAY_NO_BROWSER="1", RELAY_BUNDLE=str(kit), RELAY_OFFLINE="0")
    if os.name == "nt":
        command = [str(Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe"),
                   "/d", "/c", "Start.cmd", "--offline"]
    else:
        command = [sys.executable, "-E", "-s", "bootstrap.py", "--offline"]
    result = subprocess.run(command, cwd=app, env=env, capture_output=True, text=True,
                            stdin=subprocess.DEVNULL, timeout=300,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if not marker.exists() or marker.read_text("ascii") != "armed":
        raise ValueError("Offline preflight was bypassed or attempted a network or process action.")
    if any(path.exists() for path in (app / ".venv", app / ".venv-offline", profile / "RelayPC")):
        raise ValueError("A failed offline launch created an environment or profile.")
    expected = [f"Offline setup stopped. Missing {missing}",
                "Restore the missing or mismatched kit items. See docs/OFFLINE.md."]
    if result.returncode != 1 or result.stderr.splitlines() != expected:
        raise ValueError("The launcher did not stop for exactly the expected missing item.")


def _exercise(source, work, manifest):
    app = work / "app"
    kit = work / "kit"
    for name in ("Start.cmd", "bootstrap.py", "requirements.txt", "tools/offline_assets.py"):
        _copy(ROOT, app, name)
    (app / "tools" / "__init__.py").write_text(_PROBE, encoding="ascii")
    _copy(source, kit, assets.LOCK)
    _copy(source, kit, "manifest.json")
    # Refer to installed models and backends read-only. Copy kit-local inputs
    # and assets that the checker locates relative to the application.
    roots = {"kit": (source, kit), "web": (ROOT / "web", app / "web"),
             "speech": (ROOT / "AI Model", app / "AI Model")}
    for item in manifest["assets"].values():
        location = item.get("location", "kit")
        if location in roots:
            _copy(*roots[location], item["path"])

    wheels = sorted(assets._local(source / "wheelhouse").iterdir())
    omitted = wheels[0]
    (kit / "wheelhouse").mkdir(exist_ok=True)
    for wheel in wheels[1:]:
        _copy(source / "wheelhouse", kit / "wheelhouse", wheel.name)
    _launch(app, kit, "wheel " + assets._name(omitted.name.split("-")[0]))

    _copy(source / "wheelhouse", kit / "wheelhouse", omitted.name)
    projector = manifest["models"]["vision"]["projector"]
    # Redirect only the shadow record to an absent local file. Retain all
    # model IDs, asset digests, lock bytes and reference relationships.
    manifest["assets"][projector].update(location="kit", path="absent/vision.gguf")
    (kit / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    _launch(app, kit, projector)


def rehearse(kit):
    source = assets._local(kit)
    fingerprint = _verify(source)
    metadata = assets._file(source, "manifest.json")
    original = metadata.read_bytes()
    manifest = json.loads(original.decode("utf-8-sig"), object_pairs_hook=assets._unique)
    with TemporaryDirectory(prefix="relay-offline-faults-") as temp:
        _exercise(source, assets._local(temp), manifest)
    if metadata.read_bytes() != original or _verify(source) != fingerprint:
        raise ValueError("The source kit changed during the rehearsal.")
    return {"missing_wheel": True, "missing_projector": True, "source_verified": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default = os.getenv("RELAY_BUNDLE")
    if not default and os.getenv("LOCALAPPDATA"):
        default = Path(os.environ["LOCALAPPDATA"]) / "RelayDevelopment" / "kit"
    parser.add_argument("kit", type=Path, nargs="?", default=default)
    kit = parser.parse_args().kit
    if not kit or not kit.is_absolute():
        parser.error("Supply the full local path to the offline kit.")
    try:
        print(json.dumps(rehearse(kit)))
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Offline rehearsal failed. {exc}\n")


if __name__ == "__main__":
    main()
