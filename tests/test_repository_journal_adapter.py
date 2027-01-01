"""Exercise the journal through Relay's actual coding and P1 save adapter."""
from unittest import TestCase, mock

from relay import Relay, key
import repository_coding
import repository_journal
from tests import test_repository_coding as coding_tests
from tests.test_repository_coding import CORRECT, FAIL, ORIGINAL, PASS


class JournalAdapterTests(TestCase):
    setUp = coding_tests.CodingTests.setUp
    login = coding_tests.CodingTests.login
    call = coding_tests.CodingTests.call
    submit = coding_tests.CodingTests.submit
    process = coding_tests.CodingTests.process

    def journal(self, op, goal, **fields):
        return self.call("code-repair-journal", op=op, goalId=goal, **fields)

    def receipt(self, goal):
        return self.journal("receipt", goal, afterSequence=0, limit=50)

    def submit_repair(self):
        task = self.submit(journal=True)
        goal = self.core.job(task["id"])["context"]["repairGoal"]
        return task, goal

    def review(self):
        task, goal = self.submit_repair()
        result = self.process(task, ["def add(a, b):\n    return a * b", CORRECT.decode()], [FAIL, FAIL, PASS])
        self.assertEqual(result["state"], "review", result["error"])
        self.assertIsNone(result["plan"])
        receipt = self.receipt(goal)
        self.assertEqual([attempt["status"] for attempt in receipt["attempts"]], ["failed", "failed", "passed"])
        return task, goal, receipt

    def approval(self, receipt, request_id="c" * 32):
        candidate = receipt["candidate"]
        return dict(revision=receipt["revision"], requestId=request_id, candidateId=candidate["id"],
                    publishSha256=candidate["publish_sha256"], diffSha256=candidate["diff_sha256"])

    def restart(self):
        self.core.close()
        self.core = Relay(self.profile, self.studio)

    def reconnect_root(self, task):
        grant = self.call("access", op="add", path=str(self.folder), topic=task["topic"], write=True)
        return grant["roots"][0]["id"]

    def test_intake_is_atomic_and_redelivery_does_not_create_a_second_goal(self):
        original_sql = self.core.sql

        def inject(statement, *args):
            if "INSERT INTO jobs(id,topic,prompt" in statement:
                raise RuntimeError("synthetic queue failure")
            return original_sql(statement, *args)

        with mock.patch.object(self.core, "sql", side_effect=inject), self.assertRaisesRegex(RuntimeError, "queue failure"):
            self.submit(journal=True)
        self.assertEqual(self.core.one("SELECT count(*) AS n FROM repair_goals")["n"], 0)
        task, goal = self.submit_repair()
        self.assertEqual(self.submit(journal=True), task)
        self.assertEqual(self.core.one("SELECT count(*) AS n FROM repair_goals")["n"], 1)
        self.assertEqual(self.receipt(goal)["state"], "ready")
        with self.assertRaises(ValueError):
            self.submit()

    def test_review_visibility_cancel_and_legacy_approve_bypass(self):
        task, goal, receipt = self.review()
        self.assertEqual(self.source.read_bytes(), ORIGINAL)
        self.assertIn("repairGoal", self.call("thread", topic=task["topic"])["messages"][-1])
        other = self.login()
        self.assertNotIn("repairGoal", self.core.thread_data(task["topic"], other)[-1])
        with self.assertRaises(ValueError):
            self.core.dispatch("code-repair-journal",
                               dict(op="receipt", goalId=goal, afterSequence=0, limit=50), "desktop", other)
        with self.assertRaises(ValueError):
            self.core.dispatch("action", dict(action="cancel", id=task["id"]), "desktop", other)
        with self.assertRaises(ValueError):
            self.call("action", action="approve", id=task["id"])
        self.call("action", action="cancel", id=task["id"])
        self.assertEqual(self.receipt(goal)["state"], "stopped")
        with self.assertRaises(ValueError):
            self.journal("approve", goal, **self.approval(receipt))
        self.assertEqual(self.source.read_bytes(), ORIGINAL)

    def test_reopened_review_approves_once_and_verifies_exact_bom_crlf_and_backup(self):
        prefix = b"\xef\xbb\xbf"
        self.source.write_bytes(prefix + ORIGINAL)
        task, goal, old = self.review()
        self.restart()
        current = self.receipt(goal)
        self.assertEqual(current["state"], "needs_reconnect")
        with self.assertRaises(ValueError):
            self.journal("approve", goal, **self.approval(old))
        root = self.reconnect_root(task)
        self.journal("reconnect", goal, rootId=root, revision=current["revision"], requestId="d" * 32)
        review = self.receipt(goal)
        self.assertEqual(review["candidate"], old["candidate"])
        send = self.approval(review)
        with mock.patch("repository_coding.fs.commit", wraps=repository_coding.fs.commit) as save:
            applied = self.journal("approve", goal, **send)
            self.assertEqual(applied["state"], "applied")
            acknowledgement = self.journal("approve", goal, **send)
            self.assertEqual(acknowledgement["state"], "applying")
            self.assertEqual(save.call_count, 1)
        self.assertEqual(self.source.read_bytes(), prefix + CORRECT)
        backups = list((self.profile / "Backups").iterdir())
        self.assertEqual([path.read_bytes() for path in backups], [prefix + ORIGINAL])
        self.assertEqual(self.receipt(goal)["publication"]["method"], "initial_readback")
        saved = self.core.job(task["id"])
        self.assertEqual(saved["context"]["codeRestore"]["phase"], "readback_verified")

    def test_reconnect_duplicate_and_replay_after_two_restarts_do_not_rebind(self):
        task, goal, _ = self.review()
        self.restart()
        state = self.receipt(goal)
        args = dict(rootId=self.reconnect_root(task), revision=state["revision"], requestId="f" * 32)
        review = self.journal("reconnect", goal, **args)
        self.assertEqual(review["state"], "review")
        with mock.patch.object(self.core, "update", wraps=self.core.update) as update:
            self.assertEqual(self.journal("reconnect", goal, **args), review)
            update.assert_not_called()

        self.restart()
        latest = self.receipt(goal)
        self.assertEqual(latest["state"], "needs_reconnect")
        previous_job = self.core.job(task["id"])
        args["rootId"] = self.reconnect_root(task)
        with mock.patch.object(self.core, "update", wraps=self.core.update) as update:
            replay = self.journal("reconnect", goal, **args)
            update.assert_not_called()
        self.assertEqual(replay, dict(goalId=goal, state="needs_reconnect", revision=latest["revision"]))
        self.assertEqual(self.core.job(task["id"]), previous_job)
        self.assertEqual(self.receipt(goal), latest)
        with self.assertRaises(ValueError):
            self.journal("approve", goal, **self.approval(latest))
        self.assertEqual(self.source.read_bytes(), ORIGINAL)
        self.assertEqual(self.core.one("SELECT count(*) AS n FROM repair_save_claims")["n"], 0)
        self.assertEqual(self.journal("reconnect", goal, rootId=args["rootId"],
                                      revision=latest["revision"], requestId="a" * 32)["state"], "review")

    def test_reconnect_projection_failure_rolls_back_transition_and_can_retry(self):
        task, goal, _ = self.review()
        self.restart()
        before = self.receipt(goal)
        previous_job = self.core.job(task["id"])
        args = dict(rootId=self.reconnect_root(task), revision=before["revision"], requestId="d" * 32)
        real_update = self.core.update

        def failed_update(*args, **kwargs):
            self.assertTrue(self.core.db.in_transaction)
            real_update(*args, **kwargs)
            raise RuntimeError("synthetic reconnect projection failure")

        with mock.patch.object(self.core, "update", side_effect=failed_update):
            with self.assertRaisesRegex(RuntimeError, "synthetic reconnect projection failure"):
                self.journal("reconnect", goal, **args)
        self.assertEqual(self.receipt(goal), before)
        self.assertEqual(self.core.job(task["id"]), previous_job)
        self.assertEqual(self.journal("reconnect", goal, **args)["state"], "review")

    def test_stale_grant_blocks_approval_without_write(self):
        task, goal, review = self.review()
        self.call("access", op="clear", topic=task["topic"])
        with self.assertRaises(ValueError):
            self.journal("approve", goal, **self.approval(review))
        self.assertEqual(self.receipt(goal)["state"], "review")
        self.assertEqual(self.source.read_bytes(), ORIGINAL)
        self.assertFalse((self.profile / "Backups").exists())

    def test_syntax_only_create_waits_for_approval_and_has_no_backup(self):
        task = self.submit(journal=True, path="entry.py", test="")
        goal = self.core.job(task["id"])["context"]["repairGoal"]
        result = self.process(task, ["value = 42"], [dict(PASS, count=0)])
        self.assertEqual(result["state"], "review", result["error"])
        self.assertFalse((self.folder / "entry.py").exists())
        review = self.receipt(goal)
        self.assertEqual(review["check"]["kind"], "syntax")
        self.assertEqual(review["check"]["count"], 0)
        wrong = dict(self.approval(review), diffSha256="0" * 64)
        with self.assertRaises(ValueError):
            self.journal("approve", goal, **wrong)
        self.assertFalse((self.folder / "entry.py").exists())
        self.assertEqual(self.journal("approve", goal, **self.approval(review))["state"], "applied")
        self.assertEqual((self.folder / "entry.py").read_bytes(), b"value = 42\n")
        self.assertFalse((self.profile / "Backups").exists())

    def test_changed_test_in_review_is_stale_without_effect(self):
        _, goal, review = self.review()
        self.test.write_text("changed", encoding="utf-8")
        self.assertEqual(self.journal("approve", goal, **self.approval(review))["state"], "stale")
        self.assertEqual(self.source.read_bytes(), ORIGINAL)
        self.assertEqual(self.core.one("SELECT count(*) AS n FROM repair_save_claims")["n"], 0)

    def test_lost_readback_reconciles_after_restart_without_second_write(self):
        task, goal, review = self.review()
        with mock.patch("repository_coding.fs.read", side_effect=OSError("synthetic readback loss")):
            with self.assertRaisesRegex(ValueError, "verif"):
                self.journal("approve", goal, **self.approval(review))
        self.assertEqual(self.source.read_bytes(), CORRECT)
        self.assertEqual(self.receipt(goal)["state"], "reconcile_required")
        self.restart()
        receipt = self.receipt(goal)
        with self.assertRaises(ValueError):
            self.journal("reconcile", goal, rootId=self.data["root"], revision=receipt["revision"])
        root = self.reconnect_root(task)
        with mock.patch("repository_coding.fs.commit", side_effect=AssertionError("unexpected replacement")):
            result = self.journal("reconcile", goal, rootId=root, revision=receipt["revision"])
        self.assertEqual(result["state"], "applied")
        self.assertEqual(self.receipt(goal)["publication"]["method"], "recovered_readback")
        self.assertEqual([item.read_bytes() for item in (self.profile / "Backups").iterdir()], [ORIGINAL])

    def test_reconciliation_rejects_a_changed_backup(self):
        task, goal, review = self.review()
        with mock.patch("repository_coding.fs.read", side_effect=OSError("synthetic readback loss")):
            with self.assertRaises(ValueError):
                self.journal("approve", goal, **self.approval(review))
        backup, = (self.profile / "Backups").iterdir()
        backup.write_bytes(b"tampered original")
        self.restart()
        receipt = self.receipt(goal)
        root = self.reconnect_root(task)
        with mock.patch("repository_coding.fs.commit", side_effect=AssertionError("unexpected replacement")):
            with self.assertRaisesRegex(ValueError, "backup"):
                self.journal("reconcile", goal, rootId=root, revision=receipt["revision"])
        self.assertEqual(self.receipt(goal)["state"], "reconcile_required")
        self.assertEqual(self.source.read_bytes(), CORRECT)

    def test_cancel_during_trial_consumes_claim_and_blocks_late_review(self):
        task, goal = self.submit_repair()

        def cancelled_trial(*args, **kwargs):
            self.call("action", action="cancel", id=task["id"])
            return PASS

        self.studio.steps = [CORRECT.decode()]
        with mock.patch("repository_worker.check_candidate", side_effect=cancelled_trial):
            self.assertTrue(self.core.process_one())
        state = self.receipt(goal)
        self.assertEqual(state["state"], "stopped")
        self.assertEqual(state["attempts"][0]["status"], "cancelled")
        self.assertEqual(self.source.read_bytes(), ORIGINAL)


    def test_lost_effect_callback_keeps_generic_job_pending_until_recovery(self):
        task, goal, review = self.review()
        with mock.patch.object(self.core.code_repairs, "record_effect",
                               side_effect=RuntimeError("synthetic callback loss")), self.assertRaises(RuntimeError):
            self.journal("approve", goal, **self.approval(review))
        self.assertEqual(self.source.read_bytes(), CORRECT)
        self.assertEqual(self.core.job(task["id"])["state"], "applying")
        self.assertEqual(self.receipt(goal)["state"], "applying")
        self.assertNotIn("save verified", self.call("thread", topic=task["topic"])["messages"][-1]["answer"])
        self.restart()
        self.assertEqual(self.receipt(goal)["state"], "reconcile_required")
        self.assertNotEqual(self.core.job(task["id"])["state"], "done")
        root = self.reconnect_root(task)
        with mock.patch("repository_coding.fs.commit") as save:
            result = self.journal("reconcile", goal, rootId=root, revision=self.receipt(goal)["revision"])
        save.assert_not_called()
        self.assertEqual(result["state"], "applied")
        self.assertEqual(self.core.job(task["id"])["state"], "done")

    def test_projection_failure_rolls_back_journal_and_generic_completion(self):
        task, goal, review = self.review()
        original = self.core.code_repairs.project_verified

        def fail_after_project(goal, operation):
            original(goal, operation)
            self.assertEqual(self.core.job(task["id"])["state"], "done")
            raise RuntimeError("synthetic projection failure")

        with mock.patch.object(self.core.code_repairs, "project_verified", side_effect=fail_after_project):
            with self.assertRaisesRegex(RuntimeError, "projection failure"):
                self.journal("approve", goal, **self.approval(review))
        self.assertEqual(self.source.read_bytes(), CORRECT)
        self.assertEqual(self.core.job(task["id"])["state"], "applying")
        state = self.receipt(goal)
        self.assertEqual(state["state"], "applying")
        self.assertEqual(state["publication"]["state"], "pending_readback")
        self.assertNotIn("publication_verified", [event["code"] for event in state["events"]])

    def test_recheck_after_backup_rejects_target_or_same_commit_branch_change(self):
        task, goal, review = self.review()
        with mock.patch("repository_coding.fs.read", side_effect=OSError("synthetic lost readback")):
            with self.assertRaisesRegex(ValueError, "verif"):
                self.journal("approve", goal, **self.approval(review))
        root = self.reconnect_root(task)
        before = self.receipt(goal)
        real_read = repository_coding.fs.read
        self.ref.with_name("other").write_bytes(self.ref.read_bytes())
        for change in (lambda: self.source.write_bytes(b"# Newer synthetic edit"),
                       lambda: self.head.write_bytes(b"ref: refs/heads/other\n")):
            with self.subTest(change=change):
                def backup_read(*args):
                    data = real_read(*args)
                    change()
                    return data

                with mock.patch("workspace_files.read", side_effect=backup_read), mock.patch(
                        "repository_coding.fs.commit") as write:
                    with self.assertRaisesRegex(ValueError, "changed"):
                        self.journal("reconcile", goal, rootId=root, revision=before["revision"])
                    write.assert_not_called()
                self.assertEqual(self.receipt(goal), before)
                self.source.write_bytes(CORRECT)
                self.head.write_bytes(b"ref: refs/heads/main\n")

    def test_final_recovery_refuses_changed_backup_bytes_or_file_identity(self):
        prefix = b"\xef\xbb\xbf"
        for index, change in enumerate(("bytes", "identity"), 1):
            with self.subTest(change=change):
                self.source.write_bytes(prefix + ORIGINAL)
                draft = key()
                grant = self.call("access", op="add", path=str(self.folder), draft=draft, write=True)
                task = self.submit(journal=True, requestId=str(index) * 32, draft=draft,
                                   root=grant["roots"][0]["id"])
                goal = self.core.job(task["id"])["context"]["repairGoal"]
                self.assertEqual(self.process(task, [CORRECT.decode()], [FAIL, PASS])["state"], "review")
                with mock.patch("repository_coding.fs.read", side_effect=OSError("synthetic lost readback")):
                    with self.assertRaisesRegex(ValueError, "verif"):
                        self.journal("approve", goal, **self.approval(self.receipt(goal), str(index + 2) * 32))
                self.restart()
                root = self.reconnect_root(task)
                before = self.receipt(goal)
                restore = self.core.job(task["id"])["context"]["codeRestore"]
                backup = self.profile / "Backups" / restore["backup"]
                original = backup.read_bytes()
                self.assertEqual(original, prefix + ORIGINAL)
                snapshot = repository_journal._snapshot
                calls = 0

                def change_backup(*args, **kwargs):
                    nonlocal calls
                    calls += 1
                    if calls == 2:
                        if change == "bytes":
                            backup.write_bytes(b"synthetic edited backup")
                        else:
                            backup.rename(backup.with_suffix(".previous"))
                            backup.write_bytes(original)
                    return snapshot(*args, **kwargs)

                with mock.patch.object(repository_journal, "_snapshot", side_effect=change_backup):
                    with mock.patch("repository_coding.fs.commit") as replace:
                        with self.assertRaisesRegex(ValueError, "backup"):
                            self.journal("reconcile", goal, rootId=root, revision=before["revision"])
                        replace.assert_not_called()
                self.assertEqual(calls, 2)
                self.assertEqual(self.receipt(goal), before)
                self.assertNotEqual(self.core.job(task["id"])["state"], "done")
                self.assertEqual(self.source.read_bytes(), prefix + CORRECT)

    def test_recovery_pins_backup_and_checkpoint_through_receipt(self):
        task, goal, review = self.review()
        with mock.patch("repository_coding.fs.read", side_effect=OSError("synthetic lost readback")):
            with self.assertRaisesRegex(ValueError, "verif"):
                self.journal("approve", goal, **self.approval(review))
        self.restart()
        root = self.reconnect_root(task)
        before = self.receipt(goal)
        restore = self.core.job(task["id"])["context"]["codeRestore"]
        backup = self.profile / "Backups" / restore["backup"]
        tag = self.ref.parents[1] / "tags" / restore["tag"]
        effect = self.core.code_repairs.record_effect

        def check_pinned(*args, **kwargs):
            for path in (backup, tag):
                with self.assertRaises(PermissionError), path.open("ab"):
                    self.fail("Recovery evidence accepted a concurrent write handle")
            return effect(*args, **kwargs)

        with mock.patch.object(self.core.code_repairs, "record_effect", side_effect=check_pinned):
            with mock.patch("repository_coding.fs.commit") as replace:
                result = self.journal("reconcile", goal, rootId=root, revision=before["revision"])
                replace.assert_not_called()
        self.assertEqual(result["state"], "applied")
        self.assertEqual(backup.read_bytes(), ORIGINAL)
        self.assertEqual(self.source.read_bytes(), CORRECT)

    def test_initializer_omission_is_bound_through_review_and_recovery(self):
        for index, mode in enumerate(("approve", "reconnect", "reconcile"), 1):
            with self.subTest(mode=mode):
                package = self.folder / mode
                package.mkdir()
                module = package / "maths.py"
                module.write_bytes(ORIGINAL)
                initializer = package / "__init__.py"
                draft = key()
                grant = self.call("access", op="add", path=str(self.folder), draft=draft, write=True)
                task = self.submit(journal=True, path=f"{mode}/maths.py", requestId=str(index) * 32,
                                   draft=draft, root=grant["roots"][0]["id"])
                goal = self.core.job(task["id"])["context"]["repairGoal"]
                self.assertEqual(self.process(task, [CORRECT.decode()], [FAIL, PASS])["state"], "review")
                review = self.receipt(goal)
                self.assertIn("initializersSha256", review["scope"]["manifest"])
                if mode == "reconcile":
                    with mock.patch("repository_coding.fs.read", side_effect=OSError("synthetic lost readback")):
                        with self.assertRaisesRegex(ValueError, "verif"):
                            self.journal("approve", goal, **self.approval(review, "e" * 32))
                if mode != "approve":
                    self.restart()
                    root = self.reconnect_root(task)
                initializer.write_bytes(b"# Added after the original snapshot\n")
                with mock.patch("repository_coding.fs.commit") as write:
                    if mode == "approve":
                        result = self.journal("approve", goal, **self.approval(review))
                        self.assertEqual(result["state"], "stale")
                    elif mode == "reconnect":
                        state = self.receipt(goal)
                        result = self.journal("reconnect", goal, rootId=root, revision=state["revision"],
                                              requestId="d" * 32)
                        self.assertEqual(result["state"], "stale")
                    else:
                        state = self.receipt(goal)
                        with self.assertRaises(ValueError):
                            self.journal("reconcile", goal, rootId=root, revision=state["revision"])
                        self.assertEqual(self.receipt(goal), state)
                    write.assert_not_called()
                self.assertEqual(module.read_bytes(), CORRECT if mode == "reconcile" else ORIGINAL)

    def test_journal_trials_keep_identity_checks_and_private_errors(self):
        task, goal = self.submit_repair()
        failure = dict(PASS, case_digest="b" * 64, output="private worker detail")
        result = self.process(task, [CORRECT.decode()] * 3, [FAIL, failure, failure, failure])
        self.assertEqual(result["state"], "failed")
        self.assertNotIn("baseline", result["error"])
        receipt = self.receipt(goal)
        self.assertIsNone(receipt.get("candidate"))
        self.assertEqual([attempt["status"] for attempt in receipt["attempts"]], ["failed"] * 4)
        self.assertIn("differ from the baseline", str(receipt["attempts"]))
        self.assertEqual(self.source.read_bytes(), ORIGINAL)


    def test_live_phase_distinguishes_retry_draft_from_its_selected_trial(self):
        task, goal = self.submit_repair()
        self.assertNotIn("activePhase", self.receipt(goal))

        def observe(phase):
            receipt = self.receipt(goal)
            self.assertEqual(receipt["activePhase"], phase)
            shared = self.core.code_repairs.sanitized_receipt(
                repository_journal.owner_for(self.pc), goal)
            self.assertNotIn("activePhase", shared)
            return receipt

        def generate():
            receipt = observe("drafting")
            self.assertEqual(worker.call_count, 1)
            self.assertEqual(receipt["attempts"][-1]["status"], "claimed")
            self.assertEqual(receipt["check"]["outcome"], "invalid_output")
            return CORRECT.decode()

        def trial(*_args, **_kwargs):
            if worker.call_count == 1:
                observe("checking_original")
                return FAIL
            observe("checking_candidate")
            raise TimeoutError

        self.studio.steps = ["This is not a Python proposal.", generate]
        with mock.patch("repository_worker.check_candidate", side_effect=trial) as worker:
            self.assertTrue(self.core.process_one())
        self.assertEqual(self.core.job(task["id"])["state"], "failed")
        failed = self.receipt(goal)
        self.assertNotIn("activePhase", failed)
        self.assertEqual(failed["check"]["outcome"], "timed_out")
        self.assertEqual(self.source.read_bytes(), ORIGINAL)
        self.assertFalse((self.profile / "Backups").exists())
        self.restart()
        resumed = self.receipt(goal)
        self.assertNotIn("activePhase", resumed)
        self.assertEqual(resumed["check"]["outcome"], "timed_out")

    def test_stop_during_drafting_clears_live_phase_and_preserves_original(self):
        task, goal = self.submit_repair()

        def generate():
            self.assertEqual(self.receipt(goal)["activePhase"], "drafting")
            self.call("action", action="cancel", id=task["id"])
            return CORRECT.decode()

        self.studio.steps = [generate]
        with mock.patch("repository_worker.check_candidate", return_value=FAIL) as worker:
            self.assertTrue(self.core.process_one())
        self.assertEqual(worker.call_count, 1)
        receipt = self.receipt(goal)
        self.assertEqual(receipt["state"], "stopped")
        self.assertEqual(receipt["attempts"][-1]["status"], "cancelled")
        self.assertNotIn("activePhase", receipt)
        self.assertEqual(self.source.read_bytes(), ORIGINAL)
        self.assertFalse((self.profile / "Backups").exists())
