import json
import subprocess
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import bluetooth_audio_switcher as audio
from scheduled_briefing import BriefingProviders, build_briefing


class AudioTests(unittest.TestCase):
    def setUp(self):
        platform = patch.object(audio.sys, "platform", "win32")
        self.addCleanup(platform.stop)
        platform.start()
        subprocess_call = patch.object(audio.subprocess, "run")
        self.addCleanup(subprocess_call.stop)
        self.run = subprocess_call.start()

    def respond(self, payload):
        self.run.return_value = subprocess.CompletedProcess([], 0, json.dumps(payload), "")

    def test_inventory_reports_audio_and_bluetooth_connection_states(self):
        endpoints = [
            {"id": "speaker", "name": "Headphones", "direction": "playback",
             "state": "active", "default_roles": ["console", "multimedia"]},
            {"id": "mic", "name": "Headset microphone", "direction": "capture",
             "state": "unplugged", "default_roles": []},
        ]
        bluetooth = [
            {"id": "headphones", "name": "Headphones", "connection": "connected",
             "endpoint_ids": ["speaker"]},
            {"id": "headset", "name": "Headset", "connection": "disconnected",
             "endpoint_ids": ["mic"]},
            {"id": "earbuds", "name": "Earbuds", "connection": "unknown",
             "endpoint_ids": []},
        ]
        inventory = {"endpoints": endpoints, "bluetooth": bluetooth, "bluetooth_error": None}
        self.respond(inventory)
        self.assertEqual(audio.audio_status(), inventory)
        command = self.run.call_args.args[0]
        self.assertIn("-NoProfile", command)
        self.assertIn("-NonInteractive", command)
        self.assertIn("Get-PnpDevice -Class AudioEndpoint", command[-1])
        self.assertIn("GetDeviceSelectorFromPairingState($true)", command[-1])
        self.assertNotIn("shell", self.run.call_args.kwargs)

    def test_inventory_preserves_partial_results_and_query_error(self):
        self.respond({"endpoints": [], "bluetooth": [], "bluetooth_error": "WinRT unavailable"})
        self.assertEqual(audio.audio_status()["bluetooth_error"], "WinRT unavailable")
        self.respond({"endpoints": []})
        with self.assertRaisesRegex(audio.AudioError, "incomplete"):
            audio.audio_status()

    def test_switch_passes_id_as_data_and_selects_requested_roles(self):
        self.respond({"verified": True})
        endpoint = "device'; Write-Output unexpected #"
        cases = [
            ("playback", "default", "0", "0,1"),
            ("playback", "all", "0", "0,1,2"),
            ("capture", "communications", "1", "2"),
        ]
        for direction, role, flow, roles in cases:
            with self.subTest(direction=direction, role=role):
                audio.switch_default_device(endpoint, direction=direction, role=role)
                self.assertNotIn(endpoint, self.run.call_args.args[0][-1])
                environment = self.run.call_args.kwargs["env"]
                self.assertEqual(environment["RELAY_AUDIO_ENDPOINT"], endpoint)
                self.assertEqual(environment["RELAY_AUDIO_DIRECTION"], flow)
                self.assertEqual(environment["RELAY_AUDIO_ROLES"], roles)

    def test_switch_refuses_invalid_arguments_and_requires_verification(self):
        with self.assertRaises(ValueError):
            audio.switch_default_device("bad\0id")
        with self.assertRaises(ValueError):
            audio.switch_default_device("speaker", role="unknown")
        self.run.assert_not_called()
        self.respond({"verified": False})
        with self.assertRaisesRegex(audio.AudioError, "verify"):
            audio.switch_default_device("speaker")

    def test_switch_surfaces_windows_failures(self):
        self.run.side_effect = subprocess.CalledProcessError(
            1, [], stderr="Select an active endpoint in the requested direction."
        )
        with self.assertRaisesRegex(audio.AudioError, "active endpoint"):
            audio.switch_default_device("speaker")


class BriefingTests(unittest.TestCase):
    def test_morning_format_and_provider_context(self):
        now = datetime(2026, 12, 25, 8, 30, tzinfo=timezone(timedelta(hours=12)))
        diffs = Mock(return_value=["Review queued **printer** patch\nbefore merging"])
        providers = BriefingProviders(
            overnight_diffs=diffs,
            active_prints=lambda context: ["Printer one is at 75%"],
            spool_alerts=lambda context: ["Blue spool is low"],
            pending_tasks=lambda context: ["Order filament", "Clean the bed"],
            weather=lambda context: ["Snow this morning"],
            smart_home=lambda context: ["Garage door is closed"],
        )
        briefing = build_briefing(providers, as_of=now, items_per_section=1)
        self.assertEqual(diffs.call_args.args[0].period, "morning")
        self.assertEqual(diffs.call_args.args[0].as_of, now)
        self.assertEqual(briefing.markdown, (
            "# Morning briefing (2026-12-25)\n\n"
            "## Overnight changes\n- Review queued \\*\\*printer\\*\\* patch before merging\n\n"
            "## Active prints\n- Printer one is at 75%\n\n"
            "## Spool alerts\n- Blue spool is low\n\n"
            "## Pending tasks\n- Order filament\n- More items available.\n\n"
            "## Weather\n- Snow this morning\n\n"
            "## Smart home\n- Garage door is closed\n"
        ))
        self.assertEqual(briefing.voice_text, (
            "Good morning. Here's your briefing. Overnight changes. Review queued printer patch "
            "before merging. Active prints. Printer one is at 75%. Spool alerts. Blue spool is low. "
            "Pending tasks. Order filament. More items available. Weather. Snow this morning. "
            "Smart home. Garage door is closed."
        ))
        self.assertEqual(briefing.unavailable_sources, ())

    def test_evening_reports_failed_and_empty_sources_and_omits_unconfigured_sources(self):
        empty = Mock(return_value=[])
        offline = Mock(side_effect=OSError("private device address"))
        result = build_briefing(
            BriefingProviders(empty, offline, empty, empty), period="evening"
        )
        self.assertIn("# Evening briefing", result.markdown)
        self.assertIn("## Active prints\n- Source unavailable.", result.markdown)
        self.assertIn("No tasks pending.", result.voice_text)
        self.assertNotIn("Weather", result.markdown)
        self.assertNotIn("Smart home", result.voice_text)
        self.assertNotIn("private device address", result.markdown)
        self.assertEqual(result.unavailable_sources, ("active_prints",))


if __name__ == "__main__":
    unittest.main()
