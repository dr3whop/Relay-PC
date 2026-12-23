"""Exercise the same calculation boundary in the authenticated queue."""
from unittest import TestCase, mock
from tests import test_project_boundaries as boundaries
from tests.test_text_ratios import TRAY, INCREASE


class RatioRoutesTests(TestCase):
    def setUp(self):
        c = boundaries.ProjectBoundaryTests()
        self.addCleanup(c.doCleanups)
        c.setUp()
        self.r, self.api, self.model = c.r, c.api, c.model

    def test_both_modes_compute_without_a_model_or_gpu(self):
        self.r.persist("model", "")
        self.r.gpu.set_paused(True)
        with mock.patch.object(self.r.gpu, "reserve", side_effect=AssertionError("Unexpected model work")):
            for mode, prompt, expected in (("chat", TRAY, "73.3%"), ("agent", INCREASE, "27.5%")):
                req = dict(mode=mode, prompt=prompt, requestId=("c" if mode=="chat" else "a") * 32)
                receipt = self.api("pc", "submit", **req)
                self.assertTrue(self.r.process_one())
                self.assertEqual(self.api("pc", "submit", **req), receipt)
                message, = self.api("pc", "thread", topic=receipt["topic"])["messages"]
                self.assertEqual(message["state"], "done")
                self.assertTrue(message["answer"].startswith(expected))
                self.assertEqual(message["model"], "")
                self.assertFalse(message.get("canReview"))
                self.assertIsNone(message["plan"])
                self.assertIn("your message", message["events"][0])
        self.assertFalse(self.model.requests)

    def test_links_attachments_and_additional_instructions_keep_their_context(self):
        ref = self.api("pc", "submit", prompt=TRAY)
        self.r.process_one()
        name = self.api("pc", "upload?name=extra.txt", data=b"test")["name"]
        for data in (dict(prompt=TRAY, links=[ref["topic"]]), dict(prompt=INCREASE, files=[name]),
                     dict(prompt=TRAY + " Now explain your result.")):
            row = self.api("pc", "submit", **data)
            self.assertNotIn("textRatio", self.r.job(row["id"])["context"])

    def test_revoked_paired_job_and_cancelled_pc_job_never_produce_an_answer(self):
        phone = self.api("first", "submit", prompt=TRAY)
        self.api("first", "logout")
        self.assertTrue(self.r.process_one())
        self.assertEqual(self.r.job(phone["id"])["state"], "failed")
        pc = self.api("pc", "submit", prompt=TRAY)
        self.api("pc", "action", id=pc["id"], action="cancel")
        self.assertFalse(self.r.process_one())
        for ref in (pc, phone):
            self.assertFalse(self.r.job(ref["id"])["answer"])
