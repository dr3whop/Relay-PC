"""Durable, workspace-scoped print-log reports on Relay's existing job queue."""
from hashlib import sha256
import json
from pathlib import Path
import secrets
from time import time

from access import active_paired_session
from desk import check, safe_name
from model import Stopped
import project_spaces
import projects
import space_files
import workbook


STEPS = ("read_print_log", "verify_differences", "publish_report")
EXTENSIONS = {".csv", ".xlsx"}
_CONTEXT = "printLogGoal"
_CHANGED = "The source changed. Select the current workbook to start a new report."


class Blocked(ValueError):
    """The source or its workspace authorization is no longer available."""


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS report_goals (
        id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
        actor TEXT NOT NULL, project TEXT NOT NULL, revision INTEGER NOT NULL,
        source_hash TEXT NOT NULL, source_ref TEXT, retries INTEGER NOT NULL DEFAULT 0,
        resolution TEXT NOT NULL DEFAULT '')""")
    db.execute("""CREATE INDEX IF NOT EXISTS report_goal_scope
                  ON report_goals(actor,project,revision)""")
    db.execute("""CREATE TABLE IF NOT EXISTS report_goal_steps (
        goal TEXT NOT NULL REFERENCES report_goals(id) ON DELETE CASCADE,
        ordinal INTEGER NOT NULL, operation_id TEXT NOT NULL UNIQUE,
        capability TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending'
           CHECK(state IN ('pending','claimed','verified')),
        receipt TEXT, modified REAL NOT NULL,
        PRIMARY KEY(goal,ordinal))""")
    db.execute("""CREATE TABLE IF NOT EXISTS report_goal_exports (
        goal TEXT PRIMARY KEY REFERENCES report_goals(id) ON DELETE CASCADE,
        file_id TEXT NOT NULL, name TEXT NOT NULL, sha256 TEXT NOT NULL, answer TEXT NOT NULL)""")


def _authorize(core, actor, project, revision, pc):
    if pc:
        project_spaces.require_current(core, {"id": actor}, project, revision)
    else:
        check(active_paired_session(core, actor) and project == "paired-" + actor and revision == 0,
              "Unlock this paired workspace again before starting a report.")


def _source(core, project, name):
    if space_files.is_named(project):
        return space_files.read(core, project, name)
    return projects.read(core, name, project)


def _source_ref(core, project, name):
    if space_files.is_named(project):
        return space_files.stamp(core, project, name)
    row = core.one("SELECT id,revision FROM artifacts WHERE normalized=?", name.casefold())
    return json.dumps([row["id"], row["revision"]]) if row else None


def _digest(raw):
    return sha256(raw).hexdigest()


def _read(core, goal, name):
    try:
        raw = _source(core, goal["project"], name)
        reference = _source_ref(core, goal["project"], name)
    except (OSError, ValueError):
        raise Blocked("The source is unavailable. Select the current workbook and send again.") from None
    if reference != goal["source_ref"] or _digest(raw) != goal["source_hash"]:
        raise Blocked(_CHANGED)
    return raw


def _find(core, identifier):
    return core.one("SELECT * FROM report_goals WHERE id=?", identifier)


def start(core, session, project, pc, data, *, skill=None, routed_key=None):
    check({"name", "requestId"} <= data.keys() <= {"name", "requestId", "saveCopy"},
          "Choose a Workspace print log.")
    save_copy = data.get("saveCopy", False)
    check(type(save_copy) is bool and (not save_copy or pc and space_files.is_named(project) and skill is None),
          "Save this checked copy from the selected Project Space on the PC.")
    name = safe_name(data["name"], EXTENSIONS)
    request, fingerprint = routed_key or projects.request_key({"report": "print_log", **data,
                                                               **({"skill":skill} if skill else {})})
    check(request, "Start this report from Today.")
    actor = session["id"]
    revision = session.get("_version", 0) if pc else 0
    with core.lock:
        check(not core.stopping.is_set(), "Relay is restarting. Try again once it reconnects.")
        _authorize(core, actor, project, revision, pc)
        previous = core.one("""SELECT id,request_hash FROM jobs WHERE actor=? AND request_id=?""", actor, request)
        if previous:
            goal = _find(core, previous["id"])
            check(goal and goal["project"] == project and goal["revision"] == revision
                  and previous["request_hash"] == fingerprint,
                  "This request already belongs to another task. Start a new report.")
            return {"id": goal["id"], "topic": goal["id"]}
        raw = _source(core, project, name)
        reference = _source_ref(core, project, name)
        now, identifier = time(), secrets.token_hex(12)
        meta={_CONTEXT: name, "offline": core.offline, "memoryOff": True}
        if save_copy:
            meta["printLogCopy"] = True
        if skill:
            meta["relaySkill"]=skill
        context = json.dumps(meta)
        core.sql("BEGIN IMMEDIATE")
        try:
            core.sql("""INSERT INTO jobs(id,topic,prompt,files,mode,option,created,due,state,model,
                       modified,context,project,origin,actor,request_id,request_hash)
                       VALUES(?,?,?,'[]','chat','',?,?,'queued','',?,?,?,?,?,?,?)""",
                     identifier, identifier, "Verified print-log report", now, now, now, context,
                     project, "desktop" if pc else "paired", actor, request, fingerprint)
            core.sql("""INSERT INTO report_goals(id,actor,project,revision,source_hash,source_ref)
                        VALUES(?,?,?,?,?,?)""", identifier, actor, project, revision, _digest(raw), reference)
            for ordinal, step in enumerate(STEPS, 1):
                core.sql("""INSERT INTO report_goal_steps(goal,ordinal,operation_id,capability,modified)
                            VALUES(?,?,?,?,?)""", identifier, ordinal, secrets.token_hex(16), step, now)
            core.sql("COMMIT")
        except BaseException:
            core.sql("ROLLBACK")
            raise
    core.wake.set()
    return {"id": identifier, "topic": identifier}


def _phase(core, identifier, ordinal, receipt=None):
    if receipt is None:
        core.sql("""UPDATE report_goal_steps SET state='claimed',modified=?
                    WHERE goal=? AND ordinal=? AND state='pending'""", time(), identifier, ordinal)
        return
    row = core.one("SELECT state,receipt FROM report_goal_steps WHERE goal=? AND ordinal=?", identifier, ordinal)
    if row.get("state") == "verified":
        check(row["receipt"] == receipt, "A previous step could not be verified again.")
        return
    check(core.sql("""UPDATE report_goal_steps SET state='verified',receipt=?,modified=?
                      WHERE goal=? AND ordinal=? AND state='claimed'""",
                   receipt, time(), identifier, ordinal).rowcount == 1,
          "The report step is no longer active.")


def report_values(rows, report):
    """Independently check the report against the parsed source using exact grams."""
    pairs = [(row.planned, row.used) for row in rows]
    planned, used = sum(p for p, _ in pairs), sum(u for _, u in pairs)
    differences = tuple(u - p for p, u in pairs)
    check(report.differences == differences and (report.planned, report.used, report.total) ==
          (planned, used, used - planned) and sum(differences) == used - planned,
          "The source values did not reconcile. Check the print log before trying again.")
    return {"parts": len(pairs), "planned": f"{planned:f}",
            "used": f"{used:f}", "difference": f"{used - planned:f}"}


def verified_copy_receipt(core, identifier, project):
    saved = core.one("SELECT * FROM report_goal_exports WHERE goal=?", identifier)
    check(saved, "The checked copy has no saved receipt.")
    raw = space_files.read_published_report(core, project, saved["name"], saved["file_id"])
    check(_digest(raw) == saved["sha256"], "The checked copy changed after publication.")
    return saved


def _finish_copy(core, goal, source):
    """Finish a registered copy exactly once. Caller owns the database transaction."""
    identifier = goal["id"]
    _read(core, goal, source)
    saved = verified_copy_receipt(core, identifier, goal["project"])
    _phase(core, identifier, 3, saved["sha256"])
    changed = core.sql("""UPDATE jobs SET state='done',answer=?,output=?,modified=?
                          WHERE id=? AND state='running'""",
                       saved["answer"], saved["name"], time(), identifier)
    check(changed.rowcount == 1, "The report is no longer active.")


def _publish_copy(core, goal, source, raw, answer, guard):
    def authorize():
        guard()
        _read(core, goal, source)

    def record(row):
        core.sql("""INSERT INTO report_goal_exports(goal,file_id,name,sha256,answer)
                    VALUES(?,?,?,?,?)""", goal["id"], row["id"], row["name"], row["sha256"], answer)

    with core.lock:
        space_files.publish_report(core, goal["project"], authorize, "Verified print-log copy.xlsx", raw, record)
        with core.db:
            core.sql("BEGIN IMMEDIATE")
            guard()
            _finish_copy(core, goal, source)


def execute(core, job, cancelled, stage):
    identifier = job["id"]
    name = job["context"][_CONTEXT]
    goal = _find(core, identifier)
    check(goal and job["actor"] == goal["actor"] and job["project"] == goal["project"]
          and core.offline == job["context"]["offline"], "Report scope changed. Start a new report.")

    def guard():
        if cancelled():
            raise Stopped()
        try:
            _authorize(core, goal["actor"], goal["project"], goal["revision"], job["origin"] == "desktop")
            if "relaySkill" in job["context"]:
                from skill_catalog import guard_run

                guard_run(core,job)
        except ValueError as error:
            raise Blocked(str(error)) from None

    with core.lock:
        guard()
        _phase(core, identifier, 1)
        raw = _read(core, goal, name)
    stage("Reading the source print log")
    saving = job["context"].get("printLogCopy") is True
    extension = Path(name).suffix.casefold()
    if saving:
        rows, rate = workbook.project_input(raw, extension)
    else:
        rows, rate = workbook.inspect_log(raw, extension), None
    with core.lock:
        guard()
        _phase(core, identifier, 1, _digest(raw))
        _phase(core, identifier, 2)
    stage("Checking the differences")
    report = workbook.compute_differences(rows)
    values = report_values(rows, report)
    summary = workbook.project_summary(report, rate) if saving else ()
    receipt = _digest(json.dumps(values, sort_keys=True).encode() if not saving else
                      json.dumps([(label, str(value)) for label, value in summary]).encode())
    if saving:
        copy = workbook.write_copy(report, project=True, rate=rate)
        workbook.verify_copy(copy, report, project=True, rate=rate)
    with core.lock:
        guard()
        _phase(core, identifier, 2, receipt)
        _read(core, goal, name)
        _phase(core, identifier, 3)
    stage("Publishing the verified report")
    answer = (f"Verified {values['parts']} parts in the source print log. "
              f"Used {values['used']} g minus planned {values['planned']} g equals "
              f"{values['difference']} g.")
    if saving:
        answer += "\n\nThe checked workbook includes source rows and these verified figures."
        answer += "".join(f"\n- {label}: {value:f}" for label, value in summary[:6])
        _publish_copy(core, goal, name, copy, answer, guard)
        return
    with core.lock:
        guard()
        _read(core, goal, name)
        core.sql("BEGIN IMMEDIATE")
        try:
            _phase(core, identifier, 3, _digest(answer.encode()))
            changed = core.sql("""UPDATE jobs SET state='done',answer=?,modified=?
                                  WHERE id=? AND state='running'""", answer, time(), identifier)
            check(changed.rowcount == 1, "The report is no longer active.")
            core.sql("COMMIT")
        except BaseException:
            core.sql("ROLLBACK")
            raise


def recover(core):
    """Requeue deterministic reads once; keep uncertain publication for review."""
    if core.one("PRAGMA user_version")["user_version"] == 0:
        return
    rows = core.many("""SELECT r.*,j.origin,j.context,s.state AS publish FROM report_goals r
                        JOIN jobs j ON j.id=r.id JOIN report_goal_steps s ON s.goal=r.id
                        WHERE j.state='running' AND s.ordinal=3
                          AND coalesce(json_extract(j.context,'$.offline'),0)=?""", int(core.offline))
    core.sql("BEGIN IMMEDIATE")
    try:
        for row in rows:
            identifier = row["id"]
            try:
                _authorize(core, row["actor"], row["project"], row["revision"], row["origin"] == "desktop")
            except ValueError:
                core.sql("UPDATE report_goals SET resolution='blocked' WHERE id=?", identifier)
                core.sql("""UPDATE jobs SET state='failed',error=?,modified=? WHERE id=?""",
                         "The originating workspace or sign-in changed.", time(), identifier)
                continue
            context = json.loads(row["context"])
            if row["publish"] == "claimed" and context.get("printLogCopy") is True:
                # An absent or changed file remains for review. Never replay the copy.
                core.sql("SAVEPOINT recover_report_copy")
                try:
                    _finish_copy(core, row, context[_CONTEXT])
                except (ValueError, OSError):
                    core.sql("ROLLBACK TO recover_report_copy")
                else:
                    core.sql("RELEASE recover_report_copy")
                    continue
                core.sql("RELEASE recover_report_copy")
            if row["retries"] == 0 and row["publish"] == "pending":
                core.sql("UPDATE report_goals SET retries=1 WHERE id=?", identifier)
                core.sql("UPDATE jobs SET state='queued',modified=? WHERE id=?", time(), identifier)
            else:
                resolution = "review" if row["publish"] != "pending" else "interrupted"
                core.sql("UPDATE report_goals SET resolution=? WHERE id=?", resolution, identifier)
                core.sql("""UPDATE jobs SET state='failed',error=?,modified=? WHERE id=?""",
                         "Relay stopped before publishing a verified report. Check this task before starting again.",
                         time(), identifier)
        core.sql("COMMIT")
    except BaseException:
        core.sql("ROLLBACK")
        raise


def cards(core, actor, project):
    """Use exact scope. Expose verification count and the job link only."""
    entries = core.many("""SELECT g.id,g.resolution,j.state,count(s.receipt) AS verified
        FROM report_goals g JOIN jobs j ON j.id=g.id JOIN report_goal_steps s ON s.goal=g.id
        WHERE g.actor=? AND g.project=? AND coalesce(json_extract(j.context,'$.offline'),0)=?
        GROUP BY g.id ORDER BY j.state IN ('running','queued') DESC,j.modified DESC LIMIT 8""",
        actor, project, int(core.offline))
    for row in entries:
        row["state"] = row.pop("resolution") or row["state"]
        row["total"] = len(STEPS)
    return entries
