"""Tests use synthetic traces and fake runners, with no model or network access."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dataset_curator import curate_dataset, export_dataset, redact_secrets
from prompt_ab_tester import BenchmarkCase, Variant, render_markdown, run_benchmark


def exchange(prompt="Explain the latest benchmark results.", response="All evaluation cases passed."):
    return {"accepted": True, "prompt": prompt, "response": response}


class DatasetCuratorTests(unittest.TestCase):
    def test_formats_preserve_message_order_and_sanitize_tool_payloads(self):
        record = {
            "accepted": True,
            "profile": "private metadata",
            "messages": [
                {"role": "system", "content": "You are a test assistant."},
                {"role": "user", "content": "Summarize the schedule.", "id": "private id"},
                {"role": "tool", "content": {"items": ["Monday", {"API_KEY": "private tool value"}]}},
                {"role": "assistant", "content": "The next event is Monday."},
            ],
        }
        messages = curate_dataset([record])[0]["messages"]
        self.assertEqual([item["role"] for item in messages], ["system", "user", "tool", "assistant"])
        self.assertEqual(messages[1], {"role": "user", "content": "Summarize the schedule."})
        self.assertEqual(json.loads(messages[2]["content"]), {
            "items": ["Monday", {"API_KEY": "[REDACTED]"}],
        })
        expected = {
            "conversations": [
                {"from": role, "value": message["content"]}
                for role, message in zip(("system", "human", "observation", "gpt"), messages)
            ],
        }
        self.assertEqual(curate_dataset([record], dataset_format="sharegpt"), [expected])

    def test_secret_patterns(self):
        secrets = (
            ("PIN is 4821", "4821"),
            ("PIN 7600", "7600"),
            ('{"api_key": "two words"}', "two words"),
            ('password="quoted \\"value\\" here"', "here"),
            ("Set OPENAI_API_KEY=local-value", "local-value"),
            ("Authorization: Bearer ab.cd", "ab.cd"),
            ("x-api-key: opaque-key", "opaque-key"),
            ("Use sk-abcdefghijklmnopq now", "sk-abcdefghijklmnopq"),
            ("Token: github_pat_abcdefghijklmnop", "abcdefghijklmnop"),
            ("https://alice:fakepass@example.test/?token=q-value&visible=yes", "q-value"),
            ("https://alice:fakepass@example.test/", "fakepass"),
            ("-----BEGIN PRIVATE KEY-----\nsecretbody\n-----END PRIVATE KEY-----", "secretbody"),
            ("api_\x00key=hidden-value", "hidden-value"),
        )
        for text, secret in secrets:
            with self.subTest(text=text):
                sanitized = redact_secrets(text)
                self.assertIn("[REDACTED]", sanitized)
                self.assertNotIn(secret, sanitized)
                self.assertEqual(redact_secrets(sanitized), sanitized)
        self.assertEqual(redact_secrets("Basic setup for 4821 items."), "Basic setup for 4821 items.")

    def test_acceptance_quality_and_deduplication_after_redaction(self):
        records = [
            exchange(response="The benchmark passed when using PIN 1234 today."),
            exchange(response="The benchmark passed when using PIN 5678 today."),
            exchange(response="The benchMark passed when using PIN 8765 today!"),
            exchange(prompt="List the planned meetings for tomorrow."),
            {"prompt": "Without acceptance", "response": "No training permission."},
            {**exchange(), "accepted": 1},
            exchange(response="?!"),
            {"accepted": True, "messages": [{"role": "assistant", "content": "Orphaned turn"}]},
        ]
        curated = curate_dataset(records)
        self.assertEqual(len(curated), 2)
        self.assertEqual(curated[0]["messages"][-1]["content"],
                         "The benchmark passed when using PIN [REDACTED] today.")
        self.assertEqual(len(curate_dataset(records, near_duplicate_threshold=None)), 3)

    def test_export_reproducible_disjoint_jsonl(self):
        records = [
            exchange("Summarize this document.", "The owner approved the draft."),
            exchange("Summarize this document.", "The owner approved the draft!"),
            exchange("List the available search filters.", "Date, source and file type."),
            exchange("What is the fundraiser total?", "The event raised five thousand euros."),
        ]
        with TemporaryDirectory() as directory:
            output = Path(directory)
            options = {"validation_fraction": 0.33, "seed": 7, "dataset_format": "sharegpt"}
            self.assertEqual(export_dataset(records, output, **options), {"train": 2, "validation": 1})
            paths = [output / "train.jsonl", output / "validation.jsonl"]
            original = [path.read_bytes() for path in paths]
            train, validation = [set(data.splitlines()) for data in original]
            self.assertTrue(train.isdisjoint(validation))
            for line in train | validation:
                self.assertIn("conversations", json.loads(line))
            export_dataset(records, output, **options)
            self.assertEqual([path.read_bytes() for path in paths], original)
            self.assertEqual(export_dataset([], output), {"train": 0, "validation": 0})
            self.assertTrue(all(not path.read_bytes() for path in paths))


class PromptABTesterTests(unittest.TestCase):
    def test_ranking_scoring_latency_and_tokens_per_second(self):
        cases = [BenchmarkCase(
            "json", "evaluate {this}", require_json=True, json_keys=("answer",),
            required_keywords=("pass",), forbidden_keywords=("no",),
            rubric={"answer is PASS": lambda text: json.loads(text)["answer"] == "PASS"},
        )]
        variants = [Variant("B", "same model", "plain {input}"), Variant(
            "A | better", "same model", 'JSON {"answer": "..."} {input}',
        )]
        calls = []

        def runner(model, prompt):
            calls.append((model, prompt))
            return '{"answer":"PASS"}' if prompt.startswith("JSON") else "compass"

        with patch("prompt_ab_tester.perf_counter", side_effect=[0, 1, 1, 3, 3, 5, 5, 6]):
            ranked = run_benchmark(cases, variants, runner, repeats=2)
        self.assertEqual(calls, [
            ("same model", "plain evaluate {this}"),
            ("same model", 'JSON {"answer": "..."} evaluate {this}'),
            ("same model", 'JSON {"answer": "..."} evaluate {this}'),
            ("same model", "plain evaluate {this}"),
        ])
        self.assertEqual([result.variant.name for result in ranked], ["A | better", "B"])
        self.assertEqual(ranked[0].format_pass_rate, 1)
        self.assertEqual(ranked[0].rubric_pass_rate, 1)
        self.assertEqual(ranked[0].latency_ms, 2000)
        self.assertEqual(ranked[0].tokens_per_second, 2.5)
        self.assertEqual(ranked[1].format_pass_rate, 0)
        self.assertEqual(ranked[1].rubric_pass_rate, 0)
        report = render_markdown(reversed(ranked))
        self.assertIn("| 1 | A &#124; better | same model | 2 | 0 | 2000.00 | 2.50 | 100.0% | 100.0% |", report)
        self.assertIn("| 2 | B | same model | 2 | 0 | 1000.00 | 2.00 | 0.0% | 0.0% |", report)

    def test_failed_calls_wrong_formats_and_unconfigured_rubrics(self):
        cases = [
            BenchmarkCase("keys", "keys", json_keys=("ok",), required_keywords=("ok",)),
            BenchmarkCase("strict JSON", "strict", require_json=True),
            BenchmarkCase("custom format", "custom", format_pattern=r"OK: \d+"),
            BenchmarkCase("free", "free"),
        ]

        def runner(model, prompt):
            if model == "offline":
                raise TimeoutError("private runtime detail")
            return {"keys": "[]", "strict": "NaN", "custom": "OK: 7", "free": "ordinary"}[prompt]

        available, offline = run_benchmark(cases, [
            Variant("A", "offline"), Variant("B", "available"),
        ], runner)
        self.assertEqual([trial.format_passed for trial in available.trials], [False, False, True, None])
        self.assertEqual(available.rubric_pass_rate, 0)
        self.assertEqual(offline.failures, 4)
        self.assertEqual(offline.trials[0].runner_error, "TimeoutError")
        self.assertIsNone(offline.tokens_per_second)
        self.assertNotIn("private runtime detail", render_markdown([available, offline]))

    def test_invalid_configuration_fails_before_runner(self):
        cases = [BenchmarkCase("bad pattern", "input", format_pattern="[")]
        variants = [Variant("A", "one"), Variant("B", "two")]
        with self.assertRaisesRegex(ValueError, "positive"):
            run_benchmark(cases, variants, self.fail, repeats=0)
        with self.assertRaisesRegex(ValueError, "distinct"):
            run_benchmark(cases, [variants[0], variants[0]], self.fail)


if __name__ == "__main__":
    unittest.main()
