"""Run the new question through normal signed-in submission and the background path."""
from unittest import TestCase, mock

import learning
from tests import test_space_routes as routes
from tests.test_learning import NAME, RAW, PROMPT


class PracticeJobs(TestCase):
    def setUp(self):
        self.f = routes.SpaceRouteTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.c = self.f.core
        self.attachment()

    def attachment(self):
        self.assertEqual(self.f.call("upload?name="+NAME, data=RAW)["name"], NAME)

    def status(self, op="status", **data):
        return self.f.call("learning", op=op, **data)

    def send(self, **data):
        r = self.f.call("submit", prompt=PROMPT, files=[NAME], **data)
        self.f.finish(r, "Original response")
        return self.c.job(r["id"])

    def test_verified_scope_practice_yields_and_never_auto_promotes_or_rewrites(self):
        job = self.send()
        self.assertIn("learningProbe", job["context"])
        state = self.status()
        self.assertEqual(state["rule"]["state"], "pending")
        self.c.gpu.set_paused(True)
        learning.idle(self.c)
        self.assertIn("owner", self.c.practice_pending)
        self.c.gpu.set_paused(False)
        learning.idle(self.c)
        status = self.status()
        self.assertEqual(status["rule"]["state"], "tested")
        self.assertEqual((status["rule"]["passed"],status["rule"]["total"]), (11,11))
        self.assertEqual(self.c.job(job["id"]), job)
        self.assertEqual(job["answer"], "Original response")
        self.status("promote", expected=400)
        self.status("undo", id=state["rule"]["id"], expected=400)
        self.status("forget", id=state["rule"]["id"])
        self.assertFalse(self.status()["rule"])
        self.assertEqual(len(self.f.model.requests),1)

    def test_project_removal_and_memory_or_access_changes_prevent_learning(self):
        self.f.switch(name="Practice")
        self.attachment()
        self.status("pause")
        self.assertNotIn("learningProbe", self.send()["context"])
        self.status("resume")
        self.f.call("spaces", op="memory", version=1, memoryRevision=0, enabled=False)
        self.assertNotIn("learningProbe", self.send()["context"])
        self.f.call("spaces", op="memory", version=1, memoryRevision=1, enabled=True)
        self.send()
        learning.idle(self.c)
        self.assertEqual(self.status()["rule"]["state"], "tested")
        upload, = self.f.call("home")["files"]
        self.f.call("remove_file", id=upload["id"], name=upload["name"])
        self.assertFalse(self.c.many("SELECT * FROM learning_outcomes"))
        self.f.switch(project="owner")
        self.assertIsNone(self.status()["rule"])
        self.status(client="first", expected=400)

    def test_failure_does_not_retry_the_prompt_or_modify_the_done_job(self):
        with mock.patch.object(learning, "record", side_effect=RuntimeError("private detail")):
            job = self.send()
        self.assertEqual(job["answer"], "Original response")
        self.assertEqual(job["state"], "done")
        self.assertTrue(self.status()["unavailable"])
        self.assertNotIn("private detail", str(self.status()))
        self.assertFalse(self.status("reset")["unavailable"])
        self.assertEqual(len(self.f.model.requests), 1)

    def test_reset_or_memory_switch_mid_request_suppresses_collection(self):
        for action in ("reset", "pause"):
            receipt = self.f.call("submit", prompt=PROMPT, files=[NAME])
            self.status(action)
            self.f.finish(receipt)
            learning.idle(self.c)
            self.assertIsNone(self.status()["rule"])
        self.assertFalse(self.c.many("SELECT * FROM learning_outcomes"))
