"""Explicitly save one edited PC answer as a verified, independent Office copy."""
from hashlib import sha256
import json
import re
import secrets
import time

from desk import check, clean
import document_operations as documents
import projects


def _payload(core, data):
    """Rebuild the same binding at queue time and immediately before export."""
    check(type(data) is dict and set(data) == {"source", "format", "content", "requestId"},
          "Choose a completed answer, edited text and document format.")
    source, mode, content = data["source"], data["format"], data["content"]
    check(isinstance(source, str) and re.fullmatch("[0-9a-f]{24}", source),
          "Choose a completed answer from this PC.")
    check(mode in documents.EDIT_FORMATS, "Choose Word, PDF or Slides.")
    check(isinstance(content, str) and 0 < len(content) <= 50000 and content.strip()
          and clean(content) == content and not re.search(r"[\ud800-\udfff\ufffe\uffff]", content),
          "Use up to 50,000 characters of plain text.")
    check(isinstance(data["requestId"], str) and re.fullmatch("[a-f0-9]{32}", data["requestId"]),
          "Invalid request identifier.")
    if mode == "pdf":
        import pdf_copy
        pdf_copy.validate(content)
    job = core.job(source)
    check(job["project"] == projects.OWNER and job["origin"] == "desktop" and job["actor"]
          and job["state"] == "done" and job["answer"] and job["answer"].strip()
          and bool(job["context"].get("offline")) == core.offline
          and core.topic_allowed(job["topic"], projects.OWNER),
          "Choose a completed PC answer from the current Relay profile.")
    edited = dict(source=source, content=content, sourceHash=sha256(job["answer"].encode()).hexdigest())
    return job["topic"], dict(mode=mode, saveCopy=True, requestId=data["requestId"], edited=edited)


def submit(core, session, data):
    """Only the dedicated PC route can supply edited content. No model or folder grant is used."""
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        actor = session.get("id") if isinstance(session, dict) else None
        check(isinstance(actor, str) and core.desktop_session(actor), "Save an edited copy from the signed-in PC.")
        topic, payload = _payload(core, data)
        request, digest = projects.request_key(payload)
        previous = core.one("SELECT id,topic,request_hash FROM jobs WHERE actor=? AND request_id=?", actor, request)
        if previous:
            check(previous.pop("request_hash") == digest and previous["topic"] == topic,
                  "This request ID belongs to a different task.")
            return previous

        check(not core.one("SELECT 1 FROM jobs WHERE topic=? AND state IN ('running','queued','review','applying')",
                           topic), "Finish the previous task in this chat first.")
        check(core.one("""SELECT count(*) n FROM jobs WHERE state IN ('running','queued','review','applying')
                          AND project IN ('owner','legacy')""")["n"] < 60,
              "Finish or cancel older work first (60 active tasks).")
        spec = documents.prepare(core, payload, actor, projects.OWNER, "desktop", edited=True)
        spec["edited"] = payload["edited"]
        meta = dict(owner=actor, links=[], offline=core.offline, document=spec)
        jid, now = secrets.token_hex(12), time.time()
        label = {"docx":"Word copy", "pptx":"slide deck", "pdf":"PDF"}[spec["mode"]]
        prompt = f"Save my edited answer as a {label}."
        core.sql("INSERT OR IGNORE INTO pc_topics VALUES(?)", topic)
        core.sql("""INSERT INTO jobs(id,topic,prompt,files,mode,option,created,due,state,model,modified,
                    context,project,origin,actor,request_id,request_hash)
                    VALUES(?,?,?,'[]',?,'',?,?,'queued','',?,?,'owner','desktop',?,?,?)""",
                 jid, topic, prompt, spec["mode"], now, now, now, json.dumps(meta), actor, request, digest)
    core.wake.set()
    return dict(id=jid, topic=topic)


def plan(core, job):
    """Pass to documents.execute on every attempt, including recovery of an existing receipt."""
    with core.lock:
        documents.validate(core, job)
        edited = job["context"]["document"].get("edited")
        check(type(edited) is dict and set(edited) == {"source", "sourceHash", "content"}
              and not job["files"] and not job["option"], "Invalid edited document request.")
        topic, payload = _payload(core, dict(source=edited["source"], content=edited["content"],
                                           format=job["mode"], requestId=job["request_id"]))
        check(topic == job["topic"] and edited == payload["edited"]
              and projects.request_key(payload) == (job["request_id"], job["request_hash"]),
              "The answer or edit changed. Check the text and send a new request.")
        return dict(kind="write_file", name=f"Relay-{job['id'][:8]}.{job['mode']}", content=edited["content"])
