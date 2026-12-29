"""Prepare and verify the packaged Relay runtime without opening the app."""
import os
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

    python = online_python()
    subprocess.run([str(python), "-I", "-m", "pip", "check"], check=True, timeout=120)
    subprocess.run([str(python), "-E", "-s", "-B", "-c",
                    "from pathlib import Path; import sys, relay; "
                    "assert Path(sys.prefix).resolve() == Path('.venv').resolve()"],
                   check=True, timeout=60)


if __name__ == "__main__":
    main()
