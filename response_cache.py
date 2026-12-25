"""A bounded, in-process cache for repeated read-only probes."""

from collections import OrderedDict
from collections.abc import Hashable
from math import isfinite
from threading import Lock
from time import monotonic
from typing import Generic, TypeVar


Value = TypeVar("Value")
Default = TypeVar("Default")


class TTLCache(Generic[Value]):
    """Store values by (namespace, key) with an absolute, monotonic TTL.

    Capacity is shared across namespaces. A hit updates LRU order while the
    expiry still runs from the last set(). Cached values are returned by
    reference, so callers should store immutable values or treat them as such.
    """

    def __init__(self, max_entries: int = 128, default_ttl_sec: float = 30):
        if not isinstance(max_entries, int) or max_entries < 1:
            raise ValueError("max_entries must be a positive integer")
        self._validate_ttl(default_ttl_sec)

        self._max_entries = max_entries
        self._default_ttl = default_ttl_sec
        self._entries: OrderedDict[tuple[str, Hashable], tuple[float, Value]] = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._lock = Lock()

    def get(
        self, namespace: str, key: Hashable, default: Default | None = None
    ) -> Value | Default | None:
        """Return a live value or the requested default and count the lookup."""
        entry_key = (namespace, key)
        with self._lock:
            entry = self._entries.get(entry_key)
            if entry is not None:
                expires_at, value = entry
                if expires_at > monotonic():
                    self._entries.move_to_end(entry_key)
                    self._hits += 1
                    return value
                del self._entries[entry_key]
            self._misses += 1
            return default

    def set(
        self, namespace: str, key: Hashable, value: Value, *, ttl_sec: float | None = None
    ) -> None:
        """Store or replace a value. A TTL of zero invalidates the entry."""
        ttl = self._default_ttl if ttl_sec is None else ttl_sec
        self._validate_ttl(ttl)
        entry_key = (namespace, key)
        with self._lock:
            if ttl == 0:
                self._entries.pop(entry_key, None)
                return
            now = monotonic()
            self._prune_expired(now)
            self._entries[entry_key] = (now + ttl, value)
            self._entries.move_to_end(entry_key)
            if len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

    def invalidate(self, namespace: str, key: Hashable) -> bool:
        """Remove a specific entry and report whether it was present."""
        with self._lock:
            return self._entries.pop((namespace, key), None) is not None

    def invalidate_namespace(self, namespace: str) -> int:
        """Remove every entry in a namespace and return the number removed."""
        with self._lock:
            keys = [entry_key for entry_key in self._entries if entry_key[0] == namespace]
            for entry_key in keys:
                del self._entries[entry_key]
            return len(keys)

    def clear(self) -> None:
        """Remove all entries while retaining lifetime hit and miss counters."""
        with self._lock:
            self._entries.clear()

    def stats(self) -> dict[str, int]:
        """Snapshot hit and miss counts together with the live entry count."""
        with self._lock:
            self._prune_expired(monotonic())
            return {"hits": self._hits, "misses": self._misses, "size": len(self._entries)}

    def _prune_expired(self, now: float) -> None:
        expired = [key for key, (expires_at, _) in self._entries.items() if expires_at <= now]
        for key in expired:
            del self._entries[key]

    @staticmethod
    def _validate_ttl(ttl_sec: float) -> None:
        if not isfinite(ttl_sec) or ttl_sec < 0:
            raise ValueError("TTL must be finite and nonnegative")
