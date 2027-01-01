"""Read a bounded, explicitly selected snapshot under an existing PC folder grant."""
from hashlib import sha256
import os

import git_connection
import project_spaces
import projects
from desk import check
from repository_coding import _encoding, _path
from workspace_files import _errors, _folder, _regular


_CHANGED = "Selected sources changed. Inspect Git and select the files again."
_FIELDS = {"op", "root", "topic", "draft", "branch", "commit", "files"}
_LOCATOR = ("root", "topic", "draft")


_BUDGET = 24000
_BUDGET_ERROR = "Select no more than 24,000 source bytes."
_SOURCE_CHANGED = _CHANGED


def _file_stamp(info):
    if not _regular(info):
        raise ValueError("Choose existing regular Python files without links.")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _selected_stamps(root, paths):
    stamps = {}
    size = 0
    try:
        for path in paths:
            *parents, name = path.split("/")
            with _folder(root, parents, allow_drive=False) as folder:
                stamp = _file_stamp((folder / name).lstat())
            size += stamp[2]
            if size > _BUDGET:
                raise ValueError(_BUDGET_ERROR)
            stamps[path] = stamp
    except FileNotFoundError:
        raise ValueError(_SOURCE_CHANGED) from None
    return stamps


def _read_selected(root, path, expected, remaining):
    *parents, name = path.split("/")
    try:
        with _folder(root, parents, allow_drive=False) as folder:
            leaf = folder / name
            if _file_stamp(leaf.lstat()) != expected:
                raise ValueError(_SOURCE_CHANGED)
            with leaf.open("rb", buffering=0) as handle:
                opened = _file_stamp(os.fstat(handle.fileno()))
                # Windows can report different ctime values by path and handle.
                # Compare ctime within each interface, alongside the shared fields.
                if opened[:4] != expected[:4] or opened[2] > remaining:
                    raise ValueError(_SOURCE_CHANGED)
                raw = handle.read(opened[2])
                if len(raw) != opened[2] or _file_stamp(os.fstat(handle.fileno())) != opened:
                    raise ValueError(_SOURCE_CHANGED)
    except FileNotFoundError:
        raise ValueError(_SOURCE_CHANGED) from None
    try:
        _encoding(raw.decode("utf-8-sig"))
    except UnicodeError:
        raise ValueError("Choose UTF-8 Python files.") from None
    return raw


def _read_pass(root, stamps):
    sources = {}
    remaining = _BUDGET
    for path, stamp in stamps.items():
        raw = _read_selected(root, path, stamp, remaining)
        remaining -= len(raw)
        sources[path] = raw
    return sources


@_errors
def inspect(core, session, data):
    check(set(data) == _FIELDS and type(data["files"]) is list and 2 <= len(data["files"]) <= 4,
          "Choose two to four existing relative Python files.")
    paths = [_path(path) for path in data["files"]]
    check(len({path.casefold() for path in paths}) == len(paths), "Choose distinct Python files.")
    check(type(data["branch"]) is str and data["branch"] and type(data["commit"]) is str,
          "Inspect a repository on a branch with a commit.")
    locator = {key: data[key] for key in _LOCATOR}
    version = session.get("_version", 0)
    with core.lock:
        project_spaces.require_current(core, session, projects.OWNER, version)
        grant, root = git_connection._grant(core, session, locator)
        revision = grant.revision
        folder = root["path"]

        def repository():
            with _folder(folder, allow_drive=False) as directory:
                info = directory.stat()
                git = git_connection._inspect(folder)
                check(git["branch"] == data["branch"] and git["commit"] == data["commit"], _CHANGED)
                return info.st_dev, info.st_ino

        def revalidate():
            check(repository() == identity, _CHANGED)
            project_spaces.require_current(core, session, projects.OWNER, version)
            current, selected = git_connection._grant(core, session, locator)
            check(current is grant and selected is root, _CHANGED)
            grant.require(revision)

        identity = repository()
        stamps = _selected_stamps(folder, paths)
        selected = _read_pass(folder, stamps)
        revalidate()
        check(_selected_stamps(folder, paths) == stamps, _CHANGED)
        checked = _read_pass(folder, stamps)
        check(checked == selected and _selected_stamps(folder, paths) == stamps, _CHANGED)
        files = [{"path": path, "bytes": len(raw), "sha256": sha256(raw).hexdigest()}
                 for path, raw in checked.items()]
        revalidate()
        return {"kind": "observed_snapshot", "branch": data["branch"], "commit": data["commit"], "files": files}
