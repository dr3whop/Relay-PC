"""Database-backed workspace boundaries and explicit workbook requests."""
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets

from desk import check
import operations


OWNER = "owner"
LEGACY = "legacy"
VERSION = 1


def migrate(db, desk):
    """Keep the original local workspace PC-only, with no automatic legacy actions."""
    import document_operations
    import connections
    import crop_sources
    import preferences
    import conversations
    import evidence_store
    import episodic_memory
    import comfy_jobs
    import role_registry
    import project_spaces
    import space_files
    import library_index
    import learning
    import analysis_exports
    import form_control
    import assistant_profiles
    import recurrences
    import image_mask
    import goal_ledger
    import personal_identity
    import performance_lab
    db.execute("BEGIN IMMEDIATE")
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        check(version <= VERSION, "This profile requires a newer Relay version.")
        if version < 1:
            for table in ("jobs", "notes"):
                db.execute(f"ALTER TABLE {table} ADD COLUMN project TEXT NOT NULL DEFAULT 'legacy'")
            db.execute("ALTER TABLE jobs ADD COLUMN origin TEXT NOT NULL DEFAULT 'legacy'")
            db.execute("ALTER TABLE jobs ADD COLUMN actor TEXT")
            db.execute("ALTER TABLE jobs ADD COLUMN request_id TEXT")
            db.execute("ALTER TABLE jobs ADD COLUMN request_hash TEXT")
            db.execute("CREATE UNIQUE INDEX request_once ON jobs(actor,request_id) WHERE request_id IS NOT NULL")
            db.execute("CREATE INDEX by_project ON jobs(project,topic,created)")
            db.execute("""CREATE TABLE artifacts (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, normalized TEXT UNIQUE NOT NULL,
                project TEXT NOT NULL, sha256 TEXT, revision INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE workbook_grant (
                project TEXT PRIMARY KEY, enabled INTEGER NOT NULL, revision INTEGER NOT NULL)""")
            db.execute("INSERT INTO workbook_grant VALUES('owner',1,1)")
            for item in desk.listing():
                register(db, item["name"], LEGACY, None)
            operations.migrate(db)
            db.execute("PRAGMA user_version=1")
        document_operations.migrate(db)
        connections.migrate(db)
        crop_sources.migrate(db)
        preferences.migrate(db)
        conversations.migrate(db)
        evidence_store.migrate(db)
        comfy_jobs.migrate(db)
        role_registry.migrate(db)
        project_spaces.migrate(db)
        episodic_memory.migrate(db)
        space_files.migrate(db)
        library_index.migrate(db)
        learning.migrate(db)
        analysis_exports.migrate(db)
        form_control.migrate(db)
        assistant_profiles.migrate(db)
        recurrences.migrate(db)
        image_mask.migrate(db)
        goal_ledger.migrate(db)
        import code_repair_journal
        import project_handoff

        code_repair_journal.migrate(db)
        project_handoff.migrate(db)
        import skill_catalog

        skill_catalog.migrate(db)
        import integration_studio

        integration_studio.migrate(db)
        personal_identity.migrate(db)
        performance_lab.migrate(db)
        db.commit()
    except BaseException:
        db.rollback()
        raise


def workspace(pc, session):
    # Only server-derived identity is used. A new phone pairing starts empty.
    if pc:
        return (session or {}).get("_space", OWNER)
    check(session and session.get("id"), "Unlock this device first.")
    return "paired-" + session["id"]


def allowed(project, stored):
    return project == stored or (project == OWNER and stored == LEGACY)


def register(db, name, project, digest):
    normalized = name.casefold()
    db.execute("""INSERT INTO artifacts(id,name,normalized,project,sha256,revision)
                  VALUES(?,?,?,?,?,1) ON CONFLICT(normalized) DO UPDATE SET
                  name=excluded.name, project=excluded.project, sha256=excluded.sha256,
                  revision=artifacts.revision+1
                  WHERE artifacts.sha256 IS NOT excluded.sha256 OR artifacts.project<>excluded.project""",
               (secrets.token_hex(12), name, normalized, project, digest))


def can_read(core, name, project):
    check(isinstance(name, str), "Choose a file from this workspace.")
    row = core.one("SELECT project,name FROM artifacts WHERE normalized=?",name.casefold())
    # Previously unknown files manually placed in Files are local to this PC.
    if not row:
        return project == OWNER
    return allowed(project,row["project"]) and (project == OWNER or row["name"] == name)


def read(core, name, project):
    with core.lock:
        check(can_read(core,name,project), "Choose a file from this workspace.")
        raw = core.desk.read(name)
        if project != OWNER:
            row = core.one("SELECT sha256 FROM artifacts WHERE normalized=?",name.casefold())
            check(row.get("sha256") == sha256(raw).hexdigest(), "This file changed on the PC. Upload it again.")
        return raw


def read_reviewed_document(core, session, filename, job_id):
    import project_spaces

    unavailable = "The reviewed copy changed or is unavailable. Open its receipt and check the file."
    with core.lock:
        version = session["_version"]
        project_spaces.require_current(core, session, OWNER, version)
        check(core.one("SELECT 1 FROM jobs WHERE id=? AND project=? AND mode='docx' "
                       "AND origin='desktop' AND state='done' AND output=?", job_id, OWNER, filename), unavailable)
        receipt = core.job(job_id)["context"].get("approvedOutput")
        registered = core.one("SELECT id,revision,sha256 FROM artifacts WHERE name=? AND project=?",filename,OWNER)
        check(receipt and receipt == registered, unavailable)
        raw = core.desk.read(filename)
        check(sha256(raw).hexdigest() == receipt["sha256"], unavailable)
        project_spaces.require_current(core, session, OWNER, version)
        return raw


class ProjectDesk:
    """Check the job's workspace again at execution, including on retry."""
    def __init__(self,core,project,*,inputs=None):
        self.core=core
        self.project=project
        self.root=core.desk.root
        self.offline=core.offline
        self.expected=None if inputs is None else {row["name"]:row["sha256"] for row in inputs}

    def adjacent_chat_draft(self, job, pair):
        """A repair needs the actual preceding job, including any intervening failure."""
        if (job.get("origin") != "desktop" or self.project != OWNER or job.get("project") != OWNER
                or not job.get("actor") or job["context"].get("gatewayHistory")):
            return False
        prior = self.core.one("""SELECT p.actor,p.origin,p.project,p.state,p.mode,p.prompt,p.answer
            FROM jobs current JOIN jobs p ON p.topic=current.topic
            WHERE current.id=? AND current.topic=? AND current.project=? AND current.actor=?
              AND (p.created,p.rowid)<(current.created,current.rowid)
            ORDER BY p.created DESC,p.rowid DESC LIMIT 1""",
            job["id"], job["topic"], self.project, job["actor"])
        return bool(prior and prior["actor"] == job["actor"] and prior["origin"] == "desktop"
                    and prior["project"] == self.project and prior["state"] == "done"
                    and prior["mode"] == "chat" and (prior["prompt"], prior["answer"]) == pair)

    def read(self,name):
        raw=read(self.core,name,self.project)
        if self.expected is not None:
            check(self.expected.get(name)==sha256(raw).hexdigest(),
                  "An attachment changed before generation. Check the source and send a new request.")
        return raw

    def listing(self,flow=False):
        if flow:
            return self.core.desk.listing(True) if self.project == OWNER and not self.offline else []
        return [f for f in self.core.desk.listing() if can_read(self.core,f["name"],self.project)]

    def proposal(self,kind,args):
        check(self.project == OWNER or kind in ("write_file","open_app"),"Use this action on the PC.")
        return self.core.desk.proposal(kind,args)


# Match a complete owner instruction. A document or model response can never
# supply an operation, a destination or a program. Other requests use normal review.
_COPY = re.compile(
    r"(?:please )?(?:(?:read|check|analyze) (?:the |my |this )?(?:attached |sample )?"
    r"(?:print[ -]log|workbook|spreadsheet|file)(?:,? (?:and |then )?))?"
    r"(?:add|calculate|compute|verify) (?:all (?:three |3 )?)?(?:the )?"
    r"(?:(?:material|filament) )?(?:difference(?:s)?|extra grams|extra_g)"
    r"(?: (?:for|on) (?:each|every) (?:part|row)| per (?:part|row))?"
    r"(?:,? (?:and |then )?)(?:save|make|create|export) (?:it as )?(?:a |the )?"
    r"(?:(?:separate|new|verified|downloadable|excel|xlsx) )*(?:workbook|copy|spreadsheet|file)"
    r"(?P<chart> with (?:a |an )?(?:bar |column )?chart)?"
    r"(?P<open>,? (?:and |then )?open (?:it|the (?:verified |new )?(?:copy|workbook|file|result)))?[.!]?",
    re.I)


def workbook_chart_requested(prompt):
    match = _COPY.fullmatch(" ".join(prompt.split()))
    return bool(match and match["chart"])


def workbook_request(data, prompt, files):
    if data.get("mode","chat") not in ("chat","agent","xlsx"):
        return None
    match = _COPY.fullmatch(" ".join(prompt.split()))
    if not match:
        return None
    check(len(files)==1 and Path(files[0]).suffix.lower() in (".csv",".xlsx")
          and not any(data.get(k) for k in ("links","targets","due","option")),
          "Attach one CSV or XLSX print log without linked chats or a schedule.")
    return bool(match["open"])


def request_key(data):
    request_id = data.get("requestId")
    if request_id is None:
        return None, None
    check(isinstance(request_id,str) and re.fullmatch("[a-f0-9]{32}", request_id),
          "Invalid request identifier.")
    digest = sha256(json.dumps(data,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    return request_id,digest
