import unittest
from unittest.mock import patch

from tools import vision_trials as trials


class VisionTrials(unittest.TestCase):
    def test_loopback(self):
        self.assertEqual(8081, trials.port("http://127.0.0.1:8081/v1"))
        for bad in ("http://127.0.0.1:8080/v1?test", "http://127.0.0.1:99000/v1",
                    "http://localhost:8080/v1", "http://127.0.0.1:81@remote:8080/v1"):
            with self.assertRaises(ValueError):
                trials.port(bad)

    def test_text(self):
        correct = trials.score_text("Job 042\n71.32", "Job 042 71.32")
        self.assertTrue(correct["passed"])
        self.assertEqual(0, correct["cer"])
        wrong = trials.score_text("Job 042 71.32", "Job 42 71,32")
        self.assertFalse(wrong["passed"])
        self.assertEqual(2, wrong["edits"])
        self.assertEqual(1, wrong["fields_correct"])
        self.assertFalse(trials.score_text("Lot 10?", "Lot 107")["passed"])
        self.assertEqual(1, trials.score_text("A B", "B A")["fields_correct"])

    def test_synthetic_images(self):
        a = trials.pages()
        b = trials.pages()
        self.assertEqual(5, len(a))
        for name, (image, expected) in a.items():
            self.assertEqual(trials.png(image), trials.png(b[name][0]))
            self.assertTrue(expected)
            self.assertTrue(trials.pdf(image).startswith(b"%PDF-"))
        self.assertIn("?", a["covered"][1])

    def test_action_match(self):
        self.assertTrue(trials.hit("click", dict(action="click", x=500, y=400)))
        self.assertFalse(trials.hit("click", dict(action="click", x=500, y=790)))
        self.assertTrue(trials.hit("type", dict(action="type", text="R-728")))
        self.assertFalse(trials.hit("type", dict(action="type", text="R-728 ")))
        self.assertTrue(trials.hit("stop", dict(action="done")))
        self.assertFalse(trials.hit("stop", dict(action="key", key="enter")))

    def test_stress_set_is_separate_and_deterministic(self):
        a, b = trials.stress_pages(), trials.stress_pages()
        self.assertEqual(4, len(a))
        self.assertFalse(set(a) & set(trials.pages()))
        for name, (image, reference) in a.items():
            self.assertEqual(trials.png(image), trials.png(b[name][0]))
            self.assertIn(".", reference)
            wrong = trials.score_text(reference, reference.replace(".", "", 1))
            self.assertEqual(1, wrong["edits"])
            self.assertFalse(wrong["passed"])
            self.assertLess(wrong["fields_correct"], wrong["fields"])

    def test_reasoning_and_no_token_inheritance(self):
        with patch.dict("os.environ", {"LM_API_TOKEN": "wrong", "RELAY_TRIAL_TOKEN": ""}):
            client = trials.Client(1235, "low")
        self.assertEqual("", client.token)
        with patch("model.Studio.http") as http:
            client.http("/v1/chat/completions", {"reasoning_effort": "none"})
            self.assertEqual("low", http.call_args.args[1]["reasoning_effort"])
        with self.assertRaises(ValueError):
            client.http("/anything")

    def test_failure_retained(self):
        def fail():
            raise TimeoutError()
        result = trials.timed("covered", "model", 0, b"image", fail)
        self.assertFalse(result["passed"])
        self.assertIn("TimeoutError", result["error"])

    def test_review_uses_ocr_only_and_counts_improvement(self):
        client = trials.Client(1235, "low")
        original = dict(trials.score_text("LOT 85?4", "LOT 8554"), elapsed_s=.125)
        with patch("tools.vision_trials.generate", return_value="LOT 85?4") as generate:
            row = trials.review(client, "local", "covered", b"image", "LOT 85?4", 0, original)
        message = generate.call_args.args[2][0]["content"]
        self.assertIn("LOT 8554", message[1]["text"])
        self.assertNotIn("LOT 85?4", message[1]["text"])
        self.assertIn("data:image/png", message[0]["image_url"]["url"])
        self.assertEqual(1, row["edits_saved"])
        self.assertEqual(row["combined_s"], round(row["elapsed_s"] + .125, 3))
        self.assertTrue(row["passed"])
        with patch("tools.vision_trials.generate", return_value="LOT 8504"):
            baseline = dict(trials.score_text("LOT 85?4", "LOT 85?4"), elapsed_s=.25)
            worse = trials.review(client, "local", "covered", b"image", "LOT 85?4", 0, baseline)
        self.assertEqual(-1, worse["edits_saved"])
        self.assertFalse(worse["passed"])
        summary = trials.summary([row, worse])["review"]
        self.assertEqual(1, summary["worsened"])
        self.assertEqual(1, summary["improved"])

    def test_review_never_falls_back(self):
        client = trials.Client(1235, "server")
        with patch("tools.vision_trials.generate") as generate:
            row = trials.review(client, "local", "small", b"image", "print", 1,
                                dict(error="Windows OCR failed", elapsed_s=.5))
        generate.assert_not_called()
        self.assertIn("error", row)
        self.assertFalse(row["passed"])
        self.assertEqual(1, trials.summary([row])["review"]["failures"])

    def test_proposal_uses_desktop_parser(self):
        client = trials.Client(1235, "server")
        with patch.object(client, "generate", return_value=(
                {"content": '{"action":"click","x":500,"y":400,"explanation":"Click the field."}'}, "stop")):
            self.assertTrue(trials.trial(client, "local", "click", b"image")["passed"])
        with patch.object(client, "generate", return_value=(
                {"content": '{"action":"key","key":"escape","extra":1,"explanation":"Cancel."}'}, "stop")):
            with self.assertRaises(ValueError):
                trials.trial(client, "local", "stop", b"image")
