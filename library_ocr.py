"""Optional OCR for one uncovered PDF page. Preserve the unmodified text index."""
import asyncio
from hashlib import sha256
import json
import threading

from desk import check, clean
import ocr_worker
import project_spaces


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS library_ocr (
        source TEXT NOT NULL REFERENCES library_sources(id) ON DELETE CASCADE,
        page INTEGER NOT NULL, passage INTEGER NOT NULL, digest TEXT NOT NULL,
        body TEXT NOT NULL, PRIMARY KEY(source,page), UNIQUE(source,passage))""")


def _digest(row, page, passage, body):
    fields = [row["id"], row["sha256"], row["parser"], page, passage, body]
    return sha256(json.dumps(fields).encode()).hexdigest()


def _item(row, record):
    page, passage, body = record["page"], record["passage"], record["body"]
    check(record["digest"] == _digest(row, page, passage, body),
          "The OCR result changed. Forget the index and add the original again.")
    return dict(id=passage, page=page, label=f"Page {page} · OCR estimate", text=body, ocr=True)


def extend(core, row, items):
    if row["count"] > len(items):
        for record in core.many("SELECT * FROM library_ocr WHERE source=? ORDER BY passage", row["id"]):
            check(record["passage"] == len(items) + 1, "The OCR index changed. Refresh the library.")
            items.append(_item(row, record))
    return items


def _run(core, session, project, version, data, stopped):
    import library_index as lib
    check(data.keys() == {"op", "id", "page"}, "Check the OCR request.")
    sid, page = data["id"], data["page"]
    check(type(page) is int and 1 <= page <= ocr_worker.MAX_PAGE, "Choose an uncovered PDF page.")

    def current():
        project_spaces.require_current(core, session, project, version)
        check(not stopped.is_set() and not core.stopping.is_set(), "OCR stopped.")
        row = lib._lookup(core, project, sid)
        coverage = json.loads(row["coverage"])
        check(row["name"].lower().endswith(".pdf") and f"Page {page}" in coverage["noText"]
              and coverage["total"] <= ocr_worker.MAX_PAGE, "Choose a PDF with up to 160 pages and a page without text.")
        raw = lib._verified(core, row)
        check(raw is not None, lib._STALE)
        return row, coverage, raw

    with core.lock:
        row, coverage, raw = current()
        if page in coverage.get("ocrPages", ()):
            return lib._public(row, True)
    try:
        body = clean(ocr_worker.recognize_page(raw, page, cancelled=lambda:
                     stopped.is_set() or core.stopping.is_set())).strip()
    except InterruptedError:
        raise ValueError("OCR stopped.") from None
    except TimeoutError:
        raise ValueError("OCR timed out. The text index is unchanged.") from None
    check(0 < len(body) <= ocr_worker.MAX_CHARS, "No usable OCR text was returned.")
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        row, coverage, fresh = current()
        check(fresh == raw, lib._STALE)
        if page in coverage.get("ocrPages", ()):
            return lib._public(row, True)
        used = core.one("SELECT sum(chars) chars, sum(count) n FROM library_sources WHERE project=?", project)
        check(used["n"] < lib.MAX_PASSAGES and used["chars"] + len(body) <= lib.MAX_CHARS,
              "This project reached its library limit. Forget an indexed source first.")
        passage = row["count"] + 1
        core.sql("INSERT INTO library_ocr(source,page,passage,digest,body) VALUES(?,?,?,?,?)",
                 sid, page, passage, _digest(row, page, passage, body), body)
        core.sql(f"INSERT INTO {lib._table(project)}(source,passage,name,body) VALUES(?,?,?,?)",
                 sid, passage, row["name"], body)
        coverage["ocrPages"] = sorted([*coverage.get("ocrPages", []), page])
        coverage["scope"] = "Physical PDF pages. Text layer counts exclude separate OCR estimates."
        coverage["reasons"] = ["Some PDF pages lack a text layer. Verify OCR estimates against the original.",
                               *(r for r in coverage["reasons"] if "OCR was not run" not in r
                                 and "OCR estimates" not in r and "No searchable text" not in r)]
        core.sql("UPDATE library_sources SET coverage=?, count=?, chars=chars+? WHERE id=?",
                 json.dumps(coverage), passage, len(body), sid)
        project_spaces.require_current(core, session, project, version)
        check(not stopped.is_set() and not core.stopping.is_set(), "OCR stopped.")
        return lib._public(lib._lookup(core, project, sid), True)


async def respond(core, session, request, data):
    """Disconnect cancels the worker up to the final publication check."""
    stopped = threading.Event()
    worker = asyncio.create_task(asyncio.to_thread(_run, core, session, session["_space"], session["_version"],
                                                   data, stopped))
    disconnect = asyncio.create_task(request.receive())
    try:
        done, _ = await asyncio.wait([worker, disconnect], return_when=asyncio.FIRST_COMPLETED)
        check(disconnect not in done, "OCR stopped.")
        return worker.result()
    finally:
        stopped.set()
        disconnect.cancel()
        if not worker.done():
            worker.cancel()
