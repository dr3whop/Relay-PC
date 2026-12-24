"""Script the Flash service without starting processes, using models or contacting a port."""
from io import BytesIO
import json
import os
from unittest import TestCase, mock
import wave

import ace_music as ace
from tests.test_movie_edit import wav


ID = "a"*32
SONG = "sessions/"+ID
CAPTION = "Test caption"
# One nonzero sample in silence exercises 24-bit conversion.
AUDIO = wav(bits=24, data=b"\x01\x02\x03"+bytes(48000*6-3))


class AdapterTests(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, RELAY_OFFLINE="0"))
        self.enterContext(mock.patch.object(ace, "_probe", (0, False)))
        self.enterContext(mock.patch("ace_music.time.sleep"))
        self.running = self.enterContext(mock.patch("ace_music._identity", return_value=True))
        self.launch = self.enterContext(mock.patch("ace_music._launch"))
        self.launch.return_value.poll.return_value = None
        self.options = None
        self.replies = {
            "service/config": {"model": "flash"},
            "info": {"readiness": "ready", "busy": False, "queued": []},
            "sessions": {"id": ID, "status": "running"},
            SONG: {"id": ID, "status": "complete"},
            SONG+"/wav": AUDIO,
            SONG+"/stop": {},
            "shutdown": {},
        }

        def request(path, body=None, **kwargs):
            if path == "sessions":
                self.options = body
            return self.replies[path]
        self.call = self.enterContext(mock.patch("ace_music._call", side_effect=request))

    def render(self, **kw):
        spec = dict(caption=CAPTION, seconds=30, lyrics="", stopped=lambda:False, stage=lambda _:None)
        return ace.generate(**dict(spec, **kw))

    def paths(self):
        return [item.args[0] for item in self.call.call_args_list]

    def test_existing_service_one_submission_preserves_words_and_seed(self):
        words = "First line\nSecond line"
        raw = self.render(lyrics=words, seed=9)
        self.assertEqual(self.options, dict(caption=CAPTION, lyrics=words, duration=30, max_duration=30, seed=9))
        self.assertEqual(self.paths(), ["service/config", "info", "sessions", SONG, SONG+"/wav"])
        self.launch.assert_not_called()
        self.assertEqual(len(raw), 192044)
        with wave.open(BytesIO(raw)) as reader:
            self.assertEqual(reader.getparams()[:4], (2, 2, 48000, 48000))
            self.assertEqual(reader.readframes(1), b"\x02\x03\0\0")

    def test_relay_managed_worker_is_released(self):
        self.running.side_effect = [False, False, True, True]
        self.render()
        self.assertEqual(self.options["lyrics"], "")
        self.launch.assert_called_once()
        self.assertEqual(self.paths()[-1], "shutdown")
        self.launch.return_value.wait.assert_called_once()

    def test_no_preflight_launch_and_no_offline_network_probe(self):
        self.running.return_value = False
        with mock.patch("ace_music._executable", return_value=None):
            with self.assertRaisesRegex(ValueError, "Set up ACE"):
                ace.preflight()
            self.assertFalse(ace.available())
        self.running.reset_mock()
        os.environ["RELAY_OFFLINE"] = "1"
        self.assertFalse(ace.available())
        with self.assertRaises(ValueError):
            self.render()
        self.running.assert_not_called()
        self.launch.assert_not_called()
        self.call.assert_not_called()

    def test_non_flash_and_busy_services_receive_no_prompt(self):
        for path, obj in (("service/config", {"model":"another"}), ("info", {"readiness":"failed"}),
                          ("info", {"readiness":"ready","busy":True})):
            with mock.patch.dict(self.replies, {path:obj}), self.assertRaises(ValueError):
                self.render()
        self.assertNotIn("sessions", self.paths())

    def test_cancel_stops_only_the_returned_song_and_never_downloads(self):
        with self.assertRaisesRegex(ValueError, "Stopped"):
            self.render(stopped=lambda:self.options is not None)
        self.assertEqual(self.paths()[-1], SONG+"/stop")
        self.assertNotIn(SONG+"/wav", self.paths())
        self.assertNotIn("shutdown", self.paths())

    def test_cleanup_waits_for_own_cancel_but_leaves_another_song_running(self):
        child = self.launch.return_value
        self.replies["info"] = dict(busy=True, running=["b"*32])
        ace._release(child, ID)
        self.assertNotIn("shutdown", self.paths())
        child.wait.assert_not_called()
        self.replies["info"] = dict(busy=True, running=[ID])
        ace._release(child, ID)
        self.assertEqual(self.paths()[-1], "shutdown")
        child.wait.assert_called_once()

    def test_untrusted_id_or_failed_session_cannot_be_exported(self):
        for path, invalid in (("sessions", {"id":"../info","status":"complete"}),
                              (SONG, {"id":"b"*32,"status":"complete"}),
                              (SONG, {"id":ID,"status":"failed"})):
            with mock.patch.dict(self.replies, {path:invalid}), self.assertRaises(ValueError):
                self.render()
        self.assertNotIn(SONG+"/wav", self.paths())

    def test_lost_submit_is_not_replayed(self):
        self.call.side_effect = [{"model":"flash"}, {"readiness":"ready"}, TimeoutError()]
        with self.assertRaisesRegex(ValueError, "could not finish"):
            self.render()
        self.assertEqual(self.paths().count("sessions"), 1)

    def test_reject_silence_wrong_rate_truncation_and_excess_duration(self):
        for raw in (wav(data=bytes(192000)), wav(rate=8000, data=bytes(192000)), AUDIO[:-1],
                    wav(data=b"\1"*192000*7), b""):
            with self.assertRaisesRegex(ValueError, "damaged"):
                ace._wav(raw, 5)


class TransportTests(TestCase):
    def test_fixed_loopback_utf8_no_redirects_and_bounded_response(self):
        with mock.patch("ace_music.HTTPConnection") as connection:
            conn = connection.return_value
            response = conn.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.length = None
            response.read.return_value = b'{"id":"test"}'
            self.assertEqual(ace._call("sessions", {"caption":"été"}), {"id":"test"})
            connection.assert_called_with("127.0.0.1", 23765, timeout=5)
            self.assertEqual(conn.request.call_args.args[:2], ("POST", "/api/sessions"))
            self.assertEqual(json.loads(conn.request.call_args.args[2]), {"caption":"été"})
            conn.close.assert_called_once()
            for status, length in ((302, None), (200, 600000)):
                response.status, response.length = status, length
                with self.assertRaises(ValueError):
                    ace._call("identity")
            self.assertEqual(response.read.call_count, 1)
            response.length = None
            response.read.return_value = b"[]"
            with self.assertRaises(ValueError):
                ace._call("identity")

    def test_identity_rejects_other_service(self):
        with mock.patch("ace_music._call", return_value={"service":"other"}):
            with self.assertRaisesRegex(ValueError, "Flash"):
                ace._identity()
