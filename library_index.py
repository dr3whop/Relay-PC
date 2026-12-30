"""Explicit, project-local FTS5 imports. Only fresh original bytes supply quotations."""
from hashlib import sha256
import json
import re
import secrets
import sqlite3
import time
import unicodedata
from zipfile import BadZipFile
from zlib import error as CompressionError

from desk import check, safe_name
import project_spaces
import projects
import library_ocr
import source_passages
import space_files


MAX_FILES = 24
MAX_BYTES = 32 * 1024 * 1024
MAX_CHARS = 2_000_000
MAX_PASSAGES = 12_000
MAX_RESULTS = 8
_STALE = "This source changed or is unavailable. Check the original and index it again."
_QUERY = "Search for up to ten words or a filename, using at most 160 characters."


def migrate(db):
    """Run inside projects.migrate after project_spaces. FTS stays optional at startup."""
    db.execute("""CREATE TABLE IF NOT EXISTS library_sources (
        id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES project_spaces(id),
        name TEXT NOT NULL, normalized TEXT NOT NULL, sha256 TEXT NOT NULL,
        parser INTEGER NOT NULL, bytes INTEGER NOT NULL, chars INTEGER NOT NULL,
        count INTEGER NOT NULL, coverage TEXT NOT NULL, indexedAt REAL NOT NULL,
        UNIQUE(project, normalized))""")
    library_ocr.migrate(db)
    import knowledge_vault

    knowledge_vault.migrate(db)


def _table(project):
    # A separate corpus keeps matching and BM25 statistics private to this project.
    # SQL identifiers contain only a fixed prefix and server-computed hex digits.
    check(project == projects.OWNER or space_files.is_named(project), _STALE)
    return "library_fts_" + sha256(project.encode()).hexdigest()[:32]


def _source(core, project, name):
    safe_name(name, source_passages.TYPES)
    import knowledge_vault

    imported = knowledge_vault.folder_source(core, project, name)
    if imported is not None:
        return imported
    if space_files.is_named(project):
        return space_files.read(core, project, name)
    check(project == projects.OWNER, _STALE)
    row = core.one("SELECT name FROM artifacts WHERE normalized=?", name.casefold())
    # Require an exact Personal filename, including for manually placed files.
    # An alternate filesystem spelling must never bypass a paired artifact row.
    check(row["name"] == name if row else any(f["name"] == name for f in core.desk.listing()), _STALE)
    try:
        return projects.read(core, name, project)
    except (BadZipFile, CompressionError, EOFError, NotImplementedError):
        # Personal files may have been replaced since their original upload.
        raise ValueError(_STALE) from None


def _verified(core, row):
    """Return current bytes or None, including on a missing file or changed owner."""
    if row["parser"] not in source_passages.VERSIONS:
        return None
    try:
        raw = _source(core, row["project"], row["name"])
    except (OSError, ValueError):
        return None
    return raw if sha256(raw).hexdigest() == row["sha256"] else None


def linked_receipts(core, project, names):
    """Return existing Library references for the original job inputs only."""
    receipts = []
    for name in names[:2]:
        row = core.one("SELECT * FROM library_sources WHERE project=? AND name=?", project, name)
        if row and _verified(core, row) is not None:
            receipts.append({key: row[key] for key in ("id", "name", "sha256")})
    return receipts


def _public(row, current):
    return dict(id=row["id"], name=row["name"], sha256=row["sha256"], count=row["count"],
                indexedAt=row["indexedAt"], current=current,
                coverage=json.loads(row["coverage"]) if current else None)


def _id(value):
    check(isinstance(value, str) and re.fullmatch("[a-f0-9]{24}", value), _STALE)
    return value


def _lookup(core, project, source_id):
    row = core.one("SELECT * FROM library_sources WHERE project=? AND id=?", project, _id(source_id))
    check(row, _STALE)
    return row


def _remove(core, project, source_id):
    table = _table(project)
    core.sql(f"DELETE FROM {table} WHERE source=?", source_id)
    core.sql("DELETE FROM library_sources WHERE project=? AND id=?", project, source_id)
    library_ocr.forget_semantic(core, project, source_id)
    if not core.one("SELECT 1 FROM library_sources WHERE project=?", project):
        core.sql(f"DROP TABLE {table}")


def invalidate(core, project, name):
    """Internal deletion hook. Caller holds core.lock and the file removal transaction."""
    if not core.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='library_sources'"):
        return
    row = core.one("SELECT id FROM library_sources WHERE project=? AND normalized=?", project, name.casefold())
    if row:
        _remove(core, project, row["id"])


def index(core, session, project, version, name, *, markdown=False):
    with core.lock:
        project_spaces.require_current(core, session, project, version)
        raw = _source(core, project, name)
    # Parsing may take time. Keep Stop, sign-out and project changes responsive.
    doc = (source_passages.extract(name, raw, version=None) if markdown
           else source_passages.extract(name, raw))
    passages = doc["passages"]
    chars = doc["coverage"]["chars"]
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        project_spaces.require_current(core, session, project, version)
        check(_source(core, project, name) == raw, _STALE)
        label = name.casefold()
        old = core.one("SELECT * FROM library_sources WHERE project=? AND normalized=?", project, label)
        if (old and old["name"] == name and old["sha256"] == doc["sha256"]
                and (old["parser"] == doc["version"] or
                     old["parser"] == source_passages.MARKDOWN_VERSION and doc["version"] == source_passages.VERSION)):
            project_spaces.require_current(core, session, project, version)
            return _public(old, True)
        used = core.one("""SELECT count(*) files, coalesce(sum(bytes),0) bytes,
                           coalesce(sum(chars),0) chars, coalesce(sum(count),0) passages
                           FROM library_sources WHERE project=? AND normalized<>?""", project, label)
        check(used["files"] < MAX_FILES and used["bytes"] + len(raw) <= MAX_BYTES
              and used["chars"] + chars <= MAX_CHARS and used["passages"] + len(passages) <= MAX_PASSAGES,
              "This project reached its library limit. Forget an indexed source first.")
        if old:
            _remove(core, project, old["id"])
        table = _table(project)
        try:
            core.sql(f"""CREATE VIRTUAL TABLE IF NOT EXISTS {table} USING fts5(
                      source UNINDEXED, passage UNINDEXED, name, body, tokenize='unicode61 remove_diacritics 2')""")
        except sqlite3.OperationalError as error:
            if "no such module: fts5" in str(error).lower():
                raise ValueError("Local library search requires SQLite FTS5.") from None
            raise
        sid = secrets.token_hex(12)
        core.sql("""INSERT INTO library_sources
                  (id,project,name,normalized,sha256,parser,bytes,chars,count,coverage,indexedAt)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?)""", sid, project, name, label, doc["sha256"], doc["version"],
                  len(raw), chars, len(passages), json.dumps(doc["coverage"]), time.time())
        core.db.executemany(f"INSERT INTO {table}(source,passage,name,body) VALUES(?,?,?,?)",
                            ((sid, p["id"], name, p["text"]) for p in passages))
        check(_source(core, project, name) == raw, _STALE)
        project_spaces.require_current(core, session, project, version)
        return _public(_lookup(core, project, sid), True)


def list_sources(core, session, project, version):
    with core.lock:
        project_spaces.require_current(core, session, project, version)
        rows = core.many("SELECT * FROM library_sources WHERE project=? ORDER BY indexedAt DESC", project)
        result = [_public(row, _verified(core, row) is not None) for row in rows]
        project_spaces.require_current(core, session, project, version)
        return result


def _citation(row, passage):
    # Plain untrusted text only. No HTML highlighting, links or generated commands.
    return dict(id=row["id"], name=row["name"], sha256=row["sha256"], passage=passage["id"],
                locator={k:v for k,v in passage.items() if k not in ("id", "text")}, quote=passage["text"])


def reopen(core, session, project, version, source_id, passage):
    return reopen_checked(core, project, source_id, passage,
                          lambda: project_spaces.require_current(core, session, project, version))


def reopen_checked(core, project, source_id, passage, authorize):
    with core.lock:
        authorize()
        row = _lookup(core, project, source_id)
        check(type(passage) is int and 1 <= passage <= row["count"], _STALE)
        raw = _verified(core, row)
        check(raw is not None, _STALE)
    if json.loads(row["coverage"]).get("ocrPages"):
        items = source_passages.extract(row["name"], raw)["passages"]
        with core.lock:
            library_ocr.extend(core, row, items)
            check(passage <= len(items), _STALE)
            item = items[passage - 1]
    else:
        item = source_passages.reopen(row["name"], raw, row["sha256"], passage, row["parser"])
    with core.lock:
        authorize()
        check(_verified(core, _lookup(core, project, source_id)) == raw, _STALE)
        return _citation(row, item)


def _query(q):
    check(isinstance(q, str) and len(q) <= 160 and q.isprintable(), _QUERY)
    terms = re.findall(r"[^\W_]+", unicodedata.normalize("NFC", q))
    check(1 <= len(terms) <= 10, _QUERY)
    # Never expose MATCH operators, filters, prefix expansion or raw SQL.
    return " AND ".join('"' + token + '"' for token in terms)


def search(core, session, project, version, q, limit=6):
    with core.lock:
        project_spaces.require_current(core, session, project, version)
        check(type(limit) is int and 1 <= limit <= MAX_RESULTS, "Choose one to eight results.")
        query, table = _query(q), _table(project)
        has_sources = bool(core.one("SELECT 1 FROM library_sources WHERE project=?", project))
        semantic = library_ocr.semantic_hits(core, project, table, q, has_sources=has_sources)
        if not has_sources:
            return dict(hits=[], truncated=False)
        keywords = core.many(f"""SELECT f.source,f.passage,f.body FROM {table} f
            JOIN library_sources s ON s.project=? AND s.id=f.source AND s.name=f.name
            WHERE {table} MATCH ? ORDER BY f.rank,f.source,f.passage LIMIT ?""",
            project, query, MAX_PASSAGES)
        candidates, seen = [], set()
        for rank in range(max(len(keywords), len(semantic))):
            for matches in (keywords, semantic):
                if rank < len(matches):
                    match = matches[rank]
                    key = (match["source"], match["passage"])
                    if key not in seen:
                        seen.add(key)
                        candidates.append(match)
    hits, parsed = [], {}
    for match in candidates:
        sid = match["source"]
        if sid not in parsed:
            with core.lock:
                project_spaces.require_current(core, session, project, version)
                row = _lookup(core, project, sid)
                raw = _verified(core, row)
            items = []
            if raw is not None:
                try:
                    if row["parser"] == source_passages.MARKDOWN_VERSION:
                        items = source_passages.extract(row["name"], raw, version=row["parser"])["passages"]
                    else:
                        items = source_passages.extract(row["name"], raw)["passages"]
                    with core.lock:
                        library_ocr.extend(core, row, items)
                except ValueError:
                    items = []  # An unreadable original can never supply a hit.
            parsed[sid] = row, items
        row, items = parsed[sid]
        n = match["passage"]
        if type(n) is int and 1 <= n <= len(items) and match["body"] == items[n-1]["text"]:
            hits.append(_citation(row, items[n-1]))
            if len(hits) > limit:
                break
    with core.lock:
        project_spaces.require_current(core, session, project, version)
        # Forget, replacement, edits or project switches during parsing invalidate the response.
        for sid in {hit["id"] for hit in hits}:
            check(_verified(core, _lookup(core, project, sid)) is not None, _STALE)
        project_spaces.require_current(core, session, project, version)
        return dict(hits=hits[:limit], truncated=len(hits) > limit)


def forget(core, session, project, version, source_id):
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        project_spaces.require_current(core, session, project, version)
        _remove(core, project, _lookup(core, project, source_id)["id"])
        return {"removed":True}


def dispatch(core, session, project, version, data):
    """Accept only typed operations on the authenticated project."""
    actions = {
        "list": ((), lambda *args: {"sources":list_sources(*args)}),
        "index": (("name",), lambda *args: index(*args, markdown=not core.offline)),
        "search": (("q",), search),
        "reopen": (("id", "passage"), reopen),
        "forget": (("id",), forget),
    }
    op=data.get("op")
    check(type(op) is str and op in actions, "Choose an available Library action.")
    fields, action=actions[op]
    check(data.keys()=={"op",*fields},"Check the Library request and try again.")
    result=action(core,session,project,version,*(data[field] for field in fields))
    if op=="search" and not result["truncated"]:
        import dated_comparison
        changes=dated_comparison.summarize(result["hits"])
        if changes:
            result["changes"]=changes
    return result
