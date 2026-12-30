"""Read-only Today projection of authorized Relay home summaries.

The projection accepts scoped data only. The read endpoint binds the session
and reads existing jobs, watches and schedules without running providers.
"""
from collections.abc import Mapping
from math import isfinite
from time import time

_ACTIVE = {"queued", "running", "review", "applying"}
_TERMINAL = {"done", "failed", "cancelled"}
_PRIORITY = {"review": 0, "running": 1, "applying": 2, "queued": 3}
_PRINTER = {"IDLE", "RUNNING", "PAUSE", "PREPARE", "FINISH", "FAILED"}
_EVENTS = {"New file", "Local service changed", "Print cooled", "Home device changed",
           "Watch change observed", "Watched print finished"}
_SCHEDULES = {"chat", "workbook", "briefing", "overnight"}
_MODES = {"chat": "Chat task", "agent": "Agent task", "desktop": "Desktop task",
          "code": "Code task"}


def _rows(value):
    if isinstance(value, (list, tuple)):
        return (row for row in value if isinstance(row, Mapping))
    return iter(())


def _number(value):
    if type(value) not in (int, float):
        return None
    try:
        return value if isfinite(value) else None
    except OverflowError:
        return None


def _text(value, limit=120):
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _job(row):
    state = row.get("state")
    if not isinstance(state, str) or state not in _ACTIVE | _TERMINAL:
        return None
    identifier = row.get("id")
    if not isinstance(identifier, str) or not identifier:
        return None
    mode = row.get("mode")
    default = _MODES.get(mode, "Relay task") if isinstance(mode, str) else "Relay task"
    title = default  # Avoid copying potentially sensitive raw prompts into a dashboard.
    return {"id": identifier, "state": state, "title": title,
            "due": _number(row.get("due")), "modified": _number(row.get("modified"))}


def build_today(home, *, schedules=None, paired=False, limit=8, now=None):
    """Bounded view; schedule=None means unavailable, not zero schedules.

    `home` is Relay.home's already scoped response. Only an actively
    authorized Personal PC may supply the existing schedule view; paired
    callers receive no schedule metadata even if a caller passes it here.
    Frontend must render returned titles as text, not HTML. Raw prompts,
    filenames, provider messages and approval targets are not copied.
    """
    if type(limit) is not int or not 1 <= limit <= 32:
        raise ValueError("Choose between 1 and 32 items.")
    if not isinstance(home, Mapping):
        raise TypeError("An authorized home summary is required.")
    # Never let a payload marked as paired opt into PC titles.
    paired = paired or home.get("pc") is not True
    now = time() if now is None else now
    jobs = [job for row in _rows(home.get("items"))
            if (job := _job(row)) is not None]
    active = [job for job in jobs if job["state"] in _ACTIVE]
    active.sort(key=lambda j: (_PRIORITY[j["state"]],
                              -(j["modified"] or 0), j["id"]))
    recent = [job for job in jobs if job["state"] in _TERMINAL]
    recent.sort(key=lambda j: (-(j["modified"] or 0), j["id"]))
    available = (not paired and home.get("offline") is not True and isinstance(schedules, Mapping)
                 and isinstance(schedules.get("schedules"), list))
    upcoming = []
    if available:
        for row in _rows(schedules["schedules"]):
            if row.get("state") != "active":
                continue
            due = _number(row.get("next"))
            identifier = row.get("id")
            if due is None or not isinstance(identifier, str) or not identifier:
                continue
            kind = _text(row.get("kind"), 30)
            upcoming.append({"id": identifier, "due": due, "kind": kind if kind in _SCHEDULES else "check"})
        upcoming.sort(key=lambda r: (r["due"], r["id"]))
    # Reflex messages on PC can contain filenames; don't use them on paired
    # views even though the provider currently returns scoped summaries.
    events_available = home.get("offline") is not True and isinstance(home.get("reflexNotices"), list)
    events = []
    for row in _rows(home.get("reflexNotices") if events_available else None):
        label = _text(row.get("label"), 60)
        if label:
            events.append({"label": label if label in _EVENTS else "Watched event",
                           "summary": "An event was observed."})
    printer = home.get("printWatchdog")
    printer_available = (home.get("offline") is not True and isinstance(printer, Mapping)
                         and isinstance(printer.get("alerts"), list))
    checked = _number(printer.get("checked_at")) if printer_available and not paired else None
    state = _text(printer.get("state"), 24) if checked is not None else ""
    status = "stale" if checked is not None and now - checked > 30 else (
        state.lower() if state in _PRINTER else "unavailable")
    alerts = [] if not printer_available else [
        {"summary": "Printer alert"}
        for row in _rows(printer["alerts"])
    ]
    return {"version": 1, "active": active[:limit], "recent": recent[:limit],
            "counts": {"active": len(active), "recent": len(recent)},
            "upcoming": upcoming[:limit], "events": events[:limit],
            "printer_status": status, "printer_alerts": alerts[:limit],
            "availability": {"schedules": available, "printer": printer_available, "events": events_available}}



def snapshot(core, session, *, pc):
    """Read an authorized dashboard without calling home, a model or hardware."""
    from access import active_paired_session
    from desk import check
    import goal_ledger
    import personal_identity
    import project_spaces
    import projects
    import recurrences

    with core.lock:
        actor = session.get("id")
        project = projects.workspace(pc,session)
        if pc:
            project_spaces.require_current(core,session,project,session.get("_version",0))
        else:
            check(active_paired_session(core,actor), "Please unlock Relay.")
        personal = pc and project == projects.OWNER
        items = core.workspace_jobs(pc, project, "id,state,mode,due,modified")
        events = core.reflexes.view(paired=not pc) if not core.offline and (personal or not pc) else None
        printer = core.print_watchdog.view(paired=not pc) if not core.offline and (personal or not pc) else None
        schedules = recurrences.today_rows(core,session) if personal and not core.offline else None
        if schedules is not None:
            receipts=recurrences.today_watch_notices(core,session,time())
            events += [{"label":"Watched print finished" if row["outcome"]=="print_finished"
                                 else "Watch change observed"} for row in receipts]
        view = build_today(dict(pc=pc,offline=core.offline,items=items,reflexNotices=events,
                                printWatchdog=printer), schedules=schedules, paired=not pc)
        view["goals"] = goal_ledger.cards(core, actor, project)
        identity = personal_identity.view(core, session, pc)
        if identity:
            view["identity"] = {key: identity[key] for key in ("alias", "cards")}
            view["identity"]["editable"] = personal
        return view
