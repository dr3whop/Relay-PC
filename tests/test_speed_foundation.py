import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from hot_workers import HotWorkerPool
from response_cache import TTLCache


class HotWorkerPoolTests(unittest.TestCase):
    def make_pool(self, **options):
        pool = HotWorkerPool(**options)
        self.addCleanup(pool.close)
        return pool

    def test_reuses_worker_and_evicts_by_name(self):
        pool = self.make_pool()
        factory = Mock(side_effect=object)
        cleanup = Mock()

        with pool.acquire("stt", factory, cleanup) as first:
            pass
        with pool.acquire("stt", factory) as second:
            self.assertIs(first, second)

        factory.assert_called_once_with()
        self.assertEqual(pool.stats(), {"hits": 1, "cold_starts": 1, "active_workers": 1})
        self.assertTrue(pool.evict("stt"))
        cleanup.assert_called_once_with(first)
        self.assertFalse(pool.evict("stt"))
        with pool.acquire("stt", factory) as third:
            self.assertIsNot(first, third)

    def test_reaper_unloads_only_after_last_lease_is_released(self):
        pool = self.make_pool(idle_timeout_sec=0.03)
        unloaded = threading.Event()
        with pool.acquire("tts", object, lambda worker: unloaded.set()):
            self.assertFalse(unloaded.wait(0.1))
            self.assertEqual(pool.stats()["active_workers"], 1)
        self.assertTrue(unloaded.wait(3), "idle worker was not reaped")
        self.assertEqual(pool.stats()["active_workers"], 0)

    def test_flush_releases_all_workers_and_allows_later_reuse(self):
        pool = self.make_pool()
        released = []
        with pool.acquire("stt", object, released.append) as stt:
            pass
        with pool.acquire("tts", object, released.append) as tts:
            with self.assertRaisesRegex(RuntimeError, "leased"):
                pool.evict("tts")
            with self.assertRaisesRegex(RuntimeError, "leased"):
                pool.evict_all()
            self.assertEqual(released, [])

        self.assertEqual(pool.evict_all(), 2)
        self.assertCountEqual(released, [stt, tts])
        self.assertEqual(pool.evict_all(), 0)
        self.assertEqual(pool.stats()["active_workers"], 0)
        with pool.acquire("stt", object) as new_stt:
            self.assertIsNot(new_stt, stt)

    def test_capacity_evicts_least_recently_released_idle_worker(self):
        pool = self.make_pool(max_warm_workers=2)
        cleanup = Mock()
        with pool.acquire("stt", object, cleanup):
            pass
        with pool.acquire("tts", object, cleanup) as tts:
            pass
        with pool.acquire("stt", object):
            pass

        with pool.acquire("embeddings", object):
            cleanup.assert_called_once_with(tts)
            with pool.acquire("stt", object):
                factory = Mock()
                with self.assertRaisesRegex(RuntimeError, "leased"):
                    with pool.acquire("other", factory):
                        self.fail("a busy worker slot was replaced")
                factory.assert_not_called()

    def test_concurrent_use_starts_worker_once(self):
        pool = self.make_pool()
        start = threading.Barrier(8, timeout=5)
        leased = threading.Barrier(8, timeout=5)
        factory = Mock(side_effect=object)
        cleanup = Mock()

        def use_worker():
            start.wait()
            with pool.acquire("embeddings", factory, cleanup) as worker:
                leased.wait()
                return worker

        with ThreadPoolExecutor(max_workers=8) as executor:
            workers = list(executor.map(lambda _: use_worker(), range(8)))

        self.assertTrue(all(worker is workers[0] for worker in workers))
        factory.assert_called_once_with()
        self.assertEqual(pool.stats(), {"hits": 7, "cold_starts": 1, "active_workers": 1})
        self.assertEqual(pool.evict_all(), 1)
        cleanup.assert_called_once_with(workers[0])

    def test_factory_and_cleanup_failures_allow_retry(self):
        pool = self.make_pool(max_warm_workers=1)
        worker = object()
        factory = Mock(side_effect=[ValueError("load failed"), worker])
        cleanup = Mock(side_effect=[ValueError("unload failed"), None])

        with self.assertRaisesRegex(ValueError, "load failed"):
            with pool.acquire("tts", factory, cleanup):
                self.fail("factory failed")
        self.assertEqual(pool.stats()["cold_starts"], 0)
        with pool.acquire("tts", factory, cleanup):
            pass
        with self.assertRaisesRegex(ValueError, "unload failed"):
            pool.evict_all()
        self.assertEqual(pool.stats()["active_workers"], 1)
        self.assertEqual(pool.evict_all(), 1)
        self.assertEqual(cleanup.call_count, 2)

        pool.close()
        with self.assertRaisesRegex(RuntimeError, "closed"):
            with pool.acquire("tts", factory):
                self.fail("pool was closed")


class TTLCacheTests(unittest.TestCase):
    def test_per_entry_expiration_and_metrics(self):
        with patch("response_cache.monotonic", return_value=100.0) as clock:
            cache = TTLCache(default_ttl_sec=10)
            cache.set("system", "status", None, ttl_sec=2)
            cache.set("library", "status", "ready")

            clock.return_value = 101.0
            self.assertIsNone(cache.get("system", "status", "missing"))
            clock.return_value = 102.0
            self.assertEqual(cache.get("system", "status", "missing"), "missing")
            self.assertEqual(cache.get("library", "status"), "ready")
            clock.return_value = 110.0
            self.assertEqual(cache.stats(), {"hits": 2, "misses": 1, "size": 0})

    def test_lru_prefers_to_remove_expired_entries(self):
        with patch("response_cache.monotonic", return_value=100.0) as clock:
            cache = TTLCache(max_entries=2)
            cache.set("system", "gpu", "ready")
            cache.set("system", "cpu", "ready", ttl_sec=1)
            self.assertEqual(cache.get("system", "cpu"), "ready")

            clock.return_value = 101.0
            cache.set("system", "disk", "ready")
            self.assertEqual(cache.get("system", "gpu"), "ready")
            cache.set("library", "index", "ready")
            self.assertIsNone(cache.get("system", "disk"))
            self.assertEqual(cache.stats()["size"], 2)

    def test_invalidation_is_scoped(self):
        cache = TTLCache()
        cache.set("system", "gpu", "a")
        cache.set("library", "gpu", "b")
        cache.set("library", "disk", "c")
        self.assertTrue(cache.invalidate("system", "gpu"))
        self.assertFalse(cache.invalidate("system", "gpu"))
        self.assertEqual(cache.get("library", "gpu"), "b")
        self.assertEqual(cache.invalidate_namespace("library"), 2)

        cache.set("system", "gpu", "d")
        cache.set("system", "gpu", "e", ttl_sec=0)
        self.assertIsNone(cache.get("system", "gpu"))
        cache.set("system", "disk", "f")
        cache.clear()
        self.assertEqual(cache.stats(), {"hits": 1, "misses": 1, "size": 0})

    def test_concurrent_updates_preserve_entries_and_metrics(self):
        cache = TTLCache(max_entries=8)
        start = threading.Barrier(8, timeout=5)

        def probe(worker_id):
            start.wait()
            for value in range(100):
                cache.set("probes", worker_id, value)
                self.assertEqual(cache.get("probes", worker_id), value)
                self.assertIsNone(cache.get("missing", worker_id))
                self.assertTrue(cache.invalidate("probes", worker_id))

        with ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(probe, range(8)))
        self.assertEqual(cache.stats(), {"hits": 800, "misses": 800, "size": 0})


if __name__ == "__main__":
    unittest.main()
