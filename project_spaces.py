"""PC project selection and explicit, revision-checked notes. No grant changes."""
import re
import secrets
import unicodedata

from desk import check
import projects


_SPACE = re.compile(r"space-[0-9a-f]{24}")
_PC = "Manage projects from a signed-in PC."
_STALE = "This project changed. Refresh Relay and try again."
_NOTE = "This note changed or is unavailable. Refresh the notes."
_NAME = "Choose a project name of 1 to 40 characters."
_VISIBLE = "(project=? OR (?='owner' AND project='legacy'))"


def migrate(db):
    """Run inside projects.migrate after the original project columns exist."""
    db.execute("""CREATE TABLE IF NOT EXISTS project_spaces (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, normalized TEXT UNIQUE NOT NULL,
        memory INTEGER NOT NULL DEFAULT 1 CHECK(memory IN (0,1)),
        memory_revision INTEGER NOT NULL DEFAULT 0 CHECK(memory_revision>=0))""")
    db.execute("""INSERT INTO project_spaces(id,name,normalized) VALUES('owner','Personal','personal')
                  ON CONFLICT(id) DO NOTHING""")
    db.execute("""CREATE TABLE IF NOT EXISTS project_selections (
        actor TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
        project TEXT NOT NULL REFERENCES project_spaces(id),
        version INTEGER NOT NULL CHECK(version>0))""")
    if "revision" not in {row[1] for row in db.execute("PRAGMA table_info(notes)")}:
        db.execute("ALTER TABLE notes ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
    db.execute("CREATE INDEX IF NOT EXISTS notes_by_project ON notes(project)")


def _actor(core, session):
    actor = session.get("id") if isinstance(session, dict) else None
    check(isinstance(actor, str) and actor and core.desktop_session(actor), _PC)
    return actor


def _space(core, project):
    check(isinstance(project, str) and (project == projects.OWNER or _SPACE.fullmatch(project)), _STALE)
    row = core.one("SELECT memory,memory_revision FROM project_spaces WHERE id=?", project)
    check(row and row["memory"] in (0, 1), _STALE)
    return row


def _selection(core, actor):
    row = core.one("SELECT project,version FROM project_selections WHERE actor=?", actor)
    if not row:
        row = dict(project=projects.OWNER, version=0)
    space = _space(core, row["project"])
    return dict(row, memory=bool(space["memory"]), memoryRevision=space["memory_revision"])


def current(core, pc, session):
    """Use the authenticated request, never a client-selected project field."""
    check(type(pc) is bool, _PC)
    if not pc:
        return projects.workspace(False, session)
    with core.lock:
        return _selection(core, _actor(core, session))["project"]


def require_current(core, session, project, version):
    """Call under the same Relay lock as the operation to reject stale browser tabs."""
    with core.lock:
        state = _selection(core, _actor(core, session))
        check(project == state["project"] and type(version) is int and version == state["version"], _STALE)
        return state["project"]


def view(core, session):
    with core.lock:
        state = _selection(core, _actor(core, session))
        state["spaces"] = core.many("""SELECT id,name FROM project_spaces
                                       ORDER BY id='owner' DESC, normalized""")
        return state


def gallery_project(core, session, project):
    """Describe the selected project without opening any other project inventory."""
    version = session.get("_version", 0)
    require_current(core, session, project, version)
    row = core.one("SELECT name FROM project_spaces WHERE id=?", project)
    return {"id": project, "name": row["name"], "version": version}


def _create(core, name):
    check(isinstance(name, str) and name.isprintable(), _NAME)
    name = " ".join(unicodedata.normalize("NFKC", name).split())
    check(1 <= len(name) <= 40 and not re.search(r'[\\/:*?"<>|]', name), _NAME)
    normalized = name.casefold()
    check(normalized not in ("owner", "legacy", "temporary chat", ".", "..")
          and not normalized.startswith(("paired-", "space-"))
          and not core.one("SELECT 1 FROM project_spaces WHERE normalized=?", normalized),
          "Choose another project name.")
    project = "space-" + secrets.token_hex(12)
    core.sql("INSERT INTO project_spaces(id,name,normalized) VALUES(?,?,?)", project, name, normalized)
    return project


def dispatch(core, session, data):
    """A create also selects the new project. Every actual switch advances the session version."""
    if data == {"op": "get"}:
        return view(core, session)
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        actor = _actor(core, session)
        state = _selection(core, actor)
        check(type(data) is dict and type(data.get("version")) is int
              and data["version"] == state["version"], _STALE)
        op = data.get("op")
        if op == "memory":
            check(data.keys() == {"op", "version", "enabled", "memoryRevision"}
                  and type(data["enabled"]) is bool and type(data["memoryRevision"]) is int
                  and data["memoryRevision"] == state["memoryRevision"], _STALE)
            if not data["enabled"]:
                import assistant_profiles
                assistant_profiles.invalidate(core,state["project"])
            core.sql("""UPDATE project_spaces SET memory=?,memory_revision=memory_revision+1
                        WHERE id=? AND memory<>?""", data["enabled"], state["project"], data["enabled"])
        else:
            check(not getattr(core, "project_requests", {}).get(actor),
                  "Wait for the current request to finish, then switch projects.")
            if hasattr(core, "project_requests"):
                check(not core.one("""SELECT 1 FROM jobs WHERE actor=? AND state IN ('queued','running','review','applying')
                      AND (mode='desktop' OR (project LIKE 'space-%' AND files!='[]'))""", actor),
                      "Finish or stop the current desktop or project file task before switching.")
            if op == "create" and data.keys() == {"op", "version", "name"}:
                project = _create(core, data["name"])
            else:
                check(op == "select" and data.keys() == {"op", "version", "project"}, _STALE)
                project = data["project"]
                _space(core, project)
            if project != state["project"]:
                core.sql("""INSERT INTO project_selections(actor,project,version) VALUES(?,?,?)
                    ON CONFLICT(actor) DO UPDATE SET project=excluded.project,version=excluded.version""",
                         actor, project, state["version"] + 1)
        return view(core, session)


def begin_request(core, session, headers, name):
    """Bind a PC request to the session selection after reading its body.

    Only the original Personal view accepts older clients without headers.
    A switch waits for outstanding requests. No database lock spans an await.
    """
    if name in ("home", "spaces", "logout"):
        return None
    project, revision = headers.get("x-relay-project"), headers.get("x-relay-version")
    if project is None and revision is None:
        project, revision = projects.OWNER, "0"
    check(isinstance(revision,str) and re.fullmatch("[0-9]{1,16}",revision), _STALE)
    with core.lock:
        require_current(core, session, project, int(revision))
        if project != projects.OWNER:
            check(name in {"submit","thread","conversations","link_candidates","previous_sources","progress","steer","action",
                           "remove_topic","memory","edit_note","remove_note","upload","download","thumbnail","media_gallery",
                           "remove_file","evidence_cells","temporary_chat","canvas_rewrite","reply_style","format_dictation",
                           "transcribe","speak","models","configure","restore_model","gpu","library","learning",
                           "assistant_profiles","services/wake","mesh-preview","assistant-center","watch-plan","goal-report",
                           "knowledge-vault","skill-catalog"},
                  "Switch to Personal to use this feature.")
        session.update(_space=project, _version=int(revision))
        actor=session["id"]
        core.project_requests[actor]=core.project_requests.get(actor,0)+1
        return actor


def end_request(core, actor):
    with core.lock:
        count=core.project_requests[actor]-1
        if count:
            core.project_requests[actor]=count
        else:
            del core.project_requests[actor]


def memory_enabled(core, project):
    """A legacy job keeps its own legacy notes and follows the Personal memory switch."""
    if isinstance(project, str) and project.startswith("paired-"):
        return True
    return bool(_space(core, projects.OWNER if project == projects.LEGACY else project)["memory"])


def notes(core, project):
    """For review, even with memory off. Only pass an authenticated or stored job project."""
    return core.many(f"SELECT id,value,revision FROM notes WHERE {_VISIBLE} ORDER BY rowid DESC",
                     project, project)


def context_notes(core, project):
    """Recheck at execution. Callers should also exclude notes for jobs submitted with memory off."""
    with core.lock:
        return notes(core, project) if memory_enabled(core, project) else []


def chat_project_name(core, job):
    """Read identity from the queued job's scope, never the browser's current selection."""
    project = job["project"]
    if (job["origin"] != "desktop" or job["mode"] != "chat" or not _SPACE.fullmatch(project)
            or job["context"].get("memoryOff") or job["context"].get("temporary")):
        return ""
    with core.lock:
        if not memory_enabled(core, project):
            return ""
        return core.one("SELECT name FROM project_spaces WHERE id=?", project)["name"]


def change_note(core, session, project, version, op, data):
    """The current note alone is stored. Edits and deletion require its displayed revision."""
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        require_current(core, session, project, version)
        fields = {"memory": {"value"}, "edit_note": {"id", "revision", "value"},
                  "remove_note": {"id", "revision"}}
        check(type(data) is dict and isinstance(op, str) and data.keys() == fields.get(op), _NOTE)
        previous = ""
        if op != "memory":
            check(isinstance(data["id"], str) and type(data["revision"]) is int, _NOTE)
            row = core.one(f"SELECT value,revision FROM notes WHERE id=? AND {_VISIBLE}",
                           data["id"], project, project)
            check(row and row["revision"] == data["revision"], _NOTE)
            if op == "remove_note":
                core.sql(f"DELETE FROM notes WHERE id=? AND {_VISIBLE}", data["id"], project, project)
                return {}
            previous = row["value"]
        value = data["value"]
        check(isinstance(value, str) and 0 < len(value.strip()) <= 350
              and "\x00" not in value, "Enter a note of up to 350 characters.")
        value = value.strip()
        used = sum(len(n["value"]) for n in notes(core, project))
        check(used - len(previous) + len(value) <= 2600,
              "Remove an old memory first (2,600 character limit).")
        if op == "memory":
            core.sql("INSERT INTO notes(id,value,project) VALUES(?,?,?)",
                     secrets.token_hex(12), value, project)
        elif value != previous:
            core.sql(f"UPDATE notes SET value=?,revision=revision+1 WHERE id=? AND {_VISIBLE}",
                     value, data["id"], project, project)
        return {}
