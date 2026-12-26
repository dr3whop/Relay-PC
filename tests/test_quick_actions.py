import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from checked_planning import select_tools
from orchestrator import UtilityRouting
from relay import Relay
from tests.test_access import ScriptedStudio


class QuickActionsTests(TestCase):
    def setUp(self):
        self.folder = self.enterContext(TemporaryDirectory())
        self.core = Relay(self.folder, ScriptedStudio())
        self.addCleanup(self.core.close)
        self.core.persist("model", "synthetic")
        self.owner = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])
        self.phone = self.pair("phone-one")
        self.other = self.pair("phone-two")

    def pair(self, device):
        origin = "https://relay.example.ts.net"
        ticket = self.core.dispatch("pair", {"origin": origin}, "desktop", self.owner)
        scope = origin + "|" + device
        token = self.core.login(scope, ticket["code"], "iPhone Safari")["token"]
        return self.core.auth(scope, token)

    def run_action(self, session, body):
        scope = "desktop" if session == self.owner else "paired"
        return self.core.dispatch("quick_actions", body, scope, session)

    def test_paired_device_can_request_but_only_personal_pc_can_confirm_once(self):
        with mock.patch("orchestrator.bridge_action", return_value={"verified": True}) as apply:
            request = self.run_action(self.phone, {"op": "request", "kind": "audio", "value": "Desk speakers"})
            self.assertEqual(self.run_action(self.other, {"op": "list"})["reviews"], [])
            self.assertEqual(self.run_action(self.phone, {"op": "list"})["reviews"], [request])
            claim = {"op": "confirm", "id": request["id"]}
            with self.assertRaisesRegex(ValueError, "Review changes on the PC"):
                self.run_action(self.phone, claim)
            apply.assert_not_called()
            self.assertEqual(self.run_action(self.owner, claim)["state"], "done")
            with self.assertRaisesRegex(ValueError, "expired or changed"):
                self.run_action(self.owner, claim)
            apply.assert_called_once_with(self.core, "bluetooth_audio_switcher",
                                         {"action": "switch", "device": "Desk speakers", "direction": "playback"},
                                         confirmed=True)

    def test_revoked_pair_cannot_leave_an_executable_request(self):
        req = self.run_action(self.phone, {"op": "request", "kind": "announce", "value": "Lunch is ready"})
        self.core.dispatch("revoke", {"id": self.phone["id"]}, "desktop", self.owner)
        with self.assertRaisesRegex(ValueError, "requesting Relay session ended"):
            self.run_action(self.owner, {"op": "confirm", "id": req["id"]})

    def test_saved_desktop_requests_prepare_scoped_drafts(self):
        self.core.sql("INSERT INTO desktop_macros(name,steps) VALUES(?,?)", "Daily", "[]")
        with mock.patch.dict("os.environ", {"LOCALAPPDATA": self.folder}):
            from desktop_navigation import _preset_path
            target = _preset_path("Morning")
            target.parent.mkdir(parents=True)
            target.write_text("[]", encoding="utf-8")
            for kind, name, command in (("macro", "Daily", "run macro Daily"),
                                        ("layout", "Morning", "apply workspace preset Morning")):
                with self.subTest(kind=kind):
                    request = self.run_action(self.phone, {"op":"request","kind":kind,"value":name})
                    result = self.run_action(self.owner, {"op":"confirm","id":request["id"]})
                    self.assertEqual(result["desktop_prompt"], command)
                    self.assertEqual(result["state"], "opened")
        self.assertFalse(self.core.many("SELECT id FROM jobs"))

    def test_paired_status_contains_no_endpoint_names_or_printer_job_names(self):
        with mock.patch("orchestrator.bridge_action") as status:
            status.return_value = {"endpoints": [{"name":"Private speaker","direction":"playback","state":"active"}],
                                   "bluetooth": [{"name":"Private Bluetooth"}]}
            result = self.run_action(self.phone,{"op":"status","tile":"bluetooth"})
            self.assertNotIn("Private", str(result))
            self.assertEqual(status.call_args.args[-1], {"action": "status"})
            status.return_value = {"configured": True, "telemetry":{"print_state":"RUNNING","job_name":"Private part"}}
            result = self.run_action(self.phone,{"op":"status","tile":"printer"})
            self.assertIn("running", result["message"])
            self.assertNotIn("Private", str(result))

    def test_natural_pc_chat_routes_to_read_only_review_count(self):
        self.run_action(self.phone, {"op":"request","kind":"macro","value":"Daily"})
        prompt = "How many things from the quick-action drawer are waiting on me at the PC?"

        def route(core, model, message, context, names, stopped):
            def classify(rules, inputs, response):
                self.assertIn("quick_action_deck", inputs["available"])
                self.assertEqual(inputs["request"], prompt)
                return json.dumps({"t":"quick_action_deck"})
            steps, continued = select_tools(message, context, classify, names=names, route_pass=1)
            return UtilityRouting(steps, continued=continued)

        with mock.patch("orchestrator._utility_steps", side_effect=route):
            result = self.core.dispatch("submit", {"mode":"chat","autoRoute":True,"prompt":prompt},
                                        "desktop", self.owner)
            self.assertTrue(self.core.process_one())
        self.assertIn("1 pending PC review", self.core.job(result["id"])["answer"])
        self.assertEqual(self.run_action(self.phone, {"op":"list"})["reviews"][0]["state"], "pending")
