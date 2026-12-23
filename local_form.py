"""Bridge the signed-in PC practice tab to the guarded Desktop worker.

Only the existing Desktop worker may start an operation or activate a window.
The tab supplies direct observations of its own inert controls, never window
handles, model instructions, grant tokens, task IDs or success claims.
"""
from dataclasses import dataclass, field, asdict
import secrets
import threading
import time

from desk import check
from desktop_browser import _title_matches
import form_control as form
import project_spaces
import window_control as windows


HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Print draft</title><link rel="icon" href="/logo.svg">
<link rel="stylesheet" href="/style.css"><link rel="stylesheet" href="/local-form.css">
<script defer src="/local-form.js"></script></head>
<body class="practice"><main id="printPractice">
<header><img alt="" src="/logo.svg" width="30" height="30"><b>Relay</b>
<span>Desktop practice</span></header>
<h1>Print draft</h1>
<p>Keep this window open. Send the command below from Desktop in your original chat.
Relay can return here to fill and check the fields. This draft has no submit action.</p>
<code>Fill local print form: Part=Parts tray; Planned_g=240; Used_g=306</code>
""" + form.MARKUP + """
<footer><p id="practiceStatus" role="status">Connecting to your PC…</p>
<button type="button" id="practiceStop" disabled>Stop</button></footer>
<p class="small">Stop in Relay or press Ctrl+Shift+F8 during a task. Close this window to discard the draft.</p>
</main></body></html>"""

_PC = "Open the practice form from Personal on your signed-in PC."
_OPEN = "Open a fresh practice form in Desktop and keep its window open."
_FOCUS = "The practice window or focus changed. Check the draft before trying again."
_UNKNOWN = "The practice tab stopped responding. Check its fields before trying again."
_TIMEOUT = 18


@dataclass
class Flight:
    job: dict
    target: windows.Target
    guard: object
    deadline: float
    event: threading.Event = field(default_factory=threading.Event)
    token: str = ""
    change: form.Change | None = None
    verified: bool = False
    error: str = ""


@dataclass
class Tab:
    version: int
    claim: str
    expires: float
    page: str = ""
    title: str = ""
    flight: Flight | None = None


def _active(core, actor, tab):
    check(core.local_forms.get(actor) is tab and tab.expires > time.monotonic(), _OPEN)
    project_spaces.require_current(core, {"id": actor}, "owner", tab.version)


def _reading(tab, actor, target, data):
    # The fixed client reports its control list in document order. Reject
    # absent, malformed or extra controls before passing it to the receipt.
    rows = data.get("fields")
    check(type(rows) is list and len(rows) == len(form.FIELDS)
          and all(type(r) is dict and r.keys() == {"name", "kind", "visible", "editable", "value"}
                  and type(r["value"]) is str and len(r["value"]) <= 64 for r in rows), _FOCUS)
    return form.View(actor, target, tab.page, tuple(form.Control(**r) for r in rows),
                     local=True, visible=data.get("visible"), focused=data.get("focused"),
                     can_submit=data.get("canSubmit"), submitted=data.get("submitted"))


def _step(core, actor, tab, flight, data):
    op = data["op"]
    check(op in ("read", "permit") and flight.token and data.get("token") == flight.token
          and (op == "permit") == (flight.change is not None), _OPEN)
    flight.token = secrets.token_hex(16)
    flight.guard()
    check(time.monotonic() < flight.deadline, _UNKNOWN)
    # This identity is independently obtained from the unlocked foreground
    # Windows process. A tab's title or self-reported focus alone cannot pass.
    target = windows.current_target()
    check(target == flight.target, _FOCUS)
    if op == "permit":
        # Recheck access after the tab has had a chance to detect local Stop,
        # takeover or a stale view. Never dispatch a field twice.
        check(data.keys() == {"op", "page", "token"}, _FOCUS)
        binding, _ = form._source(core, flight.job, target, tab.page)
        receipt = form._receipt(core, flight.job["id"], binding)
        check(receipt["state"] == "pending", _UNKNOWN)
        flight.guard()
        change, flight.change = flight.change, None
        return dict(state="edit", token=flight.token, change=asdict(change))
    check(data.keys() == {"op", "page", "token", "fields", "visible", "focused", "canSubmit", "submitted"},
          _FOCUS)
    view = _reading(tab, actor, target, data)
    flight.change = form.advance(core, flight.job, target, tab.page, view, guard=flight.guard)
    if flight.change:
        return dict(state="permit", token=flight.token)
    flight.verified = True
    flight.event.set()
    return {"state": "verified"}


def dispatch(core, session, data):
    """POST local_form after the normal PC authentication and workspace checks."""
    with core.lock:
        actor = session.get("id")
        version = session.get("_version", 0)
        check(not core.offline and session.get("_space", "owner") == "owner"
              and actor and core.desktop_session(actor), _PC)
        project_spaces.require_current(core, session, "owner", version)
        now = time.monotonic()
        for owner, tab in list(core.local_forms.items()):
            if not tab.flight and (now >= tab.expires or not core.desktop_session(owner)):
                del core.local_forms[owner]
        tab = core.local_forms.get(actor)
        if data == {"op": "open"}:
            check(not tab or not tab.flight, "Stop the current practice task first.")
            tab = core.local_forms[actor] = Tab(version, secrets.token_hex(16), now + 45)
            return dict(claim=tab.claim, version=version)
        check(tab and tab.version == version and now < tab.expires, _OPEN)
        if data.get("op") == "register":
            check(tab.claim and data == {"op": "register", "claim": tab.claim}, _OPEN)
            tab.claim = ""
            tab.page = secrets.token_hex(16)
            tab.title = "Relay print draft " + secrets.token_hex(8)
            tab.expires = now + 600
            return dict(page=tab.page, title=tab.title)
        check(tab.page and data.get("page") == tab.page, _OPEN)
        flight = tab.flight
        if data.get("op") in ("stop", "close"):
            check(data.keys() == {"op", "page"}, _OPEN)
            if flight and not flight.event.is_set():
                if data["op"] == "stop" and core.running == flight.job["id"]:
                    core.cancel_task(flight.job["id"])
                flight.error = _FOCUS
                flight.event.set()
            del core.local_forms[actor]
            return {"state": "closed"}
        if data == {"op": "poll", "page": tab.page}:
            if not flight or flight.event.is_set() or not flight.token:
                return {"state": "idle"}
            check(not flight.change, _UNKNOWN)
            flight.guard()
            return dict(state="read", token=flight.token)
        check(flight and not flight.event.is_set(), _OPEN)
        try:
            return _step(core, actor, tab, flight, data)
        except Exception as exc:
            flight.error = str(exc) if isinstance(exc, ValueError) else _UNKNOWN
            flight.event.set()
            raise


def _target(choice, tab):
    # Never enumerate unrelated windows under a single-window permission.
    choices = windows.desktop_windows() if choice.entire else [choice.target]
    found = [window for window in choices if window and _title_matches(window.title, tab.title)]
    check(len(found) == 1, _OPEN)
    return found[0]


def execute(core, job, *, guard, commit, stage, log):
    """Run instead of the model for the exact practice command, under emergency_stop."""
    actor, jid = job["actor"], job["id"]
    with core.lock:
        guard()
        task = core.desktop.tasks.get(jid)
        tab = core.local_forms.get(actor)
        check(not core.offline and task and task.automatic is True and core.running == jid
              and core.desktop.grants.get((actor, job["topic"])) is task.choice
              and job["origin"] == job["mode"] == "desktop" and job["project"] == "owner"
              and form.parse(job["prompt"]) and core.job(jid)["prompt"] == job["prompt"], _PC)
        check(tab and tab.page and not tab.flight, _OPEN)
        _active(core, actor, tab)
    stage("Finding the registered practice window")
    guard()
    target = _target(task.choice, tab)
    with core.lock:
        guard()
        _active(core, actor, tab)
        check(not tab.flight, _OPEN)
        form.bind(core, job, target, tab.page)
        flight = tab.flight = Flight(job, target, guard, time.monotonic() + _TIMEOUT)

    def live():
        with core.lock:
            guard()
            _active(core, actor, tab)
            check(not flight.error, flight.error)
            check(time.monotonic() < flight.deadline, _UNKNOWN)

    def switch(send):
        def checked():
            live()
            return send()
        return commit(checked)

    try:
        stage("Returning to the practice window")
        check(windows.activate(target, live, switch) == target, _FOCUS)
        live()
        check(windows.current_target() == target, _FOCUS)
        log("Confirmed the registered practice window")
        stage("Filling and checking the three draft fields")
        with core.lock:
            live()
            flight.token = secrets.token_hex(16)
        while not flight.event.wait(.08):
            live()
        live()
        check(flight.verified, _UNKNOWN)
        return "Verified all three fields in the local print draft. Nothing was submitted."
    finally:
        with core.lock:
            tab.flight = None
