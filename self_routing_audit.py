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
