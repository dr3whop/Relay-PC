"""Exercise the real SQLite receipt and local files with synthetic print logs only."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import sqlite3
import tempfile
import threading
from unittest import TestCase, mock

from desk import Desk
from model import Stopped
import operations
from relay import Relay
import workbook


DATA = b"Part,Planned_g,Used_g\nOne,160,172\nTwo,240,306\nThree,200,212\n"


class Core:
    sql, one, update = Relay.sql, Relay.one, Relay.update

    def __init__(self, root):
        self.desk = Desk(root)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(root / "test.sqlite3", isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, output TEXT, modified REAL)")
        self.db.execute("INSERT OR IGNORE INTO jobs(id) VALUES('one'),('two')")
        operations.migrate(self.db)
        self.register_artifact = mock.Mock()


class OperationTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.core = Core(self.root)
        self.addCleanup(lambda: self.core.db.close())
        self.source = self.core.desk.files / "test.csv"
        self.source.write_bytes(DATA)
        self.spec = dict(source="test.csv", actor="pc-session", project="owner", open=True,
                         sha256=sha256(DATA).hexdigest())
        self.job = dict(id="one", context={"workbook": self.spec})
        self.log, self.stage, self.guard, self.launch = (mock.Mock() for _ in range(4))

    def execute(self):
        return operations.execute(self.core, self.job, self.guard, self.log, self.stage, self.launch)

    def restart(self):
        self.core.db.close()
        self.core = Core(self.root)

    def copies(self):
        return list(self.core.desk.files.glob("*.xlsx"))

    def receipt(self):
        return self.core.one("SELECT * FROM workbook_operations WHERE job_id=?", self.job["id"])

    def test_migration_rolls_back_with_callers_transaction(self):
        with sqlite3.connect(":memory:") as db:
            db.execute("BEGIN")
            operations.migrate(db)
            operations.migrate(db)
            db.rollback()
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='workbook_operations'").fetchone())
        db.close()

    def test_save_verify_register_then_request_one_launch(self):
        def confirm(path):
            receipt = self.receipt()
            self.assertEqual(receipt["state"], "launching")
            self.assertEqual(path, self.core.desk.files / receipt["output"])
            self.assertEqual(self.core.one("SELECT output FROM jobs WHERE id='one'")["output"], path.name)
            self.core.register_artifact.assert_called_once_with(path.name, "owner", sha256(path.read_bytes()).hexdigest())
            workbook.verify_copy(path.read_bytes(), workbook.compute_differences(workbook.inspect_log(DATA, ".csv")))

        self.launch.side_effect = confirm
        answer, name = self.execute()
        self.assertIn("90 g", answer)
        self.assertIn("Sent", answer)
        self.assertEqual(self.source.read_bytes(), DATA)
        self.assertEqual(self.receipt()["state"], "requested")
        self.restart()
        self.assertEqual(self.execute(), (answer, name))
        self.core.register_artifact.assert_called_once()
        self.launch.assert_called_once()
        self.assertEqual(len(self.copies()), 1)
        self.assertFalse(list(self.core.desk.files.glob("*.tmp")))

    def test_save_only_then_new_operation_gets_its_own_copy(self):
        self.spec["open"] = False
        first = self.execute()
        self.assertEqual(self.receipt()["state"], "saved")
        self.assertEqual(self.execute(), first)
        self.job["id"] = "two"
        self.assertNotEqual(self.execute()[1], first[1])
        self.assertEqual(len(self.copies()), 2)
        self.launch.assert_not_called()

    def test_parallel_retry_never_duplicates_effects(self):
        with ThreadPoolExecutor(max_workers=3) as pool:
            names = [f.result()[1] for f in [pool.submit(self.execute) for _ in range(3)]]
        self.assertEqual(len(set(names)), 1)
        self.assertEqual(len(self.copies()), 1)
        self.launch.assert_called_once()

    def test_stop_or_revocation_before_publication(self):
        def stop_after_stage(raw, report, *, chart=False):
            self.guard.side_effect = Stopped()
            return True

        with mock.patch.object(workbook, "verify_copy", side_effect=stop_after_stage), self.assertRaises(Stopped):
            self.execute()
        self.assertEqual(self.copies(), [])
        self.assertFalse(list(self.core.desk.files.glob("*.tmp")))
        self.guard.side_effect = ValueError("Connection revoked")
        with self.assertRaisesRegex(ValueError, "revoked"):
            self.execute()
        self.launch.assert_not_called()
        self.core.register_artifact.assert_not_called()

    def test_stop_after_save_preserves_verified_copy_before_launch(self):
        def stop_after_save(message):
            if "Verified the saved" in message:
                self.guard.side_effect = Stopped()

        self.log.side_effect = stop_after_save
        with self.assertRaises(Stopped):
            self.execute()
        self.assertEqual(self.receipt()["state"], "saved")
        name = self.copies()[0].name
        self.assertEqual(self.core.one("SELECT output FROM jobs WHERE id='one'")["output"], name)
        self.launch.assert_not_called()
        self.log.side_effect = self.guard.side_effect = None
        self.restart()
        self.assertEqual(self.execute()[1], name)
        self.launch.assert_called_once()
        self.assertEqual(len(self.copies()), 1)

    def test_crash_after_publish_before_receipt_reconciles_the_same_file(self):
        publish = operations._publish

        def interrupted(temp, path):
            publish(temp, path)
            raise SystemExit("power loss")

        with mock.patch.object(operations, "_publish", interrupted), self.assertRaises(SystemExit):
            self.execute()
        self.assertEqual(self.receipt()["state"], "publishing")
        output = self.copies()[0]
        self.launch.assert_not_called()
        self.restart()
        with mock.patch.object(operations, "_publish", side_effect=AssertionError("second publish")):
            self.assertEqual(self.execute()[1], output.name)
        self.assertEqual(self.receipt()["state"], "requested")
        self.launch.assert_called_once_with(output)
        self.assertEqual(len(self.copies()), 1)

    def test_stop_during_publication_keeps_the_verified_result_link(self):
        publish = operations._publish

        def stop_after_publish(temp, path):
            publish(temp, path)
            self.guard.side_effect = Stopped()

        with mock.patch.object(operations, "_publish", stop_after_publish), self.assertRaises(Stopped):
            self.execute()
        self.assertEqual(self.receipt()["state"], "saved")
        self.core.register_artifact.assert_called_once()
        self.assertEqual(self.core.one("SELECT output FROM jobs WHERE id='one'")["output"], self.copies()[0].name)
        self.launch.assert_not_called()

    def test_recheck_input_and_result_immediately_before_opening(self):
        for jid in ("one", "two"):
            self.job["id"] = jid
            self.source.write_bytes(DATA)
            def change(message):
                if message.startswith("Opening"):
                    target = self.source if jid == "one" else self.core.desk.files / self.receipt()["output"]
                    target.write_bytes(b"modified")
            self.stage.side_effect = change
            with self.subTest(jid=jid), self.assertRaises(ValueError):
                self.execute()
            self.assertEqual(self.receipt()["state"], "saved")
            self.launch.assert_not_called()

    def test_uncertain_launch_is_not_dispatched_again(self):
        self.launch.side_effect = SystemExit("power loss during launch")
        with self.assertRaises(SystemExit):
            self.execute()
        self.assertEqual(self.receipt()["state"], "launching")
        self.restart()
        answer, name = self.execute()
        self.assertIn("could not be confirmed", answer)
        self.assertEqual(self.receipt()["state"], "unknown")
        self.assertEqual(self.execute()[1], name)
        self.launch.assert_called_once()
        self.assertEqual(len(self.copies()), 1)

    def test_absent_viewer_or_timeout_keeps_output(self):
        for jid, error, outcome in [("one", FileNotFoundError(), "unavailable"), ("two", TimeoutError(), "unknown")]:
            with self.subTest(outcome=outcome):
                self.job["id"] = jid
                self.launch = mock.Mock(side_effect=error)
                answer, name = self.execute()
                self.assertIn(name, answer)
                self.assertEqual(self.receipt()["state"], outcome)
                self.assertIn(self.core.desk.files / name, self.copies())
                self.assertEqual(self.execute(), (answer, name))
                self.launch.assert_called_once()

    def test_stale_input_before_start_and_before_publish(self):
        self.source.write_bytes(DATA + b"Another,2,4")
        with self.assertRaisesRegex(ValueError, "source changed"):
            self.execute()
        self.source.write_bytes(DATA)
        verify = workbook.verify_copy

        def change(raw, report, *, chart=False):
            self.source.write_bytes(DATA + b"Changed,2,4")
            return verify(raw, report, chart=chart)

        with mock.patch.object(workbook, "verify_copy", change), self.assertRaisesRegex(ValueError, "source changed"):
            self.execute()
        self.assertEqual(self.copies(), [])
        self.launch.assert_not_called()

    def test_changed_or_deleted_verified_copy_never_recreated(self):
        self.execute()
        path = self.copies()[0]
        path.write_bytes(b"someone else's changes")
        with self.assertRaises(ValueError):
            self.execute()
        self.assertEqual(path.read_bytes(), b"someone else's changes")
        path.unlink()
        with self.assertRaises(ValueError):
            self.execute()
        self.assertEqual(self.copies(), [])
        self.launch.assert_called_once()

    def test_racing_destination_and_locked_write_never_overwrite(self):
        with mock.patch.object(operations, "_publish", side_effect=PermissionError()), self.assertRaises(ValueError):
            self.execute()
        self.assertEqual(self.receipt()["state"], "prepared")
        publish = operations._publish

        def raced(temp, path):
            path.write_bytes(b"other file")
            publish(temp, path)

        with mock.patch.object(operations, "_publish", raced), self.assertRaises(ValueError):
            self.execute()
        with self.assertRaises(ValueError):
            self.execute()
        self.assertEqual(self.copies()[0].read_bytes(), b"other file")
        self.assertEqual(self.source.read_bytes(), DATA)
        self.core.register_artifact.assert_not_called()
        self.launch.assert_not_called()

    def test_receipt_cannot_change_origin_or_effect(self):
        self.spec["open"] = False
        self.execute()
        for field, value in (("actor", "other"), ("project", "other"), ("open", True),
                             ("source", "../test.csv"), ("sha256", "0" * 64)):
            with self.subTest(field=field), mock.patch.dict(self.spec, {field:value}), self.assertRaises(ValueError):
                self.execute()
        self.launch.assert_not_called()
        self.assertEqual(len(self.copies()), 1)
