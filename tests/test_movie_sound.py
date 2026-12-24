"""Simulate the Sound plugin. No subprocess, credentials, internet connection or GPU."""
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import movie_plan
import movie_sound as sound
from tests.test_movie_plan import _DIRECTION
from tests.test_movie_edit import wav


def recording(name="sample"):
    return {"content": [
        dict(type="resource_link", name=name+".wav", mimeType="audio/wav"),
        dict(type="resource_link", name=name+".dat", mimeType="application/octet-stream"),
        dict(type="text", text="Task ID: audiogen_0011223344556677"+name)]}


class MovieSoundTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        direction = movie_plan._direction(deepcopy(_DIRECTION))
        self.movie = dict(direction=direction, plan=direction["plan"])
        self.guard = mock.Mock()
        self.save = mock.Mock()
        self.invoke = mock.Mock(side_effect=[recording("voice"), recording("music")])
        self.connect = self.enterContext(mock.patch("movie_sound._connection", return_value=nullcontext(self.invoke)))
        self.mix = self.enterContext(mock.patch("movie_edit.mix"))
        self.stage = mock.Mock()
        self.stopped = lambda: False

    def create(self, name="attempt"):
        root = self.root/name
        root.mkdir()
        return sound.create("python", root, self.movie, self.save, self.guard, self.stage, self.stopped,
                            archive=self.root/"archive")

    def take(self, row):
        return sound._take(self.invoke, "sound.generate_audio", dict(seconds=30), row, self.save, self.guard)

    def test_send_only_voice_and_instrumental_briefs_and_bind_both_files(self):
        with mock.patch.object(sound, "_download", side_effect=[wav(), b"one", wav(), b"two"]):
            path = self.create()
        self.assertEqual(path, self.root/"attempt"/"soundtrack.wav")
        voice, music = [call.args for call in self.invoke.call_args_list]
        self.assertEqual([voice[0], music[0]], ["sound.extend_audio", "sound.generate_audio"])
        self.assertTrue(voice[1]["voice_id"].startswith("voice_vc_"))
        lines = voice[1]["transcript"]
        self.assertEqual([row["text"] for row in lines], _DIRECTION["narration"])
        self.assertTrue(0 < lines[0]["start"] < lines[-1]["end"] < 25)
        self.assertEqual(voice[1]["seconds"], music[1]["seconds"])
        self.assertIn(_DIRECTION["music"], music[1]["caption"]["description"])
        self.assertNotIn(_DIRECTION["premise"], str(self.invoke.call_args_list))
        self.assertNotIn(_DIRECTION["title"], str(self.invoke.call_args_list))
        self.assertEqual((self.root/"archive"/"music.dat").read_bytes(), b"two")
        self.assertEqual((self.root/"archive"/"voice.wav").read_bytes(), wav())
        self.mix.assert_called_once()
        self.create("local")
        self.assertEqual(self.invoke.call_count, 2)
        self.assertEqual((self.root/"local"/"music.dat").read_bytes(), b"two")
        (self.root/"archive"/"music.wav").unlink()
        (self.root/"archive"/"voice.wav").unlink()
        self.invoke.side_effect = [recording("voice"), recording("music")]
        with mock.patch.object(sound, "_download", side_effect=[wav(), b"one", wav(), b"two"]):
            self.create("again")
        for call in self.invoke.call_args_list[2:]:
            self.assertEqual(call.args[0], "sound.get_audio_result")
            self.assertEqual(set(call.args[1]), {"task_id"})

    def test_interrupted_edit_uses_bound_takes_and_detects_tampering(self):
        self.mix.side_effect = ValueError("codec failed")
        with mock.patch.object(sound, "_download", side_effect=[wav(), b"one", wav(), b"two"]):
            with self.assertRaisesRegex(ValueError,"codec failed"):
                self.create()
        self.mix.side_effect = None
        self.create("resume")
        (self.root/"archive"/"voice.wav").write_bytes(b"unrelated")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.create("changed")
        self.assertEqual(self.invoke.call_count, 2)
        self.assertEqual(self.mix.call_count, 2)

    def test_lost_request_and_blocked_receipt_do_not_resubmit(self):
        row = {}
        self.invoke.side_effect = OSError("disconnected")
        with self.assertRaises(OSError):
            self.take(row)
        with self.assertRaisesRegex(ValueError,"will not submit"):
            self.take(row)
        self.invoke.assert_called_once()
        row = {}
        self.invoke.side_effect = [dict(isError=True, content=[dict(type="text", text="moderation_blocked")])]
        with self.assertRaisesRegex(ValueError,"blocked"):
            self.take(row)
        with self.assertRaisesRegex(ValueError,"will not submit"):
            self.take(row)
        self.assertEqual(self.invoke.call_count, 2)

    def test_pending_and_unknown_poll_existing_id_only(self):
        for status in ("pending", "unknown"):
            pending = dict(content=[dict(type="text", text="Task ID: audiogen_0011223344556677sample")],
                           structuredContent=dict(status=status, retry_after_seconds=2))
            self.invoke.side_effect = [pending, recording()]
            with mock.patch.object(sound.time, "monotonic", side_effect=range(0,100,5)):
                self.assertEqual(len(self.take({})), 2)
            self.assertEqual(self.invoke.call_args.args, ("sound.get_audio_result",
                                                        dict(task_id="audiogen_0011223344556677sample")))

    def test_confirmation_only_reuses_original_receipt_once(self):
        saved = dict(content=[dict(type="text", text="Task ID: audiogen_0011223344556677sample unconfirmed")])
        self.invoke.side_effect = [saved, saved]
        with self.assertRaisesRegex(ValueError, "will not submit"):
            self.take({})
        self.assertEqual(self.invoke.call_count, 2)
        self.assertEqual(self.invoke.call_args.args[1]["retry_task_id"],"audiogen_0011223344556677sample")

    def test_changed_receipt_or_changed_bytes_prevents_mix(self):
        row = {}
        self.take(row)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.take(row)
        with mock.patch.object(sound, "_download", side_effect=[wav(), b"one"]):
            with self.assertRaisesRegex(ValueError, "changed"):
                sound._recording(recording()["content"][:2], {".dat":"0"*64}, self.root/"voice", self.guard)
        self.mix.assert_not_called()

    def test_malformed_or_unsafe_download_never_opens_a_url(self):
        with mock.patch.object(sound,"build_opener") as build:
            for url in ["file:///test.wav", "http://audio.oaiusercontent.com/x", "https://127.0.0.1",
                        "https://audio.oaiusercontent.com.evil.invalid/x", "https://abc@audio.oaiusercontent.com/x"]:
                with self.assertRaises(ValueError):
                    sound._download(dict(_meta={"openai/downloadUrl":url}, size=5), self.guard)
            with self.assertRaises(ValueError):
                sound._download(dict(_meta={"openai/downloadUrl":"https://audio.oaiusercontent.com/x"},
                                     size=sound.SIZES+1), self.guard)
            build.assert_not_called()

    def test_stop_prevents_first_tool_call_and_args_cannot_select_another_tool(self):
        self.guard.side_effect = ValueError("stopped")
        with self.assertRaisesRegex(ValueError,"stopped"):
            self.create()
        self.connect.assert_not_called()
        self.invoke.assert_not_called()
        self.assertEqual(sound._TOOLS, ("sound.extend_audio","sound.generate_audio","sound.get_audio_result"))
