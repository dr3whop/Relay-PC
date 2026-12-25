"""Exercise document receipts with temporary profiles and real Office round trips."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from docx import Document

from desk import extract, make_file
import document_operations as docs
from model import Stopped
import operations
from paper_export import format_comparison_brief
from relay import Relay, key


class DocumentSynthesisTests(TestCase):
    def setUp(self):
        self.entries = [
            {"title": "Library study", "text": "Cost is $10. Capacity is 24 units.\n"
             "Access is approved. Remote access: enabled.\nAudit: Check quarterly."},
            {"name": "Upload.txt", "text": "Cost is $15. Capacity is 24.0 units.\n"
             "Access is not approved. Remote access: disabled.\nTesting: Pilot in June."},
            {"title": "Appendix", "text": "Cost is $15 per hour.\n"
             "Capacity is 40 units in July.\nTraining: One session."},
        ]

    def test_aligns_themes_conflicts_and_unique_evidence(self):
        result = docs.synthesize_documents(self.entries, "What does the report say about capacity?")
        self.assertEqual(result["sources"], ["[Library study]", "[Upload.txt]", "[Appendix]"])
        self.assertEqual([item["topic"] for item in result["shared_themes"]],
                         ["Capacity", "Cost", "Access", "Remote access"])
        self.assertEqual([item["topic"] for item in result["unique_facts"]],
                         ["Audit", "Testing", "Training"])
        conflicts = [{item["text"] for item in group["evidence"]} for group in result["contradictions"]]
        self.assertCountEqual(conflicts, [
            {"Cost is $10.", "Cost is $15."},
            {"Access is approved.", "Access is not approved."},
            {"Remote access: enabled.", "Remote access: disabled."},
        ])
        original = {tag: entry["text"] for tag, entry in zip(result["sources"], self.entries)}
        for key in ("shared_themes", "contradictions", "unique_facts"):
            for group in result[key]:
                for item in group["evidence"]:
                    self.assertIn(item["text"], original[item["source"]])

    def test_compares_exact_values_with_matching_scope(self):
        entries = [
            {"title": "First", "text": "In 2024, visits increased. Cost is not $10. "
             "Minimum is 5 units or more. Sales were 20 units in July 2024."},
            {"title": "Second", "text": "In 2025, visits increased. Cost is not $15. "
             "Minimum is 10 units or more. Sales were 30 units in July 2024."},
        ]
        groups = docs.synthesize_documents(entries)["contradictions"]
        self.assertEqual([[item["text"] for item in group["evidence"]] for group in groups],
                         [["Sales were 20 units in July 2024.", "Sales were 30 units in July 2024."]])

    def test_requires_readable_text_in_two_to_six_entries(self):
        entry = self.entries[0]
        for entries in ([], [entry], [entry] * 7, [entry, None],
                        [entry, {"name": "Unreadable", "text": "  "}]):
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                docs.synthesize_documents(entries)
        with self.assertRaises(ValueError):
            docs.synthesize_documents(self.entries, focus_question=42)

    def test_distinguishes_colliding_titles_and_ignores_same_source_conflicts(self):
        entries = [
            {"title": "Notes", "text": "Cost is $10. Cost is $15. Cost is $15."},
            {"title": "Notes (2)", "text": "Schedule: July."},
            {"title": "notes", "text": "Location: Denver."},
        ]
        result = docs.synthesize_documents(entries)
        self.assertEqual(result["sources"], ["[Notes]", "[Notes (2)]", "[notes (3)]"])
        self.assertFalse(result["contradictions"])
        self.assertEqual(len(result["unique_facts"][0]["evidence"]), 2)

    def test_exports_side_by_side_in_both_formats(self):
        result = docs.synthesize_documents(self.entries, "Compare cost | capacity <today>")
        markdown = format_comparison_brief(result).decode("utf-8")
        self.assertIn("| Topic | Library study | Upload.txt | Appendix |", markdown)
        self.assertIn("| Cost | [Library study] Cost is $10. | [Upload.txt] Cost is $15. |", markdown)
        self.assertIn(r"cost \| capacity &lt;today&gt;", markdown)
        self.assertIn("## Potential contradictions", markdown)
        self.assertIn("| Audit | [Library study] Audit: Check quarterly. | — | — |", markdown)
        with self.assertRaises(ValueError):
            format_comparison_brief(result, "pdf")

        doc = Document(BytesIO(format_comparison_brief(result, "docx")))
        self.assertEqual([cell.text for cell in doc.tables[0].rows[0].cells],
                         ["Topic", "Library study", "Upload.txt", "Appendix"])
        row = next(row for row in doc.tables[0].rows if row.cells[0].text == "Cost")
        self.assertEqual([cell.text for cell in row.cells],
                         ["Cost", "[Library study] Cost is $10.", "[Upload.txt] Cost is $15.",
                          "[Appendix] Cost is $15 per hour."])

    def test_six_sources_fit_in_landscape(self):
        entries = [{"name": f"Notes {i}.txt", "text": "Access is approved."} for i in range(6)]
        result = docs.synthesize_documents(entries)
        doc = Document(BytesIO(format_comparison_brief(result, "docx")))
        self.assertGreater(doc.sections[0].page_width, doc.sections[0].page_height)
        self.assertEqual(len(doc.tables[0].columns), 7)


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
