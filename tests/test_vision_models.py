"""Mock LM Studio metadata and the Windows loader. No GPU, network or model needed."""
import io
import json
from pathlib import Path
import subprocess
from unittest import TestCase, mock

from vision_models import select_vision, vision_models


GEMMA = "gemma-4-e4b-it-ultra-uncensored-heretic"


def entry(key, *ids, vision=True):
    return {"key": key, "capabilities": {"vision": vision},
            "loaded_instances": [{"id": name} for name in ids]}


class VisionModelsTests(TestCase):
    def setUp(self):
        self.run = self.enterContext(mock.patch("vision_models.subprocess.run"))
        self.enterContext(mock.patch("vision_models.sys.platform", "win32"))
        self.home = Path("fake-home")
        self.enterContext(mock.patch("vision_models.Path.home", return_value=self.home))
        self.events = []
        self.studio = mock.Mock(port=1234)
        self.http = self.studio.http

    def response(self, body):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        return mock.Mock(), io.BytesIO(raw)

    def models(self, *rows):
        self.http.return_value = self.response({"models": rows})

    def select(self, current="chat", preferred=""):
        return select_vision(self.studio, current, preferred, self.events.append)

    def test_settings_only_list_stable_image_capable_keys_once(self):
        self.models(entry("chat", "loaded-chat", vision=False), entry("camera", "session-a"),
                    entry("camera", "session-b"), entry(GEMMA), None, {}, {"capabilities": None})
        self.assertEqual(vision_models(self.studio), ["camera", GEMMA])
        self.http.assert_called_once_with("/api/v1/models")
        self.http.return_value[0].close.assert_called_once()
        self.run.assert_not_called()

    def test_preference_and_instance_selection(self):
        for current, preferred, expected in [
            ("chat", "", "view-one"),
            ("view-two", "", "view-two"),
            ("vision", "other", "second-model"),
            ("second-model", "view-two", "view-two"),
            ("chat", "vision", "view-one"),
            ("cold", "", "cold"),
            ("chat", "cold", "cold"),
        ]:
            with self.subTest(current=current, preferred=preferred):
                self.models(entry("cold"), entry("vision", "view-one", "view-two"),
                            entry("other", "second-model"))
                self.assertEqual(self.select(current, preferred), expected)
        self.run.assert_not_called()

    def test_unavailable_preference_does_not_silently_route_to_another_model(self):
        self.models(entry("chat", vision=False), entry("loaded", "available"))
        with self.assertRaisesRegex(ValueError, "Settings"):
            self.select(preferred="chat")
        self.models(entry("chat", vision=False))
        with self.assertRaisesRegex(ValueError, "No vision model"):
            self.select()
        self.run.assert_not_called()

    def test_legacy_metadata_fallback_and_invalid_payloads(self):
        for first in (ValueError("LM Studio returned 404."), self.response(b"<html>"),
                      self.response({"models": [{"key": "no-metadata"}]})):
            legacy = self.response({"data": [
                {"id": "chat", "type": "llm", "state": "loaded"},
                {"id": "idle", "type": "vlm", "state": "not-loaded"},
                {"id": "ready", "type": "vlm", "state": "loaded"}]})
            self.http.side_effect = [first, legacy]
            self.assertEqual(self.select(), "ready")
            self.assertEqual(self.http.call_args, mock.call("/api/v0/models"))
            legacy[0].close.assert_called_once()
            if isinstance(first, tuple):
                first[0].close.assert_called_once()
        self.http.side_effect = [ValueError("LM Studio returned 404.")] * 2
        self.assertEqual(vision_models(self.studio), [])
        self.run.assert_not_called()

    def test_authentication_error_is_preserved(self):
        self.http.side_effect = ValueError("LM Studio requires a valid API token.")
        with self.assertRaisesRegex(ValueError, "API token"):
            self.select()
        self.assertEqual(self.http.call_count, 1)
        self.run.assert_not_called()

    def test_fixed_local_loader_rechecks_instance_id_after_success(self):
        self.http.side_effect = [self.response({"models": [entry(GEMMA)]}),
                                 self.response({"models": [entry(GEMMA, "new-id")]})]
        self.assertEqual(self.select(), "new-id")
        self.assertEqual(len(self.events), 2)
        self.run.assert_called_once()
        command, = self.run.call_args.args
        self.assertEqual(command, [
            str(self.home / ".lmstudio" / "bin" / "lms.exe"), "load", GEMMA,
            "--context-length", "16384", "--parallel", "1", "--gpu", "0.22",
            "--ttl", "1200", "--yes"])
        options = self.run.call_args.kwargs
        self.assertEqual(options["creationflags"], getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(options["timeout"], 120)
        self.assertTrue(options["check"])
        self.assertFalse(options.get("shell"))

    def test_no_cli_for_loaded_or_different_models_ports_and_platforms(self):
        self.models(entry(GEMMA, "loaded"))
        self.assertEqual(self.select(), "loaded")
        self.models(entry(GEMMA + "-variant"))
        self.assertEqual(self.select(), GEMMA + "-variant")
        self.studio.port = 9999
        self.models(entry(GEMMA))
        self.assertEqual(self.select(), GEMMA)
        self.studio.port = 1234
        with mock.patch("vision_models.sys.platform", "linux"):
            self.models(entry(GEMMA))
            self.assertEqual(self.select(), GEMMA)
        self.run.assert_not_called()

    def test_loader_failures_are_actionable(self):
        for error in (FileNotFoundError(), subprocess.TimeoutExpired("load", 120),
                      subprocess.CalledProcessError(1, "load")):
            self.models(entry(GEMMA))
            self.run.side_effect = error
            with self.assertRaisesRegex(ValueError, "LM Studio"):
                self.select()
