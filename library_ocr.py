"""Optional PDF OCR and a local semantic cache for Library passages."""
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


def _semantic_collection(core, project):
    # Import on demand so profiles can use SQLite search without Chroma installed.
    import chromadb
    from chromadb.config import Settings

    client = chromadb.PersistentClient(
        path=str(core.desk.root / "chromadb"),
        settings=Settings(anonymized_telemetry=False),
    )
    name = "library-v1-" + sha256(project.encode()).hexdigest()[:32]
    return client.get_or_create_collection(name, metadata={"hnsw:space": "cosine"})


def semantic_hits(core, project, table, query, *, has_sources):
    """Reconcile the derived cache and return up to five authoritative FTS rows."""
    if not has_sources and not (core.desk.root / "chromadb" / "chroma.sqlite3").is_file():
        return []
    try:
        collection = _semantic_collection(core, project)
        rows = core.many(f"SELECT source,passage,name,body FROM {table}") if has_sources else []
        passages = {}
        for row in rows:
            if not row["body"].strip():
                continue
            digest = sha256(json.dumps([row["name"], row["body"]]).encode()).hexdigest()
            key = f'{row["source"]}:{row["passage"]}:{digest}'
            passages[key] = row

        stored = set(collection.get(include=[])["ids"])
        removed = list(stored - passages.keys())
        missing = list(passages.keys() - stored)
        for start in range(0, len(removed), 64):
            collection.delete(ids=removed[start:start + 64])
        for start in range(0, len(missing), 64):
            ids = missing[start:start + 64]
            collection.upsert(
                ids=ids,
                documents=[passages[key]["name"] + "\n" + passages[key]["body"] for key in ids],
                metadatas=[{"source": passages[key]["source"]} for key in ids],
            )
        if passages:
            matches = collection.query(query_texts=[query], n_results=min(5, len(passages)),
                                       include=["distances"])
            return [passages[key] for key, distance in zip(matches["ids"][0], matches["distances"][0])
                    if key in passages and distance <= 0.65]
    except Exception:
        # Missing package or model, or an unusable cache, never disables keyword search.
        pass
    return []


def forget_semantic(core, project, source):
    if not (core.desk.root / "chromadb" / "chroma.sqlite3").is_file():
        return
    try:
        _semantic_collection(core, project).delete(where={"source": source})
    except Exception:
        # The next usable search reconciles deleted IDs from the authoritative store.
        pass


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
