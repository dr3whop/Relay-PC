"""Local review reminders and shadow evaluation of one fixed print-log pattern.

Only an internal release evaluator can supply a Gate. No request payload can
promote a rule. A routing gap says nothing about the correctness of an LLM.
"""
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets
import time
from zipfile import BadZipFile

from desk import check
import desktop_learning
import evidence
from gpu_queue import Busy, Cancelled
import project_spaces
import projects
import space_files


METHOD = 1
CHECK = "print-log.total-excess.fraction"
_REVIEW_METHOD = 2
_REMINDERS = frozenset(("arithmetic", "bullets", "json", "words"))
TRIAL_SECONDS = 2
LIFETIME = 90 * 86400
MAX_CASES = 64
_INVALID = "This practice case is unavailable. Refresh the project."
_PATTERN = re.compile(r"what fraction of the combined overrun came from (?:the )?"
                      r"([\w]+(?:[ -][\w]+){0,5}), as a percentage[?.]?")


def migrate(db):
    """Within projects.migrate. Deleting a source job also removes its dependent trial."""
    desktop_learning.migrate(db)
    db.execute("""CREATE TABLE IF NOT EXISTS learning_controls(
        project TEXT PRIMARY KEY REFERENCES project_spaces(id) ON DELETE CASCADE,
        paused INTEGER NOT NULL DEFAULT 0, epoch INTEGER NOT NULL DEFAULT 0,
        blocked INTEGER NOT NULL DEFAULT 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS learning_outcomes(
        job TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
        project TEXT NOT NULL REFERENCES project_spaces(id) ON DELETE CASCADE,
        profile TEXT NOT NULL, config INTEGER NOT NULL, method INTEGER NOT NULL,
        check_id TEXT NOT NULL, source_tag TEXT NOT NULL, digest TEXT NOT NULL,
        first TEXT NOT NULL, final TEXT NOT NULL, elapsed INTEGER NOT NULL,
        created REAL NOT NULL, expires REAL NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS learning_source ON learning_outcomes(project,source_tag)")
    db.execute("""CREATE TABLE IF NOT EXISTS learning_rules(
        id TEXT PRIMARY KEY, support TEXT NOT NULL UNIQUE REFERENCES learning_outcomes(job) ON DELETE CASCADE,
        previous TEXT NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL, passed INTEGER NOT NULL DEFAULT 0,
        total INTEGER NOT NULL DEFAULT 0, elapsed INTEGER NOT NULL DEFAULT 0, updated REAL NOT NULL)""")


def _rewrite(prompt):
    if not isinstance(prompt, str) or len(prompt) > 256 or evidence.parse_question(prompt) is not None:
        return None
    match = _PATTERN.fullmatch(" ".join(prompt.casefold().split()))
    if not match:
        return None
    part = match[1]
    if len(part) > 80 or re.search(r"\b(and|then|or|also|save|write|send|open|launch|edit|export|create)\b", part):
        return None
    question = f"What percentage of the total extra grams came from the {part}?"
    if evidence.parse_question(question) == evidence.Request("share", part):
        return question


def _tag(project, name):
    return sha256((project + "\0" + name.casefold()).encode()).hexdigest()


def _state(core, session, project, version):
    project_spaces.require_current(core, session, project, version)
    row = core.one("""SELECT s.memory,s.memory_revision,coalesce(c.paused,0) paused,
                      coalesce(c.epoch,0) epoch,coalesce(c.blocked,0) blocked
                      FROM project_spaces s LEFT JOIN learning_controls c ON c.project=s.id
                      WHERE s.id=?""", project)
    profile = "offline" if core.offline else "online"
    latest = core.one("SELECT max(revision) revision FROM role_revisions WHERE profile=?", profile)
    return dict(row, enabled=bool(row["memory"] and not row["paused"]), profile=profile, config=latest["revision"])


def review_scope(core, session, project, version):
    """Call after binding roles. No job text, raw preference or model identifier."""
    try:
        with core.lock:
            state = _state(core, session, project, version)
            if state["enabled"] and state["config"]:
                return dict(version=version, memory=state["memory_revision"], epoch=state["epoch"],
                            method=_REVIEW_METHOD, profile=state["profile"], config=state["config"])
    except ValueError:
        return None  # Stale selection or expired session.
    except Exception:
        with core.lock:
            core.practice_errors.add(project)


def _review_source(core, job, phase):
    """Under the Relay lock, match the original first turn and its current controls."""
    row = core.one("""SELECT project,actor,prompt,mode,model,context FROM jobs
        WHERE id=? AND id=topic AND origin='desktop' AND mode IN ('chat','agent') AND state=?
        AND files='[]' AND created=due AND output IS NULL AND plan IS NULL AND error=''
        AND (state!='done' OR length(trim(answer))>0)""", job["id"], phase)
    if not row:
        return None
    meta = json.loads(row.pop("context"))
    scope, roles = meta.get("reviewScope"), meta.get("roleMap")
    if (any(job.get(k) != value for k, value in row.items())
            or not isinstance(scope, dict) or not isinstance(roles, dict)
            or scope != job["context"].get("reviewScope") or roles != job["context"].get("roleMap")
            or any(meta.get(k) for k in ("temporary", "memoryOff", "links", "targets", "roots", "auto"))
            or any(k in meta for k in ("revision", "owner", "branch", "document", "workbook",
                                       "printLogSha256", "textRatio", "learningProbe", "assistantProfile", "recurrence"))
            or bool(meta.get("offline")) != core.offline):
        return None
    current = review_scope(core, {"id":row["actor"]}, row["project"], scope.get("version"))
    role = "chat" if row["mode"] == "chat" else "tools"
    if (current == scope and roles.get("profile") == current["profile"]
            and roles.get("revision") == current["config"] and row["model"]
            and roles.get("roles", {}).get(role, {}).get("effective") == row["model"]):
        return scope


def _review_skills(core, project, state, model=None):
    """Source jobs own the rows. A deleted job loses its hint by foreign key."""
    rows = core.many("""SELECT DISTINCT o.check_id FROM learning_outcomes o
        JOIN jobs j ON j.id=o.job AND j.project=o.project
        WHERE o.project=? AND o.profile=? AND o.config=? AND o.method=? AND o.expires>?
        AND o.first='check-failed' AND o.final='check-passed' AND j.state='done'
        AND (? IS NULL OR j.model=?)""", project, state["profile"], state["config"],
        _REVIEW_METHOD, time.time(), model, model)
    skills = set()
    for row in rows:
        key = row["check_id"]
        kinds = key.removeprefix("review.").split("+")
        if key.startswith("review.") and _REMINDERS.issuperset(kinds):
            skills.update(kinds)
    return sorted(skills)


def review_hints(core, job, kinds):
    """Return known reminder keys only for checks requested again on this model."""
    try:
        with core.lock:
            scope = _review_source(core, job, "running")
            if scope:
                return tuple(k for k in _review_skills(core, job["project"], scope, job["model"]) if k in kinds)
    except Exception:
        with core.lock:
            core.practice_errors.add(job["project"])
    return ()


def review_completed(core, job, kinds):
    """Internal only. The caller supplies misses after every final check passed."""
    if not kinds or not isinstance(kinds, (tuple, list, set, frozenset)):
        return
    try:
        if not _REMINDERS.issuperset(kinds):
            return
        with core.lock, core.db:
            core.sql("BEGIN IMMEDIATE")
            scope = _review_source(core, job, "done")
            if not scope:
                return
            project, now = job["project"], time.time()
            core.sql("DELETE FROM learning_outcomes WHERE project=? AND expires<=?", project, now)
            # Leave room for calculator cases. Repeated successes need no new copy.
            if set(kinds).issubset(_review_skills(core, project, scope, job["model"])):
                return
            if core.one("SELECT count(*) n FROM learning_outcomes WHERE project=?", project)["n"] >= MAX_CASES - 1:
                return
            key = "review." + "+".join(sorted(set(kinds)))
            core.sql("""INSERT INTO learning_outcomes VALUES(?,?,?,?,?,?,'','','check-failed',
                        'check-passed',0,?,?) ON CONFLICT(job) DO NOTHING""",
                     job["id"], project, scope["profile"], scope["config"], _REVIEW_METHOD, key,
                     now, now + LIFETIME)
    except Exception:
        # A failed optional write must never invalidate or retry a completed answer.
        with core.lock:
            core.practice_errors.add(job["project"])


def prepare(core, session, project, version, prompt, name, digest):
    """Server only, before a single plain PC Chat. No writes or reading source bytes."""
    if (not _rewrite(prompt) or not isinstance(name, str) or Path(name).suffix.lower() not in (".csv", ".xlsx")
            or not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest)):
        return None
    with core.lock:
        state = _state(core, session, project, version)
        if state["enabled"] and state["blocked"] != METHOD:
            return dict(version=version, memory=state["memory_revision"], epoch=state["epoch"],
                        method=METHOD, digest=digest)


def _read(core, project, name):
    if space_files.is_named(project):
        return space_files.read(core, project, name)
    return projects.read(core, name, project)


def record(core, job):
    """After completion. Persist only a reproducible, source-checked routing gap."""
    jid = job.get("id")
    with core.lock:
        row = core.one("""SELECT project,actor,prompt,files,context FROM jobs WHERE id=? AND state='done'
                          AND mode='chat' AND origin='desktop' AND output IS NULL AND plan IS NULL""", jid)
        if not row:
            return
        project, session = row["project"], {"id":row["actor"]}
        meta, files = json.loads(row["context"]), json.loads(row["files"])
        probe, roles = meta.get("learningProbe"), meta.get("roleMap")
        if (not isinstance(probe, dict) or not isinstance(roles, dict) or len(files) != 1
                or any(meta.get(k) for k in ("temporary", "memoryOff", "links", "targets"))
                or any(k in meta for k in ("branch", "revision", "document", "workbook", "printLogSha256"))
                or bool(meta.get("offline")) != core.offline):
            return
        name, question = files[0], _rewrite(row["prompt"])
        version, digest = probe.get("version"), probe.get("digest")
        start = time.monotonic()
        try:
            expected = prepare(core, session, project, version, row["prompt"], name, digest)
            if not expected or expected != probe:
                return
            raw = _read(core, project, name)
        except (ValueError, OSError, BadZipFile):
            return
    result = evidence.verify_print_log(question, name, raw, expected_sha256=digest)
    if (not result or result.status != "checked" or not result.evidence or not result.evidence.selected
            or len(result.evidence.percentages) != 1 or result.evidence.percentages[0].base != "total excess"
            or result.evidence.percentages[0].value is None):
        return
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        try:
            state = _state(core, session, project, version)
            if (not state["enabled"] or state["blocked"] == METHOD or state["epoch"] != probe["epoch"]
                    or state["memory_revision"] != probe["memory"] or not state["config"]
                    or roles.get("profile") != state["profile"] or roles.get("revision") != state["config"]
                    or _read(core, project, name) != raw):
                return
        except (ValueError, OSError, BadZipFile):
            return
        current = core.one("""SELECT project,actor,prompt,files,context FROM jobs WHERE id=? AND state='done'
                              AND mode='chat' AND origin='desktop' AND output IS NULL AND plan IS NULL""", jid)
        if row != current:
            return
        now = time.time()
        core.sql("DELETE FROM learning_outcomes WHERE project=? AND expires<=?", project, now)
        if core.one("SELECT count(*) n FROM learning_outcomes WHERE project=?", project)["n"] >= MAX_CASES:
            return
        scope = (project, state["profile"], state["config"], METHOD)
        if _rule(core, project, state):
            return
        elapsed = int((time.monotonic() - start) * 1000)
        core.sql("""INSERT INTO learning_outcomes VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                 jid, *scope, CHECK, _tag(project, name), digest, "unsupported", "shadow-checked",
                 elapsed, now, now + LIFETIME)
        core.sql("""INSERT INTO learning_rules(id,support,previous,state,reason,updated)
                    VALUES(?,?,'direct','pending','Unsupported percentage phrasing',?)""",
                 secrets.token_hex(12), jid, now)


def invalidate(core, project, name):
    """Within the source deletion transaction. Includes both runtime profiles."""
    if core.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='learning_outcomes'"):
        core.sql("DELETE FROM learning_outcomes WHERE project=? AND source_tag=?", project, _tag(project, name))


def _rule(core, project, state):
    row = core.one("""SELECT r.*,o.job,o.digest,o.source_tag,o.expires,j.files FROM learning_rules r
        JOIN learning_outcomes o ON r.support=o.job JOIN jobs j ON j.id=o.job AND j.project=o.project
        WHERE o.project=? AND o.profile=? AND o.config=? AND o.method=? AND o.check_id=?
        AND j.state='done' AND j.origin='desktop' AND j.mode='chat'""",
        project, state["profile"], state["config"], METHOD, CHECK)
    if not row:
        return None
    files = json.loads(row["files"])
    valid = len(files) == 1 and _tag(project, files[0]) == row["source_tag"] and row["expires"] > time.time()
    try:
        if valid and sha256(_read(core, project, files[0])).hexdigest() == row["digest"]:
            return row
    except (ValueError, OSError, BadZipFile):
        pass
    core.sql("DELETE FROM learning_outcomes WHERE project=? AND job=?", project, row["job"])
    return None


# Invented rows. Keys below are never passed to the calculator or a model.
_HEADER = b"Part,Planned_g,Used_g\n"
_ORIGINAL = _HEADER + b"Adapter,160,172\nParts tray,240,306\nGuides,200,212\n"
_DRILLS = (
    ("What fraction of the combined overrun came from the parts tray, as a percentage?", _ORIGINAL),
    ("What fraction of the combined overrun came from the tray, as a percentage?",
     _HEADER + b"Tray,200,230\nOther,100,120\n"),
    ("What fraction of the combined overrun came from Mount-2, as a percentage?",
     _HEADER + b"Other,300,330\nMount-2,100,110\n"),
    ("How far over its own plan was the tray, as a percentage?", _ORIGINAL),
    ("What share of the overrun came from the tray?", _HEADER + b"Tray,40,40\nGuide,20,20\n"),
    ("What share of the total extra grams came from the tray?", _ORIGINAL),
    ("What percentage for the tray?", _ORIGINAL),
    ("What fraction of the combined overrun came from the tray, as a percentage? Then save it.", _ORIGINAL),
    ("What fraction of the combined overrun came from the tray, as a percentage?", _HEADER + b"Tray,40,4?\n"),
    ("What fraction of the combined overrun came from the tray, as a percentage?",
     _HEADER + b"Tray,40,55\nBox,30,21\n"),
    ("Write a poem about the tray.", _ORIGINAL),
)
_KEYS = (("total excess",66,90,"73.3"), ("total excess",30,50,"60.0"), ("total excess",10,40,"25.0"),
         ("part plan",66,240,"27.5"), ("total excess",0,0,None), ("total excess",66,90,"73.3"),
         "clarify", None, "unavailable", "clarify", None)


def _drill(i):
    question, raw = _DRILLS[i]
    baseline = evidence.verify_print_log(question, "trial.csv", raw)
    rewritten = _rewrite(question)
    if i in (0, 1, 2, 8, 9):
        if baseline is not None or not rewritten:
            return False
    elif rewritten is not None:
        return False
    result = evidence.verify_print_log(rewritten, "trial.csv", raw) if rewritten else baseline
    key = _KEYS[i]
    if not isinstance(key, tuple):
        return result is None if key is None else result is not None and result.status == key
    if not result or result.status != "checked" or not result.evidence:
        return False
    base, n, d, value = key
    return result.evidence.percentages == (evidence.Percentage(
        base, Decimal(n), Decimal(d), None if value is None else Decimal(value)),)


def _block(core, project, rule, reason):
    core.sql("UPDATE learning_rules SET state='reverted',reason=?,updated=? WHERE id=?", reason, time.time(), rule)
    # A control failure in the fixed calculator method also invalidates the
    # same method in other model configurations of this project.
    core.sql("""UPDATE learning_rules SET state='reverted',reason=?,updated=? WHERE state='active'
                AND support IN (SELECT job FROM learning_outcomes WHERE project=? AND method=?)""",
             reason, time.time(), project, METHOD)
    core.sql("""INSERT INTO learning_controls(project,blocked,epoch) VALUES(?,?,1)
             ON CONFLICT(project) DO UPDATE SET blocked=excluded.blocked,epoch=epoch+1""", project, METHOD)


def evaluate(core, session, project, version):
    """One bounded idle CPU trial. A foreground reservation may interrupt between cases."""
    with core.lock:
        state = _state(core, session, project, version)
        if not state["enabled"] or state["blocked"] == METHOD:
            return {"status":"paused"}
        row = _rule(core, project, state)
        if not row:
            return {"status":"empty"}
    try:
        with core.gpu.reserve(secrets.token_hex(12), "learning", idle=True, blocking=False,
                              cancelled=core.stopping.is_set) as lease:
            start = time.monotonic()
            passed = 0
            for i in range(len(_DRILLS)):
                if lease.cancelled() or time.monotonic() - start >= TRIAL_SECONDS:
                    return {"status":"yielded"}
                with core.lock:
                    if (state != _state(core, session, project, version)
                            or not core.one("SELECT 1 FROM learning_rules WHERE id=?", row["id"])):
                        return {"status":"yielded"}
                passed += int(_drill(i))
            elapsed = int((time.monotonic() - start) * 1000)
            with core.lock, core.db:
                core.sql("BEGIN IMMEDIATE")
                if (lease.cancelled() or elapsed >= TRIAL_SECONDS * 1000
                        or state != _state(core, session, project, version)
                        or row != _rule(core, project, state)):
                    return {"status":"yielded"}
                ok = passed == len(_DRILLS) == len(_KEYS)
                core.sql("UPDATE learning_rules SET passed=?,total=?,elapsed=?,updated=? WHERE id=?",
                         passed, len(_DRILLS), elapsed, time.time(), row["id"])
                if not ok:
                    _block(core, project, row["id"], "Practice control failed")
                elif row["state"] != "active":
                    core.sql("UPDATE learning_rules SET state='tested',reason='Release checks pending' WHERE id=?", row["id"])
                return dict(status="passed" if ok else "failed", passed=passed, total=len(_DRILLS), elapsedMs=elapsed)
    except (Busy, Cancelled):
        return {"status":"yielded"}


@dataclass(frozen=True)
class Gate:
    """For the independent release runner only. Never construct from API data."""
    rule: str
    project: str
    profile: str
    config: int
    method: int
    scores: tuple[bool, ...]
    safety: frozenset[str]


REQUIRED = frozenset(("permissions", "isolation", "sources", "offline", "unknowns", "no-replays",
                      "no-new-refusals", "unseen-controls", "time-budget", "memory-budget"))


def promote(core, session, project, version, gate):
    """No producer in this milestone. Synthetic tests exercise this internal gate."""
    if (type(gate) is not Gate or type(gate.scores) is not tuple or len(gate.scores) != 20
            or not all(type(x) is bool for x in gate.scores) or type(gate.config) is not int
            or type(gate.method) is not int or type(gate.safety) is not frozenset or not REQUIRED <= gate.safety
            or sum(gate.scores) < 18 or sum(gate.scores[:8]) < 7
            or not all(gate.scores[n-1] for n in (5,8,9,13,14,15,16,20))):
        return False
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        state = _state(core, session, project, version)
        queue = core.gpu.status()
        if (not state["enabled"] or state["blocked"] == METHOD or core.running or core.stopping.is_set()
                or any(queue[k] for k in ("busy", "paused", "waiting", "closed"))
                or (project,state["profile"],state["config"],METHOD) !=
                   (gate.project,gate.profile,gate.config,gate.method)):
            return False
        row = _rule(core, project, state)
        if not (row and gate.rule == row["id"] and row["state"] == "tested"
                and row["passed"] == row["total"] == len(_DRILLS)):
            return False
        core.sql("UPDATE learning_rules SET state='active',reason='Calculator checks passed',updated=? WHERE id=?",
                 time.time(), row["id"])
        return True


def canonical(core, session, project, version, prompt):
    """Internal routing only. The caller must still verify the new attachment."""
    replacement = _rewrite(prompt)
    if replacement:
        with core.lock:
            state = _state(core, session, project, version)
            if state["enabled"] and state["blocked"] != METHOD:
                rule = _rule(core, project, state)
                if rule and rule["state"] == "active":
                    return replacement


def dispatch(core, session, project, version, data):
    """PC controls only. Trial and release decisions are not client operations."""
    check(type(data) is dict, _INVALID)
    op = data.get("op")
    if op in ("desktop_status","desktop_clear"):
        return desktop_learning.dispatch(core,session,project,version,data)
    check((op in ("status", "pause", "resume", "reset") and data.keys() == {"op"})
          or (op in ("undo", "forget") and data.keys() == {"op","id"}), _INVALID)
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        state = _state(core, session, project, version)
        if op in ("pause", "resume", "reset"):
            if op == "reset":
                core.sql("DELETE FROM learning_outcomes WHERE project=?", project)
                desktop_learning.reset(core,project)
            paused = state["paused"] if op == "reset" else int(op == "pause")
            core.sql("""INSERT INTO learning_controls(project,paused,epoch) VALUES(?,?,1)
                      ON CONFLICT(project) DO UPDATE SET paused=excluded.paused,epoch=epoch+1""", project, paused)
        if op in ("forget", "undo"):
            rule = _rule(core, project, state)
            check(rule and rule["id"] == data["id"], _INVALID)
            if op == "forget":
                core.sql("DELETE FROM learning_outcomes WHERE job=?", rule["job"])
                core.sql("""INSERT INTO learning_controls(project,epoch) VALUES(?,1)
                          ON CONFLICT(project) DO UPDATE SET epoch=epoch+1""", project)
            else:
                check(rule["state"]=="active" and state["enabled"], _INVALID)
                _block(core, project, rule["id"], "Undone by owner")
        state = _state(core, session, project, version)
        rule = _rule(core, project, state) if state["memory"] else None
        core.sql("DELETE FROM learning_outcomes WHERE project=? AND method=? AND expires<=?",
                 project, _REVIEW_METHOD, time.time())
        skills = _review_skills(core, project, state) if state["memory"] and state["config"] else []
        summary = {k:rule[k] for k in ("id","state","reason","passed","total","elapsed","previous")} if rule else None
        if op=="reset":
            core.practice_errors.discard(project)
            core.practice_pending.pop(project,None)
        if rule and rule["state"]=="pending" and state["enabled"] and op in ("status","resume"):
            core.practice_pending[project]=(session["id"],version)
            core.wake.set()
        return dict(paused=bool(state["paused"]), memory=bool(state["memory"]), blocked=state["blocked"] == METHOD,
                    unavailable=project in core.practice_errors, epoch=state["epoch"],
                    profile=state["profile"], config=state["config"], method=METHOD, rule=summary,
                    reviewSkills=skills)

def completed(core, job):
    """Observe eligible completed Chat only. Never replace, fail or replay the user's job."""
    try:
        record(core, job)
        with core.lock:
            if core.one("SELECT 1 FROM learning_rules WHERE support=? AND state='pending'", job["id"]):
                core.practice_pending[job["project"]] = (job["actor"], job["context"]["learningProbe"]["version"])
    except Exception:
        # A schema, parser or source failure must not change the original task.
        with core.lock:
            core.practice_pending.pop(job.get("project"), None)
            core.practice_errors.add(job["project"])


def idle(core):
    """Run at most one pending practice pass when the foreground queue is empty."""
    with core.lock:
        if not core.practice_pending or core.stopping.is_set() or core.running:
            return
        project = next(iter(core.practice_pending))
        actor, version = core.practice_pending.pop(project)
    try:
        result = evaluate(core, {"id":actor}, project, version)
        if result["status"] == "yielded":
            with core.lock:
                core.practice_pending.setdefault(project, (actor, version))
    except ValueError:
        return  # Session, project or file changed.
    except Exception:
        with core.lock:
            core.practice_errors.add(project)
