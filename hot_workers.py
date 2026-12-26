"""Keep in-process resources warm between uses and unload them when idle."""

from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import logging
from math import isfinite
from threading import Event, Lock, Thread
from time import monotonic
from typing import Generic, TypeVar


Worker = TypeVar("Worker")
_LOG = logging.getLogger(__name__)


def worker_limit(ram_gib, logical_cores, configured):
    """Size concurrent helpers while reserving CPU and RAM for Relay and Windows."""
    return max(1, min(configured, logical_cores // 4, int(ram_gib // 8)))


@dataclass
class _WarmWorker(Generic[Worker]):
    resource: Worker
    cleanup: Callable[[Worker], None] | None
    last_used: float
    leases: int = 0


class HotWorkerPool(Generic[Worker]):
    """Own workers by name for the lifetime of the pool.

    Use a worker only inside its acquire() context. Leases protect its
    lifetime. The caller is responsible for serializing operations on a worker
    that cannot handle concurrent requests.

    Factory and cleanup callbacks run synchronously and are serialized across
    the pool. They must not call back into the pool. Supply a cleanup callback
    to explicitly release native resources such as GPU memory. If cleanup
    raises, the worker stays registered and cleanup can be retried. Callbacks
    must leave the resource usable on failure or tolerate repeated cleanup.
    """

    def __init__(self, idle_timeout_sec: float = 300, max_warm_workers: int = 3):
        if not isfinite(idle_timeout_sec) or idle_timeout_sec <= 0:
            raise ValueError("idle_timeout_sec must be finite and positive")
        if not isinstance(max_warm_workers, int) or max_warm_workers < 1:
            raise ValueError("max_warm_workers must be a positive integer")

        self._idle_timeout = idle_timeout_sec
        self._max_workers = max_warm_workers
        self._workers: OrderedDict[str, _WarmWorker[Worker]] = OrderedDict()
        self._hits = 0
        self._cold_starts = 0
        self._lock = Lock()
        self._closed = Event()
        self._reaper = Thread(target=self._reap_idle, name="hot-worker-reaper", daemon=True)
        self._reaper.start()

    @contextmanager
    def acquire(
        self,
        name: str,
        factory: Callable[[], Worker],
        cleanup: Callable[[Worker], None] | None = None,
    ) -> Iterator[Worker]:
        """Lease a named worker, loading it on demand.

        At capacity, unload the least recently released idle worker first.
        Raise RuntimeError if the pool is closed or all slots are leased.
        The factory and cleanup supplied on a warm hit are ignored.
        """
        with self._lock:
            if self._closed.is_set():
                raise RuntimeError("worker pool is closed")

            worker = self._workers.get(name)
            if worker is not None and self._is_expired(worker, monotonic()):
                self._unload(name)
                worker = None

            if worker is None:
                if len(self._workers) == self._max_workers:
                    idle_name = next(
                        (key for key, entry in self._workers.items() if not entry.leases),
                        None,
                    )
                    if idle_name is None:
                        raise RuntimeError("all worker slots are leased")
                    self._unload(idle_name)
                worker = _WarmWorker(factory(), cleanup, monotonic())
                self._workers[name] = worker
                self._cold_starts += 1
            else:
                self._hits += 1
            worker.leases += 1

        try:
            yield worker.resource
        finally:
            with self._lock:
                worker.leases -= 1
                if not worker.leases:
                    worker.last_used = monotonic()
                    self._workers.move_to_end(name)

    def evict(self, name: str) -> bool:
        """Unload a named idle worker, or return False if it is absent."""
        with self._lock:
            worker = self._workers.get(name)
            if worker is None:
                return False
            if worker.leases:
                raise RuntimeError(f"worker {name!r} is leased")
            self._unload(name)
            return True

    def evict_all(self) -> int:
        """Synchronously unload all workers, returning the count unloaded.

        If any workers are leased, raise before touching the pool. Callers
        handing off the GPU should keep new requests out of the pool until
        the GPU job finishes. A cleanup exception stops the flush and leaves
        the failed worker and remaining workers registered for a retry.
        """
        with self._lock:
            return self._flush()

    def stats(self) -> dict[str, int]:
        """Snapshot reuse, successful cold starts, and currently loaded workers."""
        with self._lock:
            return {
                "hits": self._hits,
                "cold_starts": self._cold_starts,
                "active_workers": len(self._workers),
            }

    def close(self) -> None:
        """Flush the pool and stop its reaper. Safe to call again on success."""
        with self._lock:
            self._flush()
            self._closed.set()
        self._reaper.join()

    def _flush(self) -> int:
        if any(worker.leases for worker in self._workers.values()):
            raise RuntimeError("cannot flush the worker pool while workers are leased")
        names = list(self._workers)
        for name in names:
            self._unload(name)
        return len(names)

    def _unload(self, name: str) -> None:
        worker = self._workers[name]
        if worker.cleanup is not None:
            worker.cleanup(worker.resource)
        del self._workers[name]

    def _is_expired(self, worker: _WarmWorker[Worker], now: float) -> bool:
        return not worker.leases and now - worker.last_used >= self._idle_timeout

    def _reap_idle(self) -> None:
        interval = min(1.0, max(0.01, self._idle_timeout / 2))
        while not self._closed.wait(interval):
            with self._lock:
                now = monotonic()
                for name, worker in list(self._workers.items()):
                    if self._is_expired(worker, now):
                        try:
                            self._unload(name)
                        except Exception:
                            _LOG.exception("Could not unload idle worker %r", name)
