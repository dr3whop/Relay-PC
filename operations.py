"""Execute an owner-authorized print-log copy with a durable receipt per job."""
from hashlib import sha256
import os
from pathlib import Path
import secrets
import tempfile

from checked_planning import execute_verified
from desk import SIZES, check, safe_name
import workbook
import workspace_files as files


def migrate(db):
    """The caller owns the migration transaction."""
    db.execute("""CREATE TABLE IF NOT EXISTS workbook_operations (
        job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
        actor TEXT NOT NULL, project TEXT NOT NULL,
        source TEXT NOT NULL, source_sha256 TEXT NOT NULL, want_open INTEGER NOT NULL,
        output TEXT NOT NULL UNIQUE COLLATE NOCASE, output_sha256 TEXT, file_id TEXT,
        state TEXT NOT NULL CHECK (state IN ('prepared','publishing','saved','launching',
                                             'requested','unavailable','unknown')))""")


def _receipt(core, jid):
    return core.one("SELECT * FROM workbook_operations WHERE job_id=?", jid)


def _reserve(core, jid, spec):
    # Persist the exact destination before writing any file. Never choose a
    # different destination for a retry, even if the first copy has disappeared.
    source = safe_name(spec["source"], {".csv", ".xlsx"})
    check(spec["actor"] and spec["project"] == "owner" and type(spec["open"]) is bool,
          "Only the signed-in PC owner can run this operation.")
    binding = (spec["actor"], spec["project"], source, spec["sha256"], int(spec["open"]))
    if not _receipt(core, jid):
        name = f"{Path(source).stem[:60].rstrip(' .')} - differences - {secrets.token_hex(6)}.xlsx"
        files.validate_new(core.desk.files, safe_name(name, {".xlsx"}))
        core.sql("""INSERT INTO workbook_operations
                    (job_id,actor,project,source,source_sha256,want_open,output,state)
                    VALUES(?,?,?,?,?,?,?,'prepared') ON CONFLICT(job_id) DO NOTHING""",
                 jid, *binding, name)
    op = _receipt(core, jid)
    check(binding == tuple(op[k] for k in ("actor","project","source","source_sha256","want_open")),
          "The original workbook request changed. Send a new request.")
    safe_name(op["output"], {".xlsx"})
    check(op["output"].casefold() != source.casefold(), "The copy must have its own filename.")
    return op


def _source(core, op, guard):
    guard()
    raw = core.desk.read(op["source"])
    check(sha256(raw).hexdigest() == op["source_sha256"], "The source changed. Send a new request.")
    return raw


def _file_id(path):
    info = path.lstat()
    return f"{info.st_dev}:{info.st_ino}"


def _publish(temp, dest):
    # Atomic create-only publication. os.replace would overwrite a racing writer.
    if os.name == "nt":
        os.rename(temp, dest)
    else:
        os.link(temp, dest)
        temp.unlink()


def _stage(core, op, guard, folder, report):
    jid = op["job_id"]
    dest = folder / op["output"]
    data = workbook.write_copy(report)
    digest = sha256(data).hexdigest()
    with core.lock:
        _source(core, op, guard)
        if _receipt(core, jid)["state"] != "prepared":
            return False
        files._require_absent(dest)
        stream = tempfile.NamedTemporaryFile(dir=folder, prefix=".relay-", suffix=".tmp", delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            files._write(stream, data)
        staged = files._read(temp, SIZES, full=True)[0]
        check(staged == data, "The staged workbook changed during saving.")
        workbook.verify_copy(staged, report)
        with core.lock:
            _source(core, op, guard)
            check(files._read(temp, SIZES, full=True)[0] == data, "The staged workbook changed.")
            guard()
            claim = core.sql("""UPDATE workbook_operations SET state='publishing',output_sha256=?,file_id=?
                                WHERE job_id=? AND state='prepared'""", digest, _file_id(temp), jid)
            if claim.rowcount != 1:
                return False
            try:
                _publish(temp, dest)
            except OSError:
                # A failed rename leaves the staged file intact. A missing stage
                # can mean the publish succeeded, so keep the pending receipt.
                if temp.exists() and not dest.exists():
                    core.sql("""UPDATE workbook_operations SET state='prepared',output_sha256=NULL,file_id=NULL
                                WHERE job_id=? AND state='publishing'""", jid)
                raise
            # Record the already verified bytes before Stop can observe the
            # publication. No launch has been requested at this point.
            _record_save(core, folder, _receipt(core, jid))
            return True
    finally:
        temp.unlink(missing_ok=True)


def _output(folder, op):
    path = folder / op["output"]
    check(path.exists(), "The reserved workbook is missing. Check Relay Files before starting a new request.")
    raw = files._read(path, SIZES, full=True)[0]
    check(sha256(raw).hexdigest() == op["output_sha256"],
          "The saved workbook changed. Relay will not overwrite or open it.")
    if op["state"] == "publishing":
        check(_file_id(path) == op["file_id"], "The reserved workbook was replaced during publication.")
    return raw


def _record_save(core, folder, op):
    """Bind the published bytes to their owner and job under the worker lock."""
    _output(folder, op)
    core.register_artifact(op["output"], op["project"], op["output_sha256"])
    core.update(op["job_id"], output=op["output"])
    core.sql("UPDATE workbook_operations SET state='saved' WHERE job_id=? AND state='publishing'", op["job_id"])


def launch_workbook(path):
    """Request the default Windows file association and report only dispatch."""
    if os.name != "nt":
        raise OSError("Opening a workbook requires Windows.")
    os.startfile(str(path))


def _open(core, jid, folder, guard, launch):
    with core.lock:
        op = _receipt(core, jid)
        _source(core, op, guard)
        _output(folder, op)
        if op["state"] == "launching":
            # A previous process could have died on either side of ShellExecute.
            core.sql("UPDATE workbook_operations SET state='unknown' WHERE job_id=? AND state='launching'", jid)
            return "unknown"
        if op["state"] != "saved":
            return op["state"]
        guard()
        claim = core.sql("UPDATE workbook_operations SET state='launching' WHERE job_id=? AND state='saved'", jid)
        check(claim.rowcount == 1, "Another worker already claimed this launch.")
        try:
            (launch or launch_workbook)(folder / op["output"])
            result = "requested"
        except TimeoutError:
            result = "unknown"
        except OSError:
            result = "unavailable"
        except Exception:
            # Once dispatch begins an unexpected failure cannot prove it did nothing.
            result = "unknown"
        core.sql("UPDATE workbook_operations SET state=? WHERE job_id=? AND state='launching'", result, jid)
        return result


@files._errors
def execute(core, job, guard, log, stage, launch=None):
    """guard() checks cancellation, live PC identity and project rights or raises."""
    jid = job["id"]
    spec = job["context"]["workbook"]
    stage("Checking the print log")
    with core.lock:
        guard()
        op = _reserve(core, jid, spec)
        raw = _source(core, op, guard)
    rows = workbook.inspect_log(raw, Path(op["source"]).suffix)
    log(f"Read {len(rows)} parts from {op['source']}")
    stage("Calculating used minus planned grams")
    report = workbook.compute_differences(rows)
    log(f"Checked column totals and {len(rows)} differences")
    stage("Saving and verifying a separate workbook")
    with files._folder(core.desk.files) as folder:
        published_here = False

        def save():
            nonlocal published_here
            try:
                with core.lock:
                    guard()
                    current = _receipt(core, jid)
                if current["state"] == "prepared":
                    published_here = _stage(core, current, guard, folder, report)
                    return _receipt(core, jid)
                return current
            except OSError:
                return None

        def verify(current):
            if current is None:
                return False
            try:
                # A publishing receipt is checked against the pre-write identity
                # and digest. It never authorizes staging another copy.
                with core.lock:
                    guard()
                    saved = _output(folder, current)
                workbook.verify_copy(saved, report)
                if not published_here:
                    # Restore the artifact and job linkage when resuming a receipt.
                    with core.lock:
                        current = _receipt(core, jid)
                        _source(core, current, guard)
                        _record_save(core, folder, current)
                return True
            except OSError:
                return False

        op = execute_verified(save, verify, guard, lambda: log("Rechecking · Saving the reserved workbook"),
                              "Could not verify the workbook save.")
        log("Verified the saved workbook in Relay Files")
        answer = (f"Saved and verified {op['output']} in Relay Files. The original is unchanged.\n"
                  f"Added Extra_g for {len(rows)} parts. Used {report.used:f} g minus planned "
                  f"{report.planned:f} g equals {report.total:f} g.")
        if op["want_open"]:
            stage("Opening the verified workbook")
            result = _open(core, jid, folder, guard, launch)
            message = {
                "requested": "Sent the verified workbook to Windows to open.",
                "unavailable": "Windows could not open the workbook. The verified copy is available in Relay Files.",
                "unknown": "The launch could not be confirmed. Check the workbook before opening it manually.",
            }[result]
            log(message)
            answer += "\n" + message
    return answer, op["output"]
