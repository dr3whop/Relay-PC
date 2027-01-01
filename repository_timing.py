"""Bounded local diagnostics for a native repository coding attempt."""
from contextlib import contextmanager
import json
import logging
from time import perf_counter_ns


_LOG = logging.getLogger("relay.repository_timing")
_FINISH = frozenset({"stop", "length", "tool_calls", "function_call", "content_filter",
                     "error", "reasoning_limit"})


class RepositoryTiming:
    def __init__(self):
        self.enabled = _LOG.isEnabledFor(logging.DEBUG)
        self.record = None

    def begin(self, attempt):
        if self.enabled:
            self.started = perf_counter_ns()
            self.record = {
                "attempt": attempt, "retry": attempt > 1, "generation_ms": None,
                "validation_ms": None, "checking_ms": None, "finish_reason": None,
                "format": None, "usage": None,
            }

    @contextmanager
    def phase(self, name):
        if self.record is None:
            yield
            return
        started = perf_counter_ns()
        try:
            yield
        finally:
            self.record[name] = round((perf_counter_ns() - started) / 1_000_000, 3)

    def response(self, reason, usage):
        if self.record is not None:
            self.record["finish_reason"] = reason if type(reason) is str and reason in _FINISH else None
            self.record["usage"] = {name: value for name, value in usage.items()
                                    if name in ("prompt_tokens", "completion_tokens", "total_tokens")
                                    and type(value) is int and 0 <= value < 2**31} or None

    def format(self, accepted):
        if self.record is not None:
            self.record["format"] = "accepted" if accepted else "rejected"

    def finish(self, outcome):
        if self.record is None:
            return
        record, self.record = self.record, None
        record["wall_ms"] = round((perf_counter_ns() - self.started) / 1_000_000, 3)
        record["outcome"] = outcome
        try:
            _LOG.debug("repository attempt %s", json.dumps(record, separators=(",", ":")))
        except Exception:
            # A diagnostic handler cannot change the result of a repository task.
            pass
