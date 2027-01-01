"""Opt-in timing for local Chat, without request or response content."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import logging
from math import isfinite
from time import perf_counter_ns

LOG = logging.getLogger("relay.chat_timing")
_ACTIVE = ContextVar("relay_chat_timing", default=None)
_LIMIT = 16
_FINISH = frozenset(("stop", "length", "tool_calls", "function_call", "content_filter", "error", "reasoning_limit"))
_STATES = frozenset(("done", "failed", "review", "cancelled", "running", "queued"))
_USAGE = ("prompt_tokens", "completion_tokens", "total_tokens")


def elapsed(start):
    return round((perf_counter_ns() - start) / 1_000_000, 3)


def start(queue_seconds):
    return ChatTiming(queue_seconds) if LOG.isEnabledFor(logging.DEBUG) else None


def current():
    return _ACTIVE.get()


class CompletionTiming:
    def __init__(self, max_tokens):
        self.started = perf_counter_ns()
        self.row = dict(requested_max_tokens=max_tokens if type(max_tokens) is int and 0 <= max_tokens < 2**31 else None,
                        elapsed_ms=None, first_provider_delta_ms=None,
                        finish_reason=None, usage=None, outcome="raised")

    def delta(self):
        if self.row["first_provider_delta_ms"] is None:
            self.row["first_provider_delta_ms"] = elapsed(self.started)

    def usage(self, usage):
        if isinstance(usage, dict):
            clean = {key: usage[key] for key in _USAGE
                     if type(usage.get(key)) is int and 0 <= usage[key] < 2**31}
            if clean:
                self.row["usage"] = dict(self.row["usage"] or {}, **clean)

    def returned(self, reason):
        self.row["outcome"] = "returned"
        self.row["finish_reason"] = reason if type(reason) is str and reason in _FINISH else None


class ChatTiming:
    def __init__(self, queue_seconds):
        self.started = perf_counter_ns()
        self.model_started = None
        self.row = dict(queue_wait_ms=round(queue_seconds * 1000, 3)
                        if isfinite(queue_seconds) and queue_seconds >= 0 else None,
                        before_model_ms=None, grounding_ms=None, first_server_visible_ms=None,
                        completion_count=0, completions=[], final_state=None, elapsed_ms=None)

    @contextmanager
    def bind(self):
        self.model_started = perf_counter_ns()
        self.row["before_model_ms"] = elapsed(self.started)
        token = _ACTIVE.set(self)
        try:
            yield
        finally:
            _ACTIVE.reset(token)

    def grounded(self):
        if self.row["grounding_ms"] is None:
            self.row["grounding_ms"] = elapsed(self.model_started)

    def published(self):
        if self.row["first_server_visible_ms"] is None:
            self.row["first_server_visible_ms"] = elapsed(self.started)

    @contextmanager
    def completion(self, max_tokens):
        self.row["completion_count"] += 1
        if len(self.row["completions"]) >= _LIMIT:
            yield None
            return
        sample = CompletionTiming(max_tokens)
        self.row["completions"].append(sample.row)
        try:
            yield sample
        finally:
            sample.row["elapsed_ms"] = elapsed(sample.started)

    def finish(self, state):
        self.row["final_state"] = state if type(state) is str and state in _STATES else None
        self.row["elapsed_ms"] = elapsed(self.started)
        try:
            LOG.debug("chat timing %s", json.dumps(self.row, separators=(",", ":")))
        except Exception:
            pass
