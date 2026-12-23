"""In-memory PC and paired routes. No playback, device input or model calls."""
import asyncio
import json
from unittest import TestCase, mock
from relay import LOCAL
from tests import test_project_boundaries as boundaries
import text_ratios


class MediaTests(TestCase):
    def setUp(self):
        self.client = boundaries.ProjectBoundaryTests()
        self.addCleanup(self.client.doCleanups)
        self.client.setUp()

    def call(self, path="/", pc=True, payload=None):
        origin = LOCAL if pc else boundaries.ORIGIN
        headers = {"host":origin.split("//")[1], "origin":origin, "x-relay":"1",
                   "authorization":"Bearer " + self.client.tokens["pc" if pc else "first"],
                   "content-type":"application/json"}
        if not pc:
            headers["tailscale-user-login"] = boundaries.USER
        scope = dict(type="http", http_version="1.1", method="GET" if payload is None else "POST",
                     scheme=origin.split(":")[0],path=path, query_string=b"",
                     headers=[(k.encode(), v.encode()) for k,v in headers.items()])
        messages = []
        sent = False

        async def receive():
            nonlocal sent
            if sent:
                await asyncio.Future()
            sent = True
            return dict(type="http.request",body=json.dumps(payload).encode(),more_body=False)

        async def send(message):
            messages.append(message)
        self.client.runner.run(self.client.app(scope,receive,send))
        return messages[0]["status"], dict(messages[0]["headers"]), messages[1]["body"]

    def test_media_is_limited_to_local_pc_app(self):
        for path, pc in [("/",True),("/",False),("/local-form",True),("/app.js",True)]:
            status, headers, _ = self.call(path,pc)
            self.assertEqual(status,200)
            permitted = pc and path=="/"
            self.assertEqual(b"media-src blob:" in headers[b"content-security-policy"], permitted)
            self.assertEqual(b"microphone=(self)" in headers[b"permissions-policy"], path=="/")
            self.assertIn(b"camera=()",headers[b"permissions-policy"])
            self.assertEqual(headers[b"cache-control"],b"no-store")
        self.assertEqual(self.call("/local-form",False)[0],400)

    def test_paired_client_retains_dictation_but_not_read_aloud(self):
        status, _, body = self.call("/api/speak",False,{})
        self.assertEqual(status,400)
        self.assertIn(b"on the PC",body)
        self.assertNotIn(b"media-src blob:",self.call("/",False)[1][b"content-security-policy"])

    @mock.patch("local_speech.synthesize",return_value=b"RIFF"+bytes(64))
    def test_speak_serves_own_finished_reply(self, worker):
        c = self.client
        job = c.api("pc","submit",data={"prompt":"Sample question"})
        c.r.update(job["id"],state="done",answer="Sample response")
        row, = c.api("pc","thread",data={"topic":job["topic"]})["messages"]
        self.assertTrue(row["canSpeak"])
        status, headers, body = self.call("/api/speak",payload=dict(id=row["id"]))
        self.assertEqual(status,200,body)
        self.assertEqual(headers[b"content-type"],b"audio/wav")
        self.assertEqual(body,worker.return_value)
        self.assertEqual(worker.call_args.args,("Sample response",))

    def test_spoken_price_needs_both_units_and_whole_prompt(self):
        for phrase in ("Use 0.9 kilograms at $20 a kilo.", "Use 0.9 kg at 20 dollars a kilo",
                       "Use zero point nine kilograms at twenty dollars a kilo"):
            self.assertIn("$18.00",text_ratios.calculate(phrase))
        for phrase in ("Use 0.9 kilograms at 20", "Use 0.9 at $20 a kilo",
                       "Use 0.9 kilograms at $20 a kilo. Buy it.", "Use 0.9 kilograms at $20 a pound"):
            self.assertIsNone(text_ratios.calculate(phrase))
