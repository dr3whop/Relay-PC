"""Execute an owner-authorized print-log copy with a durable receipt per job."""
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
from zipfile import BadZipFile

from bootstrap import ensure_local_tool
from checked_planning import execute_verified
from desk import OFFICE, SIZES, check, clean, extract, safe_name, verify_zip
import pdf_copy
import workbook
import workspace_files as files


MARKDOWN_TYPES = OFFICE | {".pdf", ".html"}
_CLIPBOARD_LIMIT = 12_000
_MARKDOWN = """import sys
from io import BytesIO
from markitdown import MarkItDown, StreamInfo
extension, limit = sys.argv[1:]
result = MarkItDown(enable_plugins=False).convert_stream(
    BytesIO(sys.stdin.buffer.read()), stream_info=StreamInfo(extension=extension))
sys.stdout.buffer.write(result.text_content[:int(limit)].encode("utf-8"))
"""
_CLIPBOARD = """import sys
import pyperclip
if sys.argv[1] == "read":
    sys.stdout.buffer.write(pyperclip.paste()[:int(sys.argv[2])].encode("utf-8", "replace"))
else:
    pyperclip.copy(sys.stdin.buffer.read().decode("utf-8"))
"""


def _tool_output(python, script, args, data, timeout):
    return subprocess.run([str(python), "-I", "-B", "-c", script, *args],
                          cwd=python.parent, input=data, capture_output=True, check=True,
                          timeout=timeout).stdout.decode("utf-8")


def read_clipboard(python):
    try:
        if python is None:
            text = pdf_copy.read_clipboard_text(powershell_only=True)
        else:
            text = _tool_output(python, _CLIPBOARD, ["read", str(_CLIPBOARD_LIMIT + 1)], b"", 5)
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Relay could not read the Windows clipboard.") from None
    check(text.strip(), "The clipboard has no text to summarize.")
    check(len(text) <= _CLIPBOARD_LIMIT, "Copy up to 12,000 characters to summarize.")
    return text


def write_clipboard(python, text):
    check(text.strip() and "\0" not in text, "There is no plain-text reply to copy.")
    try:
        if python is None:
            pdf_copy.write_clipboard_text(text, powershell_only=True)
        else:
            _tool_output(python, _CLIPBOARD, ["write"], text.encode("utf-8"), 5)
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Relay could not write to the Windows clipboard.") from None


def _clipboard_reply(core, job, source):
    """Resolve repeat-copy receipts within the original signed-in chat."""
    newer = job["id"]
    while source:
        row = core.one("""SELECT id,answer,json_extract(context,'$.clipboard[0]') action,
                              json_extract(context,'$.clipboard[1]') source
                       FROM jobs WHERE id=? AND topic=? AND actor=?
                       AND origin='desktop' AND project='owner' AND mode='chat' AND state='done'
                       AND rowid < (SELECT rowid FROM jobs WHERE id=?)""",
                       source, job["topic"], job["actor"], newer)
        if not row or row["action"] != "copy":
            return row
        newer, source = row["id"], row["source"]


def clipboard_job(core, job, cancelled, stage):
    from model import Stopped
    import project_spaces

    meta = job["context"]
    actor = {"id": job["actor"]}
    action, source = meta["clipboard"]
    check(job["origin"] == "desktop" and job["project"] == "owner" and not core.offline
          and job["mode"] == "chat" and action in ("copy", "summarize"), "Use the PC Personal prompt.")

    def current():
        if cancelled():
            raise Stopped()
        project_spaces.require_current(core, actor, "owner", meta["clipboardVersion"])

    with core.lock:
        current()
    stage("Checking the local clipboard tool")
    try:
        python = ensure_local_tool("pyperclip")
    except (ImportError, ValueError):
        python = None
    with core.lock:
        current()
        if action == "summarize":
            job["_clipboardText"] = read_clipboard(python)
            core.clipboard_history.record(job["actor"], "clipboard", job["_clipboardText"])
            return False
        row = _clipboard_reply(core, job, source)
        check(row and row["answer"], "That reply is unavailable. Open the chat and ask again.")
        write_clipboard(python, row["answer"])
        core.clipboard_history.record(job["actor"], "clipboard", row["answer"])
        meta["clipboard"] = (action, row["id"])
        core.update(job["id"], state="done", answer="Copied the reply to your clipboard.", plan=None,
                    context=json.dumps(meta))
        return True


def document_markdown(raw, ext, cap):
    """Convert bounded, authorized local bytes. A failed fallback yields no text."""
    if ext not in MARKDOWN_TYPES or not 0 < len(raw) <= 2 * 1024 * 1024:
        return ""
    try:
        if ext in OFFICE:
            verify_zip(raw)
        python = ensure_local_tool("markitdown")
        return clean(_tool_output(python, _MARKDOWN, [ext, str(cap)], raw, 20)).strip()
    except (BadZipFile, OSError, subprocess.SubprocessError, ValueError, NotImplementedError):
        return ""


def read_document(raw, ext):
    """Use Markdown only when ordinary attachment extraction yields no text."""
    cap = 80_000
    if ext == ".html":
        markdown = document_markdown(raw, ext, cap)
        check(markdown, "Relay could not read Markdown from this local HTML file.")
        return markdown, True
    try:
        native = extract(raw, ext, cap)
    except ValueError as error:
        if ext != ".pdf" or str(error) != "No text layer found. Use a text PDF or paste the text.":
            raise
        markdown = document_markdown(raw, ext, cap)
        if not markdown:
            raise
        return markdown, True
    if not native.strip() and ext in OFFICE:
        markdown = document_markdown(raw, ext, cap)
        if markdown:
            return markdown, True
    return native, False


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


def _stage(core, op, guard, folder, report, **chart_options):
    jid = op["job_id"]
    dest = folder / op["output"]
    data = workbook.write_copy(report, **chart_options)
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
        workbook.verify_copy(staged, report, **chart_options)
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
    chart_options = {"chart": True} if spec.get("chart") else {}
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
                    published_here = _stage(core, current, guard, folder, report, **chart_options)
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
                workbook.verify_copy(saved, report, **chart_options)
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
