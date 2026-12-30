"""Keep bounded, session-scoped Ora routing receipts without chat content."""
from collections import OrderedDict, deque
from dataclasses import asdict, dataclass
from threading import Lock
from time import monotonic


@dataclass(frozen=True)
class Attempt:
    number: int
    outcome: str
    milliseconds: int
    prompt_tokens: int | None = None


class RoutingAudit:
    def __init__(self):
        self._sessions = OrderedDict()
        self._lock = Lock()

    def record(self, actor, attempts, tools, fallback):
        tools = list(tools)
        if not attempts or "self_routing_audit" in tools:
            return
        receipt = {
            "attempts": [asdict(attempt) for attempt in attempts],
            "tools": tools,
            "fallback": fallback,
            "reason": (f"Ora selected the validated tool plan on pass {attempts[-1].number}."
                       if tools and not fallback else
                       "Relay used the bounded fallback after checking Ora's routing result."
                       if fallback else "Ora selected regular chat."),
        }
        with self._lock:
            now = monotonic()
            rows = self._sessions.setdefault(actor, deque(maxlen=12))
            rows.append((now, receipt))
            self._sessions.move_to_end(actor)
            if len(self._sessions) > 8:
                self._sessions.popitem(last=False)

    def recent(self, actor):
        with self._lock:
            cutoff = monotonic() - 3600
            return [receipt for captured, receipt in reversed(self._sessions.get(actor, ()))
                    if captured >= cutoff]


def report(core, actor, action):
    if action not in ("status", "propose"):
        raise ValueError("Choose status or a review-only routing proposal.")
    rows = core.routing_audit.recent(actor["id"])
    result = {"recent_routes": rows, "scope": "Last 12 Ora routing decisions in this PC session, up to one hour."}
    if action == "propose":
        if not rows:
            raise ValueError("Run a Personal Auto request before proposing a routing improvement.")
        if not core.improvements:
            raise ValueError("Improve Relay is unavailable in this installation.")
        latest = rows[0]
        selection = ", ".join(latest["tools"]) or "none"
        observations = ", ".join(f"pass {item['number']} {item['outcome']}" for item in latest["attempts"])
        focus = (f"Review capability_registry.py after an Ora routing decision ({observations}, selected {selection}). "
                 "If justified, clarify the tool purpose, typed inputs or downstream contract. "
                 "Preserve the intent-based selector and avoid keyword routing.")
        core.improvements.queue_routing_review(actor, focus)
        result["review"] = "Queued in Personal → Memory → Improve Relay for manual review when idle."
    return result


class ShadowEval:
    """Run synthetic routing checks when Personal is available and the GPU is idle."""

    def __init__(self, core):
        from threading import Event

        self.core = core
        self.owner = None
        self.task = None
        self.queued = False
        self.state = "idle"
        self.message = ""
        self.next_check = 0
        self.stop = Event()

    def observe(self, session):
        with self.core.lock:
            self.owner = dict(id=session["id"], _version=session.get("_version", 0))

    def model_changed(self):
        with self.core.lock:
            self.next_check = 0
            self.core.wake.set()

    def _latest(self):
        import json

        return json.loads(self.core.pref("shadow.latest") or "null")

    def view(self):
        report = self._latest()
        return dict(state=self.state, message=self.message, automatic=self.core.pref("shadow.automatic") == "1",
                    report=report, canPropose=bool(report and self.core.improvements and
                    report["model"] == self.core.studio.primary_model and
                    any(row["outcome"] == "different" for row in report["cases"])))

    def dispatch(self, actor, data):
        from desk import check
        import project_spaces

        with self.core.lock:
            project_spaces.require_current(self.core, actor, "owner", actor.get("_version", 0))
            op = data.get("op")
            if op == "shadow_run":
                check(not self.task and not self.queued and not self.core.performance_lab.queued,
                      "A shadow replay or Lab benchmark is already queued or running.")
                self.observe(actor)
                self.queued = True
                self.state, self.message = "queued", "Waiting for the GPU to become idle."
                self.core.wake.set()
            elif op == "shadow_auto":
                check(type(data["enabled"]) is bool, "Choose whether to run idle shadow checks.")
                self.observe(actor)
                self.core.persist("shadow.automatic", "1" if data["enabled"] else "0")
                self.next_check = 0
                self.core.wake.set()
            elif op == "shadow_cancel":
                self.queued = False
                self.stop.set()
                self.state, self.message = "idle", "Shadow replay cancelled."
            elif op == "shadow_propose":
                check(self.view()["canPropose"], "Run a shadow replay with a changed selection first.")
                self.core.improvements.queue_shadow_review(actor, self._latest())
                self.message = "Routing diff queued for manual review."
            return self.view()

    def idle(self):
        from threading import Thread
        from time import time
        from model import Studio
        import project_spaces
        from source_improvements import _quiet

        core = self.core
        with core.lock:
            lab = core.performance_lab
            if (self.task or not (self.owner or lab.queued) or core.offline or not isinstance(core.studio, Studio)
                    or not core.pref("model") or not _quiet(core)):
                return
            if lab.queued:
                actor, kind, queued_at = lab.queued
                lab.queued = None
                self.stop.clear()
                self.task = Thread(target=self._run_lab, args=(actor,kind,queued_at), name="Relay performance lab", daemon=True)
                self.task.start()
                return
            if not self.owner:
                return
            automatic = core.pref("shadow.automatic") == "1"
            if not self.queued and (not automatic or monotonic() < self.next_check):
                return
            model = core.studio.primary_model
            prior = self._latest()
            if not self.queued and prior and prior["model"] == model and time() < prior["completed"] + 86400:
                self.next_check = monotonic() + 300
                return
            self.next_check = monotonic() + 300
            actor = dict(self.owner)
            try:
                project_spaces.require_current(core, actor, "owner", actor.get("_version", 0))
            except ValueError:
                self.owner = None
                self.queued = False
                self.state, self.message = "idle", "Open Personal again to run a shadow replay."
                return
            self.stop.clear()
            self.queued = False
            self.state, self.message = "running", "Replaying fixed prompts with the active model."
            self.task = Thread(target=self._run, args=(actor, model), name="Relay shadow eval", daemon=True)
            self.task.start()

    def _run_lab(self, actor, kind, queued_at):
        from source_improvements import _foreground

        try:
            self.core.performance_lab.run(actor,kind,queued_at,lambda: self.stop.is_set() or bool(_foreground(self.core)))
        finally:
            with self.core.lock:
                self.task = None

    def _run(self, actor, model):
        import json
        from time import time
        from uuid import uuid4
        from gpu_queue import Busy, Cancelled
        from model import Stopped
        import project_spaces
        from self_test_runner import replay_routes
        from source_improvements import _foreground

        core = self.core

        def cancelled():
            return self.stop.is_set() or core.stopping.is_set() or core.studio.primary_model != model or bool(_foreground(core))

        try:
            with core.gpu.reserve("shadow-" + uuid4().hex, "shadow replay", idle=True,
                                  blocking=False, cancelled=cancelled) as lease:
                result = replay_routes(core.studio, model, cancelled=lease.cancelled)
                if all(case["outcome"] == "unavailable" for case in result["cases"]):
                    raise ValueError("The active local model was unavailable for the replay.")
                if lease.cancelled():
                    raise Cancelled()
            with core.lock:
                if cancelled():
                    raise Cancelled()
                project_spaces.require_current(core, actor, "owner", actor.get("_version", 0))
                prior = self._latest()
                result["completed"] = time()
                if prior:
                    result["previous"] = {k: prior[k] for k in ("model", "passed", "total", "p95Milliseconds")}
                core.persist("shadow.latest", json.dumps(result))
                self.state, self.message = "complete", "Shadow results are ready."
                changed = [row["id"] for row in result["cases"] if row["outcome"] == "different"]
                previous = [row["id"] for row in prior["cases"] if row["outcome"] == "different"] if prior else []
                if changed and core.improvements and (not prior or prior["model"] != model or previous != changed):
                    try:
                        core.improvements.queue_shadow_review(actor, result)
                        self.message = "Shadow results are ready. A routing diff is queued for manual review."
                    except ValueError:
                        self.message = "Shadow results are ready. A queued source review is already in progress."
        except (Busy, Cancelled, Stopped):
            with core.lock:
                self.state, self.message = "idle", "Shadow replay yielded to other work or cancellation."
        except (OSError, ValueError, RuntimeError):
            with core.lock:
                self.state, self.message = "failed", "The active model could not complete the shadow replay."
        finally:
            with core.lock:
                self.task = None

    def close(self, timeout):
        self.stop.set()
        worker = self.task
        if worker:
            worker.join(min(timeout, 1))
