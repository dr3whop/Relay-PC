"""Build the per-user Relay Windows installer from reviewed Git files."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import tempfile
from zipfile import ZipFile


IS_WINDOWS = os.name == "nt"
ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.0.0"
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
                 "__pycache__", "node_modules"}
PRIVATE_EXTENSIONS = {".exe", ".dll", ".msi", ".pfx", ".pem", ".key", ".db", ".sqlite",
                      ".sqlite3", ".env", ".gguf", ".safetensors"}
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
    return path.parts[0] in RUNTIME_DIRS or name == BOOTSTRAP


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
    return {"version": VERSION, "files": dict(manifest.values())}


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


def build(revision, compiler, output, *, root=ROOT):
    if not IS_WINDOWS or not compiler.is_file():
        raise ValueError("Build on Windows with a valid Inno Setup compiler.")
    cache = root / "build"
    cache.mkdir(exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="installer-", dir=cache) as folder:
        stage = Path(folder)
        manifest = stage_archive(reviewed_archive(revision, root), stage)
        subprocess.run([str(compiler.resolve()), "/Qp", f"/O{stage}", f"/F{Path(ASSET).stem}",
                        f"/DRelayVersion={VERSION}", str(stage / RECIPE)], cwd=stage, check=True)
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
    args = parser.parse_args(argv)
    try:
        if args.manifest_only:
            manifest = stage_archive(reviewed_archive(args.revision))
            args.output.mkdir(parents=True, exist_ok=True)
            (args.output / MANIFEST).write_bytes(manifest_bytes(manifest))
        else:
            file, checksum = build(args.revision, args.iscc or find_inno(), args.output.resolve())
            print(f"{file.name} Â· {file.stat().st_size:,} bytes\nSHA-256 {checksum}")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Installer build stopped. {exc}\n")


if __name__ == "__main__":
    main()
