"""Detect bounded device transitions and validate one-time scene reviews."""
import math
import re
from time import monotonic

from desk import check


ACTIVE_PRINTS = {"RUNNING", "PREPARE", "PAUSE"}
DEFAULTS = dict(home_entity="", home_scene="", finish_scene="")
_ENTITIES = {"binary_sensor", "sensor", "light", "switch", "fan", "input_boolean"}
_TERMINAL = {
    "PAUSE": ("Print paused", "The Bambu P1S reported a paused print."),
    "FAILED": ("Print failed", "The Bambu P1S reported a failed print."),
    "FINISH": ("Print finished", "The Bambu P1S reported that the print finished."),
}


def _entity(value, domains):
    if not value:
        return True
    domain, _, _ = value.partition(".")
    return len(value) <= 128 and domain in domains and re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", value)


def validate(config):
    check(_entity(config["home_entity"], _ENTITIES)
          and all(_entity(config[key], {"scene"}) for key in ("home_scene", "finish_scene")),
          "Use a supported Home Assistant entity ID and optional scene IDs.")
    check((not config["home_scene"] or config["home_entity"])
          and (not config["finish_scene"] or config["printer"]),
          "Enable the corresponding device watch before adding a scene.")


def cooled(snapshot):
    return snapshot.get("print_state") == "FINISH" and all(
        type(value) in (float, int) and math.isfinite(value) and 5 <= value <= 50
        for value in (snapshot.get("nozzle_temp_c"), snapshot.get("bed_temp_c")))


def connection(core):
    from orchestrator import bridge_settings

    options = bridge_settings(core, "google_home_bridge")
    return options if options["home_assistant_url"] and options["home_assistant_token"] else None


def read_state(options, entity):
    from google_home_bridge import GoogleHomeBridge, GoogleHomeError

    if not options:
        return None
    try:
        value = GoogleHomeBridge(**options, timeout=3).get_state(entity).get("state")
    except (GoogleHomeError, OSError, ValueError):
        return None
    return value if type(value) is str and 0 < len(value) <= 200 and value not in {"unknown", "unavailable"} else None


class DeviceTransitions:
    def __init__(self):
        self.print_state = ""
        self.print_job = None
        self.cooldown = None
        self.home = None

    def observe_print(self, config, snapshot, options, printer, emit):
        state = str(snapshot.get("print_state") or "").upper()
        job = snapshot.get("job_id")
        now = monotonic()
        if state in _TERMINAL and state != self.print_state and self.print_state in ACTIVE_PRINTS:
            label, message = _TERMINAL[state]
            emit(label, message, message)
            if state == "FINISH" and job and job == self.print_job and config.get("finish_scene") and options and printer:
                self.cooldown = (job, config["finish_scene"], options, printer, now + 1800)
        self.print_state, self.print_job = state, job
        if not self.cooldown:
            return
        original, scene, bound, printer_bound, expires = self.cooldown
        if job != original or state != "FINISH" or now >= expires or options != bound or printer != printer_bound:
            self.cooldown = None
        elif cooled(snapshot):
            self.cooldown = None
            emit("Print cooled", "Nozzle and bed are at or below 50 °C after this print.",
                 "The finished print has cooled.", f"Run {scene}", ("print_scene", scene, job, printer_bound, bound))

    def observe_home(self, config, options, value, emit):
        entity = config["home_entity"]
        previous = self.home
        self.home = (entity, options, value) if value is not None else None
        if not previous or not self.home or previous[:2] != self.home[:2] or previous[2] == value:
            return
        scene = config["home_scene"]
        target = ("home_scene", scene, entity, value, options) if scene else ()
        emit("Home device changed", f"{entity} reported a new state.",
             "A watched home device reported a change.", f"Run {scene}" if scene else "", target)


def apply_scene(core, item, config):
    from orchestrator import bridge_action, bridge_settings

    kind, scene, *args, bound = item.target
    check(config[kind if kind == "home_scene" else "finish_scene"] == scene
          and bound and connection(core) == bound, "The scene or Home Assistant connection changed.")
    if kind == "home_scene":
        entity, expected = args
        check(config["home_entity"] == entity and read_state(bound, entity) == expected,
              "The watched device changed again or is unavailable.")
    else:
        job, printer = args
        check(config["printer"] and bridge_settings(core, "bambu_printer_bridge") == printer,
              "The print watch or printer connection changed.")
        snapshot = bridge_action(core, "bambu_printer_bridge", {"action": "status"}).get("telemetry", {})
        check(snapshot.get("job_id") == job and cooled(snapshot), "The original print no longer has a verified cooldown.")
    bridge_action(core, "google_home_bridge", {"action": "service", "service": "scene.turn_on",
                  "data": {"entity_id": scene}}, confirmed=True)
