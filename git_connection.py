"""Read local Git branch pointers from one existing, explicitly granted PC folder.

No Git executable, repository discovery, object lookup, configuration, remote,
hook or symbolic path resolution. IDs describe refs, not verified commit objects.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import stat
import time

from desk import check
import workspace_files as fs


MAX_REFS = 80
MAX_VISITS = 512
MAX_PACKED = 1024 * 1024
_MAX_DEPTH = 8
_ACCESS = "Choose a folder explicitly granted to this chat on your signed-in PC."
_LAYOUT = "Choose an ordinary local repository with a .git directory. Linked worktrees, submodules and reftables are unsupported."
_INVALID = "Unsupported or incomplete Git metadata. Finish any Git operation and retry."
_LARGE = "This repository exceeds the local branch preview limits."
_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


def _grant(core, session, data):
    owner = session.get("id") if isinstance(session, dict) else None
    check(isinstance(owner, str) and core.desktop_session(owner), _ACCESS)
    check(isinstance(data, dict) and set(data) <= {"root", "topic", "draft"}, _ACCESS)
    topic, draft = data.get("topic"), data.get("draft")
    check(topic in ("", None) or isinstance(topic, str), _ACCESS)
    if topic:
        check(draft in ("", None) and re.fullmatch("[0-9a-f]{24}", topic)
              and core.topic_allowed(topic, "owner"), _ACCESS)
    else:
        check(isinstance(draft, str) and re.fullmatch("[0-9a-f]{24}", draft), _ACCESS)
        topic = "draft-" + draft
    grant = core.grants.get((owner, topic))
    check(grant is not None, _ACCESS)
    root = grant.root(data.get("root"))
    check(root.get("full") is False, _ACCESS)
    return grant, root


def _branch(name):
    # Branch names are display values only. Never join a string from HEAD or
    # packed-refs to a filesystem path, even after validating it.
    check(0 < len(name) <= 255 and name.isprintable() and not name.startswith("-")
          and ".." not in name and "@{" not in name and not re.search(r"[ ~^\[]", name)
          and all(fs._valid(part) and not part.startswith(".") and not part.endswith(".lock")
                  for part in name.split("/")), _INVALID)
    return name


def _oid(value):
    check(_OID.fullmatch(value) and value.strip("0"), _INVALID)
    return value


@contextmanager
def _pin(path):
    # Deny rename/delete while the Windows file is checked and read. Open
    # reparse points themselves and never recall offline file content.
    if os.name != "nt":
        yield
        return
    handle = fs._kernel.CreateFileW(str(path), 0x80, 1, None, 3, 0x00300000, None)
    if handle == fs.wt.HANDLE(-1).value:
        raise fs.ctypes.WinError(fs.ctypes.get_last_error())
    try:
        yield
    finally:
        fs._kernel.CloseHandle(handle)


def _read(path, limit=1024):
    with _pin(path):
        info = path.lstat()
        check(fs._regular(info) and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_OFFLINE,
              _INVALID)
        check(info.st_size <= limit, _LARGE)
        raw, size = fs._read(path, limit)
        check(len(raw) == size, _INVALID)
    return raw.decode("utf-8").removesuffix("\n").removesuffix("\r")


def _packed(folder):
    result = {}
    try:
        text = _read(folder / "packed-refs", MAX_PACKED)
    except FileNotFoundError:
        return result
    check(text.count("\n") < 20_000, _LARGE)
    for line in text.splitlines():
        if not line or line.startswith(("#", "^")):
            continue
        value, space, ref = line.partition(" ")
        check(space and ref.startswith("refs/"), _INVALID)
        if ref.startswith("refs/heads/"):
            branch = _branch(ref[len("refs/heads/"):])
            check(branch not in result, _INVALID)
            result[branch] = _oid(value)
    return result


def _loose(folder, refs):
    # Scan only refs/heads, with bounded depth and visit count. A matching
    # loose branch takes precedence over an older packed value.
    visits = 0

    def walk(parts):
        nonlocal visits
        check(len(parts) <= _MAX_DEPTH, _LARGE)
        with fs._folder(folder, ["refs", "heads", *parts]) as current, os.scandir(current) as items:
            for item in items:
                visits += 1
                check(visits <= MAX_VISITS, _LARGE)
                branch = _branch("/".join([*parts, item.name]))
                info = item.stat(follow_symlinks=False)
                check(fs._plain(info), _INVALID)
                if stat.S_ISDIR(info.st_mode):
                    walk([*parts, item.name])
                else:
                    # Windows DirEntry does not provide a reliable link count.
                    # _read checks the actual file and its opened handle.
                    check(stat.S_ISREG(info.st_mode), _INVALID)
                    refs[branch] = _oid(_read(current / item.name))

    walk([])


def _inspect(root):
    try:
        with fs._folder(root, allow_drive=False) as base:
            info = (base / ".git").lstat()
            check(stat.S_ISDIR(info.st_mode) and fs._plain(info), _LAYOUT)
        with fs._folder(root, [".git"], allow_drive=False) as folder:
            for unsupported in ("commondir", "reftable"):
                try:
                    (folder / unsupported).lstat()
                except FileNotFoundError:
                    continue
                raise ValueError(_LAYOUT)
            head = _read(folder / "HEAD")
            branch = None
            if head.startswith("ref: refs/heads/"):
                branch = _branch(head[len("ref: refs/heads/"):])
            else:
                _oid(head)
            refs = _packed(folder)
            _loose(folder, refs)
            check(_read(folder / "HEAD") == head, _INVALID)
    except (FileNotFoundError, NotADirectoryError):
        raise ValueError(_LAYOUT) from None
    except (OSError, UnicodeError):
        raise ValueError("Could not read Git metadata. Check local access and UTF-8 branch names.") from None
    names = sorted(refs, key=lambda name: (name != branch, name))
    return dict(branch=branch, detached=branch is None, commit=head if branch is None else refs.get(branch),
                refs=[dict(name=name, commit=refs[name]) for name in names[:MAX_REFS]],
                truncated=len(names) > MAX_REFS)


def inspect_repository(core, session, data):
    """Inspect just the root ID in the caller's own topic or draft. Keep no cache."""
    with core.lock:
        grant, root = _grant(core, session, data)
        revision = grant.revision
        result = _inspect(root["path"])
        current, selected = _grant(core, session, data)
        check(current is grant and selected is root, _ACCESS)
        grant.require(revision)
        return dict(id=root["id"], kind="git", project="owner", capability="read",
                    target=Path(root["path"]).name, last_access=time.time(), **result)
