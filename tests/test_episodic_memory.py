from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from checked_planning import select_tools
import episodic_memory
from orchestrator import UtilityRouting
from relay import Relay
from tests.test_access import ScriptedStudio


class EpisodicTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.relay = Relay(directory, ScriptedStudio())
        self.addCleanup(self.relay.close)
        self.owner = self.relay.auth("desktop", self.relay.login("desktop", self.relay.pin)["token"])
        self.relay.persist("model", "synthetic")

    def fixture(self, prompt, answer="The verified workshop decision.", **result):
        ticket = self.relay.submit({"mode": "chat", "prompt": prompt}, self.owner)
        self.relay.update(ticket["id"], state="done", answer=answer, **result)
        return ticket

    def authorize(self, state="on", cross=False, excluded=()):
        return self.operation("save", state=state, cross_project=cross, excluded=list(excluded))

    def operation(self, op, **arguments):
        workspace = self.relay.home(True, self.owner)["workspace"]
        actor = self.owner | {"_space": workspace["project"], "_version": workspace["version"]}
        return episodic_memory.dispatch(self.relay, actor, True, workspace["project"], {"op": op, **arguments})

    def test_opt_in_pause_clear_and_deletion(self):
        before = self.fixture("Private before enabling")
        with self.assertRaisesRegex(ValueError, "Enable episodic memory"):
            self.operation("search", query="", cross_project=False)
        self.authorize()
        tracked = self.fixture("Track this workshop decision")
        self.authorize("paused")
        self.fixture("Private while paused")
        result = self.operation("search", query="", cross_project=False)["matches"]
        self.assertEqual([item["id"] for item in result], [tracked["id"]])
        self.relay.dispatch("remove_topic", {"topic": tracked["topic"]}, "desktop", self.owner)
        self.assertFalse(self.operation("search", query="", cross_project=False)["matches"])
        self.authorize()
        self.fixture("Traced then cleared")
        self.operation("clear")
        self.assertFalse(self.operation("search", query="", cross_project=False)["matches"])
        self.assertEqual(self.relay.job(before["id"])["state"], "done")

    def test_revalidates_the_original_artifact_and_uses_saved_source_links(self):
        self.authorize()
        raw = b"fixture artifact"
        output = self.relay.desk.store("Verified.txt", raw)
        self.relay.register_artifact(output, "owner", sha256(raw).hexdigest())
        metadata = {"webEvidence": [
            {"url": "https://example.org/research", "title": "Fixture source", "kind": "page",
             "snippet": "Verified fixture passage", "accessed": "2026-12-26"}]}
        self.fixture("TPU workshop evidence", output=output, context=json.dumps(metadata))
        result, = self.operation("search", query="TPU", cross_project=False)["matches"]
        self.assertEqual(result["artifact"], output)
        self.assertEqual(result["sources"][0]["kind"], "page")
        (self.relay.desk.files / output).write_bytes(b"manually replaced bytes")
        result, = self.operation("search", query="TPU", cross_project=False)["matches"]
        self.assertIsNone(result["artifact"])
        self.assertEqual(result["sources"][0]["url"], "https://example.org/research")

    def test_cross_project_is_explicit_and_exclusions_remove_receipts(self):
        self.authorize()
        maker = self.relay.dispatch("spaces", {"op": "create", "version": 0, "name": "Workshop"},
                                    "desktop", self.owner)
        maker_actor = self.owner | {"_space": maker["project"], "_version": maker["version"]}
        ticket = self.relay.submit({"mode": "chat", "prompt": "TPU nozzle decision"}, maker_actor)
        self.relay.update(ticket["id"], state="done", answer="The flexible filament looked good.")
        self.relay.dispatch("spaces", {"op": "select", "version": maker["version"], "project": "owner"},
                            "desktop", self.owner)
        self.assertFalse(self.operation("search", query="TPU", cross_project=False)["matches"])
        with self.assertRaisesRegex(ValueError, "Enable cross-project"):
            self.operation("search", query="TPU", cross_project=True)
        self.authorize(cross=True)
        result, = self.operation("search", query="TPU", cross_project=True)["matches"]
        self.assertEqual(result["projectName"], "Workshop")
        self.authorize(cross=True, excluded=[maker["project"]])
        self.authorize(cross=True)
        self.assertFalse(self.operation("search", query="TPU", cross_project=True)["matches"])

    def test_indirect_model_recall_prefers_recorded_success_and_keeps_provenance(self):
        self.authorize()
        self.operation("print", label="Blue fixture", material="TPU", nozzle_c=225, bed_c=45,
                       outcome="passed", notes="Exterior spool, acceptable finish.")
        self.operation("print", label="Red fixture", material="TPU", nozzle_c=210, bed_c=45,
                       outcome="failed", notes="Layer separation.")
        running = dict(job_id="123", job_name="Gray fixture", nozzle_target_c=226, bed_target_c=44, current_tray=0,
                       ams_trays=[dict(ams_id="0", tray_id="0", filament_type="TPU")])
        episodic_memory.record_printer(self.relay, running, {"job_id":"123", "print_state":"FINISH"})
        prompt = "What settings worked best last time I printed TPU?"
        def classify(rules, inputs, schema):
            self.assertEqual(inputs["request"], prompt)
            self.assertIn("episodic_recall", inputs["available"])
            return json.dumps({"t": "episodic_recall", "a": {"query": "TPU"}})

        steps, continued = select_tools(prompt, "", classify, names=("episodic_recall", "library"), route_pass=1)
        self.assertFalse(continued)
        with mock.patch("orchestrator._utility_steps", return_value=UtilityRouting(steps)):
            ticket = self.relay.dispatch("submit", {"mode": "chat", "autoRoute": True, "prompt": prompt},
                                         "desktop", self.owner)
        self.assertTrue(self.relay.process_one())
        answer = self.relay.job(ticket["id"])["answer"]
        self.assertLess(answer.index("226 °C"), answer.index("210 °C"))
        self.assertIn("P1S telemetry receipt", answer)
        self.assertIn("PC user entry receipt", answer)
        self.assertFalse(self.relay.one("SELECT 1 FROM episodic_jobs WHERE job=?", ticket["id"]))
