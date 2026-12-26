"""Throwaway test suites and scripted failures, without a Relay profile."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from unittest import TestCase, mock, skipUnless

import source_checks as checks


class SourceChecks(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.root / "tools").mkdir()
        self.tests = self.root / "tests"
        self.tests.mkdir()
        (self.tests / "__init__.py").touch()
        self.python = ["tests.test_example.Example.test_number"]
        self.node = ["number"]
        self.manifest = self.root / "tools/required_tests.json"
        self.manifest.write_text(json.dumps(dict(python=self.python, node=self.node)))
        (self.root / "relay.py").touch()
        self.never = lambda: False

    def scripted(self, results):
        actual = checks._required
        def required(root):
            if root == checks._ROOT:
                return {"python": set(self.python), "node": set(self.node)}
            return actual(root)
        self.enterContext(mock.patch.object(checks, "_required", side_effect=required))
        self.enterContext(mock.patch.object(checks.shutil, "which", return_value=sys.executable))
        return self.enterContext(mock.patch.object(checks, "_phase", side_effect=results))

    def test_pass_requires_all_suites_and_distinct_complete_ids(self):
        phase = self.scripted([True, self.python, self.node, False, True, [],
                               True, self.python, ["unrelated"],
                               True, self.python, self.node * 2])
        self.assertEqual(checks.run(self.root, self.never),
                         "1 Python and 1 JavaScript tests and dependency checks passed.")
        self.assertEqual([entry.args[1] for entry in phase.call_args_list],
                         ["dependencies", "python", "node"])
        for reason in ("Dependency", "Python", "JavaScript", "JavaScript"):
            with self.assertRaisesRegex(ValueError, reason):
                checks.run(self.root, self.never)

    def test_manifest_reduction_and_live_root_rejected_before_execution(self):
        phase = self.scripted([])
        self.assertRaises(ValueError, checks.run, checks._ROOT, self.never)
        for ids in ([], ["different"], self.python * 2):
            self.manifest.write_text(json.dumps(dict(python=ids, node=self.node)))
            self.assertRaises(ValueError, checks.run, self.root, self.never)
        phase.assert_not_called()

    def test_cancel_timeout_and_launch_failure_never_report_success(self):
        phase = self.scripted([OSError("private directory")])
        with self.assertRaisesRegex(ValueError, "cancelled"):
            checks.run(self.root, lambda: True)
        with mock.patch.object(checks, "_TIMEOUT", 0), self.assertRaisesRegex(ValueError, "timed out"):
            checks.run(self.root, self.never)
        phase.assert_not_called()
        with self.assertRaisesRegex(ValueError, "Dependency") as error:
            checks.run(self.root, self.never)
        self.assertNotIn("private", str(error.exception))

    def test_worker_checks_only_candidate_with_installed_harness_and_fresh_profile(self):
        (self.root / "tools/patch_report.py").write_text("raise RuntimeError('candidate harness')")
        (self.tests / "test_example.py").write_text(
            "import os, unittest, relay\n"
            "class Example(unittest.TestCase):\n"
            "    def test_number(self):\n"
            "        self.assertEqual(relay.answer, 23)\n"
            "        self.assertEqual(os.environ['LOCALAPPDATA'], os.environ['HOME'])\n"
            "        self.assertNotIn('RELAY_PRIVATE_TEST', os.environ)\n")
        (self.root / "relay.py").write_text("answer = 23\n")
        with mock.patch.dict(os.environ, RELAY_PRIVATE_TEST="hidden"):
            self.assertEqual(checks._phase(self.root, "python", Path(sys.executable), self.never), self.python)

    def test_worker_rejects_unimported_syntax_error_and_skipped_test(self):
        (self.tests / "test_example.py").write_text(
            "import unittest\n"
            "class Example(unittest.TestCase):\n"
            "    def test_number(self): self.skipTest('not run')\n")
        self.assertRaises(ValueError, checks._phase, self.root, "python", Path(sys.executable), self.never)
        (self.tests / "test_example.py").write_text(
            "import unittest\n"
            "class Example(unittest.TestCase):\n"
            "    def test_number(self): self.assertEqual(2+2, 4)\n")
        (self.root / "unimported.py").write_text("bad syntax!\n")
        self.assertRaises(ValueError, checks._phase, self.root, "python", Path(sys.executable), self.never)

    def test_cancellation_stops_a_running_worker(self):
        (self.tests / "test_example.py").write_text(
            "import time, unittest\n"
            "from pathlib import Path\n"
            "class Example(unittest.TestCase):\n"
            "    def test_number(self):\n"
            "        Path('started').touch()\n"
            "        time.sleep(15)\n")
        deadline = time.monotonic() + 10
        def cancel():
            if (self.root / "started").exists():
                raise checks._Interrupted
            self.assertLess(time.monotonic(), deadline)
        self.assertRaises(checks._Interrupted, checks._phase, self.root, "python", Path(sys.executable), cancel)

    @skipUnless(os.name == "nt", "Windows service handoff")
    def test_probe_keeps_healthy_child_and_terminates_failed_trials(self):
        env = checks._environment(self.root, Path(sys.executable))
        program = self.root / "trial.py"
        program.write_text(
            "import os, time\n"
            "from pathlib import Path\n"
            "root = Path.cwd()\n"
            "(root / 'ready').touch()\n"
            "for _ in range(150):\n"
            "    if (root / 'release').exists():\n"
            "        os.chdir(root.parent)\n"
            "        (root / 'finished').touch()\n"
            "        break\n"
            "    time.sleep(.05)\n")
        command = [sys.executable, "-I", "-B", str(program)]
        ready = self.root / "ready"
        def reject():
            if ready.exists():
                raise RuntimeError("private error")
        with self.assertRaisesRegex(ValueError, "startup"):
            checks.probe_server(command, self.root, env, reject)
        self.assertTrue(ready.exists())
        ready.unlink()
        with self.assertRaises(ValueError):
            checks.probe_server([sys.executable, "-I", "-c", "pass"], self.root, env, lambda: False)
        checks.probe_server(command, self.root, env, ready.exists)
        self.assertFalse((self.root / "finished").exists())
        (self.root / "release").touch()
        for _ in range(80):
            if (self.root / "finished").exists():
                break
            time.sleep(.05)
        self.assertTrue((self.root / "finished").exists())
        # The venv launcher's working directory can outlive the script's last
        # write. Wait for the real handle to close before dropping the fixture.
        checks._wait_for_folder(self.root)
