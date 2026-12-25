"""Explicit PC Personal table operations with one durable destination per request.

No job, model or app launch is involved. Recovery is explicit: replay the same
export request to resume a known stage, or recheck a previously published ID.
Startup never writes or reruns an export.
"""
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets
import tempfile

from desk import SIZES, check, safe_name
import operations
import project_spaces
import projects
import table_analysis
import workspace_files as files


_PC = "Use table analysis from Personal on a signed-in PC."
_GRANT = "Workbook copy access changed. Check Local settings and start a new request."
_SOURCE = "The source changed or is unavailable. Check the current file and select the ranges again."
_OUTPUT = "The reserved workbook is missing or changed. Check Files before starting another export."
_REQUEST = "This request ID belongs to another export. Check Files before starting a new request."
_INVALID = "Check the table request and selected ranges."
_STOP = "Table analysis stopped. Check Files before starting a new request."


def migrate(db):
    """Run inside the existing projects.migrate transaction."""
    db.execute("""CREATE TABLE IF NOT EXISTS analysis_exports (
        id TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE, request_hash TEXT NOT NULL,
        actor TEXT NOT NULL, project TEXT NOT NULL CHECK(project='owner'), version INTEGER NOT NULL,
        grant_revision INTEGER NOT NULL, source TEXT NOT NULL, source_sha256 TEXT NOT NULL,
        source_id TEXT NOT NULL, source_revision INTEGER NOT NULL,
        output TEXT NOT NULL UNIQUE COLLATE NOCASE, output_sha256 TEXT NOT NULL, receipt TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('prepared','publishing','saved')),
        stage TEXT, file_id TEXT, output_id TEXT, output_revision INTEGER)""")


def _grant(core):
    row = core.one("SELECT enabled,revision FROM workbook_grant WHERE project='owner'")
    check(row.get("enabled") == 1, _GRANT)
    return row["revision"]


def _artifact(core, name):
    return core.one("SELECT id,name,project,revision,sha256 FROM artifacts WHERE normalized=?", name.casefold())


def _source(core, name, digest=None):
    """Under the core lock. Match a real leaf, never an alternate spelling or a paired artifact."""
    safe_name(name, {".csv", ".tsv", ".xlsx"})
    row = _artifact(core, name)
    check(not row or (row["name"] == name and projects.allowed(projects.OWNER, row["project"])), _SOURCE)
    with files._folder(core.desk.files) as folder:
        check(any(item["name"] == name for item in core.desk.listing()), _SOURCE)
        raw = files._read(folder / name, SIZES, full=True)[0]
    check(digest is None or sha256(raw).hexdigest() == digest, _SOURCE)
    return raw, row


def _original(core, op):
    raw, row = _source(core, op["source"], op["source_sha256"])
    check(row == dict(id=op["source_id"], revision=op["source_revision"], name=op["source"],
                      project=projects.OWNER, sha256=op["source_sha256"]), _SOURCE)
    return raw


def _lookup(core, actor, oid):
    check(isinstance(oid, str) and re.fullmatch("[a-f0-9]{24}", oid), _INVALID)
    op = core.one("SELECT * FROM analysis_exports WHERE id=? AND actor=? AND project='owner'", oid, actor)
    check(op, "This export is unavailable for the current PC sign-in.")
    check(op["output"] == f"Relay analysis {oid}.xlsx" and op["source"].casefold() != op["output"].casefold(),
          _OUTPUT)
    return op


def _existing(core, actor, key, fingerprint):
    row = core.one("SELECT id,actor,request_hash FROM analysis_exports WHERE request_id=?", key)
    if row:
        check(row["actor"] == actor and row["request_hash"] == fingerprint, _REQUEST)
        return _lookup(core, actor, row["id"])
    return None


def _writing(core, op, version):
    check(op["version"] == version and _grant(core) == op["grant_revision"], _GRANT)


def _reserve(core, actor, version, grant, key, fingerprint, receipt):
    """The exact identity, bytes digest and destination are durable before the first file write."""
    name, digest = receipt["name"], receipt["sourceSha256"]
    oid = secrets.token_hex(12)
    output = f"Relay analysis {oid}.xlsx"
    check(name.casefold() != output.casefold() and not _artifact(core, output), _OUTPUT)
    files.validate_new(core.desk.files, output)
    with core.db:
        core.sql("BEGIN IMMEDIATE")
        core.register_artifact(name, projects.OWNER, digest)
        source = _artifact(core, name)
        core.sql("""INSERT INTO analysis_exports(
            id,request_id,request_hash,actor,project,version,grant_revision,source,source_sha256,
            source_id,source_revision,output,output_sha256,receipt,state)
            VALUES(?,?,?,?,'owner',?,?,?,?,?,?,?,?,?,'prepared')""",
            oid, key, fingerprint, actor, version, grant, name, digest, source["id"], source["revision"],
            output, receipt["outputSha256"], json.dumps(receipt, sort_keys=True, separators=(",", ":")))
    return _lookup(core, actor, oid)


def _output(core, folder, op):
    path = folder / op["output"]
    check(path.exists() and operations._file_id(path) == op["file_id"], _OUTPUT)
    data = files._read(path, SIZES, full=True)[0]
    check(sha256(data).hexdigest() == op["output_sha256"], _OUTPUT)
    artifact = _artifact(core, op["output"])
    if op["state"] == "saved":
        check(artifact == dict(name=op["output"], id=op["output_id"], revision=op["output_revision"],
                               project=projects.OWNER, sha256=op["output_sha256"]), _OUTPUT)
    else:
        check(not artifact, _OUTPUT)
    return data


def _record(core, folder, op):
    """After rename, finish the ledger even when Stop arrived during the atomic publish."""
    _output(core, folder, op)
    with core.db:
        core.sql("BEGIN IMMEDIATE")
        core.register_artifact(op["output"], projects.OWNER, op["output_sha256"])
        row = _artifact(core, op["output"])
        changed = core.sql("""UPDATE analysis_exports SET state='saved',stage=NULL,output_id=?,output_revision=?
                              WHERE id=? AND state='publishing'""", row["id"], row["revision"], op["id"])
        check(changed.rowcount == 1, _OUTPUT)


def _publish(core, folder, op, gate, version, *, resume):
    """A replay can only move the exact durable stage to the one reserved path."""
    gate()
    _writing(core, op, version)
    _original(core, op)
    dest = folder / op["output"]
    if not dest.exists():
        check(resume and isinstance(op["stage"], str)
              and re.fullmatch(r"\.relay-analysis-[a-z0-9_]+\.tmp", op["stage"]), _OUTPUT)
        stage = folder / op["stage"]
        check(stage.exists() and operations._file_id(stage) == op["file_id"], _OUTPUT)
        check(sha256(files._read(stage, SIZES, full=True)[0]).hexdigest() == op["output_sha256"], _OUTPUT)
        check(not _artifact(core, op["output"]), _OUTPUT)
        files._require_absent(dest)
        gate()
        _writing(core, op, version)
        operations._publish(stage, dest)
    _record(core, folder, op)


def _stage(core, folder, op, output, gate, version):
    with core.lock:
        gate()
        _writing(core, op, version)
        _original(core, op)
        if _lookup(core, op["actor"], op["id"])["state"] != "prepared":
            return
        check(sha256(output).hexdigest() == op["output_sha256"], _OUTPUT)
        stream = tempfile.NamedTemporaryFile(dir=folder, prefix=".relay-analysis-", suffix=".tmp", delete=False)
        temp = Path(stream.name)
        identity = operations._file_id(temp)
    claimed = False
    try:
        with stream:
            files._write(stream, output)
        with core.lock:
            gate()
            _writing(core, op, version)
            _original(core, op)
            if _lookup(core, op["actor"], op["id"])["state"] != "prepared":
                return
            files._require_absent(folder / op["output"])
            check(not _artifact(core, op["output"]) and operations._file_id(temp) == identity
                  and files._read(temp, SIZES, full=True)[0] == output, _OUTPUT)
            gate()
            claim = core.sql("""UPDATE analysis_exports SET state='publishing',stage=?,file_id=?
                                WHERE id=? AND state='prepared'""", temp.name, identity, op["id"])
            claimed = claim.rowcount == 1
            if claimed:
                _publish(core, folder, _lookup(core, op["actor"], op["id"]), gate, version, resume=True)
    finally:
        # A crash after the durable claim leaves a known stage for explicit
        # recovery. Never delete a final destination or assume a lost result.
        if not claimed and temp.exists() and operations._file_id(temp) == identity:
            temp.unlink(missing_ok=True)


def _finish(core, actor, oid, version, gate, *, resume):
    with files._folder(core.desk.files) as folder:
        with core.lock:
            gate()
            op = _lookup(core, actor, oid)
            if op["state"] == "publishing":
                _publish(core, folder, op, gate, version, resume=resume)
                op = _lookup(core, actor, oid)
            check(op["state"] == "saved", "This export is unfinished. Retry the original export.")
            source = _original(core, op)
            output = _output(core, folder, op)
        receipt = json.loads(op["receipt"])
        report = table_analysis.verify(op["source"], source, output, receipt)
        with core.lock:
            gate()
            check(_original(core, op) == source and _output(core, folder, op) == output, _OUTPUT)
            gate()
        return dict(id=oid, output=op["output"], state="saved", verified=True, receipt=receipt, report=report)


@files._errors
def dispatch(core, session, project, version, data, *, cancelled=None):
    """Authenticated PC endpoint. A cancellation callback must only observe state."""
    def gate():
        check(project == projects.OWNER, _PC)
        project_spaces.require_current(core, session, project, version)
        check(not core.stopping.is_set() and not (cancelled and cancelled()), _STOP)

    gate()
    actor = session["id"]
    check(type(data) is dict, _INVALID)
    action = data.get("op")
    if action == "recheck":
        check(data.keys() == {"op", "id"}, _INVALID)
        return _finish(core, actor, data["id"], version, gate, resume=False)
    required = {"op", "name"}
    if action in ("analyze", "export"):
        required.update(("selections", "sha256"))
        check(isinstance(data.get("sha256"), str) and re.fullmatch("[0-9a-f]{64}", data["sha256"]), _INVALID)
        if action == "export":
            required.add("requestId")
        check(data.keys() in (required, required | {"unit"}), _INVALID)
    else:
        check(action == "catalog" and data.keys() == required, _INVALID)
    name = data["name"]
    options = dict(expected_sha256=data.get("sha256"), unit=data.get("unit"))
    exporting = action == "export"
    existing = None
    with core.lock:
        gate()
        if exporting:
            key, fingerprint = projects.request_key(data)
            check(key, _INVALID)
            existing = _existing(core, actor, key, fingerprint)
            if not existing or existing["state"] != "saved":
                grant = _grant(core)
                if existing:
                    _writing(core, existing, version)
        source, initial = _source(core, name, data.get("sha256"))
    if not exporting:
        result = (table_analysis.catalog(name, source) if action == "catalog"
                  else table_analysis.analyze(name, source, data["selections"], insights=True, **options))
        with core.lock:
            gate()
            check(_source(core, name) == (source, initial), _SOURCE)
        return result

    if existing and existing["state"] != "prepared":
        return _finish(core, actor, existing["id"], version, gate, resume=True)
    # Retry prepared operations with the same workbook format and receipt.
    insights = not existing or json.loads(existing["receipt"])["version"] == table_analysis.INSIGHTS_VERSION
    output, receipt = table_analysis.export(name, source, data["selections"], insights=insights, **options)
    with core.lock:
        gate()
        op = _existing(core, actor, key, fingerprint)
        if not op:
            check(_grant(core) == grant, _GRANT)
            check(_source(core, name) == (source, initial), _SOURCE)
            op = _reserve(core, actor, version, grant, key, fingerprint, receipt)
        if op["state"] == "prepared":
            _writing(core, op, version)
            check(_original(core, op) == source and json.loads(op["receipt"]) == receipt, _SOURCE)
    if op["state"] == "prepared":
        with files._folder(core.desk.files) as folder:
            _stage(core, folder, op, output, gate, version)
    return _finish(core, actor, op["id"], version, gate, resume=True)
