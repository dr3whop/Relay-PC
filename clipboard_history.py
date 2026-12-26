"""Bounded, process-local history for authorized text captures."""

from collections import deque
from dataclasses import dataclass
import re
from threading import Lock
from time import monotonic
from uuid import uuid4


MAX_TEXT = 4096
_LIMIT = 32
_TTL = 3600
_SENSITIVE = re.compile(
    r"(?im)BEGIN [A-Z ]*PRIVATE KEY|\b(?:password|passphrase|authorization|bearer|"
    r"api[_ -]?key|access[_ -]?token|secret|session[_ -]?id)\s*[:=]|"
    r"\b(?:sk-[a-z0-9_-]{16,}|gh[pousr]_[a-z0-9]{20,}|eyJ[a-z0-9_-]{15,}\.)")
_SIZE = re.compile(r"(?<![\w.\-])([0-9]+(?:\.[0-9]+)?)\s*[x×]\s*"
                   r"([0-9]+(?:\.[0-9]+)?)\s*[x×]\s*"
                   r"([0-9]+(?:\.[0-9]+)?)\s*(mm|cm|in)\b", re.I)


def classify(text):
    from log_doctor import parse_tracebacks
    from web_research import addresses

    if parse_tracebacks(text):
        return "traceback", text
    matches = list(_SIZE.finditer(text))
    if len(matches) == 1:
        x, y, z, unit = matches[0].groups()
        scale = {"mm": 1, "cm": 10, "in": 25.4}[unit.lower()]
        size = tuple(float(n) * scale for n in (x, y, z))
        if all(0 < n <= 1_000_000 for n in size):
            return "dimensions", size
    if "https://" in text:
        try:
            urls = addresses(text)
        except ValueError:
            pass
        else:
            if len(urls) == 1 and len(urls[0]) <= 1024:
                return "url", urls[0]
    return "text", None


@dataclass(frozen=True)
class Entry:
    id: str
    actor: str
    source: str
    text: str
    kind: str
    value: object
    expires: float
    job_id: str = ""

    def preview(self):
        return {"id": self.id, "source": self.source, "kind": self.kind, "preview": self.text[:200]}


class ClipboardHistory:
    def __init__(self):
        self._rows = deque(maxlen=_LIMIT)
        self._lock = Lock()

    def record(self, actor, source, text, *, structured=False, job_id=""):
        if not actor or not isinstance(text, str) or not text.strip() or _SENSITIVE.search(text):
            return None
        text = "".join(c for c in text if c.isprintable() or c in "\r\n\t").strip()[:MAX_TEXT]
        kind, value = classify(text)
        if not text or (structured and kind == "text"):
            return None
        with self._lock:
            for old in tuple(self._rows):
                if (old.actor, old.source, old.text, old.job_id) == (actor, source, text, job_id):
                    self._rows.remove(old)
            entry = Entry(uuid4().hex[:12], actor, source, text, kind, value, monotonic() + _TTL, job_id)
            self._rows.appendleft(entry)
            return entry

    def entries(self, actor):
        with self._lock:
            now = monotonic()
            while self._rows and self._rows[-1].expires <= now:
                self._rows.pop()
            return tuple(row for row in self._rows if row.actor == actor)

    def clear(self, actor):
        with self._lock:
            for row in tuple(self._rows):
                if row.actor == actor:
                    self._rows.remove(row)


def remember_desktop(task, source, text, *, structured=False):
    conversation = getattr(task, "conversation", None)
    if not conversation:
        return None
    core, job = conversation.core, conversation.job
    with core.lock:
        conversation.checkpoint()
        if job["origin"] == "desktop" and job["project"] == "owner" and not core.offline:
            return core.clipboard_history.record(job["actor"], source, text, structured=structured)
    return None
