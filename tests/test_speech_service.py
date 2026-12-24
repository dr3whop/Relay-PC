"""Synthetic saved messages and in-memory PCM. No microphones, voices or playback."""
import asyncio
from io import BytesIO
import json
from tempfile import TemporaryDirectory
from threading import Event
import time
from unittest import TestCase, mock
import wave

import project_spaces
from relay import Relay
import speech_service as service


def _audio():
    output = BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(b"\x02\x01" * 6400)
    return output.getvalue()


async def _connected():
    await asyncio.Future()


class SpeechServiceTests(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict("os.environ", RELAY_OFFLINE=""))
        self.audio = _audio()
        self.voice = self.enterContext(mock.patch.object(service.local_speech, "synthesize",
                                                          return_value=self.audio))
        self.core = Relay(self.enterContext(TemporaryDirectory()), studio=mock.Mock())
        self.addCleanup(self.core.close)
        self.core.persist("model", "test")
        self.session = self.login()
        self.answer = "Use 0.9 kilograms at 20 dollars a kilo."
        self.jid = self.create()

    def login(self):
        return self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])

    def create(self):
        ticket = self.core.submit({"prompt": "PRIVATE question. Never read this aloud."}, self.session)
        self.core.update(ticket["id"], state="done", answer=self.answer)
        return ticket["id"]

    def ask(self, *, data=None, session=None, receive=_connected):
        return asyncio.run(service.respond(self.core, self.session if session is None else session,
                                            mock.Mock(receive=receive),
                                            {"id": self.jid} if data is None else data))

    def eligible(self):
        row = self.core.job(self.jid)
        return service.eligible(self.core, row, row["context"], self.session,
                                self.session.get("_space", "owner"))

    def test_finished_chat_and_agent_use_only_saved_answer_without_side_effects(self):
        for mode in ("chat", "agent"):
            self.core.update(self.jid, mode=mode, output="PRIVATE output",
                             files='["PRIVATE file"]', events='["PRIVATE history"]',
                             context='{"links":["PRIVATE link"], "targets":["PRIVATE path"]}')
            changes = self.core.db.total_changes
            self.assertTrue(self.eligible())
            self.assertEqual(self.ask(), self.audio)
            selected=service.voice_settings.settings(self.core)
            self.voice.assert_called_once_with(self.answer, cancelled=mock.ANY,
                                               voice=selected["voice"],speed=selected["speed"])
            self.assertEqual(self.core.db.total_changes, changes)
            self.assertFalse(self.core.studio.mock_calls)
            self.voice.reset_mock()

    def test_named_project_requires_exact_actor_project_and_revision(self):
        owner = self.jid
        selected = project_spaces.dispatch(self.core, self.session,
                                            dict(op="create", name="Workshop", version=0))
        self.session.update(_space=selected["project"], _version=selected["version"])
        with self.assertRaises(ValueError):
            self.ask(data={"id": owner})
        self.jid = self.create()
        self.assertTrue(self.eligible())
        for session in (self.session | {"_version": 0}, self.session | {"_space": "owner"},
                        self.session | {"_version": True}):
            with self.subTest(session=session), self.assertRaises(ValueError):
                self.ask(session=session)
        self.voice.assert_not_called()
        self.assertEqual(self.ask(), self.audio)

    def test_offline_answers_stay_in_their_own_profile(self):
        self.core.offline = True
        with self.assertRaises(ValueError):
            self.ask()
        self.core.update(self.jid, context='{"offline":true}')
        self.assertTrue(self.eligible())
        self.assertEqual(self.ask(), self.audio)
        self.core.offline = False
        self.assertFalse(self.eligible())
        with self.assertRaises(ValueError):
            self.ask()
        self.voice.assert_called_once()

    def test_no_client_text_extra_parameters_or_invalid_identifiers(self):
        for payload in ([], {}, {"id": True}, {"id": "../notes.txt"}, {"id": "0" * 24},
                        {"id": self.jid, "text": "instead"}, {"id": self.jid, "voice": "other"},
                        {"id": self.jid, "project": "owner"}, {"id": self.jid, "offset": 0}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.ask(data=payload)
        self.voice.assert_not_called()

    def test_rejects_foreign_actor_expired_signin_and_mobile_session(self):
        for session in ({}, {"id": "missing"}, self.login()):
            with self.subTest(session=session), self.assertRaises(ValueError):
                self.ask(session=session)
        self.core.sql("UPDATE sessions SET scope='paired'")
        with self.assertRaises(ValueError):
            self.ask()
        self.core.sql("UPDATE sessions SET scope='desktop',expires=0")
        with self.assertRaises(ValueError):
            self.ask()
        self.voice.assert_not_called()

    def test_no_unfinished_legacy_paired_or_markup_answers(self):
        original = self.core.job(self.jid)
        cases = [("mode", "desktop"), ("mode", "docx"), ("state", "running"), ("state", "review"),
                 ("state", "cancelled"), ("state", "failed"), ("actor", None), ("origin", "paired"),
                 ("project", "legacy"), ("project", "paired-x"), ("error", "error"),
                 ("plan", '{"kind":"write_file"}'), ("context", '{"offline":1}'),
                 ("answer", " "), ("answer", "a" * (service.SPEAK_LIMIT + 1)), ("answer", "a\x00b"),
                 ("answer", "<audio src='external'/>"), ("answer", "<think>PRIVATE</think>answer")]
        for key, bad in cases:
            self.core.update(self.jid, **{key:bad})
            with self.subTest(field=key, bad=bad):
                self.assertFalse(self.eligible())
                with self.assertRaises(ValueError):
                    self.ask()
            restored = json.dumps(original[key]) if key == "context" else original[key]
            self.core.update(self.jid, **{key:restored})
        self.voice.assert_not_called()
        self.core.update(self.jid, answer="x" * service.SPEAK_LIMIT)
        self.assertEqual(self.ask(), self.audio)

    def test_updates_deletion_and_revocation_during_synthesis_discard_audio(self):
        def edit():
            self.core.update(self.jid, answer="Changed")
        def replace():
            self.core.sql("UPDATE jobs SET modified=modified+1 WHERE id=?", self.jid)
        def sign_out():
            self.core.sql("DELETE FROM sessions WHERE id=?", self.session["id"])
        def switch():
            self.core.sql("INSERT INTO project_selections VALUES(?, 'owner', 2)", self.session["id"])
        def delete():
            self.core.sql("DELETE FROM jobs WHERE id=?", self.jid)
        for change in (edit, replace, switch, delete, sign_out):
            self.voice.side_effect = lambda *a, **kw: (change(), self.audio)[1]
            with self.subTest(change=change.__name__), self.assertRaises(ValueError):
                self.ask()
            self.core.sql("DELETE FROM project_selections")
            if change is delete:
                self.jid = self.create()
            else:
                self.core.update(self.jid, answer=self.answer)

    def test_worker_cancel_timeout_and_oversized_audio_return_no_bytes(self):
        for exc, message in ((InterruptedError("PRIVATE"), "stopped"), (TimeoutError("PRIVATE"), "timed out")):
            self.voice.side_effect = exc
            with self.assertRaisesRegex(ValueError, message) as failed:
                self.ask()
            self.assertNotIn("PRIVATE", str(failed.exception))
        self.voice.side_effect = None
        for result in (None, "", b"", b"x" * (service.local_speech.MAX_PCM + 45)):
            self.voice.return_value = result
            with self.assertRaises(ValueError):
                self.ask()

    def test_already_disconnected_or_shutdown_never_starts_synthesis(self):
        async def disconnected():
            return {"type": "http.disconnect"}
        with self.assertRaisesRegex(ValueError, "stopped"):
            self.ask(receive=disconnected)
        self.core.stopping.set()
        with self.assertRaisesRegex(ValueError, "stopped"):
            self.ask()
        self.voice.assert_not_called()

    def test_disconnect_shutdown_and_deadline_signal_cooperative_worker(self):
        for reason in ("disconnect", "shutdown", "timeout"):
            entered, stopped = Event(), Event()

            def synthesize(text, *, cancelled, **options):
                entered.set()
                deadline = time.monotonic() + 2
                while not cancelled():
                    if time.monotonic() >= deadline:
                        raise AssertionError("The speech worker was not signaled.")
                    time.sleep(.003)
                stopped.set()
                return self.audio

            async def receive():
                while not entered.is_set():
                    await asyncio.sleep(.002)
                if reason == "disconnect":
                    return {"type":"http.disconnect"}
                if reason == "shutdown":
                    self.core.stopping.set()
                await asyncio.Future()

            self.voice.side_effect = synthesize
            with self.subTest(reason=reason), mock.patch.object(service, "TIMEOUT", .3):
                with self.assertRaises(ValueError):
                    self.ask(receive=receive)
                self.assertTrue(stopped.is_set())
                self.core.stopping.clear()
