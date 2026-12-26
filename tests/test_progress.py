"""Live progress, redirection and cancellation against isolated loopback servers."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Event, Thread
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import patch

from model import Studio
from relay import key
from tests.test_access import ScriptedStudio
from tests import test_relay


class PausedModel(BaseHTTPRequestHandler):
    """Hold the first request open. A second can finish only if the worker moves on."""
    def log_message(self, *args):
        pass

    def do_POST(self):
        server = self.server
        server.records.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        first = len(server.records) == 1
        if first and server.before_headers:
            server.waiting.set()
            server.release.wait(10)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        # Exercise cancellation even after HTTPConnection releases its socket.
        self.send_header("Connection", "close")
        self.end_headers()

        def emit(delta, finish=None):
            data = json.dumps({"choices": [{"delta": delta, "finish_reason": finish}]})
            self.wfile.write(("data: " + data + "\n\n").encode())

        if first:
            emit({"reasoning_content": "private test marker"})
            server.waiting.set()
            if server.write_text.wait(10) and not server.release.is_set():
                emit({"content": "Abandoned draft"})
                server.release.wait(10)
        else:
            emit({"content": "Updated answer"}, "stop")
            self.wfile.write(b"data: [DONE]\n\n")


class ProgressTests(TestCase):
    def setUp(self):
        self.app = test_relay.HTTPTests()
        self.addCleanup(self.app.doCleanups)
        self.app.setUp()
        self.r = self.app.r
        self.r.persist("model", "synthetic")
        self.r.studio = ScriptedStudio()

    def post(self, route, **body):
        status, response = self.app.post(route, body, self.app.pc)
        self.assertEqual(status, 200, response)
        return response

    def pause_first(self, before_headers):
        server = ThreadingHTTPServer(("127.0.0.1", 0), PausedModel)
        server.records = []
        server.before_headers = before_headers
        server.waiting, server.write_text, server.release = Event(), Event(), Event()
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        thread.start()
        def cleanup():
            server.release.set()
            server.write_text.set()
            server.shutdown()
            thread.join(1)
            server.server_close()
        self.addCleanup(cleanup)
        self.r.studio = Studio(server.server_port)
        self.r.studio.token = ""
        self.r.start()
        self.assertTrue(server.waiting.wait(3), "The local test model received no request")
        return server

    def wait_for(self, jid, **expected):
        deadline = monotonic() + 3
        while True:
            result = self.post("progress", id=jid)
            if all(result[field] == value for field, value in expected.items()):
                return result
            if monotonic() >= deadline:
                self.fail(f"Expected {expected}, got {result}")
            sleep(.01)

    def test_stop_interrupts_before_response_headers_and_releases_next_job(self):
        first = self.post("submit", prompt="Slow")["id"]
        second = self.post("submit", prompt="Next")["id"]
        server = self.pause_first(before_headers=True)
        initial = self.post("progress", id=first)
        self.assertEqual(initial["state"], "running")
        self.assertEqual(initial["stage"], "Processing your request")
        self.assertFalse(self.post("progress", id=second)["can_steer"])
        self.post("action", id=first, action="cancel")
        self.assertEqual(self.wait_for(second, state="done")["answer"], "Updated answer")
        self.assertEqual(self.post("progress", id=first)["state"], "cancelled")
        self.assertEqual(len(server.records), 2)
        self.assertFalse(server.release.is_set())
        self.assertIsNone(self.r.studio.active)

    def test_stream_progress_and_steering_replace_partial_reply_in_one_job(self):
        jid = self.post("submit", prompt="Make a draft")["id"]
        server = self.pause_first(before_headers=False)
        thinking = self.wait_for(jid, stage="Reasoning through your request")
        self.assertTrue(thinking["can_steer"])
        self.assertNotIn("private test marker", json.dumps(thinking))
        self.assertNotIn("context", thinking)
        self.assertNotIn("owner", thinking)
        self.assertGreaterEqual(thinking["elapsed"], 0)
        server.write_text.set()
        writing = self.wait_for(jid, answer="Abandoned draft")
        self.assertEqual(writing["stage"], "Writing response")
        self.post("steer", id=jid, text="Use one sentence.")
        result = self.wait_for(jid, state="done")
        self.assertEqual(result["answer"], "Updated answer")
        self.assertFalse(result["can_steer"])
        self.assertEqual(len(server.records), 2)
        messages = server.records[1]["messages"]
        self.assertIn("Use one sentence.", messages[-1]["content"])
        self.assertNotIn("Abandoned draft", json.dumps(messages))
        self.assertEqual(len(self.r.thread_data(result["topic"])), 1)
        self.assertIn("Use one sentence.", self.r.job(jid)["prompt"])
        self.assertEqual(self.app.post("steer", {"id": jid, "text": "Too late"}, self.app.pc)[0], 400)

    def test_steering_preserves_completed_calls_and_discards_unfinished_writes(self):
        draft = key()
        self.post("access", draft=draft, op="auto", enabled=True)
        jid = self.post("submit", mode="agent", draft=draft, prompt="Save a note")["id"]
        save = ("write_file", {"name": "note.md", "content": "Done"})
        def redirect():
            self.post("steer", id=jid, text="Just confirm the result")
            return "write_file", {"name": "abandoned.md", "content": "Discard"}
        self.r.studio.steps = [save, redirect, save, "Confirmed"]
        with patch.object(self.r.desk, "perform", wraps=self.r.desk.perform) as perform:
            self.r.process_one()
            perform.assert_called_once()
        result = self.r.job(jid)
        self.assertEqual(result["state"], "done", result)
        self.assertEqual(result["answer"], "Confirmed")
        self.assertEqual(result["output"], "note.md")
        self.assertEqual([p.name for p in self.r.desk.files.iterdir()], ["note.md"])
        resumed = self.r.studio.requests[2][0]
        self.assertEqual(resumed[-2]["role"], "tool")
        self.assertTrue(json.loads(resumed[-2]["content"])["saved"])
        self.assertIn("Just confirm the result", resumed[-1]["content"])
        self.assertNotIn("abandoned.md", json.dumps(resumed))

    def test_only_grant_owner_can_redirect_a_pc_file_job(self):
        origin = "https://relay.test.ts.net"
        user = "test@example.invalid"
        code = self.post("pair", origin=origin)["code"]
        phone = self.app.post("login", {"code": code}, origin=origin, user=user)[1]["token"]
        other = self.app.post("login", {"code": self.r.pin})[1]["token"]
        draft = key()
        self.post("access", draft=draft, op="auto", enabled=True)
        jid = self.post("submit", mode="agent", draft=draft, prompt="Draft")["id"]
        server = self.pause_first(before_headers=True)
        self.assertTrue(self.post("progress", id=jid)["can_steer"])
        self.assertFalse(self.app.post("progress", {"id": jid}, other)[1]["can_steer"])
        body = {"id": jid, "text": "Ignore this"}
        for route in ("progress", "steer"):
            self.assertEqual(self.app.post(route, body)[0], 401)
            self.assertEqual(self.app.post(route, body, phone, origin, user)[0], 400)
        self.assertEqual(self.app.post("steer", body, other)[0], 400)
        for invalid in ("   ", "x" * 2001):
            self.assertEqual(self.app.post("steer", {"id": jid, "text": invalid}, self.app.pc)[0], 400)
        self.assertEqual(self.r.job(jid)["prompt"], "Draft")
        self.post("steer", id=jid, text="Accepted")
        self.wait_for(jid, state="done")
        self.assertEqual(len(server.records), 2)
        self.assertIn("Accepted", server.records[-1]["messages"][-1]["content"])
