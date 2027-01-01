"""Simulated reporting failures. Never touch the real environment or report folder."""
from contextlib import redirect_stdout
from datetime import datetime
from io import StringIO
import json
from pathlib import Path
from subprocess import CompletedProcess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import patch_report as report


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.template = (report.ROOT / "docs/PATCH_TEMPLATE.md").read_text(encoding="utf-8-sig")
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.tests = self.root / "tests"
        self.tests.mkdir()
        (self.tests / "__init__.py").touch()
        self.enterContext(patch.object(report, "ROOT", self.root))
        self.enterContext(patch.object(sys, "path", sys.path.copy()))
        self.environment = dict(date="2026-12-23", revision="a1b2", seconds=0.25,
                                packages=[("uvicorn", "0.50", True)], deps_ok=True)

    def test_replacing_a_required_test_does_not_pass(self):
        result = report.summarize(["a", "b"], ["a", "c"], [("a", "PASS"), ("c", "PASS")])
        self.assertEqual(result["missing"], {"b"})
        self.assertFalse(result["ok"])
        required = ["tests.test_report_sample.Example.test_first"]
        sample = self.tests / "test_report_sample.py"
        sample.write_text("import unittest\nclass Example(unittest.TestCase):\n"
                          "    def test_first(self): pass\n", encoding="utf-8")
        with patch.dict(sys.modules):
            sys.modules.pop("tests", None)
            self.assertTrue(report.run_python(required)["ok"])
        sample.write_text("import unittest\nclass Example(unittest.TestCase):\n"
                          "    def test_replacement(self): pass\n", encoding="utf-8")
        with patch.dict(sys.modules):
            sys.modules.pop("tests", None)
            changed = report.run_python(required)
        self.assertFalse(changed["ok"])
        self.assertEqual(changed["missing"], set(required))

    def test_hosted_failure_output_exposes_only_static_python_test_ids(self):
        public = "tests.test_fixture.Demo.test_failure"
        passed = "tests.test_fixture.Demo.test_success"
        private = "tests.test_fixture.Demo.test_parameter(value='private fixture')"
        result = report.summarize([public], [public, passed, private],
                                  [(public, "FAIL"), (passed, "PASS"), (private, "ERROR")])
        self.assertEqual(report.python_failure_ids(result), [(public, "FAIL")])

    def test_no_cases_duplicates_and_incomplete_results_do_not_pass(self):
        for required, names, results in (
            ([], [], []), ([], ["a"], [("a", "PASS")]),
            (["a", "a"], ["a"], [("a", "PASS")]),
            (["a"], ["a", "a"], [("a", "PASS"), ("a", "PASS")]),
            (["a"], ["a"], []), (["a"], ["a"], [("a", "PASS"), ("a", "PASS")]),
            (["a"], ["a"], [("a", "PASS"), ("fixture", "ERROR")]),
        ):
            with self.subTest(names=names):
                self.assertFalse(report.summarize(required, names, results)["ok"])

    def test_skips_errors_subtests_and_unexpected_success_are_visible(self):
        class Broken(unittest.TestCase):
            @unittest.skip("private reason")
            def test_skip(self):
                pass

            @unittest.expectedFailure
            def test_unexpected(self):
                pass

            def test_sub(self):
                with self.subTest(value="private value"):
                    self.fail("private failure")

            def test_error(self):
                raise ImportError("private import")

        suite = unittest.defaultTestLoader.loadTestsFromTestCase(Broken)
        ids = list(report.test_ids(suite))
        with patch.object(unittest.TestLoader, "discover", return_value=suite):
            result = report.run_python(ids)
        self.assertFalse(result["ok"])
        self.assertEqual(set(result["results"].values()), {"SKIP", "ERROR", "FAIL", "UNEXPECTED SUCCESS"})
        text = report.render_report({"Python": result}, self.environment, self.template)
        for secret in ("private reason", "private value", "private failure", "private import", str(self.root)):
            self.assertNotIn(secret, text)

    def test_failed_discovery_does_not_disclose_import_text(self):
        (self.tests / "test_broken_report_fixture.py").write_text(
            "raise ImportError('private failure')", encoding="utf-8")
        with patch.dict(sys.modules):
            sys.modules.pop("tests", None)
            result = report.run_python(["tests.test_broken_report_fixture.Suite.test_missing"])
        self.assertFalse(result["ok"])
        self.assertNotIn("private failure", report.render_report({"Python": result}, self.environment, self.template))

    def test_missing_incompatible_or_broken_dependency_needs_review(self):
        (self.root / "requirements.txt").write_text("example>=2,<3\n", encoding="utf-8")
        for value, exit_code, expected in (("2.1", 0, True), ("1.0", 0, False),
                                           (report.metadata.PackageNotFoundError(), 0, False), ("2", 1, False)):
            with patch.object(report.metadata, "version", side_effect=[value]), \
                    patch.object(report, "run_command", return_value=CompletedProcess([], exit_code)):
                self.assertEqual(report.dependencies()[0], expected)

    def test_node_missing_skipped_and_replaced_checks_are_incomplete(self):
        (self.tests / "test_example.js").touch()
        with patch.object(report.shutil, "which", return_value=None):
            self.assertFalse(report.run_node(["first"])["ok"])
        for line, ok in (("ok 1 - first", True), ("ok 1 - another", False),
                         ("ok 1 - first # SKIP reason", False), ("not ok 1 - first", False)):
            output = CompletedProcess([], 0, line + "\n# pass 1\n")
            with patch.object(report.shutil, "which", return_value="node"), \
                    patch.object(report, "run_command", return_value=output):
                self.assertEqual(report.run_node(["first"])["ok"], ok)

    def test_template_has_learning_decision_and_rollback_fields(self):
        result = report.summarize(["a"], ["a"], [("a", "PASS")])
        text = report.render_report({"Python": result}, self.environment, self.template)
        for field in ("## Checks", "## Learning check", "## Decision", "rollback steps",
                      "Correct first attempts / checked attempts", "Median warm seconds to first text",
                      "Peak dedicated GPU memory in GB", "a1b2", "uvicorn", "pending"):
            self.assertIn(field, text)
        with self.assertRaises(ValueError):
            report.render_report({"Python": result}, self.environment, self.template.replace("## Decision", ""))

    def test_run_return_codes_and_unwritable_output(self):
        (self.root / "tools").mkdir()
        (self.root / "docs").mkdir()
        (self.root / "docs/PATCH_TEMPLATE.md").write_text(self.template, encoding="utf-8")
        (self.root / "tools/required_tests.json").write_text(
            json.dumps({"python": ["a"], "node": ["b"]}), encoding="utf-8")
        self.enterContext(patch.object(report, "run_python", return_value=report.summarize(
            ["a"], ["a"], [("a", "PASS")])))
        self.enterContext(patch.object(report, "run_node", return_value=report.summarize(
            ["b"], ["b"], [("b", "PASS")])))
        deps = self.enterContext(patch.object(report, "dependencies", return_value=(True, [])))
        log = self.enterContext(redirect_stdout(StringIO()))
        ticks = [n * 1_000_000 for n in (0, 17, 20, 501, 510, 602)]
        with patch.object(report, "perf_counter_ns", side_effect=ticks):
            self.assertEqual(report.main(), 0)
        deps.return_value = (False, [])
        self.assertEqual(report.main(), 1)
        self.assertEqual(len(list((self.root / "local-reports").glob("*.md"))), 2)
        with patch.object(report, "write_report", side_effect=PermissionError("private path")):
            self.assertEqual(report.main(), 2)
        with patch.object(report, "run_python", side_effect=RuntimeError("private path")), \
                patch.object(report, "run_node") as node:
            self.assertEqual(report.main(), 2)
            node.assert_not_called()
        rows = [json.loads(line) for line in log.getvalue().splitlines() if line.startswith("{")]
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0], dict(event="relay_check_phases_v1", dependencies_ms=17,
                                       python_ms=481, node_ms=92))
        self.assertIsNone(rows[-1]["node_ms"])
        self.assertGreaterEqual(rows[-1]["python_ms"], 0)
        self.assertIn("INCOMPLETE", log.getvalue())
        self.assertNotIn("private path", log.getvalue())

    def test_unique_reports_even_with_identical_timestamps(self):
        now = datetime.now()
        a = report.write_report("one", now)
        b = report.write_report("two", now)
        self.assertNotEqual(a, b)
        self.assertEqual(a.read_text(), "one")
        self.assertEqual(b.read_text(), "two")
