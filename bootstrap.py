"""Create the app-only environment. Never request administrator privileges."""
import hashlib
from pathlib import Path
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
if sys.version_info < (3, 11):
    sys.exit("Relay needs Python 3.11 or newer. Install from https://www.python.org/downloads/windows/")
env = ROOT / ".venv"
python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
if not python.exists():
    print("Creating Relay's isolated Python environment...", flush=True)
    subprocess.run([sys.executable, "-m", "venv", str(env)], check=True)
marker = env / "relay-dependencies.txt"
digest = hashlib.sha256(Path("requirements.txt").read_bytes()).hexdigest()
if not marker.exists() or marker.read_text() != digest:
    print("First start: downloading packages from PyPI. Leave this window open.", flush=True)
    subprocess.run([str(python), "-m", "pip", "install", "--disable-pip-version-check",
                    "--only-binary=:all:", "-r", "requirements.txt"], check=True)
    marker.write_text(digest)
command = [str(python), "-E", "-s", "-u", str(ROOT / "relay.py")]
if os.name != "nt":
    os.execv(str(python), command)
try:
    sys.exit(subprocess.call(command))
except KeyboardInterrupt:
    pass
