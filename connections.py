"""PC-only registry of local capabilities and read-only mail and calendar previews.

No source path, credential, attachment, or raw file is persisted. A connection
is immutable. A changed export needs a disconnect and a fresh import.
"""
from contextlib import contextmanager, suppress
from http.client import HTTPException
from importlib.util import find_spec
import json
import os
import re
import secrets
import time
import unicodedata

from desk import check, safe_name
import snapshots


MAX_CONNECTIONS = 20
MAX_CACHED_BYTES = 2 * 1024 * 1024
_ID = re.compile(r"[0-9a-f]{24}")
_FIELDS = ("id,project,kind,format,target,capability,imported,last_access,revision,"
           "entry_count AS count,truncated")
_MISSING = "This connection is unavailable. Refresh Connections."
_CHANGED = "This connection changed. Refresh Connections and try again."

_OPTIONAL_TOOLS = {
    "markitdown": "MarkItDown",
    "pyperclip": "pyperclip",
    "faster_whisper": "Faster-Whisper",
    "chromadb": "ChromaDB",
    "playwright": "Playwright",
    "psutil": "psutil",
}
_PROBE_TIMEOUT = .25
_PROBE_ERRORS = (ValueError, OSError, HTTPException, RecursionError)


def _package_status(module, label):
    try:
        installed = find_spec(module) is not None
    except (ImportError, OSError, ValueError):
        installed = None
    status = {True: "installed", False: "installable", None: "unknown"}[installed]
    return dict(label=label, installed=installed, active=None,
                ready=False if installed is False else None, status=status)


def _service_status(label, detect_install, probe, *, enabled=True):
    installed = False
    with suppress(*_PROBE_ERRORS):
        installed = bool(detect_install())
    active, ready = False, False
    if enabled:
        with suppress(*_PROBE_ERRORS):
            active, ready = probe()
    status = ("disabled" if not enabled else "active" if active else
              "installed" if installed else "unavailable")
    return dict(label=label, installed=installed or active, active=active,
                ready=ready, status=status)


def get_capability_status_report(core):
    """On-demand PC inventory. Packages are discovered without importing them.

    Service probes use read-only loopback requests with short socket timeouts.
    Readiness describes the service, and does not verify a generation job.
    Call outside the worker lock. Nothing is stored, launched or provisioned.
    """
    import ace_music
    import comfy_runtime
    import model_choices

    def comfy_probe():
        comfy_runtime._probe(_PROBE_TIMEOUT)
        return True, True

    def ace_probe():
        if not ace_music._identity(_PROBE_TIMEOUT):
            return False, False
        with suppress(*_PROBE_ERRORS):
            config = ace_music._call("service/config", timeout=_PROBE_TIMEOUT)
            if config.get("model") == "flash" and not (config.get("audiocpp") or config.get("upstream-port")):
                info = ace_music._call("info", timeout=_PROBE_TIMEOUT)
                return True, info.get("readiness") == "ready" and not (info.get("busy") or info.get("queued"))
        return True, False

    media_enabled = not (core.offline or os.getenv("RELAY_OFFLINE") == "1")
    return {
        "tools": {module: _package_status(module, label) for module, label in _OPTIONAL_TOOLS.items()},
        "services": {
            "lm_studio": _service_status("LM Studio", model_choices.studio_installed,
                                         lambda: model_choices.studio_readiness(core.studio, _PROBE_TIMEOUT)),
            "comfyui": _service_status("ComfyUI", lambda: comfy_runtime.interpreter(comfy_runtime.root()),
                                       comfy_probe, enabled=media_enabled),
            "ace_music": _service_status("ACE Music", ace_music._executable, ace_probe,
                                         enabled=media_enabled),
        },
    }


def migrate(db):
    """One atomic table creation, independent of the project schema version."""
    # Keep records in the same row as their grant so one DELETE removes both.
    # AUTOINCREMENT prevents a disconnected revision from being reused.
    db.execute("""CREATE TABLE IF NOT EXISTS snapshot_connections (
        revision INTEGER PRIMARY KEY AUTOINCREMENT,
        id TEXT UNIQUE NOT NULL, project TEXT NOT NULL, target TEXT NOT NULL,
        normalized TEXT NOT NULL, kind TEXT NOT NULL, format TEXT NOT NULL,
        capability TEXT NOT NULL, imported REAL NOT NULL, last_access REAL NOT NULL,
        entry_count INTEGER NOT NULL, truncated INTEGER NOT NULL, entries TEXT NOT NULL,
        UNIQUE(project, normalized))""")


def _authorize(core, session):
    actor = session.get("id") if isinstance(session, dict) else None
    check(isinstance(actor, str) and _ID.fullmatch(actor) and core.desktop_session(actor),
          "Use Connections from a signed-in PC.")


@contextmanager
def _transaction(core, session):
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        _authorize(core, session)
        yield


def _metadata(row):
    return dict(row, truncated=bool(row["truncated"]))


def _lookup(core, connection_id, revision):
    check(isinstance(connection_id, str) and _ID.fullmatch(connection_id), _MISSING)
    row = core.one(f"""SELECT {_FIELDS} FROM snapshot_connections
                       WHERE id=? AND project='owner' AND capability='read'""", connection_id)
    check(row, _MISSING)
    check(revision is None or (type(revision) is int and revision == row["revision"]), _CHANGED)
    return _metadata(row)


def import_snapshot(core, session, filename, raw):
    """Accept one authenticated upload and return only its connection metadata."""
    with core.lock:
        _authorize(core, session)
        target = safe_name(filename, {".eml", ".mbox", ".ics"})
        check(target.isprintable(), "Remove invisible characters from the filename.")
        normalized = unicodedata.normalize("NFC", target).casefold()
        before = core.one("""SELECT revision FROM snapshot_connections
                             WHERE project='owner' AND normalized=?""", normalized)

    # Bound and parse the upload outside the worker lock. Recheck both the
    # session and the original grant before committing anything.
    snapshot = snapshots.parse_snapshot(target, raw)
    entries = json.dumps(snapshot["entries"], ensure_ascii=False, separators=(",", ":"))
    with _transaction(core, session):
        current = core.one(f"""SELECT {_FIELDS},entries FROM snapshot_connections
                               WHERE project='owner' AND normalized=?""", normalized)
        check(not before or before["revision"] == current.get("revision"), _CHANGED)
        if current:
            check(current["capability"] == "read", _MISSING)
            check(current.pop("entries") == entries and current["truncated"] == snapshot["truncated"],
                  "This filename is already connected. Disconnect it or rename the new export.")
            return _metadata(current)

        used = core.one("""SELECT count(*) AS n,
                           coalesce(sum(length(CAST(entries AS BLOB))),0) AS size
                           FROM snapshot_connections WHERE project='owner'""")
        check(used["n"] < MAX_CONNECTIONS and used["size"] + len(entries.encode()) <= MAX_CACHED_BYTES,
              "The local snapshot limit is full. Disconnect an older import first.")
        connection_id = secrets.token_hex(12)
        now = time.time()
        core.sql("""INSERT INTO snapshot_connections
                    (id,project,target,normalized,kind,format,capability,imported,last_access,
                     entry_count,truncated,entries)
                    VALUES(?,'owner',?,?,?,?,'read',?,?,?,?,?)""",
                 connection_id, target, normalized, snapshot["kind"], snapshot["format"],
                 now, now, len(snapshot["entries"]), snapshot["truncated"], entries)
        return _lookup(core, connection_id, None)


def list_snapshots(core, session):
    """List metadata only, newest import first. Listing is not a content read."""
    with core.lock:
        _authorize(core, session)
        return [_metadata(row) for row in core.many(
            f"""SELECT {_FIELDS} FROM snapshot_connections
                WHERE project='owner' AND capability='read' ORDER BY revision DESC""")]


def preview(core, session, connection_id, revision=None):
    """Return a fresh copy of the already bounded, untrusted entries."""
    with _transaction(core, session):
        row = _lookup(core, connection_id, revision)
        saved = core.one("""SELECT entries FROM snapshot_connections
                            WHERE id=? AND project='owner' AND capability='read'""", connection_id)
        row["entries"] = json.loads(saved["entries"])
        row["last_access"] = time.time()
        core.sql("UPDATE snapshot_connections SET last_access=? WHERE revision=?",
                 row["last_access"], row["revision"])
        return row


def disconnect(core, session, connection_id, revision=None):
    """Revoke this import for every signed-in PC browser and delete its cache."""
    with _transaction(core, session):
        row = _lookup(core, connection_id, revision)
        deleted = core.sql("""DELETE FROM snapshot_connections
                              WHERE project='owner' AND id=? AND revision=?""",
                           connection_id, row["revision"])
        check(deleted.rowcount == 1, _CHANGED)
        return {"id": connection_id, "disconnected": True}
