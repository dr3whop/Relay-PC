"""Synthetic first drafts and real versioned modules in an isolated profile."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import approved_code
from code_worker import preview_patch
from git_connection import _git
from gpu_queue import GPUQueue
import learning
import repository_coding
from source_improvements import Controller
from tests import test_review_learning as jobs


class PatchPreviewTests(TestCase):
    def test_preview_counts_only_changed_lines_and_labels_new_files(self):
        files = {"z.py": b"keep\r\n--old", "same.py": b"same\n"}
        changes = {"z.py": b"keep\r\n++new\r\n", "new.py": b"value = 1\n",
                   "same.py": files["same.py"]}
        preview = preview_patch(files, changes)
        self.assertEqual(preview["files"], [
            {"path": "new.py", "added": 1, "removed": 0},
            {"path": "z.py", "added": 1, "removed": 1},
        ])
        self.assertEqual((preview["fileCount"], preview["added"], preview["removed"], preview["risk"]),
                         (2, 2, 1, "medium"))
        self.assertEqual(preview["diff"],
                         "--- /dev/null\n+++ b/new.py\n@@ -0,0 +1 @@\n+value = 1\n"
                         "--- a/z.py\n+++ b/z.py\n@@ -1,2 +1,2 @@\n keep\r\n"
                         "---old\n\\ No newline at end of file\n+++new\r\n")

    def test_risk_uses_count_churn_and_core_hubs(self):
        cases = [
            ({"a.py": b"x\n" * 40}, "low", []),
            ({"a.py": b"x\n" * 41}, "medium", []),
            ({"a.py": b"x\n" * 201}, "high", []),
            (dict.fromkeys(("a.py", "b.py", "c.py"), b"x\n"), "high", []),
            ({"Relay.py": b"x\n"}, "high", ["Relay.py"]),
            ({"web/app.js": b"x\n"}, "high", ["web/app.js"]),
        ]
        for changes, risk, hubs in cases:
            with self.subTest(paths=list(changes), risk=risk):
                preview = preview_patch({}, changes)
                self.assertEqual((preview["risk"], preview["coreHubs"]), (risk, hubs))

    def test_repository_checkpoint_pins_reviewed_head_without_resetting_edits(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            def git(*args):
                return _git(root, *args).decode().strip()

            git("init", "-q")
            git("-c", "user.name=Relay", "-c", "user.email=relay@localhost", "-c", "commit.gpgSign=false",
                "commit", "-q", "--allow-empty", "-m", "Base")
            commit = git("rev-parse", "HEAD")
            (root / "draft.py").write_bytes(b"x = 1\n")
            git("add", "draft.py")
            before = git("status", "--porcelain")
            branch = git("branch", "--show-current")
            checkpoint = approved_code.repository_checkpoint(root, commit, branch=branch)
            self.assertRegex(checkpoint["tag"], r"^relay-checkpoint-\d{8}T\d{6}Z-[0-9a-f]{8}$")
            self.assertEqual(checkpoint["commit"], commit)
            self.assertEqual(git("rev-parse", "refs/tags/" + checkpoint["tag"]), commit)
            self.assertEqual(git("rev-parse", "HEAD"), commit)
            self.assertEqual(git("status", "--porcelain"), before)
            self.assertEqual((root / "draft.py").read_bytes(), b"x = 1\n")
            with self.assertRaises(ValueError):
                approved_code.repository_checkpoint(root, "0" * len(commit), branch=branch)
            git("switch", "-qc", "same-base")
            with self.assertRaises(ValueError):
                approved_code.repository_checkpoint(root, commit, branch=branch)
            self.assertEqual(git("tag", "--list"), checkpoint["tag"])

    def test_repository_save_records_checkpoint_and_exact_file_backup(self):
        root = Path("repo")
        core = mock.Mock()
        core.desk.root = Path("profile")
        path = "module.py"
        commit = "a" * 40
        job = dict(id="job", context={"repository": dict(path=path, commit=commit, branch="main", test="")})
        preview = preview_patch({path: b"old\n"}, {path: b"new\n"})
        plan = dict(kind="repository", path=path, test="", content="new\n",
                    diff=preview.pop("diff"), patchSummary=preview)
        checkpoint = dict(tag="relay-checkpoint-20261225T120000Z-12345678", commit=commit)
        with (mock.patch.object(repository_coding, "_authorize", return_value=root),
              mock.patch.object(repository_coding, "_snapshot",
                                return_value=({"hashes": {path: "old-hash"}}, {path: b"old\n"})),
              mock.patch.object(repository_coding, "repository_checkpoint", return_value=checkpoint) as tag,
              mock.patch.object(repository_coding.fs, "commit", return_value="backup.py") as save,
              mock.patch.object(repository_coding.fs, "read", return_value=b"new\n")):
            repository_coding._save(core, job, plan, "Reviewed")
        tag.assert_called_once_with(root, commit, branch="main")
        self.assertEqual(save.call_args.args, (root, path, b"new\n", "old-hash", core.desk.root / "Backups"))
        self.assertTrue(callable(save.call_args.kwargs["before_replace"]))
        finished = core.update.call_args.kwargs
        record = json.loads(finished["context"])
        self.assertEqual(finished["state"], "done")
        self.assertEqual(record["codePatchSummary"], preview)
        self.assertEqual(record["codeRestore"],
                         dict(checkpoint, path=path, backup="backup.py", created=False, status="verified"))


class SourceImprovementTests(TestCase):
    def test_friction_groups_distinct_jobs_and_excludes_temporary_ones(self):
        fixture = jobs.ReviewProgress()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        core = fixture.core
        for index in range(3):
            job = core.job(fixture.run_task("Calculate 1 + 2. Return only a number.", "3")["id"])
            job["context"]["temporary"] = index == 2
            learning.friction(job, "user correction", "orchestrator.py")
            learning.record_friction(core, job)
            learning.record_friction(core, job)
        candidate, = learning.improvement_candidates(core)
        self.assertEqual((candidate["count"], candidate["priority"], candidate["target"]),
                         (2, 6, "orchestrator.py"))
        learning.handle_candidate(core, candidate)
        self.assertEqual(learning.improvement_candidates(core), [])

    def test_patch_checks_only_matching_suites_and_keeps_test_files_fixed(self):
        files = {"orchestrator.py": b"original", "tests/test_orchestrator.py": b"suite"}
        changes = {"orchestrator.py": b"updated"}
        with mock.patch("code_worker.check_patch", return_value="AssertionError: wrong result") as run:
            _, failure = approved_code.verify_patch(files, changes, lambda: False)
            self.assertIn("AssertionError", failure)
            self.assertEqual(run.call_args.args, (files | changes, changes, {"test_orchestrator"}))
            with self.assertRaises(ValueError):
                approved_code.verify_patch(files, {"tests/test_orchestrator.py": b"fake"}, lambda: False)
            self.assertEqual(run.call_count, 1)

    def test_retries_use_traceback_and_default_mode_stops_at_verified_review(self):
        controller = Controller.__new__(Controller)
        controller.core = mock.MagicMock()
        controller.core.gpu = GPUQueue()
        controller._cancelled = mock.Mock(return_value=False)
        controller._current = mock.Mock()
        controller.key = "test"
        originals = {"orchestrator.py": b"x = 1\n"}
        controller._snapshot = mock.Mock(return_value=originals)
        controller._install = mock.Mock()
        candidate = {"target": "orchestrator.py", "kind": "user correction"}
        notes = {"action": "Review this edit.", "change": "Use the corrected value.", "purpose": "Fix routing."}
        with (mock.patch("source_improvements.source_proposal.propose",
                         return_value=("Fix routing", {"orchestrator.py": "x = 2\n"})) as propose,
              mock.patch("source_improvements.source_proposal.explain", return_value=notes),
              mock.patch("source_improvements.approved_code.verify_patch",
                         side_effect=[("report","traceback"), ("report","")])):
            controller._generate({}, "local-model", "", candidate, False, False)
        self.assertEqual(propose.call_count, 2)
        self.assertEqual(propose.call_args.args[2], {"orchestrator.py": "x = 1\n"})
        self.assertIn("traceback", propose.call_args.kwargs["repair"])
        self.assertEqual(controller.state, "proposed")
        self.assertEqual(controller.proposal["explanation"]["risk"], "high")
        self.assertIn("-x = 1\n+x = 2\n", controller.proposal["diff"])
        controller._install.assert_not_called()

    def test_dependency_diff_requires_explicit_approval_even_with_auto_apply(self):
        controller = Controller.__new__(Controller)
        controller.core = mock.MagicMock()
        controller.core.gpu = GPUQueue()
        controller._cancelled = mock.Mock(return_value=False)
        controller._current = mock.Mock()
        controller._auto_apply = mock.Mock(return_value=True)
        controller.key = "test"
        files = {"orchestrator.py": b"x = 1\n", "tests/test_orchestrator.py": b"# suite"}
        controller._snapshot = mock.Mock(return_value=files)
        proposal = ("Add clipboard support", {"orchestrator.py": "import pyperclip\nx = 1\n"})
        notes = {"action": "Review the patch.", "change": "Use a clipboard reader.", "purpose": "Summarize text."}
        with (mock.patch("source_improvements.source_proposal.propose", return_value=proposal),
              mock.patch("source_improvements.source_proposal.explain", return_value=notes),
              mock.patch("code_worker.install_proposed_tools") as install,
              mock.patch("code_worker.check_patch", return_value="assertion failed") as test,
              mock.patch("source_improvements._quiet", return_value=True),
              mock.patch("source_improvements.update.freeze") as freeze):
            controller._generate({}, "local-model", "orchestrator.py", None, False, True)
            self.assertEqual(controller.state, "proposed")
            self.assertIn("pyperclip", controller.message)
            install.assert_not_called()
            test.assert_not_called()
            with self.assertRaisesRegex(ValueError, "approved tool list changed"):
                approved_code.verify_patch(files, controller.proposal["changes"], controller._cancelled,
                                           approved_tools=("psutil",))
            controller._install({}, controller.proposal)
            install.assert_called_once_with(("pyperclip",), controller._cancelled)
            test.assert_called_once()
            freeze.assert_not_called()
            self.assertEqual(controller.state, "failed")


class ApprovedCode(TestCase):
    def setUp(self):
        self.f = jobs.ReviewProgress()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.core, self.run_task = self.f.core, self.f.run_task
        self.call = self.f.f.call
        self.modules = self.core.desk.root / "ApprovedCode"

    def prepare(self):
        self.first = self.run_task("Calculate (8 + 4) * 3. Return only a number.", "20")
        self.run_task("Calculate 6 + 2 * 7. Return only a number.", "56")
        proposal, = self.call()["codeChanges"]
        self.assertEqual(proposal["state"], "proposed")
        self.assertIn("def improve(", proposal["source"])
        self.assertIn("+++ b/ApprovedCode/", proposal["diff"])
        self.assertEqual(proposal["patchSummary"]["fileCount"], 1)
        self.assertFalse(self.modules.exists())
        return proposal

    def approve(self, proposal):
        return self.call("approve_code", id=proposal["id"])["codeChanges"][0]

    def test_review_exact_source_restart_use_and_explicit_rollback(self):
        proposed = self.prepare()
        active = self.approve(proposed)
        self.assertEqual(active["state"], "active")
        self.assertGreaterEqual(active["passed"], 3)
        module, = self.modules.glob("*.py")
        self.assertEqual(module.read_bytes(), proposed["source"].encode())
        self.assertRaises(ValueError, self.approve, proposed)
        self.assertRaises(ValueError, self.call, "rollback_code", id=proposed["id"])
        self.f.f.restart()
        self.core = self.f.core = self.f.f.core
        result = self.run_task("Calculate 7 + 3 * 9. Return only a number.")
        self.assertEqual(result["answer"], "34")
        self.assertIn("approved", str(result["events"]).lower())
        self.assertEqual(len(self.f.f.studio.requests), 2)
        self.assertEqual(self.call()["reviewProgress"][0]["recentChecked"], 2)
        self.assertIn("active", self.run_task("What have you learned?", autoRoute=True)["answer"].lower())
        self.run_task("What is 4 + 8?", "12")
        self.run_task("Calculate 7 + 3 * 9. Return only a number.", "34", mode="agent")
        self.run_task("Calculate 7 + 3 * 9. Return only a number.", "34", topic=self.first["topic"])
        active, = self.call()["codeChanges"]
        result = self.call("rollback_code", id=active["id"])
        self.assertEqual(result["codeChanges"][0]["state"], "reverted")
        self.assertRaises(ValueError, self.call, "rollback_code", id=active["id"])
        self.run_task("Calculate 7 + 3 * 9. Return only a number.", "34")
        self.assertEqual(len(self.f.f.studio.requests), 6)

    def test_test_failure_stays_inactive_and_needs_new_consent(self):
        proposed = self.prepare()
        with mock.patch("patch_sources.verify", side_effect=ValueError("private")):
            failed = self.approve(proposed)
        self.assertEqual(failed["state"], "failed")
        self.assertNotIn("private", str(failed))
        self.assertRaises(ValueError, self.approve, proposed)
        self.run_task("Calculate 2 + 3 * 4. Return only a number.", "14")
        item, = self.call()["codeChanges"]
        self.assertEqual(self.approve(item)["state"], "active")

    def test_damaged_module_never_executes_and_rolls_back_before_normal_generation(self):
        self.approve(self.prepare())
        module, = self.modules.glob("*.py")
        module.write_text("raise SystemExit('must never run')", encoding="utf-8")
        job = self.run_task("Calculate 8 + 2 * 3. Return only a number.", "14")
        self.assertEqual(job["answer"], "14")
        self.assertEqual(self.call()["codeChanges"][0]["state"], "reverted")
        self.assertEqual(len(self.f.f.studio.requests), 3)
        self.assertIn("rolled back", str(job["events"]).lower())

    def test_confirmation_rechecks_session_evidence_controls_and_busy_state(self):
        p = self.prepare()
        for op, extra in (("approve_code", {"source":"patch"}), ("approve_code", {"path":"other.py"}),
                          ("apply", {}), ("approve_code", {"kind":"words"})):
            self.assertRaises(ValueError, self.call, op, id=p["id"], **extra)
        other = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])
        body = dict(op="approve_code", id=p["id"])
        self.assertRaises(ValueError, self.core.dispatch, "learning", body, "paired", other)
        self.assertRaises(ValueError, self.core.dispatch, "learning", body, "desktop", other)
        with mock.patch.object(self.core, "running", "job"):
            self.assertRaises(ValueError, self.approve, p)
        self.call("pause")
        self.assertRaises(ValueError, self.approve, p)
        self.call("resume")
        self.assertRaises(ValueError, self.approve, p)
        p, = self.call()["codeChanges"]
        self.run_task("Calculate 6 + 2 * 7. Return only a number.", "56")
        self.assertRaises(ValueError, self.approve, p)
        p, = self.call()["codeChanges"]
        self.core.sql("DELETE FROM jobs WHERE id=?", self.first["id"])
        self.assertRaises(ValueError, self.approve, p)
        self.assertFalse(self.modules.exists())

    def test_pause_reset_and_support_removal_prevent_use(self):
        self.approve(self.prepare())
        self.call("pause")
        self.run_task("Calculate 3 + 7 * 5. Return only a number.", "38")
        active, = self.call("resume")["codeChanges"]
        self.assertEqual(active["state"], "active")
        self.core.sql("DELETE FROM jobs WHERE id=?", self.first["id"])
        self.run_task("Calculate 3 + 7 * 5. Return only a number.", "38")
        self.assertFalse(any(p["state"] == "active" for p in self.call()["codeChanges"]))
        self.assertEqual(self.call("reset")["codeChanges"], [])
        self.assertEqual(len(self.f.f.studio.requests), 4)

    def test_approved_bullet_repair_and_regression_fall_back_without_replaying(self):
        prompt = "Give two bullets about Mars."
        original = self.core.desk.listing()
        for _ in range(2):
            self.run_task(prompt, "original", "- One\n- Two")
        active = self.approve(self.call()["codeChanges"][0])
        self.assertEqual(active["state"], "active")
        fixed = self.run_task(prompt, "1. Red\n2. Rocky")
        self.assertEqual(fixed["answer"], "- Red\n- Rocky")
        bad = self.run_task(prompt, "Still one line", "Still wrong")
        self.assertEqual(bad["answer"], "Still one line")
        self.assertEqual(self.call()["codeChanges"][0]["state"], "reverted")
        self.assertEqual(len(self.f.f.studio.requests), 7)
        self.assertEqual(self.core.desk.listing(), original)

    def test_reset_during_generation_stops_postprocessing_and_forgets_activation(self):
        prompt = "Return only JSON."
        for _ in range(2):
            self.run_task(prompt, "bad", "{}")
        self.approve(self.call()["codeChanges"][0])
        self.assertEqual(self.run_task(prompt, "JSON: [1]")["answer"], "[1]")
        def reset():
            self.call("reset")
            return "JSON: [2]"
        self.assertEqual(self.run_task(prompt, reset, "[3]")["answer"], "[3]")
        self.assertFalse(self.call()["codeChanges"])
        self.assertFalse(self.call()["reviewProgress"])

    def test_failed_generation_rolls_back_without_a_retry(self):
        prompt = "Describe Mars in exactly four words."
        for _ in range(2):
            self.run_task(prompt, "bad", "A small red planet")
        self.approve(self.call()["codeChanges"][0])
        def disconnect():
            raise TimeoutError("unrelated private detail")
        self.f.f.studio.steps = [disconnect]
        receipt = self.core.submit({"prompt":prompt}, self.f.f.pc)
        self.assertTrue(self.core.process_one())
        self.assertEqual(self.core.job(receipt["id"])["state"], "failed")
        self.assertEqual(len(self.f.f.studio.requests), 5)
        self.assertEqual(self.call()["codeChanges"][0]["state"], "reverted")
        self.assertNotIn("private detail", str(self.call()))

    def test_install_io_failure_and_runtime_mismatch_leave_no_wrong_answer(self):
        proposal = self.prepare()
        with mock.patch("workspace_files._write", side_effect=OSError("unavailable")):
            self.assertEqual(self.approve(proposal)["state"], "failed")
        self.approve(self.call()["codeChanges"][0])
        import patch_sources
        load = patch_sources.load
        def regression(kind, text):
            original = load(kind, text)
            return lambda plan, draft: "500" if plan.arithmetic == "37" else original(plan,draft)
        with mock.patch("patch_sources.load", side_effect=regression):
            job = self.run_task("Calculate 3 * 12 + 1. Return only a number.", "1")
        self.assertEqual(job["answer"], "37")
        self.assertIn("rolled back", str(job["events"]).lower())
        self.assertEqual(self.call()["codeChanges"][0]["state"], "reverted")
