"""Bounded local diagnostics for a native repository coding attempt."""
from contextlib import contextmanager
import json
import logging
from time import perf_counter_ns, time


_LOG = logging.getLogger("relay.repository_timing")
_FINISH = frozenset({"stop", "length", "tool_calls", "function_call", "content_filter",
                     "error", "reasoning_limit"})

def _elapsed_wall_ms(earlier, later):
    if (type(earlier) in (int, float) and type(later) in (int, float)
            and 0 <= earlier <= later < 10**12):
        return round((later - earlier) * 1000, 3)
    return None


class RepositoryTiming:
    def __init__(self, *, created=None, worker_started=None):
        self.enabled = False
        self.record = None
        with self._optional():
            self.enabled = _LOG.isEnabledFor(logging.DEBUG)
            if self.enabled:
                self.queue_ms = _elapsed_wall_ms(created, worker_started)
                self.dispatch_to_repository_ms = _elapsed_wall_ms(worker_started, time())

    @contextmanager
    def _optional(self):
        # Only diagnostic operations belong here. A job exception must never
        # pass through this guard.
        try:
            yield
        except Exception:
            self.enabled = False
            self.record = None

    def begin(self, attempt):
        if self.enabled:
            with self._optional():
                self.started = perf_counter_ns()
                self.record = {
                    "attempt": attempt, "retry": attempt > 1, "generation_ms": None,
                    "validation_ms": None, "checking_ms": None, "publication_ms": None,
                    "queue_ms": self.queue_ms, "dispatch_to_repository_ms": self.dispatch_to_repository_ms,
                    "finish_reason": None,
                    "format": None, "usage": None,
                }

    @contextmanager
    def phase(self, name):
        if self.record is None:
            yield
            return
        with self._optional():
            started = perf_counter_ns()
        try:
            yield
        finally:
            if self.record is not None:
                with self._optional():
                    self.record[name] = round((perf_counter_ns() - started) / 1_000_000, 3)

    def response(self, reason, usage):
        if self.record is not None:
            with self._optional():
                self.record["finish_reason"] = reason if type(reason) is str and reason in _FINISH else None
                self.record["usage"] = {name: value for name, value in usage.items()
                                        if name in ("prompt_tokens", "completion_tokens", "total_tokens")
                                        and type(value) is int and 0 <= value < 2**31} or None

    def format(self, accepted):
        if self.record is not None:
            with self._optional():
                self.record["format"] = "accepted" if accepted else "rejected"

    def finish(self, outcome):
        if self.record is None:
            return
        with self._optional():
            record, self.record = self.record, None
            record["wall_ms"] = round((perf_counter_ns() - self.started) / 1_000_000, 3)
            record["outcome"] = outcome
            _LOG.debug("repository attempt %s", json.dumps(record, separators=(",", ":")))
