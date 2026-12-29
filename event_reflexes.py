"""Bounded Personal event observations and expiring, explicitly approved actions."""

from dataclasses import dataclass
import json
from pathlib import Path
import re
import stat
from time import monotonic
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from desk import check
import project_spaces
import projects
import reflex_engine


from system_watchdog import REFLEX_SERVICES, local_service_status


EXTENSIONS = {".3mf", ".stl", ".xlsx", ".pdf"}
_ORIGINAL = dict(folder="", organize=False, service="", announce=False, printer=False, pause=False)
DEFAULTS = _ORIGINAL | reflex_engine.DEFAULTS


@dataclass
class Notice:
    key: str
    label: str
    message: str
    paired: str
    expires: float
    action: str = ""
    target: tuple = ()


class Reflexes:
    def __init__(self):
        self.notices = []
        self.generation = 0
        self.folder_snapshot = None
        self.new_files = set()
        self.service_status = None
        self.print_alerts = set()
        self.devices = reflex_engine.DeviceTransitions()

    def reset(self):
        generation = self.generation
        self.__init__()
        self.generation = generation + 1

    def recent(self):
        now = monotonic()
        return [item for item in self.notices if item.expires > now]

    def view(self, paired=False):
        return [dict(id=item.key, label=item.label, message=item.paired if paired else item.message,
                     action="" if paired else item.action)
                for item in self.recent()[:8]]

    def emit(self, label, message, paired, action="", target=()):
        self.notices = [Notice(uuid4().hex, label, message, paired, monotonic() + (300 if action else 3600),
                               action, target), *self.recent()[:23]]

    def observe_folder(self, config, latest, checked):
        if self.folder_snapshot is None:
            self.folder_snapshot = latest
            return
        self.new_files.intersection_update(latest)
        self.new_files.update(latest.keys() - self.folder_snapshot.keys())
        for name in checked:
            if name not in self.new_files or checked[name] is None:
                continue
            check_result = checked[name]
            action = "Move to Reviewed" if config["organize"] and check_result[0] else ""
            target = (config["folder"], name, latest[name]) if action else ()
            self.emit("New file", f"{name}. {check_result[1]}",
                      f"A {Path(name).suffix.upper()[1:]} file arrived on the PC. {check_result[1]}",
                      action, target)
            self.new_files.remove(name)
        self.folder_snapshot = latest

    def observe_service(self, config, result):
        current = (result["ok"], result["status"])
        previous = self.service_status
        self.service_status = current
        if previous is None or previous == current:
            return
        label = REFLEX_SERVICES[config["service"]][0]
        detail = f"HTTP {current[1]}" if current[1] is not None else "No HTTP response"
        action = "Announce outage" if config["announce"] and previous[0] and not current[0] else ""
        self.emit("Local service changed", f"{label}: {detail}.", f"{label}: {detail}.",
                  action, (config["service"],) if action else ())

    def observe_print(self, config, snapshot, alerts, *, options=None, printer=None):
        if not config["printer"]:
            return
        state = str(snapshot.get("print_state") or "").upper()
        self.devices.observe_print(config, snapshot, options, printer, self.emit)
        for alert in alerts:
            if alert["id"] in self.print_alerts:
                continue
            job = snapshot.get("job_id")
            pause = config["pause"] and state == "RUNNING" and bool(job)
            label = "Filament runout" if alert.get("kind") == "ams_runout" else "Printer alert"
            self.emit(label, alert["message"], alert["message"], "Pause this print" if pause else "",
                      (job, alert["id"]) if pause else ())
        self.print_alerts = {alert["id"] for alert in alerts}


def settings(core):
    return DEFAULTS | json.loads(core.pref("event_reflexes") or "{}")


def _folder(value):
    from file_organizer import _organization_root
    check(isinstance(value, str) and 0 < len(value) <= 1024 and Path(value).is_absolute()
          and not value.startswith(("\\\\", "//")) and ".." not in Path(value).parts
          and not re.search(r"[\x00-\x1f\x7f]", value), "Enter an absolute local folder path.")
    return _organization_root(value)


def _scan_folder(folder, previous, candidates):
    from file_organizer import _file_identity, _is_hidden, _is_link
    root = _folder(folder)
    latest = {}
    for index, entry in enumerate(root.iterdir()):
        if index >= 512:
            raise ValueError("Use a watched folder with fewer than 512 entries.")
        if entry.suffix.lower() not in EXTENSIONS:
            continue
        try:
            info = entry.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISREG(info.st_mode) and not _is_hidden(entry, info) and not _is_link(info):
            latest[entry.name] = _file_identity(info)
    checked = {}
    if previous is not None:
        for name in sorted(candidates.intersection(latest))[:4]:
            if latest[name] == previous.get(name):
                checked[name] = _preflight(root / name, latest[name])
    return latest, checked


def _preflight(path, identity):
    from file_organizer import _file_identity
    import os

    if identity[2] > 8 * 1024 * 1024:
        return False, "File exceeds the automatic 8 MB header-check limit."
    ext = path.suffix.lower()
    package_match = False
    try:
        with path.open("rb") as stream:
            observed = os.fstat(stream.fileno())
            if _file_identity(observed) != identity:
                return None
            sample = stream.read(512)
            if ext in {".3mf", ".xlsx"} and sample.startswith(b"PK\x03\x04"):
                with ZipFile(stream) as archive:
                    entries = archive.infolist()
                    names = {entry.filename.lower() for entry in entries}
                    if len(entries) <= 1800 and not any(entry.flag_bits & 1 for entry in entries):
                        package_match = ("xl/workbook.xml" in names if ext == ".xlsx" else
                                         any(name.startswith("3d/") and name.endswith(".model") for name in names))
            if _file_identity(os.fstat(stream.fileno())) != identity:
                return None
    except BadZipFile:
        return False, "The archive could not be opened for a limited file check."
    except OSError:
        return None
    if ext == ".pdf":
        verified = sample.startswith(b"%PDF-")
    elif ext in {".3mf", ".xlsx"}:
        verified = package_match
    else:
        binary_size = 84 + 50 * int.from_bytes(sample[80:84], "little")
        verified = (observed.st_size >= 84 and observed.st_size == binary_size) or sample.lstrip().startswith(b"solid ")
    return verified, ("The limited format check passed. Full file validation is still available."
                      if verified else "The limited format check could not verify this file.")


def poll(core):
    with core.lock:
        if core.stopping.is_set():
            return
        config = settings(core)
        generation = core.reflexes.generation
        previous = core.reflexes.folder_snapshot
        candidates = set(core.reflexes.new_files)
    if config["folder"]:
        try:
            latest, checked = _scan_folder(config["folder"], previous, candidates)
        except (OSError, ValueError):
            latest, checked = None, {}
        with core.lock:
            if not core.stopping.is_set() and core.reflexes.generation == generation and latest is not None:
                core.reflexes.observe_folder(config, latest, checked)
    if config["service"] and not core.stopping.is_set():
        result = local_service_status(config["service"])
        with core.lock:
            if not core.stopping.is_set() and core.reflexes.generation == generation:
                core.reflexes.observe_service(config, result)
    if config["home_entity"]:
        with core.lock:
            if core.stopping.is_set() or core.reflexes.generation != generation:
                return
            options = reflex_engine.connection(core)
        value = reflex_engine.read_state(options, config["home_entity"])
        with core.lock:
            if (not core.stopping.is_set() and core.reflexes.generation == generation
                    and reflex_engine.connection(core) == options):
                core.reflexes.devices.observe_home(config, options, value, core.reflexes.emit)


def _apply(core, item, config):
    from orchestrator import bridge_action

    if item.target and item.target[0] in ("home_scene", "print_scene") and item.action.startswith("Run scene."):
        reflex_engine.apply_scene(core, item, config)
    elif item.action == "Move to Reviewed":
        from file_organizer import _check_category, _move_file
        folder, file, identity = item.target
        check(config["folder"] == folder and config["organize"], "That folder reflex changed.")
        root = _folder(folder)
        destination = root / "Reviewed"
        check(destination.is_dir(), "Create a Reviewed subfolder before approving the move.")
        _check_category(destination)
        _move_file(root / file, destination / file, identity)
    elif item.action == "Pause this print":
        job, alert = item.target
        check(config["printer"] and config["pause"] and any(
            row["id"] == alert for row in core.print_watchdog.view()["alerts"]), "That printer alert changed.")
        result = bridge_action(core, "bambu_printer_bridge", {"action": "status"}).get("telemetry", {})
        check(result.get("print_state") == "RUNNING" and result.get("job_id") == job,
              "The original print is no longer running.")
        bridge_action(core, "bambu_printer_bridge", {"action": "pause"}, confirmed=True)
    elif item.action == "Announce outage":
        (service,) = item.target
        check(config["announce"] and config["service"] == service, "That service reflex changed.")
        label = REFLEX_SERVICES[service][0]
        check(not local_service_status(service)["ok"], "The local service is responding again.")
        bridge_action(core, "google_home_bridge",
                      {"action": "assistant", "command": f"Broadcast Relay noticed that {label} is unavailable."},
                      confirmed=True)
    else:
        raise ValueError("This notification has no action.")


def dispatch(core, session, pc, project, data):
    check(pc and session and project == projects.OWNER and not core.offline
          and core.desktop_session(session["id"]), "Manage event reflexes in Personal on the PC.")
    with core.lock:
        project_spaces.require_current(core, session, project, session.get("_version", 0))
        check(not core.stopping.is_set(), "Relay is stopping.")
        op = data.get("op")
        if op == "settings" and data.keys() == {"op"}:
            return settings(core)
        if op == "save" and data.keys() == {"op", "settings"}:
            changes = data["settings"]
            check(type(changes) is dict and _ORIGINAL.keys() <= changes.keys() <= DEFAULTS.keys()
                  and all(type(value) is type(DEFAULTS[key]) for key, value in changes.items()),
                  "Check the event reflex settings.")
            previous = settings(core)
            config = previous | changes
            reflex_engine.validate(config)
            if config["folder"]:
                _folder(config["folder"])
            check(not config["service"] or config["service"] in REFLEX_SERVICES, "Choose a local service.")
            check((not config["organize"] or config["folder"]) and (not config["pause"] or config["printer"])
                  and (not config["announce"] or config["service"]), "Enable the corresponding watch first.")
            if config != previous:
                core.persist("event_reflexes", json.dumps(config))
                core.reflexes.reset()
            return config
        check(op in {"approve", "dismiss"} and data.keys() == {"op", "id"}, "Choose a reflex notification.")
        item = next((item for item in core.reflexes.recent() if item.key == data["id"]), None)
        check(item is not None, "The reflex expired or already changed.")
        if op == "approve":
            check(item.action, "This notification has no action.")
            # Consume before executing. A browser retry cannot repeat a device or file action.
            core.reflexes.notices.remove(item)
            _apply(core, item, settings(core))
        else:
            core.reflexes.notices.remove(item)
        return {"done": True}


def chat_status(core, job, arguments):
    with core.lock:
        rows = core.reflexes.view()
    if not rows:
        return "No recent event reflex notifications. Configure watches in Settings → Advanced → GPU & System.", None
    return "## Event reflexes\n\n" + "\n".join(
        f"- {row['label']} · {row['message']}" + (f" Review on this PC to approve {row['action'].lower()}." if row["action"] else "")
        for row in rows), None
