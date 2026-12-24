"""Confirm and delete one version of a file in Personal Relay Files."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import time

from desk import check, safe_name, RENDER_TYPES, SIZES
import music_jobs
import project_spaces
import projects
from vision_images import IMAGE_TYPES
import workspace_files as files


_STALE="This file changed or is missing. Refresh Files and check it again."
_BUSY="A task is using this file. Finish or stop the task before deleting it."


def _version(core,actor,name,path):
    info=path.lstat()
    record=core.one("SELECT id,name,revision,project,sha256 FROM artifacts WHERE normalized=?",name.casefold())
    check(files._regular(info) and info.st_size<=music_jobs.file_limit(record),_STALE)
    check(not record or (record["name"]==name and projects.allowed(projects.OWNER,record["project"])),_STALE)
    # Hash unregistered copies as bytes. Listing must not unpack Office documents.
    digest=record.get("sha256")
    if not digest:
        raw,size=files._read(path,SIZES)
        check(len(raw)==size==info.st_size,_STALE)
        digest=sha256(raw).hexdigest()
    fields=[actor,name,record.get("id"),record.get("revision"),digest,info.st_dev,info.st_ino,
            info.st_ctime_ns,info.st_mtime_ns,info.st_size]
    return sha256(json.dumps(fields).encode()).hexdigest(),info,digest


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
