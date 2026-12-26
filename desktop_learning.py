"""Advisory capture and planning preferences for ordinary Personal Desktop.

Only fixed method codes can be learned. The operator reports a fallback that
worked, then commits its observations after the whole request is verified.
These observations never record prompts or executable actions. Explicitly
saved desktop macros use their own store and require a verified source job.
"""
import json
import time

from desk import check
from desktop_sequences import MACRO_RECEIPT, bind_macro, macro_steps, macro_template
import project_spaces
import projects


_VERSION = 1
_CAPTURE = ("print", "graphics")
_METHODS = {"browser": _CAPTURE, "editor": _CAPTURE, "other": _CAPTURE,
            "plan": ("regular", "concise")}
_LIMIT = 64
_LIFETIME = 90 * 86400
_INVALID = "Desktop learning is unavailable for this chat."


def migrate(db):
    """Part of the existing profile migration. One current method per slot."""
    db.execute("""CREATE TABLE IF NOT EXISTS desktop_methods(
        actor TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
        topic TEXT NOT NULL REFERENCES pc_topics(topic) ON DELETE CASCADE,
        job TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        config INTEGER NOT NULL, version INTEGER NOT NULL,
        slot TEXT NOT NULL, method TEXT NOT NULL, expires REAL NOT NULL,
        PRIMARY KEY(actor, topic, slot),
        CHECK((slot IN ('browser','editor','other') AND method IN ('print','graphics'))
              OR (slot='plan' AND method IN ('regular','concise'))))""")
    db.execute("""CREATE TABLE IF NOT EXISTS desktop_macros(
        name TEXT PRIMARY KEY COLLATE NOCASE NOT NULL, steps TEXT NOT NULL)""")


def quick_macro_prompt(core, name):
    """Prepare a literal saved-macro instruction for the normal Desktop picker."""
    check(core.one("SELECT name FROM desktop_macros WHERE name=?", name), "That desktop macro is not saved.")
    return f"run macro {name}"


def desktop_macro(core, job, command):
    """Manage private PC-profile macros under a current Desktop authorization."""
    operation, name, parameters = command
    with core.lock:
        check(not core.offline and job["project"] == projects.OWNER and job["origin"] == "desktop"
              and core.desktop_session(job["actor"]), "Desktop macros are available in the PC profile.")
        if operation == "list":
            names = core.many("SELECT name FROM desktop_macros ORDER BY name")
            return "Desktop macros: " + ", ".join(r["name"] for r in names) if names else "No desktop macros saved."
        existing = core.one("SELECT steps FROM desktop_macros WHERE name=?", name)
        if operation == "run":
            check(existing, "That desktop macro isn't saved. Use list macros to see available names.")
            return bind_macro(json.loads(existing["steps"]), parameters)
        check(not existing, "That desktop macro name is already in use.")
        source = core.one("""SELECT j.prompt FROM jobs j WHERE j.actor=? AND j.topic=?
            AND j.project='owner' AND j.origin='desktop' AND j.mode='desktop'
            AND j.state='done' AND j.error='' AND j.plan IS NULL
            AND j.rowid < (SELECT rowid FROM jobs WHERE id=?)
            AND EXISTS (SELECT 1 FROM json_each(j.events) WHERE value=?)
            ORDER BY j.rowid DESC LIMIT 1""", job["actor"], job["topic"], job["id"], MACRO_RECEIPT)
        steps = macro_steps(source["prompt"]) if source else None
        check(steps, "Complete a verified desktop sequence in this chat before saving a macro.")
        template = macro_template(steps, parameters)
        core.sql("INSERT INTO desktop_macros(name,steps) VALUES(?,?)", name, json.dumps(template))
        return f"Saved desktop macro {name}."


def _scope(core, session, project, version):
    if core.offline or project != projects.OWNER:
        return None
    # Reuse the project controls, memory revision and current role configuration.
    from learning import review_scope
    state = review_scope(core, session, project, version)
    if state and state["profile"] == "online":
        return dict(state, method=_VERSION)


def _eligible(core, actor, jid, task):
    if (not task or core.desktop.tasks.get(jid) is not task or task.live or task.guide
            or not task.automatic or task.review or task.approved
            or getattr(task, "_learning_cleared", False) or task.expires <= time.monotonic()):
        return False
    choice = task.choice
    return (choice.entire and choice.owner == actor and choice.live_version is None
            and core.desktop.grants.get((actor, choice.topic)) is choice)


def prepare(core, session, project, version, jid):
    """After binding roles and establishing the grant, before inserting the job."""
    with core.lock:
        if session and _eligible(core, session.get("id"), jid, core.desktop.tasks.get(jid)):
            return _scope(core, session, project, version)


def _methods(core, actor, topic, scope):
    rows = core.many("""SELECT d.slot,d.method FROM desktop_methods d JOIN jobs j ON j.id=d.job
        WHERE d.actor=? AND d.topic=? AND d.config=? AND d.version=? AND d.expires>?
        AND j.actor=d.actor AND j.topic=d.topic AND j.state='done' AND j.mode='desktop'
        AND j.project='owner' AND j.origin='desktop' AND j.plan IS NULL AND j.error=''
        AND json_extract(j.context,'$.desktopLearning.memory')=?
        AND json_extract(j.context,'$.desktopLearning.config')=d.config
        AND json_extract(j.context,'$.desktopLearning.method')=d.version""",
        actor, topic, scope["config"], _VERSION, time.time(), scope["memory"])
    return {r["slot"]:r["method"] for r in rows if r["method"] in _METHODS.get(r["slot"], ())}


def begin(core, job, task):
    """Create a transient observer. Never add the observer to persisted job context."""
    scope = job["context"].get("desktopLearning")
    if not isinstance(scope, dict) or not task:
        return None
    with core.lock:
        try:
            if (job.get("actor") != task.choice.owner or job.get("topic") != task.choice.topic
                    or job.get("origin") != "desktop" or job.get("project") != projects.OWNER
                    or job.get("mode") != "desktop"):
                return None
            attempt = _Attempt(core, job["id"], task, scope)
            if attempt.current("running"):
                return attempt
        except Exception:
            core.practice_errors.add(projects.OWNER)


class _Attempt:
    def __init__(self, core, jid, task, scope):
        self.core, self.jid, self.task = core, jid, task
        self.actor, self.topic = task.choice.owner, task.choice.topic
        self.scope = dict(scope)
        self.observed = {}

    def current(self, phase):
        """Under core.lock. A changed grant, job or learning revision invalidates the run."""
        core = self.core
        if (not _eligible(core, self.actor, self.jid, self.task) or self.task.choice.topic != self.topic
                or _scope(core, {"id":self.actor}, projects.OWNER, self.scope.get("version")) != self.scope):
            return False
        row = core.one("""SELECT context FROM jobs WHERE id=? AND actor=? AND topic=?
            AND state=? AND project='owner' AND origin='desktop' AND mode='desktop'
            AND files='[]' AND created=due AND output IS NULL AND plan IS NULL AND error=''
            AND (state!='done' OR length(trim(answer))>0)""", self.jid, self.actor, self.topic, phase)
        if not row:
            return False
        meta = json.loads(row["context"])
        roles = meta.get("roleMap", {})
        return (meta.get("owner") == self.actor and meta.get("desktopLearning") == self.scope
                and roles.get("profile") == "online" and roles.get("revision") == self.scope["config"]
                and not any(meta.get(k) for k in ("offline", "temporary", "memoryOff", "links", "targets"))
                and not any(k in meta for k in ("desktopLive", "desktopGuide", "branch", "recurrence",
                                               "document", "workbook", "assistantProfile", "revision")))

    def preferred(self, key, default):
        """A hint changes the order of existing methods, never the permitted actions."""
        if type(key) is not str or default not in _METHODS.get(key, ()):
            return default
        with self.core.lock:
            try:
                if self.current("running"):
                    return _methods(self.core, self.actor, self.topic, self.scope).get(key, default)
            except Exception:
                self.core.practice_errors.add(projects.OWNER)
        return default

    def recovered(self, key, method):
        """Internal evidence only. Contradictory results in one job clear the preference."""
        if type(key) is str and type(method) is str and method in _METHODS.get(key, ()):
            self.observed[key] = method if self.observed.get(key, method) == method else None

    def complete(self):
        """Commit once, only after the job succeeded. A later verified fallback wins."""
        if not self.observed:
            return
        core = self.core
        observations, self.observed = self.observed, {}
        with core.lock:
            try:
                if core.db.in_transaction:
                    return  # Do not commit or roll back another operation's transaction.
                with core.db:
                    core.sql("BEGIN IMMEDIATE")
                    if not self.current("done"):
                        return
                    now = time.time()
                    core.sql("DELETE FROM desktop_methods WHERE expires<=?", now)
                    for slot, method in observations.items():
                        core.sql("DELETE FROM desktop_methods WHERE actor=? AND topic=? AND slot=?",
                                 self.actor, self.topic, slot)
                        if method:
                            core.sql("INSERT INTO desktop_methods VALUES(?,?,?,?,?,?,?,?)",
                                     self.actor, self.topic, self.jid, self.scope["config"], _VERSION,
                                     slot, method, now + _LIFETIME)
                    core.sql("""DELETE FROM desktop_methods WHERE rowid IN (
                        SELECT rowid FROM desktop_methods WHERE actor=?
                        ORDER BY expires DESC, rowid DESC LIMIT -1 OFFSET ?)""", self.actor, _LIMIT)
            except Exception:
                # Learning failure cannot turn success into an error or repeat an action.
                core.practice_errors.add(projects.OWNER)


def reset(core, project):
    """Within learning.reset's transaction. Its epoch bump also invalidates queued work."""
    if project == projects.OWNER:
        core.sql("DELETE FROM desktop_methods")


def forget(core, owner, topic):
    """Called on grant revocation or a chat-specific clear, under the Relay lock."""
    for jid, task in core.desktop.tasks.items():
        # A new grant can replace a previous choice during submission. Its job
        # does not exist yet and must not inherit the old task's invalidation.
        if (task.choice.owner == owner and task.choice.topic == topic
                and core.one("SELECT 1 FROM jobs WHERE id=?", jid)):
            task._learning_cleared = True
    core.sql("DELETE FROM desktop_methods WHERE actor=? AND topic=?", owner, topic)


def dispatch(core, session, project, version, data):
    """Return only this PC session's codes. Clear does not revoke or renew access."""
    check(project == projects.OWNER and not core.offline and type(data) is dict
          and data.keys() == {"op","topic"} and data["op"] in ("desktop_status","desktop_clear")
          and type(data["topic"]) is str and 0 < len(data["topic"]) <= 64, _INVALID)
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        project_spaces.require_current(core, session, project, version)
        actor, topic = session["id"], data["topic"]
        check(core.pc_only(topic) and core.one("""SELECT 1 FROM jobs WHERE actor=? AND topic=?
              AND project='owner' AND origin='desktop' AND mode='desktop'
              AND json_extract(context,'$.desktopLive') IS NULL""", actor, topic), _INVALID)
        if data["op"] == "desktop_clear":
            forget(core, actor, topic)
        choice = core.desktop.grants.get((actor, topic))
        scope = _scope(core, session, project, version)
        enabled = bool(choice and choice.entire and scope)
        return dict(enabled=enabled, methods=_methods(core, actor, topic, scope) if enabled else {})
