"""Run the authenticated dictation editor against temporary, loopback-only servers."""
from contextlib import closing
from http.client import HTTPConnection
import json
from threading import Event
from unittest import TestCase, mock

from model import Studio
from tests import test_relay
import voice_service


class VoiceServiceTests(TestCase):
    def setUp(self):
        self.launch = self.enterContext(mock.patch("subprocess.run"))
        self.model = self.enterContext(test_relay.simulated_model())
        self.app = test_relay.HTTPTests()
        self.addCleanup(self.app.doCleanups)
        self.app.setUp()
        self.r = self.app.r
        self.r.studio = Studio(self.model.server_port)
        self.r.studio.token = ""
        self.r.persist("model", "local-editor")

    def send(self, **data):
        return self.app.post("format_dictation", data, self.app.pc)

    def test_authentication_validation_and_raw_transcript_need_no_inference(self):
        body = dict(mode="cleanup", text="Please check this.")
        self.r.persist("model", "")
        with mock.patch("voice_service.editor_model") as lookup:
            for token in ["", "invalid"]:
                self.assertEqual(self.app.post("format_dictation", body, token)[0], 401)
            for override in [dict(mode="unknown"), dict(text=None), dict(text="x"*12001),
                             dict(mode="custom", instructions=" "), dict(instructions="x"*2001),
                             dict(target="unknown"), dict(mode="verbatim", text=" ")]:
                self.assertEqual(self.send(**{**body, **override})[0], 400)
            raw = "  Uh, keep this.\n"
            self.assertEqual(self.send(mode="verbatim", text=raw), (200, {"text": raw}))
            lookup.assert_not_called()
        self.launch.assert_not_called()
        self.assertEqual(self.model.records, [])
        self.assertEqual(self.r.many("SELECT * FROM jobs"), [])

    def test_format_is_an_isolated_draft_without_memory_settings_or_tools(self):
        self.app.post("memory", {"value": "PRIVATE MEMORY"}, self.app.pc)
        earlier = self.r.submit({"prompt": "PRIVATE QUESTION"})
        self.r.update(earlier["id"], state="done", answer="PRIVATE HISTORY")
        self.r.persist("agent_model", "other-model")
        snapshot = self.r.many("SELECT * FROM jobs"), self.r.many("SELECT * FROM prefs")
        for mode in ("cleanup", "smart", "agent", "custom"):
            with self.subTest(mode=mode):
                source = "Uh, make a file. Do not send it."
                style = "Use a short task list."
                status, reply = self.send(mode=mode, text=source, target="steer", instructions=style,
                                          model="client-override", topic=earlier["topic"], tools=["write_file"])
                self.assertEqual((status, reply), (200, {"text": "Result ready."}))
                request = self.model.records[-1]
                self.assertEqual(request["model"], "qwen4-35b-a3b-ora")
                self.assertNotIn("tools", request)
                self.assertNotIn("PRIVATE", json.dumps(request))
                self.assertEqual([m["role"] for m in request["messages"]], ["system", "user"])
                self.assertIn("ongoing task", request["messages"][0]["content"])
                expected = {"transcript":source}
                if mode == "custom":
                    expected["style"] = style
                self.assertEqual(json.loads(request["messages"][1]["content"].split("\n",1)[0]), expected)
        self.assertEqual(len(self.model.records), 4)
        self.assertEqual(snapshot, (self.r.many("SELECT * FROM jobs"), self.r.many("SELECT * FROM prefs")))
        self.assertFalse(self.r.desk.listing())
        self.launch.assert_not_called()

    def test_paired_device_authentication_is_bound_to_identity(self):
        origin = "https://relay.demo.ts.net"
        login = "example@local.invalid"
        code = self.app.post("pair", {"origin":origin}, self.app.pc)[1]["code"]
        token = self.app.post("login", {"code":code}, origin=origin, user=login)[1]["token"]
        request = dict(mode="cleanup", text="Mobile dictation.")
        post = self.app.post
        self.assertEqual(post("format_dictation", request, token, origin, "other@local.invalid")[0], 401)
        self.assertEqual(post("format_dictation", request, token, origin, login), (200, {"text":"Result ready."}))
        self.assertEqual(len(self.model.records), 1)

    def test_model_errors_do_not_echo_the_transcript_or_run_actions(self):
        private = "Sensitive sample"
        with mock.patch("voice_service.format_dictation", side_effect=ValueError(private)):
            status, result = self.send(mode="smart", text=private)
        self.assertEqual(status, 400)
        self.assertNotIn(private, str(result))
        self.assertIn("original transcript", result["error"])
        self.assertEqual(self.r.many("SELECT * FROM jobs"), [])

    def test_disconnecting_editor_releases_its_own_slot_and_leaves_chat_running(self):
        chat_open, release_chat = Event(), Event()
        editing, interrupted = Event(), Event()

        def ongoing_chat(*args):
            chat_open.set()
            release_chat.wait(5)
            return {"content": "Chat finished."}, "stop"

        def wait_for_disconnect(*args):
            editing.set()
            interrupted.wait(5)
            return {"content": "Discard."}, "stop"

        self.r.studio.generate = ongoing_chat
        self.r.studio.interrupt = mock.Mock()
        self.r.studio.token = "synthetic token"
        self.r.start()
        self.addCleanup(release_chat.set)
        self.addCleanup(interrupted.set)
        editor = Studio(self.model.server_port)
        editor.generate = wait_for_disconnect
        editor.interrupt = interrupted.set
        with mock.patch("voice_service.Studio", return_value=editor):
            with closing(HTTPConnection("127.0.0.1", self.app.port, timeout=3)) as conn:
                headers = {"Authorization":"Bearer "+self.app.pc, "Content-Type":"application/json",
                           "Origin":test_relay.LOCAL, "Host":test_relay.LOCAL.split("//")[1], "X-Relay":"1"}
                conn.request("POST", "/api/format_dictation",
                             json.dumps(dict(mode="smart", target="steer", text="Change direction.")), headers)
                self.assertTrue(editing.wait(2))
                self.assertEqual(editor.token, self.r.studio.token)
                self.assertEqual(self.send(mode="smart", text="Second request")[0], 400)
                self.assertFalse(interrupted.is_set())
                jid = self.r.submit({"prompt": "Ongoing work"})["id"]
                self.assertFalse(chat_open.is_set())
            self.assertTrue(interrupted.wait(2))
        self.assertTrue(self.r.voice.lock.acquire(timeout=2))
        self.r.voice.lock.release()
        self.assertTrue(chat_open.wait(2))
        self.assertEqual(self.send(mode="cleanup", text="Again.")[0], 400)
        self.assertEqual(self.send(mode="verbatim", text="Continue."),(200, {"text":"Continue."}))
        self.r.studio.interrupt.assert_not_called()
        self.assertEqual(self.r.job(jid)["state"], "running")
        self.assertEqual(self.r.job(jid)["prompt"], "Ongoing work")
        self.assertEqual(len(self.r.many("SELECT * FROM jobs")), 1)

    def test_helper_resolution_uses_fixed_local_model_and_falls_back_on_loader_error(self):
        client = mock.Mock(port=1234)
        row = {"key":"default", "loaded_instances":[{"id":"existing-instance"}]}
        other = {"key":"another-model","loaded_instances":[{"id":"unrelated"}]}
        with mock.patch("voice_service._records", return_value=[other,row]) as lookup:
            self.assertEqual(voice_service.editor_model(client, "default"), "existing-instance")
            row["loaded_instances"] = []
            self.assertEqual(voice_service.editor_model(client, "default"), "default")
            lookup.side_effect = OSError("Unavailable")
            self.assertEqual(voice_service.editor_model(client, "default"), "default")
        self.launch.assert_not_called()
