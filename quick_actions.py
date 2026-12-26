"""Fast status checks and short-lived desktop reviews for the quick-action deck."""
from dataclasses import dataclass
from time import monotonic, time
from uuid import uuid4

from desk import check
from desktop_sequences import workspace_preset_name
import project_spaces
import projects


_LABELS = {"macro": "Run macro", "layout": "Restore workspace layout",
           "audio": "Switch playback", "announce": "Google Home announcement"}
_BRIDGES = {"bluetooth": "bluetooth_audio_switcher", "home": "google_home_bridge", "printer": "bambu_printer_bridge"}
_TIMEOUT = 300


@dataclass
class Review:
    actor: str
    version: int | None
    kind: str
    value: str
    expires: float
    state: str = "pending"


def _current(core, session, pc, project):
    check(session and not core.offline, "Use an online PC or paired Relay session.")
    if pc:
        check(project == projects.OWNER and core.desktop_session(session["id"]), "Open Personal on this PC.")
        project_spaces.require_current(core, session, project, session.get("_version", 0))
    else:
        check(project == projects.workspace(False, session), "Use the paired session for this request.")
        check(core.one("SELECT id FROM sessions WHERE id=? AND scope!='desktop' AND expires>?",
                       session["id"], time()), "Pair this browser again.")


def _show(identifier, item):
    return {"id": identifier, "label": _LABELS[item.kind], "value": item.value, "state": item.state}


def _status(core, tile, pc):
    from orchestrator import bridge_action

    result = bridge_action(core, _BRIDGES[tile], {"action": "status"})
    if tile == "bluetooth":
        endpoints = result.get("endpoints", [])
        count = len(result.get("bluetooth", []))
        status = {"label": "Bluetooth audio", "message": f"{count} paired Bluetooth device(s)."}
        if pc:
            status["choices"] = [ep["name"] for ep in endpoints if ep.get("state") == "active"
                                  and ep.get("direction") == "playback" and isinstance(ep.get("name"), str)][:12]
        return status
    if tile == "home":
        count = len(result.get("entities", []))
        if result.get("home_assistant_configured"):
            message = f"Home Assistant returned {count} entity state(s)."
        elif result.get("assistant_relay_configured"):
            message = "Assistant Relay is configured."
        else:
            message = "Set up Google Home in PC Connections."
        return {"label": "Google Home", "message": message}
    state = result.get("telemetry", {}).get("print_state") or "unknown"
    if state not in {"IDLE", "RUNNING", "PAUSE", "PREPARE", "FINISH", "FAILED"}:
        state = "unknown"
    return {"label": "Bambu P1S", "message": f"Printer state: {state.lower()}."
            if result.get("configured") else "Set up the P1S in PC Connections."}


def pending(core):
    return sum(item.expires > monotonic() and item.state == "pending" for item in core.quick_reviews.values())


def dispatch(core, session, pc, project, data):
    from orchestrator import bridge_action

    op = data.get("op")
    if op == "status":
        tile = data.get("tile")
        check(data.keys() == {"op", "tile"} and isinstance(tile, str) and tile in _BRIDGES,
              "Select a status tile.")
        with core.lock:
            _current(core, session, pc, project)
        status = _status(core, tile, pc)
        with core.lock:
            _current(core, session, pc, project)
        return status

    with core.lock:
        _current(core, session, pc, project)
        actor = session["id"]
        reviews = core.quick_reviews
        now = monotonic()
        for key, item in tuple(reviews.items()):
            if item.expires <= now:
                del reviews[key]
        if op == "list":
            check(data.keys() == {"op"}, "Open Quick actions again.")
            return {"reviews": [_show(k, item) for k, item in reviews.items()
                                if (pc and item.state == "pending") or item.actor == actor]}
        if op == "request":
            kind, value = data.get("kind"), data.get("value")
            check(data.keys() == {"op", "kind", "value"} and isinstance(kind, str) and kind in _LABELS
                  and isinstance(value, str) and value.isprintable() and 0 < len(value.strip()) <= 180,
                  "Provide a saved name, playback device or announcement.")
            value = value.strip()
            if kind in {"macro", "layout"}:
                value = workspace_preset_name(value)
            same = next((k for k, item in reviews.items() if item.actor == actor and item.kind == kind
                         and item.value == value and item.state == "pending"), None)
            if same:
                return _show(same, reviews[same])
            check(len(reviews) < 24 and sum(item.actor == actor and item.state == "pending"
                                           for item in reviews.values()) < 4,
                  "Wait for an existing quick-action review.")
            key = uuid4().hex
            item = reviews[key] = Review(actor, session.get("_version", 0) if pc else None,
                                         kind, value, now + _TIMEOUT)
            return _show(key, item)
        check(pc and op in {"confirm","discard"} and data.keys() == {"op","id"},
              "Review changes on the PC in Personal.")
        key = data.get("id")
        item = reviews.get(key) if isinstance(key, str) else None
        check(item and item.state == "pending", "This quick-action request expired or changed.")
        check(core.one("SELECT id FROM sessions WHERE id=? AND expires>?", item.actor, time()),
              "The requesting Relay session ended.")
        if item.version is not None:
            check(item.actor == actor and session.get("_version", 0) == item.version,
                  "Review the request in its original PC session.")
        if op == "discard":
            item.state = "declined"
            return _show(key, item)
        if item.kind == "macro":
            from desktop_learning import quick_macro_prompt

            prompt = quick_macro_prompt(core, item.value)
            item.state = "opened"
            return _show(key, item) | {"desktop_prompt": prompt}
        if item.kind == "layout":
            from desktop_navigation import quick_layout_prompt

            prompt = quick_layout_prompt(item.value)
            item.state = "opened"
            return _show(key, item) | {"desktop_prompt": prompt}
        item.state = "applying"
        if item.kind == "audio":
            bridge = "bluetooth_audio_switcher"
            arguments = {"action": "switch", "device": item.value, "direction": "playback"}
        else:
            bridge = "google_home_bridge"
            arguments = {"action": "assistant", "command": "Broadcast " + item.value}
        try:
            bridge_action(core, bridge, arguments, confirmed=True)
        except (OSError, ValueError, RuntimeError):
            item.state = "failed"
            raise
        item.state = "done"
        return _show(key, item)
