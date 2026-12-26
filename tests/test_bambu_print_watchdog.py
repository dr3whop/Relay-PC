from datetime import datetime
import json
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from bambu_print_watchdog import PrintWatchdog
from bambu_printer_bridge import BambuPrinterError, build_command, parse_telemetry
from checked_planning import select_tools
from orchestrator import UtilityRouting, bridge_action, briefing_snapshot
from relay import Relay
from tests.test_access import ScriptedStudio


def snapshot(state="RUNNING", nozzle=220, bed=60, nozzle_target=220, bed_target=60, code=0):
    return parse_telemetry({"print": {
        "gcode_state": state, "subtask_name": "personal-print-file.3mf",
        "nozzle_temper": nozzle, "bed_temper": bed, "nozzle_target_temper": nozzle_target,
        "bed_target_temper": bed_target, "print_error": code,
    }})


class PrintWatchdogTests(TestCase):
    def test_temperature_drop_needs_stable_target_and_two_readings(self):
        watch = PrintWatchdog()
        watch.observe(snapshot(nozzle=185, bed=39))
        watch.observe(snapshot(nozzle=186, bed=41))
        self.assertFalse(watch.view()["alerts"])
        watch.observe(snapshot())
        watch.observe(snapshot(nozzle=202, bed=48))
        self.assertFalse(watch.view()["alerts"])
        watch.observe(snapshot(nozzle=201, bed=47))
        alerts = watch.view()["alerts"]
        self.assertEqual([a["kind"] for a in alerts], ["nozzle_cold", "bed_cold"])
        watch.observe(snapshot(nozzle=200, bed=46))
        self.assertEqual(watch.view()["alerts"], alerts)
        watch.observe(snapshot(nozzle=200, bed=46, nozzle_target=195, bed_target=45))
        self.assertFalse(watch.view()["alerts"])

    def test_error_categories_and_normal_pause(self):
        watch = PrintWatchdog()
        watch.observe(snapshot("PAUSE", code="07008011"))
        self.assertEqual(watch.view()["alerts"][0]["kind"], "ams_runout")
        watch.observe(snapshot("PAUSE", code=0x07018006))
        self.assertEqual(watch.view()["alerts"][0]["kind"], "ams_feed")
        watch.observe(snapshot("PAUSE", code=0x030080FF))
        self.assertEqual(watch.view()["alerts"][0]["kind"], "paused_error")
        watch.observe(snapshot("PAUSE"))
        self.assertFalse(watch.view()["alerts"])

    def test_diagnosis_routes_to_log_and_nozzle_advisors_and_briefing(self):
        relay = Relay(self.enterContext(TemporaryDirectory()), ScriptedStudio())
        self.addCleanup(relay.close)
        relay.persist("model", "synthetic")
        owner = relay.auth("desktop", relay.login("desktop", relay.pin)["token"])
        relay.print_watchdog.observe(snapshot("PAUSE", code=0x07008006))
        prompt = "Explain why my P1S stopped feeding and give me a baseline for PLA."

        def route(core, model, text, context, names, stopped):
            def classify(rules, inputs, response):
                self.assertIn("diagnose", rules)
                self.assertEqual(text, prompt)
                return json.dumps({"t":"bambu_printer_bridge", "a":{"action":"diagnose","material":"PLA"}})
            steps, continued = select_tools(text, context, classify, route_pass=1, names=names)
            return UtilityRouting(steps, continued=continued)

        with mock.patch("orchestrator._utility_steps", side_effect=route), mock.patch(
                "bambu_printer_bridge.BambuPrinterBridge.send_command") as control:
            ticket = relay.dispatch("submit", {"mode":"chat", "autoRoute":True,"prompt":prompt},
                                    "desktop", owner)
            self.assertTrue(relay.process_one())
            control.assert_not_called()
        answer = relay.job(ticket["id"])["answer"]
        self.assertIn("07008006", answer)
        self.assertIn("0.4 mm", answer)
        recap = briefing_snapshot(relay, "morning", as_of=datetime(2026, 12, 26, 8))
        self.assertIn("## Print watchdog", recap["markdown"])
        self.assertIn("filament feed failure", recap["markdown"])
        self.assertIsNone(relay.home(False)["printWatchdog"])
        paired = relay.home(False, {"id":"paired-session"})["printWatchdog"]
        self.assertEqual(set(paired["alerts"][0]), {"id", "message"})
        self.assertNotIn("personal-print-file", str(paired))

    def test_pause_requires_confirmation_before_transport(self):
        with self.assertRaisesRegex(BambuPrinterError, "confirm=True"):
            build_command("pause")
        self.assertEqual(build_command("pause", confirm=True)["print"]["command"], "pause")
        relay = Relay(self.enterContext(TemporaryDirectory()), ScriptedStudio())
        self.addCleanup(relay.close)
        with mock.patch("bambu_printer_bridge.BambuPrinterBridge.send_command") as send:
            self.assertEqual(bridge_action(relay,"bambu_printer_bridge",{"action":"pause"})["status"],"review")
            send.assert_not_called()
            bridge_action(relay,"bambu_printer_bridge",{"action":"pause"},confirmed=True)
            send.assert_called_once_with("pause",confirm=True)
