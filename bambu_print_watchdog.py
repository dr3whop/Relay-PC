"""Turn read-only P1S snapshots into deduplicated print alerts."""

from threading import Lock
from time import time
from uuid import uuid4


_HEATERS = {"nozzle": 15, "bed": 10}
_AMS_RUNOUT = {0x07008011}
_AMS_FEED = {0x07008004, 0x07008005, 0x07008006, 0x07008007, 0x07008010}
_MESSAGES = {
    "ams_runout": "The P1S reported that its AMS filament ran out.",
    "ams_feed": "The P1S reported a filament feed failure. Check for a jam or stuck spool.",
    "paused_error": "The P1S paused and reported a print error.",
    "print_failed": "The P1S reported a failed print.",
}


class PrintWatchdog:
    def __init__(self):
        self._lock = Lock()
        self._clear()

    def _clear(self):
        self._job = None
        self._job_id = None
        self._targets = {}
        self._at_target = set()
        self._dips = {}
        self._alerts = {}
        self._state = ""
        self._checked = None

    def reset(self, state=""):
        with self._lock:
            self._clear()
            self._state = state

    def observe(self, snapshot, *, now=None):
        state = str(snapshot.get("print_state") or "").upper()
        if state not in {"IDLE", "RUNNING", "PAUSE", "PREPARE", "FINISH", "FAILED"}:
            state = "unknown"
        job = snapshot.get("job_name") if state in {"RUNNING", "PAUSE", "PREPARE"} else None
        code = snapshot.get("print_error") or 0
        ams_code = code & 0xFF00FFFF if 0x07000000 <= code < 0x07040000 else code
        at = time() if now is None else now
        with self._lock:
            if job != self._job:
                self._targets.clear()
                self._at_target.clear()
                self._dips.clear()
                self._alerts.clear()
                self._job = job
            findings = {}
            for heater, limit in _HEATERS.items():
                target = snapshot.get(f"{heater}_target_c")
                actual = snapshot.get(f"{heater}_temp_c")
                if self._targets.get(heater) != target or state != "RUNNING":
                    self._at_target.discard(heater)
                    self._dips.pop(heater, None)
                self._targets[heater] = target
                if state != "RUNNING" or actual is None or target is None or target <= 0:
                    self._dips.pop(heater, None)
                    continue
                if actual >= target - limit / 2:
                    self._at_target.add(heater)
                if heater in self._at_target and target - actual >= limit:
                    self._dips[heater] = self._dips.get(heater, 0) + 1
                    if self._dips[heater] >= 2:
                        findings[(f"{heater}_cold", 0)] = (
                            f"P1S {heater} stayed below target across two readings ({actual:g} °C; target {target:g} °C).")
                else:
                    self._dips.pop(heater, None)
            if state in {"RUNNING", "PAUSE", "PREPARE", "FAILED"}:
                if ams_code in _AMS_RUNOUT:
                    findings[("ams_runout", code)] = _MESSAGES["ams_runout"]
                elif ams_code in _AMS_FEED:
                    findings[("ams_feed", code)] = _MESSAGES["ams_feed"]
                elif state == "PAUSE" and code:
                    findings[("paused_error", code)] = _MESSAGES["paused_error"]
                elif state == "FAILED":
                    findings[("print_failed", code)] = _MESSAGES["print_failed"]
            self._alerts = {
                key: self._alerts.get(key) or dict(id=uuid4().hex, kind=key[0], code=key[1] or None,
                                                   message=message, detected_at=at)
                for key, message in findings.items()
            }
            self._state = state
            self._job_id = snapshot.get("job_id")
            self._checked = at

    def identity(self):
        with self._lock:
            return self._job_id, self._state, self._checked

    def view(self, *, paired=False):
        with self._lock:
            alerts = [dict(alert) for alert in self._alerts.values()]
            if paired:
                return {"alerts": [{"id": a["id"], "message": a["message"]} for a in alerts]}
            return {"state": self._state or "waiting", "checked_at": self._checked, "alerts": alerts}
