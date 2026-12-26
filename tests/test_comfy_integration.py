"""In-process ASGI, scripted generation and in-memory ComfyUI replies only."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
from unittest import TestCase, mock

from relay import LOCAL, Relay, digest, make_app
from tests.test_access import ScriptedStudio
from tests.test_comfy_jobs import PNG, PROMPT, PROMPT_ID, WORKFLOW, Reply


PHONE = "https://relay.test-network.ts.net"
USER = "synthetic@example.invalid"


class ComfyIntegrationTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.runner = self.enterContext(asyncio.Runner())
        self.enterContext(mock.patch.dict(os.environ, RELAY_OFFLINE="0", RELAY_COMFY_PORT="8193"))
        for module in ("model",):
            self.enterContext(mock.patch(module + ".HTTPConnection", side_effect=AssertionError("Unexpected HTTP")))
        for module in ("comfy_jobs", "comfy_receipts"):
            self.enterContext(mock.patch(module + ".HTTPConnection", side_effect=self.connection))
        self.model = ScriptedStudio()
        self.restart()
        self.addCleanup(lambda: self.core.close())
        self.tokens = {name: self.core.login("desktop", self.core.pin)["token"] for name in ("pc", "other")}
        self.core.ticket = dict(origin=PHONE, code="1234567890", end=time.time() + 60)
        self.tokens["phone"] = self.core.login(PHONE + "|" + digest(USER), "1234567890")["token"]
        self.flow = self.core.desk.flows / "example.json"
        self.flow.write_text(json.dumps(WORKFLOW), encoding="utf-8")
        self.calls, self.after_post = [], None

    def restart(self, offline=False):
        if hasattr(self, "core"):
            self.core.close()
        os.environ["RELAY_OFFLINE"] = "1" if offline else "0"
        self.core = Relay(self.root, self.model)
        self.core.persist("model", "synthetic")
        self.app = make_app(self.core)

    async def request(self, client, route, data):
        origin = PHONE if client == "phone" else LOCAL
        headers = {"host": origin.split("//")[1], "origin": origin, "x-relay": "1",
                   "content-type": "application/json", "authorization": "Bearer " + self.tokens[client]}
        if client == "phone":
            headers["tailscale-user-login"] = USER
        scope = dict(type="http", http_version="1.1", scheme=origin.split(":")[0], method="POST",
                     headers=[(key.encode(), value.encode()) for key, value in headers.items()],
                     path="/api/" + route, query_string=b"")
        messages = []
        async def receive():
            return dict(type="http.request", body=json.dumps(data).encode(), more_body=False)
        async def send(message):
            messages.append(message)
        await self.app(scope, receive, send)
        status = messages[0]["status"]
        raw = b"".join(m.get("body", b"") for m in messages[1:])
        return status, raw if route == "download" and status == 200 else json.loads(raw)

    def api(self, route, client="pc", expected=200, **data):
        status, reply = self.runner.run(self.request(client, route, data))
        self.assertEqual(status, expected, (client, route, reply))
        return reply

    def connection(self, host, port, timeout):
        self.assertEqual((host, port), ("127.0.0.1", 8193))
        conn = mock.Mock()
        def request(method, path, body=None, headers=None):
            self.calls.append((method, path))
            self.assertFalse(self.core.lock._is_owned())
            self.assertTrue(self.core.gpu.status()["busy"])
            if method == "POST":
                self.assertEqual(path, "/prompt")
                self.graph = json.loads(body)["prompt"]
                self.assertEqual(self.graph["1"]["inputs"]["text"], PROMPT)
                if self.after_post:
                    self.after_post()
                conn.getresponse.return_value = Reply({"prompt_id": PROMPT_ID})
            elif path == "/history/" + PROMPT_ID:
                conn.getresponse.return_value = Reply({PROMPT_ID: {
                    "prompt": [0, PROMPT_ID, self.graph],
                    "status": {"status_str": "success", "completed": True},
                    "outputs": {"9": {"images": [{"filename": "image.png", "type": "output", "subfolder": ""}]}},
                }})
            else:
                self.assertEqual((method, path), ("GET", "/view?filename=image.png&subfolder=&type=output"))
                conn.getresponse.return_value = Reply(PNG)
        conn.request.side_effect = request
        return conn

    def review(self, mode="comfy"):
        self.model.steps.append(PROMPT if mode == "comfy" else ("comfy", dict(workflow=self.flow.name, prompt=PROMPT)))
        data = dict(prompt="Render a sample with ComfyUI.", mode=mode, requestId="d" * 32)
        if mode == "comfy":
            data["option"] = self.flow.name
        req = self.api("submit", **data)
        self.assertEqual(self.api("submit", **data), req)
        self.assertTrue(self.core.process_one())
        row = self.message(req)
        self.assertEqual(row["state"], "review", row["error"])
        self.assertEqual(row["plan"]["kind"], "comfy")
        self.assertFalse(row.get("comfyReceipt"))
        self.assertEqual(self.calls, [])
        return req

    def message(self, req):
        return self.api("thread", topic=req["topic"])["messages"][-1]

    def approve(self, req):
        self.api("action", action="approve", id=req["id"])
        self.assertEqual(self.calls, [])
        row = self.message(req)
        self.assertEqual(row["state"], "queued")
        self.assertEqual(row["comfyReceipt"]["state"], "approved")
        self.assertIsNone(row["output"])

    def test_one_review_one_queued_worker_one_download_with_pc_only_receipt(self):
        req = self.review()
        for client in ("other", "phone"):
            self.api("action", client, 400, action="approve", id=req["id"])
        self.approve(req)
        self.api("action", expected=400, action="approve", id=req["id"])
        self.assertTrue(self.core.process_one())
        self.assertFalse(self.core.process_one())
        row = self.message(req)
        self.assertEqual(row["state"], "done", row["error"])
        receipt = row["comfyReceipt"]
        self.assertEqual((receipt["state"], receipt["promptId"]), ("saved", PROMPT_ID))
        self.assertEqual(receipt["seed"], str(2**63 + 7))
        self.assertEqual(receipt["workflowVersion"], sha256(self.flow.read_bytes()).hexdigest())
        self.assertEqual(row["output"], receipt["output"])
        self.assertNotIn("actor", receipt)
        self.assertNotIn("port", receipt)
        self.assertEqual(self.api("download", name=row["output"]), PNG)
        self.api("action", expected=400, action="retry", id=req["id"])
        self.api("thread", "phone", 400, topic=req["topic"])
        self.api("download", "phone", 400, name=row["output"])
        phone = self.api("home", "phone")
        self.assertEqual(phone["files"], [])
        self.assertNotIn(PROMPT_ID, str(phone))
        self.assertEqual([method for method, _ in self.calls], ["POST", "GET", "GET"])
        self.assertEqual(len(self.model.requests), 1)
        self.assertFalse(self.core.gpu.status()["busy"])

    def test_stop_during_agent_render_ack_then_offline_and_explicit_same_id_recheck(self):
        req = self.review("agent")
        self.approve(req)
        posted, release = Event(), Event()
        def pause():
            posted.set()
            self.assertTrue(release.wait(5))
        self.after_post = pause
        with ThreadPoolExecutor(max_workers=1) as pool:
            worker = pool.submit(self.core.process_one)
            try:
                self.assertTrue(posted.wait(3))
                self.assertTrue(self.core.gpu.status()["busy"])
                self.api("action", action="cancel", id=req["id"])
            finally:
                release.set()
            self.assertTrue(worker.result(timeout=5))
        self.assertFalse(self.core.gpu.status()["busy"])
        stopped = self.message(req)
        self.assertEqual(stopped["state"], "cancelled")
        self.assertTrue(stopped["comfyReceipt"]["canRecheck"])
        self.assertEqual(stopped["comfyReceipt"]["promptId"], PROMPT_ID)
        self.assertEqual(self.core.desk.listing(), [])
        self.restart(offline=True)
        self.api("action", expected=400, action="retry", id=req["id"])
        self.api("submit", expected=400, mode="comfy", prompt="Render", option=self.flow.name)
        self.assertFalse(self.core.process_one())
        self.restart()
        self.assertFalse(self.core.process_one())
        self.api("action", "other", 400, action="retry", id=req["id"])
        self.api("action", "phone", 400, action="retry", id=req["id"])
        self.assertEqual(self.calls, [("POST", "/prompt")])
        self.assertEqual(self.api("action", action="retry", id=req["id"]), req)
        self.api("action", expected=400, action="retry", id=req["id"])
        self.assertTrue(self.core.process_one())
        finished = self.message(req)
        self.assertEqual((finished["id"], finished["state"]), (req["id"], "done"))
        self.assertEqual(len(self.api("thread", topic=req["topic"])["messages"]), 1)
        self.assertEqual(len(self.core.desk.listing()), 1)
        self.assertEqual(len(self.model.requests), 1)
        self.assertEqual([method for method, _ in self.calls], ["POST", "GET", "GET"])

    def test_no_acknowledgment_never_creates_a_second_prompt_even_after_restart(self):
        req = self.review()
        self.approve(req)
        self.after_post = mock.Mock(side_effect=TimeoutError())
        self.assertTrue(self.core.process_one())
        self.assertFalse(self.core.gpu.status()["busy"])
        row = self.message(req)
        self.assertEqual(row["state"], "failed")
        self.assertEqual(row["comfyReceipt"]["state"], "unresolved")
        self.assertFalse(row["comfyReceipt"]["canRecheck"])
        self.assertFalse(row["output"])
        self.restart()
        self.api("action", expected=400, action="retry", id=req["id"])
        self.api("action", expected=400, action="approve", id=req["id"])
        self.assertFalse(self.core.process_one())
        self.assertEqual(self.calls, [("POST", "/prompt")])
        self.assertEqual(len(self.model.requests), 1)
        self.assertFalse(self.core.desk.listing())

    def test_decline_and_cancel_before_worker_leave_no_post_or_import(self):
        first = self.review()
        self.api("action", action="decline", id=first["id"])
        self.assertEqual(self.message(first)["state"], "cancelled")
        self.model.steps.append(PROMPT)
        second = self.api("submit", mode="comfy", option=self.flow.name, prompt="Another image")
        self.assertTrue(self.core.process_one())
        self.approve(second)
        self.api("action", action="cancel", id=second["id"])
        self.api("action", expected=400, action="retry", id=second["id"])
        self.assertFalse(self.core.process_one())
        self.assertEqual(self.calls, [])
        self.assertFalse(self.core.desk.listing())

    def test_chat_and_office_actions_keep_their_ordinary_paths(self):
        self.model.steps.append("Sample answer")
        chat = self.api("submit", mode="chat", prompt="Give an example")
        self.assertTrue(self.core.process_one())
        reply = self.message(chat)
        self.assertEqual((reply["state"], reply["answer"]), ("done", "Sample answer"))
        self.assertFalse(reply.get("comfyReceipt"))
        for mode, content in (("docx", "# Report\nA test."), ("xlsx", "Part,Count\nTray,2"),
                              ("pptx", "Sample\nFirst point\nSecond point")):
            with self.subTest(mode=mode):
                self.model.steps.append(content)
                req = self.api("submit", mode=mode, prompt="Prepare a sample", saveCopy=False)
                self.assertTrue(self.core.process_one())
                pending = self.message(req)
                self.assertEqual(pending["state"], "review", pending["error"])
                self.assertEqual(pending["plan"]["kind"], "write_file")
                self.api("action", action="approve", id=req["id"])
                done = self.message(req)
                self.assertEqual(done["state"], "done", done["error"])
                self.assertTrue(done["output"].endswith("." + mode))
                self.assertTrue(self.api("download", name=done["output"]).startswith(b"PK"))
                self.assertFalse(done.get("comfyReceipt"))
        self.assertFalse(self.core.gpu.status()["busy"])
        self.assertEqual(self.calls, [])

    def test_label_uses_only_the_literal_message_and_rechecks_the_template(self):
        sample=Path(__file__).resolve().parents[1]/"docs"/"samples"/"label-card.json"
        self.flow.write_bytes(sample.read_bytes())
        self.core.persist("model","")
        payload=dict(mode="comfy",option=self.flow.name,prompt="Label 7")
        req=self.api("submit",**payload)
        self.assertTrue(self.core.process_one())
        row=self.message(req)
        self.assertEqual(row["state"],"review")
        self.assertEqual(row["plan"]["content"],"Label 7")
        self.assertEqual(row["plan"]["node"],"5")
        self.approve(req)
        self.flow.write_bytes(sample.read_bytes()+b" ")
        self.assertTrue(self.core.process_one())
        self.assertEqual(self.message(req)["state"],"failed")
        self.assertEqual(self.model.requests,[])
        self.assertEqual(self.calls,[])
