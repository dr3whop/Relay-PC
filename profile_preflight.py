"""Inspect a stopped Relay profile before any startup changes. Standard library only."""
from contextlib import closing, contextmanager, ExitStack
import os
from pathlib import Path
import sqlite3
import stat
import tempfile


CHANGED = "The Relay profile changed. Close other copies of Relay and try again."
_INVALID = "The Relay database is incomplete or unreadable. Check the stopped profile backup."


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def files(root):
    """Only the database and its SQLite sidecars participate in the preflight."""
    root = Path(root)
    try:
        folder = root.lstat()
    except FileNotFoundError:
        return {}
    _check(stat.S_ISDIR(folder.st_mode) and
           not getattr(folder, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT, _INVALID)
    entries = {}
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            info = (root / ("relay.sqlite3" + suffix)).lstat()
        except FileNotFoundError:
            continue
        _check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
               not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT, _INVALID)
        entries[suffix] = _identity(info)
    _check(not entries or "" in entries, _INVALID)
    return entries


def _mirror(source, target, identity):
    """Copy only the observed bytes. Do not chase a growing journal."""
    with source.open("rb") as src, target.open("xb") as dst:
        _check(_identity(os.fstat(src.fileno())) == identity, CHANGED)
        remaining = identity[2]
        while remaining:
            block = src.read(min(remaining, 1024**2))
            _check(block, CHANGED)
            dst.write(block)
            remaining -= len(block)
        _check(not src.read(1) and _identity(os.fstat(src.fileno())) == identity, CHANGED)


@contextmanager
def read_profile(root):
    """Yield a read-only SQLite handle, or None for an absent new profile.

    Ordinary read-only WAL connections can still create or change shared
    memory. Immutable reads ignore WAL. If a journal has data, use SQLite
    recovery on a disposable mirror inside the private profile instead.
    Never copy the derived shared-memory index or open the original for writes.
    """
    root = Path(root).absolute()
    original = files(root)
    if not original:
        yield None
        return
    with ExitStack() as stack:
        journals = [s for s in ("-wal", "-journal") if s in original and original[s][2]]
        path = root / "relay.sqlite3"
        if journals:
            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix=".relay-version-", dir=root))
            for suffix in ("", *journals):
                name = path.name + suffix
                _mirror(root / name, Path(folder) / name, original[suffix])
            _check(files(root) == original, CHANGED)
            path = Path(folder) / path.name
            # A hot rollback journal requires writes. Only the mirror can
            # receive them. Closing also checkpoints any committed WAL frames.
            with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=2)) as mirror:
                mirror.execute("PRAGMA user_version").fetchone()
        mode = "?mode=ro" if journals else "?mode=ro&immutable=1"
        db = stack.enter_context(closing(sqlite3.connect(path.as_uri() + mode, uri=True, timeout=2)))
        db.execute("PRAGMA query_only=ON")
        yield db
    _check(files(root) == original, CHANGED)


def supported_version(db, maximum):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    _check(version >= 0, _INVALID)
    _check(version <= maximum, "This profile requires a newer Relay version.")


def check_profile(root, maximum):
    """Return the inspected file stamp for a final check before writable open."""
    original = files(root)
    try:
        with read_profile(root) as db:
            if db is not None:
                supported_version(db, maximum)
    except sqlite3.Error:
        raise ValueError(_INVALID) from None
    _check(files(root) == original, CHANGED)
    return original
