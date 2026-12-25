"""Cooperative scheduling with synthetic workers only. No model or GPU is needed."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from unittest import TestCase, mock

from gpu_queue import Busy, Cancelled, GPUQueue


class GPUQueueTests(TestCase):
    def setUp(self):
        self.queue = GPUQueue()
        self.pool = self.enterContext(ThreadPoolExecutor(max_workers=8))
        self.addCleanup(self.queue.close)
        self.order = []

    def wait_for_slot(self, owner, kind, **kwargs):
        waiting = Event()
        stages = []

        def report(message):
            stages.append(message)
            waiting.set()

        def run():
            with self.queue.reserve(owner, kind, stage=report, timeout=5, **kwargs) as lease:
                self.order.append(lease.owner)
                return stages

        worker = self.pool.submit(run)
        self.assertTrue(waiting.wait(2))
        self.assertFalse(worker.done())
        return worker

    def test_all_model_and_render_paths_share_one_fifo(self):
        kinds = ["vision", "agent", "docx", "pptx", "desktop", "voice", "comfy"]
        with self.queue.reserve("private-job-id", "chat") as running:
            workers = [self.wait_for_slot(f"job-{i}", kind) for i, kind in enumerate(kinds)]
            status = self.queue.status()
            self.assertTrue(status["busy"])
            self.assertEqual(status["kind"], "chat")
            self.assertEqual(status["waiting"], len(kinds))
            self.assertNotIn("private-job-id", str(status))
            self.assertFalse(running.cancelled())
            self.assertEqual(self.order, [])
        for worker in workers:
            self.assertEqual(worker.result(3), ["Waiting for the GPU"])
        self.assertEqual(self.order, [f"job-{i}" for i in range(len(kinds))])
        self.assertFalse(self.queue.status()["busy"])
        self.assertEqual(self.queue.status()["waiting"], 0)

    def test_preflight_and_cleanup_hold_the_reservation_through_backend_failure(self):
        @contextmanager
        def preflight(lease, stage):
            if lease.kind == "music":
                self.assertEqual(self.queue.status()["kind"], "music")
                self.order.append("unload")
                try:
                    yield
                finally:
                    self.assertEqual(self.queue.status()["kind"], "music")
                    self.order.append("restore")
            else:
                yield

        self.queue = GPUQueue(preflight=preflight)
        self.addCleanup(self.queue.close)
        with self.assertRaisesRegex(ValueError, "render failed"):
            with self.queue.reserve("media", "music"):
                worker = self.wait_for_slot("chat", "chat")
                self.order.append("render")
                raise ValueError("render failed")
        worker.result(3)
        self.assertEqual(self.order, ["unload", "render", "restore", "chat"])

    def test_cancel_during_preflight_runs_cleanup_without_starting_backend(self):
        stop = Event()
        cleanup = mock.Mock()

        @contextmanager
        def preflight(lease, stage):
            stop.set()
            try:
                yield
            finally:
                cleanup()

        queue = GPUQueue(preflight=preflight)
        with self.assertRaises(Cancelled), queue.reserve("media", "comfy", cancelled=stop.is_set):
            self.fail("A cancelled render entered its backend.")
        cleanup.assert_called_once_with()
        self.assertFalse(queue.status()["busy"])

    def test_nonblocking_voice_declines_without_stealing_a_slot(self):
        report = mock.Mock()
        with self.queue.reserve("a", "agent") as running:
            for options in (dict(blocking=False), dict(timeout=0)):
                with self.assertRaises(Busy), self.queue.reserve("mic", "voice", stage=report, **options):
                    self.fail("Voice formatting must use the original transcript while busy.")
                self.assertFalse(running.cancelled())
                self.assertEqual(self.queue.status()["waiting"], 0)
        with self.queue.reserve("mic", "voice", blocking=False):
            self.assertEqual(self.queue.status()["kind"], "voice")
        report.assert_not_called()

    def test_cancelling_a_waiter_removes_only_that_request(self):
        stop = Event()
        with self.queue.reserve("render", "comfy") as lease:
            cancelled = self.wait_for_slot("next", "chat", cancelled=stop.is_set)
            last = self.wait_for_slot("last", "vision")
            stop.set()
            self.queue.wake()
            with self.assertRaises(Cancelled):
                cancelled.result(2)
            self.assertFalse(lease.cancelled())
            self.assertEqual(self.queue.status()["waiting"], 1)
            self.assertFalse(last.done())
        last.result(2)
        self.assertEqual(self.order, ["last"])

    def test_stop_does_not_release_running_backend_before_cleanup(self):
        stop = Event()
        with self.queue.reserve("render", "comfy", cancelled=stop.is_set) as current:
            stop.set()
            self.assertTrue(current.cancelled())
            waiter = self.wait_for_slot("next", "desktop")
            self.assertFalse(waiter.done())
            with self.assertRaises(Cancelled), self.queue.reserve("stopped", "voice", cancelled=stop.is_set):
                self.fail("Already stopped.")
        waiter.result(2)
        self.assertEqual(self.order, ["next"])

    def test_running_and_waiting_idle_work_yields_to_foreground(self):
        with self.queue.reserve("benchmark", "test", idle=True) as trial:
            second = self.wait_for_slot("later", "test", idle=True)
            self.assertFalse(trial.cancelled())
            with self.assertRaises(Busy), self.queue.reserve("declined", "voice", blocking=False):
                self.fail("Busy.")
            self.assertFalse(trial.cancelled())
            foreground = self.wait_for_slot("question", "chat")
            self.assertTrue(trial.cancelled())
            self.assertTrue(self.queue.status()["yielding"])
            self.assertFalse(foreground.done())
        foreground.result(2)
        second.result(2)
        self.assertEqual(self.order, ["question", "later"])

    def test_submitted_foreground_signals_idle_before_acquiring_gpu(self):
        with self.queue.reserve("improve", "source review", idle=True) as lease:
            self.queue.yield_idle()
            self.assertTrue(lease.cancelled())
            self.assertTrue(self.queue.status()["busy"])
        with self.queue.reserve("chat", "chat") as lease:
            self.queue.yield_idle()
            self.assertFalse(lease.cancelled())

    def test_pause_finishes_current_foreground_and_holds_both_queues_until_resume(self):
        self.assertIs(self.queue.status()["paused"], False)
        with self.queue.reserve("render", "comfy") as active:
            self.assertTrue(self.queue.set_paused(True)["paused"])
            trial = self.wait_for_slot("benchmark", "test", idle=True)
            chat = self.wait_for_slot("question", "chat")
            self.assertFalse(active.cancelled())
        self.queue.wake()
        self.assertTrue(self.queue.status()["paused"])
        self.assertFalse(self.queue.status()["busy"])
        self.assertEqual(self.queue.status()["waiting"], 2)
        self.assertFalse(GPUQueue().status()["paused"])
        self.assertFalse(self.queue.set_paused(False)["paused"])
        self.assertEqual(chat.result(2), ["GPU work is paused"])
        self.assertEqual(trial.result(2)[0], "GPU work is paused")
        self.assertEqual(self.order, ["question", "benchmark"])

    def test_pause_interrupts_idle_owner_without_stealing_its_slot_on_resume(self):
        with self.queue.reserve("benchmark", "test", idle=True) as active:
            self.queue.set_paused(True)
            self.assertTrue(active.cancelled())
            self.assertTrue(self.queue.status()["yielding"])
            self.queue.set_paused(False)
            self.assertTrue(active.cancelled())
            waiter = self.wait_for_slot("work", "chat")
            self.assertTrue(self.queue.status()["busy"])
        waiter.result(2)
        self.assertEqual(self.order, ["work"])

    def test_pause_without_active_owner_still_rejects_voice_and_honors_timeout(self):
        self.queue.set_paused(True)
        self.queue.set_paused(True)
        for options in (dict(blocking=False), dict(timeout=0)):
            with self.assertRaisesRegex(Busy, "paused"), self.queue.reserve("voice", "voice", **options):
                self.fail("The GPU is paused.")
        with self.assertRaisesRegex(Busy, "Timed out"), self.queue.reserve("a", "docx", timeout=.02):
            self.fail("The wait limit must still apply.")
        self.assertEqual(self.queue.status()["waiting"], 0)
        self.queue.set_paused(False)
        with self.queue.reserve("voice", "voice", blocking=False):
            self.assertFalse(self.queue.status()["paused"])

    def test_stop_and_close_cancel_paused_waiters(self):
        self.queue.set_paused(True)
        stop = Event()
        first = self.wait_for_slot("stopped", "agent", cancelled=stop.is_set)
        second = self.wait_for_slot("closed", "test", idle=True)
        stop.set()
        self.queue.wake()
        with self.assertRaises(Cancelled):
            first.result(2)
        self.assertEqual(self.queue.status()["waiting"], 1)
        self.queue.close()
        with self.assertRaises(Cancelled):
            second.result(2)
        with self.assertRaises(Cancelled):
            self.queue.set_paused(False)
        self.assertEqual(self.queue.status()["waiting"], 0)
        self.assertEqual(self.order, [])

    def test_waiting_status_tracks_pause_and_resume_before_the_current_owner_exits(self):
        updates, events = [], [Event() for _ in range(3)]

        def report(message):
            updates.append(message)
            events[len(updates) - 1].set()

        def wait():
            with self.queue.reserve("next", "vision", stage=report, timeout=5):
                return self.queue.status()["kind"]

        with self.queue.reserve("current", "chat"):
            worker = self.pool.submit(wait)
            self.assertTrue(events[0].wait(2))
            self.queue.set_paused(True)
            self.assertTrue(events[1].wait(2))
            self.queue.set_paused(False)
            self.assertTrue(events[2].wait(2))
            self.assertEqual(updates, ["Waiting for the GPU", "GPU work is paused", "Waiting for the GPU"])
        self.assertEqual(worker.result(2), "vision")

    def test_timeout_and_failure_release_only_their_own_slots(self):
        with self.assertRaisesRegex(RuntimeError, "render failed"):
            with self.queue.reserve("render", "comfy"):
                with self.assertRaisesRegex(Busy, "Timed out"), self.queue.reserve("a", "chat", timeout=.02):
                    self.fail("Should have timed out.")
                self.assertEqual(self.queue.status()["waiting"], 0)
                self.assertEqual(self.queue.status()["kind"], "comfy")
                raise RuntimeError("render failed")
        with self.queue.reserve("a", "chat", blocking=False):
            self.assertEqual(self.queue.status()["kind"], "chat")

    def test_duplicate_owner_is_rejected_for_running_and_waiting_work(self):
        with self.queue.reserve("a", "vision"):
            other = self.wait_for_slot("b", "agent")
            for owner in ("a", "b"):
                with self.assertRaises(Busy), self.queue.reserve(owner, "reasoning", timeout=1):
                    self.fail("Duplicate request.")
            self.assertEqual(self.queue.status()["waiting"], 1)
        other.result(2)
        self.assertEqual(self.order, ["b"])

    def test_stage_and_stop_callbacks_run_outside_queue_lock(self):
        def check_lock():
            self.assertTrue(self.pool.submit(self.queue.status).result(2)["busy"])
            return False

        def report(_):
            check_lock()
            raise RuntimeError("closed status panel")

        with self.queue.reserve("a", "chat"):
            with self.assertRaisesRegex(RuntimeError, "closed status panel"):
                with self.queue.reserve("b", "docx", cancelled=check_lock, stage=report):
                    self.fail("The status callback must stop this request.")
            self.assertEqual(self.queue.status()["waiting"], 0)
            self.assertEqual(self.queue.status()["kind"], "chat")

    def test_close_stops_waiters_and_flags_active_owner_without_overlap(self):
        with self.queue.reserve("a", "voice") as active:
            queued = self.wait_for_slot("b", "chat")
            self.queue.close()
            self.queue.close()
            self.assertTrue(active.cancelled())
            self.assertTrue(self.queue.status()["busy"])
            with self.assertRaises(Cancelled):
                queued.result(2)
        self.assertTrue(self.queue.status()["closed"])
        self.assertFalse(self.queue.status()["busy"])
        with self.assertRaises(Cancelled), self.queue.reserve("c", "agent"):
            self.fail("The queue is closed.")

    def test_invalid_parameters_do_not_reserve_a_slot(self):
        for paused in (None, 0, 1, "false", []):
            with self.assertRaises(ValueError):
                self.queue.set_paused(paused)
        self.assertIs(self.queue.status()["paused"], False)
        for timeout in (-1, float("inf"), float("nan")):
            with self.assertRaises(ValueError), self.queue.reserve("a", "chat", timeout=timeout):
                self.fail("Invalid wait time.")
        for owner, kind in (("", "chat"), ("owner", ""), (None, "agent")):
            with self.assertRaises(ValueError), self.queue.reserve(owner, kind):
                self.fail("Invalid request.")
        self.assertFalse(self.queue.status()["busy"])
        self.assertEqual(self.queue.status()["waiting"], 0)
