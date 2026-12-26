"""Verified source snapshots and cell lookup in temporary Relay profiles."""
from dataclasses import asdict, replace
from decimal import Decimal, localcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from evidence import verify_print_log
import evidence_store as store
from relay import Relay
from tests.test_access import ScriptedStudio


HEADER = b"Part,Planned_g,Used_g\n"
CSV = HEADER + b"Spool adapter,160,172\nParts tray,240,306\nCable guides,200,212\n"
SHARE = "What share of the total extra grams came from the parts tray?"
TOP = "Which part accounts for the largest share of the extra grams?"


class EvidenceStoreTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.studio = ScriptedStudio()
        self.restart()
        self.addCleanup(lambda: self.core.close())
        self.core.persist("model", "synthetic")
        self.pc = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])

    def restart(self):
        if hasattr(self, "core"):
            self.core.close()
        self.core = Relay(self.root, self.studio)
        store.migrate(self.core.db)

    def prepare(self, raw=CSV, question=SHARE, filename="log.csv", paired=None, mode="chat"):
        project = "owner" if paired is None else "paired-" + paired["id"]
        name = self.core.upload(filename, raw, project)
        ticket = self.core.submit(dict(prompt=question, files=[name], mode=mode),
                                  self.pc if paired is None else None, paired=paired)
        job = self.core.job(ticket["id"])
        self.core.update(job["id"], state="running")
        return job, verify_print_log(question, name, raw)

    def finish(self, job, result):
        store.record(self.core, job, result)
        self.core.update(job["id"], state="done", answer=result.answer)
        return job["id"]

    def test_wire_values_exact_source_and_fresh_results_after_restart(self):
        job, result = self.prepare()
        jid = self.finish(job, result)
        store.record(self.core, job, result)
        self.restart()
        store.migrate(self.core.db)
        value = store.public(self.core, "owner", jid)
        expected = json.loads(json.dumps(asdict(result), default=lambda n: format(n, "f")))
        rows = value["evidence"].pop("rows")
        self.assertTrue(value.pop("current"))
        self.assertEqual(value, expected)
        self.assertEqual([entry["difference"] for entry in rows], ["12", "66", "12"])
        self.assertEqual(rows[1], value["evidence"]["selected"])
        self.assertEqual(store.cells(self.core, "owner", jid, 3), dict(
            current=True, source=asdict(result.evidence.source),
            cells=[dict(cell="B3", value="240"), dict(cell="C3", value="306")], truncated=False))
        totals = store.cells(self.core, "owner", jid, 0)
        self.assertEqual([e["cell"] for e in totals["cells"]], ["B2", "C2", "B3", "C3", "B4", "C4"])
        self.assertFalse(totals["truncated"])
        self.assertEqual(self.studio.requests, [])

    def test_xlsx_agent_report_and_corrected_result(self):
        raw = (Path(__file__).resolve().parents[1] / "docs" / "samples" / "print-log.xlsx").read_bytes()
        job, result = self.prepare(raw, filename="Report.xlsx", mode="agent")
        claim = replace(result.evidence, selected=replace(result.evidence.selected, used=Decimal("300")))
        corrected = verify_print_log(SHARE, "Report.xlsx", raw, claim=claim)
        jid = self.finish(job, corrected)
        public = store.public(self.core, "owner", jid)
        self.assertEqual((public["status"], public["rechecks"]), ("corrected", 1))
        self.assertEqual(public["evidence"]["source"]["sheet"], "Report")
        self.assertEqual(store.cells(self.core, "owner", jid, 3)["cells"][-1], dict(cell="C3", value="306"))

    def test_decimal_scale_and_undefined_percentage_remain_json_safe(self):
        job, result = self.prepare(HEADER + b"Parts tray,0.001,0.001\nOther,200.100,200.100\n")
        with localcontext() as ctx:
            ctx.prec = 2
            jid = self.finish(job, result)
        facts = store.public(self.core, "owner", jid)["evidence"]
        self.assertEqual(facts["rows"][-1]["planned"], "200.100")
        self.assertEqual(facts["selected"]["difference"], "0.000")
        self.assertIsNone(facts["percentages"][0]["value"])
        self.assertEqual(store.cells(self.core, "owner", jid, 2)["cells"][0]["value"], "0.001")
        json.dumps(facts, allow_nan=False)

    def test_preview_and_totals_are_bounded_sorted_and_keep_selected_row(self):
        raw = HEADER + b"".join(f"Part {i},10,{10+i}\n".encode() for i in range(1, 21))
        jid = self.finish(*self.prepare(raw, TOP))
        facts = store.public(self.core, "owner", jid)["evidence"]
        indices = [*range(2, 13), 21]
        self.assertEqual([entry["row"] for entry in facts["rows"]], indices)
        self.assertEqual(facts["rows"][-1], facts["selected"])
        totals = store.cells(self.core, "owner", jid, 0)
        self.assertTrue(totals["truncated"])
        self.assertEqual([entry["cell"] for entry in totals["cells"]],
                         [f"{col}{n}" for n in indices for col in "BC"])
        self.assertEqual(store.cells(self.core, "owner", jid, 15)["cells"][1], dict(cell="C15", value="24"))
        self.assertEqual(facts["totals"]["difference"], "210")

    def test_polling_never_reopens_or_rehashes_workbook(self):
        jid = self.finish(*self.prepare())
        with mock.patch.object(self.core.desk, "read", side_effect=AssertionError("Unexpected read")), \
                mock.patch.object(store.workbook, "inspect_log", side_effect=AssertionError("Unexpected parse")):
            for _ in range(10):
                self.assertTrue(store.public(self.core, "owner", jid)["current"])
            (self.core.desk.files / "log.csv").unlink()
            self.assertFalse(store.public(self.core, "owner", jid)["current"])
            self.assertEqual(store.cells(self.core, "owner", jid, 3), {"current":False})

    def test_cells_require_exact_bytes_even_if_metadata_matches(self):
        jid = self.finish(*self.prepare())
        before = store._stamp(self.core, "owner", "log.csv")
        path = self.core.desk.files / "log.csv"
        path.write_bytes(CSV.replace(b"306", b"399"))
        with mock.patch.object(store, "_stamp", return_value=before):
            self.assertEqual(store.cells(self.core, "owner", jid, 3), {"current":False})
        path.write_bytes(CSV + b"New part,10,15\n")
        self.assertFalse(store.public(self.core, "owner", jid)["current"])
        self.assertEqual(store.cells(self.core, "owner", jid, 0), {"current":False})

    def test_project_boundary_is_checked_before_metadata_or_file_access(self):
        jid = self.finish(*self.prepare(paired={"id":"first"}))
        self.assertTrue(store.cells(self.core, "paired-first", jid, 3)["current"])
        with mock.patch.object(store, "directory", side_effect=AssertionError("Unexpected stat")), \
                mock.patch.object(self.core.desk, "read", side_effect=AssertionError("Unexpected read")):
            for project in ("owner", "legacy", "paired-second"):
                self.assertIsNone(store.public(self.core, project, jid))
                self.assertEqual(store.cells(self.core, project, jid, 3), {"current":False})
            self.core.register_artifact("log.csv", "paired-second", "a"*64)
            self.assertFalse(store.public(self.core, "paired-first", jid)["current"])
            self.assertEqual(store.cells(self.core, "paired-first", jid, 3), {"current":False})
            self.core.update(jid, project="owner")
            self.assertIsNone(store.public(self.core, "owner", jid))
            self.assertIsNone(store.public(self.core, "paired-first", jid))

    def test_mismatched_job_source_or_arithmetic_cannot_be_recorded(self):
        job, result = self.prepare()
        other, _ = self.prepare(filename="other.csv")
        wrong = replace(result, evidence=replace(result.evidence, percentages=()))
        for task, answer in ((job | dict(project="paired-other"), result), (other, result),
                             (job, wrong), (job, replace(result, answer="Invented result"))):
            with self.assertRaises(ValueError):
                store.record(self.core, task, answer)
        (self.core.desk.files / "log.csv").write_bytes(CSV.replace(b"306", b"305"))
        with self.assertRaises(ValueError):
            store.record(self.core, job, result)
        self.assertEqual(self.core.many("SELECT * FROM print_log_evidence"), [])

    def test_other_tasks_unclear_questions_and_invalid_rows_return_no_cells(self):
        job, result = self.prepare(question="Calculate percentage over plan")
        self.assertIsNone(result.evidence)
        store.record(self.core, job, None)
        jid = self.finish(job, result)
        self.assertIsNone(store.public(self.core, "owner", jid))
        self.assertEqual(store.cells(self.core, "owner", jid, 0), {"current":False})
        valid = self.finish(*self.prepare())
        for row in (True, False, None, "3", 3.0, -1, 1, 5, [], {}):
            self.assertEqual(store.cells(self.core, "owner", valid, row), {"current":False})
        for bad in ("missing", None, [], {}):
            self.assertIsNone(store.public(self.core, "owner", bad))
            self.assertEqual(store.cells(self.core, "owner", bad, 0), {"current":False})

    def test_caller_transaction_and_chat_deletion_own_evidence_lifetime(self):
        job, result = self.prepare()
        self.core.sql("BEGIN IMMEDIATE")
        store.record(self.core, job, result)
        self.assertIsNone(store.public(self.core, "owner", job["id"]))
        self.core.db.rollback()
        self.assertEqual(self.core.many("SELECT * FROM print_log_evidence"), [])
        self.finish(job, result)
        self.core.dispatch("remove_topic", {"topic":job["topic"]}, "desktop", self.pc)
        self.assertEqual(self.core.many("SELECT * FROM print_log_evidence"), [])
        self.assertEqual(self.core.desk.read("log.csv"), CSV)
