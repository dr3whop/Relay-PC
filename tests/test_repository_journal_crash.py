"""Abrupt exits of a scripted repair on a disposable Git repository."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from git_connection import _git
import project_spaces
from relay import Relay, key
import repository_coding
from tests.test_access import ScriptedStudio
from tests.test_repository_coding import CORRECT, FAIL, ORIGINAL, PASS, TEST

EXIT_CODES = dict(pre_write=81, post_replacement=82, post_checkpoint=83, post_backup=84,
                  pre_effect=85, during_effect=86, post_effect=87)
PREFIX = b"\xef\xbb\xbf"
REVIEW_GOAL = "Private journal goal canary q139"
EXPECTED_HISTORY = (
    "goal_created", "scope_selected", "child_attached", "run_started",
    "attempt_claimed", "attempt_finished", "attempt_claimed", "attempt_finished",
    "review_ready", "approval_recorded", "save_claimed",
)


def dispatch(core, owner, endpoint, **data):
    return core.dispatch(endpoint, data, "desktop", owner)


def receipt(core, owner, goal):
    return dispatch(core, owner, "code-repair-journal", op="receipt", goalId=goal, afterSequence=0, limit=50)


def fingerprint(path):
    return sha256(path.read_bytes()).hexdigest()


def seed(directory, phase):
    """Child-only entry. Exits at a checked write boundary without finally blocks."""
    folder = directory / "repo"
    folder.mkdir()
    _git(folder, "init", "-q", "-b", "main")
    target = folder / "maths.py"
    target.write_bytes(PREFIX + ORIGINAL)
    (folder / "test_add.py").write_text(TEST, encoding="utf-8")
    _git(folder, "-c", "core.autocrlf=false", "add", "--", "maths.py", "test_add.py")
    _git(folder, "-c", "user.name=Relay", "-c", "user.email=relay@localhost",
         "-c", "commit.gpgSign=false", "commit", "-qm", "Synthetic base")
    commit = _git(folder, "rev-parse", "HEAD").decode().strip()
    studio = ScriptedStudio()
    core = Relay(directory / "profile", studio)
    core.persist("model", "local")
    auth = core.login("desktop", core.pin)["token"]
    owner = core.auth("desktop", auth)
    draft = key()
    granted = dispatch(core, owner, "access", op="add", path=str(folder), draft=draft, write=True)
    root = granted["roots"][0]["id"]
    job = dispatch(core, owner, "repository", topic="", draft=draft, root=root, branch="main",
                   commit=commit, prompt=REVIEW_GOAL, path="maths.py", symbol="", test="test_add.py",
                   support=[], save=False, requestId="1" * 32, journal=True)
    goal = core.job(job["id"])["context"]["repairGoal"]
    studio.steps = [CORRECT.decode()]
    with mock.patch("repository_worker.check_candidate", side_effect=[FAIL, PASS]):
        assert core.process_one()
    reviewed = receipt(core, owner, goal)
    assert reviewed["state"] == "review", core.job(job["id"])["error"]
    assert REVIEW_GOAL in str(studio.requests[0])
    candidate = reviewed["candidate"]
    approve = dict(op="approve", goalId=goal, revision=reviewed["revision"],
                   requestId="2" * 32, candidateId=candidate["id"],
                   publishSha256=candidate["publish_sha256"], diffSha256=candidate["diff_sha256"])
    proof = dict(auth=auth, goal=goal, job_id=job["id"], topic=job["topic"], approve=approve,
                 original_hash=fingerprint(target), candidate_hash=candidate["publish_sha256"], commit=commit)
    with (directory / "synthetic-session.json").open("w", encoding="utf-8") as stream:
        json.dump(proof, stream)
        stream.flush()
        os.fsync(stream.fileno())

    def cut_before_write(*args, **kwargs):
        saved = core.job(job["id"])["context"]["codeRestore"]
        assert saved["phase"] == "intent" and "tag" not in saved
        assert core.one("SELECT count(*) AS n FROM repair_save_claims")["n"] == 1
        assert fingerprint(target) == proof["original_hash"]
        os._exit(EXIT_CODES["pre_write"])

    def cut_after_replacement(path, relative):
        assert Path(path) == folder and relative == target.name
        saved = core.job(job["id"])["context"]["codeRestore"]
        assert saved["phase"] == "replace_armed" and saved["status"] == "pending_verification"
        assert fingerprint(target) == proof["candidate_hash"]
        assert (directory / "profile" / "Backups" / saved["backup"]).read_bytes() == PREFIX + ORIGINAL
        os._exit(EXIT_CODES["post_replacement"])

    def cut_after_checkpoint(*args, **kwargs):
        checkpoint = real_checkpoint(*args, **kwargs)
        assert checkpoint["commit"] == commit
        assert fingerprint(target) == proof["original_hash"]
        os._exit(EXIT_CODES["post_checkpoint"])

    def cut_after_backup(*args, before_replace, **kwargs):
        def stop_with_backup(backup):
            before_replace(backup)
            assert (directory / "profile" / "Backups" / backup).read_bytes() == PREFIX + ORIGINAL
            assert fingerprint(target) == proof["original_hash"]
            os._exit(EXIT_CODES["post_backup"])

        return real_replace(*args, before_replace=stop_with_backup, **kwargs)

    def cut_before_effect(*args, **kwargs):
        assert core.job(job["id"])["state"] == "applying"
        assert fingerprint(target) == proof["candidate_hash"]
        os._exit(EXIT_CODES["pre_effect"])

    def cut_inside_effect(*args, **kwargs):
        real_projection(*args, **kwargs)
        assert core.db.in_transaction and core.job(job["id"])["state"] == "done"
        os._exit(EXIT_CODES["during_effect"])

    def cut_after_effect(*args, **kwargs):
        effect = real_effect(*args, **kwargs)
        assert effect["state"] == "applied" and not core.db.in_transaction
        os._exit(EXIT_CODES["post_effect"])

    real_checkpoint = repository_coding.repository_checkpoint
    real_replace = repository_coding.fs.commit
    real_projection = core.code_repairs.project_verified
    real_effect = core.code_repairs.record_effect
    if phase == "pre_write":
        hook, cut = "repository_coding.repository_checkpoint", cut_before_write
    elif phase == "post_replacement":
        hook, cut = "repository_coding.fs.read", cut_after_replacement
    elif phase == "post_checkpoint":
        hook, cut = "repository_coding.repository_checkpoint", cut_after_checkpoint
    elif phase == "post_backup":
        hook, cut = "repository_coding.fs.commit", cut_after_backup
    else:
        field, cut = {
            "pre_effect": ("record_effect", cut_before_effect),
            "during_effect": ("project_verified", cut_inside_effect),
            "post_effect": ("record_effect", cut_after_effect),
        }[phase]
        with mock.patch.object(core.code_repairs, field, side_effect=cut):
            core.dispatch("code-repair-journal", approve, "desktop", owner)
        raise AssertionError("Did not reach the requested effect boundary")
    with mock.patch(hook, side_effect=cut):
        core.dispatch("code-repair-journal", approve, "desktop", owner)
    raise AssertionError("Did not reach the requested crash boundary")


class JournalCrashTests(TestCase):
    def launch(self, phase):
        directory = Path(self.enterContext(TemporaryDirectory()))
        result = subprocess.run(
            [sys.executable, "-E", "-s", "-B", __file__, str(directory), phase],
            cwd=directory, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, EXIT_CODES[phase],
                         result.stdout + result.stderr)
        proof = json.loads((directory / "synthetic-session.json").read_text(encoding="utf-8"))
        self.assertEqual(proof["original_hash"], sha256(PREFIX + ORIGINAL).hexdigest())
        self.assertEqual(proof["candidate_hash"], sha256(PREFIX + CORRECT).hexdigest())
        database = directory / "profile" / "relay.sqlite3"
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            applied = phase == "post_effect"
            self.assertEqual(db.execute("SELECT state FROM repair_goals WHERE id=?", (proof["goal"],)).fetchone(),
                             ("applied" if applied else "applying",))
            history = EXPECTED_HISTORY + (("publication_verified",) if applied else ())
            self.assertEqual(tuple(row[0] for row in db.execute(
                "SELECT event_code FROM repair_events WHERE goal_id=? ORDER BY seq", (proof["goal"],),
            )), history)
            self.assertEqual(db.execute("SELECT count(*) FROM repair_save_claims").fetchone(), (1,))
            self.assertEqual(db.execute("SELECT outcome FROM repair_publications").fetchone(),
                             ("verified" if applied else "pending",))
            self.assertEqual(db.execute("SELECT state FROM jobs WHERE id=?", (proof["job_id"],)).fetchone(),
                             ("done" if applied else "applying",))
        tags = _git(directory / "repo", "tag", "--list", "relay-checkpoint-*").decode().splitlines()
        if phase == "pre_write":
            self.assertEqual(tags, [])
        else:
            tag, = tags
            self.assertEqual(_git(directory / "repo", "rev-parse", f"refs/tags/{tag}").decode().strip(),
                             proof["commit"])
        return directory, proof

    def start_owner(self, directory, proof):
        core = Relay(directory / "profile", ScriptedStudio())
        self.addCleanup(core.close)
        owner = core.auth("desktop", proof["auth"])
        self.assertIsNotNone(owner)
        status = receipt(core, owner, proof["goal"])
        self.assertEqual(status["state"], "reconcile_required")
        self.assertEqual(status["publication"]["state"], "reconcile_required")
        self.assertEqual(tuple(event["code"] for event in status["events"]),
                         EXPECTED_HISTORY + ("restart_reconcile",))
        self.assertEqual([event["seq"] for event in status["events"]], list(range(1, status["revision"]+1)))
        self.assertEqual([attempt["status"] for attempt in status["attempts"]], ["failed", "passed"])
        self.assertEqual(core.grants, {})
        return core, owner, status

    def grant(self, core, owner, directory, proof):
        access = dispatch(core, owner, "access", op="add", path=str(directory / "repo"),
                          topic=proof["topic"], write=True)
        return access["roots"][0]["id"]

    def reconcile(self, core, owner, proof, root, revision):
        return dispatch(core, owner, "code-repair-journal", op="reconcile", goalId=proof["goal"],
                        rootId=root, revision=revision)

    def test_exit_after_claim_before_checkpoint_preserves_original_and_does_not_rearm(self):
        directory, proof = self.launch("pre_write")
        target = directory / "repo" / "maths.py"
        self.assertEqual(fingerprint(target), proof["original_hash"])
        self.assertFalse((directory / "profile" / "Backups").exists())
        core, owner, status = self.start_owner(directory, proof)
        thread = dispatch(core, owner, "thread", topic=proof["topic"])["messages"][-1]
        self.assertEqual(thread["repairGoal"], proof["goal"])
        self.assertNotIn("codeRestore", thread)
        root = self.grant(core, owner, directory, proof)
        with mock.patch("repository_coding.fs.commit", side_effect=AssertionError("unexpected replacement")) as write:
            with self.assertRaises(ValueError):
                self.reconcile(core, owner, proof, root, status["revision"])
            with self.assertRaises(ValueError):
                dispatch(core, owner, "code-repair-journal", **(proof["approve"] |
                         {"revision":status["revision"], "requestId":"3"*32}))
            write.assert_not_called()
        self.assertEqual(fingerprint(target), proof["original_hash"])
        self.assertEqual(receipt(core, owner, proof["goal"]), status)
        self.assertEqual(core.one("SELECT count(*) AS n FROM repair_save_claims")["n"], 1)

    def test_exit_after_replacement_recovers_exact_bytes_without_second_write(self):
        directory, proof = self.launch("post_replacement")
        target = directory / "repo" / "maths.py"
        self.assertEqual(fingerprint(target), proof["candidate_hash"])
        core, owner, status = self.start_owner(directory, proof)
        with self.assertRaises(ValueError):
            self.reconcile(core, owner, proof, "1", status["revision"])
        root = self.grant(core, owner, directory, proof)
        with mock.patch("repository_coding.fs.commit", side_effect=AssertionError("unexpected replacement")) as write:
            result = self.reconcile(core, owner, proof, root, status["revision"])
            self.assertEqual(result["state"], "applied")
            with self.assertRaises(ValueError):
                self.reconcile(core, owner, proof, root, status["revision"])
            write.assert_not_called()
        current = receipt(core, owner, proof["goal"])
        self.assertEqual(current["events"][-1]["code"], "publication_verified")
        self.assertEqual(current["revision"], status["revision"] + 1)
        self.assertEqual(current["publication"]["method"], "recovered_readback")
        self.assertEqual(fingerprint(target), proof["candidate_hash"])
        self.assertEqual([fingerprint(path) for path in (directory / "profile" / "Backups").iterdir()],
                         [proof["original_hash"]])
        self.assertEqual(core.one("SELECT count(*) AS n FROM repair_save_claims")["n"], 1)

    def test_exit_then_changed_backup_stays_unresolved_and_cannot_write(self):
        directory, proof = self.launch("post_replacement")
        backup, = (directory / "profile" / "Backups").iterdir()
        backup.write_bytes(b"synthetic modified backup")
        core, owner, status = self.start_owner(directory, proof)
        root = self.grant(core, owner, directory, proof)
        with mock.patch("repository_coding.fs.commit", side_effect=AssertionError("unexpected replacement")) as write:
            with self.assertRaisesRegex(ValueError, "backup"):
                self.reconcile(core, owner, proof, root, status["revision"])
            write.assert_not_called()
        self.assertEqual(fingerprint(directory / "repo" / "maths.py"), proof["candidate_hash"])
        self.assertEqual(receipt(core, owner, proof["goal"]), status)
        self.assertEqual(core.one("SELECT count(*) AS n FROM repair_save_claims")["n"], 1)

    def test_private_goal_is_absent_from_generic_host_views_and_stale_threads(self):
        directory, proof = self.launch("post_replacement")
        core, owner, status = self.start_owner(directory, proof)
        other = core.auth("desktop", core.login("desktop", core.pin)["token"])
        visible = dispatch(core, other, "thread", topic=proof["topic"])
        self.assertNotIn(REVIEW_GOAL, json.dumps(visible))
        self.assertNotIn("repairGoal", json.dumps(visible))
        self.assertNotIn("codeRestore", json.dumps(visible))
        self.assertNotIn("maths.py", json.dumps(visible))
        self.assertNotIn(REVIEW_GOAL, json.dumps(core.home(True, other)))
        self.assertNotIn(REVIEW_GOAL, json.dumps(dispatch(core, other, "conversations", op="search", search="q139")))
        with self.assertRaises(ValueError):
            dispatch(core, other, "progress", id=proof["job_id"])
        with self.assertRaises(ValueError):
            receipt(core, other, proof["goal"])
        self.assertEqual(status["goalText"], REVIEW_GOAL)

        previous = dict(owner)
        project_spaces.dispatch(core, owner, {"op":"create", "version":0, "name":"Other project"})
        with self.assertRaises(ValueError):
            receipt(core, previous, proof["goal"])
        with self.assertRaises(ValueError):
            dispatch(core, previous, "progress", id=proof["job_id"])
        stale = core.thread_data(proof["topic"], previous)
        self.assertNotIn(REVIEW_GOAL, json.dumps(stale))
        self.assertNotIn("repairGoal", json.dumps(stale))
        self.assertNotIn("codeRestore", json.dumps(stale))


    def test_checkpoint_and_backup_cuts_keep_original_and_do_not_rearm(self):
        for phase in ("post_checkpoint", "post_backup"):
            with self.subTest(phase=phase):
                directory, proof = self.launch(phase)
                target = directory / "repo" / "maths.py"
                self.assertEqual(fingerprint(target), proof["original_hash"])
                backups = list((directory / "profile" / "Backups").glob("*"))
                self.assertEqual([fingerprint(path) for path in backups],
                                 [proof["original_hash"]] if phase == "post_backup" else [])
                core, owner, status = self.start_owner(directory, proof)
                root = self.grant(core, owner, directory, proof)
                with mock.patch("repository_coding.fs.commit") as write, self.assertRaises(ValueError):
                    self.reconcile(core, owner, proof, root, status["revision"])
                write.assert_not_called()
                self.assertEqual(receipt(core, owner, proof["goal"]), status)

    def test_cut_before_or_during_effect_never_commits_generic_done(self):
        for phase in ("pre_effect", "during_effect"):
            with self.subTest(phase=phase):
                directory, proof = self.launch(phase)
                self.assertEqual(fingerprint(directory / "repo" / "maths.py"), proof["candidate_hash"])
                core, owner, status = self.start_owner(directory, proof)
                self.assertNotEqual(core.job(proof["job_id"])["state"], "done")
                root = self.grant(core, owner, directory, proof)
                with mock.patch("repository_coding.fs.commit") as write:
                    self.assertEqual(self.reconcile(core, owner, proof, root, status["revision"])["state"], "applied")
                write.assert_not_called()
                self.assertEqual(core.job(proof["job_id"])["state"], "done")

    def test_cut_after_effect_keeps_both_receipts_done_and_never_replays(self):
        directory, proof = self.launch("post_effect")
        core = Relay(directory / "profile", ScriptedStudio())
        self.addCleanup(core.close)
        owner = core.auth("desktop", proof["auth"])
        self.assertEqual(receipt(core, owner, proof["goal"])["state"], "applied")
        self.assertEqual(core.job(proof["job_id"])["state"], "done")
        self.grant(core, owner, directory, proof)
        with mock.patch("repository_coding.fs.commit") as write, self.assertRaises(ValueError):
            dispatch(core, owner, "code-repair-journal", **proof["approve"])
        write.assert_not_called()
        self.assertEqual(receipt(core, owner, proof["goal"])["publication"]["method"], "initial_readback")
        self.assertEqual(fingerprint(directory / "repo" / "maths.py"), proof["candidate_hash"])


if __name__ == "__main__":
    seed(Path(sys.argv[1]), sys.argv[2])
