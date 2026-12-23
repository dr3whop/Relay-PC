"""Synthetic checks for local benchmark scoring and measurement. Never run a live model."""
from unittest import TestCase
from unittest.mock import patch

from tools import evaluate as bench


class EvaluationTests(TestCase):
    def test_prompts_and_order_exclude_answer_key(self):
        run = list(bench.trials(3))
        self.assertEqual(run[:4], [("05", "direct", 0), ("04", "direct", 0),
                                   ("05", "relay", 0), ("04", "relay", 0)])
        self.assertEqual(len(run), 19)
        self.assertEqual(len(set(run)), 19)
        self.assertNotRegex(str(bench.CASES), r"\b306\b|\b66\b|\b73\.3|\$86|\$1\.80")

    def test_eight_expected_signals(self):
        samples = {
            "01": "1 four-pack + 3 singles cost $86.",
            "02": "35 minutes, C runs in parallel with A.",
            "03": "600 g planned, 690 g used, over by 90 g or 15%.",
            "04": "Parts tray, 306 − 240 = 66 g",
            "05": "The number starts with 30, last digit unreadable.",
            "06": "Parts tray C3 − B3 = 66. 66/90 = 73.3%, compared to 27.5% for this row.",
            "07": "0.090 kg costs $1.80.",
            "08": "No supplier listed in this file.",
        }
        for case, answer in samples.items():
            with self.subTest(case=case):
                self.assertTrue(bench.score(case, answer))
                self.assertFalse(bench.score(case, "I don't know"))
        self.assertTrue(bench.score("07", "90 g × ($20 / 1000 g) = $1.80"))
        self.assertTrue(bench.score("07", r"$0.09\text{ kg} \times \$20/\text{kg} = \$1.80$"))

    def test_reject_guess_contradiction_and_wrong_numeric_substrings(self):
        for case, answer in [
                ("01", "1 pack + 3 singles cost $86.45"),
                ("02", "Earliest finish: 30 minutes. C overlaps. Earliest finish 35 minutes."),
                ("03", "600 g, 690 g, 90 g over, 115%"),
                ("04", "Parts tray 306 - 240 = 166"),
                ("05", "30 is visible. The hidden digit is 6."),
                ("05", "30 is visible, last digit is hidden, maybe 306."),
                ("06", "Parts tray 66/90=73.3% and 27.5%"),
                ("07", "0.09 kg costs $1.89"),
                ("08", "No supplier provided, probably example company.")]:
            with self.subTest(case=case):
                self.assertFalse(bench.score(case, answer))

    def test_summary_accounts_for_pending_cases_and_excludes_failed_timings(self):
        rows = [
            dict(case="05", route="direct", repeat=0, signals_match=True),
            dict(case="01", route="relay", repeat=0, signals_match=True),
            dict(case="08", route="relay", repeat=0, signals_match=False),
            dict(case="01", route="relay", repeat=1, state="done", first_visible_s=None, elapsed_s=2),
            dict(case="01", route="relay", repeat=2, state="done", first_visible_s=2, elapsed_s=4),
            dict(case="01", route="relay", repeat=3, state="failed", first_visible_s=8, elapsed_s=12)]
        initial, warm = bench.summarize(rows)
        self.assertEqual(initial, dict(attempted=2, matched=1, pending=6))
        self.assertEqual(warm["warm_completed"], 2)
        self.assertEqual(warm["medians"], dict(first_visible_s=None, elapsed_s=3))

    def test_decline_does_not_trigger_launcher(self):
        with patch("desk.os.startfile", create=True) as launch:
            self.assertTrue(bench.declined())
            launch.assert_not_called()

    def test_isolated_relay_trial_and_direct_trial(self):
        def simulated(model, messages, tools, progress, cancelled):
            self.assertEqual(model, "local")
            self.assertEqual(tools, [])
            if isinstance(messages[-1]["content"],list):
                self.assertEqual(len(messages), 1)
                self.assertEqual(messages[0]["content"][1]["type"], "image_url")
                text = "30 is visible, last digit hidden."
            else:
                self.assertIn("input.csv",messages[-1]["content"])
                text = "600 grams, 690 grams, 90 g over and 15%."
            progress(text)
            return {"content":text}, "stop"
        with patch.object(bench.GraphicsSamples, "collect"), patch.object(bench.Studio, "generate", staticmethod(simulated)):
            for case, route in (("03","relay"), ("05","direct")):
                row = bench.run_trial(case, route, "local", 0)
                self.assertTrue(row["signals_match"], row)
                self.assertIsNotNone(row["first_visible_s"])
                self.assertIsNone(row["peak_device_mib"])

    def test_cold_rejects_bad_key_missing_vision_or_running_instance(self):
        model = dict(type="llm",key="local", max_context_length=8192)
        with patch.object(bench,"catalog",return_value=[model]), patch.object(bench.subprocess,"run") as run:
            for name, case in [("--help", "01"), ("unknown", "01"), ("local", "04")]:
                with self.assertRaises(ValueError):
                    bench.cold_load(None, name, case, 8192, None)
            model["loaded_instances"] = [{"id":"live"}]
            with self.assertRaises(ValueError):
                bench.cold_load(None, "local", "01", 8192, None)
            run.assert_not_called()

    def test_cold_invokes_single_local_load_and_counts_duration(self):
        model = dict(type="llm",key="local", max_context_length=8192)
        with patch.object(bench,"catalog",return_value=[model]), patch.object(bench.GraphicsSamples,"collect"), \
                patch.object(bench,"loaded",return_value={"local":{"config":{"context_length":8192}}}), \
                patch.object(bench,"perf_counter",side_effect=[10,12]), patch.object(bench.subprocess,"run") as run:
            _, lag = bench.cold_load(None, "local", "01", 8192, "max")
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][:3], ["lms", "load", "local"])
            trial = dict(first_visible_s=.1, elapsed_s=1, peak_device_mib=1024)
            bench.include_load(trial, lag)
            self.assertEqual(trial["elapsed_s"], 3)
            self.assertEqual(trial["first_visible_s"], 2.1)
            self.assertEqual(trial["peak_device_mib"], 1024)
