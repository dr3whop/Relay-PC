"""Prepare an explicitly selected core-only first launch."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from desktop_stop import relay_port_available


def prepare(root, profile, *, create=None):
    env = root / ".venv"
    if profile.exists() or (env.exists() and not (env / "relay-core-only").is_file()):
        raise ValueError("Relay is already installed. Open it with Start Relay.cmd and use Settings → Feature Packs.")
    if not relay_port_available():
        raise ValueError("Relay's port 8765 is in use. Open the running Relay or close it before setup.")
    if env.exists():
        return
    env.mkdir()
    try:
        if create is None:
            subprocess.run([sys.executable, "-I", "-m", "venv", str(env)], check=True)
        else:
            create(env)
        (env / "relay-core-only").touch()
    except BaseException:
        shutil.rmtree(env, ignore_errors=True)
        raise


def main():
    if sys.platform != "win32" or sys.version_info < (3, 11):
        sys.exit("This setup needs Windows and Python 3.11 or newer from python.org.")
    local = os.environ.get("LOCALAPPDATA")
    if not local or not Path(local).is_absolute():
        sys.exit("Windows Local AppData is required for this setup.")
    try:
        prepare(ROOT, Path(local) / "RelayPC")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
    print("Core setup is ready. Unlock Relay, then open Feature Packs to choose optional features.")


if __name__ == "__main__":
    main()
