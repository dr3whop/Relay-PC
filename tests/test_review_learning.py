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
