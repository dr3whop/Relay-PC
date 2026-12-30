"""Personal presentation settings and explicit, device-scoped appearance sharing."""
import json
import unicodedata

from access import active_paired_session
from desk import check
import project_spaces
import projects


CARDS = ("active", "upcoming", "attention", "recent", "printer", "pc", "reports")
THEMES = ("system", "paper", "midnight")
ACCENTS = ("forest", "ocean", "iris")
_KEY = "personal_identity"
_INVALID = "Choose supported presentation settings."


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS paired_appearance (
        session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
        theme TEXT NOT NULL, accent TEXT NOT NULL)""")


def _alias(value):
    return (type(value) is str and len(value) <= 32 and value == value.strip()
            and all(unicodedata.category(ch)[0] in "LMN" or ch in " .'-" for ch in value))


def _cards(value):
    return (type(value) is list and len(value) == len(CARDS) and all(type(item) is str for item in value)
            and set(value) == set(CARDS))


def _read(core):
    try:
        saved = json.loads(core.pref(_KEY) or "{}")
    except ValueError:
        saved = {}
    if (type(saved) is dict and type(saved.get("version")) is int and saved["version"] >= 0
            and _alias(saved.get("alias")) and _cards(saved.get("cards"))):
        return {key: saved[key] for key in ("version", "alias", "cards")}
    return {"version": 0, "alias": "", "cards": list(CARDS)}


def view(core, session, pc):
    """Read a presentation-only snapshot while the session is still valid."""
    if not session or not session.get("id"):
        return None
    with core.lock:
        if pc:
            return _read(core) if core.desktop_session(session["id"]) else None
        if core.offline or not active_paired_session(core, session["id"]):
            return None
        appearance = core.one("SELECT theme,accent FROM paired_appearance WHERE session_id=?", session["id"])
        if appearance.get("theme") in THEMES and appearance.get("accent") in ACCENTS:
            shared = _read(core)
            return {"alias": shared["alias"], "cards": shared["cards"], "appearance": appearance}
        return None


def dispatch(core, session, project, pc, data):
    check(pc and project == projects.OWNER and session,
          "Manage personalization in Personal on the signed-in PC.")
    with core.lock:
        check(not core.stopping.is_set(), "Relay is restarting. Try again after reconnecting.")
        project_spaces.require_current(core, session, project, session.get("_version", 0))
        op = data.get("op")
        current = _read(core)
        if op in ("save", "reset"):
            check(type(data.get("version")) is int and data["version"] == current["version"],
                  "Personalization changed. Reopen this panel to review the latest settings.")
            if op == "save":
                check(data.keys() == {"op", "version", "alias", "cards"}
                      and _alias(data["alias"]) and _cards(data["cards"]), _INVALID)
                alias, cards = data["alias"], data["cards"]
            else:
                check(data.keys() == {"op", "version"}, _INVALID)
                alias, cards = "", list(CARDS)
            updated = {"version": current["version"] + 1, "alias": alias, "cards": cards}
            core.persist(_KEY, json.dumps(updated, ensure_ascii=False))
            return updated
        check(op in ("share", "unshare") and not core.offline and type(data.get("id")) is str
              and active_paired_session(core, data["id"]), "Choose an active paired browser.")
        if op == "share":
            check(data.keys() == {"op", "id", "theme", "accent"} and data["theme"] in THEMES
                  and data["accent"] in ACCENTS, _INVALID)
            core.sql("""INSERT INTO paired_appearance VALUES(?,?,?) ON CONFLICT(session_id)
                        DO UPDATE SET theme=excluded.theme,accent=excluded.accent""",
                     data["id"], data["theme"], data["accent"])
        else:
            check(data.keys() == {"op", "id"}, _INVALID)
            core.sql("DELETE FROM paired_appearance WHERE session_id=?", data["id"])
        return {"shared": op == "share"}
