"""Prepare and verify the packaged Relay runtime without opening the app."""
import os
import shutil
from pathlib import Path
import stat
import struct
import subprocess
import sys


def main():
    if os.name != "nt" or sys.version_info < (3, 11) or struct.calcsize("P") != 8:
        raise SystemExit("Install 64-bit Python 3.11 or newer and run Relay Setup again.")
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    for folder in (root / ".venv", root / ".venv" / "Scripts"):
        try:
            info = folder.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(info.st_mode) or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise SystemExit("Choose a Relay installation folder without redirected Python files.")
    sys.path.insert(0, str(root))
    from bootstrap import online_python

    runtime = root / "installer-runtime"
    wheelhouse = root / "installer-wheels"
    embedded = runtime.is_dir() and Path(sys.base_prefix).samefile(runtime)
    if runtime.exists() and (not embedded or not wheelhouse.is_dir()):
        raise SystemExit("Relay needs its bundled Python runtime and wheel cache.")
    if embedded:
        import tkinter

        if not tkinter.TkVersion:
            raise SystemExit("Relay Spotlight requires the bundled Tk runtime.")

    env = root / ".venv"
    backup = root / ".relay-previous-venv"
    if backup.exists() or backup.is_symlink():
        raise SystemExit("Restore or move the previous Relay environment before running Setup again.")
    old_python = env / "Scripts" / "python.exe"
    moved = False
    if embedded and env.exists():
        config = env / "pyvenv.cfg"
        if not config.is_file():
            raise SystemExit("Select a different folder or recover the existing Relay environment first.")
        base = next((line.split("=", 1)[1].strip() for line in config.read_text(encoding="utf-8").splitlines()
                     if line.startswith("home =")), "")
        if not old_python.is_file() or not base or Path(base).resolve() != runtime.resolve():
            env.rename(backup)
            moved = True
    try:
        python = online_python(wheelhouse=wheelhouse if embedded else None)
        subprocess.run([str(python), "-I", "-m", "pip", "check"], check=True, timeout=120)
        subprocess.run([str(python), "-E", "-s", "-B", "-c",
                        "from pathlib import Path; import sys, relay; "
                        "assert Path(sys.prefix).resolve() == Path('.venv').resolve()"],
                       check=True, timeout=60)
        (env / "relay-setup-owned").write_text("Relay Windows Setup\n", encoding="utf-8")
    except (OSError, subprocess.SubprocessError):
        if moved:
            if env.is_dir() and env.resolve().parent == root:
                shutil.rmtree(env)
            backup.rename(env)
        raise
    if moved and backup.resolve().parent == root:
        shutil.rmtree(backup)


if __name__ == "__main__":
    main()
