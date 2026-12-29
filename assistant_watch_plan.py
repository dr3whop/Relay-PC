"""Reviewable Chat watches backed by the existing recurrence rows and receipts."""
from hashlib import sha256
from http.client import HTTPException
import json
from pathlib import Path
import re
import time

from desk import RENDER_TYPES, check, safe_name
import projects

EVENTS = {"file_changed": "File changes", "url_changed": "Public page changes", "print_finished": "Current print finishes"}
CLOSED = 'Watch finished.'
EXPIRED = 'Watch expired.'
INTERVALS = {"file_changed": 30, "url_changed": 300, "print_finished": 10}
_CLOCK = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d", re.ASCII)
_ID = re.compile(r"[a-f0-9]{24}")


def describe(job, arguments):
    """Build a plain read-only draft. No connections, file reads or schedule writes."""
    event = arguments.get("event")
    target = arguments.get("target", "")
    check(event in EVENTS and isinstance(target, str) and len(target) <= 1024,
          "Choose a supported watched event.")
    repeats = arguments.get("repeat", False)
    check(type(repeats) is bool, "Choose whether the watch repeats.")
    if event == "print_finished":
        target = ""  # Printer identity comes from fresh local telemetry at approval.
        repeats = False
    elif event == "url_changed":
        from web_pages import allowed

        check(target and target in job["prompt"] and allowed(target),
              "Include the exact public HTTPS page in your request.")
    else:
        target = safe_name(target, RENDER_TYPES)
        check(target in job["files"] or target in job["prompt"],
              "Attach the file or name an existing Workspace file.")
    return dict(event=event,target=target,repeat=repeats,label=EVENTS[event])


def utility(core, job, arguments):
    draft = describe(job, arguments)
    if job["origin"] == "paired":
        return (f"Watch draft: {draft['label']}. Review and enable this watch in Personal on your PC. "
                "A paired browser can draft a watch and can see its own chat. No watch was started.", None)
    return (f"Watch draft: {draft['label']}. Open Review watch to check the target, expiration, "
            "and quiet hours before enabling it. No watch was started.", None)


def _fingerprint(settings):
    return sha256(json.dumps([settings.get("ip"),settings.get("serial")]).encode()).hexdigest()


def _active_printer(core):
    from orchestrator import bridge_settings
    from reflex_engine import ACTIVE_PRINTS
    from tool_provisioner import enabled

    check(not core.offline and "maker" in enabled(core), "Enable the Maker pack in Personal on the PC.")
    settings = bridge_settings(core, "bambu_printer_bridge")
    check(all(settings.get(field) for field in ("ip","serial","access_code")), "Configure the Bambu printer in Connections.")
    job, state, checked = core.print_watchdog.identity()
    check(job and state in ACTIVE_PRINTS and checked and time.time()-checked <= 65,
          "Relay needs a recent reading of an identified active print.")
    return str(job), _fingerprint(settings)


def _policy(data, now):
    days = data.get("days")
    check(type(days) is int and 1 <= days <= 30, "Choose an expiration of 1 to 30 days.")
    start, end = data.get("quietStart"),data.get("quietEnd")
    check((start == end == "") or (isinstance(start,str) and isinstance(end,str)
          and _CLOCK.fullmatch(start) and _CLOCK.fullmatch(end) and start != end),
          "Choose both local quiet-hour times or leave them blank.")
    return dict(expires=now+days*86400,quietStart=start,quietEnd=end)


def dispatch(core, session, pc, project, data):
    """Bind a completed draft to its real actor and require PC confirmation."""
    import project_spaces
    import recurrences

    op, identifier = data.get("op"), data.get("id")
    check(isinstance(identifier,str) and _ID.fullmatch(identifier) and op in ("preview","enable"),
          "Choose a finished watch draft.")
    fields={"op","id"} if op=="preview" else {"op","id","days","quietStart","quietEnd"}
    check(set(data)==fields, "Review the watch settings before enabling.")
    with core.lock, core.db:
        actor = session["id"]
        job = core.job(identifier)
        check(job and job["actor"] == actor and job["project"] == project and job["state"] == "done",
              "This watch draft is unavailable in the current chat.")
        plan = job["context"].get("chatUtility")
        check(isinstance(plan,dict) and plan.get("tool")=="watch_draft", "This chat contains no watch draft.")
        draft = describe(job,plan["arguments"])
        if op == "preview":
            return dict(draft,canEnable=bool(pc and project==projects.OWNER))
        check(pc and project==projects.OWNER and job["origin"]=="desktop", "Enable watches in Personal on your PC.")
        version=session.get("_version",0)
        project_spaces.require_current(core,session,project,version)
        core.sql("BEGIN IMMEDIATE")
        now=time.time()
        policy=_policy(data,now)
        policy.update(days=data["days"],event=draft["event"],target=draft["target"],repeat=draft["repeat"],source=identifier)
        event=draft["event"]
        if event=="file_changed":
            check(projects.can_read(core,draft["target"],project), "Choose an authorized Personal Workspace file.")
            path=Path(core.desk.files)/draft["target"]
            check(path.is_file(), "The selected Workspace file is unavailable.")
            observation = recurrences._file_observation(str(path))
            check(observation not in (None,"missing"), "The selected Workspace file is unavailable.")
            policy["initial"] = observation
        elif event=="print_finished":
            policy["printJob"],policy["printer"]=_active_printer(core)
        elif core.offline:
            raise ValueError("Public page watches use the Standard profile.")
        zone=recurrences._WindowsZone()
        return recurrences.create_watch(core,actor,version,policy,zone,now)


def observe(core, row, policy):
    """Run a bounded read. Never start a model or submit an action."""
    event=policy["event"]
    try:
        if event=="file_changed":
            with core.lock:
                check(projects.can_read(core,policy["target"],projects.OWNER),"The watched file changed scope.")
                path=Path(core.desk.files)/safe_name(policy["target"],RENDER_TYPES)
            return _file_seen(path)
        if event=="url_changed":
            from web_pages import _get, allowed

            url=policy["target"]
            if not allowed(url):
                return None
            end=time.monotonic()+3
            def remaining():
                seconds=end-time.monotonic()
                if seconds<=0:
                    raise TimeoutError("The public page check exceeded its time limit.")
                return seconds

            body, _ = _get(url,remaining,("text/html","text/plain","application/json"))
            return sha256(body.encode() if isinstance(body,str) else body).hexdigest()
        from orchestrator import bridge_settings

        job,state,checked=core.print_watchdog.identity()
        valid=(job is not None and str(job)==policy["printJob"] and checked and time.time()-checked<=65
               and _fingerprint(bridge_settings(core,"bambu_printer_bridge"))==policy["printer"])
        return "finished" if valid and state=="FINISH" else None
    except (OSError, HTTPException, ValueError):
        return None


def _file_seen(path):
    from recurrences import _file_observation

    return _file_observation(str(path))


def quiet(policy, zone, now):
    start,end=policy["quietStart"],policy["quietEnd"]
    if not start:
        return False
    current=zone.local(now).strftime("%H:%M")
    return start<=current<end if start<end else current>=start or current<end
