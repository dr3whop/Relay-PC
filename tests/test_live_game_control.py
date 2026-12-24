"""Loopback-only Live game controls over a disposable profile. Native calls are fakes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
import json
from threading import Event
from unittest import TestCase, mock

from live_game_control import Paused
from model import Stopped
from relay import LOCAL
from tests import test_live_desktop as fixtures


PROMPT = "Play 2048 until game over"


class GameControlTests(TestCase):
    setUp = fixtures.LiveTests.setUp
    pc = fixtures.LiveTests.pc
    denied = fixtures.LiveTests.denied
    dispatch = fixtures.LiveTests.dispatch
    submit = fixtures.LiveTests.submit
    thread = fixtures.LiveTests.thread
    entire = fixtures.LiveTests.entire

    def command(self, verb):
        return self.pc("live_game", id=self.jid, command=verb)

    @contextmanager
    def playing(self, *, ready=True, failure=False, **data):
        """Hold the real worker in the game loop while the HTTP client sends commands."""
        waiting, release = Event(), Event()
        def game(task, studio, job, stage, log, cancelled, guard, commit, model_chosen, guidance):
            self.task = task
            self.control = getattr(task, "game_control", None)
            self.commit = commit
            if self.control and ready:
                self.control.update("Move 42", "More open cells.")
            waiting.set()
            if not release.wait(10):
                raise RuntimeError("Client did not release game worker.")
            guard()
            if failure:
                raise ValueError("Test game unavailable.")
            return "Game over."
        self.submit(**({"prompt":PROMPT} | data))
        self.denied("live_game", dict(id=self.jid, command="pause"))
        with mock.patch("live_desktop.run", side_effect=game), ThreadPoolExecutor(1) as pool:
            worker = pool.submit(self.r.process_one)
            try:
                self.assertTrue(waiting.wait(4), self.r.job(self.jid)["error"])
                yield
            finally:
                release.set()
                self.assertTrue(worker.result(timeout=5))

    def test_owner_status_and_advice_begin_after_activation_and_never_persist(self):
        with self.playing(ready=False):
            self.assertNotIn("liveGame", self.pc("progress",id=self.jid))
            self.denied("live_game", dict(id=self.jid,command="pause"))
            self.control.update("Move 3", "Merge toward the corner.")
            self.assertTrue(self.pc("progress",id=self.jid)["liveGame"])
            self.assertTrue(self.thread()["messages"][-1]["liveGame"])
            self.assertEqual(self.command("status"),dict(message="Move 3",paused=False))
            self.assertEqual(self.command("why"),dict(message="Merge toward the corner.",paused=False))
        self.assertEqual(self.r.job(self.jid)["state"],"done")
        self.assertNotIn("corner", str(self.r.job(self.jid)))
        self.assertTrue(self.control.stopped)
        self.assertIsNone(self.task.game_control)
        self.assertNotIn("liveGame", self.pc("progress",id=self.jid))
        self.assertNotIn("liveGame", self.thread()["messages"][-1])
        self.denied("live_game", dict(id=self.jid,command="resume"))

    def test_pause_wins_before_commit_and_directions_are_single_use(self):
        with self.playing(**self.entire()):
            self.command("up")
            self.assertTrue(self.command("pause")["paused"])
            with self.assertRaises(Paused):
                self.commit(lambda: self.sent.append("unexpected"))
            self.assertIsNone(self.control.take_direction())
            self.assertFalse(self.command("resume")["paused"])
            self.assertIsNone(self.control.take_direction())
            self.command("pause")
            for direction in ("down","left","right"):
                self.assertTrue(self.command(direction)["paused"])
            self.assertIsNone(self.control.take_direction())
            self.assertFalse(self.command("resume")["paused"])
            self.assertEqual(self.control.take_direction(),"right")
            self.assertIsNone(self.control.take_direction())
            self.assertFalse(self.sent)
        self.assertEqual(self.r.job(self.jid)["state"],"done")
        self.assertFalse(self.r.desktop.grants)

    def test_overlay_reply_expires_after_four_seconds_and_clears_on_exit(self):
        with self.playing(), mock.patch("live_game_control.time") as clock:
            clock.monotonic.return_value = 1
            self.assertEqual(self.control.notice, "")
            self.command("why")
            self.control.update("Move 43", "Keep the corner.")
            clock.monotonic.return_value = 4.99
            self.assertEqual(self.control.notice, "More open cells.")
            clock.monotonic.return_value = 5
            self.assertEqual(self.control.notice, "")
            self.assertEqual(self.command("pause")["message"], self.control.notice)
        self.assertEqual(self.control.notice, "")

    def test_stop_cancels_paused_worker_and_discards_direction(self):
        with self.playing():
            self.command("pause")
            self.command("left")
            self.assertFalse(self.command("stop")["paused"])
            self.assertTrue(self.control.stopped)
            self.assertIsNone(self.control.take_direction())
            self.denied("live_game",dict(id=self.jid,command="resume"))
            with self.assertRaises(Stopped):
                self.commit(lambda: self.sent.append("unexpected"))
        self.assertEqual(self.r.job(self.jid)["state"],"cancelled")
        self.assertFalse(self.sent)
        self.assertFalse(self.r.desktop.tasks)

    def test_existing_stop_button_cancels_the_channel(self):
        with self.playing():
            self.command("pause")
            self.pc("action", id=self.jid,action="cancel")
            self.assertTrue(self.control.stopped)
            self.denied("live_game",dict(id=self.jid,command="resume"))
        self.assertEqual(self.r.job(self.jid)["state"],"cancelled")

    def test_takeover_during_voice_request_preserves_cancellation(self):
        with self.playing():
            self.watch.activity.is_set.return_value = True
            self.denied("live_game",dict(id=self.jid,command="up"))
            self.assertTrue(self.control.stopped)
            self.assertIsNone(self.control.take_direction())
        self.assertEqual(self.r.job(self.jid)["state"],"cancelled")
        self.assertFalse(self.sent)

    def test_guide_and_non_game_runs_never_accept_commands(self):
        for extra in (dict(desktopGuide=True),dict(prompt="Read the number 2048")):
            with self.playing(window=self.pc("desktop_windows")["windows"][0]["id"],**extra):
                self.assertIsNone(self.control)
                self.assertNotIn("liveGame", self.pc("progress",id=self.jid))
                self.denied("live_game",dict(id=self.jid,command="left"))

    def test_wrong_session_stale_project_and_unrecognized_commands_cannot_steer(self):
        with self.playing():
            data = dict(id=self.jid,command="pause")
            other = self.app.post("login",dict(code=self.r.pin))[1]["token"]
            self.assertEqual(self.app.post("live_game",data,other)[0],400)
            self.assertNotIn("liveGame",self.app.post("progress",dict(id=self.jid),other)[1])
            self.assertEqual(self.app.post("live_game",data)[0],401)
            owner = self.r.auth("desktop",self.app.pc)
            for scope,session in (("phone",owner),("desktop",dict(owner,_space="space-"+24*"b")),
                                  ("desktop",dict(owner,_version=812))):
                with self.assertRaises(ValueError):
                    self.r.dispatch("live_game",data,scope,session)
            for bad in ({"id":"wrong"}, {"id":[]}, {"text":"left"}, {"command":"UP"},
                        {"command":"pause and launch"}, {"command":[]}, {"command":None},
                        {"command":"enter"}, {"command":"stop "}):
                self.denied("live_game", data | bad)
            self.assertFalse(self.control.paused)
            self.assertIsNone(self.control.take_direction())

    def test_expired_control_cannot_resume_or_send_input(self):
        with self.playing():
            self.command("pause")
            self.task.expires=0
            self.denied("live_game",dict(id=self.jid,command="resume"))
            self.assertNotIn("liveGame",self.pc("progress",id=self.jid))
            with self.assertRaises(ValueError):
                self.commit(lambda: self.sent.append("unexpected"))
        self.assertEqual(self.r.job(self.jid)["state"],"failed")
        self.assertTrue(self.control.stopped)
        self.assertFalse(self.sent)

    def test_failed_game_releases_controller_and_never_creates_a_grant(self):
        with self.playing(failure=True):
            self.command("down")
        self.assertTrue(self.control.stopped)
        self.assertIsNone(self.control.take_direction())
        self.assertEqual(self.r.job(self.jid)["state"],"failed")
        self.assertFalse(self.r.desktop.grants)
        self.denied("live_game",dict(id=self.jid,command="why"))

    def test_cpu_transcription_remains_available_while_game_owns_gpu(self):
        with self.playing(), mock.patch("relay.transcribe",return_value="pause") as call:
            self.assertTrue(self.r.gpu.status()["busy"])
            headers={"Content-Type":"application/octet-stream","Origin":LOCAL,"X-Relay":"1",
                     "Host":LOCAL.split("://")[1],"Authorization":"Bearer "+self.app.pc}
            connection=HTTPConnection("127.0.0.1",self.app.port,timeout=3)
            try:
                connection.request("POST","/api/transcribe",b"synthetic",headers)
                result=connection.getresponse()
                self.assertEqual(result.status,200)
                self.assertEqual(json.loads(result.read()),dict(text="pause"))
            finally:
                connection.close()
            call.assert_called_once_with(b"synthetic")
            # A transcript is data until the client sends a valid command.
            self.assertFalse(self.control.paused)

    def test_voice_capability_requires_local_model_and_pc(self):
        with mock.patch("relay.SPEECH_MODEL") as model, mock.patch("relay.sys.platform","win32"):
            model.is_file.return_value = False
            self.assertFalse(self.pc("home")["liveGameVoice"])
            model.is_file.return_value = True
            self.assertTrue(self.pc("home")["liveGameVoice"])
            self.assertFalse(self.r.home(False,{"id":"paired"})["liveGameVoice"])
