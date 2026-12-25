"""A disposable SQLite ledger and real temporary XLSX copies. No app or model."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import time
from unittest import TestCase, mock

from openpyxl import load_workbook

import analysis_exports as service
from desk import Desk
import operations
import project_spaces
import projects
import table_analysis
from tests.test_project_spaces import Core as QueryHelpers
from tests.test_table_analysis import CSV, book, packed
import workspace_files


class Core:
    sql, one, many, desktop_session = (QueryHelpers.sql, QueryHelpers.one,
                                       QueryHelpers.many, QueryHelpers.desktop_session)

    def __init__(self, root):
        self.desk = Desk(root)
        self.stopping = threading.Event()
        self.lock = threading.RLock()
        self.db = sqlite3.connect(root / "synthetic.sqlite3", isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,scope TEXT,expires REAL);
            CREATE TABLE IF NOT EXISTS notes(id TEXT PRIMARY KEY,value TEXT,project TEXT);
            CREATE TABLE IF NOT EXISTS workbook_grant(project TEXT PRIMARY KEY,enabled INTEGER,revision INTEGER);
            INSERT OR IGNORE INTO workbook_grant VALUES('owner',1,1);
            CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY,name TEXT,normalized TEXT UNIQUE,
                                               project TEXT,sha256 TEXT,revision INTEGER);
        """)
        for actor, scope in (("pc", "desktop"), ("other", "desktop"), ("phone", "paired")):
            self.sql("INSERT OR IGNORE INTO sessions VALUES(?,?,?)", actor, scope, time.time() + 600)
        project_spaces.migrate(self.db)
        service.migrate(self.db)

    def register_artifact(self, name, project, digest):
        projects.register(self.db, name, project, digest)


class AnalysisExportTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.core = Core(self.root)
        self.addCleanup(lambda: self.core.db.close())
        self.folder = self.core.desk.files
        self.source = self.folder / "sample.csv"
        self.source.write_bytes(CSV)
        self.actor = {"id": "pc"}
        self.request = dict(op="export", name=self.source.name, sha256=sha256(CSV).hexdigest(),
                            selections=[dict(sheet="CSV", range="A1:C4")], requestId="a" * 32)
        self.analysis = {k: v for k, v in self.request.items() if k != "requestId"}
        self.analysis["op"] = "analyze"

    def call(self, data=None, *, actor="pc", project="owner", version=0, cancelled=None):
        return service.dispatch(self.core, {"id": actor}, project, version,
                                self.request if data is None else data, cancelled=cancelled)

    def restart(self):
        self.core.db.close()
        self.core = Core(self.root)

    def copies(self):
        return list(self.folder.glob("Relay analysis *.xlsx"))

    def ledger(self):
        return self.core.one("SELECT * FROM analysis_exports WHERE request_id=?", self.request["requestId"])

    def recheck(self):
        return self.call(dict(op="recheck", id=self.ledger()["id"]))

    def test_migration_is_idempotent_and_uses_callers_transaction(self):
        self.core.sql("BEGIN IMMEDIATE")
        self.core.sql("DROP TABLE analysis_exports")
        service.migrate(self.core.db)
        service.migrate(self.core.db)
        self.assertTrue(self.core.db.in_transaction)
        self.core.db.rollback()
        self.assertEqual(self.core.many("SELECT * FROM analysis_exports"), [])

    def test_catalog_analyze_export_and_recheck_prove_each_row_and_do_not_launch(self):
        with mock.patch.object(operations, "launch_workbook", side_effect=AssertionError("No launch")) as launch:
            catalog = self.call(dict(op="catalog", name=self.source.name))
            self.assertEqual(catalog["sha256"], self.request["sha256"])
            self.assertEqual(catalog["sheets"][0]["range"], "A1:C4")
            report = self.call(self.analysis)
            self.assertEqual(self.core.many("SELECT * FROM artifacts"), [])
            self.assertEqual(self.ledger(), {})
            result = self.call()
            self.assertEqual(result["report"], report)
            self.assertTrue(result["verified"])
            self.assertEqual(result["state"], "saved")
            self.assertEqual(result["receipt"]["totals"]["difference"], "90")
            self.assertEqual([row["difference"] for row in report["rows"]], ["12", "66", "12"])
            self.assertEqual(report["rows"][1]["plannedCell"], "B3")
            self.assertEqual(report["rows"][1]["usedCell"], "C3")
            self.assertEqual(self.recheck(), result)
            launch.assert_not_called()
        path, = self.copies()
        self.assertEqual(path.name, result["output"])
        output = path.read_bytes()
        self.assertEqual(result["receipt"]["outputSha256"], sha256(output).hexdigest())
        self.assertEqual(self.source.read_bytes(), CSV)
        self.assertEqual(self.core.one("SELECT project FROM artifacts WHERE name=?", path.name), {"project": "owner"})
        reopened = load_workbook(BytesIO(output))
        self.assertEqual([reopened["Report"][f"D{i}"].value for i in range(2, 6)], [12, 66, 12, 90])
        self.assertEqual(reopened["Summary"]._charts[0].series[0].val.numRef.f, "'Report'!$D$2:$D$4")
        self.assertEqual(list(self.folder.glob("*.tmp")), [])

    def test_multiple_sheets_and_a_missing_sum_cache_match_the_source(self):
        original = book()
        extra = original.create_sheet("Second")
        extra.append(("Part", "Target_g", "Actual_g"))
        extra.append(("One", 5, 2))
        extra.append(("Total", "=SUM(B2:B2)", 2))
        content = packed(original)
        name = self.core.desk.store("original.xlsx", content, True)
        result = self.call(dict(self.request, name=name, sha256=sha256(content).hexdigest(), unit="g",
                          selections=[dict(sheet="Report", range="A1:C4"),
                                      dict(sheet="Second", range="A1:C3", totals=True)]))
        self.assertEqual(result["report"]["rows"][-1]["sheet"], "Second")
        self.assertEqual(result["receipt"]["totals"]["difference"], "87")
        self.assertEqual(result["receipt"]["ranges"][1]["checks"]["planned"]["cache"], "missing")
        self.assertEqual(self.recheck(), result)
        self.assertEqual((self.folder / name).read_bytes(), content)

    def test_findings_describe_selected_rows_and_recheck_the_same_workbook(self):
        raw = (b"Item,Target_g,Actual_g,Notes\nOne,10,11,A\nTwo,20,21,\n"
               b"Three,30,31,A\nFour,40,41,B\nFive,500,51,\nTotal,600,155,\n")
        self.source.write_bytes(raw)
        self.request.update(sha256=sha256(raw).hexdigest(),
                            selections=[dict(sheet="CSV", range="A1:D7", totals=True,
                                             label="A", planned="B", used="C")])
        result = self.call()
        profile = result["report"]["ranges"][0]["insights"]
        self.assertEqual(profile["rowCount"], 5)
        self.assertEqual(profile["missingCount"], 2)
        self.assertEqual(profile["columns"][1]["outliers"], [{"row": 6, "value": "500"}])
        self.assertEqual(profile["columns"][1]["trend"], "Rising")
        self.assertEqual(profile["columns"][2]["median"], "31")
        summary = load_workbook(self.folder / result["output"])["Summary"]
        self.assertIn(("Automatic findings", "'CSV'!A1:D7"), [row[:2] for row in summary.values])
        self.assertTrue(any(row[:3] == ("Notes", "Text", "2 of 5 blank") for row in summary.values))
        self.assertEqual(self.recheck(), result)

    def test_existing_receipt_still_rechecks_with_original_workbook_format(self):
        export = table_analysis.export
        with mock.patch.object(table_analysis, "export",
                               side_effect=lambda *args, **options: export(*args, **dict(options, insights=False))):
            result = self.call()
        self.assertEqual(result["receipt"]["version"], 1)
        self.assertEqual(self.recheck(), result)

    def test_signin_project_and_identity_are_checked_for_reads_and_writes(self):
        source = dict(op="catalog", name=self.source.name)
        for data in (source, self.analysis, self.request):
            for kwargs in (dict(actor="phone"), dict(actor="missing"), dict(version=True),
                           dict(version=1), dict(project="legacy"), dict(project="paired-phone")):
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    self.call(data, **kwargs)
        state = project_spaces.dispatch(self.core, self.actor, dict(op="create", name="Lab", version=0))
        self.assertRaises(ValueError, self.call, project=state["project"], version=state["version"])
        project_spaces.dispatch(self.core, self.actor, dict(op="select", project="owner", version=1))
        self.assertRaises(ValueError, self.call)
        self.core.sql("UPDATE sessions SET expires=0 WHERE id='pc'")
        self.assertRaises(ValueError, self.call, version=2)
        self.assertFalse(self.ledger())
        self.assertEqual(self.copies(), [])

    def test_other_artifacts_alternate_spellings_and_hard_links_cannot_supply_input(self):
        self.assertRaises(ValueError, self.call, dict(self.request, name="SAMPLE.csv"))
        self.assertRaises(ValueError, self.call, dict(self.request, name="../sample.csv"))
        alias = self.root / "alias"
        alias.hardlink_to(self.source)
        self.assertRaises(ValueError, self.call)
        alias.unlink()
        self.core.register_artifact(self.source.name, "paired-phone", self.request["sha256"])
        self.assertRaises(ValueError, self.call, dict(op="catalog", name=self.source.name))
        self.assertRaises(ValueError, self.call)
        self.assertEqual(self.core.one("SELECT project FROM artifacts")["project"], "paired-phone")
        self.assertFalse(self.ledger())

    def test_strict_request_shape_and_no_implicit_write_for_failed_calculation(self):
        for patch in (dict(open=True), dict(output="copy.xlsx"), dict(actor="pc"), dict(project="owner"),
                      dict(op="unknown"), dict(requestId="x" * 32), dict(requestId=None), dict(sha256="0" * 64),
                      dict(selections=[]), dict(unit="kg"), dict(selections=[dict(sheet="CSV", range="A1:C5")])):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.call(dict(self.request, **patch))
        self.assertEqual(list(self.folder.iterdir()), [self.source])
        self.assertEqual(self.core.many("SELECT * FROM artifacts"), [])
        self.assertFalse(self.ledger())

    def test_repeated_concurrent_requests_survive_restart_but_cannot_be_repurposed(self):
        barrier = threading.Barrier(3, timeout=10)
        def send(_):
            barrier.wait()
            return self.call()
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(send, range(3)))
        self.assertEqual(results, [results[0]] * 3)
        self.restart()
        self.assertEqual(self.call(), results[0])
        self.assertEqual(self.recheck(), results[0])
        self.assertEqual(len(self.copies()), 1)
        self.assertRaises(ValueError, self.call, dict(self.request, unit="g"))
        self.assertRaises(ValueError, self.call, actor="other")
        self.assertRaises(ValueError, self.call, dict(op="recheck", id=results[0]["id"]), actor="other")
        second = self.call(dict(self.request, requestId="b" * 32))
        self.assertNotEqual(second["output"], results[0]["output"])
        self.assertEqual(len(self.copies()), 2)

    def test_disable_blocks_new_copies_but_not_read_only_proof(self):
        result = self.call()
        self.core.sql("UPDATE workbook_grant SET enabled=0,revision=revision+1")
        self.assertEqual(self.call(self.analysis), result["report"])
        self.assertEqual(self.recheck(), result)
        self.assertEqual(self.call(), result)
        self.assertRaises(ValueError, self.call, dict(self.request, requestId="b" * 32))
        self.assertEqual(len(self.copies()), 1)

    def test_revocation_at_stage_and_restoration_do_not_revive_a_grant(self):
        write = workspace_files._write
        def revoked(stream, raw):
            write(stream, raw)
            self.core.sql("UPDATE workbook_grant SET enabled=0,revision=revision+1")
            self.core.sql("UPDATE workbook_grant SET enabled=1,revision=revision+1")
        with mock.patch.object(workspace_files, "_write", revoked):
            self.assertRaisesRegex(ValueError, "access changed", self.call)
        self.assertEqual(self.ledger()["state"], "prepared")
        self.assertEqual(list(self.folder.iterdir()), [self.source])
        self.restart()
        self.assertRaisesRegex(ValueError, "access changed", self.call)
        self.assertFalse(self.copies())

    def test_source_revision_and_bytes_are_rechecked_on_both_sides_of_save(self):
        write = workspace_files._write
        def changed(stream, raw):
            write(stream, raw)
            self.source.write_bytes(CSV.replace(b"306", b"308"))
        with mock.patch.object(workspace_files, "_write", changed):
            self.assertRaisesRegex(ValueError, "source changed", self.call)
        self.assertFalse(self.copies())
        self.source.write_bytes(CSV)
        ready = self.call()
        self.source.write_bytes(CSV.replace(b"306", b"308"))
        self.assertRaises(ValueError, self.recheck)
        self.source.write_bytes(CSV)
        self.core.register_artifact(self.source.name, "owner", "a" * 64)
        self.core.register_artifact(self.source.name, "owner", self.request["sha256"])
        self.assertRaises(ValueError, self.recheck)
        self.assertRaises(ValueError, self.call)
        self.assertEqual([p.name for p in self.copies()], [ready["output"]])

    def test_source_replaced_during_analysis_or_final_reopen_does_not_produce_a_stale_response(self):
        def replace_during(fn):
            def run(*args, **kwargs):
                result = fn(*args, **kwargs)
                self.source.write_bytes(CSV.replace(b"306", b"310"))
                return result
            return run
        with mock.patch.object(table_analysis, "analyze", replace_during(table_analysis.analyze)):
            self.assertRaisesRegex(ValueError, "source changed", self.call, self.analysis)
        self.source.write_bytes(CSV)
        with mock.patch.object(table_analysis, "verify", replace_during(table_analysis.verify)):
            self.assertRaisesRegex(ValueError, "source changed", self.call)
        self.assertEqual(len(self.copies()), 1)
        self.assertEqual(self.ledger()["state"], "saved")

    def test_stop_before_and_after_publication_keeps_one_recoverable_copy(self):
        self.assertRaisesRegex(ValueError, "stopped", self.call, cancelled=lambda: True)
        self.assertFalse(self.ledger())
        write = workspace_files._write
        def stop_during_stage(stream, raw):
            write(stream, raw)
            self.core.stopping.set()
        with mock.patch.object(workspace_files, "_write", stop_during_stage):
            self.assertRaisesRegex(ValueError, "stopped", self.call)
        self.assertEqual(self.ledger()["state"], "prepared")
        self.assertEqual(list(self.folder.iterdir()), [self.source])
        self.core.stopping.clear()
        publish = operations._publish
        stop = threading.Event()
        def stop_after_publish(stage, dest):
            publish(stage, dest)
            stop.set()
        with mock.patch.object(operations, "_publish", stop_after_publish):
            self.assertRaisesRegex(ValueError, "stopped", self.call, cancelled=stop.is_set)
        self.assertEqual(self.ledger()["state"], "saved")
        self.assertEqual(self.call(), self.recheck())
        self.assertEqual(len(self.copies()), 1)

    def test_interrupted_before_rename_reuses_only_the_exact_verified_stage_on_explicit_retry(self):
        with mock.patch.object(operations, "_publish", side_effect=RuntimeError("interrupted")):
            self.assertRaises(RuntimeError, self.call)
        op = self.ledger()
        self.assertEqual(op["state"], "publishing")
        stage = self.folder / op["stage"]
        self.assertTrue(stage.is_file())
        self.restart()
        self.assertRaises(ValueError, self.recheck)
        self.assertFalse(self.copies())
        self.assertEqual(self.call()["id"], op["id"])
        self.assertFalse(stage.exists())
        self.assertEqual([p.name for p in self.copies()], [op["output"]])

    def test_interrupted_after_rename_reconciles_without_another_publish(self):
        with mock.patch.object(service, "_record", side_effect=RuntimeError("lost result")):
            self.assertRaises(RuntimeError, self.call)
        op = self.ledger()
        self.assertEqual(op["state"], "publishing")
        self.assertEqual(len(self.copies()), 1)
        self.restart()
        with mock.patch.object(operations, "_publish", side_effect=AssertionError("duplicate")):
            checked = self.recheck()
            self.assertEqual(checked, self.call())
        self.assertEqual(checked["id"], op["id"])
        self.assertEqual(self.ledger()["state"], "saved")

    def test_missing_stage_or_mutated_copy_does_not_trigger_a_replacement(self):
        with mock.patch.object(operations, "_publish", side_effect=RuntimeError("lost intent")):
            self.assertRaises(RuntimeError, self.call)
        stage = self.folder / self.ledger()["stage"]
        stage.write_bytes(b"changed")
        self.assertRaises(ValueError, self.call)
        stage.unlink()
        self.assertRaises(ValueError, self.call)
        self.assertFalse(self.copies())
        request = dict(self.request, requestId="c" * 32)
        result = self.call(request)
        target = self.folder / result["output"]
        target.write_bytes(b"changed")
        self.assertRaises(ValueError, self.call, request)
        self.assertEqual(target.read_bytes(), b"changed")
        target.unlink()
        self.assertRaises(ValueError, self.call, request)
        self.assertFalse(self.copies())

    def test_racing_destination_is_never_overwritten_or_registered_as_relay_output(self):
        publish = operations._publish
        def race(stage, dest):
            dest.write_bytes(b"other writer")
            publish(stage, dest)
        with mock.patch.object(operations, "_publish", race):
            self.assertRaises(ValueError, self.call)
        self.restart()
        self.assertRaises(ValueError, self.call)
        path, = self.copies()
        self.assertEqual(path.read_bytes(), b"other writer")
        self.assertFalse(self.core.one("SELECT 1 FROM artifacts WHERE name=?", path.name))
