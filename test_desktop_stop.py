"""Mock the Win32 message queue. No real input or global shortcut is needed."""
import ctypes
import threading
from unittest import TestCase, mock

import desktop_stop as stop


class ShortcutTests(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(stop.sys, "platform", "win32"))
        self.api = self.enterContext(mock.patch.object(stop, "_user32")).return_value
        self.api.RegisterHotKey.return_value = 1
        self.api.PeekMessageW.return_value = 0
        self.cancel = mock.Mock()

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
