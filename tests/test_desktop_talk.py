"""Talk to a running worker through loopback HTTP. No real voice, model or desktop."""
from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
import json
from threading import Event
from unittest import TestCase, mock

import desktop_talk
from desktop_sequences import bind_macro, macro_steps, macro_template, run_macro_steps
from relay import LOCAL, Stopped
from tests import test_live_desktop as fixtures
from tests.test_speech_service import _audio
from window_control import PreviewChanged


class CommandTests(TestCase):
    def test_polite_controls_only_match_whole_requests(self):
        for text in ("Can you stop?", "I want to cancel.", "Please cancel the task.",
                     "Hey Relay, could you please stop the research?", "Stop that, please."):
            self.assertEqual(desktop_talk._command(text),"stop",text)
        for text in ("Can you stop a car safely?", "I want to cancel my flight.",
                     "Don't cancel.", "Explain how to stop.", "Say 'Can you stop?'",
                     "What is the status of Mars exploration?", "How much longer is a Mars year?"):
            self.assertIsNone(desktop_talk._command(text),text)
        self.assertTrue(desktop_talk._activity("").strip(" ."))

    def test_form_macro_parameters_are_literal_and_required(self):
        steps = macro_steps('1. Open Notepad 2. Fill "Name" with "Sample text"')
        with self.assertRaisesRegex(ValueError, "placeholder for each form value"):
            macro_template(steps, {})
        _, name, parameters = desktop_talk.macro_command('save macro Daily form with {"name":"Sample text"}')
        self.assertEqual(name, "Daily form")
        template = macro_template(steps, parameters)
        with self.assertRaisesRegex(ValueError, "Missing macro parameter"):
            bind_macro(template, {})
        with self.assertRaisesRegex(ValueError, "unique parameter"):
            desktop_talk.macro_command('run macro Daily with {"name":"one","name":"two"}')
        _, _, bindings = desktop_talk.macro_command('run macro Daily form with {"name":"Alice, then open Edge"}')
        replay = bind_macro(template, bindings)
        self.assertEqual(replay[1], {"kind":"fill", "field":"Name", "value":"Alice, then open Edge"})

    def test_step_failure_or_emergency_stop_prevents_next_input(self):
        execute, guard, stage, log = (mock.Mock() for _ in range(4))
        execute.return_value = None
        with self.assertRaisesRegex(ValueError, "Verified 0 of 2 steps"):
            run_macro_steps(["app", "site"], execute, guard, stage, log)
        execute.assert_called_once_with("app")
        log.assert_not_called()

        execute.reset_mock(return_value=True)
        guard.side_effect = [None, Stopped()]
        with self.assertRaises(Stopped):
            run_macro_steps(["app", "site"], execute, guard, stage, log)
        execute.assert_called_once_with("app")
        log.assert_not_called()


class DesktopTalkTests(TestCase):
    pc = fixtures.LiveTests.pc
    denied = fixtures.LiveTests.denied
    dispatch = fixtures.LiveTests.dispatch
    submit = fixtures.LiveTests.submit
    thread = fixtures.LiveTests.thread
    entire = fixtures.LiveTests.entire

    def setUp(self):
        fixtures.LiveTests.setUp(self)
        self.audio = _audio()
        self.voice = self.enterContext(mock.patch("local_speech.synthesize", return_value=self.audio))
        self.enterContext(mock.patch("model.Studio.http", side_effect=AssertionError("No real model")))
        self.model = self.enterContext(mock.patch("relay.SPEECH_MODEL"))
        self.model.is_file.return_value = True

    @contextmanager
    def working(self, *, live=True, game_ready=True, **extra):
        """Run the normal queue, session checks and job cleanup around a simulated operator."""
        waiting, release = Event(), Event()
        def operate(task, studio, job, stage, log, cancelled, guard, commit, model_chosen, *args):
            self.task, self.commit = task, commit
            self.game = getattr(task, "game_control", None)
            if self.game and game_ready:
                self.game.update("Move 24", "A free corner.")
            self.guard = guard
            stage("Reading the selected window")
            waiting.set()
            if not release.wait(10):
                raise RuntimeError("Worker release timed out.")
            guard()
            return "Task complete."

        if not live:
            self.body = dict(mode="desktop", prompt="Add a note", window=self.window["id"])
        self.submit(**extra)
        self.assertNotIn("desktopTalk", self.pc("progress", id=self.jid))
        self.denied("desktop_talk", dict(id=self.jid, text="status"))
        with mock.patch("live_desktop.run" if live else "desktop.Task.run", autospec=True,
                        side_effect=operate), ThreadPoolExecutor(1) as pool:
            worker = pool.submit(self.r.process_one)
            try:
                self.assertTrue(waiting.wait(4), self.r.job(self.jid)["error"])
                yield
            except BaseException:
                if self.r.running == self.jid:
                    self.pc("action", id=self.jid, action="cancel")
                raise
            finally:
                release.set()
                self.assertTrue(worker.result(timeout=5))

    def talk(self, text):
        return self.pc("desktop_talk", id=self.jid, text=text)

    def project_post(self, route, data, token, *, version):
        headers = {"Content-Type":"application/json", "Origin":LOCAL, "X-Relay":"1",
                   "Host":LOCAL.split("://")[1], "Authorization":"Bearer "+token,
                   "X-Relay-Project":"owner", "X-Relay-Version":str(version)}
        conn = HTTPConnection("127.0.0.1", self.app.port, timeout=3)
        try:
            conn.request("POST", "/api/"+route, json.dumps(data), headers)
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def assert_available(self):
        self.assertTrue(self.pc("progress", id=self.jid)["desktopTalk"])
        self.assertTrue(self.thread()["messages"][-1]["desktopTalk"])

    def assert_paused(self, expected):
        for job in (self.pc("progress", id=self.jid), self.thread()["messages"][-1]):
            self.assertIs(job["desktopPaused"], expected)

    def test_live_act_answers_while_the_worker_owns_the_queue(self):
        with self.working(**self.entire()):
            self.assert_available()
            self.assertTrue(self.r.gpu.status()["busy"])
            before = self.r.job(self.jid)
            result = self.talk("What are you doing?")
            self.assertFalse(result["paused"] or result["stopped"])
            self.assertTrue(result["message"].strip())
            self.assertEqual(b64decode(result["audio"], validate=True), self.audio)
            self.assertEqual(self.voice.call_args.args[0], result["message"])
            self.assertNotIn("What are you doing?", result["message"])
            self.assertEqual(self.r.job(self.jid), before)
            self.assertFalse(self.sent)
        self.assertEqual(self.r.job(self.jid)["state"], "done")
        self.assertNotIn("desktopTalk", self.pc("progress", id=self.jid))
        self.assertNotIn("desktopPaused", self.pc("progress", id=self.jid))
        self.assertNotIn("desktopTalk", self.thread()["messages"][-1])
        self.denied("desktop_talk", dict(id=self.jid, text="resume"))
        self.voice.assert_called_once()

    def test_guide_can_answer_and_never_grants_input(self):
        with self.working(desktopGuide=True):
            self.assert_available()
            self.assertTrue(self.talk("why")["message"])
            with self.assertRaises(ValueError):
                self.commit(lambda: self.sent.append("unexpected"))
        self.assertFalse(self.sent or self.r.desktop.grants)

    def test_normal_desktop_and_review_use_the_same_channel_without_escalation(self):
        for automatic in (False, True):
            token = self.pc("desktop_windows")["windows"][0]["id"]
            with self.subTest(automatic=automatic), self.working(live=False, desktopAuto=automatic, window=token):
                self.assert_available()
                self.assertTrue(self.talk("status")["message"])
                self.assertEqual(self.task.automatic, automatic)
                self.assertEqual(bool(self.r.desktop.grants), automatic)
                self.assertFalse(self.task.choice.entire or self.sent)
            self.assertEqual(self.r.job(self.jid)["state"], "done")

    def test_a_pending_review_cannot_be_approved_by_voice(self):
        self.body = dict(mode="desktop", prompt="Add a note", window=self.window["id"])
        self.submit()
        self.propose.return_value = fixtures.prior.CLICK.copy()
        self.assertTrue(self.r.process_one())
        self.assertEqual(self.r.job(self.jid)["state"], "review")
        self.assertNotIn("desktopTalk", self.thread()["messages"][-1])
        self.denied("desktop_talk", dict(id=self.jid, text="approve"))
        self.assertEqual(self.r.job(self.jid)["state"], "review")
        self.assertFalse(self.sent or self.r.desktop.grants)
        self.voice.assert_not_called()

    def test_open_question_speaks_the_answer_without_persisting_a_transcript(self):
        text = "Is there a more convenient way to write a note?"
        message = "You can use dictation instead of typing."
        with self.working(), mock.patch("desktop_talk._answer", return_value=message) as answer:
            before = self.r.job(self.jid)
            reply = self.talk(text)
            answer.assert_called_once()
            self.assertEqual(reply["message"], message)
            self.assertEqual(self.voice.call_args.args[0], message)
            self.assertTrue(reply["audio"])
            self.assertFalse(self.sent)
            self.assertEqual(self.r.job(self.jid), before)
        for private in (text, message):
            self.assertNotIn(private, str(self.r.job(self.jid)))

    def test_pause_resume_and_stop_work_in_a_non_game(self):
        with self.working():
            self.assertTrue(self.talk("pause")["paused"])
            self.assert_paused(True)
            self.denied("desktop_resume", dict(id=self.jid))
            started = Event()
            def worker_guard():
                started.set()
                self.guard()
            with ThreadPoolExecutor(1) as pool:
                guarded = pool.submit(worker_guard)
                try:
                    self.assertTrue(started.wait(1))
                    self.assertTrue(self.talk("status")["paused"])
                    self.assertFalse(guarded.done())
                    self.assertFalse(self.talk("resume")["paused"])
                    self.assert_paused(False)
                    guarded.result(timeout=2)
                finally:
                    if not guarded.done():
                        self.pc("action", id=self.jid, action="cancel")
            reply = self.talk("stop")
            self.assertTrue(reply["stopped"])
            self.assertFalse(reply.get("audio"))
            self.denied("desktop_talk", dict(id=self.jid, text="resume"))
        self.assertEqual(self.r.job(self.jid)["state"], "cancelled")
        self.assertFalse(self.sent or self.r.desktop.tasks)

    def test_game_voice_directions_use_the_existing_single_move_queue(self):
        with self.working(prompt="Play 2048"):
            self.assert_available()
            self.assertTrue(self.pc("progress", id=self.jid)["liveGame"])
            self.assertIn("24", self.talk("status")["message"])
            self.assertIn("corner", self.talk("why")["message"])
            self.talk("move left")
            self.assertEqual(self.game.take_direction(), "left")
            self.assertIsNone(self.game.take_direction())
            self.talk("pause")
            self.assert_paused(True)
            self.denied("desktop_resume", dict(id=self.jid))
            self.talk("resume")
            self.assert_paused(False)
            self.assertFalse(self.sent)

    def test_pause_after_input_preparation_rejects_stale_commit_on_resume(self):
        with self.working(live=False, desktopAuto=True):
            self.assertTrue(self.talk("pause")["paused"])
            started = Event()
            def send():
                # The HTTP Resume cannot acquire this lock until the commit
                # reaches the condition wait, even on a slow test machine.
                with self.r.lock:
                    started.set()
                    self.commit(lambda: self.sent.append("stale"))
            with ThreadPoolExecutor(1) as pool:
                pending = pool.submit(send)
                try:
                    self.assertTrue(started.wait(1))
                    self.assertFalse(self.talk("resume")["paused"])
                    with self.assertRaises(PreviewChanged):
                        pending.result(timeout=2)
                finally:
                    if not pending.done():
                        self.pc("action", id=self.jid, action="cancel")
            self.assertFalse(self.sent)

    def test_pause_before_first_board_can_resume_after_game_becomes_ready(self):
        with self.working(prompt="Play 2048", game_ready=False):
            self.assertTrue(self.talk("pause")["paused"])
            self.game.update("Move 0", "A free corner.")
            self.assertTrue(self.talk("status")["paused"])
            self.assertFalse(self.talk("resume")["paused"])
            self.assertFalse(self.talk("status")["paused"])
        self.assertEqual(self.r.job(self.jid)["state"], "done")

    def test_invalid_text_ids_and_extra_fields_never_reach_speech(self):
        with self.working():
            data = dict(id=self.jid, text="status")
            for bad in ({}, {"id":self.jid}, {"text":"status"}, data | {"id":[]},
                        data | {"id":"0"*24}, data | {"voice":"test"}, data | {"command":"stop"}):
                self.denied("desktop_talk", bad)
            for value in (None, [], 1, "", "   ", "x"*501):
                self.denied("desktop_talk", data | {"text":value})
            self.voice.assert_not_called()

    def test_pc_owner_and_current_project_are_required(self):
        other = self.pc("login", code=self.r.pin)["token"]
        origin, user = "https://relay.talk-test.ts.net", "test@example.invalid"
        code = self.pc("pair", origin=origin)["code"]
        phone = self.app.post("login", dict(code=code), origin=origin, user=user)[1]["token"]
        with self.working():
            data = dict(id=self.jid, text="stop")
            self.assertEqual(self.app.post("desktop_talk", data)[0], 401)
            self.denied("desktop_talk", data, other)
            self.assertNotIn("desktopTalk", self.app.post("progress", dict(id=self.jid), other)[1])
            self.assertEqual(self.app.post("desktop_talk", data, phone, origin, user)[0], 400)
            self.assertEqual(self.project_post("desktop_talk", data, self.app.pc, version=12)[0], 400)
            with mock.patch.object(self.r, "offline", True):
                self.denied("desktop_talk", data)
            self.voice.assert_not_called()
            self.assert_available()

    @contextmanager
    def back_in_personal(self):
        study = self.pc("spaces", op="create", name="Study", version=0)
        owner = self.pc("spaces", op="select", project="owner", version=study["version"])
        self.assertGreater(owner["version"], 0)
        def post(route, data, token):
            return self.project_post(route, data, token, version=owner["version"])
        with mock.patch.object(self.app, "post", post):
            yield

    def test_personal_after_a_project_switch_requires_the_new_version(self):
        stale_post = self.app.post
        with self.back_in_personal():
            token = self.pc("desktop_windows", live=True)["windows"][0]["id"]
            with self.working(window=token):
                self.assert_available()
                self.assertEqual(stale_post("desktop_talk", dict(id=self.jid, text="stop"), self.app.pc)[0], 400)
                self.assertTrue(self.talk("status")["audio"])
        self.assertEqual(self.r.job(self.jid)["state"], "done")

    def test_manual_resume_after_mic_loss_only_restores_a_paused_regular_owner_job(self):
        other = self.pc("login", code=self.r.pin)["token"]
        stale_post = self.app.post
        with self.back_in_personal():
            token = self.pc("desktop_windows")["windows"][0]["id"]
            with self.working(live=False, window=token, desktopAuto=True):
                data = dict(id=self.jid)
                self.assert_paused(False)
                self.denied("desktop_resume", data)
                self.assertTrue(self.talk("pause")["paused"])
                self.assert_paused(True)
                self.voice.reset_mock()
                self.assertEqual(stale_post("desktop_resume", data, self.app.pc)[0], 400)
                self.assertEqual(stale_post("desktop_resume", data, other)[0], 400)
                self.assertNotIn("desktopPaused", stale_post("progress", data, other)[1])
                self.denied("desktop_resume", data | {"text":"continue"})
                self.assert_paused(True)
                self.assertEqual(self.pc("desktop_resume", **data), {"paused":False})
                self.assert_paused(False)
                self.denied("desktop_resume", data)
                self.voice.assert_not_called()
                self.assertFalse(self.sent)
            self.denied("desktop_resume", data)
            self.assertNotIn("desktopPaused", self.thread()["messages"][-1])
        self.assertEqual(self.r.job(self.jid)["state"], "done")

    def test_takeover_and_expiry_block_late_answers(self):
        with self.working():
            self.watch.activity.is_set.return_value = True
            self.denied("desktop_talk", dict(id=self.jid, text="status"))
        self.assertEqual(self.r.job(self.jid)["state"], "cancelled")
        self.watch.activity.is_set.return_value = False
        with self.working(window=self.pc("desktop_windows")["windows"][0]["id"]):
            self.task.expires = 0
            self.denied("desktop_talk", dict(id=self.jid, text="status"))
            self.assertNotIn("desktopTalk", self.pc("progress", id=self.jid))
        self.voice.assert_not_called()

    def test_missing_voice_returns_text_and_leaves_task_running(self):
        with self.working():
            self.voice.side_effect = ValueError("Unpublished device detail")
            reply = self.talk("status")
            self.assertTrue(reply["message"])
            self.assertNotIn("Unpublished", str(reply))
            self.assertFalse(reply.get("audio"))
            self.assert_available()

    def test_cancel_during_speech_discards_late_audio(self):
        started, finish = Event(), Event()
        def slow_voice(text, **kwargs):
            started.set()
            if not finish.wait(5):
                raise RuntimeError("Speech release timed out.")
            return self.audio
        self.voice.side_effect = slow_voice
        with self.working(), ThreadPoolExecutor(1) as pool:
            request = pool.submit(self.app.post, "desktop_talk", dict(id=self.jid, text="status"), self.app.pc)
            try:
                self.assertTrue(started.wait(2))
                self.assertTrue(self.talk("stop")["stopped"])
            finally:
                finish.set()
            status, payload = request.result(timeout=3)
            self.assertFalse(payload.get("audio"))
            self.assertEqual(status, 400)
        self.assertEqual(self.r.job(self.jid)["state"], "cancelled")

    def test_home_requires_the_local_transcriber_and_pc(self):
        with mock.patch("relay.sys.platform", "win32"):
            self.assertTrue(self.pc("home")["desktopTalk"])
            self.assertFalse(self.r.home(False, {"id":"paired"})["desktopTalk"])
            self.model.is_file.return_value = False
            self.assertFalse(self.pc("home")["desktopTalk"])
