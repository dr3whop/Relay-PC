"""One cooperative reservation for Relay's model loads, inference and renders.

The caller holds the reservation through backend completion. Cancelling a
waiter never releases the running owner's slot. This coordinates one Relay
process and cannot detect other programs using the same GPU.
"""
from collections import deque
from contextlib import contextmanager, nullcontext
import ctypes
from dataclasses import dataclass, field
from math import isfinite
import os
import subprocess
from threading import Condition, Event
from time import monotonic
from typing import Callable
from weakref import WeakSet


def model_load_headroom(gpu_mib, host_mib):
    """Check physical memory just before an optional LM Studio model load."""
    if os.name != "nt" or not all(isfinite(value) and value >= 0 for value in (gpu_mib, host_mib)):
        return False
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total,memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, check=True, timeout=2,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        # LM Studio chooses the device for this load. Require one unambiguous GPU.
        total, free = map(int, result.stdout.strip().split(","))
        # MEMORYSTATUSEX has two DWORD fields followed by seven DWORDLONG fields.
        status = (ctypes.c_ulonglong * 8)()
        status[0] = ctypes.sizeof(status)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return False
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    available = min(total, 16 * 1024) - (total - free)
    return (0 < free <= total and gpu_mib + 2048 <= available
            and host_mib + 2048 <= status[2] // (1024 * 1024))


# Dictation is shared by the process, including callers without a Relay core.
# Use the queue condition so queued work has priority over a new recording.
_changed = Condition()
_jobs = 0
_dictation_since = None
_paused_queues = WeakSet()


@contextmanager
def dictation_gpu():
    """Try the GPU without waiting or running model and media preflight."""
    global _dictation_since
    with _changed:
        acquired = not (_jobs or _paused_queues or _dictation_since is not None)
        if acquired:
            _dictation_since = monotonic()
    try:
        yield acquired
    finally:
        if acquired:
            with _changed:
                _dictation_since = None
                _changed.notify_all()


class Busy(ValueError):
    """Immediate acquisition declined or the wait limit expired."""


class Cancelled(Exception):
    """Stop was requested before work began."""


@dataclass(frozen=True, eq=False)
class Lease:
    owner: str
    kind: str
    idle: bool
    _cancelled: Callable[[], bool] = field(repr=False)
    _stop: Event = field(default_factory=Event, repr=False)

    def cancelled(self):
        """Check between stages, while streaming and before any effect."""
        return self._stop.is_set() or self._cancelled()


class GPUQueue:
    def __init__(self, *, preflight=None):
        self._changed = _changed
        self._foreground = deque()
        self._idle = deque()
        self._active = None
        self._since = 0.0
        self._paused = False
        self._closed = False
        self._preflight = preflight

    def status(self):
        """Aggregate local progress only. Never expose job or session identifiers."""
        with self._changed:
            active = self._active
            dictating = _dictation_since is not None
            since = _dictation_since if dictating else self._since
            kind = "dictation" if dictating else active.kind if active else None
            return dict(busy=dictating or active is not None, paused=self._paused, kind=kind,
                        idle=bool(active and active.idle),
                        yielding=bool(active and active.idle and active._stop.is_set()),
                        waiting=len(self._foreground) + len(self._idle),
                        elapsed=int(monotonic() - since) if dictating or active else 0, closed=self._closed)

    def set_paused(self, paused):
        """Hold new work until resumed. Only active idle trials should yield."""
        if type(paused) is not bool:
            raise ValueError("Choose whether to pause GPU work.")
        with self._changed:
            if self._closed:
                raise Cancelled()
            self._paused = paused
            if paused:
                _paused_queues.add(self)
            else:
                _paused_queues.discard(self)
            if paused and self._active and self._active.idle:
                self._active._stop.set()
            self._changed.notify_all()
            return self.status()

    def yield_idle(self):
        """Signal background work as soon as a foreground job is accepted."""
        with self._changed:
            if self._active and self._active.idle:
                self._active._stop.set()
            for lease in self._idle:
                lease._stop.set()
            self._changed.notify_all()

    def wake(self):
        """Promptly recheck external Stop flags without waiting for the next poll."""
        with self._changed:
            self._changed.notify_all()

    def close(self):
        with self._changed:
            self._closed = True
            _paused_queues.discard(self)
            if self._active:
                self._active._stop.set()
            self._changed.notify_all()

    @contextmanager
    def reserve(self, owner, kind, *, cancelled=lambda: False, stage=None, timeout=None,
                blocking=True, idle=False):
        """FIFO within each priority. Idle owners must poll lease.cancelled() to yield.

        timeout bounds the wait only. Keep the context in the actual working
        thread even if its HTTP caller times out or disconnects.
        """
        global _jobs
        if not isinstance(owner, str) or not owner or not isinstance(kind, str) or not kind:
            raise ValueError("Specify a GPU request ID and task kind.")
        if timeout is not None and (not isfinite(timeout) or timeout < 0):
            raise ValueError("Specify a finite nonnegative wait time.")
        deadline = monotonic() + timeout if timeout else None
        lease = Lease(owner, kind, idle, cancelled)
        lane = self._idle if idle else self._foreground
        if lease.cancelled():
            raise Cancelled()
        with self._changed:
            if self._closed:
                raise Cancelled()
            active = self._active
            if (active and active.owner == owner) or any(
                    item.owner == owner for line in (self._foreground, self._idle) for item in line):
                raise Busy("This task already has a GPU reservation or is waiting for one.")
            lane.append(lease)
            _jobs += 1
            if not idle and blocking and timeout != 0 and active and active.idle:
                active._stop.set()
                self._changed.notify_all()
        try:
            last_stage = None
            while True:
                # Callbacks may acquire Relay's job lock. Never call them under the condition.
                if lease.cancelled():
                    raise Cancelled()
                with self._changed:
                    if self._closed:
                        raise Cancelled()
                    remaining = deadline - monotonic() if deadline is not None else None
                    if remaining is not None and remaining <= 0:
                        raise Busy("Timed out waiting for the GPU.")
                    if (not self._paused and _dictation_since is None and self._active is None
                            and (self._foreground or self._idle)[0] is lease):
                        lane.popleft()
                        self._active = lease
                        self._since = monotonic()
                        break
                    if not blocking or timeout == 0:
                        raise Busy("GPU work is paused." if self._paused else "The GPU is in use.")
                    message = "GPU work is paused" if self._paused else "Waiting for the GPU"
                    if stage is None or last_stage == message:
                        self._changed.wait(.1 if remaining is None else min(.1, remaining))
                        continue
                stage(message)
                last_stage = message
            if lease.cancelled():
                raise Cancelled()
            guard = self._preflight(lease, stage) if self._preflight else nullcontext()
            with guard:
                if lease.cancelled():
                    raise Cancelled()
                yield lease
        finally:
            with self._changed:
                if self._active is lease:
                    self._active = None
                else:
                    lane.remove(lease)
                _jobs -= 1
                self._changed.notify_all()
