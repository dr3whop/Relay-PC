"""Restart, integrity, and API coverage for a queued verified report."""
from io import BytesIO
import hashlib
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from openpyxl import Workbook, load_workbook
from starlette.testclient import TestClient

import goal_ledger
import relay
from tests.test_access import ScriptedStudio


LOG = b"Part,Planned_g,Used_g\nTray,20,24\nHandle,40,39\n"
REQUEST = "0" * 32


class GoalLedgerTests(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.core = relay.Relay(self.folder, ScriptedStudio())
        self.addCleanup(lambda: self.core.close())
        self.token = self.core.login("desktop", self.core.pin)["token"]
        self.actor = self.core.auth("desktop", self.token)
        self.name = self.core.upload("Goals.csv", LOG, "owner")

    def restart(self):
        self.core.close()
        self.core = relay.Relay(self.folder, ScriptedStudio())
        self.actor = self.core.auth("desktop", self.token)

    def start(self, **params):
        data = {"name": self.name, "requestId": REQUEST} | params
        return self.core.dispatch("goal-report", data, "desktop", self.actor)["id"]

    def state(self, identifier):
        return self.core.job(identifier)["state"]

    def test_queued_report_recovers_and_same_request_does_not_duplicate(self):
        jid = self.start()
        self.core.update(jid, state="running")
        goal_ledger._phase(self.core, jid, 1)
        self.restart()
        self.assertEqual(self.state(jid), "queued")
        self.assertEqual(self.start(), jid)
        with mock.patch.object(self.core.studio, "generate", create=True, side_effect=AssertionError):
            self.assertTrue(self.core.process_one())
        job = self.core.job(jid)
        self.assertEqual(job["state"], "done")
        self.assertIn("63 g minus planned 60 g equals 3 g", job["answer"])
        self.assertEqual(self.start(), jid)
        self.assertFalse(self.core.process_one())
        self.assertEqual(len(self.core.many("SELECT 1 FROM jobs")), 1)
        self.assertEqual(goal_ledger.cards(self.core, self.actor["id"], "owner"),
                         [{"id": jid, "state": "done", "verified": 3, "total": 3}])
        self.restart()
        self.assertEqual(self.core.job(jid)["answer"], job["answer"])
        self.assertFalse(self.core.process_one())

    def test_cold_process_exit_mid_read_resumes_once(self):
        jid = self.start()
        self.core.close()
        child = """import os, sys
from pathlib import Path
import goal_ledger
import relay
core = relay.Relay(Path(sys.argv[1]))
core.update(sys.argv[2], state='running')
goal_ledger._phase(core, sys.argv[2], 1)
os._exit(73)
"""
        process = subprocess.run([sys.executable, "-B", "-c", child, str(self.folder), jid],
                                 cwd=Path(__file__).resolve().parents[1], timeout=30,
                                 capture_output=True, check=False)
        self.assertEqual(process.returncode, 73, process.stderr.decode(errors="replace"))
        self.restart()
        self.assertEqual(self.state(jid), "queued")
        self.assertTrue(self.core.process_one())
        self.assertEqual(self.state(jid), "done")
        self.assertEqual(self.start(), jid)
        self.assertFalse(self.core.process_one())

    def _maker_copy(self):
        project = self.core.dispatch("spaces", {"op": "create", "version": 0, "name": "Maker"},
                                     "desktop", self.actor)
        headers = {"X-Relay": "1", "Origin": relay.LOCAL, "Authorization": "Bearer " + self.token,
                   "X-Relay-Project": project["project"], "X-Relay-Version": str(project["version"])}
        book = Workbook()
        book.active.title = "Print log"
        for row in (("Part", "Planned grams", "Actual grams"), ("Bracket", 100, 135),
                    ("Test ring", 40, 52), ("Label", 30, 27), ("Material rate USD/g", .021, None)):
            book.active.append(row)
        raw = BytesIO()
        book.save(raw)
        with TestClient(relay.make_app(self.core), base_url=relay.LOCAL, client=("127.0.0.1", 5000)) as client:
            upload = client.post("/api/upload?name=maker.xlsx", headers=headers,
                                 content=raw.getvalue())
            self.assertTrue(upload.is_success, upload.text)
            data = {"name": upload.json()["name"], "requestId": REQUEST, "saveCopy": True}
            reply = client.post("/api/goal-report", headers=headers, json=data)
            self.assertTrue(reply.is_success, reply.text)
            self.assertEqual(client.post("/api/goal-report", headers=headers, json=data).json(), reply.json())
            changed = client.post("/api/goal-report", headers=headers, json={**data, "saveCopy": False})
            self.assertEqual(changed.status_code, 400)
        return project["project"], reply.json()["id"], raw.getvalue()

    def _assert_maker_copy(self, project, jid, original):
        job = self.core.job(jid)
        self.assertEqual(job["state"], "done", job["error"])
        self.assertIn("Actual material cost USD: 4.49", job["answer"])
        raw = relay.space_files.read(self.core, project, job["output"])
        self.assertEqual(relay.space_files.read(self.core, project, "maker.xlsx"), original)
        with BytesIO(raw) as stream:
            book = load_workbook(stream, read_only=True)
            try:
                self.assertEqual(book.sheetnames, ["Report", "Summary"])
                values = dict(book["Summary"].values)
                self.assertEqual([values[name] for name in (
                    "Planned grams", "Actual grams", "Net excess grams", "Positive-only excess grams",
                    "Actual material cost USD", "Row 2 (Bracket) share of net excess (%)")],
                    [170, 214, 44, 47, 4.49, 79.55])
            finally:
                book.close()
        receipt = self.core.one("SELECT state,receipt FROM report_goal_steps WHERE goal=? AND ordinal=3", jid)
        self.assertEqual(receipt, {"state": "verified", "receipt": hashlib.sha256(raw).hexdigest()})
        self.assertEqual(len(relay.space_files.listing(self.core, project)), 2)

    def test_explicit_maker_copy_preserves_source_and_reopens_verified_summary(self):
        project, jid, original = self._maker_copy()
        self.assertTrue(self.core.process_one())
        self._assert_maker_copy(project, jid, original)

    def test_process_exit_after_copy_registration_reconciles_same_file(self):
        project, jid, original = self._maker_copy()
        self.core.close()
        child = """import os, sys
import goal_ledger, relay
core = relay.Relay(sys.argv[1])
goal_ledger._finish_copy = lambda *_: os._exit(74)
core.process_one()
"""
        process = subprocess.run([sys.executable, "-B", "-c", child, str(self.folder)],
                                 cwd=Path(__file__).resolve().parents[1], timeout=30, capture_output=True)
        self.assertEqual(process.returncode, 74, process.stderr.decode(errors="replace"))
        self.restart()
        self._assert_maker_copy(project, jid, original)
        self.assertFalse(self.core.process_one())
        self.restart()
        self._assert_maker_copy(project, jid, original)

    def test_missing_copy_after_committed_registration_stops_for_review(self):
        project, jid, _ = self._maker_copy()
        with mock.patch.object(goal_ledger, "_finish_copy", side_effect=RuntimeError("interrupted")):
            self.assertTrue(self.core.process_one())
        saved = self.core.one("SELECT file_id FROM report_goal_exports WHERE goal=?", jid)
        relay.space_files._path(self.core, project, saved["file_id"]).unlink()
        self.core.update(jid, state="running")
        self.restart()
        self.assertEqual(self.state(jid), "failed")
        self.assertEqual(goal_ledger.cards(self.core, self.actor["id"], project)[0]["state"], "review")
        self.assertFalse(self.core.process_one())
        self.assertEqual(len(relay.space_files.listing(self.core, project)), 1)

    def test_named_project_switch_blocks_execution_and_keeps_receipts_private(self):
        spaces = relay.project_spaces
        first = self.core.dispatch("spaces", {"op": "create", "version": 0, "name": "Print notes"},
                                   "desktop", self.actor)
        project = first["project"]
        scoped = dict(self.actor, _space=project, _version=first["version"])
        name = relay.space_files.upload(self.core, scoped, project, first["version"], "Print notes.csv", LOG)
        goal = self.core.dispatch("goal-report", {"name": name, "requestId": REQUEST}, "desktop", scoped)["id"]
        self.core.dispatch("spaces", {"op": "select", "version": first["version"], "project": "owner"},
                           "desktop", self.actor)
        self.assertEqual(goal_ledger.cards(self.core, self.actor["id"], "owner"), [])
        self.assertTrue(self.core.process_one())
        self.assertEqual(self.state(goal), "failed")
        self.assertEqual(goal_ledger.cards(self.core, self.actor["id"], project)[0]["state"], "blocked")
        self.assertEqual(spaces.current(self.core, True, self.actor), "owner")

    def test_unknown_publication_remains_for_review(self):
        jid = self.start()
        self.core.update(jid, state="running")
        goal_ledger._phase(self.core, jid, 3)
        self.restart()
        self.assertEqual(self.state(jid), "failed")
        self.assertFalse(self.core.process_one())
        self.assertEqual(goal_ledger.cards(self.core, self.actor["id"], "owner")[0]["state"], "review")
        self.assertEqual(self.start(), jid)

    def test_interrupted_read_requeues_only_once(self):
        jid = self.start()
        for _ in range(2):
            self.core.update(jid, state="running")
            self.restart()
        self.assertEqual(self.state(jid), "failed")
        self.assertEqual(goal_ledger.cards(self.core, self.actor["id"], "owner")[0]["state"], "interrupted")
        self.assertFalse(self.core.process_one())

    def test_stop_after_read_prevents_calculation_and_publication(self):
        jid = self.start()
        original = goal_ledger.workbook.inspect_log

        def inspect(*args):
            rows = original(*args)
            with self.core.lock:
                self.core.cancel_task(jid)
            return rows

        with mock.patch.object(goal_ledger.workbook, "inspect_log", side_effect=inspect), \
             mock.patch.object(goal_ledger.workbook, "compute_differences", side_effect=AssertionError):
            self.assertTrue(self.core.process_one())
        self.assertEqual(self.state(jid), "cancelled")
        self.restart()
        self.assertFalse(self.core.process_one())
        self.assertEqual(self.core.job(jid)["answer"], "")

    def test_removed_or_changed_source_and_revoked_sign_in_block_completion(self):
        for counter, revoke in enumerate((False, True)):
            with self.subTest(revoke=revoke):
                jid = self.start(requestId=str(counter) * 32)
                self.core.update(jid, state="running")
                if revoke:
                    self.core.sql("DELETE FROM sessions WHERE id=?", self.actor["id"])
                else:
                    (self.core.desk.files / self.name).write_bytes(LOG + b"New,1,9\n")
                self.restart()
                self.core.process_one()
                self.assertEqual(self.state(jid), "failed")
                self.assertEqual(self.core.job(jid)["answer"], "")

    def test_write_is_atomic_between_receipt_and_publication(self):
        jid = self.start()
        execute = self.core.sql

        def database(query, *values):
            if query.startswith("UPDATE jobs SET state='done'"):
                raise RuntimeError("fixture before commit")
            return execute(query, *values)

        with mock.patch.object(self.core, "sql", side_effect=database):
            self.core.process_one()
        row = self.core.one("SELECT state,receipt FROM report_goal_steps WHERE goal=? AND ordinal=3", jid)
        self.assertEqual(row, {"state": "claimed", "receipt": None})
        self.assertEqual(self.core.job(jid)["answer"], "")

    def test_offline_profile_and_gpu_do_not_change_existing_job_ownership(self):
        jid = self.start()
        self.core.update(jid, state="running")
        self.core.close()
        with mock.patch.dict("os.environ", {"RELAY_OFFLINE": "1"}):
            self.core = relay.Relay(self.folder, ScriptedStudio())
        self.assertFalse(self.core.process_one())
        self.assertEqual(self.state(jid), "running")
        self.restart()
        with mock.patch.object(self.core.gpu, "reserve", side_effect=AssertionError("No accelerator needed")):
            self.assertTrue(self.core.process_one())
        self.assertEqual(self.state(jid), "done")

    def test_paired_api_requires_own_file_and_reconnect_returns_same_goal(self):
        with TestClient(relay.make_app(self.core), base_url=relay.LOCAL,
                        client=("127.0.0.1", 5000)) as client:
            pc = {"X-Relay": "1", "Origin": relay.LOCAL, "Authorization": "Bearer " + self.token}
            origin = "https://goal-ledger.fixture.ts.net"
            phone = {"X-Relay": "1", "Origin": origin, "Tailscale-User-Login": "fixture@example.test"}
            code = client.post("/api/pair", headers=pc, json={"origin": origin}).json()["code"]
            login = client.post("/api/login", headers=phone, json={"code": code}).json()
            phone["Authorization"] = "Bearer " + login["token"]
            foreign = client.post("/api/goal-report", headers=phone, json={"name": self.name, "requestId": REQUEST})
            self.assertEqual(foreign.status_code, 400)
            upload = client.post("/api/upload", headers=phone | {"Content-Type": "application/octet-stream"},
                                 params={"name": "Paired.csv"}, content=LOG)
            self.assertEqual(upload.status_code, 200, upload.text)
            denied_copy = client.post("/api/goal-report", headers=phone,
                                      json={"name": upload.json()["name"], "requestId": REQUEST, "saveCopy": True})
            self.assertEqual(denied_copy.status_code, 400)
            pending = client.post("/api/goal-report", headers=phone,
                                  json={"name": upload.json()["name"], "requestId": REQUEST})
            self.assertEqual(pending.status_code, 200, pending.text)
            jid = pending.json()["id"]
            self.assertTrue(self.core.process_one())
            for _ in range(2):
                snapshot = client.post("/api/assistant-center", headers=phone, json={}).json()
                self.assertEqual(snapshot["goals"], [{"id": jid, "state": "done", "verified": 3, "total": 3}])
            owner = client.post("/api/assistant-center", headers=pc, json={}).json()
            self.assertEqual(owner["goals"], [])
            self.assertEqual(client.post("/api/logout", headers=phone, json={}).status_code, 200)
            self.assertEqual(client.post("/api/assistant-center", headers=phone, json={}).status_code, 401)
