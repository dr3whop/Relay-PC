"""Only stale, unsent proposals can trigger whole-desktop replanning."""
from io import BytesIO
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image

import window_control as windows
from model import Stopped


EDITOR = windows.Target(1, 2, 3, "Editor.exe", "Note")
CLICK = dict(action="click", x=500, y=500)
TYPE = dict(action="type", text="Hello")


def frame(size=(320, 240), change=None):
    image = Image.new("RGB", size, "white")
    if change:
        image.paste("black", change)
    data = BytesIO()
    image.save(data, "JPEG")
    return windows.Frame(size, data.getvalue(), focus=9)


class DesktopPreflightTests(TestCase):
    def setUp(self):
        self.before = frame()
        self.api = self.enterContext(patch.object(windows, "native")).return_value
        self.root = SimpleNamespace(visible=True, minimized=False, transient=False, surface_handle=1,
                                    pid=2, process_generation=3, app_name="Editor.exe", title="Note")
        self.api.window_snapshot.return_value = self.root
        self.api.session_snapshot.return_value.interactive = True
        self.api.active_root_handle.return_value = self.api.focus_root_handle.return_value = 1
        self.api.window_at_point.return_value = (1, "editor")
        self.api._user32.GetAsyncKeyState.return_value = 0
        self.capture = self.enterContext(patch.object(windows, "capture", return_value=self.before))
        self.focus = self.enterContext(patch.object(windows, "focused_control", return_value=9))
        self.rect = self.enterContext(patch.object(windows, "client_rect", return_value=(0,0,320,240)))
        self.enterContext(patch.object(windows.time, "sleep"))
        self.device = self.enterContext(patch("noca_win.inputs.WindowsInput")).return_value
        self.guard = Mock()
        self.commit = Mock(side_effect=lambda dispatch: dispatch())

    def apply(self, action=CLICK):
        windows.apply_step(EDITOR, self.before, action, Mock(), self.guard, self.commit, activate=False)

    def test_changed_preview_or_control_discards_coordinates_before_commit(self):
        for updated in (frame((321,240)), frame(change=(0,0,80,80)), frame(change=(152,112,168,128))):
            self.capture.return_value = updated
            with self.assertRaises(windows.PreviewChanged):
                self.apply()
        self.commit.assert_not_called()
        self.device.submit_batch.assert_not_called()

    def test_geometry_or_field_change_before_send_discards_batch(self):
        self.rect.side_effect = [(0,0,320,240), (0,0,321,240)]
        with self.assertRaises(windows.PreviewChanged):
            self.apply()
        self.rect.side_effect = None
        self.focus.return_value = 10
        with self.assertRaisesRegex(windows.PreviewChanged, "focus"):
            self.apply(TYPE)
        self.device.submit_batch.assert_not_called()

    def hard_stop(self, action=CLICK):
        with self.assertRaises(ValueError) as context:
            self.apply(action)
        self.assertNotIsInstance(context.exception, windows.PreviewChanged)
        self.device.submit_batch.assert_not_called()

    def test_stale_frame_cannot_hide_external_focus_cover_or_user_input(self):
        self.capture.return_value = frame((321,240))
        self.api.active_root_handle.side_effect = [1, 1, 42]
        self.hard_stop()
        self.api.active_root_handle.side_effect = None
        self.api.window_at_point.return_value = (42, "other")
        self.hard_stop()
        self.api._user32.GetAsyncKeyState.return_value = 0x8000
        self.hard_stop(TYPE)

    def test_unknown_or_external_keyboard_target_and_password_fail_closed(self):
        self.focus.return_value = None
        self.hard_stop(TYPE)
        self.focus.return_value = 10
        self.api.focus_root_handle.return_value = 42
        self.hard_stop(TYPE)
        self.api.focus_root_handle.return_value = 1
        self.focus.side_effect = ValueError("Desktop cannot type into a password field.")
        self.hard_stop(TYPE)

    def test_replaced_window_and_stop_are_not_recoverable_preview_changes(self):
        self.capture.return_value = frame((321,240))
        self.root.process_generation = 4
        self.hard_stop()
        self.root.process_generation = 3
        self.guard.side_effect = [None, None, Stopped()]
        with self.assertRaises(Stopped):
            self.apply()
        self.device.submit_batch.assert_not_called()

    def test_ambiguous_short_send_is_terminal_and_never_repeated(self):
        self.device.submit_batch.return_value = 1
        with self.assertRaisesRegex(ValueError, "incomplete") as context:
            self.apply()
        self.assertNotIsInstance(context.exception, windows.PreviewChanged)
        self.device.submit_batch.assert_called_once()
