import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, RLock
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from capability_registry import PACK_TOOLS, blocked_pack_tools, compact_capability_manifest
from checked_planning import select_tools
import tool_provisioner as packs
from tools.installer import setup


class FeaturePacksTests(unittest.TestCase):
    def test_legacy_and_first_launch_switches_are_profile_local(self):
        prefs = {}
        core = SimpleNamespace(pref=lambda name: prefs.get(name, ""), persist=prefs.__setitem__,
                               lock=RLock(), offline=False, stopping=Event())
        with patch.object(packs, "lean_install", return_value=False):
            self.assertEqual(packs.enabled(core), frozenset(packs.PACKS))
        with patch.object(packs, "lean_install", return_value=True), patch.object(packs, "activate"), \
                patch("project_spaces.require_current"):
            feature = packs.FeaturePacks(core)
            self.addCleanup(feature.close)
            self.assertTrue(feature.status()["firstLaunch"])
            self.assertEqual(packs.enabled(core), frozenset())
            actor = {"id": "pc"}
            feature.dispatch(actor, True, "owner", {"op": "enable", "pack": "maker"})
            self.assertEqual(packs.enabled(core), {"maker"})
            self.assertTrue(feature.status()["firstLaunch"])
            feature.dispatch(actor, True, "owner", {"op": "disable", "pack": "maker"})
            feature.dispatch(actor, True, "owner", {"op": "finish"})
            self.assertFalse(feature.status()["firstLaunch"])
            self.assertEqual(packs.enabled(core), frozenset())
            with self.assertRaisesRegex(ValueError, "signed-in PC"):
                feature.dispatch(actor, False, "owner", {"op": "enable", "pack": "maker"})
            with self.assertRaisesRegex(ValueError, "Enable 3D Printing"):
                packs.require(core, "maker")

    def test_readiness_distinguishes_enablement_packages_and_saved_checks(self):
        prefs = {packs.PREF: '["maker", "voice", "media"]'}
        core = SimpleNamespace(pref=lambda name: prefs.get(name, ""), lock=RLock(), offline=False)
        def detect(module, _label):
            return {"installed": module not in {"av", "playwright"}}
        with (patch.object(packs, "activate"), patch("connections._package_status", side_effect=detect),
              patch("connections.device_cards", return_value=[
                  {"id": "bambu", "status": "connected"}, {"id": "home-assistant", "status": "needs_setup"}]),
              patch("comfy_runtime.stock_endpoint_status", return_value=(8197, "refused")) as stock,
              patch.object(packs, "probe_services", return_value=[
                  {"name": "ComfyUI", "ready": True, "port": 8188, "status": "responded"},
                  {"name": "ACE Music", "ready": False, "port": 23765, "status": "timeout"}]) as probe):
            feature = packs.FeaturePacks(core)
            self.addCleanup(feature.close)
            state = {row["id"]: row for row in feature.status()["packs"]}
            probe.assert_called_once_with(("ComfyUI", "ACE Music"))
            self.assertTrue(state["media"]["enabled"])
            self.assertFalse(state["desktop"]["enabled"])
            self.assertIn("Missing", state["media"]["readiness"][0]["detail"])
            self.assertIn("Compatible local API responded", state["media"]["readiness"][1]["detail"])
            self.assertIn("not tested", state["media"]["readiness"][1]["detail"])
            rows = state["media"]["readiness"]
            self.assertEqual([row["label"] for row in rows[1:]], [
                "External ComfyUI workflow endpoint (port 8188)",
                "Relay stock ComfyUI worker (port 8197)", "ACE Music worker (port 23765)",
            ])
            self.assertIn("Connection refused", rows[2]["detail"])
            self.assertIn("can try to start", rows[2]["detail"])
            self.assertIn("did not respond in time", rows[3]["detail"])
            self.assertEqual(state["maker"]["readiness"][1]["detail"], "Last saved check passed")
            self.assertIn("Home Assistant · Needs setup", "\n".join(feature.describe()))
            prefs[packs.PREF] = "[]"
            probe.reset_mock()
            stock.reset_mock()
            feature.status()
            probe.assert_not_called()
            stock.assert_not_called()

    def test_pass_one_schema_and_prefix_follow_enabled_packs(self):
        disabled = blocked_pack_tools({"maker", "voice", "desktop"})
        parts = []
        def classify(rules, inputs, response):
            parts.append((rules, inputs, response))
            return json.dumps({"t": "music", "a": {"concept": "original track"}})
        for context in ("first attachment", "other attachment"):
            self.assertIsNone(select_tools("request", context, classify, names=("music", "pc_health"),
                                           route_pass=1, blocked=disabled))
        self.assertEqual(parts[0][0], parts[1][0])
        self.assertEqual(parts[0][2], parts[1][2])
        self.assertEqual(parts[0][1]["available"], ["pc_health"])
        enum = parts[0][2]["json_schema"]["schema"]["properties"]["t"]["anyOf"][0]["enum"]
        self.assertTrue(set(enum).isdisjoint(PACK_TOOLS["media"]))
        self.assertIn("feature_packs_status", enum)
        self.assertIn("music:", compact_capability_manifest())

    def test_download_verifies_before_publishing_and_preserves_existing_file(self):
        payload = b"synthetic whisper model"
        with TemporaryDirectory() as folder, \
                patch.object(packs, "MODEL_SHA", hashlib.sha256(payload).hexdigest()), \
                patch.object(packs, "build_opener") as opener:
            model = Path(folder) / "AI Model" / "whisper.bin"
            opener.return_value.open.return_value = BytesIO(b"changed bytes")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                packs.download_whisper(model)
            self.assertEqual(list(model.parent.iterdir()), [])
            opener.return_value.open.return_value = BytesIO(payload)
            packs.download_whisper(model)
            self.assertEqual(model.read_bytes(), payload)
            packs.download_whisper(model)
            self.assertEqual(opener.return_value.open.call_count, 2)
            model.write_bytes(b"local copy")
            with self.assertRaisesRegex(ValueError, "existing Whisper"):
                packs.download_whisper(model)
            self.assertEqual(model.read_bytes(), b"local copy")

    def test_service_detection_checks_default_loopback_routes_and_schema(self):
        with patch.dict(os.environ), patch.object(packs, "build_opener") as opener:
            os.environ.pop("RELAY_COMFY_PORT", None)
            opener.return_value.open.side_effect = [
                BytesIO(b'{"data":[{"id":"test"}]}'),
                BytesIO(b'{"models":42}'),
                BytesIO(b'{"system":{"comfyui_version":"1.0"}}'),
                BytesIO(b'{"service":"something-else"}'),
            ]
            rows = packs.probe_services()
            self.assertEqual([row["ready"] for row in rows], [True, False, True, False])
            self.assertEqual([call.args[0] for call in opener.return_value.open.call_args_list], [
                "http://127.0.0.1:1234/v1/models", "http://127.0.0.1:11434/api/tags",
                "http://127.0.0.1:8188/system_stats", "http://127.0.0.1:23765/api/identity",
            ])

    def test_media_probe_validates_override_and_canonical_ace_identity(self):
        with patch.dict(os.environ, {"RELAY_COMFY_PORT": "9001", "RELAY_COMFY_AUTO_PORT": "8197"}), \
                patch.object(packs, "build_opener") as opener:
            opener.return_value.open.side_effect = [
                BytesIO(b'{"system":{"comfyui_version":"1.0"}}'),
                BytesIO(b'{"service":"acemusic"}'),
            ]
            rows = packs.probe_services(("ComfyUI", "ACE Music"))
            self.assertEqual([(row["port"], row["ready"]) for row in rows], [(9001, True), (23765, True)])
            self.assertEqual([call.args[0] for call in opener.return_value.open.call_args_list], [
                "http://127.0.0.1:9001/system_stats", "http://127.0.0.1:23765/api/identity",
            ])
            os.environ["RELAY_COMFY_PORT"] = "65536"
            opener.return_value.open.reset_mock()
            self.assertEqual(packs.probe_services(("ComfyUI",))[0]["status"], "invalid_port")
            opener.return_value.open.assert_not_called()

    def test_media_probe_distinguishes_refusal_timeout_and_incompatible_reply(self):
        with patch.dict(os.environ, {"RELAY_COMFY_PORT": "8188"}), patch.object(packs, "build_opener") as opener:
            values = ((packs.URLError(ConnectionRefusedError()), "refused"),
                      (packs.URLError(TimeoutError()), "timeout"),
                      (BytesIO(b'{"system":{}}'), "unexpected"))
            for response, status in values:
                with self.subTest(status=status):
                    opener.return_value.open.side_effect = [response]
                    row = packs.probe_services(("ComfyUI",))[0]
                    self.assertFalse(row["ready"])
                    self.assertEqual(row["status"], status)

    def test_stock_status_separates_setup_and_endpoint_checks_without_starting(self):
        import comfy_runtime

        with patch.dict(os.environ, {"RELAY_COMFY_AUTO_PORT": "8197"}), \
                patch.object(comfy_runtime, "root", side_effect=ValueError) as root, \
                patch.object(comfy_runtime, "request") as request, patch.object(comfy_runtime, "_launch") as launch:
            self.assertEqual(comfy_runtime.stock_endpoint_status(), (None, "setup"))
            request.assert_not_called()
            root.side_effect = None
            for error, status in ((ConnectionRefusedError(), "refused"), (TimeoutError(), "timeout"),
                                  (ValueError(), "unexpected"), (ConnectionResetError(), "unconfirmed")):
                with self.subTest(status=status):
                    request.side_effect = error
                    self.assertEqual(comfy_runtime.stock_endpoint_status(), (8197, status))
            request.side_effect = None
            request.return_value = {"system": {"comfyui_version": "1.0", "argv": []}}
            self.assertEqual(comfy_runtime.stock_endpoint_status(), (8197, "unexpected"))
            request.return_value["system"]["argv"] = [
                "--offline", "--disable-all-custom-nodes", "--disable-metadata", "--listen", "127.0.0.1",
            ]
            self.assertEqual(comfy_runtime.stock_endpoint_status(), (8197, "responded"))
            launch.assert_not_called()

    def test_setup_leaves_existing_profile_and_environment_alone(self):
        with TemporaryDirectory() as folder, patch.object(setup, "relay_port_available", return_value=True):
            root = Path(folder)
            profile = root / "profile"
            (root / ".venv").mkdir()
            with self.assertRaisesRegex(ValueError, "already installed"):
                setup.prepare(root, profile, create=lambda _: self.fail("reused installed environment"))
            (root / ".venv").rmdir()
            profile.mkdir()
            with self.assertRaisesRegex(ValueError, "already installed"):
                setup.prepare(root, profile)
            profile.rmdir()
            setup.prepare(root, profile, create=lambda _: None)
            self.assertTrue((root / ".venv" / "relay-core-only").is_file())


if __name__ == "__main__":
    unittest.main()
