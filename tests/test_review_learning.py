"""Only independently checked local repairs may supply predefined reminders."""
import json
from unittest import TestCase, mock

import learning
import project_spaces
import role_registry
from tests import test_learning


class ReviewLearning(TestCase):
    def setUp(self):
        self.f = test_learning.LearningTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.core = self.f.core

    def job(self, mode="chat", **changes):
        c, session, project, version = self.f.scope
        actor = dict(session, _space=project, _version=version)
        jid = c.submit(dict(prompt="Give exactly two bullets about a private marker.", mode=mode), actor)["id"]
        meta = c.job(jid)["context"]
        meta["reviewScope"] = learning.review_scope(*self.f.scope)
        meta.update(changes)
        c.update(jid, state="running", context=json.dumps(meta))
        return c.job(jid)

    def finish(self, job, kinds=("bullets",), **changes):
        self.core.update(job["id"], **dict({"state":"done", "answer":"- Private fact\n- Second fact"}, **changes))
        learning.review_completed(self.core, job, kinds)

    def test_fixed_codes_only_multiple_kinds_expiry_and_chat_removal(self):
        job = self.job()
        self.assertEqual(learning.review_hints(self.core, job, ("bullets",)), ())
        self.finish(job, ("words", "bullets", "words"))
        self.finish(job, ("json",))
        row, = self.core.many("SELECT * FROM learning_outcomes")
        self.assertEqual(row["check_id"], "review.bullets+words")
        self.assertNotIn("private", str(row).lower())
        self.assertEqual((row["source_tag"], row["digest"]), ("", ""))
        self.assertFalse(self.core.many("SELECT * FROM learning_rules"))
        self.assertEqual(self.f.call()["reviewSkills"], ["bullets", "words"])
        new = self.job("agent")
        self.assertEqual(learning.review_hints(self.core, new, ("json", "words")), ("words",))
        self.core.sql("DELETE FROM jobs WHERE id=?", job["id"])
        self.assertEqual(learning.review_hints(self.core, new, ("words",)), ())
        self.finish(new)
        self.assertEqual(self.f.call()["reviewSkills"], ["bullets"])
        self.core.sql("UPDATE learning_outcomes SET expires=0")
        self.assertEqual(self.f.call()["reviewSkills"], [])
        self.assertFalse(self.core.many("SELECT * FROM learning_outcomes"))

    def test_configuration_profile_project_and_session_isolation(self):
        self.core.persist("agent_model", "specialist")
        self.finish(self.job())
        agent = self.job("agent")
        self.assertEqual(learning.review_hints(self.core, agent, ("bullets",)), ())
        self.finish(agent, ())
        job = self.job()
        self.core.offline = True
        try:
            self.assertEqual(learning.review_hints(self.core, job, ("bullets",)), ())
            self.assertEqual(self.f.call()["reviewSkills"], [])
        finally:
            self.core.offline = False
        project_spaces.dispatch(self.core, self.f.pc, dict(op="create", name="Lab", version=0))
        self.assertEqual(self.f.call()["reviewSkills"], [])
        project_spaces.dispatch(self.core, self.f.pc, dict(op="select", project="owner", version=1))
        self.assertEqual(learning.review_hints(self.core, job, ("bullets",)), ())
        self.finish(job)
        job = self.job()
        self.assertEqual(learning.review_hints(self.core, job, ("bullets",)), ("bullets",))
        self.core.persist("model", "other")
        role_registry.current(self.core)
        self.assertEqual(self.f.call()["reviewSkills"], [])
        self.assertEqual(learning.review_hints(self.core, job, ("bullets",)), ())
        self.finish(job)
        job = self.job()
        self.core.sql("DELETE FROM sessions")
        self.finish(job)
        self.assertEqual(len(self.core.many("SELECT job FROM learning_outcomes")), 1)

    def test_pause_reset_memory_off_and_revision_changes_suppress_pending_learning(self):
        self.finish(self.job())
        job = self.job()
        self.assertEqual(self.f.call("pause")["reviewSkills"], ["bullets"])
        self.assertIsNone(learning.review_scope(*self.f.scope))
        self.assertEqual(learning.review_hints(self.core, job, ("bullets",)), ())
        self.f.call("resume")
        self.finish(job, ("json",))
        job = self.job()
        for rev, enabled in enumerate((False, True)):
            project_spaces.dispatch(self.core, self.f.pc, dict(op="memory", version=0,
                                    memoryRevision=rev, enabled=enabled))
            if not enabled:
                self.assertEqual(self.f.call()["reviewSkills"], [])
                self.assertIsNone(learning.review_scope(*self.f.scope))
        self.finish(job, ("json",))
        self.assertEqual(self.f.call()["reviewSkills"], ["bullets"])
        job = self.job()
        self.assertEqual(self.f.call("reset")["reviewSkills"], [])
        self.finish(job)
        self.assertFalse(self.core.many("SELECT * FROM learning_outcomes"))

    def test_exclusions_stale_sources_and_invalid_kinds_cannot_teach(self):
        for patch in (dict(temporary=True), dict(revision=1), dict(branch={"source":"other"}),
                      dict(assistantProfile={"kind":"tutor"}), dict(recurrence={"id":"example"}),
                      dict(memoryOff=True), dict(reviewScope=None), dict(links=["other"]),
                      dict(targets=["other"]), dict(printLogSha256="abc")):
            self.finish(self.job(**patch))
        for patch in (dict(origin="paired"), dict(state="failed"), dict(state="cancelled"),
                      dict(plan="{}"), dict(files='["file"]'), dict(prompt="Steered"),
                      dict(topic="other"), dict(output="copy")):
            self.finish(self.job(), **patch)
        for codes in ((), ("words","not-a-lesson"), ("private",), ("Save a file",), "json", None):
            self.finish(self.job(), codes)
        self.assertRaises(ValueError, self.f.call, "status", reviewSkills=["words"])
        self.assertFalse(self.core.many("SELECT * FROM learning_outcomes"))

    def test_optional_learning_failure_cannot_mutate_answer_or_replay(self):
        job = self.job()
        with mock.patch.object(learning, "_state", side_effect=RuntimeError("private")):
            self.assertIsNone(learning.review_scope(*self.f.scope))
            self.assertEqual(learning.review_hints(self.core, job, ("words",)), ())
            self.finish(job)
        self.assertEqual(self.core.job(job["id"])["state"], "done")
        self.assertFalse(self.core.many("SELECT * FROM learning_outcomes"))
        self.assertFalse(self.f.studio.requests)
        self.assertTrue(self.f.call()["unavailable"])

    def test_restart_keeps_known_codes_and_a_failed_write_rolls_back_only_the_lesson(self):
        first = self.job()
        self.finish(first)
        self.f.restart()
        self.core = self.f.core
        second = self.job()
        self.assertEqual(learning.review_hints(self.core, second, ("bullets",)), ("bullets",))
        self.core.sql("""CREATE TRIGGER reject_lesson BEFORE INSERT ON learning_outcomes
                         BEGIN SELECT RAISE(ABORT, 'private marker'); END""")
        self.finish(second, ("words",))
        self.assertFalse(self.core.db.in_transaction)
        self.assertEqual(self.core.job(second["id"])["state"], "done")
        status = self.f.call()
        self.assertTrue(status["unavailable"])
        self.assertEqual(status["reviewSkills"], ["bullets"])
        self.assertNotIn("private marker", str(status))
        self.assertEqual(self.f.call("reset")["reviewSkills"], [])
        self.assertEqual(self.core.job(first["id"])["state"], "done")


class ReviewProgress(TestCase):
    """Run real queue, scope and reminder logic with synthetic, local completions."""
    def setUp(self):
        self.f = test_learning.LearningTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.core = self.f.core
        self.f.studio.models = lambda: ["fixture"]

    def run_task(self, prompt, *steps, **options):
        c, session, project, version = self.f.scope
        actor = dict(session, _space=project, _version=version)
        receipt = c.dispatch("submit", dict(prompt=prompt, **options), "desktop", actor)
        self.f.studio.steps = list(steps)
        self.assertTrue(c.process_one())
        row = c.job(receipt["id"])
        self.assertEqual(row["state"], "done", row["error"])
        self.assertEqual(self.f.studio.steps, [])
        return row

    def progress(self):
        return self.f.call()["reviewProgress"]

    def test_memory_count_per_review_matches_approvals_and_stays_read_only(self):
        def count():
            return self.core.home(True,self.f.pc)["improvementCount"]
        self.assertEqual(count(),0)
        for _ in range(3):
            self.run_task("What is 7 * 3?", "22")
        self.assertEqual(count(),1)
        for _ in range(2):
            self.run_task("Give two bullets about Mars.", "one", "- Red\n- Rocky")
        self.assertEqual(count(),2)
        self.assertEqual(self.f.call()["improvementCount"],2)
        self.assertEqual(self.f.call("pause")["improvementCount"],0)
        self.assertEqual(count(),0)
        current = self.f.call("resume")
        self.assertEqual(current["improvementCount"],2)
        result = self.f.call("approve_code",id=current["codeChanges"][0]["id"])
        self.assertEqual(result["improvementCount"],1)
        self.assertEqual(count(),1)
        self.core.sql("UPDATE approved_changes SET first_job=NULL")
        before = self.core.db.total_changes
        for _ in range(2):
            self.assertEqual(count(),2)
        self.assertEqual(before,self.core.db.total_changes)
        self.assertEqual(self.f.call("reset")["improvementCount"],0)
        self.assertEqual(count(),0)

    def test_memory_count_excludes_other_projects_paired_clients_and_inactive_models(self):
        def count():
            return self.core.home(True,self.f.pc)["improvementCount"]
        for _ in range(2):
            self.run_task("What is 7 * 3?", "22")
        self.assertEqual(count(),1)
        self.assertEqual(self.core.home(False,{"id":"other"})["improvementCount"],0)
        self.assertEqual(self.core.home(True,None)["improvementCount"],0)
        project_spaces.dispatch(self.core,self.f.pc,dict(op="create", name="Lab", version=0))
        self.assertEqual(count(),0)
        project_spaces.dispatch(self.core,self.f.pc,dict(op="select", project="owner", version=1))
        self.assertEqual(count(),1)
        self.core.persist("model","other")
        role_registry.current(self.core)
        self.assertEqual(count(),0)

    def test_recurrence_proposes_a_private_test_and_clean_attempts_retire_it(self):
        question = "Give two bullets about private drawings."
        for i in range(2):
            job = self.run_task(question, "private draft", "- One\n- Two")
            self.assertEqual(job["answer"], "- One\n- Two")
            item, = self.progress()
            self.assertEqual((item["corrected"], item["reminded"]), (i+1, i))
            self.assertEqual(bool(item["suggestion"]), bool(i))
        self.assertEqual((item["recentMisses"], item["recentChecked"]), (2, 2))
        self.assertEqual(set(item["suggestion"]), {"action", "change", "purpose", "example", "expected"})
        self.assertEqual(item["kind"], "bullets")
        self.assertNotIn("private", str([item, self.core.many("SELECT * FROM review_attempts")]).lower())
        self.assertNotIn("fixture", str(item))
        self.assertEqual(len(self.f.studio.requests), 4)
        self.f.restart()
        self.core = self.f.core
        answer = self.run_task("How can you improve yourself?", autoRoute=True)["answer"]
        for field in ("action", "change", "purpose"):
            self.assertIn(item["suggestion"][field], answer)
        self.assertIn("2 of 2", answer)
        self.assertEqual(self.progress(), [item])
        self.assertEqual(len(self.f.studio.requests), 4)
        for i in range(3):
            self.run_task("Give three bullets about plants.", "- A\n- B\n- C")
            item, = self.progress()
            self.assertEqual(bool(item["suggestion"]), i < 2)
        self.assertEqual((item["firstPass"], item["corrected"], item["unresolved"]), (3, 2, 0))
        self.assertEqual((item["reminded"], item["passedWithReminder"]), (4, 3))
        report = self.run_task("What have you learned?", autoRoute=True)["answer"]
        self.assertIn("one item per line", report)
        self.assertIn("3 of 4", report)
        self.assertFalse(self.core.many("SELECT * FROM learning_rules"))

    def test_independent_checks_unresolved_and_unknown_do_not_create_lessons(self):
        question = "Give two bullets. Use exactly 3 words."
        self.run_task(question, "Just three words", "Still three words")
        self.run_task(question, "Now four words here", "Still wrong")
        self.run_task("What is 37 * 14?", "It could be 12 or 518.")
        items = {item["kind"]: item for item in self.progress()}
        self.assertEqual(items["bullets"]["unresolved"], 2)
        self.assertTrue(items["bullets"]["suggestion"])
        self.assertEqual(items["words"]["firstPass"], 1)
        self.assertEqual(items["words"]["unresolved"], 1)
        self.assertIsNone(items["words"]["suggestion"])
        self.assertEqual(items["arithmetic"]["unknown"], 1)
        self.assertEqual(items["arithmetic"]["recentChecked"], 0)
        self.assertFalse(self.f.call()["reviewSkills"])
        self.run_task("What is 3 + 4?", "7", mode="agent")
        self.assertEqual(len(self.progress()), 4)
        self.run_task("Name a planet.", "Earth")
        self.run_task("Return only JSON.", ("calculate", {"expression":"1+2"}), "3", mode="agent")
        self.assertEqual(len(self.progress()), 4)
        with self.assertRaises(ValueError):
            self.f.call("status", reviewProgress=[dict(kind="json", firstPass=4)])

    def test_controls_recheck_scope_clear_history_and_drop_support_on_delete(self):
        first = self.run_task("What is 7 * 3?", "22")
        self.run_task("What is 4 + 3?", "5")
        self.assertTrue(self.progress()[0]["suggestion"])
        self.core.sql("DELETE FROM jobs WHERE id=?", first["id"])
        item, = self.progress()
        self.assertIsNone(item["suggestion"])
        self.assertFalse(self.f.call()["reviewSkills"])
        self.f.call("pause")
        self.assertIn("paused", learning.improvement_reply(*self.f.scope))
        self.run_task("What is 4 + 3?", "7")
        self.assertEqual(self.progress(), [item])
        self.f.call("resume")
        def invalidate():
            self.f.call("pause")
            self.f.call("resume")
            return "7"
        self.run_task("What is 2 + 2?", invalidate)
        self.assertEqual(self.progress(), [item])
        project_spaces.dispatch(self.core, self.f.pc, dict(op="memory", version=0,
                                memoryRevision=0, enabled=False))
        self.assertEqual(self.progress(), [])
        self.run_task("What is 3 + 2?", "9")
        self.assertIn("memory is off", learning.improvement_reply(*self.f.scope).lower())
        project_spaces.dispatch(self.core, self.f.pc, dict(op="memory", version=0,
                                memoryRevision=1, enabled=True))
        self.assertEqual(self.progress(), [item])
        project_spaces.dispatch(self.core, self.f.pc, dict(op="create", name="Lab", version=0))
        self.assertEqual(self.progress(), [])
        project_spaces.dispatch(self.core, self.f.pc, dict(op="select", project="owner", version=1))
        self.core.persist("model", "other")
        role_registry.current(self.core)
        self.assertEqual(self.progress(), [])
        self.f.call("reset")
        self.assertFalse(self.core.many("SELECT * FROM review_attempts"))

    def test_attempt_storage_is_bounded_and_failure_never_replays_a_job(self):
        with mock.patch.object(learning, "MAX_CASES", 3):
            self.run_task("What is 3 + 1?", "4")
            for _ in range(3):
                self.run_task("Use two bullets. Use exactly three words.", "- Small birds\n- Fly")
        self.assertEqual(len(self.core.many("SELECT * FROM review_attempts")), 6)
        self.assertEqual({entry["kind"] for entry in self.progress()}, {"bullets", "words"})
        self.core.sql("UPDATE review_attempts SET created=0")
        self.assertEqual(self.progress(), [])
        self.assertFalse(self.core.many("SELECT * FROM review_attempts"))
        self.core.sql("""CREATE TRIGGER reject_attempt BEFORE INSERT ON review_attempts
                         BEGIN SELECT RAISE(ABORT, 'private data'); END""")
        job = self.run_task("What is 3 * 3?", "7")
        self.assertEqual(job["answer"], "9")
        self.assertEqual(len(self.f.studio.requests), 5)
        self.assertTrue(self.f.call()["unavailable"])
        self.assertFalse(self.core.db.in_transaction)
        self.assertNotIn("private data", str(self.f.call()))
