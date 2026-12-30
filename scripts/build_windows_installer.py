"""Build the per-user Relay Windows installer from reviewed Git files."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
import json
import os
import re
import sys
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import tempfile
from urllib.request import Request, urlopen
from zipfile import BadZipFile, ZipFile


IS_WINDOWS = os.name == "nt"
ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.1.0"
PYTHON_VERSION = "3.13.17"
PYTHON_ZIP = "python-amd64.zip"
PYTHON_URL = f"https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-amd64.zip"
PYTHON_SHA256 = "b26ca4b4ee51e157836049934d2b8eabd55939be296f3130254251b6df96ec2f"
PYTHON_BYTES = 31_162_518
WHEEL_NAME = re.compile(r"[A-Za-z0-9_.+-]+\.whl", re.ASCII)
ASSET = f"Relay-Setup-v{VERSION}.exe"
MANIFEST = "relay-installer-payload.json"
RECIPE = "scripts/relay_windows.iss"
BOOTSTRAP = "scripts/prepare_windows_install.py"
RELEASE_RECORDS = {"docs/STATUS.md", "docs/RELEASE_CANDIDATE.md"}
ROOT_FILES = {"README.md", "START_HERE.html", "FIRST_SESSION.html", "CHANGELOG.md",
              "requirements.txt", "Lucide-LICENSE.txt", "voice_en.txt", "Start.cmd",
              "Start Relay.cmd", "Start with Qwen.cmd", "Start Live Preview.cmd", "Phone.cmd"}
RUNTIME_DIRS = {"docs", "noca_win", "tools", "web"}
REQUIRED = {"bootstrap.py", "relay.py", "requirements.txt", "web/index.html",
            "Start.cmd", "Start Relay.cmd", "Start with Qwen.cmd", "Phone.cmd", BOOTSTRAP}
PRIVATE_PARTS = {"build", "dist", "local-reports", "profiles", "secrets", "backups",
                 "__pycache__", "node_modules", "installer-runtime", "installer-wheels"}
PRIVATE_EXTENSIONS = {".exe", ".dll", ".msi", ".pfx", ".pem", ".key", ".db", ".sqlite",
                      ".sqlite3", ".env", ".gguf", ".safetensors", ".whl", ".pyd"}
FIXED_TIME = 1577836800


def runtime_path(name):
    """Allow installation files only, even if a future Git commit tracks more."""
    path = PurePosixPath(name)
    if (not path.parts or path.as_posix() != name or path.is_absolute()
            or any(part.startswith(".") or part.casefold() in PRIVATE_PARTS
                   or any(char in part for char in '\\:"{}\r\n') for part in path.parts)
            or any(PurePosixPath(part).suffix.casefold() in PRIVATE_EXTENSIONS for part in path.parts)
            or name in RELEASE_RECORDS):
        return False
    if len(path.parts) == 1:
        return name in ROOT_FILES or path.suffix == ".py"
    return path.parts[0] in RUNTIME_DIRS or name in {BOOTSTRAP, "scripts/build_windows_installer.py"}


def reviewed_archive(revision, root=ROOT):
    # Resolve one commit separately so an option-shaped revision never reaches archive.
    commit = subprocess.check_output(["git", "rev-parse", "--verify", "--end-of-options",
                                      revision + "^{commit}"], cwd=root, text=True).strip()
    # Archive exports apply Git's working-tree conversions even without checkout.
    return subprocess.check_output(["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf",
                                    "archive", "--format=zip", commit], cwd=root)


def stage_archive(raw, directory=None):
    manifest = {}
    with ZipFile(BytesIO(raw)) as archive:
        commit = archive.comment.decode("ascii", errors="replace")
        for entry in sorted(archive.infolist(), key=lambda item: item.filename):
            name = entry.filename
            if entry.is_dir() or (name != RECIPE and not runtime_path(name)):
                continue
            mode = stat.S_IFMT(entry.external_attr >> 16)
            if mode not in (0, stat.S_IFREG) or name.casefold() in manifest:
                raise ValueError(f"Non-regular or duplicate installer entry: {name}")
            data = archive.read(entry)
            manifest[name.casefold()] = (name, sha256(data).hexdigest())
            if directory is not None:
                target = directory / name if name == RECIPE else directory / "payload" / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                os.utime(target, (FIXED_TIME, FIXED_TIME))
        if missing := sorted((REQUIRED | {RECIPE}) - {name for name, _ in manifest.values()}):
            raise ValueError("Missing installer files: " + ", ".join(missing))
    result = {"version": VERSION, "files": dict(manifest.values())}
    if re.fullmatch(r"[a-f0-9]{40}", commit):
        result["revision"] = commit
    return result


def find_inno():
    if compiler := os.getenv("ISCC"):
        return Path(compiler)
    if compiler := shutil.which("ISCC.exe"):
        return Path(compiler)
    for folder in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        if home := os.getenv(folder):
            root = Path(home) / "Programs" if folder == "LOCALAPPDATA" else Path(home)
            for version in (6, 7):
                compiler = root / f"Inno Setup {version}" / "ISCC.exe"
                if compiler.is_file():
                    return compiler
    raise ValueError("Install Inno Setup or pass the path to ISCC.exe with --iscc.")


def manifest_bytes(manifest):
    return (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _checked_python(archive):
    if not archive.is_file() or archive.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("Supply the pinned CPython Windows runtime ZIP.")
    raw = archive.read_bytes()
    if sha256(raw).hexdigest() != PYTHON_SHA256:
        raise ValueError("The CPython runtime ZIP checksum does not match.")
    return raw


def _download_python():
    size = 1024 * 1024

    def fetch(start):
        end = min(start + size, PYTHON_BYTES) - 1
        request = Request(PYTHON_URL, headers={"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"})
        with urlopen(request, timeout=30) as response:
            expected = f"bytes {start}-{end}/{PYTHON_BYTES}"
            if response.status != 206 or response.headers.get("Content-Range") != expected:
                raise ValueError("The Python mirror did not return the requested archive range.")
            part = response.read(end - start + 2)
            if len(part) != end - start + 1:
                raise ValueError("The download ended before the requested Python archive range.")
            return part

    with ThreadPoolExecutor(max_workers=4) as workers:
        raw = b"".join(workers.map(fetch, range(0, PYTHON_BYTES, size)))
    if sha256(raw).hexdigest() != PYTHON_SHA256:
        raise ValueError("The official CPython ZIP failed its checksum.")
    return raw


def prepare_cache(directory):
    """Fetch the pinned Python runtime and Windows wheels on the build machine."""
    directory.mkdir(parents=True, exist_ok=True)
    archive = directory / PYTHON_ZIP
    if not archive.exists():
        archive.write_bytes(_download_python())
    _checked_python(archive)
    wheelhouse = directory / "wheels"
    wheelhouse.mkdir(exist_ok=True)
    subprocess.run([sys.executable, "-I", "-m", "pip", "--isolated", "--disable-pip-version-check",
                    "download", "--index-url", "https://pypi.org/simple", "--only-binary=:all:",
                    "--platform", "win_amd64", "--implementation", "cp", "--python-version", "3.13",
                    "--abi", "cp313", "--dest", str(wheelhouse.resolve()), "-r", str(ROOT / "requirements.txt")],
                   check=True, timeout=420)


def stage_offline(cache, stage):
    """Stage only the pinned runtime and regular wheel files from an explicit cache."""
    if not cache.is_dir():
        raise ValueError("Prepare the offline cache before requesting a self-contained installer.")
    raw = _checked_python(cache / PYTHON_ZIP)
    payload = stage / "payload"
    runtime = payload / "installer-runtime"
    try:
        with ZipFile(BytesIO(raw)) as archive:
            entries = [item for item in archive.infolist() if not item.is_dir()]
            if sum(item.file_size for item in entries) > 240 * 1024 * 1024:
                raise ValueError("The CPython payload exceeds the runtime size limit.")
            seen = set()
            for item in entries:
                name = item.filename
                parts = PurePosixPath(name).parts
                mode = stat.S_IFMT(item.external_attr >> 16)
                if (not parts or any(p in {"..", "."} or re.search(r'[\\:\x00-\x1f<>*?|"]', p) for p in parts)
                        or name.startswith("/") or name.casefold() in seen or mode not in (0, stat.S_IFREG)):
                    raise ValueError("The runtime archive contains an invalid entry.")
                seen.add(name.casefold())
                target = runtime.joinpath(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(item))
                os.utime(target, (FIXED_TIME, FIXED_TIME))
    except BadZipFile as exc:
        raise ValueError("The CPython runtime ZIP is invalid.") from exc
    if not (runtime / "python.exe").is_file():
        raise ValueError("The runtime archive contains no python.exe.")

    source = cache / "wheels"
    wheels = sorted(source.iterdir()) if source.is_dir() else []
    if not wheels or len(wheels) > 192:
        raise ValueError("The offline wheel cache is empty or too large.")
    wheelhouse = payload / "installer-wheels"
    wheelhouse.mkdir()
    metrics = {}
    seen = set()
    for file in wheels:
        info = file.lstat()
        if (not WHEEL_NAME.fullmatch(file.name) or file.name.casefold() in seen
                or not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("The cache must contain only regular Python wheels.")
        seen.add(file.name.casefold())
        target = wheelhouse / file.name
        shutil.copyfile(file, target)
        os.utime(target, (FIXED_TIME, FIXED_TIME))
        metrics[file.name] = sha256(target.read_bytes()).hexdigest()
    return {"python": PYTHON_VERSION, "runtime_sha256": PYTHON_SHA256, "wheels": metrics}


def build(revision, compiler, output, *, root=ROOT, offline_cache=None):
    if not IS_WINDOWS or not compiler.is_file():
        raise ValueError("Build on Windows with a valid Inno Setup compiler.")
    cache = root / "build"
    cache.mkdir(exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="installer-", dir=cache) as folder:
        stage = Path(folder)
        manifest = stage_archive(reviewed_archive(revision, root), stage)
        if "revision" in manifest:
            payload = {"revision": manifest["revision"],
                       "files": {name: digest for name, digest in manifest["files"].items() if name != RECIPE}}
            (stage / "payload" / MANIFEST).write_bytes(manifest_bytes(payload))
        defines = [f"/DRelayVersion={VERSION}"]
        if offline_cache is not None:
            manifest["offline"] = stage_offline(offline_cache, stage)
            defines.append("/DRelayBundledRuntime=1")
        subprocess.run([str(compiler.resolve()), "/Qp", f"/O{stage}", f"/F{Path(ASSET).stem}",
                        *defines, str(stage / RECIPE)], cwd=stage, check=True)
        exe = stage / ASSET
        if not exe.is_file() or exe.stat().st_size < 100_000:
            raise ValueError("Inno Setup did not produce a complete installer.")
        file = output / ASSET
        digest = sha256(exe.read_bytes()).hexdigest()
        shutil.copyfile(exe, file)
        (output / f"{ASSET}.sha256").write_bytes(f"{digest}  {ASSET}\n".encode("ascii"))
        (output / MANIFEST).write_bytes(manifest_bytes(manifest))
        return file, digest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", default="HEAD")
    parser.add_argument("--iscc", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--manifest-only", action="store_true")
    parser.add_argument("--prepare-offline-cache", type=Path, metavar="DIRECTORY")
    parser.add_argument("--offline-cache", type=Path, metavar="DIRECTORY")
    args = parser.parse_args(argv)
    try:
        if args.prepare_offline_cache:
            prepare_cache(args.prepare_offline_cache)
            return
        if args.manifest_only:
            manifest = stage_archive(reviewed_archive(args.revision))
            args.output.mkdir(parents=True, exist_ok=True)
            (args.output / MANIFEST).write_bytes(manifest_bytes(manifest))
        else:
            if not args.offline_cache:
                print("Building the online setup. It will use installed Python and PyPI.")
            file, checksum = build(args.revision, args.iscc or find_inno(), args.output.resolve(),
                                   offline_cache=args.offline_cache)
            print(f"{file.name} Â· {file.stat().st_size:,} bytes\nSHA-256 {checksum}")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Installer build stopped. {exc}\n")


if __name__ == "__main__":
    main()
