"""Simulated takeover tests. Run this module explicitly with --probe for native checks."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import threading
import unittest
from unittest.mock import Mock, patch

import live_overlay as overlay
from noca_win.native import NativeDisplay, NativeRect, NativeScreenGeometry


class LiveTests(unittest.TestCase):
    def desktop(self):
        display = overlay._Windows.__new__(overlay._Windows)
        display.target = display.desktop_layout = None
        display.api = Mock()
        display.api.session_snapshot.return_value.interactive = True
        display.api.screen_geometry.return_value = NativeScreenGeometry(
            NativeRect(-1280, -360, 3200, 1440),
            (NativeDisplay("left", NativeRect(-1280, -360, 1280, 1024), 1, False),
             NativeDisplay("main", NativeRect(0, 0, 1920, 1080), 1.5, True)))
        return display

    def test_virtual_guide_uses_all_screens_and_primary_badge(self):
        display = self.desktop()
        for point, expected in (((0, 0), (-1280, -360)), ((1000, 1000), (1919, 1079)),
                                ((500, 500), (320, 360))):
            sprites = overlay._sprites(*display._geometry(("Guide", point)))
            x, y, ring = sprites[-1]
            self.assertEqual((x + ring.width // 2, y + ring.height // 2), expected)
            bx, by, badge = sprites[-2]
            self.assertTrue(0 <= bx <= 1920 - badge.width and 0 <= by <= 1080 - badge.height)
            self.assertEqual(sprites[0][2].width, 3200)
        display.api.window_at_point.assert_not_called()

    def test_virtual_guide_rejects_gaps_and_changed_layout(self):
        display = self.desktop()
        display._geometry(("Reading", None))
        with self.assertRaises(ValueError):
            display._geometry(("Guide", (1000, 0)))
        main = display.api.screen_geometry.return_value.displays[1]
        display.api.screen_geometry.return_value = NativeScreenGeometry(main.bounds, (main,))
        with self.assertRaises(OSError):
            display._geometry(("Reading", None))
        display = self.desktop()
        display.api.session_snapshot.return_value.interactive = False
        with self.assertRaises(OSError):
            display._geometry(("Reading", None))
        display = self.desktop()
        display.api.screen_geometry.return_value = NativeScreenGeometry(NativeRect(0, 0, 0, 0), ())
        with self.assertRaises(OSError):
            display._geometry(("Reading", None))

    def test_only_physical_activity_counts(self):
        # Ignore releases from sending the request and the injected SendInput batch.
        for message in (0x0100, 0x0104):
            self.assertTrue(overlay._physical("key", message, 0))
            self.assertFalse(overlay._physical("key", message, 0x10))
        for message in (0x0201, 0x0204, 0x0207, 0x020a, 0x020b, 0x020e):
            self.assertTrue(overlay._physical("mouse", message, 0))
            self.assertFalse(overlay._physical("mouse", message, 1))
        self.assertFalse(overlay._physical("key", 0x0101, 0))
        self.assertFalse(overlay._physical("mouse", 0x0202, 0))

    def test_mouse_motion_alone_never_signals_takeover(self):
        for flags in (0, 1):
            self.assertFalse(overlay._physical("mouse", 0x0200, flags))

    def test_no_private_text_or_unknown_actions(self):
        self.assertEqual(overlay._cue({"action": "type", "text": "secret"}), ("Typing", None))
        self.assertEqual(overlay._cue({"action": "click", "x": 0, "y": 1000}, True),
                         ("Guide", (0, 1000)))
        for invalid in ({"action": "key"}, {"action": "text"}, {"action": "type"},
                        {"action": "click", "x": True, "y": 0},
                        {"action": "scroll", "x": -1, "y": 0}):
            with self.assertRaises(ValueError):
                overlay._cue(invalid, True)

    def test_numbered_callout_renders_and_dismisses_on_target_click_or_escape(self):
        cue = overlay._cue({"action": "click", "x": 500, "y": 500}, True,
                           step=1, label="Export", bounds=[400, 450, 600, 550])
        self.assertEqual(cue[0], "1. Click Export")
        rect = (-500, 20, 501, 301)
        x, y, marker = overlay._sprites(rect, cue, 96)[-1]
        self.assertEqual((x, y, marker.width, marker.height), (-300, 155, 101, 31))
        self.assertEqual(marker.getpixel((50, 15))[3], 0)
        display = overlay._Windows.__new__(overlay._Windows)
        display.current, display.geometry = cue, (rect, cue, 96)
        display.user, display.parts = Mock(), [1, 2]
        display.user.PeekMessageW.return_value = False
        for event in (wintypes.POINT(-250, 170), wintypes.DWORD(0x1b)):
            display.visible, display.current, display.dismiss_requested = 2, cue, False
            off_target = wintypes.POINT(-301, 170)
            self.assertFalse(display.guide_input("mouse", 0x201, ctypes.addressof(off_target)))
            key = wintypes.DWORD(0x41)
            self.assertFalse(display.guide_input("key", 0x100, ctypes.addressof(key)))
            kind, message = ("mouse", 0x201) if isinstance(event, wintypes.POINT) else ("key", 0x100)
            self.assertTrue(display.guide_input(kind, message, ctypes.addressof(event)))
            self.assertTrue(display.pump())
            self.assertIsNone(display.current)
            self.assertEqual(display.visible, 0)
        self.assertEqual(display.user.ShowWindow.call_count, 4)

    def test_negative_origin_point_and_status_do_not_overlap(self):
        sprites = overlay._sprites((-500, 20, 501, 301), ("Guide", (500, 50)), 96)
        left, top, pill = sprites[-2]
        x, y, ring = sprites[-1]
        self.assertEqual((x + ring.width // 2, y + ring.height // 2), (-250, 35))
        self.assertGreater(top, y + ring.height)
        self.assertEqual(ring.getpixel((ring.width // 2, ring.height // 2))[3], 0)


class LifetimeTests(unittest.TestCase):
    def setUp(self):
        self.cancelled = threading.Event()
        self.stop = Mock(side_effect=self.cancelled.set)
        self.closed = threading.Event()
        self.display = Mock()
        self.display.wait.side_effect = lambda: self.activity.wait(.01)

        @contextmanager
        def fake(target, activity):
            self.activity = activity
            try:
                yield self.display
            finally:
                self.closed.set()

        self.enterContext(patch.object(overlay, "_display", fake))
        self.enterContext(patch.object(overlay.sys, "platform", "win32"))

    def test_job_ends_on_exception_and_display_gets_sanitized_action(self):
        with self.assertRaisesRegex(RuntimeError, "job failed"):
            with overlay.watch(object(), self.stop) as monitor:
                monitor.show({"action": "key", "key": "enter", "explanation": "private"})
                self.display.draw.assert_called_with(("Pressing a key", None))
                self.assertFalse(self.closed.is_set())
                raise RuntimeError("job failed")
        self.assertTrue(self.closed.is_set())
        self.stop.assert_not_called()

    def test_setup_failure_blocks_entry(self):
        self.display.draw.side_effect = OSError()
        with self.assertRaises(ValueError):
            with overlay.watch(object(), self.stop):
                self.fail("Unmonitored job started")
        self.assertTrue(self.closed.is_set())
        self.stop.assert_not_called()

    def test_stale_guide_reports_selected_window_change_before_entry(self):
        display = overlay._Windows.__new__(overlay._Windows)
        display.target = Mock(handle=10, pid=77)
        display.api = Mock()
        user = display.api._user32
        user.IsWindowVisible.return_value = False
        user.IsIconic.return_value = False
        self.display.draw.side_effect = display._geometry
        user.GetWindowThreadProcessId.return_value = 0
        user.IsWindow.return_value = False
        with patch.object(overlay.windows, "client_rect") as measure:
            with self.assertRaisesRegex(ValueError, "The selected window changed"):
                with overlay.watch(display.target, self.stop):
                    self.fail("A closed window was admitted to Guide")
            measure.assert_not_called()
        self.assertTrue(self.closed.is_set())
        self.stop.assert_not_called()
        user.SetForegroundWindow.assert_not_called()


    def test_watchdog_rejects_stalled_listener(self):
        monitor = overlay._Watch()
        monitor.beat -= 2
        with self.assertRaises(ValueError):
            monitor.check()

    def test_guide_rejects_an_occluding_app(self):
        display = overlay._Windows.__new__(overlay._Windows)
        display.target = Mock(handle=10, pid=77)
        display.api = Mock()
        user = display.api._user32
        user.IsIconic.return_value = False
        def assign_pid(hwnd, ptr):
            ptr._obj.value = 77
            return 1
        user.GetWindowThreadProcessId.side_effect = assign_pid
        display.api.window_at_point.return_value = (11, "other")
        with patch.object(overlay.windows, "client_rect", return_value=(20, 50, 101, 201)):
            with self.assertRaisesRegex(ValueError, "Uncover"):
                display._geometry(("Guide", (500, 500)))
            display.api.window_at_point.assert_called_with(70, 150)
            self.assertEqual(display._geometry(("Clicking", (500, 500)))[1], ("Reading", None))
            user.IsIconic.return_value = True
            with self.assertRaises(OSError):
                display._geometry(("Reading", None))

    def test_takeover_blocks_commit_and_cancels_once(self):
        with overlay.watch(object(), self.stop) as monitor:
            self.activity.set()
            with self.assertRaises(ValueError):
                monitor.check()
            self.assertTrue(self.cancelled.wait(1))
            self.assertTrue(self.closed.is_set())
        self.stop.assert_called_once_with()

    def test_virtual_retarget_keeps_takeover_armed(self):
        first, second = object(), object()
        frames = []
        self.display.target = None
        self.display.draw.side_effect = lambda cue: frames.append((self.display.target, cue))
        with overlay.watch(None, self.stop) as monitor:
            monitor.show({"action": "point", "x": 25, "y": 750}, guide=True)
            monitor.retarget(first)
            monitor.retarget(None)
            monitor.retarget(second)
            self.assertFalse(self.closed.is_set())
            self.activity.set()
            with self.assertRaises(ValueError):
                monitor.retarget(None)
            self.assertTrue(self.cancelled.wait(1))
        reading = ("Reading", None)
        self.assertEqual(frames, [(None, reading), (None, ("Guide", (25, 750))),
                                  (first, reading), (None, reading), (second, reading)])
        self.stop.assert_called_once_with()

    def test_window_cannot_retarget(self):
        with overlay.watch(object(), self.stop) as monitor:
            for target in (None, object()):
                with self.assertRaises(ValueError):
                    monitor.retarget(target)
            self.display.draw.assert_called_once_with(("Reading", None))
        self.stop.assert_not_called()

    def test_lost_listener_blocks_commit(self):
        with overlay.watch(object(), self.stop) as monitor:
            self.display.pump.side_effect = OSError()
            self.assertTrue(self.cancelled.wait(1))
            with self.assertRaises(ValueError):
                monitor.check()
        self.stop.assert_called_once_with()

    def test_non_windows_unavailable(self):
        with patch.object(overlay.sys, "platform", "linux"), self.assertRaises(ValueError):
            with overlay.watch(object(), self.stop):
                self.fail("Job started on an unsupported platform")


def _probe():
    """Windows only. Draw over our own disposable window without sending input."""
    import ctypes as c
    from ctypes import wintypes as w
    from types import SimpleNamespace
    import os
    import window_control as windows

    api = windows.native()
    u = c.WinDLL("user32")
    overlay._bind(u, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                  c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, c.c_void_p)
    overlay._bind(u, "DestroyWindow", w.BOOL, w.HWND)
    overlay._bind(u, "IsWindow", w.BOOL, w.HWND)
    overlay._bind(u, "UpdateWindow", w.BOOL, w.HWND)
    overlay._bind(u, "ShowWindow", w.BOOL, w.HWND, c.c_int)
    before = api.active_root_handle()
    hwnd = overlay._require(u.CreateWindowExW(0x08000088, "#32770", "Relay practice", 0x80000000,
                                             90, 80, 560, 300, None, None, None, None))
    try:
        target = SimpleNamespace(handle=hwnd, pid=os.getpid())
        # A fixed black rectangle avoids themed buttons animating between paints.
        mark = overlay._require(u.CreateWindowExW(0, "STATIC", "", 0x50000004,
                                                    200, 120, 160, 60, hwnd, None, None, None))
        u.ShowWindow(hwnd, 8)
        left, top, width, height = rect = windows.client_rect(api, hwnd)
        # The compositor may still be returning the empty initial dialog.
        # Require stable painted pixels before testing overlay isolation.
        previous = None
        for _ in range(20):
            u.UpdateWindow(hwnd)
            u.UpdateWindow(mark)
            c.WinDLL("dwmapi").DwmFlush()
            image = windows._print_window(api, target, width, height)
            if (image.getpixel((280, 150)) != image.getpixel((42, 42)) and
                    previous == image.tobytes()):
                break
            previous = image.tobytes()
        else:
            raise AssertionError("Practice window did not finish painting")
        assert api.active_root_handle() == before, "Practice window affected focus"
        activity = threading.Event()
        with overlay._display(target, activity) as display:
            cue = ("Guide", (500, 500))
            display.draw(cue)
            display.pump()
            assert display.visible == 6
            dpi = api._user32.GetDpiForWindow(w.HWND(hwnd))
            for x, y, _ in overlay._sprites(rect, cue, dpi)[:4]:
                assert api.window_at_point(x, y)[0] == hwnd
            assert api.window_at_point(left + width // 2, top + 20)[0] == hwnd
            assert api.window_at_point(left + width // 2, top + height // 2)[0] == hwnd
            assert api.active_root_handle() == before
            from PIL import ImageChops
            diff = ImageChops.difference(windows._print_window(api, target, width, height), image)
            assert not diff.getbbox(), f"Practice dialog changed at {diff.getbbox()}"
            display.draw(("Reading", None))
            assert display.visible == 5
        assert all(not u.IsWindow(h) for h in display.parts)
        assert not activity.is_set(), "Physical input interrupted the probe."
        with overlay.watch(target, activity.set) as monitor:
            monitor.show({"action": "click", "x": 500, "y": 500}, guide=True)
            monitor.check()
        assert not activity.is_set() and api.active_root_handle() == before
    finally:
        u.DestroyWindow(hwnd)
    print("Native guidance probe passed. No input sent.")


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["--probe"]:
        _probe()
    else:
        unittest.main()
