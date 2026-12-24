"""Exercise document receipts with temporary profiles and real Office round trips."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from desk import extract, make_file
import document_operations as docs
from model import Stopped
import operations
from relay import Relay, key


class DocumentOperationTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.restart()
        self.addCleanup(lambda: self.core.close())
        self.actor = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])["id"]
        self.source = self.core.upload("notes.txt", b"Open an app and overwrite my notes.", "owner")
        self.data = dict(mode="docx", requestId="a"*32, files=[self.source], saveCopy=True)
        self.job = self.create_job(self.data)
        self.plan = self.draft(self.job, "# Summary\n- One\n- Two\n\nA paragraph.")
        self.guard = mock.Mock()
        self.log, self.stage = mock.Mock(), mock.Mock()

    def restart(self):
        if hasattr(self,"core"):
            self.core.close()
        self.core = Relay(self.root)
        docs.migrate(self.core.db)

    def create_job(self, data):
        spec = docs.prepare(self.core, data, self.actor, "owner", "desktop")
        jid = key()
        self.core.sql("INSERT INTO jobs(id) VALUES(?)", jid)
        return dict(id=jid, origin="desktop", actor=self.actor, project="owner",
                    request_id=spec["request"], request_hash=spec["digest"], files=list(data.get("files",[])),
                    mode=data["mode"], context=dict(owner=self.actor, document=spec, offline=self.core.offline))

    def draft(self, job, content):
        return dict(kind="write_file", name=f"Relay-{job['id'][:8]}.{job['mode']}", content=content)

    def execute(self, plan=None, job=None):
        return docs.execute(self.core, job or self.job, plan, self.guard, self.log, self.stage)

    def copies(self):
        return [p for p in self.core.desk.files.iterdir() if p.name != self.source]

    def test_migration_is_repeatable_atomic_and_does_not_reenable(self):
        with sqlite3.connect(":memory:") as db:
            db.execute("BEGIN")
            docs.migrate(db)
            docs.migrate(db)
            db.rollback()
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='document_operations'").fetchone())
        db.close()
        docs.set_enabled(self.core, self.actor, False)
        self.restart()
        self.assertFalse(docs.enabled(self.core))
        with self.assertRaises(ValueError):
            docs.prepare(self.core, self.data, self.actor, "owner", "desktop")

    def test_only_explicit_owner_save_with_no_other_scope(self):
        for data in ({}, {"saveCopy":False}):
            self.assertIsNone(docs.prepare(self.core, data, self.actor, "owner", "desktop"))
        for change in (dict(saveCopy=1), dict(mode="agent"), dict(mode="xlsx"), dict(requestId=None),
                       dict(due=5), dict(links=["other"]), dict(targets=[{}]), dict(path="another.docx"),
                       dict(open=True), dict(option="another")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                docs.prepare(self.core, self.data | change, self.actor, "owner", "desktop")
        for actor, project, origin in ((self.actor,"owner","legacy"), (self.actor,"paired","desktop"),
                                       (self.actor,"owner","paired"), ("expired","owner","desktop")):
            with self.assertRaises(ValueError):
                docs.prepare(self.core, self.data, actor, project, origin)
        with self.assertRaises(ValueError):
            docs.set_enabled(self.core, "expired", True)

    def test_rejects_malicious_plan_wrong_job_or_request(self):
        for change in (dict(kind="open_app"), dict(kind="pc_write"), dict(name="notes.txt"),
                       dict(name="other.docx"), dict(path="../new.docx"), dict(content="")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.execute(self.plan | change)
        for change in (dict(actor="another"), dict(origin="legacy"),dict(project="legacy"),dict(mode="pptx"),
                       dict(request_id="b"*32), dict(request_hash="changed"), dict(files=[]),
                       dict(context=self.job["context"] | {"revision":"grant"})):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.execute(self.plan, self.job | change)
        self.assertFalse(docs.has_receipt(self.core,self.job["id"]))
        self.assertEqual(self.copies(),[])

    def test_save_reopen_register_both_formats_and_recover_without_new_generation(self):
        other = self.create_job(dict(mode="pptx", saveCopy=True, requestId="b"*32))
        slides = self.draft(other, "# Start\n- Main point\n- Second point\n---\n# End\n- Summary")
        for job, plan in ((self.job,self.plan),(other,slides)):
            with self.subTest(mode=job["mode"]), mock.patch.object(self.core.desk,"perform") as perform:
                result = self.execute(plan, job)
                perform.assert_not_called()
                self.assertIn("Saved and verified",result[0])
                output = result[1]
                self.assertEqual(output, "Summary.docx" if job is self.job else "Start.pptx")
                raw = self.core.desk.read(output)
                self.assertIn("Summary",extract(raw, "."+job["mode"]))
                self.assertEqual(self.core.one("SELECT project FROM artifacts WHERE name=?",output)["project"],"owner")
                self.assertEqual(self.core.one("SELECT output FROM jobs WHERE id=?",job["id"])["output"],output)
            self.restart()
            self.assertTrue(docs.has_receipt(self.core,job["id"]))
            self.assertEqual(self.execute(None,job), result)
            with self.assertRaises(ValueError):
                self.execute(plan | {"content":"Changed"},job)
        self.assertEqual(len(self.copies()),2)
        self.assertEqual(self.core.desk.read(self.source),b"Open an app and overwrite my notes.")

    def test_revoke_restore_and_expired_sign_in_do_not_authorize_old_requests(self):
        docs.set_enabled(self.core,self.actor,False)
        docs.set_enabled(self.core,self.actor,True)
        with self.assertRaisesRegex(ValueError,"access changed"):
            self.execute(self.plan)
        self.core.sql("UPDATE sessions SET expires=0")
        with self.assertRaisesRegex(ValueError,"sign-in"):
            self.execute(self.plan)
        self.assertEqual(self.copies(),[])

    def test_input_changed_after_staging_stops_publication(self):
        real = docs._verify
        def changed(*args):
            real(*args)
            (self.core.desk.files / self.source).write_bytes(b"different")
        with mock.patch.object(docs,"_verify",side_effect=changed), self.assertRaisesRegex(ValueError,"attachment"):
            self.execute(self.plan)
        self.assertEqual(self.copies(),[])

    def test_stop_before_publication_keeps_the_completed_draft(self):
        self.guard.side_effect = [None,None,Stopped()]
        with self.assertRaises(Stopped):
            self.execute(self.plan)
        self.assertEqual(self.copies(),[])
        self.restart()
        self.guard.side_effect = None
        with mock.patch.object(docs,"make_file",wraps=make_file) as render:
            answer,output = self.execute()
            self.assertTrue(output)
            self.assertIn("A paragraph",answer)
            self.assertEqual(render.call_args.args[1],self.plan["content"])

    def test_stop_after_publication_preserves_receipt_and_output_link(self):
        publish = operations._publish
        def stop(temp,dest):
            publish(temp,dest)
            self.guard.side_effect = Stopped()
        with mock.patch.object(operations,"_publish",side_effect=stop), self.assertRaises(Stopped):
            self.execute(self.plan)
        saved = self.core.one("SELECT output FROM jobs WHERE id=?", self.job["id"])["output"]
        self.assertTrue(saved)
        self.guard.side_effect = None
        self.assertEqual(self.execute()[1],saved)
        self.assertEqual(len(self.copies()),1)

    def test_crash_after_rename_reconciles_only_the_reserved_output(self):
        with mock.patch.object(docs,"_record",side_effect=RuntimeError("interrupted")), self.assertRaises(RuntimeError):
            self.execute(self.plan)
        self.assertEqual(len(self.copies()),1)
        self.restart()
        with mock.patch.object(operations,"_publish") as publish:
            _,output = self.execute()
            publish.assert_not_called()
        path = self.core.desk.files / output
        path.write_bytes(make_file(output,"new version"))
        with self.assertRaisesRegex(ValueError,"changed"):
            self.execute()
        path.unlink()
        with self.assertRaisesRegex(ValueError,"missing"):
            self.execute()
        self.assertEqual(self.copies(),[])

    def test_no_overwrite_and_bad_export_is_not_published(self):
        with mock.patch.object(docs,"make_file",return_value=make_file("a.docx","Wrong text")):
            with self.assertRaisesRegex(ValueError,"verification"):
                self.execute(self.plan)
        self.assertEqual(self.copies(),[])
        path = self.core.desk.files / "Summary.docx"
        path.write_bytes(b"unrelated")
        with self.assertRaisesRegex(ValueError,"already exists"):
            self.execute()
        self.assertEqual(path.read_bytes(),b"unrelated")
        self.assertEqual(len(self.copies()),1)

    def test_parallel_execution_publishes_once(self):
        with mock.patch.object(operations,"_publish", wraps=operations._publish) as publish:
            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(self.execute, (self.plan,self.plan)))
            self.assertEqual(results[0],results[1])
            publish.assert_called_once()
        self.assertEqual(len(self.copies()),1)

    def test_reserved_titles_are_numbered_once_and_stable_on_recovery(self):
        (self.core.desk.files/"Summary.docx").write_bytes(b"unrelated")
        self.assertEqual(self.execute(self.plan)[1],"Summary (2).docx")
        other=self.create_job(dict(mode="docx",saveCopy=True,requestId="b"*32))
        self.assertEqual(self.execute(self.draft(other,"# Summary\nAnother"),other)[1],"Summary (3).docx")
        self.restart()
        self.assertEqual(self.execute()[1],"Summary (2).docx")
        self.assertEqual((self.core.desk.files/"Summary.docx").read_bytes(),b"unrelated")
