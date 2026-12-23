"""Disposable test interpreter only. Use the isolated inherited ACL for temp directories."""
import os
from pathlib import Path
import tempfile
import secrets

root = Path(__file__).resolve().parents[2]
if root.name.startswith("relay-check-") and os.getenv("RELAY_OFFLINE") == "1":
    def _private_dir(suffix=None, prefix=None, dir=None):
        prefix, suffix, dir, kind = tempfile._sanitize_params(prefix, suffix, dir)
        parent = Path(os.fsdecode(dir)).resolve(strict=True)
        if not parent.is_relative_to(root):
            raise PermissionError("Test temporary files must stay inside the disposable folder.")
        name = os.fsdecode(prefix) + secrets.token_hex(16) + os.fsdecode(suffix)
        if Path(name).name != name:
            raise ValueError("Expected a single temporary directory name.")
        target = parent / name
        target.mkdir()
        return os.fsencode(target) if kind is bytes else str(target)
    tempfile.mkdtemp = _private_dir
