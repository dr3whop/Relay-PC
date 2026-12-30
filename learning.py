"""Local review reminders, measured outcomes and one fixed print-log trial.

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
import sqlite3
import time
from zipfile import BadZipFile

from desk import check
from access import forget_paired_fact, paired_facts, paired_memory_shared, save_paired_fact
import approved_code
import desktop_learning
import evidence
import evidence_learning
from gpu_queue import Busy, Cancelled
import preferences
import project_spaces
import projects
import role_registry
import space_files


METHOD = 1
CHECK = "print-log.total-excess.fraction"
_REVIEW_METHOD = 2
_CHECK_NAMES = {"arithmetic":"arithmetic", "expression":"multi-step arithmetic", "bullets":"bullet count",
                "json":"JSON syntax", "words":"word count"}
_REMINDERS = frozenset(_CHECK_NAMES)
TRIAL_SECONDS = 2
LIFETIME = 90 * 86400
MAX_CASES = 64
_INVALID = "This practice case is unavailable. Refresh the project."
_PATTERN = re.compile(r"what fraction of the combined overrun came from (?:the )?"
                      r"([\w]+(?:[ -][\w]+){0,5}), as a percentage[?.]?")
_REMEMBER = re.compile(
    r"^(?:(?:remember|rember)\s+(?:that\s+|(?=(?:i|my)\b))|/remember\s+)(.*)$",
    re.I,
)
_FORGET = re.compile(r"^(?:forget (?:my |that |the remembered )|/forget\s+)(.*)$", re.I)
_SELF_FACT = re.compile(r"^(?:my |the )?(.{1,70}?) (?:is|are|has|have) (.+)$", re.I)
_PREFERENCE = re.compile(r"^I (?:prefer|use|always use|usually use) (.+)$", re.I)
_PREFERENCE_QUESTION = re.compile(
    r"^what [\w -]{1,60} do i (?:usually )?use(?: for [\w -]{1,60})?[.?!]*$", re.I
)
_REMEMBERED_PROJECT_QUESTION = re.compile(
    r"^(?:what|which) project(?: name)? did i (?:ask you to remember|tell you to remember)[.?!]*$", re.I
)
_SENSITIVE = re.compile(
    r"\b(?:password|passphrase|secret|credentials?|(?:api|private|ssh|access)[ -]key|(?:access|auth|bearer)[ -]token)\b"
    r"|https?://[^/\s]+@|https?://\S*[?&][^=\s]+=", re.I)
_TEMPORARY = re.compile(r"\b(?:for (?:now|this (?:chat|task|request))|today|temporarily)\b|[?!]$", re.I)
_SLOTS = {
    "gpu": r"\bgpu\b|\bgraphics (?:card|processor)\b",
    "cpu": r"\bcpu\b|\bprocessor\b|\bryzen\b",
    "ram": r"\bram\b|\bsystem memory\b",
    "vram": r"\bvram\b|\bvideo memory\b",
    "hardware": r"\bhardware\b|\b(?:my )?(?:pc|workstation|laptop)(?: specs)?$",
    "model": r"\blm studio\b|\b(?:language|llm|local|preferred|default) model\b|\bqwen\b",
    "reply": r"\b(?:responses?|replies|reply|output style|writing style|bullet points?|concise|brief|markdown)\b",
    "name": r"\b(?:my )?name$",
    "repo": r"\b(?:repo(?:sitory)?|github)\b",
    "path": r"\b(?:folder|directory|file path|workspace|output path)\b",
    "workflow": r"\bworkflow\b",
}
_SLOTS = {slot: re.compile(pattern, re.I) for slot, pattern in _SLOTS.items()}
_FILLER = frozenset(
    "about all an and are can could do does for from have how in is it me my of on or our "
    "current default main prefer preferred primary please should tell that the these this to use "
    "using was what where which with would you your".split())


def _fact_text(text):
    text = text.strip()
    if (not text or len(text) > 240 or not text.isprintable() or _SENSITIVE.search(text)
            or _TEMPORARY.search(text) or re.search(r"[.!?]\s+\S", text)):
        return ""
    return text.rstrip(".")


def _fact_slot(subject):
    for slot, pattern in _SLOTS.items():
        match = pattern.search(subject)
        if match:
            if slot in ("repo", "path"):
                name = _keywords(subject[:match.start()] + " " + subject[match.end():])
                if name:
                    return slot + ":" + "-".join(sorted(name))
            return slot
    return None


def _keywords(text):
    return {word for word in re.findall(r"[^\W_]+", text.casefold())
            if len(word) > 1 and word not in _FILLER}


def _extract_fact(prompt, explicit=False):
    fact = _fact_text(prompt)
    if not fact:
        return None
    statement = _SELF_FACT.fullmatch(fact)
    preference = _PREFERENCE.fullmatch(fact)
    if statement and (explicit or fact.lower().startswith("my ")):
        subject, _ = statement.groups()
    elif preference:
        subject = preference[1]
    elif explicit:
        subject = fact
    else:
        return None
    slot = _fact_slot(subject)
    if slot or explicit:
        return slot or "fact:" + subject.casefold(), fact
    if preference and not fact.lower().startswith("i use "):
        return "workflow:" + subject.casefold(), fact
    return None


def _facts_available(core, project):
    row = core.one("""SELECT s.memory,coalesce(c.paused,0) paused FROM project_spaces s
                      LEFT JOIN learning_controls c ON c.project=s.id WHERE s.id=?""", project)
    return bool(row and row["memory"] and not row["paused"])


def _memory_text_chat(core, job):
    meta = job["context"]
    return (job.get("mode") == "chat" and job.get("files") == []
            and bool(meta.get("offline")) == bool(core.offline)
            and not any(meta.get(key) for key in ("temporary", "memoryOff", "links", "targets", "spaceFiles",
                                                   "revision", "document", "workbook", "recurrence", "webQuery")))


def _fact_chat(core, job):
    return (_memory_text_chat(core, job) and job.get("origin") == "desktop"
            and isinstance(job.get("actor"), str) and core.desktop_session(job["actor"]))


def _paired_memory_chat(core, job):
    actor = job.get("actor")
    return (_memory_text_chat(core, job) and job.get("origin") == "paired"
            and isinstance(actor, str) and job.get("project") == projects.workspace(False, {"id": actor})
            and core.one("SELECT 1 FROM sessions WHERE id=? AND scope!='desktop' AND expires>?",
                         actor, time.time()))


def memory_command(prompt):
    return bool(_REMEMBER.fullmatch(prompt.strip()) or _FORGET.fullmatch(prompt.strip()))


def memory_message(prompt):
    return memory_command(prompt) or _extract_fact(prompt.strip()) is not None


def saved_preference_question(core, project, prompt):
    """Keep a question about a matching saved preference in ordinary Chat."""
    prompt = prompt.strip()
    project_recall = _REMEMBERED_PROJECT_QUESTION.fullmatch(prompt)
    if not (project_recall or _PREFERENCE_QUESTION.fullmatch(prompt)) or not _facts_available(core, project):
        return False
    words = _keywords(prompt)
    if project_recall:
        return any("project" in _keywords(row["fact"])
                   for row in preferences.remembered_facts(core, project))
    return any(len(words & _keywords(row["fact"])) >= 2
               for row in preferences.remembered_facts(core, project))


def remember_chat(core, job):
    """Update facts within the transaction accepting an authenticated chat."""
    prompt = job["prompt"].strip()
    remember, forget = _REMEMBER.fullmatch(prompt), _FORGET.fullmatch(prompt)
    command = remember or forget
    fact = None if forget else _extract_fact(remember[1] if remember else prompt, bool(remember))
    if not command and not fact:
        return None
    paired = _paired_memory_chat(core, job)
    if not paired and not _fact_chat(core, job):
        return "Use memory commands in a signed-in text chat." if command else None
    project = job["project"]
    actor = job["actor"]
    if not paired and not forget and not _facts_available(core, project):
        return "Project memory is turned off or paused." if command else None
    if forget:
        target = _fact_text(forget[1])
        slot = _fact_slot(target)
        rows = paired_facts(core, actor) if paired else preferences.remembered_facts(core, project)
        matches = [row for row in rows if row["fact"].casefold() == target.casefold()]
        if not matches and not _SELF_FACT.fullmatch(target):
            words = _keywords(target)
            matches = [row for row in rows if row["slot"] == slot or (words and words <= _keywords(row["fact"]))]
        if len(matches) == 1:
            if paired:
                forget_paired_fact(core, actor, matches[0]["slot"])
            else:
                preferences.forget_fact(core, project, matches[0]["slot"])
            return "I forgot that saved fact."
        if matches:
            return "Several saved facts match, so please name one more specifically."
        return "I couldn't find a matching saved fact."
    if not fact:
        return "Give me one short fact without sensitive information to remember."
    if paired:
        save_paired_fact(core, actor, *fact)
    else:
        preferences.remember_fact(core, project, *fact)
    return "I saved that fact for future chats." if remember else None


def relevant_facts(core, job):
    """Return up to four related facts, ordered by category and keyword overlap."""
    with core.lock:
        if _fact_chat(core, job) and _facts_available(core, job["project"]):
            rows = preferences.remembered_facts(core, job["project"])
        elif _paired_memory_chat(core, job):
            actor = job["actor"]
            rows = paired_facts(core, actor)
            if paired_memory_shared(core, actor) and _facts_available(core, projects.OWNER):
                slots = {row["slot"] for row in rows}
                rows.extend(row for row in preferences.remembered_facts(core, projects.OWNER)
                            if row["slot"] not in slots)
        else:
            return []
    prompt = job["prompt"]
    words = _keywords(prompt)
    categories = {slot for slot, pattern in _SLOTS.items() if pattern.search(prompt)}
    if re.search(r"\b(?:answer|draft|explain|summari[sz]e|write)\b", prompt, re.I):
        categories.add("reply")
    if "hardware" in categories:
        categories.update(("gpu", "cpu", "ram", "vram"))
    scored = []
    for row in rows:
        category = row["slot"].split(":", 1)[0]
        overlap = len(words & _keywords(row["fact"]))
        if category == "name" and re.search(r"\bmy name\b", prompt, re.I):
            overlap += 1
        score = 2 * (category in categories) + overlap
        if score:
            scored.append((score, row["fact"]))
    return [fact for _, fact in sorted(scored, key=lambda item: item[0], reverse=True)[:4]]


def recent_chat_context(core, job):
    """Select at most two matching user excerpts from other chats in this workspace."""
    if not re.search(r"\b(?:he|she|they|him|her|them|there)\b", job["prompt"], re.I):
        return []
    project = job["project"]
    with core.lock:
        if _fact_chat(core, job):
            if not _facts_available(core, project):
                return []
        elif not _paired_memory_chat(core, job):
            return []
        rows = core.many("""SELECT substr(prompt,1,280) AS question,topic FROM jobs
            WHERE project=? AND origin=? AND topic<>? AND created<? AND state='done'
            AND mode='chat' AND files='[]' AND NOT EXISTS (SELECT 1 FROM pc_topics p WHERE p.topic=jobs.topic)
            AND json_extract(context,'$.memoryOff') IS NOT 1
            AND json_extract(context,'$.webQuery') IS NULL AND json_extract(context,'$.links')='[]'
            ORDER BY created DESC,rowid DESC LIMIT 16""",
            project, job["origin"], job["topic"], job["created"])
    filler = {"him", "her", "them", "there", "that"}
    words = _keywords(job["prompt"]) - filler
    excerpts = []
    seen = set()
    for row in rows:
        text = row["question"]
        if row["topic"] in seen or _SENSITIVE.search(text):
            continue
        if len(words & _keywords(text)) >= 2:
            excerpts.append({"question": text})
            seen.add(row["topic"])
            if len(excerpts) == 2:
                break
    return excerpts


def migrate(db):
    """Within projects.migrate. Deleting a source job also removes its dependent trial."""
    desktop_learning.migrate(db)
    approved_code.migrate(db)
    evidence_learning.migrate(db)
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
    # An attempt is evidence for the owner, never a source of new instructions.
    db.execute("""CREATE TABLE IF NOT EXISTS review_attempts(
        job TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        project TEXT NOT NULL REFERENCES project_spaces(id) ON DELETE CASCADE,
        profile TEXT NOT NULL, config INTEGER NOT NULL, method INTEGER NOT NULL,
        kind TEXT NOT NULL, result TEXT NOT NULL, reminded INTEGER NOT NULL,
        created REAL NOT NULL, PRIMARY KEY(job,kind))""")
    db.execute("CREATE INDEX IF NOT EXISTS attempts_by_project ON review_attempts(project,created)")
    db.execute("""CREATE TABLE IF NOT EXISTS learning_rules(
        id TEXT PRIMARY KEY, support TEXT NOT NULL UNIQUE REFERENCES learning_outcomes(job) ON DELETE CASCADE,
        previous TEXT NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL, passed INTEGER NOT NULL DEFAULT 0,
        total INTEGER NOT NULL DEFAULT 0, elapsed INTEGER NOT NULL DEFAULT 0, updated REAL NOT NULL)""")


    db.execute("""CREATE TABLE IF NOT EXISTS improvement_events(
        job TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        kind TEXT NOT NULL, target TEXT NOT NULL, created REAL NOT NULL,
        handled INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(job,kind,target))""")


# Only fixed categories and code paths reach the model.
_FRICTION = {
    "command failure": 4, "desktop verification retry": 3,
    "local model fallback": 2, "user correction": 3,
}
_FAILURE_TARGET = {
    "chat": "orchestrator.py", "agent": "orchestrator.py",
    "desktop": "desktop_navigation.py", "code": "code_worker.py",
    "docx": "relay.py", "xlsx": "relay.py", "pptx": "relay.py",
    "music": "relay.py", "render": "relay.py", "movie": "relay.py",
}


def improvement_enabled(core):
    return bool(core.one("""SELECT 1 FROM project_spaces p LEFT JOIN learning_controls c
        ON c.project=p.id WHERE p.id='owner' AND p.memory=1 AND coalesce(c.paused,0)=0"""))


def friction(job, kind, target):
    job.setdefault("_friction", set()).add((kind, target))


def command_failed(job):
    target = _FAILURE_TARGET.get(job["mode"])
    if target:
        friction(job, "command failure", target)


def record_friction(core, job):
    meta = job["context"]
    if (not job.get("_friction") or job["project"] != "owner" or job["origin"] != "desktop" or
            any(meta.get(k) for k in ("temporary", "memoryOff", "offline"))):
        return
    try:
        with core.lock, core.db:
            if not improvement_enabled(core):
                return
            for kind, target in job["_friction"]:
                core.sql("""INSERT OR IGNORE INTO improvement_events(job,kind,target,created)
                            VALUES(?,?,?,?)""", job["id"], kind, target, time.time())
            core.sql("DELETE FROM improvement_events WHERE created<=?", time.time()-LIFETIME)
    except (OSError, ValueError, sqlite3.Error):
        return  # Learning cannot fail the user's job.


def improvement_candidates(core):
    if not improvement_enabled(core):
        return []
    rows = core.many("""SELECT kind, target, count(*) AS count, max(created) AS seen
        FROM improvement_events WHERE handled=0 AND created>? GROUP BY kind,target
        HAVING count(*)>=2""", time.time()-LIFETIME)
    for row in rows:
        row["priority"] = row["count"] * _FRICTION[row["kind"]]
    return sorted(rows, key=lambda row: (-row["priority"], -row["seen"], row["target"], row["kind"]))


def handle_candidate(core, candidate):
    if candidate:
        core.sql("""UPDATE improvement_events SET handled=1 WHERE kind=? AND target=?
                    AND created<=?""", candidate["kind"], candidate["target"], candidate["seen"])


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


def _evidence_binding(core, job):
    """Recheck the active PC session, selection and learning/model settings."""
    meta = job["context"]
    scope, roles = meta.get("evidenceScope"), meta.get("roleMap")
    if (not scope or not roles or job["origin"] != "desktop" or job["id"] != job["topic"]
            or job["mode"] not in ("chat", "agent")
            or any(meta.get(key) for key in ("memoryOff", "temporary", "links", "targets", "branch"))
            or bool(meta.get("offline")) != core.offline):
        return None
    state = review_scope(core, {"id": job["actor"]}, job["project"], scope["version"])
    if (state == scope and roles.get("revision") == state["config"] and roles.get("profile") == state["profile"]):
        return state


def evidence_guided(core, job):
    if "evidenceScope" not in job["context"]:
        return False
    with core.lock:
        scope = _evidence_binding(core, job)
        return bool(scope and evidence_learning.current(core, job["project"], dict(scope, enabled=True)))


def observe_evidence(core, job, *, verified=None):
    """Keep counts and a changed-input fingerprint, never model text or retrieved text."""
    if "evidenceScope" not in job["context"]:
        return
    grades = job.get("_evidenceSourceGrades")
    if verified is None and not grades:
        return
    try:
        with core.lock, core.db:
            core.sql("BEGIN IMMEDIATE")
            scope = _evidence_binding(core, job)
            row = core.one("SELECT actor,project,state FROM jobs WHERE id=?", job["id"])
            if not scope or row != dict(actor=job["actor"], project=job["project"], state="done"):
                return
            if verified is not None:
                facts = verified.evidence
                final = "passed" if facts and verified.status in ("checked", "corrected") else "unknown"
                first = "unresolved" if final == "passed" and verified.status == "corrected" else "unknown"
                evidence_learning.record(core, job, scope, evidence_learning.NUMBERS, first, final,
                                         job["context"]["printLogSha256"])
            else:
                first, final, example, guided = grades
                evidence_learning.record(core, job, scope, evidence_learning.SOURCES, first, final, example,
                                         guided=guided)
                if first == "unresolved":
                    core.evidence_pending[job["project"]] = (job["actor"], scope["version"])
    except (OSError, ValueError, sqlite3.Error):
        # Optional learning leaves the user's completed answer intact.
        with core.lock:
            core.practice_errors.add(job["project"])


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


def apply_approved(core, job, log):
    """Recheck the queued scope after model selection and before any new behavior."""
    try:
        with core.lock:
            scope = _review_source(core, job, "running")
            if scope and not core.stopping.is_set() and core.running == job["id"]:
                return approved_code.prepare(core, job, scope, log,
                    lambda: core.running == job["id"] and not core.stopping.is_set()
                    and _review_source(core, job, "running") == scope)
    except Exception:
        with core.lock:
            core.practice_errors.add(job["project"])
        for key in ("_formatRepair", "_formatInstructions", "_codeRevisions"):
            job.pop(key, None)
        log("Code check unavailable · using original behavior")


def _record_attempts(core, job, scope, repaired, now):
    """A checked first draft can miss one constraint and satisfy another."""
    first = job.get("_reviewFirst")
    if not first or set(first) != set(job["_checks"].kinds) or not _REMINDERS.issuperset(first):
        return
    project = job["project"]
    core.sql("DELETE FROM review_attempts WHERE project=? AND created<=?", project, now-LIFETIME)
    for kind, result in first.items():
        if result not in ("passed", "unresolved", "unknown"):
            continue
        if kind in repaired and result == "unresolved":
            result = "corrected"
        core.sql("""INSERT INTO review_attempts VALUES(?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(job,kind) DO NOTHING""",
                 job["id"], project, scope["profile"], scope["config"], _REVIEW_METHOD, kind, result,
                 int(kind in job.get("_hints", ())), now)
    # Evict whole jobs, even if a request had several independent constraints.
    core.sql("""DELETE FROM review_attempts WHERE project=? AND job IN (
                SELECT job FROM review_attempts WHERE project=? GROUP BY job
                ORDER BY max(created) DESC, max(rowid) DESC LIMIT -1 OFFSET ?)""", project, project, MAX_CASES)


def review_completed(core, job, kinds):
    """Record eligible attempts. Only the independently corrected kinds teach reminders."""
    if not isinstance(kinds, (tuple, list, set, frozenset)) or not (kinds or job.get("_reviewFirst")):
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
            _record_attempts(core, job, scope, kinds, now)
            if not kinds:
                return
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


# Synthetic examples. The PC owner must approve a specific function before testing.
_PROPOSALS = {
    "arithmetic": (
        "I’d handle simple integer calculations locally.",
        "I’d return the calculator result directly and skip drafting a model answer.",
        "That would avoid a wrong first draft and save a model call.",
        "What is 17 × 12? Reply with only a number.",
        "Return 204 without a model call. Keep questions with units on the normal path."),
    "expression": (
        "I’d use the calculator for supported multi-step questions asking for a number alone.",
        "I’d calculate the expression before drafting and return the result directly. Explanations would still use the model.",
        "This would keep parentheses and operation order consistent and avoid an extra correction.",
        "Calculate (9 + 3) × 4. Return only a number.",
        "Return 48 without a model call. Remove the parentheses and expect 21. Leave explanations alone."),
    "bullets": (
        "I’d help the writer follow your requested bullet count.",
        "I’d supply one slot per bullet and convert correctly numbered lists to bullets after checking the count.",
        "You’d get the requested layout with fewer rewrites and the same item text.",
        "Give three bullets about the Moon.",
        "Check for three nonempty bullets and no introduction. Change the request to two and check the facts separately."),
    "json": (
        "I’d keep JSON-only answers ready for a parser.",
        "I’d ask for the value directly and strip a standard introduction only if the rest passes the JSON check.",
        "That would help other programs read the answer without you removing extra prose.",
        "List two colors. Return only JSON.",
        "Parse a value containing two colors without Markdown fences. Keep ordinary prose for a question about JSON."),
    "words": (
        "I’d help the writer plan length before composing the answer.",
        "I’d split the requested word count across sections or bullets and give the writer a target for each.",
        "That would reduce length corrections without cutting off part of the answer.",
        "Describe a lighthouse in exactly eight words.",
        "Count eight words, then retry with six. Check that both descriptions still make sense.")
}


def _review_progress(core, project, state):
    """Newest first, including only jobs bound to this profile and role revision."""
    if not state["memory"] or not state["config"]:
        return []
    rows = core.many("""SELECT a.kind,j.mode,a.result,a.reminded FROM review_attempts a
        JOIN jobs j ON j.id=a.job AND j.project=a.project
        WHERE a.project=? AND a.profile=? AND a.config=? AND a.method=? AND a.created>?
        AND j.state='done' AND j.mode IN ('chat','agent')
        ORDER BY a.created DESC, a.rowid DESC""",
        project, state["profile"], state["config"], _REVIEW_METHOD, time.time()-LIFETIME)
    groups = {}
    for row in rows:
        if row["kind"] in _REMINDERS:
            groups.setdefault((row["kind"], row["mode"]), []).append(row)
    progress = []
    for (kind, mode), attempts in groups.items():
        graded = [a for a in attempts if a["result"] != "unknown"]
        reminded = [a for a in graded if a["reminded"]]
        misses = [a["result"] != "passed" for a in graded[:5]]
        suggestion = None
        if sum(misses) >= 2 and any(misses[:3]):
            action, change, purpose, example, expected = _PROPOSALS[kind]
            suggestion = dict(action=action,change=change,purpose=purpose,example=example,expected=expected)
        progress.append(dict(kind=kind, mode=mode,
            firstPass=sum(a["result"] == "passed" for a in graded),
            corrected=sum(a["result"] == "corrected" for a in graded),
            unresolved=sum(a["result"] == "unresolved" for a in graded),
            unknown=len(attempts)-len(graded), reminded=len(reminded),
            passedWithReminder=sum(a["result"] == "passed" for a in reminded),
            recentMisses=sum(misses), recentChecked=len(misses), suggestion=suggestion))
    # Break ties by recency. Surface recurring problems that still affect final answers first.
    return sorted(progress, key=lambda p: (bool(p["suggestion"]), p["unresolved"], p["recentMisses"]),
                  reverse=True)


def improvement_count(core, session, project, version, *, state=None, progress=None, changes=None):
    """Count distinct review choices, without scheduling practice or exposing a draft."""
    with core.lock:
        if state is None:
            state = _state(core, session, project, version)
        source = getattr(core,"improvements",None)
        pending = int(project=="owner" and not core.offline and
                      getattr(source,"state",None)=="proposed")
        if not state["enabled"] or not state["config"] or project in core.practice_errors:
            return pending
        if progress is None:
            progress = _review_progress(core,project,state)
        ideas = {(row["mode"],row["kind"]) for row in progress if row["suggestion"]}
        if not ideas:
            return pending
        active = (approved_code.active_checks(core,project,state) if changes is None else
                  {(row["mode"],row["kind"]) for row in changes if row["state"]=="active"})
        return pending + len(ideas-active)


def improvement_reply(core, session, project, version):
    """A short, read-only answer for personal Chat or Talk. No practice or model request."""
    with core.lock:
        state = _state(core, session, project, version)
        source = getattr(core,"improvements",None) if project=="owner" else None
        if source and source.state=="proposed":
            info = source.proposal["explanation"]
            names = ", ".join(item["path"] for item in info["files"])
            sentences = " ".join(s if s.endswith((".","?","!")) else s+"."
                                 for s in (info["action"],info["change"],info["purpose"]))
            return (f"I have a proposal for {names}. {sentences} Nothing has been installed. "
                    "Open Memory → Improve Relay to review the edits.")
        if not state["memory"]:
            return "Project memory is off. I can still check an answer, but I’m not collecting or using lessons."
        if state["paused"]:
            return "Learning is paused. Open Memory → What improved to review earlier results or resume learning."
        if project in core.practice_errors:
            return "Some learning results are unavailable. Open Memory → What improved to review what was saved."
        progress = _review_progress(core, project, state)
        changes = approved_code.summary(core, session, project, version, state, progress, _REVIEW_METHOD, LIFETIME)
        installed = {(c["mode"], c["kind"]) for c in changes if c["state"] == "active"}
        if installed:
            pending = [p for p in progress if p["suggestion"] and (p["mode"],p["kind"]) not in installed]
            if not pending:
                labels = ", ".join(f"{mode.title()} {_CHECK_NAMES[k]}" for mode,k in sorted(installed))
                return (f"Your approved code is active for {labels}. I check it before use and restore the "
                        "original behavior if a check fails. Open Memory → What improved to review or roll it back.")
            progress = pending
        model = None
        if progress:
            role = "chat" if progress[0]["mode"] == "chat" else "tools"
            model = role_registry.at(core, state["config"])["roles"][role]["effective"]
        skills = _review_skills(core, project, state, model) if state["config"] else []
    if not progress:
        if source:
            return ("I can look through my source for improvements. In Memory → Improve Relay, choose "
                    "Find an improvement or give me a focus. I’ll show you the edits before running them.")
        if skills:
            return ("I saved reminders for " + ", ".join(_CHECK_NAMES[k] for k in skills) +
                    ". I don’t have recent first attempts to compare yet.")
        return ("I can learn from checked arithmetic and formatting corrections in new chats. "
                "I don’t have enough results here to suggest a program change yet. See Memory → What improved.")
    item = progress[0]
    label = _CHECK_NAMES[item["kind"]]
    mode = item["mode"].title()
    if item["suggestion"]:
        proposal = item["suggestion"]
        return (f"My {mode} drafts missed the {label} check on {item['recentMisses']} of "
                f"{item['recentChecked']} recent first attempts. {proposal['action']} "
                f"{proposal['change']} {proposal['purpose']} "
                f"One test is “{proposal['example']}” {proposal['expected']} "
                "Open Memory → What improved to review the code and approve testing.")
    checked = item["recentChecked"]
    if not checked:
        return f"I couldn’t grade the first {mode} drafts for {label}. I need more evidence to suggest a change."
    report = ""
    if item["kind"] in skills:
        report = {
            "arithmetic": "I now use the calculator’s result when drafting simple arithmetic answers. ",
            "expression": "I now use the calculator’s result when drafting answers to multi-step expressions. ",
            "bullets": "I now remind the writer to use the requested number of bullets with one item per line. ",
            "words": "I now remind the writer of the current word limit before drafting. ",
            "json": "I now remind the writer to leave out Markdown fences and use unique JSON keys. ",
        }[item["kind"]]
    report += (f"For {label} in {mode}, {checked-item['recentMisses']} of {checked} recent "
               f"{'draft' if checked == 1 else 'drafts'} passed on the first try. ")
    if item["reminded"]:
        report += (f"Across saved attempts with a reminder, {item['passedWithReminder']} of "
                   f"{item['reminded']} passed on the first try. ")
    return report + "See Memory → What improved for the full breakdown."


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
        current = core.one("""SELECT project,actor,prompt,files,context,answer FROM jobs WHERE id=? AND state='done'
                              AND mode='chat' AND origin='desktop' AND output IS NULL AND plan IS NULL""", jid)
        answer = current.pop("answer", "")
        if row != current:
            return
        now = time.time()
        core.sql("DELETE FROM learning_outcomes WHERE project=? AND expires<=?", project, now)
        if core.one("SELECT count(*) n FROM learning_outcomes WHERE project=?", project)["n"] >= MAX_CASES:
            return
        scope = (project, state["profile"], state["config"], METHOD)
        evidence_scope = meta.get("evidenceScope")
        if evidence_scope and evidence_scope == review_scope(core, session, project, version):
            first = evidence_learning.grade_numeric(answer, result.evidence.percentages[0].value)
            evidence_learning.record(core, job, state, evidence_learning.NUMBERS, first, first, digest)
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
        core.sql("""DELETE FROM evidence_attempts WHERE project=? AND kind=? AND job IN (
                    SELECT j.id FROM jobs j,json_each(j.files) f WHERE j.project=? AND lower(f.value)=lower(?))""",
                 project, evidence_learning.NUMBERS, project, name)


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
    check((op in ("status", "pause", "resume", "reset", "undo_evidence") and data.keys() == {"op"})
          or (op in ("undo", "forget", "approve_code", "rollback_code") and data.keys() == {"op","id"}), _INVALID)
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        state = _state(core, session, project, version)
        if op in ("approve_code", "rollback_code"):
            check(op != "approve_code" or project not in core.practice_errors, _INVALID)
            approved_code.decide(core, session, project, version, state, _review_progress(core, project, state),
                                 _REVIEW_METHOD, LIFETIME, data)
        if op == "undo_evidence":
            check(evidence_learning.undo(core, project, state), _INVALID)
        if op in ("pause", "resume", "reset"):
            if op == "reset":
                core.sql("DELETE FROM evidence_guidance WHERE project=?", project)
                core.sql("DELETE FROM evidence_attempts WHERE project=?", project)
                core.evidence_pending.pop(project, None)
                core.sql("DELETE FROM learning_outcomes WHERE project=?", project)
                core.sql("DELETE FROM review_attempts WHERE project=?", project)
                core.sql("DELETE FROM approved_changes WHERE project=?", project)
                core.sql("DELETE FROM remembered_facts WHERE project=?", project)
                desktop_learning.reset(core,project)
                if project == "owner":
                    core.sql("DELETE FROM improvement_events")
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
        core.sql("DELETE FROM review_attempts WHERE project=? AND created<=?", project, time.time()-LIFETIME)
        skills = _review_skills(core, project, state) if state["memory"] and state["config"] else []
        summary = {k:rule[k] for k in ("id","state","reason","passed","total","elapsed","previous")} if rule else None
        if op=="reset":
            core.practice_errors.discard(project)
            core.practice_pending.pop(project,None)
        if rule and rule["state"]=="pending" and state["enabled"] and op in ("status","resume"):
            core.practice_pending[project]=(session["id"],version)
            core.wake.set()
        progress = _review_progress(core, project, state)
        changes = approved_code.summary(core, session, project, version, state, progress, _REVIEW_METHOD, LIFETIME)
        evidence_cards = evidence_learning.summary(core, project, state)
        if (op in ("status", "resume") and state["enabled"]
                and evidence_learning.needs_trial(core, project, state)):
            core.evidence_pending[project] = (session["id"], version)
            core.wake.set()
        return dict(evidenceCards=evidence_cards, paused=bool(state["paused"]), memory=bool(state["memory"]), blocked=state["blocked"] == METHOD,
                    improvementCount=improvement_count(core,session,project,version,state=state,
                                                       progress=progress,changes=changes),
                    unavailable=project in core.practice_errors, epoch=state["epoch"],
                    profile=state["profile"], config=state["config"], method=METHOD, rule=summary,
                    reviewSkills=skills, reviewProgress=progress, codeChanges=changes)

def observe_episode(core, jid):
    from episodic_memory import record_job

    try:
        record_job(core, jid)
    except (ValueError, OSError, sqlite3.Error):
        # Optional memory cannot derail the completed task.
        return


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


def _idle_evidence(core):
    with core.lock:
        if (not core.evidence_pending or core.running or core.stopping.is_set() or core.one(
                "SELECT 1 FROM jobs WHERE state='queued' AND due<=? LIMIT 1", time.time())):
            return False
        project = next(iter(core.evidence_pending))
        actor, version = core.evidence_pending.pop(project)
        try:
            state = _state(core, {"id": actor}, project, version)
            with core.db:
                core.sql("BEGIN IMMEDIATE")
                evidence_learning.evaluate(core, project, state)
        except (OSError, ValueError, sqlite3.Error):
            return False
        return True


def idle(core):
    """Run at most one pending practice pass when the foreground queue is empty."""
    if _idle_evidence(core):
        return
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
