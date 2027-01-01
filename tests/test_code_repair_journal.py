"""Synthetic acceptance checks for the standalone journal candidate."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from itertools import count
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier, RLock
import unittest

from code_repair_journal import (
    Candidate, Effect, FileInput, Journal, JournalError, Owner, Scope, Trial,
    migrate,
)

FIXTURE = json.loads(Path(__file__).with_name("fixtures").joinpath("Code_Repair_Fixture_v1.json").read_text(encoding="utf-8"))
DIGESTS = FIXTURE["sourceSha256"]
FILES = FIXTURE["sources"]
CANARY = FIXTURE["privacyCanary"]


def request(number):
    return f"{number:032x}"


def digest(text):
    return sha256(text.encode()).hexdigest()


@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        db.rollback()
        raise
    else:
        db.commit()


class JournalTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "synthetic.sqlite3"
        self.lock = RLock()
        self.owner = Owner("pc-session-a", "owner", 0)
        self.current = {self.owner}
        self.times = count(1000)
        self.ids = count(100)
        self.permits = {}
        self.connect()
        self.db.execute("PRAGMA user_version=1")
        self.db.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY)")
        self.db.execute("INSERT INTO jobs VALUES ('ordinary-job')")
        with transaction(self.db):
            migrate(self.db)
        self.scope = Scope(
            "synthetic-volume:21:113", "main", "a" * 40, "topic-a",
            FileInput("maths.py", DIGESTS["original"]), "add",
            FileInput("test_maths.py", DIGESTS["selectedTest"]), (),
        )

    def connect(self):
        self.db = sqlite3.connect(self.path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.addCleanup(self.db.close)
        self.journal = Journal(
            self.db, self.lock, authorize=self.current.__contains__,
            clock=lambda: next(self.times), new_id=lambda: request(next(self.ids)),
        )

    def restart(self):
        self.db.close()
        self.connect()
        return self.journal.recover_on_startup()

    def assert_code(self, code, call, *args, **kwargs):
        with self.assertRaises(JournalError) as error:
            call(*args, **kwargs)
        self.assertEqual(error.exception.code, code)

    def create(self, number=1, *, criteria=()):
        return self.journal.create_goal(self.owner, request(number), CANARY, criteria=criteria)

    def test_queued_work_binds_an_existing_private_draft_once_and_preserves_criteria(self):
        other = Owner("pc-session-b", "owner", 0)
        self.current.add(other)
        draft = self.journal.create_goal(self.owner, request(1), CANARY, criteria=("Keep the selected path.",))["goalId"]
        with transaction(self.db):
            self.assert_code("not_found", self.journal.register_queued_child,
                             other, "ordinary-job", CANARY, self.scope, draft_id=draft)
            self.assert_code("invalid_transition", self.journal.register_queued_child,
                             self.owner, "ordinary-job", "Changed goal", self.scope, draft_id=draft)
        self.assertEqual(self.journal.owner_receipt(self.owner, draft)["state"], "draft")
        with transaction(self.db):
            result = self.journal.register_queued_child(self.owner, "ordinary-job", CANARY, self.scope, draft_id=draft)
        self.assertEqual(result, draft)
        receipt = self.journal.owner_receipt(self.owner, draft)
        self.assertEqual((receipt["state"], receipt["revision"]), ("ready", 3))
        self.assertEqual(receipt["criteria"], ["Keep the selected path."])
        self.assertEqual(receipt["requirementCoverage"], dict(
            requirements=[dict(source="goal", status="not_separately_tested"),
                          dict(source="criterion", index=0, status="not_separately_tested")],
            reviewedCandidateCheck=None))
        self.assertEqual(receipt["scope"]["jobId"], "ordinary-job")
        self.assertEqual([event["code"] for event in receipt["events"]],
                         ["goal_created", "scope_selected", "child_attached"])
        with transaction(self.db):
            self.assert_code("invalid_transition", self.journal.register_queued_child,
                             self.owner, "second-job", CANARY, self.scope, draft_id=draft)
        self.assertEqual(self.journal.owner_receipt(self.owner, draft)["scope"]["jobId"], "ordinary-job")

    def running(self, scope=None, *, criteria=()):
        scope = scope or self.scope
        created = self.create(criteria=criteria)
        goal = created["goalId"]
        ready = self.journal.select_scope(self.owner, goal, 1, request(2), scope)
        attached = self.journal.attach_child(self.owner, goal, ready["revision"], request(3), "job-a")
        return goal, self.journal.begin_run(self.owner, goal, attached["revision"], "job-a")

    def trial(self, lease, revision, slot, source, outcome, case_count=2):
        claim = self.journal.claim_attempt(self.owner, lease, revision, slot)
        observed = Trial(outcome, DIGESTS[source], case_count, private_diagnostic=CANARY)
        return self.journal.finish_attempt(self.owner, lease, claim["revision"], slot, observed)

    def review(self):
        goal, lease = self.running()
        self.trial(lease, 4, 0, "original", "failed")
        self.trial(lease, 6, 1, "firstCandidate", "failed")
        result = self.trial(lease, 8, 2, "acceptedCandidate", "passed")
        candidate = Candidate(2, FILES["acceptedCandidate"].encode(), CANARY)
        review = self.journal.open_review(self.owner, lease, result["revision"], candidate)
        return goal, review

    def approval(self):
        goal, review = self.review()
        review["publishSha256"] = DIGESTS["acceptedCandidate"]
        return goal, self.approve_review(goal, review)

    def claim_save(self, owner, goal, revision, operation, *, verified_scope):
        return self.journal.claim_save(owner, goal, revision, operation,
                                       verified_scope=verified_scope, permit=self.permits.get(operation))

    def test_migration_rollback_repeat_and_unknown_version(self):
        goal = self.create()["goalId"]
        with transaction(self.db):
            migrate(self.db)
        self.assertEqual(self.db.execute("PRAGMA user_version").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT id FROM jobs").fetchone()[0], "ordinary-job")
        self.assertEqual(self.journal.owner_receipt(self.owner, goal)["state"], "draft")
        self.db.execute("UPDATE repair_schema SET version = 3")
        with transaction(self.db):
            self.assert_code("unsupported_schema", migrate, self.db)
        self.assertEqual(self.db.execute("SELECT version FROM repair_schema").fetchone()[0], 3)
        fresh = sqlite3.connect(":memory:", isolation_level=None)
        self.addCleanup(fresh.close)
        fresh.execute("PRAGMA foreign_keys=ON")
        with self.assertRaisesRegex(RuntimeError, "interrupt"):
            with transaction(fresh):
                migrate(fresh)
                raise RuntimeError("interrupt")
        self.assertIsNone(fresh.execute("SELECT name FROM sqlite_master WHERE name='repair_goals'").fetchone())

    def test_replay_conflict_and_atomic_event_failure(self):
        created = self.create()
        goal = created["goalId"]
        self.db.execute("""CREATE TEMP TRIGGER fail_event BEFORE INSERT ON repair_events
                           WHEN NEW.seq = 2 BEGIN SELECT RAISE(ABORT, 'injected'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "injected"):
            self.journal.select_scope(self.owner, goal, 1, request(2), self.scope)
        self.assertEqual(self.journal.owner_receipt(self.owner, goal)["revision"], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM repair_scopes").fetchone()[0], 0)
        self.db.execute("DROP TRIGGER fail_event")
        self.journal.select_scope(self.owner, goal, 1, request(2), self.scope)
        self.assertEqual(self.create(), created)
        self.assert_code("request_conflict", self.journal.create_goal, self.owner, request(1), "different")
        self.assert_code("revision_conflict", self.journal.select_scope, self.owner, goal, 1, request(9), self.scope)

    def test_staged_fixture_and_owner_vs_sanitized_receipt(self):
        goal, review = self.review()
        fixture = FIXTURE["expected"]
        self.assertEqual(review["revision"], fixture["reviewRevision"])
        full = self.journal.owner_receipt(self.owner, goal)
        self.assertEqual(full["scope"]["manifestSha256"], FIXTURE["manifestSha256"])
        self.assertEqual(full["candidate"]["diff"], CANARY)
        self.assertEqual([event["code"] for event in full["events"]], fixture["eventCodes"])
        self.assertEqual(full["events"][-1]["atMs"], fixture["reviewAtMs"])
        self.assertEqual([event["slot"] for event in full["events"] if "slot" in event], [0, 0, 1, 1, 2, 2])
        self.assertEqual(full["requirementCoverage"], dict(
            requirements=[dict(source="goal", status="not_separately_tested")],
            reviewedCandidateCheck=dict(attemptSlot=full["candidate"]["slot"], **full["check"])))
        clean = self.journal.sanitized_receipt(self.owner, goal, after_sequence=10)
        self.assertNotIn("requirementCoverage", clean)
        self.assertEqual(clean["publication"]["state"], "pending_approval")
        self.assertEqual(clean["check"]["count"], 2)
        self.assertEqual(clean["nextCursor"], 11)
        encoded = json.dumps(clean)
        for denied in [CANARY, "maths.py", self.scope.head, self.owner.actor, "job-a", DIGESTS["acceptedCandidate"]]:
            self.assertNotIn(denied, encoded)
        self.assert_code("invalid_cursor", self.journal.sanitized_receipt, self.owner, goal, after_sequence=12)
        self.assertTrue(self.journal.sanitized_receipt(self.owner, goal, limit=1)["hasMore"])

    def test_selected_suite_link_requires_an_exact_criterion_and_reviewed_attempt(self):
        criteria = (
            "Keep valid totals. [selected-test:test_maths.py]",
            "Reject invalid totals. [selected-test:other.py]",
            "Round the displayed total.",
            "Ambiguous. [selected-test:other.py] [selected-test:test_maths.py]",
            "Marker followed by more text. [selected-test:test_maths.py] More text.",
            "Missing bracket. [selected-test:test_maths.py",
            "Glues two markers.[selected-test:other.py] [selected-test:test_maths.py]",
            "Extra space.  [selected-test:test_maths.py]",
        )
        goal, lease = self.running(criteria=criteria)
        baseline = self.trial(lease, 4, 0, "original", "passed")
        trial = self.trial(lease, baseline["revision"], 1, "acceptedCandidate", "passed")
        before = self.journal.owner_receipt(self.owner, goal)["requirementCoverage"]
        self.assertIsNone(before["reviewedCandidateCheck"])
        self.assertTrue(all(row["status"] == "not_separately_tested" for row in before["requirements"]))

        self.journal.open_review(self.owner, lease, trial["revision"],
                                 Candidate(1, FILES["acceptedCandidate"].encode(), CANARY))
        coverage = self.journal.owner_receipt(self.owner, goal)["requirementCoverage"]
        rows = coverage["requirements"]
        self.assertEqual(rows[1], dict(source="criterion", index=0,
                                       status="linked_selected_suite", attemptSlot=1))
        self.assertTrue(all(row["status"] == "not_separately_tested" for row in rows[:1] + rows[2:]))
        self.assertEqual(coverage["reviewedCandidateCheck"]["attemptSlot"], 1)
        self.assertNotIn("requirementCoverage", self.journal.sanitized_receipt(self.owner, goal))
        self.restart()
        self.assertEqual(self.journal.owner_receipt(self.owner, goal)["requirementCoverage"], coverage)

    def test_handoff_preserves_dotted_citation_until_native_review(self):
        from project_handoff import HandoffError, LocalHandoff, Owner as HandoffOwner, migrate as migrate_handoff
        from project_handoff_host import ProjectHandoffHost

        fixture = Path(__file__).with_name("fixtures") / "project-handoff-v1.fixture.json"
        document = json.loads(fixture.read_text(encoding="utf-8"))["goal"]
        criteria = ["Keep the total. [selected-test:checks.test_maths.py]",
                    "Keep the total. [selected-test:checks.old_tests.py]"]
        document["acceptanceCriteria"] = criteria
        with transaction(self.db):
            migrate_handoff(self.db)
        owner = HandoffOwner(self.owner.actor, self.owner.workspace, self.owner.selection_version)
        exchange = LocalHandoff(self.db, self.lock, authorize=lambda value: value == owner,
                                read_journal=lambda _, goal: self.journal.owner_receipt(self.owner, goal),
                                clock=lambda: document["issuedAtMs"] + 1)
        session = {"id": self.owner.actor}
        host = ProjectHandoffHost(exchange, self.journal, self.lock,
                                  resolve_owner=lambda channel, value: owner
                                  if channel == "desktop" and value is session else None)

        def dispatch(operation, **kwargs):
            return host.dispatch("desktop", session, operation, **kwargs)

        slash = document | {"acceptanceCriteria": ["Keep the total. [selected-test:checks/test_maths.py]"]}
        with self.assertRaisesRegex(HandoffError, "unsafe_text"):
            dispatch("preview-goal", raw=json.dumps(slash).encode())
        preview = dispatch("preview-goal", raw=json.dumps(document).encode())
        self.assertEqual(preview["document"]["acceptanceCriteria"], criteria)
        dispatch("import-goal", data={"previewId": preview["previewId"]})
        draft = dispatch("create-draft", data={"taskId": document["taskId"], "repoAlias": document["repoAlias"]})
        goal = host.linked_draft(session, document["taskId"], document["goal"])
        self.assertEqual(goal, draft["goalId"])
        scope = replace(self.scope, test=replace(self.scope.test, path="checks/test_maths.py"))
        with transaction(self.db):
            self.journal.register_queued_child(self.owner, "ordinary-job", document["goal"], scope, draft_id=goal)
        lease = self.journal.begin_run(self.owner, goal, 3, "ordinary-job")
        self.trial(lease, 4, 0, "original", "failed")
        failed = self.trial(lease, 6, 1, "firstCandidate", "failed")
        self.assertIsNone(self.journal.owner_receipt(self.owner, goal)["requirementCoverage"]["reviewedCandidateCheck"])
        self.assert_code("invalid_candidate", self.journal.open_review, self.owner, lease, failed["revision"],
                         Candidate(1, FILES["firstCandidate"].encode(), CANARY))
        passed = self.trial(lease, 8, 2, "acceptedCandidate", "passed")
        self.journal.open_review(self.owner, lease, passed["revision"],
                                 Candidate(2, FILES["acceptedCandidate"].encode(), CANARY))
        receipt = self.journal.owner_receipt(self.owner, goal)
        self.assertEqual(receipt["criteria"], criteria)
        coverage = receipt["requirementCoverage"]
        self.assertEqual(coverage["requirements"][1]["status"], "linked_selected_suite")
        self.assertEqual(coverage["requirements"][2]["status"], "not_separately_tested")
        self.assertEqual(coverage["reviewedCandidateCheck"]["attemptSlot"], 2)

        self.restart()
        changed = replace(scope, test=replace(scope.test, sha256="0" * 64))
        reconnect = self.journal.owner_receipt(self.owner, goal)
        self.journal.confirm_reconnect(self.owner, goal, reconnect["revision"], request(5), changed)
        stale = self.journal.owner_receipt(self.owner, goal)
        self.assertEqual(stale["state"], "stale")
        self.assertEqual(stale["requirementCoverage"], coverage)
        self.assertEqual(stale["scope"]["manifest"]["test"]["sha256"], scope.test.sha256)
        self.assertEqual(stale["publication"]["state"], "none")

    def test_syntax_review_does_not_link_a_selected_suite(self):
        goal, lease = self.running(scope=replace(self.scope, test=None),
                                   criteria=("Keep valid totals. [selected-test:test_maths.py]",))
        trial = self.trial(lease, 4, 1, "acceptedCandidate", "passed", case_count=0)
        self.journal.open_review(self.owner, lease, trial["revision"],
                                 Candidate(1, FILES["acceptedCandidate"].encode(), CANARY))
        coverage = self.journal.owner_receipt(self.owner, goal)["requirementCoverage"]
        self.assertEqual(coverage["reviewedCandidateCheck"]["kind"], "syntax")
        self.assertEqual(coverage["requirements"][1]["status"], "not_separately_tested")

    def test_owner_exact_scope_and_revocation_precede_replay(self):
        goal = self.create()["goalId"]
        other = Owner("pc-session-b", "owner", 0)
        self.current.add(other)
        self.assert_code("not_found", self.journal.owner_receipt, other, goal)
        self.assert_code("not_found", self.journal.select_scope, self.owner, None, 1, request(2), self.scope)
        self.assert_code("not_found", self.journal.sanitized_receipt, other, goal, after_sequence=999)
        self.assert_code("not_found", self.journal.owner_receipt, replace(self.owner, workspace="named"), goal)
        self.current.remove(self.owner)
        self.assert_code("not_found", self.journal.owner_receipt, self.owner, goal)
        self.assert_code("not_found", self.create)

    def test_attempt_budget_cancel_and_stale_lease(self):
        goal, lease = self.running()
        self.assert_code("invalid_transition", self.journal.claim_attempt, self.owner, lease, 4, 1)
        baseline = self.trial(lease, 4, 0, "original", "failed")
        first = self.trial(lease, baseline["revision"], 1, "firstCandidate", "failed")
        second = self.trial(lease, first["revision"], 2, "firstCandidate", "failed")
        final = self.trial(lease, second["revision"], 3, "firstCandidate", "failed")
        self.assertEqual(final["state"], "failed")
        self.assert_code("invalid_transition", self.journal.claim_attempt, self.owner, lease, final["revision"], 4)
        self.assertEqual(len(self.journal.owner_receipt(self.owner, goal)["attempts"]), 4)

    def test_syntax_only_and_unrelated_trial_bytes(self):
        goal, lease = self.running(replace(self.scope, test=None))
        trial = self.trial(lease, 4, 1, "acceptedCandidate", "passed", 0)
        mismatched = Candidate(1, FILES["firstCandidate"].encode(), "diff")
        self.assert_code("invalid_candidate", self.journal.open_review, self.owner, lease, trial["revision"], mismatched)
        self.journal.open_review(self.owner, lease, trial["revision"], Candidate(1, FILES["acceptedCandidate"].encode(), "diff"))
        receipt = self.journal.owner_receipt(self.owner, goal)
        self.assertEqual(receipt["check"]["kind"], "syntax")
        self.assertEqual(receipt["check"]["count"], 0)
        self.assertEqual(receipt["publication"]["state"], "pending_approval")

    def test_restart_review_requires_live_owner_and_unchanged_scope(self):
        goal, review = self.review()
        coverage = self.journal.owner_receipt(self.owner, goal)["requirementCoverage"]
        self.assertEqual(self.restart(), 1)
        self.assertEqual(self.journal.recover_on_startup(), 0)
        state = self.journal.owner_receipt(self.owner, goal)
        self.assertEqual(state["requirementCoverage"], coverage)
        self.assertEqual(state["state"], "needs_reconnect")
        self.assert_code("invalid_transition", self.journal.record_approval, self.owner, goal, state["revision"], request(4),
                         review["candidateId"], DIGESTS["acceptedCandidate"],
                         diff_sha256=review["diffSha256"], verified_scope=self.scope)
        bad = replace(self.scope, test=FileInput("test_maths.py", "0" * 64))
        self.assertEqual(self.journal.confirm_reconnect(self.owner, goal, state["revision"], request(5), bad)["state"], "stale")

    def test_running_restart_consumes_claim_and_stop_blocks_late_result(self):
        goal, lease = self.running()
        baseline = self.trial(lease, 4, 0, "original", "failed")
        self.journal.claim_attempt(self.owner, lease, baseline["revision"], 1)
        self.restart()
        state = self.journal.owner_receipt(self.owner, goal)
        self.assertEqual(state["attempts"][-1]["status"], "interrupted")
        ready = self.journal.confirm_reconnect(self.owner, goal, state["revision"], request(5), self.scope)
        self.assertEqual(ready["state"], "ready")
        self.assert_code("invalid_transition", self.journal.begin_run, self.owner, goal, ready["revision"], "job-a")
        attached = self.journal.attach_child(self.owner, goal, ready["revision"], request(6), "job-b")
        new_lease = self.journal.begin_run(self.owner, goal, attached["revision"], "job-b")
        self.assert_code("invalid_transition", self.journal.claim_attempt, self.owner, lease, attached["revision"] + 1, 2)
        claim = self.journal.claim_attempt(self.owner, new_lease, attached["revision"] + 1, 2)
        stopped = self.journal.stop(self.owner, goal, claim["revision"], request(7))
        self.assertEqual(stopped["state"], "stopped")
        late = Trial("passed", DIGESTS["acceptedCandidate"], 2)
        self.assert_code("invalid_transition", self.journal.finish_attempt, self.owner, new_lease, stopped["revision"], 2, late)
        self.assertEqual(self.journal.owner_receipt(self.owner, goal)["attempts"][-1]["status"], "cancelled")

    def test_reconnect_review_preserves_candidate_and_needs_fresh_approval(self):
        goal, review = self.review()
        self.restart()
        state = self.journal.owner_receipt(self.owner, goal)
        restored = self.journal.confirm_reconnect(self.owner, goal, state["revision"], request(8), self.scope)
        self.assertEqual(restored["state"], "review")
        self.assertEqual(self.journal.owner_receipt(self.owner, goal)["candidate"]["id"], review["candidateId"])
        self.assert_code("revision_conflict", self.journal.record_approval, self.owner, goal, review["revision"], request(4),
                         review["candidateId"], DIGESTS["acceptedCandidate"],
                         diff_sha256=review["diffSha256"], verified_scope=self.scope)

    def test_approval_conflict_and_verified_effect_are_idempotent(self):
        goal, approved = self.approval()
        receipt = self.journal.owner_receipt(self.owner, goal)
        operation = approved["operationId"]
        arguments = (self.owner, goal, 11, request(4), receipt["candidate"]["id"], DIGESTS["acceptedCandidate"])
        scope = dict(diff_sha256=receipt["candidate"]["diff_sha256"], verified_scope=self.scope)
        self.assertEqual(self.journal.record_approval(*arguments, **scope), approved)
        self.assert_code("revision_conflict", self.journal.record_approval, *arguments[:3], request(9), *arguments[4:], **scope)
        wrong = Effect("verified", "initial_readback", "0" * 64, 1020)
        self.assert_code("invalid_transition", self.journal.record_effect, operation, wrong)
        claim = self.claim_save(self.owner, goal, approved["revision"], operation, verified_scope=self.scope)
        self.assert_code("invalid_evidence", self.journal.record_effect, operation, wrong, claim=claim)
        right = replace(wrong, observed_sha256=DIGESTS["acceptedCandidate"])
        applied = self.journal.record_effect(operation, right, claim=claim)
        self.assertEqual(applied["state"], "applied")
        self.assertEqual(self.journal.owner_receipt(self.owner, goal)["requirementCoverage"],
                         receipt["requirementCoverage"])
        self.assertNotIn("requirementCoverage", self.journal.sanitized_receipt(self.owner, goal))
        self.assertEqual(self.journal.record_effect(operation, right, claim=claim), applied)
        self.assert_code("invalid_transition", self.journal.record_effect, operation,
                         replace(right, observed_ms=1021), claim=claim)

    def test_approval_stops_on_fresh_scope_mismatch(self):
        goal, review = self.review()
        changed = replace(self.scope, target=FileInput("maths.py", DIGESTS["newerTarget"]))
        result = self.journal.record_approval(
            self.owner, goal, review["revision"], request(4),
            review["candidateId"], DIGESTS["acceptedCandidate"],
            diff_sha256=review["diffSha256"], verified_scope=changed,
        )
        self.assertEqual(result["state"], "stale")
        self.assertNotIn("operationId", result)
        self.assertEqual(self.db.execute("SELECT count(*) FROM repair_publications").fetchone()[0], 0)

    def test_pass_without_durable_review_consumes_slot_on_restart(self):
        scope = replace(self.scope, test=None)
        goal, first_lease = self.running(scope)
        self.trial(first_lease, 4, 1, "acceptedCandidate", "passed", 0)
        self.restart()
        revision = self.journal.owner_receipt(self.owner, goal)["revision"]
        ready = self.journal.confirm_reconnect(self.owner, goal, revision, request(5), scope)
        self.assert_code("invalid_transition", self.journal.attach_child, self.owner, goal,
                         ready["revision"], request(6), "job-a")
        attached = self.journal.attach_child(self.owner, goal, ready["revision"], request(6), "job-b")
        lease = self.journal.begin_run(self.owner, goal, attached["revision"], "job-b")
        discarded = Candidate(1, FILES["acceptedCandidate"].encode(), "diff")
        self.assert_code("invalid_candidate", self.journal.open_review, self.owner, lease,
                         attached["revision"] + 1, discarded)
        self.journal.claim_attempt(self.owner, lease, attached["revision"] + 1, 2)

    def test_uncertain_restart_requires_reconnect_and_corroborated_effect(self):
        goal, approved = self.approval()
        self.claim_save(self.owner, goal, approved["revision"], approved["operationId"],
                                verified_scope=self.scope)
        self.assertEqual(self.restart(), 1)
        receipt = self.journal.owner_receipt(self.owner, goal)
        self.assertEqual(receipt["state"], "reconcile_required")
        operation = approved["operationId"]
        observed = Effect("verified", "recovered_readback", DIGESTS["acceptedCandidate"], 1013)
        self.assert_code("invalid_transition", self.journal.record_effect, operation, observed)
        new_bytes = replace(self.scope, target=FileInput("maths.py", DIGESTS["acceptedCandidate"]))
        ticket = self.journal.begin_reconcile(self.owner, goal, receipt["revision"], new_bytes)
        self.assert_code("invalid_evidence", self.journal.record_effect, operation,
                         replace(observed, observed_sha256=DIGESTS["original"]), ticket=ticket)
        applied = self.journal.record_effect(operation, observed, ticket=ticket)
        self.assertEqual(applied["state"], "applied")
        self.assertEqual(self.journal.record_effect(operation, observed, ticket=ticket), applied)


    def approve_review(self, goal, review, *, owner=None, scope=None, number=4):
        owner = owner or self.owner
        approval = self.journal.record_approval(
            owner, goal, review["revision"], request(number), review["candidateId"],
            review["publishSha256"], diff_sha256=review["diffSha256"],
            verified_scope=scope or self.scope, for_save=True,
        )
        if approval.permit is not None:
            self.permits[approval.acknowledgement["operationId"]] = approval.permit
        return approval.acknowledgement

    def test_restored_review_releases_exact_bom_crlf_once_after_fresh_approval(self):
        scope = replace(self.scope, test=None)
        goal, lease = self.running(scope)
        normalized = FILES["acceptedCandidate"].replace("\n", "\r\n")
        result = self.journal.claim_attempt(self.owner, lease, 4, 1)
        result = self.journal.finish_attempt(self.owner, lease, result["revision"], 1,
                                             Trial("passed", digest(normalized), 0))
        raw = b"\xef\xbb\xbf" + normalized.encode()
        diff = "+ return a + b\r\n"
        reviewed = self.journal.open_review(self.owner, lease, result["revision"], Candidate(1, raw, diff))
        operation_guess = "b" * 32
        self.assert_code("invalid_transition", self.claim_save, self.owner, goal,
                         reviewed["revision"], operation_guess, verified_scope=scope)
        self.restart()
        stored = self.journal.owner_receipt(self.owner, goal)
        self.assertEqual(stored["state"], "needs_reconnect")
        self.assertNotIn("publish_bytes", stored["candidate"])
        self.assertNotIn("candidate", self.journal.sanitized_receipt(self.owner, goal))
        resumed_owner = replace(self.owner, selection_version=2)
        self.current.clear()
        self.current.add(resumed_owner)
        recon = self.journal.confirm_reconnect(resumed_owner, goal, stored["revision"], request(5), scope)
        review = dict(recon, candidateId=reviewed["candidateId"], diffSha256=digest(diff),
                      publishSha256=sha256(raw).hexdigest())
        approved = self.approve_review(goal, review, owner=resumed_owner, scope=scope)
        claim = self.claim_save(resumed_owner, goal, approved["revision"], approved["operationId"],
                                        verified_scope=scope)
        self.assertEqual(claim.publish_bytes, raw)
        self.assertEqual(claim.diff_sha256, digest(diff))
        self.assertNotIn(repr(raw), repr(claim))
        self.assertEqual(self.approve_review(goal, review, owner=resumed_owner, scope=scope), approved)
        self.assert_code("save_already_claimed", self.claim_save, resumed_owner, goal,
                         approved["revision"], approved["operationId"], verified_scope=scope)
        private = self.journal.owner_receipt(resumed_owner, goal)
        safe = self.journal.sanitized_receipt(resumed_owner, goal)
        self.assertEqual(private["candidate"]["diff_sha256"], digest(diff))
        self.assertEqual(safe["events"][-1]["code"], "save_claimed")
        for private_value in (claim.diff_sha256, claim.publish_sha256, claim.operation_id):
            self.assertNotIn(private_value, json.dumps(safe))

    def test_displayed_diff_and_candidate_identity_are_bound_to_approval(self):
        goal, review = self.review()
        review["publishSha256"] = DIGESTS["acceptedCandidate"]
        for field, wrong in (("diffSha256", "0" * 64), ("candidateId", "0" * 32),
                             ("publishSha256", "0" * 64)):
            self.assert_code("invalid_candidate", self.approve_review, goal, dict(review, **{field:wrong}))
        self.assertEqual(self.journal.owner_receipt(self.owner, goal)["revision"], review["revision"])
        approved = self.approve_review(goal, review)
        self.assert_code("request_conflict", self.approve_review, goal, dict(review, diffSha256="0" * 64))
        # Tamper with retained bytes after approval. A claim cannot commit.
        self.db.execute("UPDATE repair_candidates SET publish_bytes=? WHERE goal_id=?",
                        (FILES["firstCandidate"].encode(), goal))
        self.assert_code("invalid_candidate", self.claim_save, self.owner, goal,
                         approved["revision"], approved["operationId"], verified_scope=self.scope)
        self.db.execute("UPDATE repair_candidates SET publish_bytes=?,diff=? WHERE goal_id=?",
                        (FILES["acceptedCandidate"].encode(), "altered diff", goal))
        self.assert_code("invalid_candidate", self.claim_save, self.owner, goal,
                         approved["revision"], approved["operationId"], verified_scope=self.scope)
        self.assertEqual(self.db.execute("SELECT count(*) FROM repair_save_claims").fetchone()[0], 0)

    def test_claim_rechecks_scope_revision_operation_and_live_selection(self):
        goal, approved = self.approval()
        revision, operation = approved["revision"], approved["operationId"]
        self.assert_code("revision_conflict", self.claim_save, self.owner, goal, revision-1,
                         operation, verified_scope=self.scope)
        self.assert_code("invalid_transition", self.claim_save, self.owner, goal, revision,
                         "f" * 32, verified_scope=self.scope)
        other_goal = self.create(24)["goalId"]
        self.assert_code("invalid_transition", self.claim_save, self.owner, other_goal, revision,
                         operation, verified_scope=self.scope)
        bad_scope = replace(self.scope, head="b" * 40)
        self.assert_code("invalid_scope", self.claim_save, self.owner, goal, revision,
                         operation, verified_scope=bad_scope)
        new_owner = replace(self.owner, selection_version=5)
        self.current.clear()
        self.assert_code("not_found", self.claim_save, self.owner, goal, revision,
                         operation, verified_scope=self.scope)
        self.current.add(new_owner)
        self.assert_code("invalid_scope", self.claim_save, new_owner, goal, revision,
                         operation, verified_scope=self.scope)
        self.assertEqual(self.db.execute("SELECT count(*) FROM repair_save_claims").fetchone()[0], 0)

    def test_claim_transaction_failure_returns_no_bytes_and_rolls_back_revision(self):
        goal, approved = self.approval()
        coverage = self.journal.owner_receipt(self.owner, goal)["requirementCoverage"]
        revision, operation = approved["revision"], approved["operationId"]
        self.db.execute("""CREATE TEMP TRIGGER fail_claim AFTER INSERT ON repair_save_claims
                           BEGIN SELECT RAISE(ABORT, 'claim interrupted'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "claim interrupted"):
            self.claim_save(self.owner, goal, revision, operation, verified_scope=self.scope)
        self.assertEqual(self.journal.owner_receipt(self.owner, goal)["requirementCoverage"],
                         coverage)
        self.assertEqual(self.journal.owner_receipt(self.owner, goal)["revision"], revision)
        self.assertEqual(self.db.execute("SELECT count(*) FROM repair_save_claims").fetchone()[0], 0)
        self.db.execute("DROP TRIGGER fail_claim")
        claimed = self.claim_save(self.owner, goal, revision, operation, verified_scope=self.scope)
        self.assertEqual(claimed.revision, revision+1)

    def test_two_database_connections_release_candidate_once(self):
        goal, approved = self.approval()
        gate = Barrier(2)

        def claim():
            db = sqlite3.connect(self.path, isolation_level=None)
            try:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA foreign_keys=ON")
                journal = Journal(db, RLock(), authorize=lambda owner: owner == self.owner)
                gate.wait(timeout=5)
                try:
                    result = journal.claim_save(self.owner, goal, approved["revision"],
                                                approved["operationId"], verified_scope=self.scope,
                                                permit=self.permits[approved["operationId"]])
                except JournalError as exc:
                    return exc.code
                return result.publish_bytes
            finally:
                db.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.submit(claim), pool.submit(claim)
            self.assertCountEqual((first.result(), second.result()),
                                  (FILES["acceptedCandidate"].encode(), "save_already_claimed"))
        self.assertEqual(self.db.execute("SELECT count(*) FROM repair_save_claims").fetchone()[0], 1)

    def test_replayed_approval_before_claim_does_not_issue_a_permit(self):
        goal, review = self.review()
        arguments = (self.owner, goal, review["revision"], request(4),
                     review["candidateId"], DIGESTS["acceptedCandidate"])
        options = dict(diff_sha256=review["diffSha256"], verified_scope=self.scope, for_save=True)
        fresh = self.journal.record_approval(*arguments, **options)
        replay = self.journal.record_approval(*arguments, **options)
        self.assertIsNotNone(fresh.permit)
        self.assertIsNone(replay.permit)
        self.assertEqual(replay.acknowledgement, fresh.acknowledgement)
        approved = replay.acknowledgement
        self.assert_code("save_permit_required", self.journal.claim_save, self.owner, goal,
                         approved["revision"], approved["operationId"],
                         verified_scope=self.scope, permit=replay.permit)
        self.assertEqual(self.db.execute("SELECT count(*) FROM repair_save_claims").fetchone()[0], 0)
        claimed = self.journal.claim_save(self.owner, goal, approved["revision"], approved["operationId"],
                                         verified_scope=self.scope, permit=fresh.permit)
        self.assertEqual(claimed.publish_bytes, FILES["acceptedCandidate"].encode())

    def test_claim_is_never_reissued_after_restart(self):
        goal, approved = self.approval()
        operation = approved["operationId"]
        claim = self.claim_save(self.owner, goal, approved["revision"], operation, verified_scope=self.scope)
        self.restart()
        state = self.journal.owner_receipt(self.owner, goal)
        self.assertEqual(state["state"], "reconcile_required")
        self.assert_code("save_already_claimed", self.claim_save, self.owner, goal,
                         state["revision"], operation, verified_scope=self.scope)
        observed = Effect("verified", "initial_readback", DIGESTS["acceptedCandidate"], 1040)
        self.assert_code("invalid_transition", self.journal.record_effect, operation, observed, claim=claim)
        self.assertEqual(self.db.execute("SELECT count(*) FROM repair_save_claims").fetchone()[0], 1)

    def test_unclaimed_approval_interruption_cannot_publish_or_become_verified(self):
        goal, approved = self.approval()
        operation = approved["operationId"]
        self.restart()
        state = self.journal.owner_receipt(self.owner, goal)
        self.assert_code("invalid_transition", self.claim_save, self.owner, goal, state["revision"],
                         operation, verified_scope=self.scope)
        moved = replace(self.scope, target=FileInput("maths.py", DIGESTS["acceptedCandidate"]))
        ticket = self.journal.begin_reconcile(self.owner, goal, state["revision"], moved)
        observed = Effect("verified", "recovered_readback", DIGESTS["acceptedCandidate"], 1040)
        self.assert_code("invalid_transition", self.journal.record_effect, operation, observed, ticket=ticket)
        ticket = self.journal.begin_reconcile(self.owner, goal, state["revision"], self.scope)
        stopped = self.journal.record_effect(operation, Effect("confirmed_no_write", reason="stopped"), ticket=ticket)
        self.assertEqual(stopped["state"], "stopped")

    def test_upgrade_backfills_review_binding_without_rearming_old_approval(self):
        goal, approved = self.approval()
        with transaction(self.db):
            for table in ("repair_save_claims", "repair_save_approvals", "repair_review_digests"):
                self.db.execute("DROP TABLE " + table)
            self.db.execute("UPDATE repair_schema SET version=1")
        with transaction(self.db):
            migrate(self.db)
            migrate(self.db)
        receipt = self.journal.owner_receipt(self.owner, goal)
        self.assertEqual(receipt["candidate"]["diff_sha256"], digest(CANARY))
        self.assertEqual(self.db.execute("SELECT version FROM repair_schema").fetchone()[0], 2)
        self.assertEqual(self.db.execute("SELECT count(*) FROM repair_save_approvals").fetchone()[0], 0)
        self.assert_code("invalid_transition", self.claim_save, self.owner, goal, approved["revision"],
                         approved["operationId"], verified_scope=self.scope)


if __name__ == "__main__":
    unittest.main()
