"""Capture and navigation recovery using fake child processes and synthetic frames."""
from io import BytesIO
import struct
from subprocess import CompletedProcess, TimeoutExpired
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image

import desktop_navigation as navigation
from model import Stopped
import window_control as windows


class CaptureTests(TestCase):
    def setUp(self):
        self.root = SimpleNamespace(visible=True, minimized=False, transient=False,
                                    surface_handle=20, pid=21, process_generation=22,
                                    app_name="firefox.exe", title="Private tab")
        self.target = windows.target(self.root)
        self.api = self.enterContext(patch.object(windows, "native")).return_value
        self.api.session_snapshot.return_value.interactive = True
        self.api.window_snapshot.return_value = self.root
        self.api.active_root_handle.return_value = self.target.handle
        self.api.window_at_point.return_value = (self.target.handle, "button")
        self.api._user32.GetAsyncKeyState.return_value = 0
        self.enterContext(patch.object(windows, "client_rect", return_value=(0,0,320,240)))
        self.enterContext(patch.object(windows, "focused_control", return_value=19))
        self.enterContext(patch.object(windows, "control_centers", return_value=()))
        self.sleep = self.enterContext(patch.object(windows.time, "sleep"))
        self.child = self.enterContext(patch.object(windows.subprocess, "run"))
        self.device = self.enterContext(patch("noca_win.inputs.WindowsInput")).return_value
        self.device.submit_batch.side_effect = len
        self.enterContext(patch.object(navigation.apps, "catalog", return_value=[]))
        task = SimpleNamespace(choice=SimpleNamespace(target=self.target), count=0, history=[])
        self.nav = navigation.Navigator(task, Mock(), Mock(), Mock(), Mock(side_effect=lambda send: send()))
        self.nav.selected = self.target
        frame = BytesIO()
        Image.new("RGB", (320,240), "white").save(frame, "JPEG")
        self.ok = CompletedProcess([], 0, struct.pack("<II",320,240) + frame.getvalue())
        self.empty = CompletedProcess([], 21)

    def methods(self):
        return [c.args[0][-1] for c in self.child.call_args_list]

    def test_transient_errors_retry_the_observation(self):
        for error in (TimeoutExpired("private",4), OSError("private"),
                      CompletedProcess([],0,b"truncated"), self.empty):
            with self.subTest(error=error):
                self.child.reset_mock()
                self.child.side_effect = [error, self.ok]
                frame = self.nav.observe()
                self.assertEqual((frame.method,frame.attempts), ("print",2))
                self.assertEqual(self.methods(), ["print","print"])
                self.assertEqual(frame.jpeg,self.ok.stdout[8:])
        self.nav.commit.assert_not_called()

    def test_fallback_after_a_click_continues_without_repeating_the_click(self):
        self.child.side_effect = [self.ok, self.ok, self.empty, self.empty, self.ok, self.ok]
        self.nav.apply(self.nav.observe(),dict(action="click",x=500,y=500))
        frame = self.nav.observe()
        self.assertEqual((frame.method,frame.attempts),("graphics",3))
        self.assertEqual(self.nav.observe().method,"graphics")
        self.assertEqual(self.methods(),["print"]*4+["graphics"]*2)
        self.assertEqual(self.nav.task.count,1)
        self.nav.commit.assert_called_once()
        self.device.submit_batch.assert_called_once()

    def test_cancel_during_backoff_prevents_next_read(self):
        self.child.return_value = self.empty
        self.sleep.side_effect = lambda delay: setattr(self.nav.guard,"side_effect",Stopped())
        with self.assertRaises(Stopped):
            self.nav.observe()
        self.child.assert_called_once()
        self.nav.commit.assert_not_called()

    def test_exhausted_capture_does_not_send_input_or_expose_window_title(self):
        self.child.side_effect = [self.ok,self.empty,self.empty,TimeoutExpired("private",4),self.empty]
        with self.assertRaisesRegex(windows.CaptureError,"after 4 attempts") as caught:
            self.nav.apply(self.nav.observe(),dict(action="click",x=500,y=500))
        self.assertEqual(self.methods()[1:],["print","print","graphics","print"])
        self.assertIn("timed out",str(caught.exception))
        self.assertNotIn("private",str(caught.exception).lower())
        self.device.submit_batch.assert_not_called()
        self.nav.commit.assert_not_called()

    def test_observe_reacquires_same_foreground_window_after_title_changes_during_capture(self):
        def load(*args,**kwargs):
            self.root.title = "Next page"
            return self.ok
        self.child.side_effect = load
        self.nav.observe()
        self.assertEqual(self.methods(),["print","print"])
        self.assertTrue(self.nav.selected.matches(self.target))
        self.assertEqual(self.nav.task.choice.target.title,"Next page")
        self.nav.commit.assert_not_called()

    def test_same_title_is_not_a_matching_identity(self):
        self.root.process_generation += 1
        with self.assertRaises(ValueError) as caught:
            self.nav.observe()
        self.assertNotIsInstance(caught.exception,windows.TitleChanged)
        self.child.assert_not_called()
        self.nav.commit.assert_not_called()

    def test_changed_title_outside_foreground_is_not_recovered(self):
        self.root.title = "Next page"
        self.api.active_root_handle.return_value = 99
        with self.assertRaises(ValueError) as caught:
            self.nav.observe()
        self.assertNotIsInstance(caught.exception,windows.TitleChanged)
        self.child.assert_not_called()

    def test_title_change_before_submit_rejects_old_coordinates(self):
        self.child.return_value = self.ok
        old = self.nav.observe()
        self.root.title = "New page"
        with self.assertRaises(windows.TitleChanged):
            self.nav.apply(old,dict(action="click",x=500,y=500))
        self.nav.commit.assert_not_called()
        self.device.submit_batch.assert_not_called()
