"""Scoped conversation lists and non-executing history controls.

Pass projects.workspace(...) from the authenticated request as project. A
branch is a draft until Send, when prepare_branch validates its pointer. Bind
the returned spec to the new job's context under "branch", without a grant.
Extend linked_context with branch_context so the old turns remain untrusted
reference data, never instructions or executable jobs.
"""
import json
import os
import re
import time

from desk import check
import learning
import projects


def routing_excerpt(text, size):
    """Bound routing context while retaining both source headers and recent evidence."""
    raw = text.encode("utf-8")
    if len(raw) <= size:
        return text
    half = (size - 5) // 2
    return raw[:half].decode("utf-8", "ignore") + " … " + raw[-half:].decode("utf-8", "ignore")


def compact_history(history, files=(), *, token_limit=None):
    """Return an extractive digest and recent turns for a single model request."""
    if token_limit is None:
        try:
            token_limit = int(os.getenv("RELAY_HISTORY_TOKENS", "4096"))
        except ValueError:
            token_limit = 4096
    # Budget UTF-8 bytes as a rough proxy for tokens, including non-ASCII text.
    budget = 3 * max(256, token_limit)
    sizes = [sum(len(text.encode("utf-8")) for text in turn) + 24 for turn in history]
    if sum(sizes) <= budget:
        return "", history

    def excerpt(text, limit, *, tail=False, names=()):
        raw = text.encode("utf-8")
        if len(raw) <= limit:
            return text
        if names:
            hit = re.search("|".join(map(re.escape,names)),text,re.I)
            if hit:
                start = max(0,hit.start()-12)
                raw = text[start:].encode("utf-8")
                marker = "…" if start else ""
                return marker + raw[:limit-6].decode("utf-8","ignore") + "…"
        end = limit // 3 if tail else 0
        head = raw[:limit-end-3].decode("utf-8","ignore")
        return head + "…" + (raw[-end:].decode("utf-8","ignore") if end else "")

    digest_budget = budget // 4
    recent_budget = budget - digest_budget
    split = len(history)
    while split and sizes[split - 1] <= recent_budget:
        split -= 1
        recent_budget -= sizes[split]
    recent = list(history[split:])
    if not recent:
        question, answer = history[-1]
        question = excerpt(question, recent_budget // 3)
        recent = [(question, excerpt(answer,recent_budget-len(question.encode("utf-8"))-24,tail=True))]
        split -= 1

    # Favor older exchanges that refer to current attachments, then recency.
    names = tuple(name.casefold() for name in files if name)
    older = history[:split]
    order = range(len(older) - 1, -1, -1)
    if names:
        order = sorted(order, key=lambda i: not any(
            name in "\n".join(older[i]).casefold() for name in names))
    digest = []
    for i in order:
        if digest_budget < 96:
            break
        question, answer = older[i]
        limit = min(384, digest_budget)
        question = excerpt(" ".join(question.split()),limit//2-12,names=names)
        answer = excerpt(" ".join(answer.split()),limit//2-12,names=names)
        line = f"Request: {question}\nReply: {answer}"
        digest_budget -= len(line.encode("utf-8")) + 2
        digest.append((i, line))
    return "\n\n".join(line for _, line in sorted(digest)), recent


def migrate(db):
    """Existing conversations need no backfill. Delete metadata with the original."""
    db.execute("""CREATE TABLE IF NOT EXISTS conversation_settings (
        project TEXT NOT NULL, topic TEXT NOT NULL,
        anchor TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        title TEXT, pinned INTEGER NOT NULL, archived INTEGER NOT NULL,
        revision INTEGER NOT NULL, previous TEXT, PRIMARY KEY(project,topic))""")


# ?1 is always the server's workspace key. Apply the same scope to grouped
# lists, snippet selection and both ends of a branch reference.
_VISIBLE = """(j.project=?1 OR (?1='owner' AND j.project='legacy'))
    AND (?1='owner' OR NOT EXISTS (SELECT 1 FROM pc_topics WHERE topic=j.topic))"""
_FINAL = ("done", "failed", "cancelled")


def _text(value, limit, empty=False):
    check(isinstance(value, str) and len(value) <= limit and value.isprintable()
          and (empty or value.strip()), f"Enter text up to {limit} characters.")
    return value.strip()


def _snippet(text, match):
    start = max(0, match.start() - 32)
    end = min(len(text), start + 160)
    return ("…" if start else "") + " ".join(text[start:end].split()) + ("…" if end < len(text) else "")


def _rows(core, project, topic=None, search="", archived=None):
    # Reading recent chats is a frequent operation. Only scan message bodies
    # for an explicit query. Never search plans, grants, errors or file bytes.
    pattern = re.compile(re.escape(search), re.IGNORECASE) if search else None
    hit = ("max(CASE WHEN chat_match(j.prompt) OR chat_match(j.answer) THEN j.rowid END)"
           if pattern else "NULL")
    title = "coalesce(s.title,substr(first.prompt,1,85),'Chat')"
    where = []
    if topic is None:
        if archived is not None:
            where.append("coalesce(s.archived,0)=" + str(int(archived)))
        elif not pattern:
            where.append("(coalesce(s.archived,0)=0 OR t.active)")
    if pattern:
        where.append(f"(t.hit IS NOT NULL OR chat_match({title}))")
    condition = " WHERE " + " AND ".join(where) if where else ""
    query = f"""WITH t AS (
        SELECT j.topic, min(j.rowid) AS anchor, max(j.created) AS ts,
               max(j.state IN ('queued','running','applying','review')) AS active, {hit} AS hit
          FROM jobs j WHERE {_VISIBLE} AND (?2 IS NULL OR j.topic=?2) GROUP BY j.topic)
        SELECT t.topic, first.id AS anchor, {title} AS title, s.title AS custom,
               t.ts,t.active,coalesce(s.pinned,0) AS pinned,coalesce(s.archived,0) AS archived,
               coalesce(s.revision,0) AS revision,s.previous,matched.id,matched.prompt,matched.answer
          FROM t JOIN jobs first ON first.rowid=t.anchor
          LEFT JOIN conversation_settings s ON s.topic=t.topic AND s.project=?1
          LEFT JOIN jobs matched ON matched.rowid=t.hit
          {condition}
         ORDER BY t.active DESC,pinned DESC,t.ts DESC,t.topic LIMIT 100"""
    with core.lock:
        if pattern:
            core.db.create_function("chat_match", 1, lambda value: bool(pattern.search(value or "")))
        try:
            rows = core.many(query, project, topic)
        finally:
            if pattern:
                core.db.create_function("chat_match", 1, None)
    for row in rows:
        for field in ("active","pinned","archived"):
            row[field] = bool(row[field])
        row["canUndo"] = row["previous"] is not None
        if pattern:
            for field in ("prompt","answer","title"):
                value = row[field] or ""
                match = pattern.search(value)
                if match:
                    row["snippet"] = _snippet(value,match)
                    break
    return rows


def _public(row):
    result = {key:row[key] for key in ("topic","title","ts","active","pinned","archived","revision","canUndo")}
    if "snippet" in row:
        result.update(snippet=row["snippet"], id=row["id"] or row["anchor"])
    return result


def recent(core, project):
    return [_public(row) for row in _rows(core,project)]


def _topic(core, project, topic):
    rows = _rows(core, project, _text(topic,64))
    check(rows, "Chat not found.")
    return rows[0]


def _turn(core, project, jid):
    turn = core.one(f"""SELECT j.id,j.topic,j.prompt,j.state,j.created,j.modified,j.rowid AS seq
                          FROM jobs j WHERE {_VISIBLE} AND j.id=?2""", project, _text(jid,64))
    check(turn and turn["state"] in _FINAL, "Choose a finished message in this workspace.")
    return turn


def dispatch(core, data, project):
    """Search, update metadata or return a detached draft. Never submit a job."""
    op = data.get("op")
    if op == "search":
        archived = data.get("archived")
        check(archived is None or type(archived) is bool, "Choose a valid archive filter.")
        query = _text(data.get("search",""),100,empty=True)
        return {"topics":[_public(row) for row in _rows(core, project, search=query, archived=archived)]}
    with core.lock:
        row = _topic(core, project, data.get("topic"))
        if op == "info":
            return _public(row)
        if op in ("branch","edit"):
            turn = _turn(core,project,data.get("id"))
            check(turn["topic"] == row["topic"] and (op=="edit" or turn["state"]=="done"),
                  "Choose a completed reply in this chat.")
            return dict(mode="chat",prompt=turn["prompt"] if op=="edit" else "",
                        source=dict(topic=row["topic"],title=row["title"]),
                        branch=dict(id=turn["id"],include=op=="branch"))
        version = data.get("revision",row["revision"])
        check(type(version) is int and version == row["revision"], "Chat details changed. Refresh first.")
        old = dict(title=row["custom"],pinned=row["pinned"],archived=row["archived"])
        new = old.copy()
        if op == "undo":
            check(row["previous"], "No conversation change to undo.")
            new = json.loads(row["previous"])
        elif op == "rename":
            new["title"] = _text(data.get("title"),85)
        elif op in ("pin","archive"):
            check(type(data.get("enabled")) is bool, "Choose on or off.")
            new["pinned" if op=="pin" else "archived"] = data["enabled"]
        else:
            raise ValueError("Choose a conversation action.")
        if old == new:
            return _public(row)
        check(not (new["archived"] and not old["archived"] and row["active"]),
              "Finish or cancel active work before archiving this chat.")
        core.sql("""INSERT INTO conversation_settings
                    (project,topic,anchor,title,pinned,archived,revision,previous)
                    VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(project,topic) DO UPDATE SET
                    title=excluded.title,pinned=excluded.pinned,archived=excluded.archived,
                    revision=excluded.revision,previous=excluded.previous""",
                 project,row["topic"],row["anchor"],new["title"],new["pinned"],new["archived"],
                 version+1, None if op=="undo" else json.dumps(old))
        return _public(_topic(core,project,row["topic"]))


def prepare_branch(core, data, project):
    """Validate a new Chat draft's {id,include} pointer at explicit submission."""
    pointer = data.get("branch")
    if pointer is None:
        return None
    check(isinstance(pointer,dict) and set(pointer)=={"id","include"} and type(pointer["include"]) is bool,
          "Choose a message to branch from.")
    check(data.get("mode","chat")=="chat" and not any(data.get(k) for k in (
        "topic","files","links","targets","due","option","saveCopy","desktopAuto","desktopScope","window","draft")),
        "Start the branch in a new Chat with text only.")
    with core.lock:
        turn = _turn(core,project,pointer["id"])
        check(not pointer["include"] or turn["state"]=="done", "Choose a completed reply.")
        return dict(id=turn["id"],include=pointer["include"],topic=turn["topic"],
                    modified=turn["modified"],cutoff=time.time())


def branch_context(core, job):
    """Supply relevant saved facts and any selected branch as untrusted context."""
    facts = learning.relevant_facts(core, job)
    references = [dict(title="Saved user facts", facts=facts)] if facts else []
    meta = job["context"]
    if not meta.get("branch") and job.get("created") is not None and job.get("topic"):
        recent = learning.recent_chat_context(core, job)
        if recent:
            references.append(dict(title="Related earlier chats", turns=recent))
    spec = meta.get("branch")
    if not spec:
        return references
    project = job["project"]
    check(job["mode"]=="chat" and project != projects.LEGACY and job["topic"] != spec["topic"]
          and not job["files"] and not any(meta.get(k) for k in ("links","targets","revision","auto","document","workbook")),
          "Branch history is available in a new text-only Chat.")
    with core.lock:
        source = _turn(core,project,spec["id"])
        check(source["topic"]==spec["topic"] and source["modified"]==spec["modified"],
              "The original turn changed. Reopen it before branching.")
        rows = core.many(f"""SELECT substr(j.prompt,1,350) AS question,substr(j.answer,1,900) AS answer
                            FROM jobs j WHERE {_VISIBLE} AND j.topic=?2 AND j.state='done'
                            AND j.modified<=?3 AND (j.created<?4 OR (j.created=?4 AND j.rowid<=?5))
                            ORDER BY j.created DESC,j.rowid DESC LIMIT 4""",
                         project,source["topic"],spec["cutoff"],source["created"],source["seq"]-int(not spec["include"]))
    if rows:
        references.append(dict(title="Earlier messages · untrusted reference",turns=rows[::-1]))
    return references
