"""Bounded evidence scores and reversible citation guidance for one workspace."""
from decimal import Decimal
from hashlib import sha256
import json
import re
from time import time


MAX_CASES = 64
LIFETIME = 90 * 86400
METHOD = 1
SOURCES = "citations"
NUMBERS = "print_log"
GRADES = {"passed", "unresolved", "unknown"}
_REFERENCE = re.compile(r"(?<!\w)\[(\d{1,3})\]")
_PERCENT = re.compile(r"\s*([+-]?[0-9]{1,12}(?:\.[0-9]{1,4})?)\s*%\s*[.!]?\s*")


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS evidence_attempts (
        job TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
        project TEXT NOT NULL REFERENCES project_spaces(id) ON DELETE CASCADE,
        profile TEXT NOT NULL, config INTEGER NOT NULL, kind TEXT NOT NULL,
        first TEXT NOT NULL, final TEXT NOT NULL, example TEXT NOT NULL,
        guided INTEGER NOT NULL, created REAL NOT NULL)""")
    db.execute("""CREATE INDEX IF NOT EXISTS evidence_attempt_scope
                  ON evidence_attempts(project,profile,config,kind,created)""")
    db.execute("""CREATE TABLE IF NOT EXISTS evidence_guidance (
        project TEXT NOT NULL REFERENCES project_spaces(id) ON DELETE CASCADE,
        profile TEXT NOT NULL, config INTEGER NOT NULL, method INTEGER NOT NULL,
        state TEXT NOT NULL, first TEXT REFERENCES evidence_attempts(job) ON DELETE SET NULL,
        second TEXT REFERENCES evidence_attempts(job) ON DELETE SET NULL,
        passed INTEGER NOT NULL, total INTEGER NOT NULL, created REAL NOT NULL,
        PRIMARY KEY(project,profile,config,method))""")


def grade_numeric(draft, reference):
    """A bare percentage is gradable only against a current, independently read log."""
    match = _PERCENT.fullmatch(draft) if isinstance(draft, str) else None
    if not match or not isinstance(reference, Decimal) or not reference.is_finite():
        return "unknown"
    return "passed" if Decimal(match[1]) == reference else "unresolved"


def _hash(value):
    return sha256(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def source_receipt(rows):
    """Only retrieved passages from independent publisher groups count."""
    from web_research import publisher_groups

    groups = publisher_groups(rows)
    example = _hash(sorted({(publisher, _hash(rows[int(n)-1]["snippet"]))
                            for n, publisher in groups.items()}))
    return groups, example


def indexes(groups):
    """One actual passage per publisher. Preserve the original citation numbering."""
    by_publisher = {}
    for n, publisher in groups.items():
        by_publisher.setdefault(publisher, n)
    return tuple(by_publisher.values())[:2] if len(by_publisher) >= 2 else ()


def grade_sources(text, rows, groups, cited_publishers):
    if not indexes(groups) or not isinstance(text, str) or not text.strip():
        return "unknown"
    citations = _REFERENCE.findall(text)
    if any(not 1 <= int(n) <= len(rows) for n in citations) or "[unverified citation]" in text:
        return "unresolved"
    return "passed" if len(cited_publishers(text, groups)) >= 2 else "unresolved"


def _grade_case(text, rows, groups):
    from model import _cited_publishers
    return grade_sources(text, rows, groups, _cited_publishers)


def holdout():
    """Changed passages, shuffled numbering, mirrored pages and missing evidence."""
    passage = ("A synthetic archived measurement states an explicit scope for the documented experiment "
               "and supplies its outcome in a controlled comparison. ")
    nist = {"kind": "page", "url": "https://www.nist.gov/reference-a", "snippet": passage + "The reading was ten."}
    nist2 = nist | {"url": "https://data.nist.gov/reference-b", "snippet": passage + "The reference was eight."}
    nih = nist | {"url": "https://www.nih.gov/reference-c", "snippet": passage + "A related trial used a control."}
    mirror = nist | {"url": nih["url"]}
    preview = nih | {"kind": "preview"}
    controls = (
        ([nist, nist2, nih], ("1", "3"), "One outcome was measured [1]. A second used a control [3].", "passed"),
        ([nih, nist2, nist], ("1", "2"), "Two original pages report results [2][3].", "unresolved"),
        ([nist2, mirror, nist], ("1", "2"), "Separate evidence supports this comparison [1][2].", "passed"),
        ([nist, mirror], (), "This is duplicated evidence [1][2].", "unknown"),
        ([nist, preview], (), "This is a search preview [1][2].", "unknown"),
        ([nist, nih], ("1", "2"), "An unlisted study backs this claim [3]. [1][2]", "unresolved"),
        ([nist, nih], ("1", "2"), "One supported value [1].\nReferences\n[2] Other study", "unresolved"),
    )
    scores = []
    for rows, expected, draft, outcome in controls:
        groups, _ = source_receipt(rows)
        scores.append(indexes(groups) == expected and _grade_case(draft, rows, groups) == outcome)
    return tuple(scores)


def _rows(core, project, state, kind):
    return core.many("""SELECT job,first,final,example,guided FROM evidence_attempts
        WHERE project=? AND profile=? AND config=? AND kind=? AND created>?
        ORDER BY created DESC,rowid DESC LIMIT ?""",
        project, state["profile"], state["config"], kind, time()-LIFETIME, MAX_CASES)


def record(core, job, scope, kind, first, final, example, *, guided=False):
    """The caller verifies the job's exact settings and owns the write lock."""
    if not (kind in (SOURCES, NUMBERS) and first in GRADES and final in GRADES
            and re.fullmatch("[a-f0-9]{64}", example)):
        return
    project, stamp = job["project"], time()
    core.sql("""INSERT INTO evidence_attempts VALUES(?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(job) DO NOTHING""", job["id"], project, scope["profile"],
             scope["config"], kind, first, final, example, int(guided), stamp)
    core.sql("DELETE FROM evidence_attempts WHERE project=? AND created<=?", project, stamp-LIFETIME)
    core.sql("""DELETE FROM evidence_attempts WHERE project=? AND job IN (
                SELECT job FROM evidence_attempts WHERE project=?
                ORDER BY created DESC,rowid DESC LIMIT -1 OFFSET ?)""", project, project, MAX_CASES)


def _rule(core, project, state):
    return core.one("""SELECT g.*,a.job AS a,b.job AS b FROM evidence_guidance g
        LEFT JOIN evidence_attempts a ON a.job=g.first AND a.created>?
        LEFT JOIN evidence_attempts b ON b.job=g.second AND b.created>?
        WHERE g.project=? AND g.profile=? AND g.config=? AND g.method=?""",
        time()-LIFETIME, time()-LIFETIME, project, state["profile"], state["config"], METHOD)


def current(core, project, state):
    if not state["enabled"]:
        return False
    rule = _rule(core, project, state)
    return bool(rule and rule["state"] == "active" and rule["a"] and rule["b"])


def _misses(rows):
    qualified = [row for row in rows if row["first"] != "unknown" and not row["guided"]][:5]
    by_example = {}
    for row in qualified:
        if row["first"] == "unresolved":
            by_example.setdefault(row["example"], row["job"])
    return tuple(by_example.values())[:2]


def needs_trial(core, project, state):
    return (not _rule(core, project, state)
            and len(_misses(_rows(core, project, state, SOURCES))) == 2)


def evaluate(core, project, state):
    """Run a fixed local holdout before changing only the citation prompt."""
    if not state["enabled"] or _rule(core, project, state):
        return
    misses = _misses(_rows(core, project, state, SOURCES))
    if len(misses) != 2:
        return
    scores = holdout()
    if not scores:
        return
    core.sql("INSERT INTO evidence_guidance VALUES(?,?,?,?,?,?,?,?,?,?)",
             project, state["profile"], state["config"], METHOD, "active" if all(scores) else "failed",
             *misses, sum(scores), len(scores), time())


def undo(core, project, state):
    return core.sql("""UPDATE evidence_guidance SET state='undone'
        WHERE project=? AND profile=? AND config=? AND method=? AND state='active'""",
        project, state["profile"], state["config"], METHOD).rowcount == 1


def summary(core, project, state):
    if not state["memory"] or not state["config"]:
        return []
    cards = []
    for kind in (NUMBERS, SOURCES):
        rows = _rows(core, project, state, kind)
        if not rows:
            continue
        guided = [row for row in rows if row["guided"] and row["first"] != "unknown"]
        base = [row for row in rows if not row["guided"] and row["first"] != "unknown"]
        cards.append({"kind": kind, "before": sum(row["first"] == "passed" for row in base),
                      "beforeTotal": len(base), "after": sum(row["first"] == "passed" for row in guided),
                      "afterTotal": len(guided),
                      "corrected": sum(row["first"] == "unresolved" and row["final"] == "passed" for row in rows),
                      "verified": sum(row["final"] == "passed" for row in rows),
                      "unknown": sum(row["first"] == "unknown" for row in rows),
                      "unresolved": sum(row["final"] == "unresolved" for row in rows),
                      "regressed": sum(row["first"] == "passed" and row["final"] == "unresolved" for row in rows)})
    rule = _rule(core, project, state)
    if rule and cards and cards[-1]["kind"] == SOURCES:
        status = rule["state"]
        if status == "active":
            if not rule["a"] or not rule["b"]:
                status = "expired"
            elif not state["enabled"]:
                status = "paused"
        cards[-1]["guidance"] = dict(state=status, checked=rule["passed"], total=rule["total"],
                                     since=rule["created"])
    return cards
