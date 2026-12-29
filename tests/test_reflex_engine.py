"""Device reflexes with disposable profiles and synthetic telemetry."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import event_reflexes
from relay import Relay
from tests.test_access import ScriptedStudio


HOME = dict(home_assistant_url="http://127.0.0.1:8123", home_assistant_token="fixture-token")
PRINTER = dict(ip="192.168.1.50", serial="fixture", access_code="13572468")
RUNNING = dict(print_state="RUNNING", job_id="job-1")
COOLED = dict(print_state="FINISH", job_id="job-1", bed_temp_c=41, nozzle_temp_c=45)


class ReflexEngineTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "RelayPC"
        self.open()

    def open(self):
        self.core = Relay(self.root, ScriptedStudio())
        self.addCleanup(self.core.close)
        self.pc = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])

    def call(self, op, **body):
        return self.core.dispatch("event_reflexes", dict(op=op, **body), "desktop", self.pc)

    def save(self, **body):
        return self.call("save", settings=event_reflexes.DEFAULTS | body)

    def print_sample(self, sample, alerts=()):
        self.core.reflexes.observe_print(event_reflexes.settings(self.core), sample, alerts,
                                        options=HOME, printer=PRINTER)

    def test_print_pause_failure_and_runout_publish_only_once_per_transition(self):
        self.save(printer=True)
        self.print_sample(RUNNING)
        paused = RUNNING | {"print_state": "PAUSE"}
        self.print_sample(paused, [{"id": "runout", "kind": "ams_runout", "message": "Filament ran out."}])
        self.print_sample(paused, [{"id": "runout", "kind": "ams_runout", "message": "Filament ran out."}])
        self.print_sample(RUNNING | {"print_state": "FAILED"})
        self.assertEqual([n["label"] for n in self.core.reflexes.view(True)],
                         ["Print failed", "Filament runout", "Print paused"])

    def test_scene_waits_for_known_cooldown_and_requires_one_pc_approval(self):
        self.save(printer=True, finish_scene="scene.workshop_idle")
        self.print_sample(RUNNING)
        self.print_sample(COOLED | {"nozzle_temp_c": 90})
        self.assertEqual([n["label"] for n in self.core.reflexes.view()], ["Print finished"])
        self.print_sample(COOLED)
        self.print_sample(COOLED)
        ready, _ = self.core.reflexes.view()
        self.assertEqual(ready["label"], "Print cooled")
        paired = self.core.reflexes.view(True)
        self.assertFalse(paired[0]["action"])
        self.assertNotIn("fixture-token", json.dumps(paired))
        with (mock.patch("reflex_engine.connection", return_value=HOME),
              mock.patch("orchestrator.bridge_settings", return_value=PRINTER),
              mock.patch("orchestrator.bridge_action", return_value={"telemetry": COOLED}) as call):
            call.assert_not_called()
            self.call("approve", id=ready["id"])
            with self.assertRaisesRegex(ValueError, "expired"):
                self.call("approve", id=ready["id"])
        self.assertEqual(call.call_args_list, [
            mock.call(self.core, "bambu_printer_bridge", {"action": "status"}),
            mock.call(self.core, "google_home_bridge", {"action": "service", "service": "scene.turn_on",
                      "data": {"entity_id": "scene.workshop_idle"}}, confirmed=True),
        ])

    def test_new_job_or_disconnected_sensors_cannot_act_on_old_cooldown(self):
        self.save(printer=True, finish_scene="scene.workshop_idle")
        self.print_sample(RUNNING)
        self.print_sample(COOLED | {"job_id": "different"})
        self.assertFalse(any(n["action"] for n in self.core.reflexes.view()))
        self.print_sample(RUNNING)
        self.print_sample(COOLED | {"bed_temp_c": None})
        self.assertFalse(any(n["action"] for n in self.core.reflexes.view()))
        self.print_sample(COOLED)
        ready = self.core.reflexes.view()[0]
        with (mock.patch("reflex_engine.connection", return_value=HOME),
              mock.patch("orchestrator.bridge_settings", return_value=PRINTER),
              mock.patch("orchestrator.bridge_action", return_value={"telemetry": COOLED | {"job_id":"different"}}) as call):
            with self.assertRaisesRegex(ValueError, "original print"):
                self.call("approve", id=ready["id"])
            call.assert_called_once()

    def test_device_configuration_persists_but_restart_discards_reviews_and_baselines(self):
        self.save(home_entity="binary_sensor.workshop", home_scene="scene.welcome")
        with (mock.patch("reflex_engine.connection", return_value=HOME),
              mock.patch("reflex_engine.read_state", side_effect=["off", "on", "on"])):
            event_reflexes.poll(self.core)
            event_reflexes.poll(self.core)
            event = self.core.reflexes.view()[0]
            self.assertEqual(event["action"], "Run scene.welcome")
            self.assertNotIn("workshop", str(self.core.reflexes.view(True)))
            self.core.close()
            self.open()
            self.assertEqual(self.call("settings")["home_scene"], "scene.welcome")
            with self.assertRaisesRegex(ValueError, "expired"):
                self.call("approve", id=event["id"])
            event_reflexes.poll(self.core)
            self.assertFalse(self.core.reflexes.view())

    def test_home_review_is_bound_to_the_observed_state_and_connection(self):
        self.save(home_entity="sensor.temperature", home_scene="scene.alert")
        with (mock.patch("reflex_engine.connection", return_value=HOME),
              mock.patch("reflex_engine.read_state", side_effect=["20", "22", "24"]),
              mock.patch("orchestrator.bridge_action") as call):
            event_reflexes.poll(self.core)
            event_reflexes.poll(self.core)
            event = self.core.reflexes.view()[0]
            with self.assertRaisesRegex(ValueError, "changed again"):
                self.call("approve", id=event["id"])
            call.assert_not_called()
        self.assertFalse(any(n["action"] for n in self.core.reflexes.view()))

    def test_settings_disallow_arbitrary_service_calls(self):
        for body in (dict(home_scene="scene.example"), dict(finish_scene="scene.example"),
                     dict(home_entity="sensor.example", home_scene="switch.turn_off"),
                     dict(home_entity="http://127.0.0.1/")):
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.save(**body)
