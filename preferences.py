"""Project-local remembered facts and owner-only reply defaults."""
import json
import time

from desk import check
import projects


_TEXT = {
    "profile": {
        "default": "",
        "work": "Lead with the decision or next action and keep supporting details separate.",
        "maker": "Keep units beside measurements and show relevant calculations.",
        "study": "Explain unfamiliar terms and preserve the user's wording when editing.",
        "home": "Group related quantities and flag missing measurements when relevant.",
    },
    "length": {
        "auto": "",
        "brief": "Lead with the answer and keep it short.",
        "detailed": "Include useful supporting detail and examples.",
    },
    "tone": {
        "auto": "",
        "direct": "Use plain, direct language.",
        "friendly": "Use a warm, conversational tone.",
        "formal": "Use a formal, professional tone.",
    },
    "style": {
        "auto": "",
        "steps": "Use numbered steps for procedures.",
        "bullets": "Use short bullet lists for key points.",
        "paragraphs": "Use connected paragraphs.",
    },
}
_DEFAULTS = {"profile": "default", "length": "auto", "tone": "auto", "style": "auto"}
_STALE = "Reply settings changed. Reopen Settings to review the latest choices."
_INVALID = "Choose a supported reply style."
_MAX_FACTS = 128


def migrate(db):
    """Keep only the current and previous selections, separate from notes and models."""
    db.execute("""CREATE TABLE IF NOT EXISTS reply_preferences (
        project TEXT PRIMARY KEY, version INTEGER NOT NULL,
        settings TEXT NOT NULL, previous TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS remembered_facts (
        project TEXT NOT NULL REFERENCES project_spaces(id) ON DELETE CASCADE,
        slot TEXT NOT NULL, fact TEXT NOT NULL, updated REAL NOT NULL,
        PRIMARY KEY(project, slot))""")


def remembered_facts(core, project):
    return core.many("""SELECT slot,fact FROM remembered_facts WHERE project=?
                       ORDER BY updated DESC,slot""", project)


def remember_fact(core, project, slot, fact):
    """Write within the caller's memory-controls transaction."""
    core.sql("""INSERT INTO remembered_facts VALUES(?,?,?,?)
                ON CONFLICT(project,slot) DO UPDATE SET fact=excluded.fact,updated=excluded.updated""",
             project, slot, fact, time.time())
    core.sql("""DELETE FROM remembered_facts WHERE project=? AND slot IN
                (SELECT slot FROM remembered_facts WHERE project=?
                 ORDER BY updated DESC,slot LIMIT -1 OFFSET ?)""", project, project, _MAX_FACTS)


def forget_fact(core, project, slot):
    core.sql("DELETE FROM remembered_facts WHERE project=? AND slot=?", project, slot)


def _valid(settings):
    return (type(settings) is dict and settings.keys() == _TEXT.keys()
            and all(type(value) is str and value in _TEXT[key] for key, value in settings.items()))


def _decode(raw):
    if not isinstance(raw, str) or len(raw) > 256:
        return None
    try:
        values = json.loads(raw)
    except ValueError:
        return None
    return values if _valid(values) else None


def _read(core, project):
    row = core.one("SELECT * FROM reply_preferences WHERE project=?", project)
    current = _decode(row.get("settings")) or _DEFAULTS
    previous = _decode(row.get("previous"))
    return dict(current, version=row.get("version", 0), canRestore=previous is not None), previous


def get(core, project):
    """For server-derived home data or a submitted job snapshot, never request JSON."""
    if not isinstance(project, str) or not core.one("SELECT 1 FROM project_spaces WHERE id=?",project):
        return None
    return _read(core, project)[0]


def dispatch(core, session, project, data):
    """Compare the displayed version under the same lock as the update."""
    actor = session.get("id") if isinstance(session, dict) else None
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        check(isinstance(actor, str) and core.desktop_session(actor) and project == projects.workspace(True,session)
              and get(core,project) is not None,
              "Change reply settings from a signed-in PC.")
        check(type(data) is dict, _INVALID)
        current, previous = _read(core, project)
        if data == {"op": "get"}:
            return current
        op = data.get("op")
        check(op in ("save", "reset", "restore"), _INVALID)
        check(type(data.get("version")) is int and data["version"] == current["version"], _STALE)
        fields = {key: value for key, value in data.items() if key not in ("op", "version")}
        before = {key: current[key] for key in _TEXT}
        if op == "save":
            check(_valid(fields), _INVALID)
            after = fields
        else:
            check(not fields, _INVALID)
            after = previous if op == "restore" else _DEFAULTS
            check(after is not None, "There is no previous reply style to restore.")
        if before == after:
            return current
        backup = None if op == "restore" else json.dumps(before)
        core.sql("""INSERT INTO reply_preferences(project,version,settings,previous)
                    VALUES(?,?,?,?) ON CONFLICT(project) DO UPDATE SET
                    version=excluded.version,settings=excluded.settings,previous=excluded.previous""",
                 project, current["version"] + 1, json.dumps(after), backup)
        return get(core, project)


def instruction(settings):
    """Format a validated job snapshot entirely from trusted, fixed phrases."""
    if type(settings) is not dict:
        return ""
    choices = {k: v for k, v in settings.items() if k not in ("version", "canRestore")}
    if not _valid(choices):
        return ""
    phrases = [_TEXT[key][choices[key]] for key in _TEXT]
    text = " ".join(phrase for phrase in phrases if phrase)
    if not text:
        return ""
    return "\nReply style defaults only. The current request and required format take precedence. " + text
