"""Simulated worker boundary checks. The Windows probe runs only when invoked directly."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
from zipfile import ZipFile

import repository_worker as worker


PATH = "helpers/maths.py"
TEST = "tests/test_maths.py"
ADD = "def add(a, b):\n    return a + b\n"
SUITE = """from helpers.maths import add
import unittest

class Tests(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(5, 8), 13)
"""


class RepositoryWorkerTests(TestCase):
    def test_stages_only_selected_files_and_required_packages(self):
        with TemporaryDirectory() as folder, TemporaryDirectory() as runtime:
            root = Path(folder)
            sources = worker._sources(PATH, ADD, {TEST: SUITE}, TEST)
            for name in [*worker._LIBRARY, "site-packages/private"]:
                file = Path(runtime) / "Lib" / (name + ".py")
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(b"# example")
            with mock.patch.object(worker.sys, "base_prefix", runtime):
                worker._stage(root, sources)
            with ZipFile(root / "sources.zip") as f:
                self.assertEqual(set(f.namelist()), {PATH, TEST, "helpers/__init__.py", "tests/__init__.py"})
                self.assertEqual(f.read(PATH), ADD.encode())
                self.assertEqual(f.read(TEST), SUITE.encode())
            with ZipFile(root / "stdlib.zip") as f:
                self.assertIn("unittest/runner.py", f.namelist())
                self.assertFalse(any(name.startswith(("socket", "ctypes", "site", "subprocess", "venv"))
                                     for name in f.namelist()))
            self.assertEqual({f.name for f in root.iterdir()}, {"sources.zip", "stdlib.zip"})

    def test_rejects_invalid_names_collisions_and_unbounded_input(self):
        with mock.patch.object(worker, "_isolated") as run:
            for path in (None, 2, "", "a.PY", ".git/hook.py", "test.txt", "../demo.py", "a-b.py",
                         "a//b.py", r"a\b.py", "C:/a.py", "/a.py", "os.py", "unittest/runner.py",
                         "None.py", "a/for.py", "nul.py", "aux/t.py", "COM1/a.py", "LPT0.py", "foo:bar.py",
                         "a\n.py", "a.py\n", "a." * 100 + "py", "__init__.py", "a/__INIT__.py",
                         "__main__.py", "π.py"):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    worker.check_candidate(path, ADD, {}, "")
            for sources, test in (({PATH: ADD}, ""), ({PATH.upper()[:-3] + ".py": ADD}, ""),
                                  ({"helpers.py": ADD}, ""), ({TEST: SUITE}, "other.py"),
                                  ({"../test.py": SUITE}, ""), ({"x.py": b"abc"}, ""), ({}, None),
                                  ({f"a{x}.py": "" for x in range(33)}, ""), (None, "")):
                with self.assertRaises(ValueError):
                    worker.check_candidate(PATH, ADD, sources, test)
            for text in (b"abc", None, "\0", "x" * (2 * 1024 * 1024 + 1)):
                with self.assertRaises(ValueError):
                    worker.check_candidate(PATH, text, {}, "")
            run.assert_not_called()

    def test_accepts_only_one_matching_frame_and_consistent_test_count(self):
        with mock.patch.object(worker.secrets, "token_hex", return_value="nonce"):
            for test, count in ((TEST, 2), ("", 0)):
                for ok in (True, False):
                    expected = dict(passed=ok, count=count, output="sample")
                    output = json.dumps(["nonce", ok, count, "sample", None]).encode()
                    with mock.patch.object(worker, "_isolated", return_value=(0, output)) as run:
                        self.assertEqual(worker.check_candidate(PATH, ADD, {TEST: SUITE}, test), expected)
                    self.assertEqual(run.call_count, 1)
                    self.assertNotIn(ADD, worker._RUNNER)

            good = b'["nonce",true,1,"ok",null]'
            for output in (b"", good * 2, b'["nonce",true,0,"ok",null]', b'["nonce",true,true,"ok",null]',
                           b'["nonce",true,-1,"ok",null]', b'["nonce",1,1,"ok",null]', b'["nonce",true,1,[],null]',
                           b'["wrong",true,1,"ok",null]', b"extra " + good, b"\xff", good + b"extra",
                           b'["nonce",true,1,"ok"]', b'["nonce",true,1,"' + b"x" * 9000 + b'",null]'):
                with mock.patch.object(worker, "_isolated", return_value=(0, output)), self.assertRaises(ValueError):
                    worker.check_candidate(PATH, ADD, {TEST: SUITE}, TEST)
            with mock.patch.object(worker, "_isolated", return_value=(0, good)), self.assertRaises(ValueError):
                worker.check_candidate(PATH, ADD, {}, "")

    def test_required_initializer_must_be_explicitly_selected(self):
        initializer = "helpers/__init__.py"
        self.assertEqual(worker.package_initializers((PATH, TEST, "helpers/nested/x.py")),
                         (initializer, "helpers/nested/__init__.py", "tests/__init__.py"))
        with mock.patch.object(worker, "_isolated") as run:
            for required in ((initializer,), ("unrelated/__init__.py",), (None,)):
                with self.subTest(required=required), self.assertRaisesRegex(ValueError, "initializer"):
                    worker.check_candidate(PATH, ADD, {TEST: SUITE}, TEST, required_initializers=required)
            run.assert_not_called()
        selected = {TEST: SUITE, initializer: "REGISTERED = True"}
        staged = worker._sources(PATH, ADD, selected, TEST, required_initializers=(initializer,))
        self.assertEqual(staged[initializer], b"REGISTERED = True")

    def test_case_digest_preserves_case_and_subtest_identity_with_multiplicity(self):
        case = ["case", "fixture.Tests.test_add"]
        subtest = ["subtest", "fixture.Tests.test_add (b=8)"]
        entries = [case, subtest, case, subtest]

        def respond(cases, *, passed=True, count=2, **options):
            frame = json.dumps(["nonce", passed, count, "trial result", cases]).encode()
            with mock.patch.object(worker.secrets, "token_hex", return_value="nonce"), mock.patch.object(
                    worker, "_isolated", return_value=(0, frame)):
                return worker.check_candidate(PATH, ADD, {TEST: SUITE}, TEST, **options)

        baseline = respond(entries, passed=False, collect_case_digest=True)
        self.assertFalse(baseline["passed"])
        self.assertRegex(baseline["case_digest"], r"^[0-9a-f]{64}$")
        expected = {"expected_case_digest": baseline["case_digest"]}
        self.assertTrue(respond(list(reversed(entries)), **expected)["passed"])
        for changed in (
            [case, subtest, ["case", "fixture.Tests.test_other"], subtest],
            [case, subtest, case, ["subtest", "fixture.Tests.test_add (b=9)"]],
            [case, subtest, case],
            None,
        ):
            with self.subTest(changed=changed):
                result = respond(changed, **expected)
                self.assertFalse(result["passed"])
                self.assertEqual(result["count"], 2)
                self.assertIn("baseline", result["output"])
        with self.assertRaises(ValueError):
            respond(entries, collect_case_digest=False)
        for malformed in ([], [["case", "one"]], [["other", "one"]], [["case", "z" * 513]],
                          [case, case] + [["subtest", "z" * 500]] * 20):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                respond(malformed, **expected)

    def test_syntax_only_keeps_case_evidence_empty_and_rejects_a_baseline(self):
        frame = b'["nonce",true,0,"Python syntax passed. No tests ran.",null]'
        with mock.patch.object(worker.secrets, "token_hex", return_value="nonce"), mock.patch.object(
                worker, "_isolated", return_value=(0, frame)) as run:
            result = worker.check_candidate(PATH, ADD, {}, "", collect_case_digest=True)
            self.assertTrue(result["passed"])
            self.assertIsNone(result["case_digest"])
            with self.assertRaisesRegex(ValueError, "selected test file"):
                worker.check_candidate(PATH, ADD, {}, "", expected_case_digest="a" * 64)
            run.assert_called_once()

    def test_only_strict_addition_of_subtests_qualifies_for_review(self):
        case = ["case", "fixture.Tests.test_add"]
        original = ["subtest", "fixture.Tests.test_add (a=1)"]
        extra = ["subtest", "fixture.Tests.test_add (a=2)"]

        def run(cases, *, passed=True, count=1, **options):
            frame = json.dumps(["nonce", passed, count, "fixture result", cases]).encode()
            with (mock.patch.object(worker.secrets, "token_hex", return_value="nonce"),
                  mock.patch.object(worker, "_isolated", return_value=(0, frame))):
                return worker.check_candidate(PATH, ADD, {TEST: SUITE}, TEST, **options)

        baseline = run([case, original], passed=False, collect_case_evidence=True)
        options = dict(expected_case_digest=baseline["case_digest"], expected_case_evidence=baseline["case_evidence"])
        equal = run([original, case], **options)
        self.assertTrue(equal["passed"])
        self.assertFalse(equal["additional_subtests"])
        expanded = run([extra, original, case], **options)
        self.assertTrue(expanded["passed"])
        self.assertTrue(expanded["additional_subtests"])
        self.assertNotEqual(expanded["case_digest"], baseline["case_digest"])
        for cases, count in ((None, 1), ([case], 1), ([case, extra], 1),
                             ([case, original, original, extra], 1),
                             ([case, original, ["case", "fixture.Other.test_other"]], 2)):
            with self.subTest(cases=cases):
                result = run(cases, count=count, **options)
                self.assertFalse(result["passed"])
                self.assertFalse(result["additional_subtests"])
        failed = run([case, original, extra], passed=False, **options)
        self.assertFalse(failed["passed"])
        self.assertFalse(failed["additional_subtests"])
        self.assertEqual(failed["output"], "fixture result")

    def test_runner_preserves_real_unittest_identities_and_initializer_errors(self):
        # Exercise the actual frame and runner with fixed synthetic code and the
        # test interpreter. AppContainer setup is covered by the separate probe.
        constants, _, bootstrapped = worker._RUNNER.partition("import sys\n")
        _, separator, runner = bootstrapped.partition('sys.path.append("stdlib.zip")\n')
        self.assertTrue(separator)

        def synthetic_child(sources, payload, cancelled):
            with TemporaryDirectory() as folder:
                with ZipFile(Path(folder) / "sources.zip", "w") as archive:
                    for name, raw in sources.items():
                        archive.writestr(name, raw)
                process = subprocess.run([sys.executable, "-I", "-B", "-c", constants + "import sys\n" + runner],
                                         cwd=folder, input=payload, capture_output=True, timeout=5)
            self.assertEqual(process.returncode, 0, process.stderr.decode("utf-8", "replace"))
            return process.returncode, process.stdout

        test = """from helpers.maths import add, DISCOUNT
from unittest import TestCase

class Cases(TestCase):
    def test_discount(self):
        self.assertEqual(add(1, 2), 3)
    def test_invoice(self):
        self.assertEqual(add(2, 3), 1)

def load_tests(loader, tests, pattern):
    return loader.suiteClass([Cases('test_discount' if DISCOUNT else 'test_invoice')])
"""
        with mock.patch.object(worker, "_isolated", side_effect=synthetic_child):
            baseline = worker.check_candidate(PATH, ADD.replace("+", "-") + "DISCOUNT = True\n",
                                              {TEST: test}, TEST, collect_case_digest=True)
            self.assertFalse(baseline["passed"])
            self.assertRegex(baseline["case_digest"], r"^[0-9a-f]{64}$")
            for code, passed in ((ADD + "DISCOUNT = True\n", True),
                                 (ADD.replace("+", "-").replace("a - b", "b - a") + "DISCOUNT = False\n", False)):
                result = worker.check_candidate(PATH, code, {TEST: test}, TEST,
                                                expected_case_digest=baseline["case_digest"])
                self.assertEqual((result["passed"], result["count"]), (passed, 1))
                if not passed:
                    self.assertIn("differ from the baseline", result["output"])

            initializer = "helpers/__init__.py"
            selected = {TEST: SUITE, initializer: "from .maths import add\nREGISTERED = add(1, 0)\n"}
            candidate = ADD.replace("    return", "    if a == 1:\n        raise ValueError('fixture registration')\n    return")
            self.assertTrue(worker.check_candidate(PATH, candidate, {TEST: SUITE}, TEST)["passed"])
            result = worker.check_candidate(PATH, candidate, selected, TEST,
                                            required_initializers=(initializer,), collect_case_digest=True)
            self.assertFalse(result["passed"])
            self.assertIsNone(result["case_digest"])
            self.assertIn("fixture registration", result["output"])
            skipped = SUITE.replace("self.assertEqual", "self.skipTest('fixture skip')\n        self.assertEqual")
            result = worker.check_candidate(PATH, ADD, {TEST: skipped}, TEST, collect_case_digest=True)
            self.assertFalse(result["passed"])
            self.assertIsNone(result["case_digest"])
            self.assertIn("skipped", result["output"])

            subtests = SUITE.replace("        self.assertEqual(add(5, 8), 13)",
                                     "        self.assertEqual(add(5, 8), 13)\n"
                                     "        for number in (1, 2):\n"
                                     "            with self.subTest(number=number):\n"
                                     "                self.assertEqual(add(5, number), 5 + number)")
            baseline = worker.check_candidate(PATH, ADD.replace("+", "-"), {TEST: subtests}, TEST,
                                              collect_case_evidence=True)
            options = dict(expected_case_digest=baseline["case_digest"], expected_case_evidence=baseline["case_evidence"])
            result = worker.check_candidate(PATH, ADD, {TEST: subtests}, TEST, **options)
            self.assertEqual((result["passed"], result["count"], result["additional_subtests"]), (True, 1, True))
            result = worker.check_candidate(PATH, ADD, {TEST: skipped}, TEST, **options)
            self.assertFalse(result["passed"])
            self.assertFalse(result["additional_subtests"])

    def test_busy_stop_timeout_sandbox_and_protocol_failures_never_retry(self):
        with worker._BUSY, mock.patch.object(worker, "_isolated") as run, self.assertRaisesRegex(ValueError, "busy"):
            worker.check_candidate(PATH, ADD, {}, "")
        run.assert_not_called()
        with self.assertRaises(InterruptedError):
            worker.check_candidate(PATH, ADD, {}, "", cancelled=lambda: True)
        for failure, kind in ((OSError("private"), ValueError), (ValueError("private"), ValueError),
                              ((1, b"private"), ValueError), (InterruptedError(), InterruptedError),
                              (TimeoutError(), TimeoutError)):
            with mock.patch.object(worker, "_isolated", side_effect=[failure]) as run, self.assertRaises(kind) as error:
                worker.check_candidate(PATH, ADD, {}, "")
            self.assertNotIn("private", str(error.exception))
            self.assertEqual(run.call_count, 1)
            self.assertFalse(worker._BUSY.locked())


def windows_probe():
    """Run synthetic inputs only, never a user's repository."""
    def expect(source, suite, passed, count, hint=""):
        result = worker.check_candidate(PATH, source, {TEST: suite} if suite else {}, TEST if suite else "")
        if (result["passed"], result["count"]) != (passed, count) or hint not in result["output"]:
            raise AssertionError(result)

    expect("raise AssertionError('Should not run')", "", True, 0)
    expect("if :\n", "", False, 0, "SyntaxError")
    expect(ADD.replace("+", "-"), SUITE, False, 1, "AssertionError")
    expect(ADD, SUITE, True, 1)
    expect(ADD, "from helpers.maths import add", False, 0, "No tests")
    expect(ADD, SUITE.replace("self.assertEqual", "self.skipTest('skip')\n        self.assertEqual"), False, 1)
    expect(ADD, SUITE.replace("from helpers.maths import add", "def add(a,b): return a+b"), False, 1)
    expect(ADD, "import socket\n" + SUITE, False, 0, "ModuleNotFoundError")

    subtests = """from helpers.maths import add, CASES
from unittest import TestCase

class Tests(TestCase):
    def test_add(self):
        for other in CASES:
            with self.subTest(other=other):
                self.assertEqual(add(5, other), 5 + other)
"""
    baseline = worker.check_candidate(PATH, ADD.replace("+", "-") + "CASES = (1, 2)\n",
                                      {TEST: subtests}, TEST, collect_case_digest=True)
    if baseline["passed"] or baseline["count"] != 1 or baseline["case_digest"] is None:
        raise AssertionError(baseline)
    for cases, expected_pass in (((2, 1), True), ((2, 3), False)):
        candidate = worker.check_candidate(
            PATH, ADD + f"CASES = {cases!r}\n", {TEST: subtests}, TEST,
            expected_case_digest=baseline["case_digest"],
        )
        if candidate["passed"] != expected_pass or candidate["count"] != 1:
            raise AssertionError(candidate)
    for suite in (SUITE.replace("self.assertEqual", "self.skipTest('skip')\n        self.assertEqual"),
                  SUITE.replace("    def test_add", "    @unittest.expectedFailure\n    def test_add"),
                  "raise ValueError('fixture import error')\n" + SUITE):
        result = worker.check_candidate(PATH, ADD, {TEST: suite}, TEST, collect_case_digest=True)
        if result["passed"] or result["case_digest"] is not None:
            raise AssertionError(result)

    registration = "from .maths import add\nREGISTERED = add(1, 0)\n"
    initializer = "helpers/__init__.py"
    candidate = ADD.replace("    return", "    if a == 1:\n        raise ValueError('registration failed')\n    return")
    baseline = worker.check_candidate(
        PATH, ADD, {TEST: SUITE, initializer: registration}, TEST, required_initializers=(initializer,),
    )
    if not baseline["passed"]:
        raise AssertionError(baseline)
    expect(candidate, SUITE, True, 1)
    result = worker.check_candidate(
        PATH, candidate, {TEST: SUITE, initializer: registration}, TEST, required_initializers=(initializer,),
    )
    if result["passed"] or "registration failed" not in result["output"]:
        raise AssertionError(result)
    with TemporaryDirectory() as folder:
        private = Path(folder).resolve() / "unshared.txt"
        private.write_text("synthetic", encoding="ascii")
        checks = (f"with self.assertRaises(PermissionError):\n            open({str(private)!r})\n"
                  "        with self.assertRaises(PermissionError):\n            open('sources.zip', 'ab')\n"
                  "        self.assertEqual")
        expect(ADD, SUITE.replace("self.assertEqual", checks), True, 1)
    try:
        worker.check_candidate(PATH, "import os\nos.write(1, b'passed')\nos._exit(0)", {TEST: SUITE}, TEST)
    except ValueError:
        pass
    else:
        raise AssertionError("Unexpected worker output was accepted.")
    print("Windows repository trials passed.")


if __name__ == "__main__":
    windows_probe()
