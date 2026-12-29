from io import BytesIO
import json
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from PIL import Image

from checked_planning import select_tools
from clipboard_history import ClipboardHistory
from model import Studio
from orchestrator import UtilityRouting, _clipboard_history, _clipboard_preflight_followup, _route_utility
from relay import Relay
from tests.test_access import ScriptedStudio


TRACE = """Traceback (most recent call last):
  File "fixture.py", line 1, in <module>
    import example_module
ModuleNotFoundError: No module named 'example_module'
"""


class ClipboardHistoryTests(TestCase):
    def test_retention_capacity_and_session_boundaries(self):
        cache = ClipboardHistory()
        with mock.patch("clipboard_history.monotonic", return_value=10):
            self.assertIsNone(cache.record("one", "clipboard", "api_key: a-fake-value"))
            self.assertIsNone(cache.record("one", "screen", "ordinary visible text", structured=True))
            for i in range(40):
                cache.record("one", "clipboard", f"snippet number {i}")
            self.assertEqual(len(cache.entries("one")), 32)
            first = cache.record("two", "screen", "2 x 3 x 4 cm", structured=True)
            self.assertEqual(first.value, (20, 30, 40))
            self.assertNotIn(first, cache.entries("one"))
            cache.clear("one")
            self.assertEqual(cache.entries("two"), (first,))
        with mock.patch("clipboard_history.monotonic", return_value=3611):
            self.assertFalse(cache.entries("two"))

    def set_up_relay(self):
        self.core = Relay(self.enterContext(TemporaryDirectory()), ScriptedStudio())
        self.addCleanup(self.core.close)
        self.core.persist("model", "synthetic")
        self.owner = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])
        self.actor = self.owner["id"]
        self.job = dict(origin="desktop", project="owner", actor=self.actor, context={}, files=[], prompt="")

    def test_repeating_copy_uses_the_reply_even_after_an_older_copy_receipt(self):
        self.set_up_relay()

        def submit(prompt, **kwargs):
            data = dict(prompt=prompt, mode="chat", autoRoute=True, **kwargs)
            return self.core.dispatch("submit", data, "desktop", self.owner)

        summary = "Pickup moved to 16:45. Use the south door."
        self.core.studio.steps.append(summary)
        with (mock.patch("operations.ensure_local_tool", return_value=None),
              mock.patch("operations.read_clipboard", return_value="Pickup: 16:45, south door"),
              mock.patch("operations.write_clipboard") as write):
            reply = submit("Summarize my clipboard.")
            self.assertTrue(self.core.process_one())
            first = submit("Copy that to clipboard.", topic=reply["topic"], requestId="1"*32)
            self.assertTrue(self.core.process_one())
            second = submit("Copy that to clipboard.", topic=reply["topic"], requestId="2"*32)
            self.assertTrue(self.core.process_one())
            # An older receipt can still point to a previous confirmation.
            legacy = self.core.job(second["id"])["context"]
            legacy["clipboard"] = ("copy", first["id"])
            self.core.update(second["id"], context=json.dumps(legacy))
            third = submit("Copy that to clipboard.", topic=reply["topic"], requestId="3"*32)
            self.assertTrue(self.core.process_one())
        self.assertEqual(write.call_args_list, [mock.call(None, summary)]*3)
        self.assertEqual(self.core.job(third["id"])["context"]["clipboard"], ["copy", reply["id"]])

    def test_history_chains_into_log_print_and_direct_web_reader(self):
        self.set_up_relay()
        trace = self.core.clipboard_history.record(self.actor, "clipboard", TRACE)
        size = self.core.clipboard_history.record(self.actor, "screen", "257 x 24 x 36 mm")
        url = self.core.clipboard_history.record(self.actor, "clipboard", "Read this source https://example.org/reference")
        answer, _ = _clipboard_history(self.core, self.job, {"action": "diagnose", "entry": trace.id},
                                       lambda: False, lambda message: None)
        self.assertIn("example_module", answer)
        answer, _ = _clipboard_history(self.core, self.job, {"action": "preflight", "entry": size.id},
                                       lambda: False, lambda message: None)
        self.assertIn("257 × 24 × 36 mm dimensions exceed", answer)
        with mock.patch("web_research.gather", return_value=[{
                "url": "https://example.org/reference", "title": "Example", "snippet": "Public excerpt"}]) as gather:
            answer, _ = _clipboard_history(self.core, self.job, {"action": "research", "entry": url.id},
                                           lambda: False, lambda message: None)
        self.assertEqual(gather.call_args.args[0], "https://example.org/reference")
        self.assertIn("Public excerpt", answer)
        self.assertNotIn("Read this source", answer)

    def test_chat_captures_attached_screenshot_then_checks_dimensions(self):
        self.set_up_relay()
        img = BytesIO()
        Image.new("RGB", (10, 10)).save(img, format="PNG")
        filename = self.core.upload("measurement.png", img.getvalue(), "owner")
        prompt = "Read the measurements in my screenshot and compare those dimensions with my P1S."

        def select(core, model, request, context, names, stopped):
            def classify(rules, inputs, schema):
                self.assertEqual(inputs["request"], prompt)
                self.assertIn("clipboard_history", inputs["available"])
                return json.dumps({"t": "chain", "s": [
                    {"t": "clipboard_history", "a": {"action": "capture", "file": filename}},
                    {"t": "bambu_print_studio", "a": {"action": "preflight", "file": filename}},
                ]})
            steps, continued = select_tools(request, context, classify, names=names, route_pass=1)
            return UtilityRouting(steps, continued=continued)

        with mock.patch("orchestrator._utility_steps", side_effect=select), mock.patch(
                "library_ocr.screenshot_text", return_value="24 x 36 x 48 mm") as ocr:
            receipt = self.core.dispatch("submit", {"mode":"chat","autoRoute":True,"prompt":prompt,
                                                    "files":[filename]}, "desktop", self.owner)
            self.assertTrue(self.core.process_one())
            ocr.assert_called_once()
        result = self.core.job(receipt["id"])
        self.assertIn("24 × 36 × 48 mm dimensions fit", result["answer"])
        self.assertEqual(self.core.clipboard_history.entries(self.actor)[0].source, "attached screenshot OCR")
        self.assertFalse(self.core.clipboard_history.entries("unrelated"))

        self.core.clipboard_history.record(self.actor, "clipboard", "270 x 1 x 1 mm")
        question = "Will this fit?"

        def followup(core, model, request, context, names, stopped, *, previous_dimensions):
            self.assertEqual(request, question)
            self.assertTrue(previous_dimensions)
            self.assertIn("Previous tool result", context)
            self.assertNotIn("24 x", context)
            client = Studio()
            completion = {"choices": [{"finish_reason": "stop", "message": {
                "content": json.dumps({"intent": "preflight"})}}]}
            with mock.patch.object(client, "_intent_response", return_value=completion) as infer:
                result = _route_utility(client, model, request, context, names, stopped,
                                        previous_dimensions=previous_dimensions)
            infer.assert_called_once()
            payload = infer.call_args.args[1]
            self.assertEqual(json.loads(payload["messages"][1]["content"]), {"request": question})
            self.assertNotIn("capability catalog", payload["messages"][0]["content"])
            return result

        with mock.patch("orchestrator._utility_steps", side_effect=followup):
            follow = self.core.dispatch("submit", {"mode": "chat", "autoRoute": True,
                                                   "prompt": question, "topic": result["topic"]},
                                        "desktop", self.owner)
            self.assertTrue(self.core.process_one())
        self.assertIn("24 × 36 × 48 mm dimensions fit", self.core.job(follow["id"])["answer"])

    def test_selected_fileless_slicer_step_still_binds_capture(self):
        steps = ({"tool": "bambu_print_studio",
                  "arguments": {"action": "preflight", "application": "Bambu Studio"}},)
        self.assertEqual(_clipboard_preflight_followup(steps, "capture"),
                         ({"tool": "clipboard_history", "arguments": {"action": "preflight", "entry": "capture"}},))
