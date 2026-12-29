"""Create the app-only environment. Never request administrator privileges."""
import argparse
import csv
import hashlib
from importlib.metadata import distributions
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock

ROOT = Path(__file__).resolve().parent

# Distribution, fixed wheel requirement, import name and required converter imports.
LOCAL_TOOLS = {
    "markitdown": ("markitdown[docx,pptx,xlsx,pdf]==0.1.10", "markitdown",
                   ("mammoth", "pptx", "openpyxl", "pandas", "pdfplumber")),
    "playwright": ("playwright==1.66.1", "playwright", ("playwright.sync_api",)),
    "psutil": ("psutil==7.2.2", "psutil", ()),
    "pyperclip": ("pyperclip==1.11.0", "pyperclip", ()),
    "faster-whisper": ("faster-whisper==1.2.1", "faster_whisper", ()),
    "chromadb": ("chromadb==1.5.9", "chromadb", ()),
}
_TOOL_LOCK = Lock()
_TOOL_CHECK = """import importlib, importlib.metadata, json, sys
from pathlib import Path
env = Path(sys.argv[1]).resolve()
if Path(sys.prefix).resolve() != env or sys.prefix == sys.base_prefix:
    sys.exit(2)
packages = {d.metadata["Name"]: d.version for d in importlib.metadata.distributions()
            if Path(d.locate_file("")).resolve().is_relative_to(env)}
if sys.argv[2] == "inventory":
    print(json.dumps(packages))
else:
    for name in sys.argv[3:]:
        module = importlib.import_module(name)
        if not Path(module.__file__).resolve().is_relative_to(env):
            sys.exit(1)
"""

def _lms_inventory(lms, command):
    result = subprocess.run([*lms, command, "--json"], stdin=subprocess.DEVNULL,
                            capture_output=True, check=True, timeout=15)
    rows = json.loads(result.stdout)
    if not isinstance(rows, list) or not all(
            isinstance(row, dict) and isinstance(row.get("modelKey"), str) and row["modelKey"] for row in rows):
        raise ValueError("Invalid LM Studio inventory.")
    return rows


def load_ora(lms, *, quiet=False, hardware=None):
    """Load the exact Ora identifier with Relay's established GPU settings."""
    from qwen_runtime import ORA
    limits = hardware or {"context":8192,"offload":0.18}
    subprocess.run([*lms, "load", ORA, "--context-length", str(limits["context"]), "--gpu", str(limits["offload"]),
                    "--parallel", "1", "--yes"], stdin=subprocess.DEVNULL,
                   capture_output=quiet, timeout=180, check=True)


def preload_ora(lms):
    """Start Ora and unload only idle, explicitly identified extra models."""
    from qwen_runtime import ORA
    if os.getenv("RELAY_OFFLINE", "0") != "0":
        return 1

    def local(row):
        return (row.get("type") == "llm" and row.get("format") == "gguf"
                and row.get("deviceIdentifier") is None and row.get("device_identifier") is None
                and not row.get("remote"))

    def instances(rows):
        result = {}
        for row in rows:
            name = row.get("identifier")
            if not isinstance(name, str) or not name or name.startswith("-") or name in result:
                raise ValueError("Invalid or duplicate instance ID.")
            if (row["modelKey"] == ORA or name == ORA) and (
                    row["modelKey"] != ORA or name != ORA or not local(row)):
                raise ValueError("Ambiguous Ora instance.")
            result[name] = row
        return result

    try:
        loaded = instances(_lms_inventory(lms, "ps"))
        if ORA not in loaded:
            matches = [row for row in _lms_inventory(lms, "ls") if row["modelKey"] == ORA]
            if len(matches) != 1 or not local(matches[0]):
                raise ValueError("Cannot identify a unique local Ora installation.")
        extras = {name: row for name, row in loaded.items() if name != ORA}
        if any(row.get("status") != "idle" for row in extras.values()):
            print("Wait for the other LM Studio models to finish their current work, then retry.")
            return 1
        for name in extras:
            subprocess.run([*lms, "unload", name], stdin=subprocess.DEVNULL, timeout=30, check=True)
        if ORA not in loaded:
            print("Loading Qwen4 Ora with 8192 tokens...", flush=True)
            load_ora(lms)
        if (not extras and ORA in loaded) or set(instances(_lms_inventory(lms, "ps"))) == {ORA}:
            print("Qwen4 Ora is the only loaded model.")
            return 0
    except (OSError, ValueError, subprocess.SubprocessError):
        print("Could not verify Qwen4 Ora startup. Check the installed model and LM Studio server.")
    return 1


def interpreter(env):
    return env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def ensure_local_tool(package_name, import_name=None, post_install_cmd=None):
    """Return the verified Relay interpreter or raise a short user-facing error."""
    if type(package_name) is not str or package_name not in LOCAL_TOOLS:
        raise ValueError("Choose a package from Relay's local tool list.")
    requirement, module, extras = LOCAL_TOOLS[package_name]
    if import_name is not None and import_name != module:
        raise ValueError("Use the registered import name for this tool.")
    chromium = ("-m", "playwright", "install", "chromium")
    if package_name == "playwright" and post_install_cmd == "playwright install chromium":
        post_install_cmd = chromium
    if post_install_cmd is not None and (package_name != "playwright" or
            type(post_install_cmd) not in (tuple, list) or tuple(post_install_cmd) != chromium):
        raise ValueError("Choose a registered tool setup command.")

    venv = ROOT / ".venv"
    python = interpreter(venv)
    if os.environ.get("RELAY_DISABLE_TOOL_PROVISIONING") == "1":
        raise ValueError("Optional tool provisioning is disabled for this Relay process.")
    if os.environ.get("RELAY_OFFLINE") == "1" or (ROOT / ".venv-offline") in Path(sys.prefix).parents:
        raise ValueError("Optional tool provisioning is unavailable in offline mode.")
    if package_name in {"faster-whisper", "playwright"}:
        from tool_provisioner import provisioned_python
        if packed := provisioned_python("voice"):
            return packed
    if not python.is_file() or venv.resolve() != venv:
        raise ValueError("Start Relay to set up its local Python environment first.")
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("PIP_", "PLAYWRIGHT_"))}
    env.update(PIP_CONFIG_FILE=os.devnull, PLAYWRIGHT_BROWSERS_PATH=str(venv / "relay-browsers"))
    command = [str(python), "-I", "-B"]

    def run(args, *, timeout=30, check=True):
        return subprocess.run([*command, *args], cwd=venv, env=env, capture_output=True,
                              timeout=timeout, check=check)

    probe = ["-c", _TOOL_CHECK, str(venv)]
    try:
        with _TOOL_LOCK:
            packages = json.loads(run([*probe, "inventory"]).stdout)
            imports = [*probe, "import", module, *extras]
            installed = any(re.sub(r"[-_.]+", "-", name.lower()) == package_name for name in packages)
            if not installed or run(imports, check=False).returncode:
                # Preserve existing shared packages, including Relay startup dependencies.
                with TemporaryDirectory(dir=venv) as folder:
                    constraints = Path(folder) / "installed.txt"
                    constraints.write_text("".join(f"{name}=={version}\n" for name, version in packages.items()
                                                  if re.fullmatch(r"[\w.-]+", name)
                                                  and re.fullmatch(r"[\w.!+-]+", version)), encoding="utf-8")
                    run(["-m", "pip", "--isolated", "--disable-pip-version-check", "install",
                         "--no-input", "--retries", "1", "--only-binary=:all:",
                         "--index-url", "https://pypi.org/simple", "-c", str(constraints), requirement],
                        timeout=240)
                run(imports)
            if post_install_cmd is not None:
                run(chromium, timeout=240)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        raise ValueError(f"Relay could not install or verify {package_name} in its local Python environment.") from error
    return python


def _missing_whisper_files(python):
    # Inspect the target Windows venv even if a different Python launched setup.
    site_packages = python.parent.parent / "Lib" / "site-packages"
    if not site_packages.is_dir():
        return []
    wheel = next(distributions(name="pywhispercpp", path=[str(site_packages)]), None)
    if wheel is None:
        return ["pywhispercpp is not installed"]
    # Some Python versions omit missing entries from Distribution.files.
    entries = (Path(row[0]) for row in csv.reader((wheel.read_text("RECORD") or "").splitlines()))
    return [entry.name for entry in entries
            if entry.suffix.lower() in (".dll", ".pyd") and not wheel.locate_file(entry).is_file()]


def _repair_windows_whisper(python, *, wheelhouse=None):
    """Restore a missing native wheel without changing the rest of the environment."""
    command = [str(python), "-E", "-s"]
    try:
        missing = _missing_whisper_files(python)
        if not missing:
            return
        print(f"Repairing local whisper.cpp package ({', '.join(missing)}).", flush=True)
        sources = ["--no-index", "--find-links", str(wheelhouse)] if wheelhouse is not None else []
        subprocess.run([*command, "-m", "pip", "--isolated", "--disable-pip-version-check",
                        "install", "--no-input", "--no-deps", "--only-binary=:all:", *sources,
                        "--force-reinstall", "pywhispercpp>=1.5.1,<2"],
                       check=True, timeout=90)
        subprocess.run([*command, "-c", "from pywhispercpp.model import Model"],
                       check=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"Could not repair local whisper.cpp: {exc}", flush=True)


def online_python(*, wheelhouse=None):
    if wheelhouse is None and (ROOT / ".relay-installed").is_file() and (ROOT / "installer-wheels").is_dir():
        wheelhouse = ROOT / "installer-wheels"
    env = ROOT / ".venv"
    python = interpreter(env)
    if not python.exists():
        print("Creating Relay's isolated Python environment...", flush=True)
        subprocess.run([sys.executable, "-m", "venv", str(env)], check=True)
    marker = env / "relay-dependencies.txt"
    lean = (env / "relay-core-only").is_file()
    requirements = "tools/installer/requirements-core.txt" if lean else "requirements.txt"
    digest = hashlib.sha256((ROOT / requirements).read_bytes()).hexdigest()
    if not marker.exists() or marker.read_text() != digest:
        command = [str(python), "-m", "pip"]
        if wheelhouse is None:
            print("First start: downloading packages from PyPI. Leave this window open.", flush=True)
            sources = []
        else:
            print("Installing packages from the bundled Windows wheel cache.", flush=True)
            command.append("--isolated")
            sources = ["--no-index", "--no-input", "--find-links", str(wheelhouse)]
        subprocess.run([*command, "install", "--disable-pip-version-check",
                        "--only-binary=:all:", *sources, "-r", requirements], check=True)
        marker.write_text(digest)
    if sys.platform == "win32" and not lean:
        _repair_windows_whisper(python, **({"wheelhouse": wheelhouse} if wheelhouse is not None else {}))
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
