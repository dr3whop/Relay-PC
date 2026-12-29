"""Exercise Spotlight without registering a hotkey or touching the PC clipboard."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock

from PIL import Image

from noca_win.tray import Drafts
from relay import Relay
import spotlight_bar as spotlight


def jpeg():
    with BytesIO() as output:
        Image.new("RGB", (220, 140), (24, 108, 180)).save(output, "JPEG")
        return output.getvalue()


class SpotlightTests(TestCase):
    def test_default_and_alternative_shortcuts(self):
        with mock.patch.dict("os.environ", {"RELAY_TRAY_HOTKEY": ""}):
            self.assertEqual(spotlight.hotkey(), "Alt+Space")
        self.assertEqual(spotlight.hotkey("Ctrl+Alt+Space"), "Ctrl+Alt+Space")
        self.assertEqual(spotlight.hotkey("Ctrl+/"), "Ctrl+/")
        self.assertEqual(spotlight.hotkey("text entered at runtime"), "Alt+Space")

    def test_clipboard_and_quick_actions_only_stage_explicit_draft_text(self):
        self.assertIn("Bambu", spotlight.QUICK_DRAFTS["printer"])
        self.assertIn("Home Assistant", spotlight.QUICK_DRAFTS["home"])
        self.assertEqual(spotlight.draft_text("", captured=True), spotlight.QUICK_DRAFTS["capture"])
        self.assertTrue(spotlight.draft_text(" summarize ", spotlight.clipboard_text("Budget total")).endswith("Budget total"))
        for text in ("", "\0", "abc" * 1000):
            with self.assertRaises(ValueError):
                spotlight.clipboard_text(text)

    def test_original_window_must_stay_active_during_capture(self):
        selected = SimpleNamespace(handle=17)
        api = mock.Mock()
        api.active_root_handle.return_value = 17
        api.window_snapshot.return_value = selected

        def capture(target, guard):
            self.assertIs(target, selected)
            guard()
            return SimpleNamespace(jpeg=jpeg())

        with (mock.patch("window_control.target", side_effect=lambda root: root),
              mock.patch("window_control.capture", side_effect=capture)):
            raw = spotlight.capture_window(api, selected)
            self.assertEqual(spotlight.capture_bytes(spotlight.capture_message(raw)), raw)
            api.active_root_handle.side_effect = [17, 18]
            with self.assertRaisesRegex(ValueError, "window changed"):
                spotlight.capture_window(api, selected)
        with self.assertRaisesRegex(ValueError, "unavailable"):
            spotlight.capture_bytes("%%%")

    def test_handoff_authenticates_once_and_stages_only_in_personal(self):
        with TemporaryDirectory() as folder:
            core = Relay(folder)
            try:
                core.tray_drafts = Drafts()
                token = core.login("desktop", core.pin)["token"]
                actor = core.auth("desktop", token)
                code = core.tray_drafts.add("Review this capture", jpeg())
                with self.assertRaisesRegex(ValueError, "Windows command bar"):
                    core.dispatch("tray_draft", {"key": code}, "paired", {"id": "other"})
                self.assertFalse(core.desk.listing())
                result = core.dispatch("tray_draft", {"key": code}, "desktop", actor)
                self.assertEqual(result, {"draft": "Review this capture", "attachment": "Spotlight-window.jpg"})
                self.assertEqual((Path(core.desk.files) / result["attachment"]).read_bytes(), jpeg())
                self.assertEqual(core.many("SELECT id FROM jobs"), [])
                with self.assertRaisesRegex(ValueError, "expired"):
                    core.dispatch("tray_draft", {"key": code}, "desktop", actor)
            finally:
                core.close()
