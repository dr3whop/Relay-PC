"""Simulated Git calls. No remote, credential store or working tree is used."""
from contextlib import redirect_stderr, redirect_stdout
import io
import os
import subprocess
from unittest import TestCase, mock

from tools import relay_sync as sync


COMMIT = "a" * 40
BRANCH = "fix/example"


class SyncTests(TestCase):
    def setUp(self):
        self.log = self.enterContext(redirect_stderr(io.StringIO()))
        self.out = self.enterContext(redirect_stdout(io.StringIO()))
        self.run_git = self.enterContext(mock.patch.object(subprocess, "run"))

    def replies(self, *lines):
        self.run_git.side_effect = [
            line if isinstance(line, Exception) else subprocess.CompletedProcess([], 0, line.encode())
            for line in lines
        ]

    def test_background_calls_suppress_prompts_in_child_only(self):
        flags = dict(GCM_INTERACTIVE="1", GIT_TERMINAL_PROMPT="1", GIT_ASKPASS="ui", SSH_ASKPASS="ui")
        self.replies("", sync.ORIGIN, "", sync.ORIGIN, "example")
        with mock.patch.dict(os.environ, flags):
            self.assertEqual(sync.main(["fetch"]), 0)
            self.assertEqual(sync.main(["heads"]), 0)
            self.assertEqual({key: os.environ[key] for key in flags}, flags)
        self.assertEqual(self.out.getvalue(), "example\n")
        self.assertEqual(self.run_git.call_args_list[2].args[0][-1],
                         "refs/heads/main:refs/remotes/origin/main")
        for call in self.run_git.call_args_list:
            self.assertIn("credential.interactive=false", call.args[0])
            self.assertIn("core.askPass=", call.args[0])
            self.assertEqual(call.kwargs["stdin"], subprocess.DEVNULL)
            self.assertTrue(call.kwargs["check"])
            env = call.kwargs["env"]
            self.assertEqual((env["GCM_INTERACTIVE"], env["GIT_TERMINAL_PROMPT"]), ("0", "0"))
            self.assertNotIn("GIT_ASKPASS", env)
            self.assertNotIn("SSH_ASKPASS", env)

    def test_push_exact_reviewed_commit_and_reject_changed_head_or_destination(self):
        for remote, branch, head in (("different", BRANCH, COMMIT), (sync.ORIGIN, "main", COMMIT),
                                     (sync.ORIGIN, BRANCH, "b" * 40)):
            self.replies("", sync.ORIGIN, remote, head)
            self.assertEqual(sync.main(["push", branch, COMMIT]), 1)
        self.replies("", sync.ORIGIN, sync.ORIGIN, COMMIT, "")
        self.assertEqual(sync.main(["push", BRANCH, COMMIT]), 0)
        commands = [call.args[0] for call in self.run_git.call_args_list if "push" in call.args[0]]
        self.assertEqual(len(commands), 1)
        self.assertEqual(commands[0][-2:], ["origin", f"{COMMIT}:refs/heads/{BRANCH}"])

    def test_access_failure_or_timeout_stops_without_retry_or_raw_output(self):
        for exc in (subprocess.CalledProcessError(128, "private"), subprocess.TimeoutExpired("private", 3)):
            self.run_git.reset_mock()
            self.replies("", sync.ORIGIN, sync.ORIGIN, COMMIT, exc)
            self.assertEqual(sync.main(["push", BRANCH, COMMIT]), 1)
            self.assertEqual(self.run_git.call_count, 5)
            self.assertNotIn("private", self.log.getvalue())
            self.assertIn("GitHub connection", self.log.getvalue())
