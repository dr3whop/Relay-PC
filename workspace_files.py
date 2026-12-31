"""Filesystem operations beneath a grant already authorized by Relay."""
from contextlib import contextmanager, ExitStack
from datetime import datetime
from functools import wraps
from hashlib import sha256
from heapq import nsmallest
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
from threading import Lock
from zipfile import BadZipFile

from desk import BAD, OFFICE, RESERVED, SIZES, check, verify_zip


_writes = Lock()
_changed = "This file changed after review. Reload it and review the new version before saving."
_exists = "A file with this name already exists. Choose a new name or review an edit instead."

if os.name == "nt":
    import ctypes
    from ctypes import wintypes as wt

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel.GetDriveTypeW.argtypes = [wt.LPCWSTR]
    _kernel.CreateFileW.argtypes = [
        wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE
    ]
    _kernel.CreateFileW.restype = wt.HANDLE
    _kernel.CloseHandle.argtypes = [wt.HANDLE]
    _kernel.ReplaceFileW.argtypes = [
        wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, wt.LPVOID, wt.LPVOID
    ]
    _kernel.ReplaceFileW.restype = wt.BOOL


def _errors(func):
    @wraps(func)
    def wrapped(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except FileNotFoundError as exc:
            raise ValueError("The file or folder is missing. Refresh the folder and try again.") from exc
        except FileExistsError as exc:
            raise ValueError(_exists) from exc
        except PermissionError as exc:
            raise ValueError("Access was denied. Check permissions or close the file in other apps.") from exc
        except BadZipFile as exc:
            raise ValueError("The selected Office file is damaged or is not an Office document.") from exc
        except OSError as exc:
            raise ValueError("Could not access the file or folder. Check the drive, name and available space.") from exc
    return wrapped


def _valid(part):
    # Keep all extensions, dotfiles and extensionless files. Reject Windows
    # device names even when there is no extension, and alternate data streams.
    return (bool(part) and not part.endswith((" ", ".")) and not BAD.search(part)
            and not RESERVED.match(part + ".") and len(part.encode("utf-16-le")) <= 510)


def _parts(rel, allow_empty=False):
    check(isinstance(rel, str), "Choose a file or folder within the granted folder.")
    if not rel and allow_empty:
        return []
    parts = rel.replace("\\", "/").split("/")
    check(all(_valid(p) for p in parts), "Use a relative path inside the granted folder without drive names or '..'.")
    return parts


def _plain(info):
    return not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


def _regular(info):
    return stat.S_ISREG(info.st_mode) and _plain(info) and info.st_nlink == 1


@contextmanager
def _folder(root, parts=(), *, allow_drive=True, create=False, pinned_root=None):
    check(isinstance(root, (str, Path)), "Choose an existing local folder.")
    path = Path(root)
    check(path.is_absolute() and not str(root).replace("\\", "/").startswith("//"),
          "Choose an absolute folder on a local drive.")
    check(allow_drive or path != Path(path.anchor), "Select a folder or explicitly grant the whole drive.")
    check(all(_valid(p) for p in path.parts[1:]), "Choose a local path without '..' or Windows device names.")
    here = Path(path.anchor)
    if os.name == "nt":
        check(_kernel.GetDriveTypeW(str(here)) in (2, 3, 5, 6), "Choose a local drive, not a network share.")
    # In the Windows offline trial the parent holds every handle from the
    # drive to the disposable root. The AppContainer pins the rest, including
    # that root itself. Normal grants always start at the drive.
    if pinned_root is not None:
        check(isinstance(pinned_root, Path) and pinned_root.is_absolute()
              and path.is_relative_to(pinned_root) and pinned_root.resolve(strict=True)==pinned_root,
              "This folder is outside the pinned test directory.")
        here = pinned_root.parent
    with ExitStack() as handles:
        for part in (*path.relative_to(here).parts, *parts):
            here /= part
            if create:
                here.mkdir(exist_ok=True)
            if os.name == "nt":
                # FILE_TRAVERSE, share read/write but deny deletion while pinned.
                # BACKUP_SEMANTICS | OPEN_REPARSE_POINT opens the directory itself.
                handle = _kernel.CreateFileW(str(here), 0x20, 3, None, 3, 0x02200000, None)
                if handle == wt.HANDLE(-1).value:
                    raise ctypes.WinError(ctypes.get_last_error())
                handles.callback(_kernel.CloseHandle, handle)
            info = here.lstat()
            check(stat.S_ISDIR(info.st_mode) and _plain(info),
                  "Choose a local folder without symbolic links or junctions.")
        yield here


@_errors
def directory_root(path: str, allow_drive=False) -> str:
    check(isinstance(path, str), "Choose an existing local folder.")
    with _folder(path, allow_drive=allow_drive) as root:
        return str(root)


@_errors
def browse(root: str, rel: str = "", offset=0, search="") -> list[dict]:
    """Return up to 400 visible entries plus one lookahead row for pagination."""
    check(type(offset) is int and offset >= 0 and isinstance(search, str), "Invalid folder search or page.")
    parts = _parts(rel, allow_empty=True)
    query = search.casefold()

    def entries(folder):
        for item in folder.iterdir():
            name = item.name
            try:
                if query not in name.casefold() or not _valid(name):
                    continue
                info = item.lstat()
                is_dir = stat.S_ISDIR(info.st_mode) and _plain(info)
                if not is_dir and not _regular(info):
                    continue
            except (OSError, ValueError):
                continue  # inaccessible entry or removed during the listing
            yield dict(name=name, path="/".join([*parts, name]), directory=is_dir,
                       size=0 if is_dir else info.st_size)

    with _folder(root, parts) as folder:
        return nsmallest(offset + 401, entries(folder),
                         key=lambda item: (not item["directory"], item["name"].casefold(), item["name"]))[offset:]


def _read(path, limit, full=False, offset=0):
    before = path.lstat()
    check(_regular(before), "Choose a regular file without symbolic links, junctions or hard links.")
    if full:
        check(before.st_size <= limit, "Only a preview is available for files larger than 8 MB.")
    with path.open("rb") as src:
        opened = os.fstat(src.fileno())
        check(_regular(opened) and os.path.samestat(before, opened), _changed)
        position = min(offset, before.st_size)
        src.seek(position)
        raw = src.read(limit)
        final = os.fstat(src.fileno())
        check((before.st_size, before.st_mtime_ns) == (final.st_size, final.st_mtime_ns)
              and _regular(final) and len(raw) == min(limit, before.st_size - position), _changed)
    if full and path.suffix.lower() in OFFICE:
        verify_zip(raw)
    return raw, before.st_size


@_errors
def preview(root: str, rel: str, limit=65536, offset=0) -> tuple[bytes, int]:
    check(type(limit) is int and 0 <= limit <= SIZES, "Invalid preview size.")
    check(type(offset) is int and offset >= 0, "Invalid preview offset.")
    *parts, name = _parts(rel)
    with _folder(root, parts) as parent:
        return _read(parent / name, limit, offset=offset)


@_errors
def read(root: str, rel: str) -> bytes:
    *parts, name = _parts(rel)
    with _folder(root, parts) as parent:
        return _read(parent / name, SIZES, full=True)[0]


def _require_absent(target):
    try:
        target.lstat()
    except FileNotFoundError:
        return
    raise ValueError(_exists)


@_errors
def validate_new(root: str, rel: str) -> str:
    """Check the proposed name and parent, without creating anything."""
    *parts, name = _parts(rel)
    with _folder(root, parts) as parent:
        _require_absent(parent / name)
    return "/".join([*parts, name])


def _write(stream, raw):
    stream.write(raw)
    stream.flush()
    os.fsync(stream.fileno())


def _backup(backup_root, name, original):
    with _folder(backup_root, create=True) as folder:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = folder / f"{stamp}-{secrets.token_hex(6)}-{name[:80]}.bak"
        stream = backup.open("xb")
        try:
            with stream:
                _write(stream, original)
        except Exception:
            backup.unlink(missing_ok=True)
            raise
        return backup.name


@_errors
def commit(root: str, rel: str, raw: bytes, expected: str, backup_root: Path, *, before_replace=None) -> str:
    """Create only when absent, or replace a reviewed revision with a backup.

    The optional before_replace hook receives the backup basename (empty on create).
    Raising from the hook stops publication and keeps any completed backup.
    """
    *parts, name = _parts(rel)
    check(isinstance(raw, bytes) and len(raw) <= SIZES, "Save a file no larger than 8 MB.")
    check(isinstance(expected, str) and (not expected or re.fullmatch("[0-9a-f]{64}", expected)),
          "Invalid file revision. Review the file again.")
    if Path(name).suffix.lower() in OFFICE:
        verify_zip(raw)
    with _writes, _folder(root, parts) as parent:
        target = parent / name
        if not expected:
            _require_absent(target)
        stage = tempfile.NamedTemporaryFile(dir=parent, prefix=".relay-", suffix=".tmp", delete=False)
        temp = Path(stage.name)
        try:
            with stage:
                _write(stage, raw)
            if not expected:
                if before_replace is not None:
                    before_replace("")
                # os.replace would clobber a file created since review.
                if os.name == "nt":
                    os.rename(temp, target)
                else:
                    os.link(temp, target)
                return ""
            original, _ = _read(target, SIZES, full=True)
            check(sha256(original).hexdigest() == expected, _changed)
            backup = _backup(backup_root, name, original)
            if before_replace is not None:
                before_replace(backup)
            check(_read(target, SIZES, full=True)[0] == original, _changed)
            if os.name == "nt":
                # Preserve the original Windows permissions and named streams.
                # Do not ignore metadata errors or recreate a removed target.
                if not _kernel.ReplaceFileW(str(target), str(temp), None, 0, None, None):
                    raise ctypes.WinError(ctypes.get_last_error())
            else:
                os.replace(temp, target)
            return backup
        finally:
            temp.unlink(missing_ok=True)
