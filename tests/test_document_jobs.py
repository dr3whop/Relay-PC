"""Exercise the authenticated HTTP dispatcher, worker and real local exporters."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from desk import extract
from relay import Relay, key
from test_access import ScriptedStudio
import document_operations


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
