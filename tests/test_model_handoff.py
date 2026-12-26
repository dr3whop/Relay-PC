"""Real queue and LM Studio client with an in-memory loopback transport."""
import io
import json
import tempfile
from pathlib import Path
from unittest import TestCase, mock

import model_handoff as handoff
from checked_planning import PLAN_INSTRUCTION
from qwen_runtime import NINE, ORA
from relay import Relay


class RoutingTests(TestCase):
    def test_decisions_with_constraints_and_dependencies(self):
        for mode, prompt in (
            ("docx", "Which supplier should I choose for 240 labels? North charges a $36 setup fee plus "
             "$0.12 per label. South charges $12 plus $0.24 per label. Work out both totals, find the "
             "break-even quantity, and put the decision in a Word document."),
            ("chat", "I need exactly 53 pieces. Packs of 8 cost $19, packs of 5 cost $13, and singles "
             "cost $4. Which mix minimizes the price? Show the quantities and total."),
            ("chat", "Four crates named A, B, C, D must be arranged. C is immediately before A. "
             "D is not first. B comes after A and before D. What is the only order?"),
            ("chat", "Give me a detailed rollout plan with milestones, dependencies, risks and fallback options."),
            ("chat", "Compare renting and buying in terms of cost, maintenance and flexibility."),
            ("chat", "I have 75 seats to fill. Plan A has a $120 base fee and $4 per person, "
                     "plan B is $6 per person. Which plan is cheaper, and by how much?"),
            ("chat", "Compare the strengths and weaknesses of local and remote backups."),
            ("chat", "Should we choose the train or the bus given our budget and deadline?"),
            ("chat", "Plan a two-day itinerary with three stops each day, minimizing travel time "
             "and staying under $200."),
            ("chat", "Solve this logic puzzle. Alice is before Bob, Clara is after Bob. Who is second?"),
        ):
            with self.subTest(prompt=prompt):
                self.assertTrue(handoff.reason(prompt, mode))

    def test_research_and_file_synthesis(self):
        for mode in ("docx", "xlsx", "pptx"):
            self.assertTrue(handoff.reason("Put the findings in a document.", mode, research=True))
            self.assertFalse(handoff.reason("Put this sentence in a document.", mode))
        self.assertTrue(handoff.reason("Compare the two sources.", research=True))
        self.assertTrue(handoff.reason("Read options.txt, weigh the constraints, pick the best fit, "
                                       "and put the result in three PowerPoint slides.", "pptx", 1))
        self.assertTrue(handoff.reason("Which option would you recommend?", "chat", 1))
        self.assertFalse(handoff.reason("Summarize this page.", research=True))
        self.assertFalse(handoff.reason("Copy the attached note into a Word document.", "docx", 1))
        self.assertFalse(handoff.reason("Compare these tabs.", "desktop", research=True))

    def test_simple_tasks_and_mentions_stay_on_base_model(self):
        for prompt in ("What does an architect do?", "Define the word debug.",
                       "Explain what a research paper is.", "Write a short sentence about a science test.",
                       "Can you use the reasoning model?", "What is a logic puzzle?",
                       "How do I switch to a larger model?", "Explain why we use the reasoning model.",
                       "Quote the phrase 'use the stronger model' exactly.", "Repeat “think hard” twice.",
                       "Write two bullet points about the design of a pencil.", "What is 15% of 80?",
                       "A takes 7 min. B needs A and takes 5 min. C takes 11 min. "
                       "Two workers can run jobs concurrently. Earliest finish?"):
            with self.subTest(prompt=prompt):
                self.assertFalse(handoff.reason(prompt))
        for prompt in ("Create a text file named test.txt with the word Hello.",
                       "Create a file named plan.txt and write Hello in it.",
                       "Create two files in Relay Files: alpha.txt and beta.md. "
                       "Put violet in the first and amber in the second."):
            with self.subTest(prompt=prompt):
                self.assertFalse(handoff.reason(prompt, "agent"))

    def test_explicit_reasoning_and_opt_out(self):
        for request in ("Use the reasoning model.", "Hand this off to a stronger model.",
                        "Don't use 9B. Use the stronger model.",
                        "Please ask the 35B model.", "Think hard about why the printer stalls."):
            self.assertEqual(handoff.reason(request), "Requested reasoning model")
        for refusal in ("Don't use 35B.", "Stick with the current model.", "Keep it on 9B.",
                        "Don’t switch models.", "Do not hand this off to a larger model.",
                        "Without handing off.", "No hand-off.", "Do not switch.", "Stay on the current model."):
            with self.subTest(refusal=refusal):
                self.assertTrue(handoff.declined(refusal))
                self.assertFalse(handoff.reason("Compare and contrast these options. " + refusal,
                                                "docx", 2, research=True))


class SingleModelWorkerTests(TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.core = Relay(Path(folder))
        self.addCleanup(self.core.close)
        self.owner = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])
        self.core.persist("model", NINE)
        self.core.persist("reasoning_model", "legacy-reasoner")
        self.calls = []

    def request(self, route, payload=None, **kwargs):
        self.calls.append((route, payload))
        if route == "/api/v1/models":
            return mock.Mock(), io.BytesIO(b'{"models":[]}')
        self.assertEqual(route, "/v1/chat/completions")
        self.assertEqual(payload["model"], ORA)
        response = io.BytesIO(json.dumps(dict(choices=[
            dict(message=dict(role="assistant", content="A concise result."), finish_reason="stop")
        ])).encode())
        response.getheader = lambda *_: "application/json"
        return mock.Mock(), response

    def test_simple_and_complex_chat_use_one_ora_completion_even_with_old_roles(self):
        self.core.persist("review_depth", "deep")
        prompts = ("What is the capital of Spain?",
                   "Use the reasoning model to compare renting and buying under a tight budget.")
        with mock.patch.object(self.core.studio, "http", side_effect=self.request):
            for prompt in prompts:
                with self.subTest(prompt=prompt):
                    self.calls.clear()
                    receipt = self.core.dispatch("submit", dict(mode="chat", prompt=prompt), "desktop", self.owner)
                    self.assertTrue(self.core.process_one())
                    result = self.core.job(receipt["id"])
                    self.assertEqual(result["state"], "done", result.get("error"))
                    self.assertEqual(result["model"], ORA)
                    self.assertEqual(sum(path == "/v1/chat/completions" for path, _ in self.calls), 1)
                    self.assertNotIn(PLAN_INSTRUCTION, self.calls[-1][1]["messages"][0]["content"])

    def test_media_restore_does_not_reload_the_retired_model(self):
        with mock.patch.object(self.core.studio, "_model_management") as management:
            self.core.studio.restore_instance(NINE, {"model": NINE})
        management.assert_not_called()
