from tempfile import TemporaryDirectory
from unittest import TestCase, mock
from contextlib import closing, nullcontext
import json
import checked_planning as timing
from relay import Relay
from tests.test_access import ScriptedStudio
from tools.evaluate import CASES, score


class PackPriceTests(TestCase):
    prompt = ("I need exactly 53 pieces. Packs of 8 cost $19, packs of 5 cost $13, and singles cost $4. "
              "Which mix minimizes the price? Show the quantities and total.")

    def test_exact_mix_and_baseline(self):
        answer = timing.calculate(self.prompt)
        self.assertIn("$127.", answer)
        self.assertIn("6 packs of 8 + 1 pack of 5", answer)
        self.assertTrue(score("01", timing.calculate(CASES["01"][1])))
        self.assertEqual(timing.calculate(CASES["01"][1]+" Return only the total."), "$86")
        self.assertIn("No combination", timing.calculate(self.prompt.replace("53", "7").replace(", and singles cost $4", "")))

    def test_against_enumerated_purchases(self):
        for n in range(1, 60):
            prompt = (f"I need exactly {n} parts. Singles cost $0.90, 3-packs cost $2.25 and "
                      "packs of 7 cost $4.10. Find the lowest cost. Give only the total.")
            cents = min(410*a + 225*b + 90*(n-7*a-3*b)
                        for a in range(n//7+1) for b in range((n-7*a)//3+1))
            expected = "$" + str(cents//100) + (f".{cents%100:02d}" if cents%100 else "")
            self.assertEqual(timing.calculate(prompt), expected)

    def test_chat_pack_prices_can_use_dollars_and_bucks(self):
        prompt = "i need 7 brackets. singles are 13 bucks or packs of 4 are 47. cheapest way to buy em?"
        self.assertEqual(timing.calculate(prompt), "Lowest cost for exactly 7 brackets is $86. 1 pack of 4 + 3 singles.")
        self.assertIsNone(timing.calculate(prompt.replace(" bucks", "")))
        self.assertIsNone(timing.calculate(prompt + " Place the order."))

    def test_unsupported_or_additional_instructions(self):
        for bad in (self.prompt + " Save it.", self.prompt.replace("53", "10000"),
                    self.prompt.replace("$19", "$19.001"), self.prompt.replace("5 cost", "8 cost"),
                    self.prompt.replace("exactly", "at least"), self.prompt.replace("8 cost", "8.5 cost"),
                    self.prompt.replace("$4.", "$4 with tax."), CASES["01"][1].replace("$47", "$20")):
            self.assertIsNone(timing.calculate(bad), bad)

    def test_queue_skips_inference(self):
        with TemporaryDirectory() as folder, closing(Relay(folder, ScriptedStudio())) as core:
            pc = core.auth("desktop", core.login("desktop", core.pin)["token"])
            ref = core.submit(dict(mode="chat", prompt=self.prompt), pc)
            self.assertTrue(core.process_one())
            job = core.job(ref["id"])
            self.assertEqual(job["state"], "done", job["error"])
            self.assertNotIn("handoff", job["context"])
            self.assertIn("$127.", job["answer"])
            self.assertFalse(core.studio.requests)


class WorkPlanningTests(TestCase):
    def test_baseline_and_unseen_durations(self):
        prompt = CASES["02"][1]
        self.assertTrue(score("02", timing.calculate(prompt)))
        for a, b, c, n, expected in ((15,9,27,2,27), (5,13,7,1,25), (9,11,8,2,20), (1,1,1,3,2)):
            request = (f"Job Top takes {a} minutes. Seal depends on Top and takes {b} min. "
                       f"Dry is independent and takes {c} min. {n} workers can run jobs in parallel. "
                       "What is the earliest finish time?")
            answer = timing.calculate(request)
            self.assertIn(f"Earliest finish is {expected} minutes.", answer)
            self.assertIn("after TOP finishes",answer)

    def test_halfway_ready_worker_cannot_override_a_dependency(self):
        jobs = dict(a=(20,None), b=(15,'a'), c=(10,None))
        self.assertFalse(timing._valid(dict(a=(0,0,20),b=(1,10,25),c=(1,0,10)),2,jobs))
        self.assertFalse(timing._valid(dict(a=(0,0,20),b=(0,20,35),c=(0,0,10)),2,jobs))
        self.assertTrue(timing._valid(timing._solve(2,jobs),2,jobs))

    def test_worker_capacity_can_determine_optimum(self):
        jobs=dict(p=(8,None),q=(7,None),r=(6,None),s=(5,None),t=(4,None))
        plan=timing._solve(2,jobs)
        self.assertTrue(timing._valid(plan,2,jobs))
        self.assertEqual(max(v[2] for v in plan.values()),15)

    def test_missing_or_circular_prerequisites_and_unsupported_requests(self):
        end=" Two workers can run jobs concurrently. Earliest finish?"
        self.assertIn("missing", timing.calculate("B needs A and takes 5 min."+end))
        self.assertIn("cycle", timing.calculate("B needs A and takes 5 min. A needs B and takes 2 min."+end))
        for prompt in ("A takes 1 min. A takes 2 min.", "A takes 0 min.", "B needs A or C and takes 10 min.",
                       "A takes ten hours.", "A takes 2 min. Open a window."):
            self.assertIsNone(timing.calculate(prompt+end))
        self.assertIsNone(timing.calculate(CASES["02"][1]+" Save the report."))

    def test_both_relay_modes_finish_without_executing_jobs_or_using_tools(self):
        with TemporaryDirectory() as folder, closing(Relay(folder,ScriptedStudio())) as core:
            pc = core.auth("desktop",core.login("desktop",core.pin)["token"])
            for mode in ("chat","agent"):
                ref=core.submit(dict(mode=mode,prompt=CASES["02"][1]),pc)
                self.assertTrue(core.process_one())
                row=core.job(ref["id"])
                self.assertEqual(row["state"],"done",row["error"])
                self.assertTrue(score("02",row["answer"]))
                self.assertIsNone(row["plan"])
            self.assertFalse(core.studio.requests)
            self.assertFalse(core.desk.listing())

class SemanticRoutingTests(TestCase):
    def setUp(self):
        from model import ORA, Studio

        self.ora = ORA
        self.client = Studio()
        self.infer = self.enterContext(mock.patch.object(self.client, "_intent_response"))
        self.catalog = self.enterContext(mock.patch.object(self.client, "routing_catalog"))

    @staticmethod
    def completion(decision):
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(decision)}}]}

    def route(self, *outputs, names=("video", "music", "weather", "bambu_printer_bridge")):
        from orchestrator import _route_utility

        self.infer.side_effect = [self.completion(value) for value in outputs]
        return _route_utility(self.client, "qwen3.5-9b", "What should I do with this?", "",
                              names, lambda: False)

    def test_fast_pass_exits_on_chat_and_on_a_match_with_missing_or_complete_arguments(self):
        from capability_registry import compact_capability_manifest

        for output in ({"t": "chat"}, {"t": "video"}, {"t": "music", "a": {"concept": "country living"}}):
            with self.subTest(output=output):
                self.infer.reset_mock()
                result = self.route(output)
                self.assertEqual(result.pass_number, 1)
                self.infer.assert_called_once()
                self.catalog.assert_not_called()
                endpoint, payload, *_ = self.infer.call_args.args
                self.assertEqual(endpoint, "/v1/chat/completions")
                self.assertEqual(payload["model"], self.ora)
                self.assertEqual(payload["temperature"], 0)
                self.assertLessEqual(payload["max_tokens"], 96)
                self.assertEqual(payload["reasoning_effort"], "none")
                self.assertTrue(payload["messages"][0]["content"].endswith(compact_capability_manifest()))
                inputs = json.loads(payload["messages"][1]["content"])
                self.assertEqual(inputs["available"], ["bambu_printer_bridge", "music", "video", "weather"])

    def test_dimensions_followup_abstention_or_timeout_keeps_general_selection(self):
        from orchestrator import _route_utility

        for first in (self.completion({"intent": "other"}), TimeoutError()):
            with self.subTest(first=first):
                self.infer.reset_mock()
                self.infer.side_effect = [first, self.completion({"t": "media_gallery"})]
                result = _route_utility(self.client, self.ora, "Show my project media.", "",
                                        ("clipboard_history", "media_gallery"), lambda: False,
                                        previous_dimensions=True)
                self.assertEqual(result.steps, ({"tool": "media_gallery", "arguments": {}},))
                self.assertEqual(self.infer.call_count, 2)


    def test_explicit_recording_survives_a_chat_classification_without_an_extra_pass(self):
        from orchestrator import _route_utility

        for prompt in ("Make a song about country living", "Please create a jazz track",
                       "Generate music for a quiet cafe"):
            with self.subTest(prompt=prompt):
                self.infer.reset_mock()
                self.infer.return_value = self.completion({"t": "chat"})
                result = _route_utility(self.client, self.ora, prompt, "", ("music",), lambda: False)
                self.assertEqual(result.steps, (dict(tool="music", arguments={"concept": prompt.removeprefix("Please ")}),))
                self.infer.assert_called_once()

    def test_missing_concept_and_lyrics_only_take_different_paths(self):
        from orchestrator import _route_utility

        self.infer.return_value = self.completion({"t": "chat"})
        for prompt, expected in (("Make a song", (dict(tool="music", arguments={}),)),
                                 ("Make a song about a cafe, lyrics only", ())):
            with self.subTest(prompt=prompt):
                self.infer.reset_mock()
                result = _route_utility(self.client, self.ora, prompt, "", ("music",), lambda: False)
                self.assertEqual(result.steps, expected)
                self.infer.assert_called_once()

    def test_second_pass_match_does_not_run_audit(self):
        result = self.route({"t": "miss"}, {"t": "weather", "a": {"location": "Boston"}})
        self.assertEqual(result.pass_number, 2)
        self.assertEqual(result.steps[0]["tool"], "weather")
        self.assertEqual(self.infer.call_count, 2)
        from capability_registry import build_capability_manifest, compact_capability_manifest

        first, second = [call.args[1] for call in self.infer.call_args_list]
        self.assertIn(compact_capability_manifest(), first["messages"][0]["content"])
        self.assertIn(build_capability_manifest(), second["messages"][0]["content"])
        first_inputs = json.loads(first["messages"][1]["content"])
        second_inputs = json.loads(second["messages"][1]["content"])
        self.assertEqual(tuple(first_inputs)[:2], ("available", "request"))
        self.assertEqual(tuple(second_inputs)[:2], ("available", "request"))
        self.assertEqual(first_inputs["available"], second_inputs["available"])
        self.assertNotIn("observed", first_inputs)
        self.assertIn("observed", second_inputs)

    def test_compact_chain_preserves_order_and_exact_arguments_in_one_call(self):
        names = ("validate_config", "diagram")
        args = [{"text": '{"demo": true}'}, {"source": "Draft -> Review -> Publish"}]
        result = self.route({"t": list(names), "a": args}, names=names)
        self.assertEqual(result.steps, tuple(dict(tool=tool, arguments=value)
                                            for tool, value in zip(names, args)))
        self.assertFalse(result.continued)
        self.infer.assert_called_once()

    def test_first_pass_prefix_is_identical_across_permissions_and_turn_data(self):
        from checked_planning import select_tools

        sent = []
        def classify(rules, inputs, schema):
            sent.append((rules.encode("utf-8"), inputs, schema))
            return '{"t":"chat"}'
        select_tools("first request", "private attachment", classify, names=("video",), route_pass=1)
        select_tools("another request", "other context", classify, names=("weather", "music"), route_pass=1,
                     blocked=frozenset({"video"}), pending={"request": "previous request"})
        self.assertEqual(sent[0][0], sent[1][0])
        self.assertNotEqual(sent[0][1]["available"], sent[1][1]["available"])
        self.assertNotIn(b"previous request", sent[1][0])
        self.assertIn("pending", sent[1][1])

    def test_replay_reports_both_p95s_excluding_warmup(self):
        from self_test_runner import SHADOW_CASES, replay_routes

        durations = (9.0, .31, .4, .8, 1.2, .6, .2, .25)
        clock = [value for n, elapsed in enumerate(durations) for value in (10*n, 10*n + elapsed)]
        plans = [((), False)] + [
            (tuple(dict(tool=name, arguments={}) for name in expected), False)
            for _, _, expected in SHADOW_CASES
        ]
        with (mock.patch("time.perf_counter", side_effect=clock),
              mock.patch("orchestrator._classify_utility", side_effect=plans) as classify):
            report = replay_routes(self.client, self.ora, cancelled=lambda: False)
        self.assertEqual(classify.call_count, 8)
        self.assertEqual((report["passed"], report["completedChains"]), (7, 2))
        self.assertEqual(report["p95Milliseconds"], 1200)
        self.assertEqual(report["chainP95Milliseconds"], 1200)

    def test_tpu_preflight_recovery_keeps_the_mapping_typed(self):
        from orchestrator import _route_utility

        tool = "bambu_print_studio"
        self.infer.side_effect = [
            self.completion({"t": tool, "a": {"action": "preflight", "ams_mapping": "first-generation"}}),
            self.completion({"t": tool, "a": {"action": "preflight"}}),
        ]
        result = _route_utility(self.client, self.ora,
                                "Will the first-gen AMS handle this 95A TPU plate?",
                                "plate.3mf: a slicer project", (tool,), lambda: False)

        self.assertEqual(result.pass_number, 2)
        self.assertEqual(result.steps, (dict(tool=tool, arguments={"action": "preflight"}),))
        for call in self.infer.call_args_list:
            self.assertIn("explicit filament IDs to slots or external", call.args[1]["messages"][0]["content"])

    def test_cold_timeout_budget_allows_prefill_and_skips_another_unavailable_call(self):
        from orchestrator import _route_utility

        self.infer.side_effect = [TimeoutError(), TimeoutError()]
        with mock.patch("orchestrator.time.monotonic", side_effect=[100, 200]):
            result = _route_utility(self.client, self.ora, "Inspect this print.", "",
                                    ("slicer_inspector",), lambda: False)
        self.assertEqual(self.infer.call_count, 2)
        first, second = self.infer.call_args_list
        self.assertEqual((first.args[3], second.args[3]), (110, 205))
        self.assertEqual(result.pass_number, 3)
        self.assertIn("Pass 1: Ora reached the routing time limit.", result.answer)
        self.assertIn("Pass 2: Ora reached the routing time limit.", result.answer)

    def test_confirmed_cold_ora_gets_one_extended_initial_deadline(self):
        self.client.ora_cold_route = True
        with mock.patch("orchestrator.time.monotonic", side_effect=[100, 200]):
            cold = self.route({"t": "chat"})
            cold_deadline = self.infer.call_args.args[3]
            warm = self.route({"t": "chat"})
            warm_deadline = self.infer.call_args.args[3]
        self.assertEqual((cold_deadline, warm_deadline), (140, 210))
        self.assertFalse(self.client.ora_cold_route)
        self.assertEqual((cold.pass_number, warm.pass_number), (1, 1))

    def test_direct_render_followup_sends_only_the_scoped_decision(self):
        from orchestrator import _route_utility

        scene = "A blue kite in a field."
        self.infer.return_value = self.completion({"intent": "revise", "scene": scene})
        pending = {"previous_media": {"kind": "image", "request": "A red kite in a field."}}
        result = _route_utility(self.client, self.ora, "Make the same image with a blue kite.",
                                "", ("revise_media", "video"), lambda: False, pending=pending)
        self.assertEqual(result.steps, (dict(tool="revise_media", arguments={"scene": scene}),))
        self.assertEqual(result.pass_number, 1)
        self.infer.assert_called_once()
        payload = self.infer.call_args.args[1]
        inputs = json.loads(payload["messages"][1]["content"])
        self.assertEqual(inputs, dict(kind="image", previous_request="A red kite in a field.",
                                      request="Make the same image with a blue kite."))
        self.assertEqual(payload["max_tokens"], 240)
        options = payload["response_format"]["json_schema"]["schema"]["properties"]["intent"]["enum"]
        self.assertEqual(options, ["revise", "discuss", "other"])

    def test_second_pass_chat_verdict_does_not_run_audit(self):
        result = self.route({"t": "miss"}, {"t": "chat"})
        self.assertEqual(result.pass_number, 2)
        self.assertEqual(result.steps, ())
        self.assertEqual(result.answer, "")
        self.assertEqual(self.infer.call_count, 2)

    def test_failed_selection_is_bounded_and_reports_only_observed_sources(self):
        result = self.route({"t": "something_not_allowed"}, {"t": "miss"}, "I am just a text AI")
        self.assertEqual(result.pass_number, 3)
        self.assertIn("no eligible capability matched", result.answer)
        self.assertIn("No tools or external sources were contacted", result.answer)
        self.assertNotIn("text AI", result.answer)
        self.assertEqual(self.infer.call_count, 3)
        self.assertTrue(all(call.args[1]["model"] == self.ora for call in self.infer.call_args_list))

    def test_unconfigured_hardware_reports_exact_missing_settings_after_two_more_passes(self):
        from orchestrator import execute_utility_chain

        core = mock.Mock(studio=self.client, offline=False)
        core.pref.return_value = ""
        core.gpu.reserve.return_value = nullcontext(mock.Mock(cancelled=lambda: False))
        job = dict(id="fixture", origin="desktop", prompt="Check the printer", files=[],
                   context=dict(chatUtility=dict(tool="bambu_printer_bridge", arguments={}, _route_pass=1)))
        self.infer.side_effect = [self.completion({"t": "miss"}), self.completion(0)]
        with (mock.patch("orchestrator.os.getenv", return_value=""),
              mock.patch("orchestrator.bridge_action") as bridge):
            answer, artifact = execute_utility_chain(core, job, lambda: None, lambda: False, lambda _: None)
        bridge.assert_not_called()
        self.assertIn("BAMBU_IP and BAMBU_ACCESS_CODE and BAMBU_SERIAL", answer)
        self.assertIn("Pass 2 did not find another eligible way", answer)
        self.assertIsNone(artifact)
        self.assertEqual(self.infer.call_count, 2)

    def test_failed_tool_recovers_with_an_eligible_alternative_without_running_audit(self):
        from orchestrator import execute_utility_chain

        core = mock.Mock(studio=self.client)
        core.gpu.reserve.return_value = nullcontext(mock.Mock(cancelled=lambda: False))
        job = dict(id="fixture", prompt="Inspect the sliced print", files=["part.3mf"],
                   context=dict(chatUtility=dict(tool="maker", arguments={}, _route_pass=1)))
        self.infer.return_value = self.completion({"t": "slicer_inspector"})
        with mock.patch("orchestrator.execute_utility", side_effect=[
                ValueError("Print material estimate was unavailable."), ("Inspected the attached part.", None)
        ]) as execute:
            answer, artifact = execute_utility_chain(core, job, lambda: None, lambda: False, lambda _: None)
        self.assertEqual(answer, "Inspected the attached part.")
        self.assertIsNone(artifact)
        self.assertEqual(execute.call_args.args[1]["context"]["chatUtility"]["tool"], "slicer_inspector")
        self.infer.assert_called_once()
