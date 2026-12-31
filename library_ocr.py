"""Optional PDF OCR and a local semantic cache for Library passages."""
import asyncio
from hashlib import sha256
import json
import re
import threading

from desk import check, clean
import ocr_worker
import project_spaces


_CREATE_OCR = """CREATE TABLE IF NOT EXISTS library_ocr (
    source TEXT NOT NULL REFERENCES library_sources(id) ON DELETE CASCADE,
    page INTEGER NOT NULL, passage INTEGER NOT NULL, digest TEXT NOT NULL,
    body TEXT NOT NULL, PRIMARY KEY(source,passage))"""
_MARKED_HEADING = re.compile(r"^(?:#{1,6}\s+\S|\d+(?:\.\d+)*[.)]?\s+[A-Z])")
_WORD_START = re.compile(r"(?<!\S)\S")


def migrate(db):
    # Keep existing passage IDs and digests when lifting the one-passage-per-page limit.
    if not db.execute(
        "SELECT 1 FROM pragma_table_info('library_ocr') WHERE name='page' AND pk>0"
    ).fetchone():
        db.execute(_CREATE_OCR)
        return
    db.execute("SAVEPOINT library_ocr_chunks")
    try:
        db.execute("ALTER TABLE library_ocr RENAME TO library_ocr_legacy")
        db.execute(_CREATE_OCR)
        db.execute("""INSERT INTO library_ocr(source,page,passage,digest,body)
                      SELECT source,page,passage,digest,body FROM library_ocr_legacy""")
        db.execute("DROP TABLE library_ocr_legacy")
    except BaseException:
        db.execute("ROLLBACK TO library_ocr_chunks")
        raise
    finally:
        db.execute("RELEASE library_ocr_chunks")


def _clean_ocr_text(text):
    text = text.translate(dict.fromkeys(map(ord, "\u200b\ufeff")))
    text = re.sub(r"[^\S\n]+", " ", "\n".join(text.splitlines()))
    text = "\n".join(line.strip() for line in text.split("\n"))
    # A blank line is a paragraph boundary. Keep meaningful in-line hyphens.
    text = re.sub(r"(?<=[^\W\d_])[-\u00ad\u2010]\n([^\W\d_])",
                  lambda match: match[1] if match[1].islower() else match[0], text)
    return re.sub(r"\n{3,}", "\n\n", text.replace("\u00ad", "")).strip()


def chat_pdf_pages(raw, budget, cancelled, stage):
    """Read physical page evidence without adding anything to the Library."""
    from io import BytesIO

    from pypdf import PdfReader

    from model import Stopped

    pdf = PdfReader(BytesIO(raw))
    check(not pdf.is_encrypted, "Password protected PDF.")
    total = len(pdf.pages)
    pages = []
    missing = []
    clipped = []
    ocr_count = 0
    for number, page in enumerate(pdf.pages[:40], 1):
        if cancelled():
            raise Stopped()
        if budget <= 0:
            break
        body = clean(page.extract_text() or "").strip()
        source = "text layer"
        if not body:
            if ocr_count >= 4 or total > ocr_worker.MAX_PAGE:
                missing.append(number)
                continue
            ocr_count += 1
            source = "Windows OCR estimate"
            stage(f"Reading PDF page {number} with Windows OCR")
            try:
                body = _clean_ocr_text(ocr_worker.recognize_page(raw, number, cancelled=cancelled))
            except InterruptedError:
                raise Stopped() from None
            except TimeoutError:
                missing.append(number)
                break
            except ValueError:
                missing.append(number)
                continue
        if len(body) > budget:
            clipped.append(number)
        pages.append({"page": number, "source": source, "text": body[:budget]})
        budget -= len(body)
    if cancelled():
        raise Stopped()
    check(pages, "No readable PDF text was found. Try a clearer scan or use Library to check individual pages with Windows OCR.")
    return {"pages": pages, "total_pages": total, "unread_pages": missing,
            "clipped_pages": clipped, "complete": len(pages) == total and not clipped}


def screenshot_text(raw, extension, cancelled):
    """Use the existing isolated Windows OCR worker on one authorized image."""
    from io import BytesIO
    from vision_images import _frame

    output = BytesIO()
    with _frame(raw, extension, 1600) as image:
        with image.convert("RGB") as raster:
            raster.save(output, format="PDF", resolution=144)
    check(not cancelled(), "Screenshot OCR stopped.")
    try:
        return _clean_ocr_text(ocr_worker.recognize_page(output.getvalue(), 1, cancelled=cancelled))
    except InterruptedError:
        from model import Stopped

        raise Stopped() from None
    except TimeoutError:
        raise ValueError("Screenshot OCR timed out.") from None


def remember_live_screenshot(task, context):
    """Keep only structured text from the approved window's vision extraction."""
    from clipboard_history import remember_desktop

    for text in context.get("evidence", ()):
        remember_desktop(task, "Live Desktop screenshot", text, structured=True)


def _is_heading(line, *, starts_paragraph):
    if not line:
        return False
    if line.startswith("#") and _MARKED_HEADING.match(line):
        return True
    if len(line) > 100 or line.endswith((".", "!", "?", ",", ";", "-")):
        return False
    if _MARKED_HEADING.match(line) or line.isupper():
        return True
    words = line.rstrip(":").split()
    return starts_paragraph and 0 < len(words) <= 8 and words[0][0].isupper() and all(
        word[0].isupper() or word in {"a", "an", "and", "for", "in", "of", "on", "or", "the", "to"}
        for word in words
    )


def _sections(text):
    heading, paragraphs, lines = "", [], []
    for line in (*text.split("\n"), ""):
        is_heading = _is_heading(line, starts_paragraph=not lines)
        if lines and (is_heading or not line):
            paragraphs.append(" ".join(lines))
            lines.clear()
        if is_heading:
            if paragraphs:
                yield "\n".join(filter(None, (heading, "\n\n".join(paragraphs))))
                paragraphs.clear()
                heading = ""
            heading = "\n".join(filter(None, (heading, line)))
        elif line:
            lines.append(line)
    if heading or paragraphs:
        yield "\n".join(filter(None, (heading, "\n\n".join(paragraphs))))


def _chunk_ocr_text(text, *, max_chars=1200, overlap=100):
    """Split OCR text into bounded passages with overlap only within a section."""
    if max_chars <= 0 or not 0 <= overlap < max_chars:
        raise ValueError("OCR chunk overlap must be nonnegative and smaller than the chunk size.")
    for section in _sections(_clean_ocr_text(text)):
        start = fresh = 0
        while start < len(section):
            limit = min(start + max_chars, len(section))
            end = limit
            if limit < len(section):
                paragraph_end = section.rfind("\n\n", fresh + 1, limit + 2)
                if paragraph_end != -1:
                    end = paragraph_end
                elif not section[limit].isspace():
                    word_end = section.rfind(" ", fresh + 1, limit)
                    if word_end != -1:
                        end = word_end
            yield section[start:end].strip()
            fresh = end
            while fresh < len(section) and section[fresh].isspace():
                fresh += 1
            if fresh == len(section):
                break
            # Reuse whole words where possible, without impeding forward progress.
            match = _WORD_START.search(section, max(start + 1, fresh - overlap), end)
            start = match.start() if match else fresh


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
    chunks = list(_chunk_ocr_text(body))
    check(chunks, "No usable OCR text was returned.")
    chars = sum(map(len, chunks))
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        row, coverage, fresh = current()
        check(fresh == raw, lib._STALE)
        if page in coverage.get("ocrPages", ()):
            return lib._public(row, True)
        used = core.one("SELECT sum(chars) chars, sum(count) n FROM library_sources WHERE project=?", project)
        check(used["n"] + len(chunks) <= lib.MAX_PASSAGES and used["chars"] + chars <= lib.MAX_CHARS,
              "This project reached its library limit. Forget an indexed source first.")
        table = lib._table(project)
        for passage, chunk in enumerate(chunks, row["count"] + 1):
            core.sql("INSERT INTO library_ocr(source,page,passage,digest,body) VALUES(?,?,?,?,?)",
                     sid, page, passage, _digest(row, page, passage, chunk), chunk)
            core.sql(f"INSERT INTO {table}(source,passage,name,body) VALUES(?,?,?,?)",
                     sid, passage, row["name"], chunk)
        coverage["ocrPages"] = sorted([*coverage.get("ocrPages", []), page])
        coverage["scope"] = "Physical PDF pages. Text layer counts exclude separate OCR estimates."
        coverage["reasons"] = ["Some PDF pages lack a text layer. Verify OCR estimates against the original.",
                               *(r for r in coverage["reasons"] if "OCR was not run" not in r
                                 and "OCR estimates" not in r and "No searchable text" not in r)]
        core.sql("UPDATE library_sources SET coverage=?, count=?, chars=chars+? WHERE id=?",
                 json.dumps(coverage), passage, chars, sid)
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
