"""List media and verify explicit file revisions in Personal Relay Files."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import time

from desk import check, safe_name, RENDER_TYPES, SIZES
import music_jobs
import project_spaces
import projects
from vision_images import IMAGE_TYPES
import workspace_files as files


_GALLERY_VIDEO = {".mp4", ".webm"}
_GALLERY_OFFICE = {".docx", ".pptx", ".xlsx", ".pdf"}
_GALLERY_MAX_VIDEO = 256 * 1024 * 1024


def _gallery_kind(name):
    suffix = Path(name).suffix.lower()
    if suffix in IMAGE_TYPES:
        return "images"
    if suffix in _GALLERY_VIDEO:
        return "video"
    if suffix in {".wav", ".mp3"}:
        return "audio"
    if suffix in _GALLERY_OFFICE:
        return "office"
    if (suffix in {".stl", ".3mf"} or
            suffix == ".json" and "print studio" in name.casefold()):
        return "printing"
    return None


def gallery(core, session, project):
    """Return bounded media metadata for the authenticated PC's selected project."""
    import space_files

    with core.lock:
        workspace = project_spaces.gallery_project(core, session, project)
        listing = space_files.listing(core, project) if space_files.is_named(project) else core.desk.listing()
        rows = []
        for item in listing:
            name = item["name"]
            kind = _gallery_kind(name)
            if not kind or (project == projects.OWNER and not projects.can_read(core, name, project)):
                continue
            if item["size"] > SIZES:
                if project != projects.OWNER:
                    continue
                record = core.one("SELECT name,project,sha256 FROM artifacts WHERE normalized=?", name.casefold())
                if kind == "video":
                    if not _large_video(record, name) or item["size"] > _GALLERY_MAX_VIDEO:
                        continue
                elif kind != "audio" or item["size"] > music_jobs.file_limit(record):
                    continue
            rows.append(item | {"kind": kind})
            if len(rows) >= 36:
                break
        if project == projects.OWNER:
            _gallery_revisions(core, session["id"], workspace["version"], rows)
        return {"project": workspace, "items": rows}


def _large_video(record, name):
    return (record and record["name"] == name and projects.allowed(projects.OWNER, record["project"])
            and Path(name).suffix.lower() in _GALLERY_VIDEO and bool(record.get("sha256")))


def download_personal_video(core, name):
    """Allow a bounded, verified large preview only for a registered Personal render."""
    with core.lock:
        safe_name(name, _GALLERY_VIDEO)
        record = core.one("SELECT name,project,sha256 FROM artifacts WHERE normalized=?", name.casefold())
        if not _large_video(record, name):
            return projects.read(core, name, projects.OWNER)
        with files._folder(core.desk.files) as folder:
            raw = files._read(folder / name, _GALLERY_MAX_VIDEO, full=True)[0]
            check(sha256(raw).hexdigest() == record["sha256"], _STALE)
            return raw


_STALE="This file changed or is missing. Refresh Files and check it again."
_BUSY="A task is using this file. Finish or stop the task before deleting it."


def _record(core, name):
    record = core.one("SELECT id,name,revision,project,sha256 FROM artifacts WHERE normalized=?", name.casefold())
    check(not record or (record["name"] == name and projects.allowed(projects.OWNER, record["project"])), _STALE)
    return record


def _gallery_limit(record, name):
    return _GALLERY_MAX_VIDEO if _large_video(record, name) else music_jobs.file_limit(record)


def _revision(actor, name, record, info, digest, gallery_version, *, workspace=False):
    fields = [actor, name, record.get("id"), record.get("revision"), digest, info.st_dev, info.st_ino,
              info.st_ctime_ns, info.st_mtime_ns, info.st_size]
    if gallery_version is not None:
        fields.extend(("workspace" if workspace else "gallery", projects.OWNER, gallery_version))
    return sha256(json.dumps(fields).encode()).hexdigest()


def _version(core, actor, name, path, *, gallery_version=None):
    info = path.lstat()
    record = _record(core, name)
    limit = music_jobs.file_limit(record) if gallery_version is None else _gallery_limit(record, name)
    check(files._regular(info) and info.st_size <= limit, _STALE)
    # Hash unregistered copies as bytes. Listing must not unpack Office documents.
    digest = record.get("sha256")
    if not digest:
        raw, size = files._read(path, SIZES)
        check(len(raw) == size == info.st_size, _STALE)
        digest = sha256(raw).hexdigest()
    return _revision(actor, name, record, info, digest, gallery_version), info, digest


def _gallery_revisions(core, actor, version, rows):
    if not rows:
        return
    with files._folder(core.desk.files) as folder:
        for row in rows:
            try:
                name = safe_name(row["name"], RENDER_TYPES)
                token, info, _ = _version(core, actor, name, folder / name, gallery_version=version)
                if (info.st_size, info.st_mtime) == (row["size"], row["ts"]):
                    row["downloadRevision"] = token
            except (OSError, ValueError):
                continue


def _revision_read(path, limit, *, full):
    before = path.lstat()
    check(files._regular(before) and before.st_size <= limit, _STALE)
    raw, size = files._read(path, limit, full=full)
    after = path.lstat()
    check(files._regular(after) and os.path.samestat(before, after)
          and len(raw) == size == before.st_size == after.st_size
          and before.st_mtime_ns == after.st_mtime_ns and before.st_ctime_ns == after.st_ctime_ns,
          _STALE)
    return before, raw


def mark_workspace_downloads(core, session, version, rows):
    """Bind Workspace rows to their current bytes without changing upload or deletion receipts."""
    if not rows:
        return
    with core.lock, files._folder(core.desk.files) as folder:
        project_spaces.require_current(core, session, projects.OWNER, version)
        for row in rows:
            try:
                name = safe_name(row["name"], RENDER_TYPES)
                record = _record(core, name)
                info, raw = _revision_read(folder / name, _gallery_limit(record, name), full=False)
                if (info.st_size, info.st_mtime) == (row["size"], row["ts"]):
                    row["workspaceRevision"] = _revision(
                        session["id"], name, record, info, sha256(raw).hexdigest(), version, workspace=True,
                    )
            except (OSError, ValueError):
                continue
        project_spaces.require_current(core, session, projects.OWNER, version)


def download_gallery_revision(core, session, version, name, revision):
    return download_personal_revision(core, session, version, name, revision, gallery=True)


@files._errors
def download_personal_revision(core, session, version, name, revision, *, gallery=False):
    """Verify the exact returned bytes against a Personal file selection."""
    check(type(revision) is str and re.fullmatch(r"[0-9a-f]{64}", revision), _STALE)
    name = safe_name(name, RENDER_TYPES)
    check(not gallery or _gallery_kind(name), _STALE)
    with core.lock:
        project_spaces.require_current(core, session, projects.OWNER, version)
        record = _record(core, name)
        with files._folder(core.desk.files) as folder:
            info, raw = _revision_read(folder / name, _gallery_limit(record, name), full=True)
            digest = sha256(raw).hexdigest()
            if gallery:
                check(not record.get("sha256") or digest == record["sha256"], _STALE)
            check(_revision(session["id"], name, record, info, digest, version, workspace=not gallery)
                  == revision, _STALE)
        project_spaces.require_current(core, session, projects.OWNER, version)
        return raw


def mark(core,actor,items):
    """Expose only an opaque, session-bound version. Listing a file never deletes it."""
    for item in items:
        name=item["name"]
        try:
            safe_name(name,RENDER_TYPES)
            item["mediaVersion"]=_version(core,actor,name,core.desk.files/name)[0]
        except (OSError,ValueError):
            continue


@contextmanager
def _opened(path):
    if os.name!="nt":
        with path.open("rb") as stream:
            yield stream
        return
    import ctypes
    import msvcrt
    from ctypes import wintypes
    # Request read + delete, deny write/rename, and open the reparse point itself.
    handle=files._kernel.CreateFileW(str(path),0x80010000,1,None,3,0x00200000,None)
    if handle==wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd=msvcrt.open_osfhandle(handle,os.O_RDONLY|os.O_BINARY)
    except BaseException:
        files._kernel.CloseHandle(handle)
        raise
    with os.fdopen(fd,"rb") as stream:
        yield stream


def _delete(stream,path,info):
    if os.name!="nt":
        current=path.lstat()
        check(files._regular(current) and os.path.samestat(info,current),_STALE)
        path.unlink()
        return
    import ctypes
    import msvcrt
    from ctypes import wintypes
    # FileDispositionInfo applies to the exact verified handle on close.
    set_info=files._kernel.SetFileInformationByHandle
    set_info.argtypes=[wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD]
    set_info.restype=wintypes.BOOL
    flag=ctypes.c_ubyte(1)
    if not set_info(msvcrt.get_osfhandle(stream.fileno()),4,ctypes.byref(flag),ctypes.sizeof(flag)):
        raise ctypes.WinError(ctypes.get_last_error())


def _unlink_references(core,name):
    """Keep completed text and render receipts, never point an old turn at a new upload."""
    import assistant_profiles
    import learning
    import library_index
    key=name.casefold()
    # After an interruption a published copy can exist before jobs.output is set.
    for table in ("comfy_jobs","document_operations","workbook_operations"):
        check(not core.one(f"SELECT 1 FROM {table} WHERE output=? COLLATE NOCASE AND state='publishing'",name),_BUSY)
    for table in ("image_masks","analysis_exports"):
        check(not core.one(f"""SELECT 1 FROM {table} WHERE state='publishing'
                               AND (source=? COLLATE NOCASE OR output=? COLLATE NOCASE)""",name,name),_BUSY)
    for job in core.many("""SELECT id,files,output,state FROM jobs WHERE project IN ('owner','legacy')
                            AND (files<>'[]' OR output<>'')"""):
        source=json.loads(job["files"])
        keep=[f for f in source if f.casefold()!=key]
        output=job["output"] or ""
        if source==keep and output.casefold()!=key:
            continue
        check(job["state"] in ("done","cancelled","failed") and core.running!=job["id"],_BUSY)
        if output.casefold()==key:
            output=""
        core.sql("""UPDATE jobs SET files=?,output=?,modified=?,
                    context=json_set(context,'$.removedMedia',1) WHERE id=?""",
                 json.dumps(keep),output,time.time(),job["id"])
        if Path(name).suffix.lower() in IMAGE_TYPES:
            core.sql("UPDATE jobs SET context=json_set(context,'$.removedFrame',1) WHERE id=?",job["id"])
    for module in (library_index,learning,assistant_profiles):
        module.invalidate(core,projects.OWNER,name)
    core.sql("DELETE FROM crop_sources WHERE project='owner' AND name=?",name)
    core.sql("DELETE FROM image_masks WHERE output=? AND state='saved'",name)
    core.sql("DELETE FROM artifacts WHERE normalized=? AND project IN ('owner','legacy')",key)


@files._errors
def remove(core,session,version,data):
    check(data.keys()=={"name","version"} and type(data["version"]) is str,_STALE)
    name=safe_name(data["name"],RENDER_TYPES)
    with core.lock,core.db,files._folder(core.desk.files) as folder:
        project_spaces.require_current(core,session,projects.OWNER,version)
        core.sql("BEGIN IMMEDIATE")
        check(any(p.name==name for p in folder.iterdir()),_STALE)
        path=folder/name
        token,info,digest=_version(core,session["id"],name,path)
        check(token==data["version"],_STALE)
        with _opened(path) as stream:
            opened=os.fstat(stream.fileno())
            check(files._regular(opened) and os.path.samestat(info,opened)
                  and sha256(stream.read(info.st_size+1)).hexdigest()==digest,_STALE)
            _unlink_references(core,name)
            project_spaces.require_current(core,session,projects.OWNER,version)
            _delete(stream,path,info)
        talk=core.talk_session
        if talk and talk.frame==name:
            talk.frame=""
    return {}
