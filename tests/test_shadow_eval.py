from itertools import count
import json
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from checked_planning import select_tools
from orchestrator import UtilityRouting
from relay import Relay
from self_test_runner import SHADOW_CASES, replay_routes
from source_improvements import Controller
from tests.test_access import ScriptedStudio


class ShadowTests(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.relay = Relay(folder, ScriptedStudio())
        self.addCleanup(self.relay.close)
        self.owner = self.relay.auth("desktop", self.relay.login("desktop", self.relay.pin)["token"])
        self.relay.studio.primary_model = "fixture-model"
        self.relay.persist("model", "fixture-model")

    def test_uses_normal_selector_without_running_handlers_and_counts_dropped_step(self):
        answers = [([], False)]  # warmup
        changed = "diagnostics-chain"
        for name, _, expected in SHADOW_CASES:
            selected = expected[:1] if name == changed else expected
            answers.append((tuple(dict(tool=tool, arguments={}) for tool in selected), False))
        clock = count(0, .001)
        with mock.patch("orchestrator._classify_utility", side_effect=answers) as classify, \
             mock.patch("orchestrator.execute_utility") as execute, \
             mock.patch("time.perf_counter", side_effect=lambda: next(clock)):
            report = replay_routes(self.relay.studio, "fixture-model", cancelled=lambda: False)
        self.assertEqual(classify.call_count, len(SHADOW_CASES)+1)
        execute.assert_not_called()
        self.assertEqual(report["passed"], len(SHADOW_CASES)-1)
        self.assertEqual(report["completedChains"], report["chains"]-1)
        self.assertEqual(report["p95Milliseconds"], 1)
        row=next(row for row in report["cases"] if row["id"]==changed)
        self.assertEqual(row["actual"], ["pc_health"])
        self.assertNotIn("prompt", row)

    def test_automatic_drift_uses_existing_review_queue_and_stores_previous_metrics(self):
        report = {
            "model": "fixture-model", "cases": [{"id": "service-read", "expected": ["service_probe"],
                "actual": [], "outcome": "different", "milliseconds": 111}],
            "passed": 0, "total": 1, "completedChains": 0, "chains": 0, "p95Milliseconds": 111,
        }
        self.relay.improvements = mock.Mock()
        previous = report | {"model": "previous-model", "cases": [], "passed": 1, "completed": 1}
        self.relay.persist("shadow.latest", json.dumps(previous))
        with mock.patch("self_test_runner.replay_routes", return_value=report):
            self.relay.shadow_eval._run(self.owner, "fixture-model")
        receipt = self.relay.shadow_eval.view()
        self.assertEqual(receipt["state"], "complete")
        self.assertEqual(receipt["report"]["previous"]["model"], "previous-model")
        self.relay.improvements.queue_shadow_review.assert_called_once()
        controller = object.__new__(Controller)
        controller.core = self.relay
        controller.queue_routing_review = mock.Mock()
        controller.queue_shadow_review(self.owner, receipt["report"])
        self.assertEqual(controller.queue_routing_review.call_args.kwargs, {"model": "fixture-model"})
        focus = controller.queue_routing_review.call_args.args[1]
        self.assertIn("checked_planning.py", focus)
        self.assertIn("service-read expected service_probe", focus)

    def test_natural_status_request_uses_read_only_route(self):
        prompt = "How did the active model handle the last synthetic routing replay?"

        def classify(rules, inputs, schema):
            self.assertEqual(inputs["request"], prompt)
            self.assertIn("shadow_eval_status", inputs["available"])
            return json.dumps({"t":"shadow_eval_status"})

        steps, continued = select_tools(prompt, "", classify, names=("shadow_eval_status", "self_test_runner"), route_pass=1)
        self.assertFalse(continued)
        with mock.patch("orchestrator._utility_steps", return_value=UtilityRouting(steps)):
            ticket = self.relay.dispatch("submit", {"mode":"chat","prompt":prompt,"autoRoute":True}, "desktop", self.owner)
        self.assertTrue(self.relay.process_one())
        job = self.relay.job(ticket["id"])
        self.assertEqual(job["state"], "done", job["error"])
        self.assertIn("Shadow replay status", job["answer"])
        self.assertIsNone(self.relay.shadow_eval.task)
