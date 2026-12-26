import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from checked_planning import select_tools
import event_reflexes
from orchestrator import UtilityRouting
from relay import Relay
from tests.test_access import ScriptedStudio


class EventReflexTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.core = Relay(self.root / "profile", ScriptedStudio())
        self.addCleanup(self.core.close)
        self.owner = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])
        self.core.persist("model", "synthetic")

    def save(self, **changes):
        self.call({"op": "save", "settings": event_reflexes.DEFAULTS | changes})

    def call(self, request, *, session=None, scope="desktop"):
        return self.core.dispatch("event_reflexes", request, scope, session or self.owner)

    def test_stable_file_queues_one_move_and_paired_feed_hides_private_name(self):
        folder = self.root / "Watch"
        folder.mkdir()
        destination = folder / "Reviewed"
        destination.mkdir()
        (folder / "existing.pdf").write_bytes(b"%PDF-1.4")
        self.save(folder=str(folder), organize=True)
        event_reflexes.poll(self.core)
        source = folder / "private invoice.pdf"
        source.write_bytes(b"%PDF-1.4")
        event_reflexes.poll(self.core)
        self.assertFalse(self.core.reflexes.view())
        event_reflexes.poll(self.core)
        event_reflexes.poll(self.core)
        notice, = self.core.home(True, self.owner)["reflexNotices"]
        self.assertEqual(notice["action"], "Move to Reviewed")
        self.assertTrue(source.exists())
        self.assertFalse((destination / source.name).exists())

        origin = "https://relay.example.ts.net"
        pair = self.core.dispatch("pair", {"origin": origin}, "desktop", self.owner)
        scope = origin + "|phone"
        phone = self.core.auth(scope, self.core.login(scope, pair["code"], "iPhone Safari")["token"])
        paired, = self.core.home(False, phone)["reflexNotices"]
        self.assertNotIn("invoice", paired["message"])
        self.assertEqual(paired["action"], "")
        approve = {"op": "approve", "id": notice["id"]}
        with self.assertRaisesRegex(ValueError, "on the PC"):
            self.call(approve, session=phone, scope=scope)
        self.call(approve)
        self.assertFalse(source.exists())
        self.assertEqual((destination / source.name).read_bytes(), b"%PDF-1.4")
        with self.assertRaisesRegex(ValueError, "expired"):
            self.call(approve)

    def test_service_transition_is_read_only_until_confirmation_and_can_be_dismissed(self):
        self.save(service="lm_studio", announce=True)
        up = {"ok": True, "status": 200}
        down = {"ok": False, "status": None}
        with mock.patch("api_workbench.probe_local_endpoint", side_effect=[up, down, down, up, down, down]), \
             mock.patch("orchestrator.bridge_action") as action:
            event_reflexes.poll(self.core)
            event_reflexes.poll(self.core)
            event_reflexes.poll(self.core)
            notice, = self.core.reflexes.view()
            self.assertEqual(notice["action"], "Announce outage")
            self.call({"op": "dismiss", "id": notice["id"]})
            action.assert_not_called()

            event_reflexes.poll(self.core)
            event_reflexes.poll(self.core)
            outage = self.core.reflexes.view()[0]
            self.call({"op": "approve", "id": outage["id"]})
            action.assert_called_once_with(self.core, "google_home_bridge", {
                "action": "assistant", "command": "Broadcast Relay noticed that LM Studio is unavailable."
            }, confirmed=True)

    def test_print_finish_and_alert_require_the_same_live_print_for_pause(self):
        self.save(printer=True, pause=True)
        config = event_reflexes.settings(self.core)
        running = {"print_state": "RUNNING", "job_id": "123"}
        alert = {"id": "fixture-alert", "message": "A temperature alert was detected."}
        self.core.reflexes.observe_print(config, running, [alert])
        self.core.reflexes.observe_print(config, running, [alert])
        review, = self.core.reflexes.view()
        self.assertEqual(review["action"], "Pause this print")
        with mock.patch.object(self.core.print_watchdog, "view", return_value={"alerts": [alert]}), \
             mock.patch("orchestrator.bridge_action", return_value={
                 "telemetry": {"print_state": "RUNNING", "job_id": "456"}}) as action:
            with self.assertRaisesRegex(ValueError, "original print"):
                self.call({"op": "approve", "id": review["id"]})
            action.assert_called_once_with(self.core, "bambu_printer_bridge", {"action": "status"})
        self.core.reflexes.observe_print(config, {"print_state": "FINISH"}, [])
        self.core.reflexes.observe_print(config, {"print_state": "FINISH"}, [])
        finish, = self.core.reflexes.view()
        self.assertEqual(finish["label"], "Print finished")
        self.assertEqual(finish["action"], "")

    def test_indirect_chat_intent_selects_read_only_status(self):
        prompt = "Catch me up on what happened in the workshop since I left."
        response = [{"tool": "event_reflexes", "arguments": {}}]
        def classify(rules, inputs, schema):
            self.assertIn("event_reflexes", inputs["available"])
            self.assertEqual(inputs["request"], prompt)
            return json.dumps({"t": "event_reflexes"})

        steps, continued = select_tools(prompt, "", classify,
                                        names=("event_reflexes", "scheduled_briefing"), route_pass=1)
        self.assertFalse(continued)
        self.assertEqual(tuple(steps), tuple(response))
        self.core.reflexes.emit("Print finished", "Fixture print finished.", "A print finished.")
        with mock.patch("orchestrator._utility_steps", return_value=UtilityRouting(tuple(steps))):
            ticket = self.core.dispatch("submit", {"mode": "chat", "autoRoute": True, "prompt": prompt},
                                        "desktop", self.owner)
        self.assertTrue(self.core.process_one())
        job = self.core.job(ticket["id"])
        self.assertEqual(job["state"], "done", job["error"])
        self.assertIn("Fixture print finished.", job["answer"])
