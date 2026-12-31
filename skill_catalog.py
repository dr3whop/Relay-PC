"""Versioned, explicitly reviewed skills derived from supported Relay receipts."""
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets
from time import time

from access import active_paired_session
from desk import check
import goal_ledger
import project_spaces
import projects

CAPABILITY_VERSION = 1
_MAX_CURRENT = 6
EXPIRED = "This skill or its permissions changed. Open Skills and review it again."
_SECRET = re.compile(r"(?i)(?:bearer\s+\S+|(?:password|access[_ -]?token|api[_ -]?key)\s*[:=]|-----BEGIN [A-Z ]+KEY-----|gh[pousr]_|sk-[A-Za-z0-9]{12})")
_TOOL = re.compile(r"skill_([a-f0-9]{12})_([1-9][0-9]{0,3})")
RECIPES = {
    "print": ("Workbook", goal_ledger.STEPS, "Verified tabular comparison and a saved report receipt.", True),
    "folder": ("PC folder", ("folder_plan",), "Read-only folder organization plan. No moves are applied.", False),
    "layout": ("Saved PC layout", ("workspace_preset",), "Open the normal desktop approval for the exact saved preset.", False),
}


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS relay_skills (
        id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES project_spaces(id), current INTEGER NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('draft','validated','enabled','disabled')), checkedAt REAL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS relay_skill_versions (
        skill TEXT NOT NULL REFERENCES relay_skills(id) ON DELETE CASCADE, revision INTEGER NOT NULL,
        creator TEXT NOT NULL, name TEXT NOT NULL, description TEXT NOT NULL,
        recipe TEXT NOT NULL, source TEXT NOT NULL, config TEXT NOT NULL, created REAL NOT NULL,
        capabilityVersion INTEGER NOT NULL, PRIMARY KEY(skill,revision))""")
    db.execute("""CREATE TABLE IF NOT EXISTS relay_skill_shares (
        skill TEXT NOT NULL REFERENCES relay_skills(id) ON DELETE CASCADE, revision INTEGER NOT NULL,
        device TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, PRIMARY KEY(skill,device))""")
    db.execute("""CREATE TABLE IF NOT EXISTS relay_skill_runs (
        skill TEXT NOT NULL REFERENCES relay_skills(id), revision INTEGER NOT NULL,
        actor TEXT NOT NULL, request TEXT NOT NULL, fingerprint TEXT NOT NULL,
        response TEXT NOT NULL, created REAL NOT NULL, PRIMARY KEY(actor,request))""")


def _labels(name,description):
    check(type(name) is str and type(description) is str, "Name and describe this skill.")
    name,description=name.strip(),description.strip()
    check(1<=len(name)<=60 and 1<=len(description)<=240 and name.isprintable() and description.isprintable()
          and not _SECRET.search(name+" "+description),
          "Use a short name and description without credentials or private tokens.")
    return name,description


def _unique_name(core,project,name,except_id=""):
    rows=core.many("""SELECT v.name FROM relay_skills s JOIN relay_skill_versions v
                      ON v.skill=s.id AND v.revision=s.current WHERE s.project=? AND s.id!=?""",project,except_id)
    check(all(row["name"].casefold()!=name.casefold() for row in rows),"Choose a unique skill name in this project.")


def _pc(core,session,project):
    check(session and not core.offline and not core.stopping.is_set(),"Use Skills in an online Relay profile.")
    project_spaces.require_current(core,session,project,session.get("_version",0))


def _paired(core,session,project):
    check(session and not core.offline and not core.stopping.is_set() and active_paired_session(core,session["id"])
          and project==projects.workspace(False,session),"Unlock the original paired workspace again.")


def _row(core,identifier):
    check(type(identifier) is str and re.fullmatch("[a-f0-9]{12}",identifier),EXPIRED)
    row=core.one("""SELECT s.*,v.name,v.description,v.recipe,v.source,v.config,v.created,v.capabilityVersion
                   FROM relay_skills s JOIN relay_skill_versions v ON v.skill=s.id AND v.revision=s.current
                   WHERE s.id=?""",identifier)
    check(row,EXPIRED)
    row["config"]=json.loads(row["config"])
    return row


def _authorize_run(core,session,pc,project,identifier,revision):
    row=_row(core,identifier)
    check(type(revision) is int and row["current"]==revision and row["state"]=="enabled"
          and row["capabilityVersion"]==CAPABILITY_VERSION, EXPIRED)
    if pc:
        _pc(core,session,project)
        check(row["project"]==project,EXPIRED)
    else:
        _paired(core,session,project)
        check(RECIPES[row["recipe"]][3] and core.one(
              "SELECT 1 FROM relay_skill_shares WHERE skill=? AND revision=? AND device=?",
              identifier,revision,session["id"]),EXPIRED)
    return row


def guard_run(core, job):
    mark=job["context"]["relaySkill"]
    actor={"id":job["actor"],"_version":mark["selection"]}
    return _authorize_run(core,actor,job["origin"]=="desktop",job["project"],mark["skill"],mark["revision"])


def eligible_receipt(job,meta):
    utility=meta.get("chatUtility")
    return (job["state"]=="done" and job["origin"]=="desktop" and
            ("printLogGoal" in meta or isinstance(utility,dict) and utility.get("tool")=="folder_plan"
             or job["mode"]=="desktop" and job["answer"].startswith("Saved workspace preset ")))


def _source(core,session,project,job_id):
    check(type(job_id) is str and re.fullmatch("[a-f0-9]{24}",job_id),"Choose a completed Relay task.")
    job=core.job(job_id)
    check(job and job["state"]=="done" and job["origin"]=="desktop" and job["project"]==project
          and job["actor"]==session["id"] and not job["error"] and not job["plan"],
          "Choose a successful receipt from this project and PC session.")
    receipts=core.many("SELECT capability,receipt,state FROM report_goal_steps WHERE goal=? ORDER BY ordinal",job_id)
    if tuple(row["capability"] for row in receipts)==goal_ledger.STEPS and all(
            row["state"]=="verified" and re.fullmatch("[a-f0-9]{64}",row["receipt"] or "") for row in receipts):
        if job["output"]:
            saved=goal_ledger.verified_copy_receipt(core,job_id,project)
            check(saved["name"]==job["output"] and saved["answer"]==job["answer"],
                  "The report changed after verification.")
            expected=saved["sha256"]
        else:
            expected=sha256(job["answer"].encode()).hexdigest()
        check(receipts[-1]["receipt"]==expected,"The report changed after verification.")
        return "print",{}
    utility=job["context"].get("chatUtility")
    if project==projects.OWNER and isinstance(utility,dict) and utility.get("tool")=="folder_plan" and job["output"]:
        raw=projects.read(core,job["output"],project)
        try:
            plan=json.loads(raw)
        except (ValueError,TypeError):
            plan={}
        check(type(plan) is dict and isinstance(plan.get("moves"),list) and plan.get("dry_run") is True and not plan.get("completed_moves"),
              "Use a completed read-only organizer preview.")
        return "folder",{}
    if project==projects.OWNER and job["mode"]=="desktop":
        from desktop_sequences import workspace_preset_command
        from desktop_navigation import _preset_path

        entry=workspace_preset_command(job["prompt"])
        if entry and entry[0]=="save" and job["answer"].startswith("Saved workspace preset "):
            path=_preset_path(entry[1])
            check(path.is_file() and not path.is_symlink() and path.stat().st_size<=65536,
                  "The saved workspace layout is unavailable.")
            return "layout",{"preset":entry[1],"sha256":sha256(path.read_bytes()).hexdigest()}
    raise ValueError("Save a skill from a verified print report, folder preview or saved workspace layout.")


def _revision(core,identifier,revision,creator,recipe,source,config,name,description):
    core.sql("""INSERT INTO relay_skill_versions VALUES(?,?,?,?,?,?,?,?,?,?)""",
             identifier,revision,creator,name,description,recipe,source,json.dumps(config),time(),CAPABILITY_VERSION)


def _show(row,paired=False):
    label,steps,output,shareable=RECIPES[row["recipe"]]
    return {key:row[key] for key in ("id","name","description","current","state","recipe","checkedAt")} | {
        "input":label,"steps":list(steps),"output":output,"shareable":shareable,
        **({"source":row["source"]} if not paired else {})}


def catalog(core,session,project):
    """Small, scoped metadata passed after the stable first-pass catalog prefix."""
    with core.lock:
        _pc(core,session,project)
        enabled=core.many("SELECT id FROM relay_skills WHERE project=? AND state='enabled' ORDER BY id",project)
        result={}
        for item in enabled:
            row=_row(core,item["id"])
            if row["capabilityVersion"]!=CAPABILITY_VERSION:
                continue
            key=f"skill_{row['id']}_{row['current']}"
            result[key]={"purpose":row["name"]+" — "+row["description"],
                         "parameters":{"type":"object","properties":{},"required":[],"additionalProperties":False},
                         "output":RECIPES[row["recipe"]][2]}
        return result


def routed(core,session,project,tool,arguments,data,request_id,routed_key=None):
    match=_TOOL.fullmatch(tool)
    check(match is not None and arguments=={},"Choose the saved skill and supply its input in Relay.")
    identifier,revision=match[1],int(match[2])
    with core.lock:
        row=_authorize_run(core,session,True,project,identifier,revision)
        if row["recipe"]=="print":
            files=data.get("files",[])
            if len(files)==1 and Path(files[0]).suffix.lower() in goal_ledger.EXTENSIONS:
                request=request_id or secrets.token_hex(16)
                return run(core,session,True,project,row,{"file":files[0]},request,routed_key=routed_key)
            message="Attach one CSV or XLSX print log to run this verified report skill."
        else:
            message="Open Skills and review a local target before running "+row["name"]+"."
        return core.submit({"mode":"chat","prompt":data["prompt"],"topic":data.get("topic","")},
                           session,skill_message=message,routed_key=routed_key)


def named_select(core,session,project,data):
    """Select a project skill or answer a scope question on a plain turn."""
    if core.offline or data.get("mode","chat")!="chat":
        return None
    submitted_at = time()
    wants_skill = data.get("skillAuto") is True
    if any(data.get(key) for key in ("draft","branch","due","targets","links","window","saveCopy","option","assistantProfile")):
        check(not wants_skill, "Use an ordinary project chat to select a skill.")
        return None
    from relay_commands import help_overview_request

    prompt = data.get("prompt")
    if isinstance(prompt, str) and help_overview_request(prompt):
        return None  # Explicit Help follows the fast path in Relay.submit.
    enabled=catalog(core,session,project) if wants_skill else {}
    names=(*enabled, *(("help_overview","snippet_vault") if not data.get("files") else ()))
    if not names:
        return None
    from checked_planning import select_tools
    from model import Studio
    from time import monotonic
    from gpu_queue import Busy,Cancelled

    prompt,files=data.get("prompt"),data.get("files",[])
    check(type(prompt) is str and 0<len(prompt)<=12000 and type(files) is list and len(files)<=4
          and all(type(name) is str for name in files),"Check the project question or attachment.")
    if not isinstance(core.studio,Studio):
        return None
    try:
        with core.gpu.reserve(secrets.token_hex(12),"chat",cancelled=core.stopping.is_set,timeout=10) as lease:
            client=core.studio
            context = "Named Project Space. No file is attached."
            if files:
                context = json.dumps([Path(name).suffix.lower() for name in files])
            raw=select_tools(prompt,context,
                lambda rules,inputs,schema:client.classify_tool_intent(client.primary_model,(),rules,inputs,schema,
                    lease.cancelled,monotonic()+10,max_tokens=40),
                names=names,additional=enabled,route_pass=1,max_steps=2,scoped_catalog=True)
    except (OSError,ValueError,Busy,Cancelled):
        return None
    if raw and len(raw[0])==1:
        step=raw[0][0]
        if step["tool"] in ("help_overview","snippet_vault"):
            request={key:value for key,value in data.items() if key!="skillAuto"}
            if step["tool"]=="help_overview" and not step["arguments"]:
                return core.submit(request,session,help_overview=True,help_submitted_at=submitted_at)
            if step["tool"]=="snippet_vault":
                return core.submit(request,session,skill_message=(
                    "Snippet Vault is available in Personal on this PC. Switch to Personal to use a saved template."))
        if step["tool"] in enabled:
            return routed(core,session,project,step["tool"],step["arguments"],data,data.get("requestId"))
    return None


def run(core,session,pc,project,row,inputs,request,*,routed_key=None):
    import skill_execution

    check(type(request) is str and re.fullmatch("[a-f0-9]{32}",request),"Start a new reviewed skill run.")
    args=skill_execution.inputs(core,row,project,pc,inputs)
    marker={"skill":row["id"],"revision":row["current"],"selection":session.get("_version",0)}
    fingerprint=sha256(json.dumps([marker,args],sort_keys=True).encode()).hexdigest()
    actor=session["id"]
    previous=core.one("SELECT fingerprint,response FROM relay_skill_runs WHERE actor=? AND request=?",actor,request)
    if previous:
        check(previous["fingerprint"]==fingerprint,"This request already belongs to another skill run.")
        return json.loads(previous["response"])
    if row["recipe"]=="print":
        result=goal_ledger.start(core,session,project,pc,{"name":args["file"],"requestId":request},
                                 skill=marker,routed_key=routed_key)
    elif row["recipe"]=="folder":
        result=core.submit({"mode":"chat","prompt":"Reviewed folder organization skill","requestId":request,
                            "skillBinding":fingerprint},
                           session,skill_task={"marker":marker,"inputs":args})
    else:
        result={"desktop_prompt":skill_execution.review_layout(row),"reviewRequired":True,
                "skillReview":request,"selection":marker["selection"]}
    core.sql("INSERT INTO relay_skill_runs VALUES(?,?,?,?,?,?,?)",
             row["id"],row["current"],actor,request,fingerprint,json.dumps(result),time())
    return result


def layout_review(core,session,project,request,prompt):
    """Bind the reviewed Desktop draft without replacing its native window grant."""
    check(type(request) is str and re.fullmatch("[a-f0-9]{32}",request),EXPIRED)
    _pc(core,session,project)
    record=core.one("""SELECT skill,revision,response,created FROM relay_skill_runs
                       WHERE actor=? AND request=?""",session["id"],request)
    check(record and time()-record["created"]<=300,EXPIRED)
    row=_authorize_run(core,session,True,project,record["skill"],record["revision"])
    expected=json.loads(record["response"])
    check(row["recipe"]=="layout" and expected.get("desktop_prompt")==prompt
          and expected.get("selection")==session.get("_version",0),EXPIRED)
    return {"skill":row["id"],"revision":row["current"],"selection":session.get("_version",0)}


def dispatch(core,session,pc,project,data):
    import skill_execution

    op=data.get("op")
    if op=="suggest" and data.keys()=={"op","job"}:
        check(pc,"Suggest skill details from the signed-in PC.")
        with core.lock:
            _pc(core,session,project)
            recipe,_=_source(core,session,project,data["job"])
        candidate=skill_execution.suggest(core,recipe)
        with core.lock:
            _pc(core,session,project)
            name,description=_labels(candidate.get("name"),candidate.get("description"))
            return {"name":name,"description":description}
    with core.lock:
        if pc:
            _pc(core,session,project)
        else:
            _paired(core,session,project)
        if data=={"op":"list"}:
            if pc:
                rows=core.many("SELECT id FROM relay_skills WHERE project=? ORDER BY rowid DESC",project)
                devices=core.many("SELECT id,created FROM sessions WHERE scope!='desktop' AND expires>? ORDER BY created",time())
            else:
                rows=core.many("""SELECT s.id FROM relay_skills s JOIN relay_skill_shares a ON a.skill=s.id
                                  AND a.revision=s.current WHERE a.device=? AND s.state='enabled'""",session["id"])
                devices=[]
            return {"skills":[_show(_row(core,row["id"]),paired=not pc) for row in rows],"devices":devices}
        if op=="run" and data.keys()=={"op","id","revision","inputs","requestId"}:
            row=_authorize_run(core,session,pc,project,data["id"],data["revision"])
            return run(core,session,pc,project,row,data["inputs"],data["requestId"])
        check(pc,"Manage skills on the signed-in PC.")
        if op=="capture" and data.keys()=={"op","job","name","description"}:
            name,description=_labels(data["name"],data["description"])
            recipe,config=_source(core,session,project,data["job"])
            _unique_name(core,project,name)
            check(core.one("SELECT count(*) n FROM relay_skills WHERE project=?",project)["n"]<40,
                  "This project has reached its skill storage limit.")
            identifier=secrets.token_hex(6)
            with core.db:
                core.sql("BEGIN IMMEDIATE")
                core.sql("INSERT INTO relay_skills VALUES(?,?,1,'draft',NULL)",identifier,project)
                _revision(core,identifier,1,session["id"],recipe,data["job"],config,name,description)
            return _show(_row(core,identifier))
        row=_row(core,data.get("id"))
        identifier,revision=row["id"],row["current"]
        check(row["project"]==project and type(data.get("revision")) is int and data["revision"]==revision,EXPIRED)
        if op=="history" and data.keys()=={"op","id","revision"}:
            return {"versions":core.many("""SELECT revision,name,description,created FROM relay_skill_versions
                     WHERE skill=? ORDER BY revision DESC""",identifier),
                    "shared":[item["device"] for item in core.many(
                        "SELECT device FROM relay_skill_shares WHERE skill=? AND revision=?",identifier,revision)]}
        if op=="validate" and data.keys()=={"op","id","revision"}:
            check(row["capabilityVersion"]==CAPABILITY_VERSION,EXPIRED)
            result=skill_execution.trial(row)
            core.sql("""UPDATE relay_skills SET state=CASE WHEN state='enabled' THEN state ELSE 'validated' END,
                        checkedAt=? WHERE id=?""",time(),identifier)
            return result
        if op=="state" and data.keys()=={"op","id","revision","enabled"}:
            check(type(data["enabled"]) is bool,"Review the skill status.")
            if data["enabled"]:
                check(row["state"]=="validated" and row["checkedAt"] is not None and row["capabilityVersion"]==CAPABILITY_VERSION,
                      "Pass a dry trial before enabling this revision.")
                check(core.one("SELECT count(*) n FROM relay_skills WHERE project=? AND state='enabled'",project)["n"]<_MAX_CURRENT,
                      "Disable one active skill before enabling another.")
            with core.db:
                core.sql("BEGIN IMMEDIATE")
                core.sql("UPDATE relay_skills SET state=?,checkedAt=? WHERE id=?",
                         "enabled" if data["enabled"] else "disabled",row["checkedAt"] if data["enabled"] else None,identifier)
                if not data["enabled"]:
                    core.sql("DELETE FROM relay_skill_shares WHERE skill=?",identifier)
            return _show(_row(core,identifier))
        if op=="share" and data.keys()=={"op","id","revision","device","enabled"}:
            device=data["device"]
            check(type(data["enabled"]) is bool and type(device) is str and active_paired_session(core,device)
                  and RECIPES[row["recipe"]][3] and row["state"]=="enabled","Only enabled read-only skills can be shared.")
            if data["enabled"]:
                core.sql("INSERT OR REPLACE INTO relay_skill_shares VALUES(?,?,?)",identifier,revision,device)
            else:
                core.sql("DELETE FROM relay_skill_shares WHERE skill=? AND device=?",identifier,device)
            return {"shared":data["enabled"]}
        if op=="edit" and data.keys()=={"op","id","revision","name","description"}:
            name,description=_labels(data["name"],data["description"])
        elif op=="restore" and data.keys()=={"op","id","revision","previous"}:
            check(type(data["previous"]) is int,"Choose a prior revision.")
            old=core.one("SELECT name,description FROM relay_skill_versions WHERE skill=? AND revision=?",
                         identifier,data["previous"])
            check(old,EXPIRED)
            name,description=old["name"],old["description"]
        else:
            raise ValueError("Choose an available skill action.")
        _unique_name(core,project,name,except_id=identifier)
        check(revision<9999,"This skill reached its revision limit.")
        with core.db:
            core.sql("BEGIN IMMEDIATE")
            _revision(core,identifier,revision+1,session["id"],row["recipe"],row["source"],row["config"],name,description)
            core.sql("UPDATE relay_skills SET current=?,state='draft',checkedAt=NULL WHERE id=?",revision+1,identifier)
            core.sql("DELETE FROM relay_skill_shares WHERE skill=?",identifier)
        return _show(_row(core,identifier))
