"""Named PC project attachments, kept outside the Personal and paired Files folder.

Only the catalog and stored jobs supply project keys. Request handlers must use
the session-bound functions below. Filenames are display labels, never paths.
"""
from hashlib import sha256
from itertools import islice
import json
import os
from pathlib import Path
import re
import secrets
import stat
import time
import unicodedata
from zipfile import BadZipFile

from desk import OFFICE, SIZES, TYPES, check, directory, new_name, numbered_name, safe_name, verify_zip
import project_spaces
from vision_images import IMAGE_TYPES, validate_image


_CHANGED = "This project file is unavailable or changed. Check the original and upload it again."
_INVALID = "Choose a file from the current project."
_PREVIOUS = "This previous source is unavailable or changed. Attach the intended file again."
_ID = re.compile(r"[0-9a-f]{24}")
_PRIOR_JOBS = """FROM jobs WHERE topic=? AND project=? AND actor=?
                 AND mode='chat' AND origin='desktop' AND state='done'"""
_QUOTA = 512 * 1024 * 1024


def migrate(db):
    """Within projects.migrate, after project_spaces.migrate."""
    # Old chat links contain filenames. Never resolve them to a different upload.
    # After deletion reserve only the project-specific hash of the normalized label.
    db.execute("""CREATE TABLE IF NOT EXISTS space_file_names (
        project TEXT NOT NULL REFERENCES project_spaces(id),
        label_hash TEXT NOT NULL, PRIMARY KEY(project,label_hash))""")
    db.execute("""CREATE TABLE IF NOT EXISTS space_files (
        id TEXT PRIMARY KEY, project TEXT NOT NULL, name TEXT NOT NULL,
        label_hash TEXT NOT NULL, sha256 TEXT NOT NULL, size INTEGER NOT NULL,
        ts REAL NOT NULL, fingerprint TEXT NOT NULL, UNIQUE(project,name),
        FOREIGN KEY(project,label_hash) REFERENCES space_file_names(project,label_hash))""")


def is_named(project):
    return isinstance(project, str) and re.fullmatch(r"space-[0-9a-f]{24}", project) is not None


def _named(core, project):
    check(is_named(project) and core.one("SELECT 1 FROM project_spaces WHERE id=?", project), _INVALID)


def _path(core, project, fid, *, create=False):
    check(is_named(project) and isinstance(fid, str) and re.fullmatch("[0-9a-f]{24}", fid), _INVALID)
    parent = directory(Path(core.desk.root))
    for component in ("ProjectFiles", project):
        parent = parent / component
        if create:
            parent.mkdir(exist_ok=True)
        directory(parent)
    return parent / (fid + ".blob")


def _fingerprint(path):
    st = path.lstat()
    check(stat.S_ISREG(st.st_mode) and st.st_nlink == 1
          and not getattr(st, "st_file_attributes", 0) & 1024 and 0 < st.st_size <= SIZES, _CHANGED)
    return json.dumps([st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns])


def _verified_path(core, row):
    path = _path(core, row["project"], row["id"])
    if _fingerprint(path) != row["fingerprint"]:
        _bytes(core, row)
    return path


def _lookup(core, project, name, file_id=None):
    _named(core, project)
    safe_name(name, TYPES)
    row = core.one("SELECT * FROM space_files WHERE project=? AND name=?", project, name)
    check(row and (file_id is None or row["id"] == file_id), _INVALID)
    return row


def _bytes(core, row):
    try:
        path = _path(core, row["project"], row["id"])
        fingerprint = _fingerprint(path)
        with path.open("rb") as src:
            opened = os.fstat(src.fileno())
            check(stat.S_ISREG(opened.st_mode) and opened.st_nlink == 1
                  and opened.st_size == row["size"] and os.path.samestat(opened, path.lstat()), _CHANGED)
            data = src.read(SIZES + 1)
        check(_fingerprint(_path(core, row["project"], row["id"])) == fingerprint, _CHANGED)
    except OSError:
        raise ValueError(_CHANGED) from None
    check(len(data) == row["size"] and sha256(data).hexdigest() == row["sha256"], _CHANGED)
    # Restoring the database and blobs can change file IDs and timestamps.
    # Refresh the metadata shortcut only for a byte-identical registered blob.
    if fingerprint != row["fingerprint"]:
        core.sql("""UPDATE space_files SET fingerprint=? WHERE project=? AND id=? AND sha256=?""",
                 fingerprint, row["project"], row["id"], row["sha256"])
        row["fingerprint"] = fingerprint
    return data


def listing(core, project):
    """Home inventory from the server-selected project. Ignore stray or replaced files."""
    with core.lock:
        _named(core, project)
        result = []
        for row in core.many("SELECT * FROM space_files WHERE project=? ORDER BY ts DESC", project):
            try:
                _verified_path(core, row)
            except (OSError, ValueError):
                continue
            result.append({key: row[key] for key in ("id", "name", "size", "ts")})
        return result


def stamp(core, project, name):
    """Cheap attachment identity for evidence polling. Cell reads still verify all bytes."""
    with core.lock:
        row = _lookup(core, project, name)
        _verified_path(core, row)
        return json.dumps([row["id"], row["sha256"]])


def read(core, project, name):
    """Trusted internal evidence lookup. Browser downloads use download() instead."""
    with core.lock:
        return _bytes(core, _lookup(core, project, name))


def _label(core, project, name):
    for n in range(200):
        label = safe_name(numbered_name(name, n) if n else name, TYPES)
        normalized = unicodedata.normalize("NFC", label).casefold()
        key = sha256((project + "\0" + normalized).encode()).hexdigest()
        added = core.sql("""INSERT INTO space_file_names(project,label_hash) VALUES(?,?)
                            ON CONFLICT(project,label_hash) DO NOTHING""", project, key)
        if added.rowcount:
            return label, key
    raise ValueError("Choose a different filename.")


def upload(core, session, project, version, name, content):
    """Validate the active PC scope and publish an exclusive, verified upload."""
    def authorize():
        project_spaces.require_current(core, session, project, version)

    return _receive(core, project, authorize, name, content)


def publish_report(core, project, authorize, name, content, record):
    """Keep the registered workbook and its report receipt in one transaction."""
    return _receive(core, project, authorize, name, content, record=record)


def read_published_report(core, project, name, file_id):
    return _bytes(core, _lookup(core, project, name, file_id))


def _receive(core, project, authorize, name, content, *, record=None):
    """Publish through the same quota and verification path after a checked write grant."""
    with core.lock:
        authorize()
        _named(core, project)
    name = new_name(name, upload=True)
    check(isinstance(content, bytes) and 0 < len(content) <= SIZES, "Use a nonempty file up to 8 MB.")
    ext = Path(name).suffix.lower()
    if ext in IMAGE_TYPES:
        validate_image(content, ext)
    if ext in OFFICE:
        try:
            verify_zip(content)
        except BadZipFile:
            raise ValueError("Choose a valid Office document.") from None
    with core.lock:
        created = None
        try:
            with core.db:
                core.sql("BEGIN IMMEDIATE")
                authorize()
                used = core.one("SELECT coalesce(sum(size),0) AS n FROM space_files WHERE project=?", project)
                check(used["n"] + len(content) <= _QUOTA, "Remove old files from this project before uploading more.")
                name, key = _label(core, project, name)
                fid = secrets.token_hex(12)
                path = _path(core, project, fid, create=True)
                with path.open("xb") as dest:
                    created = os.fstat(dest.fileno())
                    dest.write(content)
                    dest.flush()
                    os.fsync(dest.fileno())
                row = dict(id=fid, project=project, name=name, label_hash=key,
                           sha256=sha256(content).hexdigest(), size=len(content), ts=time.time(),
                           fingerprint=_fingerprint(path))
                _bytes(core, row)
                authorize()
                core.db.execute("""INSERT INTO space_files(id,project,name,label_hash,sha256,size,ts,fingerprint)
                    VALUES(:id,:project,:name,:label_hash,:sha256,:size,:ts,:fingerprint)""", row)
                if record is not None:
                    record(row)
            return name
        except BaseException:
            if created is not None:
                try:
                    path = _path(core, project, fid)
                    if os.path.samestat(created, path.lstat()):
                        path.unlink()
                except (OSError, ValueError):
                    pass
            raise


def download(core, session, project, version, name, file_id=None):
    """For downloads and thumbnails after the authenticated request body has arrived."""
    with core.lock:
        project_spaces.require_current(core, session, project, version)
        data = _bytes(core, _lookup(core, project, name, file_id))
        project_spaces.require_current(core, session, project, version)
        return data


def remove(core, session, project, version, name, file_id):
    """Only remove an unchanged file with its exact displayed name and inventory ID."""
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        project_spaces.require_current(core, session, project, version)
        check(isinstance(file_id, str) and file_id, _INVALID)
        row = _lookup(core, project, name, file_id)
        _bytes(core, row)
        project_spaces.require_current(core, session, project, version)
        import library_index
        library_index.invalidate(core,project,name)
        import learning
        learning.invalidate(core,project,name)
        import assistant_profiles
        assistant_profiles.invalidate(core,project,name)
        core.sql("DELETE FROM space_files WHERE project=? AND id=?", project, file_id)
        _verified_path(core, row).unlink()
        return {}


def _valid_id(value):
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _historical_sources(job):
    if not job:
        return []
    try:
        attached = json.loads(job["files"])
        context = json.loads(job["context"])
    except (ValueError, TypeError):
        return []
    rows = context.get("spaceFiles") if isinstance(context, dict) else None
    if not isinstance(rows, list) or not 1 <= len(rows) <= 4:
        return []
    if not all(isinstance(row, dict) and _valid_id(row.get("id"))
               and isinstance(row.get("name"), str) and isinstance(row.get("sha256"), str)
               and re.fullmatch(r"[0-9a-f]{64}", row["sha256"])
               and type(row.get("version")) is int for row in rows):
        return []
    names = [row["name"] for row in rows]
    if attached != names or len(set(names)) != len(rows) or len({row["id"] for row in rows}) != len(rows):
        return []
    try:
        for name in names:
            safe_name(name, TYPES)
    except ValueError:
        return []
    return rows


def _previous_source(core, project, actor, topic, turn, file_id):
    check(_valid_id(turn) and _valid_id(file_id), _PREVIOUS)
    job = core.one("SELECT files,context " + _PRIOR_JOBS + " AND id=?", topic, project, actor, turn)
    source = next((row for row in _historical_sources(job) if row["id"] == file_id), None)
    check(source, _PREVIOUS)
    return source


def _previous_inventory(core, project, source, *, read):
    try:
        row = _lookup(core, project, source["name"], source["id"])
        check(row["sha256"] == source["sha256"], _PREVIOUS)
        if read:
            _bytes(core, row)
        else:
            _verified_path(core, row)
    except (OSError, ValueError):
        raise ValueError(_PREVIOUS) from None
    return row


def previous_sources(core, session, project, data):
    """List or verify explicit source references within an authorized existing project Chat."""
    check(is_named(project) and isinstance(data, dict), _PREVIOUS)
    op = data.get("op")
    select = op == "select"
    fields = {"op", "topic", "workspaceVersion"}
    check((select and data.keys() == fields | {"turnId", "fileId"})
          or (op == "list" and data.keys() == fields), _PREVIOUS)
    topic, version = data["topic"], data["workspaceVersion"]
    check(_valid_id(topic) and type(version) is int and version == session.get("_version", 0), _PREVIOUS)
    with core.lock:
        project_spaces.require_current(core, session, project, version)
        check(core.topic_allowed(topic, project), _PREVIOUS)
        actor = session["id"]
        response = dict(topic=topic, workspaceVersion=version)
        if select:
            turn, file_id = data["turnId"], data["fileId"]
            source = _previous_source(core, project, actor, topic, turn, file_id)
            _previous_inventory(core, project, source, read=True)
            response.update(turnId=turn, fileId=file_id, name=source["name"])
        else:
            sources = []
            jobs = core.many("SELECT id,files,context " + _PRIOR_JOBS
                             + " AND files!='[]' ORDER BY created DESC,rowid DESC LIMIT 100", topic, project, actor)
            records = ((job["id"], row) for job in jobs for row in _historical_sources(job))
            for turn, row in islice(records, 16):
                try:
                    _previous_inventory(core, project, row, read=False)
                except ValueError:
                    available = False
                else:
                    available = True
                sources.append(dict(turnId=turn, fileId=row["id"], name=row["name"], available=available))
            response["sources"] = sources
        project_spaces.require_current(core, session, project, version)
        return response


def _selected_previous(core, session, project, topic, names, refs):
    check(type(refs) is list and len(refs) <= len(names), _PREVIOUS)
    check(not refs or _valid_id(topic), _PREVIOUS)
    selected = {}
    for ref in refs:
        check(type(ref) is dict and ref.keys() == {"turnId", "fileId"}, _PREVIOUS)
        source = _previous_source(core, project, session["id"], topic, ref["turnId"], ref["fileId"])
        name = source["name"]
        check(name in names and name not in selected, _PREVIOUS)
        selected[name] = source
    return selected


def snapshot(core, session, project, version, names, *, topic=None, previous=None):
    """Bind these rows to job.context.spaceFiles at submission, never accept client rows."""
    with core.lock:
        project_spaces.require_current(core, session, project, version)
        _named(core, project)
        check(isinstance(names, list) and len(names) <= 4 and all(isinstance(n, str) for n in names)
              and len(set(names)) == len(names), _INVALID)
        selected = _selected_previous(core, session, project, topic, names, previous) if previous is not None else {}
        result = []
        for name in names:
            if name in selected:
                row = _previous_inventory(core, project, selected[name], read=True)
            else:
                row = _lookup(core, project, name)
                _bytes(core, row)
            result.append(dict(id=row["id"], name=name, sha256=row["sha256"], version=version))
        project_spaces.require_current(core, session, project, version)
        return result


class SpaceDesk:
    """Read-only model adapter for exactly the submitted Chat attachments."""
    def __init__(self, core, job):
        context = job["context"]
        rows = context.get("spaceFiles", [])
        check(job["mode"] == "chat" and job["origin"] == "desktop" and not context.get("targets")
              and "revision" not in context and isinstance(rows, list) and len(rows) <= 4
              and all(isinstance(row, dict) and isinstance(row.get("name"), str)
                      and isinstance(row.get("id"), str) and type(row.get("version")) is int for row in rows)
              and [row["name"] for row in rows] == job["files"], _INVALID)
        self.core = core
        self.project = job["project"]
        self.session = {"id": job["actor"]}
        self.expected = {row["name"]: dict(row) for row in rows}
        check(len(self.expected) == len(rows) and core.desktop_session(job["actor"]), _INVALID)
        _named(core, self.project)

    def read(self, name):
        check(isinstance(name, str) and name in self.expected, _INVALID)
        row = self.expected[name]
        raw = download(self.core, self.session, self.project, row["version"], name, row["id"])
        check(sha256(raw).hexdigest() == row.get("sha256"), _CHANGED)
        return raw

    def listing(self, flow=False):
        return []

    def proposal(self, kind, args):
        raise ValueError("Project Chat can only read the files you attach.")
