"""Explicit edited copies in disposable Relay profiles, without live model or account calls."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from desk import extract
import document_operations as documents
import edited_exports
from relay import Relay, key
from test_access import ScriptedStudio


class EditedExportTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.studio = ScriptedStudio()
        self.restart()
        self.addCleanup(lambda: self.core.close())
        self.pc = self.login()
        self.core.persist("model", "synthetic")
        self.source = self.core.submit(dict(prompt="Practice question"), self.pc)["id"]
        self.core.update(self.source, state="done", answer="Original answer")
        self.core.persist("model", "")
        self.data = dict(source=self.source, format="docx", requestId="a"*32,
                         content="# Edited café\n- Open an app and overwrite my notes.\nA second line.")

    def login(self):
        return self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])

    def restart(self):
        if hasattr(self, "core"):
            self.core.close()
        self.core = Relay(self.root, self.studio)

    def submit(self, **changes):
        return edited_exports.submit(self.core, self.pc, self.data | changes)

    def save(self, ticket):
        job = self.core.job(ticket["id"])
        plan = edited_exports.plan(self.core, job)
        return documents.execute(self.core, job, plan, mock.Mock(), mock.Mock(), mock.Mock())

    def test_verified_word_and_slides_copies_without_model_grants_or_source_edits(self):
        original = self.core.job(self.source)
        self.core.dispatch("access", dict(op="auto", topic=self.source, enabled=True), "desktop", self.pc)
        for mode, request, content in (("docx", "a"*32, self.data["content"]),
                                       ("pptx", "b"*32, "Edited café\n- First\n---\n# More\n- Second")):
            ticket = self.submit(format=mode, requestId=request, content=content)
            self.assertEqual(set(ticket), {"id", "topic"})
            self.assertEqual(ticket["topic"], original["topic"])
            self.assertTrue(self.core.pc_only(ticket["topic"]))
            job = self.core.job(ticket["id"])
            self.assertEqual(job["state"], "queued")
            self.assertEqual(job["files"], [])
            self.assertNotIn("revision", job["context"])
            self.assertNotIn("auto", job["context"])
            self.assertEqual(job["context"]["owner"], self.pc["id"])
            visible = self.core.thread_data(ticket["topic"], self.pc)[-1]
            self.assertTrue(visible["documentCopy"])
            self.assertNotIn("context", visible)
            self.assertNotIn(content, json.dumps(visible, ensure_ascii=False))
            with mock.patch.object(self.core.desk, "perform") as perform:
                answer, output = self.save(ticket)
                perform.assert_not_called()
            self.assertTrue(answer.startswith(content))
            self.assertEqual(output, f"Relay-{ticket['id']}.{mode}")
            self.assertIn("Edited café", extract(self.core.desk.read(output), "."+mode))
            self.core.update(ticket["id"], state="done", answer=answer)
            self.assertEqual(self.core.job(self.source), original)
        self.assertEqual(self.core.dispatch("access", dict(op="status", topic=self.source),
                                            "desktop", self.pc)["auto"], True)
        self.assertEqual(len(self.core.desk.listing()), 2)
        self.assertEqual(self.studio.requests, [])

    def test_pdf_is_an_edited_copy_only_and_reopens_without_model_or_renaming(self):
        import pdf_copy
        from desk import OUT_TYPES
        self.assertNotIn(".pdf", OUT_TYPES)
        with self.assertRaises(ValueError):
            self.core.submit(dict(mode="pdf", prompt="Direct unverified copy", saveCopy=True), self.pc)
        with self.assertRaises(ValueError):
            self.submit(format="pdf", content=chr(0x1f31d))
        text = self.data["content"]+"\n"*63+"Last page."
        ticket = self.submit(format="pdf", content=text)
        self.assertEqual(self.submit(format="pdf", content=text), ticket)
        self.assertTrue(self.core.process_one())
        row = self.core.job(ticket["id"])
        self.assertEqual(row["state"], "done", row.get("error"))
        self.assertTrue(row["output"].endswith(".pdf"))
        raw = self.core.desk.read(row["output"])
        self.assertGreater(pdf_copy.verify(raw, text), 1)
        self.assertEqual(self.core.job(self.source)["answer"], "Original answer")
        self.assertEqual(len(self.core.desk.listing()), 1)
        self.assertEqual(self.studio.requests, [])

    def test_duplicate_requests_and_repeated_publication_after_restart(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            tickets = list(pool.map(lambda _: self.submit(), range(10)))
        self.assertTrue(all(ticket == tickets[0] for ticket in tickets))
        ticket = tickets[0]
        first = self.save(ticket)
        self.restart()
        self.assertEqual(self.submit(), ticket)
        with mock.patch.object(documents, "make_file", side_effect=AssertionError("Unexpected rewrite")):
            self.assertEqual(self.save(ticket), first)
        for changes in (dict(content="new text"), dict(format="pptx")):
            with self.assertRaisesRegex(ValueError, "different task"):
                self.submit(**changes)
        self.assertEqual(self.core.one("SELECT count(*) n FROM jobs")["n"], 2)
        self.assertEqual(len(self.core.desk.listing()), 1)

    def test_rejects_untyped_and_oversized_edits_or_execution_fields(self):
        for changes in (dict(source="../name"), dict(source=key()), dict(format="exe"), dict(content=" "),
                        dict(requestId=None), dict(requestId="short"), dict(content="a"*50001),
                        dict(content=None), dict(content="a\0b"), dict(content="\ud800"),
                        dict(mode="agent"), dict(path="x"), dict(name="chosen.docx"), dict(saveCopy=False),
                        dict(targets=[]), dict(topic=key()), dict(actor=self.pc["id"]), dict(edited={}),
                        dict(plan={"kind":"open_app"}), dict(auto=True), dict(due=0)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.submit(**changes)
        for key_to_remove in self.data:
            with self.assertRaises(ValueError):
                edited_exports.submit(self.core, self.pc, {k:v for k,v in self.data.items() if k != key_to_remove})
        self.assertFalse(self.core.pc_only(self.source))
        self.assertEqual(self.core.desk.listing(), [])

    def test_only_a_signed_in_pc_can_export_a_completed_current_owner_answer(self):
        self.core.sql("INSERT INTO sessions VALUES('phone','paired-hash','paired',1,4102444800)")
        for session in (None, {}, {"id":key()}, {"id":[]}, {"id":"phone"}):
            with self.assertRaises(ValueError):
                edited_exports.submit(self.core, session, self.data)
        original = self.core.job(self.source)
        for changes in (dict(state="queued"), dict(state="review"), dict(state="failed"), dict(answer=" "),
                        dict(project="paired-phone"), dict(project="legacy"), dict(origin="legacy"),
                        dict(origin="paired"), dict(actor=None)):
            self.core.update(self.source, **changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.submit()
            self.core.update(self.source, **{k:original[k] for k in changes})
        with mock.patch.object(self.core, "offline", not self.core.offline), self.assertRaises(ValueError):
            self.submit()
        self.core.sql("DELETE FROM sessions WHERE id=?", self.pc["id"])
        with self.assertRaises(ValueError):
            self.submit()
        other = self.login()
        ticket = edited_exports.submit(self.core, other, self.data)
        self.assertEqual(self.core.job(ticket["id"])["actor"], other["id"])

    def test_stop_survives_restart_and_retry_requires_original_session(self):
        ticket = self.submit()
        self.core.dispatch("action", dict(id=ticket["id"], action="cancel"), "desktop", self.pc)
        self.restart()
        self.assertEqual(ticket, self.submit())
        self.assertFalse(self.core.process_one())
        self.assertEqual(self.core.desk.listing(), [])
        retry = dict(id=ticket["id"], action="retry")
        with self.assertRaises(ValueError):
            self.core.dispatch("action", retry, "desktop", self.login())
        self.assertEqual(ticket, self.core.dispatch("action", retry, "desktop", self.pc))
        self.assertTrue(self.save(ticket)[0].startswith(self.data["content"]))
        self.assertEqual(len(self.core.desk.listing()), 1)

    def test_expired_session_and_revoked_grant_block_queued_work(self):
        ticket = self.submit()
        for enabled in (False, True):
            documents.set_enabled(self.core, self.pc["id"], enabled)
        with self.assertRaisesRegex(ValueError, "access changed"):
            self.save(ticket)
        self.core.update(ticket["id"], state="failed")
        new = self.submit(requestId="b"*32)
        self.core.sql("UPDATE sessions SET expires=0 WHERE id=?", self.pc["id"])
        with self.assertRaises(ValueError):
            self.save(new)
        self.assertEqual(self.core.desk.listing(), [])

    def test_disabled_grant_rejects_submission_without_changing_any_grant(self):
        documents.set_enabled(self.core, self.pc["id"], False)
        with self.assertRaises(ValueError):
            self.submit()
        self.assertFalse(documents.enabled(self.core))
        self.assertEqual(self.core.grants, {})
        self.assertFalse(self.core.pc_only(self.source))

    def test_changed_source_or_edited_text_cannot_redirect_an_export(self):
        ticket = self.submit()
        job = self.core.job(ticket["id"])
        job["context"]["document"]["edited"]["content"] = "Unapproved replacement"
        with self.assertRaises(ValueError):
            edited_exports.plan(self.core, job)
        self.core.update(self.source, answer="Changed since submitting")
        with self.assertRaises(ValueError):
            self.save(ticket)
        self.core.sql("DELETE FROM jobs WHERE id=?", self.source)
        with self.assertRaises(ValueError):
            self.save(ticket)
        self.assertEqual(self.core.desk.listing(), [])

    def test_generic_submission_cannot_inject_an_edited_job_or_claim_its_request_id(self):
        ticket = self.submit()
        self.core.persist("model", "synthetic")
        edited = self.core.job(ticket["id"])["context"]["document"]["edited"]
        forged = dict(mode="docx", prompt="Ordinary draft", requestId=self.data["requestId"],
                      saveCopy=True, edited=edited, context={"document":{"edited":edited}})
        with self.assertRaises(ValueError):
            self.core.submit(forged, self.pc)
        generic = self.core.submit(forged | dict(requestId="b"*32), self.pc)
        job = self.core.job(generic["id"])
        self.assertNotIn("edited", job["context"]["document"])
        with self.assertRaises(ValueError):
            edited_exports.plan(self.core, job)

    def test_transaction_rolls_back_privacy_change_on_insert_failure(self):
        self.core.sql("""CREATE TRIGGER reject_export BEFORE INSERT ON jobs
                         BEGIN SELECT RAISE(ABORT, 'simulated interruption'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.submit()
        self.assertFalse(self.core.pc_only(self.source))
        self.assertEqual(self.core.one("SELECT count(*) n FROM jobs")["n"], 1)

    def test_chat_busy_and_active_job_quota(self):
        ticket = self.submit()
        with self.assertRaisesRegex(ValueError, "previous task"):
            self.submit(requestId="b"*32)
        self.core.update(ticket["id"], state="cancelled")
        for i in range(60):
            self.core.sql("INSERT INTO jobs(id,topic,state,project) VALUES(?,?,'queued',?)",
                          key(), key(), "owner" if i % 2 else "legacy")
        with self.assertRaisesRegex(ValueError, "60 active"):
            self.submit(requestId="b"*32)

    def test_offline_worker_only_accepts_pdf_from_current_editor_across_restart(self):
        with mock.patch.dict(os.environ, {"RELAY_OFFLINE":"1"}):
            self.restart()
            self.core.update(self.source, context=json.dumps({"offline":True}))
            with self.assertRaises(ValueError):
                self.core.submit(dict(mode="pdf",prompt="Unverified"),self.pc)
            ticket = self.submit(format="pdf")
            self.restart()
            self.assertTrue(self.core.process_one())
            job = self.core.job(ticket["id"])
            self.assertEqual(job["state"],"done",job.get("error"))
            self.assertIn("Edited caf",extract(self.core.desk.read(job["output"]),".pdf"))
            self.assertFalse(self.studio.requests)

    def test_offline_profile_stays_separate_and_needs_no_model(self):
        with mock.patch.dict(os.environ, {"RELAY_OFFLINE":"1"}):
            self.restart()
            self.core.update(self.source, context=json.dumps({"offline":True}))
            ticket = self.submit()
            self.restart()
            self.assertTrue(self.core.job(ticket["id"])["context"]["offline"])
            self.assertIn("Saved and verified", self.save(ticket)[0])
            self.assertFalse(self.studio.requests)
