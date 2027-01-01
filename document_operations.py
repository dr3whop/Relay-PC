"""One explicitly requested Word or Slides copy in the PC owner's Relay Files.

Call migrate(db) inside the project migration. Under the submission lock, after
request-ID deduplication, attach prepare(core, data, actor, project, origin) to
context["document"] when present. Do not bind a folder grant to that operation.
Before generation or retry call validate(core, job). On a retry with an existing
receipt, skip generation and pass plan=None to execute. The caller's guard raises
on Stop. All outputs are private, local copies. There is no open or send step.
"""
from collections.abc import Mapping
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import tempfile

from desk import SIZES, check, clean, make_file, safe_name, slide_sections, verify_zip
from output_names import available_name, descriptive_name, matches_name
import operations
import projects
import workspace_files as files


FORMATS = ("docx", "pptx")
EDIT_FORMATS = (*FORMATS, "pdf")

_TOPIC = re.compile(
    r"^(.+?)(?::\s+|\s+(?:is|are|was|were|has|have|will|can|must|"
    r"reports?|requires?|includes?|supports?|total(?:s|ed)?)\s+)", re.IGNORECASE
)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")
_VALUE = re.compile(r"[$€£¥]?\s*(?P<number>[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?![\w.,/])")
_BOUND = re.compile(r"\b(?:or (?:more|less|fewer)|at (?:least|most))\b|^\s*[-–—]")
_STATUS = re.compile(r"^(.+?): (yes|no|true|false|enabled|disabled)$")
_NEGATION = re.compile(r"\b(is|are|was|were|will|can|must) (not )?(?=\w)")
_FOCUS_STOP_WORDS = set("a an and are can compare did do does for how in is of on or "
                        "the to was were what when where which who will with".split())


def _claim_signatures(statement, predicate):
    """Compare polarity or a single number with the rest of the claim held fixed."""
    claim = statement.casefold().rstrip(".")
    status = _STATUS.fullmatch(claim)
    if status:
        yield ("status", status[1]), status[2] in ("yes", "true", "enabled")
    negation = _NEGATION.search(claim)
    if negation:
        key = claim[:negation.end(1)] + " " + claim[negation.end():]
        yield ("polarity", key), not bool(negation[2])
    if predicate is not None:
        start = len(statement[:predicate].casefold())
        value = _VALUE.match(claim, start)
        if value and not _BOUND.search(claim[value.end():]):
            key = claim[:value.start("number")], claim[value.end():]
            yield ("number", *key), Decimal(value["number"].replace(",", ""))


def synthesize_documents(doc_entries, focus_question=None):
    """Align extracted text from 2–6 authorized Library or upload entries.

    Each mapping supplies text and a title (or file name). Return source tags
    and grouped excerpts for shared themes, potential contradictions and topics
    unique to one source. The focus question prioritizes matches within each
    section. Contradictions require matching claim wording around a changed
    asserted number, negation or status. Invalid input raises ValueError.
    """
    check(isinstance(doc_entries, (list, tuple)) and 2 <= len(doc_entries) <= 6,
          "Choose two to six documents to compare.")
    check(focus_question is None or isinstance(focus_question, str),
          "Provide a text focus question.")
    focus = " ".join(clean(focus_question or "").split())
    focus_words = set(re.findall(r"\w+", focus.casefold())) - _FOCUS_STOP_WORDS

    sources, topics, claims, seen_titles = [], {}, {}, set()
    for entry in doc_entries:
        check(isinstance(entry, Mapping), "Provide a title and extracted text for each document.")
        title, body = entry.get("title") or entry.get("name"), entry.get("text")
        check(isinstance(title, str) and isinstance(body, str),
              "Provide a title and extracted text for each document.")
        title = " ".join(clean(title).split())
        body = clean(body)
        check(title and body.strip(), "Every document needs a title and readable text.")
        label, suffix = title, 2
        while label.casefold() in seen_titles:
            label = f"{title} ({suffix})"
            suffix += 1
        seen_titles.add(label.casefold())
        source = f"[{label}]"
        sources.append(source)
        seen_statements = set()

        for line in body.splitlines():
            line = re.sub(r"^\s*(?:#{1,6}|[-*•]|\d+[.)])\s+", "", line)
            for sentence in _SENTENCE_END.split(" ".join(line.split())):
                if not sentence or sentence.casefold() in seen_statements:
                    continue
                seen_statements.add(sentence.casefold())
                match = _TOPIC.match(sentence)
                topic = match[1].strip() if match else sentence
                evidence = {"source": source, "text": sentence}
                group = topics.setdefault(topic.casefold().rstrip("."),
                                         {"topic": topic, "evidence": []})
                group["evidence"].append(evidence)
                for signature, value in _claim_signatures(sentence, match.end() if match else None):
                    values = claims.setdefault(signature, {})
                    values.setdefault(value, []).append(evidence)

    def relevance(text):
        return len(set(re.findall(r"\w+", text.casefold())) & focus_words)

    def ranked(groups):
        for group in groups:
            group["evidence"].sort(key=lambda item: -relevance(item["text"]))
        return sorted(groups, key=lambda group: -max(
            relevance(group["topic"]), *(relevance(item["text"]) for item in group["evidence"])))

    shared, unique, contradictions = [], [], []
    for group in topics.values():
        evidence = group["evidence"]
        section = shared if len({item["source"] for item in evidence}) > 1 else unique
        section.append(group)
    for signature, values in claims.items():
        if len(values) < 2:
            continue
        evidence = [item for items in values.values() for item in items]
        if len({item["source"] for item in evidence}) > 1:
            topic = "…".join(signature[1:])
            contradictions.append({"topic": topic, "evidence": evidence})

    return {"sources": sources, "focus_question": focus, "shared_themes": ranked(shared),
            "contradictions": ranked(contradictions), "unique_facts": ranked(unique)}


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS document_grant (
        project TEXT PRIMARY KEY, enabled INTEGER NOT NULL, revision INTEGER NOT NULL)""")
    db.execute("INSERT OR IGNORE INTO document_grant VALUES('owner',1,1)")
    db.execute("""CREATE TABLE IF NOT EXISTS document_operations (
        job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
        actor TEXT NOT NULL, project TEXT NOT NULL, request_id TEXT NOT NULL,
        binding TEXT NOT NULL, content TEXT NOT NULL, output TEXT NOT NULL UNIQUE COLLATE NOCASE,
        output_sha256 TEXT, file_id TEXT,
        state TEXT NOT NULL CHECK (state IN ('prepared','publishing','saved')),
        UNIQUE(actor,request_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS document_pictures (
        job_id TEXT NOT NULL REFERENCES document_operations(job_id) ON DELETE CASCADE,
        position INTEGER NOT NULL CHECK(position IN (1,2)),
        data BLOB NOT NULL, digest TEXT NOT NULL, width INTEGER NOT NULL,
        height INTEGER NOT NULL, alt TEXT NOT NULL, PRIMARY KEY(job_id,position))""")


def _grant(core):
    return core.one("SELECT enabled,revision FROM document_grant WHERE project='owner'")


def enabled(core):
    return bool(_grant(core).get("enabled"))


def set_enabled(core, actor, enabled):
    with core.lock:
        check(type(enabled) is bool and core.desktop_session(actor),
              "Change document copy access on your signed-in PC.")
        core.sql("""UPDATE document_grant SET enabled=?,revision=revision+1
                    WHERE project='owner' AND enabled<>?""", int(enabled), int(enabled))
        return {"enabled": enabled}


OFFICE_SOURCE_TYPES = frozenset({".txt", ".md", ".docx", ".pdf", ".csv", ".xlsx"})


def _inputs(core, names):
    return [{"name":name, "sha256":sha256(projects.read(core, name, projects.OWNER)).hexdigest(),
             "artifact":core.one("SELECT id,revision FROM artifacts WHERE normalized=?", name.casefold())}
            for name in names]


def prepare(core, data, actor, project, origin, *, edited=False):
    """The PC composer's save option or a routed creation request selects this path."""
    selection = data.get("saveCopy", False)
    check(type(selection) is bool, "Choose Draft or Save a copy.")
    if not selection:
        return None
    with core.lock:
        check(origin == "desktop" and project == projects.OWNER and core.desktop_session(actor),
              "Save a document copy from the signed-in PC.")
        mode = data.get("mode")
        check(mode in (EDIT_FORMATS if edited else FORMATS) and not any(data.get(k) for k in (
            "links","targets","due","option","window","desktopScope","desktopAuto","path","name","open")),
            "Use Word or Slides with Relay attachments only. Remove links, schedules and PC targets.")
        names = data.get("files", [])
        check(isinstance(names, list) and len(names) <= 4 and all(isinstance(n,str) for n in names),
              "Use up to four attached files.")
        request, digest = projects.request_key(data)
        check(request, "A stable request ID is required to save a copy.")
        grant = _grant(core)
        check(grant.get("enabled"), "Enable document copies in Local settings.")
        return dict(actor=actor, project=project, mode=mode, request=request, digest=digest,
                    revision=grant["revision"], inputs=_inputs(core, names))


def validate(core, job):
    with core.lock:
        meta = job["context"]
        spec = meta["document"]
        check(job["origin"] == "desktop" and job["project"] == spec["project"] == projects.OWNER
              and job["actor"] == spec["actor"] == meta.get("owner") and core.desktop_session(job["actor"]),
              "Use the original PC sign-in for this document.")
        check(job["mode"] == spec["mode"] and job["mode"] in (EDIT_FORMATS if "edited" in spec else FORMATS)
              and job["request_id"] == spec["request"] and job["request_hash"] == spec["digest"]
              and bool(meta.get("offline")) == core.offline and not meta.get("targets") and not meta.get("links")
              and "workbook" not in meta and "revision" not in meta and not meta.get("auto"),
              "The document request changed. Send a new request.")
        grant = _grant(core)
        check(grant.get("enabled") and grant["revision"] == spec["revision"],
              "Document copy access changed. Send a new request.")
        check(_inputs(core, job["files"]) == spec["inputs"],
              "An attachment changed. Check the source and send a new request.")


def _receipt(core, jid):
    return core.one("SELECT * FROM document_operations WHERE job_id=?", jid)


def has_receipt(core, jid):
    return bool(_receipt(core, jid))


def _reserve(core, job, plan):
    jid, mode = job["id"], job["mode"]
    check(re.fullmatch("[0-9a-f]{24}", jid), "Invalid document ID.")
    spec = job["context"]["document"]
    binding = sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()
    identity = (job["actor"], job["project"], job["request_id"], binding)
    op = _receipt(core, jid)
    if plan is not None:
        check(isinstance(plan,dict) and set(plan) == {"kind","name","content"}
              and plan["kind"] == "write_file" and plan["name"] == f"Relay-{jid[:8]}.{mode}"
              and isinstance(plan["content"],str) and 0 < len(plan["content"].strip()) <= 50000,
              "Only a complete Word, PDF or Slides draft can be saved as a new copy.")
    if not op and plan is not None:
        title = descriptive_name(plan["content"], mode, "Presentation" if mode=="pptx" else "Document")
        with files._folder(core.desk.files) as folder:
            existing = {p.name.casefold() for p in folder.iterdir()}
        existing.update(row["output"].casefold() for row in core.many("SELECT output FROM document_operations"))
        existing.update(row["normalized"] for row in core.many("SELECT normalized FROM artifacts"))
        output = available_name(title, lambda name: name.casefold() in existing)
        # Store the first complete draft before staging. A failed save never
        # needs another generation, which could produce different text.
        # Freeze sanitized public thumbnails with the draft. Retrying a
        # publication must not fetch a new image for an old attribution.
        photos = job.get("_publicPictures", ())
        with core.db:
            core.sql("BEGIN IMMEDIATE")
            core.sql("""INSERT INTO document_operations
                (job_id,actor,project,request_id,binding,output,content,state)
                VALUES(?,?,?,?,?,?,?,'prepared')""", jid, *identity, output, plan["content"])
            if photos:
                from public_pictures import Photo
                check(mode=="pptx" and not job["files"] and len(photos)<=2,
                      "Check the public slide pictures.")
                for i, photo in enumerate(photos,1):
                    check(isinstance(photo,Photo) and 0<len(photo.data)<=1024*1024,
                          "Check the size of the slide pictures.")
                    core.sql("INSERT INTO document_pictures VALUES(?,?,?,?,?,?,?)",jid,i,photo.data,
                             sha256(photo.data).hexdigest(),photo.width,photo.height,photo.alt)
    op = _receipt(core, jid)
    check(op and tuple(op[k] for k in ("actor","project","request_id","binding")) == identity
          and (plan is None or op["content"] == plan["content"]),
          "The original document receipt is missing or changed. Check Relay Files.")
    safe_name(op["output"], {"."+mode})
    base = descriptive_name(op["content"], mode, "Presentation" if mode=="pptx" else "Document")
    check(op["output"] == f"Relay-{jid}.{mode}" or matches_name(base, op["output"]),
          "The reserved document name changed. Check Relay Files.")
    return op


def _pictures(core, job):
    from presentation_media import Picture, resolve
    rows = core.many("SELECT * FROM document_pictures WHERE job_id=? ORDER BY position",job["id"])
    if not rows:
        return resolve(core,job)
    check(not job["files"] and all(row["position"]==i and sha256(row["data"]).hexdigest()==row["digest"]
                                    for i,row in enumerate(rows,1)), "The saved slide pictures changed.")
    return tuple(Picture(row["data"], row["width"], row["height"], row["alt"]) for row in rows)


def _verify(raw, mode, content, pictures=(), sources=(), legacy=False, literal_links=()):
    """Compare the reopened paragraphs or slide text with the complete source draft."""
    if mode == "pdf":
        import pdf_copy
        pdf_copy.verify(raw, content)
        return
    verify_zip(raw)
    body = clean(content.strip())
    if mode == "docx":
        from docx import Document
        doc = Document(BytesIO(raw))
        expected = [line.lstrip("# ") if line.startswith("#") else
                    line[2:] if line.startswith(("- ", "* ")) else line for line in body.splitlines()]
        check(any(s.strip() for s in expected) and not doc.tables
              and [p.text for p in doc.paragraphs] == expected, "The Word copy failed verification.")
    else:
        from pptx import Presentation
        deck = Presentation(BytesIO(raw))
        if not legacy:
            from presentation_export import verify
            return verify(deck, body, pictures, sources, literal_links=literal_links)
        parts = slide_sections(body)
        check(len(deck.slides) == len(parts) > 0, "The slide count changed.")
        for n, (slide, part) in enumerate(zip(deck.slides, parts), 1):
            lines = [line.strip().lstrip("#*- ") for line in part.splitlines() if line.strip()]
            expected = [f"{n:02d} / {len(parts):02d}", lines[0], "\n\n".join("•   "+s for s in lines[1:])]
            check(any(lines) and [shape.text.replace("\v", "\n") for shape in slide.shapes] == expected,
                  f"Slide {n} failed verification.")


def _publish(core, job, folder, op, guard, media):
    if job["mode"] == "pdf":
        import pdf_copy
        data = pdf_copy.build(op["content"])
    else:
        data = make_file(op["output"], op["content"]) if not media else make_file(
            op["output"], op["content"], pictures=media[0], sources=media[1], literal_links=media[3])
    dest = folder / op["output"]
    with core.lock:
        guard()
        validate(core, job)
        if _receipt(core, job["id"])["state"] != "prepared":
            return
        files._require_absent(dest)
        stream = tempfile.NamedTemporaryFile(dir=folder, prefix=".relay-", suffix=".tmp", delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            files._write(stream, data)
        staged = files._read(temp, SIZES, full=True)[0]
        check(staged == data, "The staged document changed.")
        _verify(staged, job["mode"], op["content"], *media)
        with core.lock:
            validate(core, job)
            check(files._read(temp, SIZES, full=True)[0] == data, "The staged document changed.")
            guard()
            claim = core.sql("""UPDATE document_operations SET state='publishing',output_sha256=?,file_id=?
                                WHERE job_id=? AND state='prepared'""",
                             sha256(data).hexdigest(), operations._file_id(temp), job["id"])
            if claim.rowcount != 1:
                return
            try:
                operations._publish(temp, dest)
            except OSError:
                if temp.exists() and not dest.exists():
                    core.sql("""UPDATE document_operations SET state='prepared',output_sha256=NULL,file_id=NULL
                                WHERE job_id=? AND state='publishing'""", job["id"])
                raise
            _record(core, job, folder, _receipt(core, job["id"]), media)
    finally:
        temp.unlink(missing_ok=True)


def _record(core, job, folder, op, media):
    path = folder / op["output"]
    check(path.exists(), "The document copy is missing. Check Relay Files before sending a new request.")
    raw = files._read(path, SIZES, full=True)[0]
    check(sha256(raw).hexdigest() == op["output_sha256"] and operations._file_id(path) == op["file_id"],
          "The document copy changed. Relay will not overwrite it.")
    try:
        _verify(raw, job["mode"], op["content"], *media)
    except ValueError:
        if job["mode"] != "pptx" or media[2]:
            raise
        # Recover existing verified copies without enabling any links in new writes.
        from presentation_media import literal_links

        old_links = literal_links(core, job)
        if not old_links:
            raise
        _verify(raw, job["mode"], op["content"], *media[:3], old_links)
    if op["state"] == "publishing":
        with core.db:
            core.sql("BEGIN IMMEDIATE")
            core.register_artifact(op["output"], op["project"], op["output_sha256"])
            core.update(job["id"], output=op["output"])
            core.sql("UPDATE document_operations SET state='saved' WHERE job_id=?", job["id"])


@files._errors
def execute(core, job, plan, guard, log, stage):
    stage("Preparing a separate document copy")
    with core.lock:
        guard()
        validate(core, job)
        op = _reserve(core, job, plan)
    stage("Saving and verifying the document")
    media = ()
    if job["mode"] == "pptx":
        from orchestrator import source_links
        legacy = op["output"] == f"Relay-{job['id']}.pptx" and op["state"] != "prepared"
        media = (_pictures(core, job), source_links(job["context"]), legacy, ())
    with files._folder(core.desk.files) as folder:
        if op["state"] == "prepared":
            _publish(core, job, folder, op, guard, media)
        with core.lock:
            guard()
            validate(core, job)
            current = _receipt(core, job["id"])
            if op["state"] != "prepared" or current["state"] != "saved":
                _record(core, job, folder, current, media)
    status = f"Saved and verified {op['output']} in Relay Files."
    log(status)
    return op["content"] + "\n\n" + status, op["output"]
