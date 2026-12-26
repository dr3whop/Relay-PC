"""Temporary profiles and fixed method outcomes only. No Windows input or model calls."""
import json
import sqlite3
from contextlib import contextmanager, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock

import desktop_learning as practice
import desktop_navigation as navigation
import learning
import project_spaces
import role_registry
from relay import Relay
from tests.test_access import ScriptedStudio


class WorkspacePresetTests(TestCase):
    def setUp(self):
        local = self.enterContext(TemporaryDirectory())
        self.enterContext(mock.patch.dict("os.environ", LOCALAPPDATA=local))
        self.editor = SimpleNamespace(handle=1, pid=11, generation=111, app="edit.exe", name="Notes")
        self.browser = SimpleNamespace(handle=2, pid=22, generation=222, app="browser.exe", name="Web")
        self.hidden = SimpleNamespace(handle=3, pid=33, generation=333, app="hidden.exe", name="Hidden")
        self.editor_bounds = (-1950, -25, -900, 1020)
        self.browser_bounds = (100, 50, 1200, 750)
        self.windows = self.enterContext(mock.patch.object(
            navigation.windows, "desktop_windows", return_value=[self.editor, self.browser, self.hidden]))
        geometry = {1: self.editor_bounds, 2: self.browser_bounds}
        self.enterContext(mock.patch.object(
            navigation, "_window_bounds", side_effect=lambda target: geometry.get(target.handle)))
        self.work = self.enterContext(mock.patch.object(navigation, "_monitor_work_area"))
        self.place = self.enterContext(mock.patch.object(navigation, "_place_window", return_value=True))

    def test_save_and_restore_two_monitors_through_desktop_job(self):
        self.work.side_effect = [(-1920, 0, 0, 1000), (0, 0, 1920, 1040)]
        task = SimpleNamespace(approved=False)
        commit = mock.Mock(side_effect=lambda action: action())

        def run(prompt):
            return navigation.run_desktop(task, None, {"prompt": prompt}, mock.Mock(), mock.Mock(),
                                          mock.Mock(), mock.Mock(), commit, mock.Mock())

        self.assertIn("2 window(s)", run("save workspace preset Work Day"))
        self.assertIn("2 of 2", run("restore workspace preset work day"))
        self.place.assert_has_calls([
            mock.call(self.editor, (-1920, 0, -870, 1000)),
            mock.call(self.browser, self.browser_bounds),
        ], any_order=False)
        self.assertEqual(self.place.call_count, 2)
        self.assertEqual(commit.call_count, 3)

    def test_disconnected_monitor_and_reopened_window(self):
        navigation.save_workspace_preset("Travel")
        reopened = SimpleNamespace(handle=5, pid=55, generation=555, app=self.editor.app, name=self.editor.name)
        self.windows.return_value = [reopened]
        self.work.return_value = (0, 30, 1000, 740)

        self.assertIn("1 of 2", navigation.apply_workspace_preset("Travel"))
        self.place.assert_called_once_with(reopened, (0, 30, 1000, 740))

    def test_ambiguous_and_missing_windows_are_skipped(self):
        navigation.save_workspace_preset("Work")
        self.windows.return_value = [
            SimpleNamespace(handle=number, pid=44, generation=444, app=self.editor.app, name=self.editor.name)
            for number in (4, 5)
        ]
        with self.assertRaisesRegex(ValueError, "could not restore any matching windows"):
            navigation.apply_workspace_preset("Work")
        self.place.assert_not_called()
        with self.assertRaisesRegex(ValueError, "was found"):
            navigation.apply_workspace_preset("Missing")
        with self.assertRaisesRegex(ValueError, "preset name"):
            navigation.save_workspace_preset("../Outside")


class DesktopLearningTests(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict("os.environ", RELAY_OFFLINE="0"))
        for fn in ("model.HTTPConnection", "subprocess.run", "subprocess.Popen"):
            self.enterContext(mock.patch(fn, side_effect=AssertionError("Unexpected service or program")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.restart()
        self.addCleanup(lambda: self.core.close())
        self.core.persist("model", "private-model")
        self.pc = self.login()

    def restart(self):
        if hasattr(self, "core"):
            self.core.close()
        self.core = Relay(self.root, ScriptedStudio())
        self.assertTrue(self.core.one("SELECT 1 FROM sqlite_master WHERE name='desktop_methods'"))
        practice.migrate(self.core.db)

    def login(self):
        return self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])

    def submit(self, topic=None, remember=False, pc=None, prompt="private command"):
        owner = pc or self.pc
        data = dict(mode="desktop", desktopScope="entire", desktopAuto=True,
                    prompt=prompt, desktopRemember=remember)
        if topic:
            old = self.core.desktop.grants[owner["id"], topic]
            data.update(topic=topic, desktopAuto="continue", window=old.token)
        jid = self.core.submit(data, owner)["id"]
        task = self.core.desktop.tasks[jid]
        context = self.core.job(jid)["context"]
        scope = practice.prepare(self.core, owner, "owner", 0, jid)
        self.assertEqual(context.get("desktopLearning"), scope)
        return jid, task

    def start(self, topic=None, **kw):
        jid, task = self.submit(topic, **kw)
        self.core.update(jid, state="running")
        return jid, practice.begin(self.core, self.core.job(jid), task)

    def finish(self, jid, observation, **changes):
        c = self.core
        c.update(jid, **dict({"state":"done", "answer":"private result"}, **changes))
        if observation:
            observation.complete()
        return c.desktop.tasks.pop(jid)

    def learn(self, remember=False):
        topic, attempt = self.start(remember=remember)
        attempt.recovered("browser", "graphics")
        attempt.recovered("plan", "concise")
        self.finish(topic, attempt)
        return topic

    def status(self, topic, op="desktop_status", **fields):
        return self.core.dispatch("learning", dict(topic=topic, op=op, **fields), "desktop", self.pc)

    def records(self):
        return self.core.many("SELECT * FROM desktop_methods")

    def test_save_verified_sequence_list_after_restart_and_replay_with_new_value(self):
        app = SimpleNamespace(name="Notepad")
        with mock.patch("desktop_navigation.apps.catalog", return_value=[app]), \
                mock.patch("desktop_navigation.Navigator.open") as opening, \
                mock.patch("desktop_navigation.open_website", return_value="Verified website") as visit, \
                mock.patch("relay.emergency_stop", return_value=nullcontext()):
            topic, _ = self.submit(prompt="Open Notepad, then visit example.com in Edge")
            self.assertTrue(self.core.process_one())
            self.assertEqual(self.core.job(topic)["state"], "done", self.core.job(topic)["error"])
            save, _ = self.submit(topic, prompt='save macro Daily with {"site":"example.com"}')
            self.assertTrue(self.core.process_one())
            self.assertEqual(self.core.job(save)["answer"], "Saved desktop macro Daily.")
            self.assertNotIn("example.com", self.core.one("SELECT steps FROM desktop_macros")["steps"])

            self.restart()
            self.pc = self.login()
            listed, _ = self.submit(prompt="list macros")
            replay, _ = self.submit(prompt='run macro daily with {"site":"example.org"}')
            self.assertTrue(self.core.process_one())
            self.assertTrue(self.core.process_one())
            self.assertEqual(self.core.job(listed)["answer"], "Desktop macros: Daily")
            result = self.core.job(replay)
            self.assertEqual(result["state"], "done", result["error"])
            self.assertIn("Verified desktop sequence step 2 of 2", result["events"])
            self.assertEqual(opening.call_args_list, [mock.call(app), mock.call(app)])
            self.assertEqual([call.args[1] for call in visit.call_args_list],
                             ["Visit example.com in edge", "Visit example.org in edge"])

            @contextmanager
            def stop_on_first_step(stop):
                opening.side_effect = lambda _app: stop()
                yield

            visit.reset_mock()
            with mock.patch("relay.emergency_stop", side_effect=stop_on_first_step):
                stopped, _ = self.submit(prompt='run macro Daily with {"site":"example.org"}')
                self.assertTrue(self.core.process_one())
            self.assertEqual(self.core.job(stopped)["state"], "cancelled")
            visit.assert_not_called()

    def test_macro_save_rejects_unverified_source(self):
        with mock.patch("relay.emergency_stop", return_value=nullcontext()):
            topic, _ = self.submit(prompt="Open Notepad, then visit example.com")
            self.core.update(topic, state="done", answer="Unverified")
            save, _ = self.submit(topic, prompt="save macro Daily")
            self.assertTrue(self.core.process_one())
            self.assertIn("Complete a verified desktop sequence", self.core.job(save)["error"])
            self.assertFalse(self.core.many("SELECT name FROM desktop_macros"))

    def fact_job(self, prompt, **changes):
        return dict(dict(prompt=prompt, actor=self.pc["id"], project="owner", mode="chat",
                         origin="desktop", files=[], context={}), **changes)

    def test_saved_facts_survive_restart_and_can_be_replaced_and_forgotten(self):
        self.assertEqual(learning.remember_chat(self.core, self.fact_job(
            "Remember that my GPU is an RTX 4090.")), "I saved that fact for future chats.")
        self.restart()
        self.pc = self.login()
        query = self.fact_job("Which graphics card do I have?")
        self.assertEqual(learning.relevant_facts(self.core, query), ["my GPU is an RTX 4090"])
        learning.remember_chat(self.core, self.fact_job("My GPU is an RTX 5090."))
        self.assertEqual(learning.relevant_facts(self.core, query), ["My GPU is an RTX 5090"])
        self.assertEqual(learning.remember_chat(self.core, self.fact_job("Forget my GPU.")),
                         "I forgot that saved fact.")
        self.restart()
        self.pc = self.login()
        self.assertEqual(learning.relevant_facts(self.core, self.fact_job(query["prompt"])), [])

    def test_memory_respects_scope_controls_and_rejects_transient_or_sensitive_facts(self):
        for prompt, changes in (
            ("My GPU is a mobile RTX 4050.", {"context": {"temporary": True}}),
            ("My GPU is an RTX 4080.", {"origin": "paired"}),
            ("Remember that my password is private.", {}),
            ("I prefer detailed answers for this chat.", {}),
            ("What is my GPU?", {}),
        ):
            learning.remember_chat(self.core, self.fact_job(prompt, **changes))
        self.assertFalse(self.core.many("SELECT fact FROM remembered_facts"))
        learning.remember_chat(self.core, self.fact_job("My GPU is an RTX 4090."))
        self.assertEqual(learning.relevant_facts(self.core, self.fact_job("What is my GPU?", project="legacy")), [])
        learning.dispatch(self.core, self.pc, "owner", 0, {"op": "pause"})
        learning.remember_chat(self.core, self.fact_job("My GPU is an RTX 5090."))
        self.assertEqual(learning.relevant_facts(self.core, self.fact_job("What is my GPU?")), [])
        learning.dispatch(self.core, self.pc, "owner", 0, {"op": "resume"})
        self.assertEqual(learning.relevant_facts(self.core, self.fact_job("What is my GPU?")), ["My GPU is an RTX 4090"])
        learning.dispatch(self.core, self.pc, "owner", 0, {"op": "reset"})
        self.assertFalse(self.core.many("SELECT fact FROM remembered_facts"))

    def test_one_verified_fallback_reused_in_chat_only_and_contrary_result_replaces_it(self):
        topic = self.learn()
        self.assertEqual(self.status(topic), dict(enabled=True, methods=dict(browser="graphics", plan="concise")))
        other = self.learn()
        self.status(other, "desktop_clear")
        jid, attempt = self.start(other)
        self.assertEqual(attempt.preferred("browser", "print"), "print")
        self.assertEqual(attempt.preferred("plan", "regular"), "regular")
        self.finish(jid, attempt)
        jid, attempt = self.start(topic)
        self.assertEqual(attempt.preferred("browser", "print"), "graphics")
        self.assertEqual(attempt.preferred("plan", "regular"), "concise")
        self.assertEqual(attempt.preferred("editor", "print"), "print")
        attempt.recovered("browser", "print")
        attempt.recovered("plan", "regular")
        self.finish(jid, attempt)
        self.assertEqual(self.status(topic)["methods"], dict(browser="print", plan="regular"))
        self.assertEqual({row["job"] for row in self.records()}, {jid})

    def test_strict_fixed_codes_only_and_ambiguous_outcomes_are_forgotten(self):
        topic = self.learn()
        jid, attempt = self.start(topic)
        for pair in (("unknown", "print"), ("editor", "concise"), ("plan", "graphics"),
                     ("other", "arbitrary data"), (["plan"], "regular"), ("editor", {})):
            attempt.recovered(*pair)
        attempt.recovered("browser", "graphics")
        attempt.recovered("browser", "print")
        attempt.recovered("browser", "graphics")
        attempt.recovered("other", "print")
        grant = self.core.desktop.grants[self.pc["id"], topic]
        self.finish(jid, attempt)
        self.assertEqual(self.status(topic)["methods"], dict(plan="concise", other="print"))
        self.assertNotIn("private", str(self.records()))
        self.assertNotIn(grant.token, str(self.records()))
        with self.assertRaises(sqlite3.IntegrityError):
            self.core.sql("UPDATE desktop_methods SET method='custom'")
        self.assertNotIn("_desktopLearning", str(self.core.job(jid)))

    def test_no_learning_from_failed_cancelled_review_or_unverified_results(self):
        for change in (dict(state="failed"),dict(state="cancelled"),dict(state="review"),
                       dict(answer=" "),dict(output="file"),dict(plan="{}"),dict(error="uncertain")):
            with self.subTest(change=change):
                jid, attempt = self.start()
                attempt.recovered("plan", "concise")
                self.finish(jid, attempt, **change)
                self.assertFalse(self.records())
        jid, attempt = self.start()
        self.finish(jid, attempt)
        self.assertFalse(self.records())

    def test_expiry_source_deletion_logout_and_chat_deletion(self):
        topic = self.learn()
        self.core.sql("UPDATE desktop_methods SET expires=0")
        self.assertEqual(self.status(topic)["methods"], {})
        topic = self.learn()
        self.core.sql("DELETE FROM jobs WHERE id=?", topic)
        self.assertFalse(self.records())
        topic = self.learn()
        self.core.sql("DELETE FROM pc_topics WHERE topic=?", topic)
        self.assertFalse(self.records())
        self.learn()
        self.core.sql("DELETE FROM sessions WHERE id=?", self.pc["id"])
        self.assertFalse(self.records())

    def test_remembered_grant_keeps_chat_methods_across_clean_restart(self):
        topic = self.learn(remember=True)
        self.restart()
        jid, attempt = self.start(topic)
        self.assertEqual(attempt.preferred("browser", "print"), "graphics")
        self.finish(jid, attempt)
        practice.forget(self.core, self.pc["id"], topic)
        self.assertFalse(self.records())

    def test_pause_then_resume_and_model_change_invalidate_pending_outcome(self):
        topic = self.learn()
        jid, attempt = self.start(topic)
        attempt.recovered("browser", "print")
        learning.dispatch(self.core, self.pc, "owner", 0, {"op":"pause"})
        self.assertEqual(self.status(topic), dict(enabled=False, methods={}))
        learning.dispatch(self.core, self.pc, "owner", 0, {"op":"resume"})
        self.assertEqual(attempt.preferred("plan", "regular"), "regular")
        self.finish(jid, attempt)
        self.assertEqual(self.status(topic)["methods"]["browser"], "graphics")
        jid, attempt = self.start(topic)
        attempt.recovered("editor", "graphics")
        self.core.persist("model", "new")
        role_registry.current(self.core)
        self.assertEqual(attempt.preferred("plan", "regular"), "regular")
        self.finish(jid, attempt)
        self.assertEqual(self.status(topic)["methods"], {})
        self.assertFalse(any(r["job"] == jid for r in self.records()))

    def test_disable_memory_during_run_and_reenable_does_not_revive_job(self):
        topic = self.learn()
        jid, attempt = self.start(topic)
        attempt.recovered("other", "graphics")
        project_spaces.dispatch(self.core, self.pc, dict(op="memory", version=0, enabled=False, memoryRevision=0))
        self.assertFalse(self.status(topic)["enabled"])
        self.assertIsNone(self.start()[1])
        project_spaces.dispatch(self.core, self.pc, dict(op="memory", version=0, enabled=True, memoryRevision=1))
        self.finish(jid, attempt)
        self.assertEqual(self.status(topic)["methods"], {})
        jid, attempt = self.start(topic)
        self.assertEqual(attempt.preferred("browser", "print"), "print")
        self.finish(jid, attempt)

    def test_clear_and_project_reset_cannot_be_undone_by_queued_or_late_result(self):
        topic = self.learn()
        jid, task = self.submit(topic)
        self.assertEqual(self.status(topic, "desktop_clear"), dict(enabled=True, methods={}))
        self.core.update(jid, state="running")
        self.assertIsNone(practice.begin(self.core, self.core.job(jid), task))
        self.finish(jid, None)
        jid, attempt = self.start(topic)
        attempt.recovered("plan", "concise")
        self.status(topic, "desktop_clear")
        self.finish(jid, attempt)
        self.assertFalse(self.records())
        topic = self.learn()
        jid, attempt = self.start(topic)
        attempt.recovered("editor", "graphics")
        practice.reset(self.core, "space-x")
        self.assertTrue(self.records())
        learning.dispatch(self.core, self.pc, "owner", 0, {"op":"reset"})
        self.finish(jid, attempt)
        self.assertFalse(self.records())

    def test_session_and_project_scoping_and_revocation_block_late_work(self):
        topic = self.learn()
        other = self.login()
        data = dict(topic=topic, op="desktop_status")
        for session, project, version in ((other, "owner", 0), (self.pc,"owner",1), (self.pc,"space-1",0),
                                          ({"id":"missing"},"owner",0)):
            with self.assertRaises(ValueError):
                practice.dispatch(self.core, session, project, version, data)
        for op in ("desktop_status","desktop_clear","desktop_set"):
            with self.assertRaises(ValueError):
                self.status(topic, op, methods=dict(plan="concise"))
        jid, attempt = self.start(topic)
        attempt.recovered("editor", "graphics")
        self.core.desktop.revoke(self.pc["id"],topic)
        self.assertEqual(attempt.preferred("plan", "regular"), "regular")
        self.finish(jid, attempt)
        self.assertFalse(self.records())

    def test_replacing_grant_forgets_prior_method_and_keeps_new_job_eligible(self):
        topic = self.learn(remember=True)
        jid = self.core.submit(dict(mode="desktop", desktopScope="entire", desktopAuto=True,
                                    prompt="Fresh access", topic=topic), self.pc)["id"]
        self.assertFalse(self.records())
        self.core.update(jid, state="running")
        task = self.core.desktop.tasks[jid]
        attempt = practice.begin(self.core, self.core.job(jid), task)
        self.assertEqual(attempt.preferred("browser", "print"), "print")
        attempt.recovered("editor", "graphics")
        self.finish(jid, attempt)
        self.assertEqual(self.status(topic)["methods"], dict(editor="graphics"))

    def test_real_queue_path_learns_only_after_success_and_never_persists_observer(self):
        self.enterContext(mock.patch("relay.emergency_stop", return_value=nullcontext()))
        observed = []
        def run(task, studio, job, *callbacks):
            observer = job["_desktopLearning"]
            observed.append(observer.preferred("plan", "regular"))
            observer.recovered("plan", "concise" if len(observed)==1 else "regular")
            if len(observed)==2:
                raise ValueError("Blocked")
            return "Verified the test outcome."
        self.enterContext(mock.patch("desktop.Task.run", autospec=True, side_effect=run))
        topic, _ = self.submit()
        self.assertTrue(self.core.process_one())
        self.assertEqual(self.core.job(topic)["state"], "done")
        self.assertNotIn("_desktopLearning", json.dumps(self.core.job(topic)))
        jid, _ = self.submit(topic)
        self.assertTrue(self.core.process_one())
        self.assertEqual(self.core.job(jid)["state"], "failed")
        self.assertEqual(observed, ["regular", "concise"])
        self.assertEqual(self.status(topic)["methods"], dict(plan="concise"))
        self.core.dispatch("desktop_access", dict(topic=topic, op="revoke"), "desktop", self.pc)
        self.assertFalse(self.records())

    def test_live_single_window_temporary_offline_and_non_desktop_cannot_participate(self):
        jid, task = self.submit()
        self.core.update(jid, state="running")
        for attr, value in (("live",True), ("guide",True), ("automatic",False),
                            ("approved",True), ("expires",0)):
            with mock.patch.object(task, attr, value):
                self.assertIsNone(practice.prepare(self.core, self.pc, "owner", 0, jid))
                self.assertIsNone(practice.begin(self.core, self.core.job(jid), task))
        with mock.patch.object(task.choice, "entire", False):
            self.assertIsNone(practice.prepare(self.core, self.pc, "owner", 0, jid))
        with mock.patch.object(self.core,"offline",True):
            self.assertIsNone(practice.begin(self.core, self.core.job(jid), task))
            with self.assertRaises(ValueError):
                self.status(jid)
        context = self.core.job(jid)["context"]
        for changed in (dict(temporary=True), dict(offline=True), dict(memoryOff=True), dict(desktopLive=True),
                        dict(owner="wrong"), dict(roleMap={}), dict(links=["secret"])):
            self.core.update(jid, context=json.dumps(context | changed))
            self.assertIsNone(practice.begin(self.core,self.core.job(jid),task))
        self.core.update(jid, context=json.dumps(context), origin="paired")
        self.assertIsNone(practice.begin(self.core, self.core.job(jid), task))

    def test_bounded_per_owner_and_optional_storage_failure_keeps_result(self):
        with mock.patch.object(practice, "_LIMIT", 3):
            self.learn()
            topic = self.learn()
            self.assertEqual(len(self.records()), 3)
            self.assertEqual(len(self.status(topic)["methods"]), 2)
        jid, attempt = self.start(topic)
        self.core.sql("DROP TABLE desktop_methods")
        self.assertEqual(attempt.preferred("plan", "regular"), "regular")
        attempt.recovered("browser", "print")
        self.finish(jid, attempt)
        self.assertIn("owner", self.core.practice_errors)
        self.assertEqual(self.core.job(jid)["state"], "done")
