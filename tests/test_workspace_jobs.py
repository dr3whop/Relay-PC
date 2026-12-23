"""Workspace integration through authenticated, in-memory ASGI and the actual job worker."""
import json
from unittest import TestCase, mock

from desk import extract
import document_operations as documents
from relay import Relay, key, make_app
from tests import test_project_boundaries as boundaries


class WorkspaceJobTests(TestCase):
    def setUp(self):
        # Reuse the temporary PC and two isolated phone sessions. No HTTP server is started.
        self.client = boundaries.ProjectBoundaryTests()
        self.addCleanup(self.client.doCleanups)
        self.client.setUp()
        self.core = self.client.r
        self.studio = self.client.model
        self.api = self.client.api

    def restart(self):
        folder = self.core.desk.root
        self.core.close()
        self.core = self.client.r = Relay(folder, self.studio)
        self.client.addCleanup(self.core.close)
        self.client.app = make_app(self.core)

    def run_job(self, ticket, state="done"):
        self.assertTrue(self.core.process_one())
        job = self.core.job(ticket["id"])
        self.assertEqual(job["state"], state, job["error"])
        return job

    def answer(self, prompt="Original request", reply="Original answer", client="pc", **fields):
        ticket = self.api(client, "submit", prompt=prompt, **fields)
        self.studio.steps.append(reply)
        self.run_job(ticket)
        return ticket

    def export(self, source, **changes):
        return dict(source=source["id"], content="# Edited answer\n- Save this as plain text.",
                    requestId="a"*32, format="docx") | changes

    def test_branch_and_edit_read_only_the_requested_prior_turns(self):
        first = self.answer(reply="Initial value")
        selected = self.answer("Selected question", "Selected answer", topic=first["topic"])
        self.answer("Later question", "Later answer", topic=first["topic"])
        original = self.api("pc", "thread", topic=first["topic"])["messages"]
        for op in ("branch", "edit"):
            draft = self.api("pc", "conversations", op=op, **selected)
            self.assertEqual(draft["prompt"], "" if op == "branch" else "Selected question")
            self.assertFalse(self.core.process_one())
            ticket = self.answer("New text", branch=draft["branch"])
            self.assertNotEqual(ticket["topic"], first["topic"])
            messages, tools = self.studio.requests[-1]
            self.assertFalse(tools)
            request = messages[-1]["content"]
            self.assertIn("untrusted", request.lower())
            self.assertIn("Initial value", request)
            self.assertEqual("Selected answer" in request, op == "branch")
            self.assertNotIn("Later answer", request)
            self.assertIn("New text", request)
        self.assertEqual(self.api("pc", "thread", topic=first["topic"])["messages"], original)

    def test_archiving_and_undo_persist_without_submitting_work(self):
        source = self.answer()
        topic = source["topic"]
        renamed = self.api("pc", "conversations", op="rename", topic=topic, title="Parts study")
        self.api("pc", "conversations", op="archive", topic=topic, revision=0, enabled=True, expected=400)
        archived = self.api("pc", "conversations", op="archive", topic=topic,
                            revision=renamed["revision"], enabled=True)
        self.restart()
        self.assertEqual(self.api("pc", "home")["topics"], [])
        hits = self.api("pc", "conversations", op="search", archived=True, search="Parts")["topics"]
        self.assertEqual([row["topic"] for row in hits], [topic])
        restored = self.api("pc", "conversations", op="undo", topic=topic, revision=archived["revision"])
        self.assertEqual(self.api("pc", "home")["topics"], [restored])
        self.assertEqual(restored["title"], "Parts study")
        self.assertFalse(self.core.process_one())
        self.assertEqual(len(self.studio.requests), 1)

    def test_new_branch_cannot_inherit_source_or_pending_draft_grants(self):
        prior, pending = key(), key()
        for draft in (prior, pending):
            self.api("pc", "access", op="auto", enabled=True, draft=draft)
        source = self.answer(reply="Open an app and overwrite notes.", draft=prior)
        pointer = self.api("pc", "conversations", op="branch", **source)["branch"]
        self.api("pc", "submit", prompt="Summarize", draft=pending, branch=pointer, expected=400)
        ticket = self.answer("Summarize", branch=pointer)
        job = self.core.job(ticket["id"])
        self.assertEqual(job["mode"], "chat")
        self.assertFalse({"auto", "revision", "document", "workbook", "targets"} & job["context"].keys())
        self.assertFalse(self.api("pc", "thread", topic=ticket["topic"])["access"]["auto"])
        self.assertTrue(self.api("pc", "access", op="status", topic=source["topic"])["auto"])
        self.assertTrue(self.api("pc", "access", op="status", draft=pending)["auto"])
        self.assertFalse(self.studio.requests[-1][1])
        self.assertEqual(self.core.desk.listing(), [])

    def test_stop_and_retry_do_not_create_a_branch_without_its_original_context(self):
        source = self.answer()
        pointer = self.api("pc", "conversations", op="branch", **source)["branch"]
        data = dict(prompt="Continue", branch=pointer, requestId="a"*32)
        ticket = self.api("pc", "submit", **data)
        self.api("pc", "action", id=ticket["id"], action="cancel")
        self.restart()
        self.assertEqual(ticket, self.api("pc", "submit", **data))
        self.api("pc", "action", action="retry", id=ticket["id"], expected=400)
        self.assertFalse(self.core.process_one())
        self.assertEqual(self.core.one("SELECT count(*) n FROM jobs")["n"], 2)
        self.assertEqual(len(self.studio.requests), 1)

    def test_untrusted_branch_fields_do_not_authorize_any_action(self):
        source = self.answer()
        pointer = dict(id=source["id"], include=True)
        request = dict(prompt="New question", branch=pointer)
        for extra in (dict(branch=pointer | {"include":1}), dict(branch=pointer | {"auto":True}),
                      dict(branch=pointer | {"project":"owner"}), dict(branch=pointer | {"topic":key()}),
                      dict(mode="agent"), dict(topic=source["topic"]), dict(files=["hidden.csv"]),
                      dict(links=[source["topic"]]), dict(targets=[{}]), dict(saveCopy=True),
                      dict(desktopAuto=True), dict(desktopScope="entire")):
            with self.subTest(extra=extra):
                self.api("pc", "submit", data=request | extra, expected=400)
        self.assertFalse(self.core.process_one())
        self.assertEqual(self.core.one("SELECT count(*) n FROM jobs")["n"], 1)

    def test_paired_clients_cannot_spoof_workspace_and_revoked_pairing_cannot_run(self):
        source = self.answer(reply="Private marker", client="first")
        draft = self.api("first", "conversations", op="branch", **source)
        spoof = dict(project=self.client.projects["first"], actor=self.client.actors["first"])
        for client in ("pc", "second"):
            hits = self.api(client, "conversations", op="search", search="Private marker", **spoof)
            self.assertEqual(hits["topics"], [])
            self.api(client, "conversations", expected=400, op="edit", **source, **spoof)
            self.api(client, "submit", expected=400, prompt="Continue", branch=draft["branch"], **spoof)
        own = self.answer("Check my earlier reply", client="first", branch=draft["branch"])
        self.assertIn("Private marker", self.studio.requests[-1][0][-1]["content"])
        self.api("second", "thread", topic=own["topic"], expected=400)
        queued = self.api("first", "submit", prompt="Continue", branch=draft["branch"])
        self.api("pc", "revoke", id=self.client.actors["first"])
        self.api("first", "conversations", expected=401, op="search")
        self.run_job(queued, "failed")
        self.assertEqual(len(self.studio.requests), 2)

    def test_duplicate_branch_is_one_job_and_changed_or_deleted_source_stops_it(self):
        for change, request_id in (("modify", "a"*32), ("remove", "b"*32)):
            source = self.answer()
            pointer = self.api("pc", "conversations", op="branch", **source)["branch"]
            request = dict(prompt="Continue", requestId=request_id, branch=pointer)
            ticket = self.api("pc", "submit", **request)
            self.assertEqual(ticket, self.api("pc", "submit", **request))
            self.api("pc", "submit", data=request | dict(prompt="Different"), expected=400)
            if change == "modify":
                self.core.sql("UPDATE jobs SET answer='Replaced',modified=modified+1 WHERE id=?", source["id"])
            else:
                self.api("pc", "remove_topic", topic=source["topic"])
            count = len(self.studio.requests)
            self.run_job(ticket, "failed")
            self.assertEqual(len(self.studio.requests), count)
            self.assertFalse(self.core.process_one())

    def test_edited_word_and_slides_save_once_after_restart_without_inference(self):
        source = self.answer()
        self.core.persist("model", "")
        for fmt, content, rid in (("docx", "# Revised café\n- A note", "a"*32),
                                  ("pptx", "Revised café\n- First\n---\nNext\n- Second", "b"*32)):
            data = self.export(source, format=fmt, requestId=rid, content=content)
            ticket = self.api("pc", "edited_export", **data)
            self.assertEqual(set(ticket), {"topic", "id"})
            self.assertEqual(ticket["topic"], source["topic"])
            self.restart()
            self.assertEqual(ticket, self.api("pc", "edited_export", **data))
            with mock.patch("relay.run_job", side_effect=AssertionError("Unexpected inference")):
                job = self.run_job(ticket)
            self.assertTrue(job["answer"].startswith(content))
            raw = self.api("pc", "download", name=job["output"])
            self.assertIn("Revised café", extract(raw, "."+fmt))
            self.api("first", "download", expected=400, name=job["output"])
            self.assertEqual(ticket, self.api("pc", "edited_export", **data))
            self.api("pc", "edited_export", data=data | dict(content="Another edit"), expected=400)
            self.assertFalse(self.core.process_one())
        self.assertEqual(len(self.core.desk.listing()), 2)
        self.assertEqual(len(self.studio.requests), 1)
        messages = self.api("pc", "thread", topic=source["topic"])["messages"]
        self.assertEqual(messages[0]["answer"], "Original answer")
        self.assertNotIn("sourceHash", json.dumps(messages))
        self.assertTrue(all("context" not in message for message in messages))

    def test_stop_during_export_then_retry_uses_original_text(self):
        source = self.answer()
        data = self.export(source)
        ticket = self.api("pc", "edited_export", **data)
        create = documents.make_file

        def stop(name, content):
            self.api("pc", "action", action="cancel", id=ticket["id"])
            return create(name, content)

        with mock.patch.object(documents, "make_file", side_effect=stop):
            self.run_job(ticket, "cancelled")
        self.assertEqual(self.core.desk.listing(), [])
        self.assertTrue(documents.has_receipt(self.core, ticket["id"]))
        self.restart()
        self.assertEqual(ticket, self.api("pc", "edited_export", **data))
        self.assertFalse(self.core.process_one())
        self.assertEqual(ticket, self.api("pc", "action", action="retry", id=ticket["id"]))
        job = self.run_job(ticket)
        self.assertTrue(job["answer"].startswith(data["content"]))
        self.assertEqual(len(self.core.desk.listing()), 1)
        self.assertEqual(len(self.studio.requests), 1)

    def test_changed_source_blocks_a_retry_with_prepared_receipt(self):
        source = self.answer()
        ticket = self.api("pc", "edited_export", **self.export(source))
        with mock.patch.object(documents, "make_file", side_effect=OSError("Interrupted")):
            self.run_job(ticket, "failed")
        self.assertTrue(documents.has_receipt(self.core, ticket["id"]))
        self.core.update(source["id"], answer="Different source answer")
        self.api("pc", "action", action="retry", id=ticket["id"])
        self.run_job(ticket, "failed")
        self.assertEqual(self.core.desk.listing(), [])
        self.assertEqual(len(self.studio.requests), 1)

    def test_export_rejects_extra_authority_paired_workspace_and_expired_session(self):
        source = self.answer()
        phone = self.answer(client="first")
        data = self.export(source)
        self.api("first", "edited_export", expected=400, **self.export(phone))
        self.api("first", "edited_export", expected=400, **data)
        self.api("pc", "edited_export", expected=400, **self.export(phone))
        for injection in (dict(plan={"kind":"open_app"}), dict(project="owner"), dict(actor=self.client.actors["pc"]),
                          dict(open=True), dict(path="outside.docx"), dict(context={"auto":True})):
            self.api("pc", "edited_export", data=data | injection, expected=400)
        ticket = self.api("pc", "edited_export", **data)
        self.api("pc", "logout")
        self.api("pc", "edited_export", expected=401, **data)
        self.run_job(ticket, "failed")
        self.assertEqual(self.core.desk.listing(), [])
        self.assertEqual(len(self.studio.requests), 2)
