"""Exercise dictation over loopback without a microphone or speech model."""
from contextlib import closing
from http.client import HTTPConnection
import json
import struct
from unittest import TestCase, mock

import speech
from tests import test_relay
from relay import LOCAL


# Mono signed 16-bit little-endian audio at 16 kHz. No real recording needed.
PCM = struct.pack("<hhhh", 0, 9000, 0, -9000) * 4000


class DictationTests(TestCase):
    def setUp(self):
        # Reuse the live server and temporary Relay database, not the test methods.
        self.live = test_relay.HTTPTests()
        self.addCleanup(self.live.doCleanups)
        self.live.setUp()

    def post_audio(self, raw, token, content_type="application/octet-stream",
                   origin=LOCAL, user=""):
        headers = {"Content-Type": content_type, "X-Relay": "1",
                   "Origin": origin, "Host": origin.split("://")[1]}
        if token:
            headers["Authorization"] = "Bearer " + token
        if user:
            headers["Tailscale-User-Login"] = user
        with closing(HTTPConnection("127.0.0.1", self.live.port, timeout=5)) as conn:
            conn.request("POST", "/api/transcribe", raw, headers)
            res = conn.getresponse()
            return res.status, json.loads(res.read())

    def test_microphone_permission_is_local_to_page_origin(self):
        with closing(HTTPConnection("127.0.0.1", self.live.port, timeout=5)) as conn:
            conn.request("GET", "/", headers={"Host":LOCAL.split("://")[1]})
            res = conn.getresponse()
            self.assertEqual(res.status, 200)
            policy = {p.strip() for p in res.getheader("Permissions-Policy", "").split(",")}
            self.assertIn("microphone=(self)", policy)
            self.assertIn("camera=()", policy)
            self.assertIn("geolocation=()", policy)
            res.read()

    def test_returns_draft_without_storing_audio_or_submitting_a_task(self):
        text = "Please write a shopping list."
        with mock.patch("relay.transcribe", return_value=text) as transcribe:
            self.assertEqual(self.post_audio(PCM, self.live.pc), (200, {"text": text}))
            transcribe.assert_called_once_with(PCM)
        self.assertEqual(list(self.live.r.desk.files.iterdir()), [])
        self.assertEqual(self.live.r.home(True)["items"], [])

    def test_only_authenticated_binary_requests_within_limit_reach_recognizer(self):
        with mock.patch("relay.transcribe", return_value="unexpected") as transcribe:
            self.assertEqual(self.post_audio(PCM, "")[0], 401)
            self.assertEqual(self.post_audio(PCM, "expired")[0], 401)
            for mime in ("application/json", "audio/webm", "text/plain"):
                with self.subTest(content_type=mime):
                    self.assertEqual(self.post_audio(PCM, self.live.pc, mime)[0], 400)
            self.assertEqual(self.post_audio(PCM * 120 + b"\0\0", self.live.pc)[0], 400)
            transcribe.assert_not_called()

    def test_paired_device_session_is_scoped_to_its_identity(self):
        origin = "https://relay.demo-network.ts.net"
        user = "owner@example.invalid"
        code = self.live.post("pair", {"origin": origin}, self.live.pc)[1]["code"]
        token = self.live.post("login", {"code": code}, origin=origin, user=user)[1]["token"]
        with mock.patch("relay.transcribe", return_value="Hello") as transcribe:
            status, reply = self.post_audio(PCM, token, origin=origin, user=user)
            self.assertEqual((status, reply), (200, {"text": "Hello"}))
            self.assertEqual(self.post_audio(PCM, token, origin=origin, user="other@example.invalid")[0], 401)
            self.assertEqual(self.post_audio(PCM, self.live.pc, origin=origin, user=user)[0], 401)
            transcribe.assert_called_once_with(PCM)


class AudioValidationTests(TestCase):
    @mock.patch("speech._recognizer")
    def test_rejects_invalid_buffers_before_recognition(self, recognizer):
        invalid = {"empty": b"", "short": PCM[:7998], "odd": PCM[:8001],
                   "silent": bytes(32000), "long": PCM * 120 + b"\0\0"}
        for label, raw in invalid.items():
            with self.subTest(case=label), self.assertRaises(ValueError):
                speech.transcribe(raw)
        recognizer.assert_not_called()

    @mock.patch("speech._recognizer")
    def test_duration_boundaries_and_signed_little_endian_samples(self, recognizer):
        decode = recognizer.return_value.transcribe
        decode.return_value = [mock.Mock(text=" First. "), mock.Mock(text=" Second. ")]
        for raw in (PCM[:8000], PCM * 120):
            with self.subTest(byte_count=len(raw)):
                self.assertEqual(speech.transcribe(raw), "First. Second.")
                samples = decode.call_args.args[0]
                self.assertEqual(len(samples), len(raw) // 2)
                self.assertEqual(list(samples[:4]), [0, 9000/32768, 0, -9000/32768])
