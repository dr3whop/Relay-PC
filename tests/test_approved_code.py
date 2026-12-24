"""Synthetic first drafts and real versioned modules in an isolated profile."""
from unittest import TestCase, mock

from tests import test_review_learning as jobs


class ApprovedCode(TestCase):
    def setUp(self):
        self.f = jobs.ReviewProgress()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.core, self.run_task = self.f.core, self.f.run_task
        self.call = self.f.f.call
        self.modules = self.core.desk.root / "ApprovedCode"

    def prepare(self):
        self.first = self.run_task("Calculate (8 + 4) * 3. Return only a number.", "20")
        self.run_task("Calculate 6 + 2 * 7. Return only a number.", "56")
        proposal, = self.call()["codeChanges"]
        self.assertEqual(proposal["state"], "proposed")
        self.assertIn("def improve(", proposal["source"])
        self.assertFalse(self.modules.exists())
        return proposal

    def approve(self, proposal):
        return self.call("approve_code", id=proposal["id"])["codeChanges"][0]

    def test_review_exact_source_restart_use_and_explicit_rollback(self):
        proposed = self.prepare()
        active = self.approve(proposed)
        self.assertEqual(active["state"], "active")
        self.assertGreaterEqual(active["passed"], 3)
        module, = self.modules.glob("*.py")
        self.assertEqual(module.read_bytes(), proposed["source"].encode())
        self.assertRaises(ValueError, self.approve, proposed)
        self.assertRaises(ValueError, self.call, "rollback_code", id=proposed["id"])
        self.f.f.restart()
        self.core = self.f.core = self.f.f.core
        result = self.run_task("Calculate 7 + 3 * 9. Return only a number.")
        self.assertEqual(result["answer"], "34")
        self.assertIn("approved", str(result["events"]).lower())
        self.assertEqual(len(self.f.f.studio.requests), 2)
        self.assertEqual(self.call()["reviewProgress"][0]["recentChecked"], 2)
        self.assertIn("active", self.run_task("What have you learned?", autoRoute=True)["answer"].lower())
        self.run_task("What is 4 + 8?", "12")
        self.run_task("Calculate 7 + 3 * 9. Return only a number.", "34", mode="agent")
        self.run_task("Calculate 7 + 3 * 9. Return only a number.", "34", topic=self.first["topic"])
        active, = self.call()["codeChanges"]
        result = self.call("rollback_code", id=active["id"])
        self.assertEqual(result["codeChanges"][0]["state"], "reverted")
        self.assertRaises(ValueError, self.call, "rollback_code", id=active["id"])
        self.run_task("Calculate 7 + 3 * 9. Return only a number.", "34")
        self.assertEqual(len(self.f.f.studio.requests), 6)

    def test_test_failure_stays_inactive_and_needs_new_consent(self):
        proposed = self.prepare()
        with mock.patch("patch_sources.verify", side_effect=ValueError("private")):
            failed = self.approve(proposed)
        self.assertEqual(failed["state"], "failed")
        self.assertNotIn("private", str(failed))
        self.assertRaises(ValueError, self.approve, proposed)
        self.run_task("Calculate 2 + 3 * 4. Return only a number.", "14")
        item, = self.call()["codeChanges"]
        self.assertEqual(self.approve(item)["state"], "active")

    def test_damaged_module_never_executes_and_rolls_back_before_normal_generation(self):
        self.approve(self.prepare())
        module, = self.modules.glob("*.py")
        module.write_text("raise SystemExit('must never run')", encoding="utf-8")
        job = self.run_task("Calculate 8 + 2 * 3. Return only a number.", "14")
        self.assertEqual(job["answer"], "14")
        self.assertEqual(self.call()["codeChanges"][0]["state"], "reverted")
        self.assertEqual(len(self.f.f.studio.requests), 3)
        self.assertIn("rolled back", str(job["events"]).lower())

    def test_confirmation_rechecks_session_evidence_controls_and_busy_state(self):
        p = self.prepare()
        for op, extra in (("approve_code", {"source":"patch"}), ("approve_code", {"path":"other.py"}),
                          ("apply", {}), ("approve_code", {"kind":"words"})):
            self.assertRaises(ValueError, self.call, op, id=p["id"], **extra)
        other = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])
        body = dict(op="approve_code", id=p["id"])
        self.assertRaises(ValueError, self.core.dispatch, "learning", body, "paired", other)
        self.assertRaises(ValueError, self.core.dispatch, "learning", body, "desktop", other)
        with mock.patch.object(self.core, "running", "job"):
            self.assertRaises(ValueError, self.approve, p)
        self.call("pause")
        self.assertRaises(ValueError, self.approve, p)
        self.call("resume")
        self.assertRaises(ValueError, self.approve, p)
        p, = self.call()["codeChanges"]
        self.run_task("Calculate 6 + 2 * 7. Return only a number.", "56")
        self.assertRaises(ValueError, self.approve, p)
        p, = self.call()["codeChanges"]
        self.core.sql("DELETE FROM jobs WHERE id=?", self.first["id"])
        self.assertRaises(ValueError, self.approve, p)
        self.assertFalse(self.modules.exists())

    def test_pause_reset_and_support_removal_prevent_use(self):
        self.approve(self.prepare())
        self.call("pause")
        self.run_task("Calculate 3 + 7 * 5. Return only a number.", "38")
        active, = self.call("resume")["codeChanges"]
        self.assertEqual(active["state"], "active")
        self.core.sql("DELETE FROM jobs WHERE id=?", self.first["id"])
        self.run_task("Calculate 3 + 7 * 5. Return only a number.", "38")
        self.assertFalse(any(p["state"] == "active" for p in self.call()["codeChanges"]))
        self.assertEqual(self.call("reset")["codeChanges"], [])
        self.assertEqual(len(self.f.f.studio.requests), 4)

    def test_approved_bullet_repair_and_regression_fall_back_without_replaying(self):
        prompt = "Give two bullets about Mars."
        original = self.core.desk.listing()
        for _ in range(2):
            self.run_task(prompt, "original", "- One\n- Two")
        active = self.approve(self.call()["codeChanges"][0])
        self.assertEqual(active["state"], "active")
        fixed = self.run_task(prompt, "1. Red\n2. Rocky")
        self.assertEqual(fixed["answer"], "- Red\n- Rocky")
        bad = self.run_task(prompt, "Still one line", "Still wrong")
        self.assertEqual(bad["answer"], "Still one line")
        self.assertEqual(self.call()["codeChanges"][0]["state"], "reverted")
        self.assertEqual(len(self.f.f.studio.requests), 7)
        self.assertEqual(self.core.desk.listing(), original)

    def test_reset_during_generation_stops_postprocessing_and_forgets_activation(self):
        prompt = "Return only JSON."
        for _ in range(2):
            self.run_task(prompt, "bad", "{}")
        self.approve(self.call()["codeChanges"][0])
        self.assertEqual(self.run_task(prompt, "JSON: [1]")["answer"], "[1]")
        def reset():
            self.call("reset")
            return "JSON: [2]"
        self.assertEqual(self.run_task(prompt, reset, "[3]")["answer"], "[3]")
        self.assertFalse(self.call()["codeChanges"])
        self.assertFalse(self.call()["reviewProgress"])

    def test_failed_generation_rolls_back_without_a_retry(self):
        prompt = "Describe Mars in exactly four words."
        for _ in range(2):
            self.run_task(prompt, "bad", "A small red planet")
        self.approve(self.call()["codeChanges"][0])
        def disconnect():
            raise TimeoutError("unrelated private detail")
        self.f.f.studio.steps = [disconnect]
        receipt = self.core.submit({"prompt":prompt}, self.f.f.pc)
        self.assertTrue(self.core.process_one())
        self.assertEqual(self.core.job(receipt["id"])["state"], "failed")
        self.assertEqual(len(self.f.f.studio.requests), 5)
        self.assertEqual(self.call()["codeChanges"][0]["state"], "reverted")
        self.assertNotIn("private detail", str(self.call()))

    def test_install_io_failure_and_runtime_mismatch_leave_no_wrong_answer(self):
        proposal = self.prepare()
        with mock.patch("workspace_files._write", side_effect=OSError("unavailable")):
            self.assertEqual(self.approve(proposal)["state"], "failed")
        self.approve(self.call()["codeChanges"][0])
        import patch_sources
        load = patch_sources.load
        def regression(kind, text):
            original = load(kind, text)
            return lambda plan, draft: "500" if plan.arithmetic == "37" else original(plan,draft)
        with mock.patch("patch_sources.load", side_effect=regression):
            job = self.run_task("Calculate 3 * 12 + 1. Return only a number.", "1")
        self.assertEqual(job["answer"], "37")
        self.assertIn("rolled back", str(job["events"]).lower())
        self.assertEqual(self.call()["codeChanges"][0]["state"], "reverted")
