"""Exercise the authenticated HTTP dispatcher, worker and real local exporters."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from desk import extract
from relay import Relay, key
from tests.test_access import ScriptedStudio
import document_operations
import evidence


SAMPLES = Path(__file__).resolve().parents[1] / "docs" / "samples"
QUESTION = "At $20/kg what did all the extra filament cost?"
REPORT = QUESTION + " Save the calculation in a Word document."


class OwnerJobTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.studio = ScriptedStudio()
        self.restart()
        self.addCleanup(lambda: self.core.close())
        self.session = self.login()
        self.core.persist("model", "synthetic")
        self.request = dict(mode="docx", prompt="Prepare a note", saveCopy=True, requestId="a"*32)

    def login(self):
        return self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])

    def restart(self):
        if hasattr(self, "core"):
            self.core.close()
        self.core = Relay(self.root, self.studio)

    def call(self, route, **body):
        return self.core.dispatch(route, body, "desktop", self.session)

    def test_print_log_word_request_matches_one_calculation_only(self):
        self.assertEqual(evidence.report_question(REPORT), QUESTION.rstrip("?"))
        self.assertIsNone(evidence.parse_question(REPORT))
        for prompt in (QUESTION, REPORT + " Then open it.", REPORT.replace("Save", "Don't save"),
                       REPORT.replace("Word", "PDF"), REPORT.replace("$20/kg", "20"),
                       "Describe the table. Save the calculation in a Word document."):
            with self.subTest(prompt=prompt):
                self.assertIsNone(evidence.report_question(prompt))

    def test_checked_print_log_word_copy_reopens_without_a_model(self):
        self.core.persist("model", "")
        raw = (SAMPLES / "print-log.csv").read_bytes()
        name = self.core.upload("log.csv", raw, "owner")
        request = dict(mode="chat", autoRoute=True, prompt=REPORT, files=[name], requestId="a"*32)
        with mock.patch.object(self.core.gpu, "reserve", side_effect=AssertionError("GPU requested")):
            ticket = self.call("submit", **request)
            self.assertTrue(self.core.process_one())
        job = self.core.job(ticket["id"])
        self.assertEqual(job["mode"], "docx")
        self.assertEqual(job["state"], "done", job["error"])
        self.assertNotIn("handoff", job["context"])
        self.assertIn("Checked print log cells and arithmetic", job["events"])
        self.assertTrue(document_operations.has_receipt(self.core, job["id"]))
        saved = self.core.desk.read(job["output"])
        body = extract(saved, ".docx")
        for item in ("log.csv", "B2:B4", "C2:C4", "690 g − 600 g = 90 g", "0.09 kg × $20/kg = $1.80"):
            self.assertIn(item, body)
        self.assertEqual(self.core.desk.read(name), raw)
        self.restart()
        self.assertEqual(self.call("submit", **request), ticket)
        self.assertFalse(self.core.process_one())
        self.assertEqual(self.core.desk.read(job["output"]), saved)
        self.assertFalse(self.studio.requests)

    def test_checked_word_draft_respects_review_and_stale_source(self):
        draft = key()
        self.call("access", op="auto", enabled=True, draft=draft)
        name = self.core.upload("log.xlsx", (SAMPLES / "print-log.xlsx").read_bytes(), "owner")
        prompt = "What share of the total extra grams came from the parts tray? Save the result in a Word document."
        ticket = self.call("submit", mode="docx", prompt=prompt, files=[name], draft=draft, saveCopy=False)
        self.assertTrue(self.core.process_one())
        job = self.core.job(ticket["id"])
        self.assertEqual(job["state"], "review", job["error"])
        self.assertIn("66 g ÷ 90 g × 100 = 73.3%", job["plan"]["content"])
        self.assertTrue(self.call("access", op="status", topic=job["topic"])["auto"])
        (self.core.desk.files / name).write_bytes(self.core.desk.read(name) + b"changed")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.call("action", id=job["id"], action="approve")
        self.assertEqual(len(self.core.desk.listing()), 1)
        self.assertFalse(self.studio.requests)

    def test_checked_word_report_rejects_ambiguous_or_changed_data(self):
        raw = b"Part,Planned_g,Used_g\nStand,5,6\nTray,10,8\n"
        name = self.core.upload("log.csv", raw, "owner")
        for files in ([], [name, name]):
            with self.assertRaisesRegex(ValueError, "one CSV"):
                self.call("submit", **(self.request | dict(prompt=REPORT, files=files)))
        for letter, error in (("a", "net difference"), ("b", "changed")):
            request = self.request | dict(prompt=REPORT, files=[name], requestId=letter*32)
            ticket = self.call("submit", **request)
            if letter == "b":
                (self.core.desk.files / name).write_bytes(raw.replace(b"10,8", b"10,13"))
            self.assertTrue(self.core.process_one())
            job = self.core.job(ticket["id"])
            self.assertEqual(job["state"], "failed")
            self.assertIn(error, job["error"])
            self.assertFalse(job["output"] or document_operations.has_receipt(self.core, job["id"]))
        self.assertEqual(len(self.core.desk.listing()), 1)
        self.assertFalse(self.studio.requests)

    def test_submit_once_reopen_both_office_files_after_restart(self):
        for mode, content, request_id in (("docx","# Verified\n- One","b"*32),
                                         ("pptx","One\n- A point\n---\nTwo\n- Another","c"*32)):
            request = self.request | dict(mode=mode, requestId=request_id)
            ticket = self.call("submit", **request)
            self.assertEqual(ticket, self.call("submit", **request))
            self.studio.steps.append(content)
            self.assertTrue(self.core.process_one())
            row = self.call("thread", topic=ticket["topic"])["messages"][-1]
            self.assertEqual(row["state"],"done",row.get("error"))
            self.assertTrue(row["documentCopy"])
            self.assertNotIn("context", row)
            self.assertNotIn("actor", row)
            source = self.core.desk.read(row["output"])
            self.assertIn("One", extract(source, "."+mode))
            self.restart()
            self.assertEqual(ticket, self.call("submit", **request))
            self.assertEqual(source, self.core.desk.read(row["output"]))
            self.assertFalse(self.core.process_one())
        self.assertEqual(len(self.studio.requests), 2)
        self.assertEqual(len(self.core.desk.listing()), 2)

    def test_draft_only_does_not_consume_or_reset_existing_grant(self):
        draft = key()
        self.call("access",op="auto",enabled=True,draft=draft)
        job = self.call("submit",mode="docx",prompt="Draft only",draft=draft,saveCopy=False)
        self.studio.steps.append("# Draft only")
        self.assertTrue(self.core.process_one())
        self.assertEqual(self.core.job(job["id"])["state"],"review")
        self.assertEqual(self.core.desk.listing(),[])
        self.assertTrue(self.call("access",op="status",topic=job["topic"])["auto"])

    def test_stop_and_resume_uses_first_draft_without_repeating_inference(self):
        job = self.call("submit", **self.request)
        self.studio.steps.append("# First draft")
        with mock.patch.object(document_operations, "make_file", side_effect=OSError("forced failure")):
            self.assertTrue(self.core.process_one())
        self.assertEqual(self.core.job(job["id"])["state"], "failed")
        self.restart()
        with self.assertRaises(ValueError):
            self.core.dispatch("action", dict(id=job["id"],action="retry"), "desktop", self.login())
        self.assertEqual(self.call("action",id=job["id"],action="retry"),job)
        self.assertTrue(self.core.process_one())
        self.assertEqual(self.core.job(job["id"])["state"], "done")
        self.assertEqual(len(self.studio.requests), 1)
        self.assertEqual(len(self.core.desk.listing()), 1)

    def test_revoked_document_grant_stays_revoked_for_queued_work(self):
        self.assertTrue(self.call("home")["documentCopies"])
        job = self.call("submit", **self.request)
        self.call("document_access",enabled=False)
        self.assertFalse(self.call("home")["documentCopies"])
        self.call("document_access",enabled=True)
        self.assertTrue(self.core.process_one())
        self.assertEqual(self.core.job(job["id"])["state"],"failed")
        with self.assertRaises(ValueError):
            self.call("action",id=job["id"],action="retry")
        self.assertFalse(self.studio.requests)
        with self.assertRaises(ValueError):
            self.core.dispatch("document_access",dict(enabled=False),"paired",{"id":"phone"})

    def test_older_retry_cannot_run_behind_a_later_turn(self):
        first = self.call("submit", **self.request)
        self.call("action",id=first["id"],action="cancel")
        self.call("submit", topic=first["topic"], prompt="More recent turn")
        with self.assertRaisesRegex(ValueError, "newer"):
            self.call("action",id=first["id"],action="retry")
        self.studio.steps.append("Current answer")
        self.assertTrue(self.core.process_one())
        with self.assertRaisesRegex(ValueError, "newer"):
            self.call("action",id=first["id"],action="retry")
        self.assertFalse(self.core.process_one())

    def test_generic_retry_does_not_promote_legacy_workbook_text_to_owner_operation(self):
        name = self.core.upload("sample.csv",b"Part,Planned_g,Used_g\nStand,15,18\n","owner")
        job = self.call("submit",mode="chat",prompt="Check grams",files=[name])
        self.core.sql("UPDATE jobs SET prompt=?,state='failed',project='legacy',origin='legacy',actor=NULL WHERE id=?",
                      "Calculate differences for each part and save a new workbook.", job["id"])
        retry = self.call("action",id=job["id"],action="retry")
        self.assertNotEqual(retry["id"],job["id"])
        self.assertNotIn("workbook", self.core.job(retry["id"])["context"])

    def test_exact_model_input_must_match_the_authorized_attachment(self):
        name = self.core.upload("input.txt",b"Original","owner")
        job = self.call("submit",**self.request,files=[name])
        with mock.patch.object(self.core.desk,"read",side_effect=[b"Original",b"Changed",b"Original"]):
            self.assertTrue(self.core.process_one())
        self.assertEqual(self.core.job(job["id"])["state"],"failed")
        self.assertFalse(self.studio.requests)
        self.assertFalse(document_operations.has_receipt(self.core,job["id"]))

    def test_off_on_does_not_revive_a_queued_auto_save(self):
        draft = key()
        self.call("access",op="auto",enabled=True,draft=draft)
        job = self.call("submit",mode="docx",prompt="Write one note",draft=draft)
        for flag in (False,True):
            self.call("access",op="auto",enabled=flag,topic=job["topic"])
        self.studio.steps.append("# A note")
        self.assertTrue(self.core.process_one())
        self.assertEqual(self.core.job(job["id"])["state"],"review")
        self.assertFalse(self.core.desk.listing())

    def test_revocation_during_save_wins_over_an_earlier_allow_chat(self):
        draft = key()
        self.call("access",op="auto",enabled=True,draft=draft)
        job = self.call("submit",mode="docx",prompt="Write one note",draft=draft,saveCopy=False)
        self.studio.steps.append("# Review")
        self.assertTrue(self.core.process_one())
        self.call("access",op="auto",enabled=False,topic=job["topic"])
        perform = self.core.desk.perform
        def revoke(plan):
            self.call("access",op="auto",enabled=False,topic=job["topic"])
            return perform(plan)
        with mock.patch.object(self.core.desk,"perform",side_effect=revoke):
            self.call("action",id=job["id"],action="approve",allowChat=True)
        self.assertFalse(self.call("access",op="status",topic=job["topic"])["auto"])
