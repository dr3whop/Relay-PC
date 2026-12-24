"""Mock the Win32 message queue. No real input or global shortcut is needed."""
from contextlib import contextmanager
import ctypes
import struct
import threading
from unittest import TestCase, mock

import desktop_stop as stop


class ShortcutTests(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(stop.sys, "platform", "win32"))
        self.api = self.enterContext(mock.patch.object(stop, "_user32")).return_value
        self.api.RegisterHotKey.return_value = 1
        self.api.PeekMessageW.return_value = 0
        self.api.MsgWaitForMultipleObjectsEx.side_effect = lambda *_: threading.Event().wait(.005)
        self.cancel = mock.Mock()
        self.hooks = []

        @contextmanager
        def hook(api, trigger):
            self.hooks.append(trigger)
            try:
                yield
            finally:
                self.hooks.remove(trigger)

        self.hook = self.enterContext(mock.patch.object(stop, "_escape_hook", side_effect=hook))

    def test_registered_before_entry_and_released_on_exception_by_same_thread(self):
        threads = []
        def record(*args):
            threads.append(threading.get_ident())
            return 1
        self.api.RegisterHotKey.side_effect = record
        self.api.UnregisterHotKey.side_effect = record
        with self.assertRaisesRegex(RuntimeError, "job failed"):
            with stop.emergency_stop(self.cancel):
                self.api.RegisterHotKey.assert_called_once_with(None, 1, 0x4006, 0x77)
                self.api.UnregisterHotKey.assert_not_called()
                raise RuntimeError("job failed")
        self.api.UnregisterHotKey.assert_called_once_with(None, 1)
        self.assertEqual(threads[0], threads[1])
        self.assertNotEqual(threads[0], threading.get_ident())
        self.cancel.assert_not_called()

    def test_dispatch_once_only_for_the_matching_thread_shortcut(self):
        cancelled = threading.Event()
        self.cancel.side_effect = cancelled.set
        ids = iter([999, 1, 1])
        def peek(pointer, window, first, last, flags):
            msg = ctypes.cast(pointer, ctypes.POINTER(stop.wintypes.MSG)).contents
            msg.message, msg.wParam = 0x312, next(ids)
            return 1
        self.api.PeekMessageW.side_effect = peek
        with stop.emergency_stop(self.cancel):
            self.assertTrue(cancelled.wait(1))
        self.assertEqual(self.api.PeekMessageW.call_count, 2)
        self.api.PeekMessageW.assert_called_with(mock.ANY, -1, 0x312, 0x312, 1)
        self.api.UnregisterHotKey.assert_called_once_with(None, 1)
        self.cancel.assert_called_once_with()

    def test_registration_failure_never_starts_work(self):
        self.api.RegisterHotKey.return_value = 0
        for failure in (None, OSError("test")):
            self.api.RegisterHotKey.side_effect = failure
            with self.assertRaisesRegex(ValueError, r"Ctrl\+Shift\+F8"):
                with stop.emergency_stop(self.cancel):
                    self.fail("Started Desktop without a stop key")
        self.api.UnregisterHotKey.assert_not_called()
        self.cancel.assert_not_called()

    def test_runtime_error_requests_cancellation(self):
        cancelled = threading.Event()
        self.cancel.side_effect = cancelled.set
        self.api.PeekMessageW.side_effect = OSError("test")
        with stop.emergency_stop(self.cancel):
            self.assertTrue(cancelled.wait(1))
        self.cancel.assert_called_once_with()
        self.api.UnregisterHotKey.assert_called_once()

    def test_non_windows_fails_closed(self):
        with mock.patch.object(stop.sys, "platform", "linux"), self.assertRaisesRegex(ValueError, "Windows"):
            with stop.emergency_stop(self.cancel):
                self.fail("Started Desktop outside Windows")
        self.api.RegisterHotKey.assert_not_called()

    def test_escape_only_on_physical_press_and_every_event_forwarded(self):
        trigger = threading.Event()
        forward = mock.Mock(return_value=37)
        observe = stop._escape_filter(trigger, forward)
        for code, message, key, flags, cancel in (
            (0, 0x0100, 0x1b, 0, True), (0, 0x0104, 0x1b, 0, True),
            (0, 0x0100, 0x1b, 0x10, False), (0, 0x0100, 0x1b, 0x02, False),
            (0, 0x0101, 0x1b, 0, False), (0, 0x0100, 0x41, 0, False),
            (-1, 0x0100, 0x1b, 0, False)):
            trigger.clear()
            forward.reset_mock()
            event = ctypes.create_string_buffer(32)
            struct.pack_into("<III", event, 0, key, 0, flags)
            ptr = ctypes.addressof(event)
            self.assertEqual(observe(code, message, ptr), 37)
            forward.assert_called_once_with(None, code, message, ptr)
            self.assertEqual(trigger.is_set(), cancel)

    def test_escape_and_job_listeners_coexist_without_competing_hotkeys(self):
        session, job = threading.Event(), threading.Event()
        self.cancel.side_effect = session.set
        task = mock.Mock(side_effect=job.set)
        with stop.escape_stop(self.cancel):
            self.api.RegisterHotKey.assert_not_called()
            with stop.emergency_stop(task):
                self.assertEqual(len(self.hooks), 2)
                for trigger in self.hooks.copy():
                    trigger.set()
                self.assertTrue(session.wait(1))
                self.assertTrue(job.wait(1))
        self.assertEqual(self.hooks, [])
        self.cancel.assert_called_once_with()
        task.assert_called_once_with()
        self.api.RegisterHotKey.assert_called_once_with(None, 1, 0x4006, 0x77)
        self.api.UnregisterHotKey.assert_called_once_with(None, 1)

    def test_session_escape_survives_completed_task_and_can_close_its_own_context(self):
        closed = threading.Event()
        def leave():
            session.__exit__(None, None, None)
            closed.set()
        session = stop.escape_stop(leave)
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        with stop.emergency_stop(self.cancel):
            self.assertEqual(len(self.hooks), 2)
        self.cancel.assert_not_called()
        self.assertEqual(len(self.hooks), 1)
        self.hooks[0].set()
        self.assertTrue(closed.wait(1))
        self.assertEqual(self.hooks, [])

    def test_escape_registration_failure_cleans_up_and_refuses_both_modes(self):
        self.hook.side_effect = OSError("refused")
        for context in (stop.emergency_stop, stop.escape_stop):
            with self.assertRaisesRegex(ValueError, "Escape"):
                with context(self.cancel):
                    self.fail("Started without Escape")
        self.api.UnregisterHotKey.assert_called_once_with(None, 1)
        self.cancel.assert_not_called()

    def test_wait_failure_ends_session_after_releasing_hook(self):
        stopped = threading.Event()
        self.api.MsgWaitForMultipleObjectsEx.side_effect = None
        self.api.MsgWaitForMultipleObjectsEx.return_value = 0xffffffff
        self.cancel.side_effect = stopped.set
        with stop.escape_stop(self.cancel):
            self.assertTrue(stopped.wait(1))
            self.assertEqual(self.hooks, [])
        self.cancel.assert_called_once_with()
        self.api.RegisterHotKey.assert_not_called()
