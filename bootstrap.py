"""Create the app-only environment. Never request administrator privileges."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent


# Exit codes consumed by Start with Qwen.cmd. Ordinary Python failures (1, 2)
# must never be mistaken for a request to load a model.
MANUAL, COMPACT, LEGACY = 0, 10, 11


def startup_preset():
    """Return a fixed launcher code without exporting preference text to cmd."""
    root = os.getenv("LOCALAPPDATA")
    if not root:
        return MANUAL
    from profile_preflight import read_profile
    try:
        with read_profile(Path(root) / "RelayPC") as conn:
            if conn is None:
                return LEGACY
            row = conn.execute("SELECT v FROM prefs WHERE k='model'").fetchone()
    except (OSError, ValueError, sqlite3.Error):
        return MANUAL
    if row == ("qwen3.5-9b",):
        return COMPACT
    if row is None or row == ("qwen4-35b-a3b-uncensored-heretic-v3",):
        return LEGACY
    return MANUAL


def interpreter(env):
    return env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def online_python():
    env = ROOT / ".venv"
    python = interpreter(env)
    if not python.exists():
        print("Creating Relay's isolated Python environment...", flush=True)
        subprocess.run([sys.executable, "-m", "venv", str(env)], check=True)
    marker = env / "relay-dependencies.txt"
    digest = hashlib.sha256((ROOT / "requirements.txt").read_bytes()).hexdigest()
    if not marker.exists() or marker.read_text() != digest:
        print("First start: downloading packages from PyPI. Leave this window open.", flush=True)
        subprocess.run([str(python), "-m", "pip", "install", "--disable-pip-version-check",
                        "--only-binary=:all:", "-r", "requirements.txt"], check=True)
        marker.write_text(digest)
    return python


def _offline_environment():
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PIP_")}
    env.update(PIP_CONFIG_FILE=os.devnull, PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1",
               RELAY_OFFLINE="1", RELAY_NO_BROWSER="1", RELAY_LM_PORT="1234")
    return env


def _installed(python, pins, env):
    from tools.offline_assets import PLATFORM, PYTHON
    script = """import importlib.metadata, json, platform, sysconfig, sys
print(json.dumps([sys.prefix != sys.base_prefix, platform.python_version(),
                  sysconfig.get_platform().replace('-', '_'),
                  [(d.name, d.version) for d in importlib.metadata.distributions()]]))"""
    isolated, version, tag, packages = json.loads(subprocess.check_output(
        [str(python), "-I", "-c", script], env=env, text=True))
    if not isolated or version != PYTHON or tag != PLATFORM:
        raise ValueError("The offline environment uses the wrong interpreter. Rebuild it separately.")
    versions = {re.sub(r"[-_.]+", "-", k).lower(): v for k, v in packages}
    return all(versions.get(name) == version for name, version in pins.items())


def offline_python(bundle, env, *, check_only=False):
    from tools.offline_assets import check_bundle
    print("Verifying the offline kit. Large model files can take a minute.", flush=True)
    result = check_bundle(bundle)
    if not result.ready:
        raise ValueError(result.report() + "\nRestore the missing or mismatched kit items. See docs/OFFLINE.md.")
    env["RELAY_OFFLINE_MODELS"] = json.dumps(sorted(set(result.models.values())))
    if check_only:
        print("Offline kit inventory and checksums verified. Setup and model checks are separate.")
        return None
    # A different lock, platform or interpreter gets its own environment.
    # A failed install can be retried without modifying the online installation.
    folder = ROOT / ".venv-offline" / result.fingerprint[:24]
    python = interpreter(folder)
    if not python.is_file():
        subprocess.run([sys.executable, "-I", "-m", "venv", str(folder)], check=True, env=env)
    pip = [str(python), "-I", "-m", "pip", "--isolated", "--disable-pip-version-check"]
    if not _installed(python, result.pins, env):
        with TemporaryDirectory(dir=folder) as staging:
            lock = Path(staging) / "verified.lock"
            lock.write_text("\n".join(result.install_lines) + "\n", encoding="ascii")
            subprocess.run([*pip, "install", "--no-index", "--no-cache-dir", "--no-deps",
                            "--find-links", str(bundle / "wheelhouse"), "--only-binary=:all:",
                            "--require-hashes", "-r", str(lock)], check=True, env=env)
        if not _installed(python, result.pins, env):
            raise ValueError("Installed packages differ from the offline lock.")
    subprocess.run([*pip, "check"], check=True, env=env)
    return python


def main(argv=None):
    if sys.version_info < (3, 11):
        sys.exit("Relay needs Python 3.11 or newer.")
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--check-offline", action="store_true", help="Verify the kit without installing or starting Relay")
    args = parser.parse_args(argv)
    os.chdir(ROOT)
    env = None
    if args.offline or args.check_offline or os.environ.get("RELAY_OFFLINE") == "1":
        env = _offline_environment()
        bundle = env.get("RELAY_BUNDLE")
        if bundle is None and env.get("LOCALAPPDATA"):
            bundle = str(Path(env["LOCALAPPDATA"]) / "RelayDevelopment" / "kit")
        if not bundle or not Path(bundle).is_absolute():
            sys.exit("Set RELAY_BUNDLE to the full local path of your offline kit. See docs/OFFLINE.md.")
        env["RELAY_BUNDLE"] = bundle
        try:
            python = offline_python(Path(bundle), env, check_only=args.check_offline)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            sys.exit(f"Offline setup stopped. {exc}")
        if args.check_offline:
            return 0
    elif os.environ.get("RELAY_OFFLINE") not in (None, "", "0"):
        sys.exit("Set RELAY_OFFLINE to 1 for offline mode or 0 for online setup.")
    else:
        python = online_python()
    command = [str(python), "-E", "-s", "-u", str(ROOT / "relay.py")]
    if os.name != "nt":
        os.execve(str(python), command, env if env is not None else os.environ)
    try:
        return subprocess.call(command, env=env)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
