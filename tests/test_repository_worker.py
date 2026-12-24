"""Simulated worker boundary checks. The Windows probe runs only when invoked directly."""
import json
from pathlib import Path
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
                    output = json.dumps(["nonce", ok, count, "sample"]).encode()
                    with mock.patch.object(worker, "_isolated", return_value=(0, output)) as run:
                        self.assertEqual(worker.check_candidate(PATH, ADD, {TEST: SUITE}, test), expected)
                    self.assertEqual(run.call_count, 1)
                    self.assertNotIn(ADD, worker._RUNNER)

            good = b'["nonce",true,1,"ok"]'
            for output in (b"", good * 2, b'["nonce",true,0,"ok"]', b'["nonce",true,true,"ok"]',
                           b'["nonce",true,-1,"ok"]', b'["nonce",1,1,"ok"]', b'["nonce",true,1,[]]',
                           b'["wrong",true,1,"ok"]', b"extra " + good, b"\xff", good + b"extra",
                           b'["nonce",true,1,"' + b"x" * 9000 + b'"]'):
                with mock.patch.object(worker, "_isolated", return_value=(0, output)), self.assertRaises(ValueError):
                    worker.check_candidate(PATH, ADD, {TEST: SUITE}, TEST)
            with mock.patch.object(worker, "_isolated", return_value=(0, good)), self.assertRaises(ValueError):
                worker.check_candidate(PATH, ADD, {}, "")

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
