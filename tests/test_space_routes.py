"""Authenticated PC project routes using only an in-process ASGI app and a temporary profile."""
from unittest import TestCase, mock

import project_spaces
from tests import test_project_boundaries as boundaries


class SpaceRouteTests(TestCase):
    def setUp(self):
        self.client = boundaries.ProjectBoundaryTests()
        self.addCleanup(self.client.doCleanups)
        self.client.setUp()
        self.core, self.model = self.client.r, self.client.model
        self.scope = None  # A first launch has no cached project or version.

    def call(self, route, *, client="pc", scope=..., expected=200, data=None, on_receive=None, **body):
        if scope is ...:
            scope = self.scope if client == "pc" else None
        app = self.client.app

        async def scoped(request, receive, send):
            if scope:
                project, version = scope
                headers = list(request["headers"])
                if project is not None:
                    headers.append((b"x-relay-project", project.encode()))
                if version is not None:
                    headers.append((b"x-relay-version", str(version).encode()))
                request = dict(request, headers=headers)
            await app(request, receive, send)

        with mock.patch.object(self.client, "app", scoped):
            status, result = self.client.runner.run(self.client.request(
                client, route, data if data is not None else body, on_receive))
        self.assertEqual(status, expected, (client, route, result))
        return result

    def switch(self, *, name=None, project=None):
        version = self.scope[1] if self.scope else 0
        fields = dict(op="create", name=name) if name else dict(op="select", project=project)
        state = self.call("spaces", version=version, **fields)
        if name:
            self.assertRegex(state["project"], r"^space-[a-f0-9]{24}$")
            self.assertIn(dict(id=state["project"], name=name), state["spaces"])
        else:
            self.assertEqual(state["project"], project)
        self.assertEqual(state["version"], version + 1)
        self.scope = (state["project"], state["version"])
        self.assertEqual(self.call("home")["workspace"], state)
        return state["project"]

    def finish(self, receipt, answer="Test reply"):
        self.model.steps = [answer]
        self.assertTrue(self.core.process_one())
        row = self.core.job(receipt["id"])
        self.assertEqual(row["state"], "done", row.get("error"))
        return str(self.model.requests[-1][0])

    def test_selection_is_versioned_even_after_switching_back_to_personal(self):
        first = self.call("home")
        self.assertEqual(first["workspace"], dict(
            project="owner", version=0, memory=True, memoryRevision=0,
            spaces=[dict(id="owner", name="Personal")]))
        project = self.switch(name="Lab")
        self.assertNotEqual(first["draftScope"], self.call("home")["draftScope"])
        self.call("spaces", op="select", project="owner", version=0, expected=400)
        for scope in (None, ("owner", 0), ("owner", 1), (project, 0), (project, None), (None, 1)):
            with self.subTest(scope=scope):
                self.call("submit", scope=scope, prompt="Stale draft", expected=400)
                self.call("memory", scope=scope, value="Stale note", expected=400)
                self.call("upload?name=stale.txt", scope=scope, data=b"stale", expected=400)
        self.switch(project="owner")
        self.call("submit", scope=None, prompt="Unscoped after return", expected=400)
        self.call("submit", scope=("owner", 0), prompt="Stale after return", expected=400)
        self.switch(project=project)
        self.call("submit", scope=(project, 1), prompt="Stale after return", expected=400)
        for key in ("items", "notes", "files"):
            self.assertEqual(self.call("home")[key], [])

    def test_project_change_during_request_does_not_redirect_upload(self):
        # Simulate another tab committing the switch while the body is in flight.
        actor = {"id": self.client.actors["pc"]}
        selected = {}

        def switch_on_receive():
            if not selected:
                selected.update(project_spaces.dispatch(
                    self.core, actor, dict(op="create", name="Other tab", version=0)))

        self.call("upload?name=race.txt", scope=("owner", 0), data=b"private",
                  on_receive=switch_on_receive, expected=400)
        self.scope = (selected["project"], selected["version"])
        self.assertEqual(self.call("home")["files"], [])
        self.switch(project="owner")
        self.assertEqual(self.call("home")["files"], [])

    def test_named_notes_revision_removal_and_memory_at_queue_and_execution(self):
        self.call("memory", value="Personal marker")
        original, = self.call("home")["notes"]
        self.switch(name="Workshop")
        self.assertEqual(self.call("home")["notes"], [])
        self.call("remove_note", id=original["id"], revision=original["revision"], expected=400)
        self.call("memory", value="Workshop marker")
        note, = self.call("home")["notes"]
        self.call("edit_note", id=note["id"], revision=note["revision"], value="Updated workshop marker")
        self.call("edit_note", id=note["id"], revision=note["revision"], value="Lost update", expected=400)
        self.call("remove_note", id=note["id"], revision=note["revision"], expected=400)
        updated, = self.call("home")["notes"]
        self.assertEqual(updated["revision"], note["revision"] + 1)
        self.assertEqual(updated["value"], "Updated workshop marker")
        queued = self.call("submit", prompt="Before disabling")
        self.call("spaces", op="memory", enabled=False, version=1, memoryRevision=0)
        self.assertEqual(self.call("home")["notes"], [updated])
        self.assertNotIn(updated["value"], self.finish(queued))
        queued = self.call("submit", prompt="While disabled")
        self.call("spaces", op="memory", enabled=True, version=1, memoryRevision=0, expected=400)
        self.call("spaces", op="memory", enabled=True, version=1, memoryRevision=1)
        self.assertNotIn(updated["value"], self.finish(queued))
        messages = self.finish(self.call("submit", prompt="After enabling"))
        self.assertIn(updated["value"], messages)
        self.assertNotIn(original["value"], messages)
        self.call("remove_note", id=updated["id"], revision=updated["revision"])
        self.assertEqual(self.call("home")["notes"], [])
        self.switch(project="owner")
        self.assertEqual(self.call("home")["notes"], [original])
        self.assertEqual(self.call("home")["workspace"]["memoryRevision"], 0)

    def test_same_labels_reach_only_current_project_in_download_and_model_inputs(self):
        originals = {}
        for name in ("Personal", "Workshop", "Garden"):
            if name != "Personal":
                self.switch(name=name)
            payload = (name + " attachment marker").encode()
            self.assertEqual(self.call("home")["files"], [])
            self.assertEqual(self.call("upload?name=readme.txt", data=payload)["name"], "readme.txt")
            originals[self.scope[0] if self.scope else "owner"] = payload
            self.assertEqual(self.call("download", name="readme.txt"), payload)
        for project, payload in originals.items():
            self.switch(project=project)
            self.assertEqual(self.call("download", name="readme.txt"), payload)
            self.call("download", name="readme.txt", scope=(project, self.scope[1]-1), expected=400)
            receipt = self.call("submit", prompt="Read this attachment", files=["readme.txt"])
            messages = self.finish(receipt)
            self.assertEqual(self.core.job(receipt["id"])["project"], project)
            self.assertIn(payload.decode(), messages)
            for other in set(originals.values()) - {payload}:
                self.assertNotIn(other.decode(), messages)

    def test_history_search_links_branches_and_request_ids_do_not_cross_projects(self):
        request = dict(prompt="Personal searchword", requestId="f"*32)
        original = self.call("submit", **request)
        self.finish(original, "Private result")
        project = self.switch(name="Design")
        self.call("submit", expected=400, **request)
        own = self.call("submit", prompt="Design searchword")
        self.finish(own, "Design result")
        self.assertEqual(self.core.job(own["id"])["project"], project)
        for visible, hidden in ((own, original), (original, own)):
            if visible == original:
                self.switch(project="owner")
            for listing in (self.call("home"),
                            self.call("conversations", op="search", search="searchword"),
                            self.call("link_candidates", search="searchword")):
                self.assertEqual([row["topic"] for row in listing["topics"]], [visible["topic"]])
            message, = self.call("thread", topic=visible["topic"])["messages"]
            self.assertEqual(message["id"], visible["id"])
            self.call("thread", topic=hidden["topic"], expected=400)
            self.call("progress", id=hidden["id"], expected=400)
            self.call("conversations", op="branch", id=hidden["id"], topic=hidden["topic"], expected=400)
            self.call("submit", prompt="Branch", branch=dict(id=hidden["id"], include=True), expected=400)
            self.call("submit", prompt="Link", links=[hidden["topic"]], expected=400)
            self.call("submit", prompt="Continue", topic=hidden["topic"], expected=400)
            self.call("remove_topic", topic=hidden["topic"], expected=400)
        self.assertEqual(self.call("submit", **request), original)

    def test_evidence_reopens_project_cells_and_never_falls_back_to_personal(self):
        from tests.test_evidence import CSV, SHARE
        self.call("upload?name=log.csv", data=CSV)
        self.switch(name="Workshop")
        changed=CSV.replace(b"306", b"272")
        self.call("upload?name=log.csv", data=changed)
        job=self.call("submit", prompt=SHARE, files=["log.csv"])
        self.assertTrue(self.core.process_one())
        result=self.core.job(job["id"])
        self.assertEqual(result["state"], "done", result["error"])
        self.assertIn("57.1%", result["answer"])
        proof=self.call("evidence_cells",id=job["id"],row=3)
        self.assertEqual(proof["cells"][-1],dict(cell="C3",value="272"))
        item,=self.call("home")["files"]
        self.call("remove_file",name=item["name"],id=item["id"])
        self.assertFalse(self.call("evidence_cells",id=job["id"],row=3)["current"])
        self.switch(project="owner")
        self.assertEqual(self.call("download",name="log.csv"),CSV)

    def test_paired_device_cannot_select_a_pc_project_or_obtain_its_private_state(self):
        self.switch(name="Workshop")
        self.call("memory", value="Secret project marker")
        self.call("upload?name=private.txt", data=b"Private contents")
        turn = self.call("submit", prompt="Workshop marker")
        self.finish(turn)
        home = self.call("home", client="first")
        self.assertFalse(home.get("workspace"))
        for key in ("notes", "files", "topics", "items"):
            self.assertEqual(home[key], [])
        self.call("spaces", client="first", op="get", expected=400)
        self.call("spaces", client="first", op="create", version=0, name="Other", expected=400)
        self.call("spaces", client="first", op="select", version=0, project=self.scope[0], expected=400)
        self.call("memory", client="first", scope=self.scope, value="Changed", expected=400)
        self.call("thread", client="first", scope=self.scope, topic=turn["topic"], expected=400)
        self.call("download", client="first", scope=self.scope, name="private.txt", expected=400)
        self.assertEqual(self.call("conversations", client="first", op="search", search="Workshop")["topics"], [])
        self.assertEqual([n["value"] for n in self.call("home")["notes"]], ["Secret project marker"])
