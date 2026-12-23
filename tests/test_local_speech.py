"""Synthetic PCM and simulated failures only. Use tools.speech_probe for Windows."""
import base64
from io import BytesIO
import struct
import unittest
from unittest.mock import patch
import wave

import local_speech as speech
from tools import speech_probe


def _wav(samples=b"\xff\x03" * 16000, rate=16000):
    stream = BytesIO()
    with wave.open(stream, "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        out.writeframes(samples)
    return stream.getvalue()


def _extended(data):
    return (b"RIFF" + struct.pack("<I", len(data) - 6) + data[8:16] + struct.pack("<I", 18)
            + data[20:36] + b"\0\0" + data[36:])


class SpeechTests(unittest.TestCase):
    def test_plain_text_only_in_pipe(self):
        data = _wav()
        with patch.object(speech, "_isolated", return_value=(0, _extended(data))) as worker:
            text = ' "Hello & welcome"\n\tCafé. '
            self.assertEqual(speech.synthesize(text), data)
            payload = base64.b64encode('"Hello & welcome" Café.'.encode()) + b"\n"
            worker.assert_called_once_with(payload, None)

    def test_invalid_input_never_launches(self):
        with patch.object(speech, "_isolated") as worker:
            for text in ["", None, 1, b"hello", " \n\t ", "x" * (speech.MAX_TEXT + 1),
                         "x\x00y", "x\ud800", "left\u202e", '<audio src="file" />', "x>"]:
                with self.subTest(text=text), self.assertRaisesRegex(ValueError, "plain text"):
                    speech.synthesize(text)
            worker.assert_not_called()

    def test_rejects_duplicate_and_stopped_request(self):
        with patch.object(speech, "_isolated") as worker:
            with speech._busy, self.assertRaisesRegex(ValueError, "already"):
                speech.synthesize("hello")
            with self.assertRaisesRegex(InterruptedError, "stopped"):
                speech.synthesize("hello", cancelled=lambda: True)
            worker.assert_not_called()

    def test_stop_discards_ready_result(self):
        flags = iter([False, True])
        with patch.object(speech, "_isolated", return_value=(0, _wav())):
            with self.assertRaisesRegex(InterruptedError, "stopped"):
                speech.synthesize("hello", cancelled=lambda: next(flags))
            self.assertEqual(speech.synthesize("x" * speech.MAX_TEXT), _wav())

    def test_failure_releases_lock_and_keeps_diagnostics_private(self):
        for error, expected in [(OSError, ValueError), (ValueError, ValueError),
                                (InterruptedError, InterruptedError), (TimeoutError, TimeoutError)]:
            with self.subTest(error=error), patch.object(speech, "_isolated", side_effect=error("private")):
                with self.assertRaises(expected) as failed:
                    speech.synthesize("hello")
                self.assertNotIn("private", str(failed.exception))
                self.assertFalse(speech._busy.locked())
        for output, message in [(b"voice", "unavailable"), (b"private", "unavailable"),
                                (b"synthesis\r\n", "shorter")]:
            with patch.object(speech, "_isolated", return_value=(1, output)):
                with self.assertRaisesRegex(ValueError, message) as failed:
                    speech.synthesize("hello")
                self.assertNotIn("private", str(failed.exception))

    def test_rejects_non_pcm_malformed_oversized_or_quiet_results(self):
        valid = _wav()
        longfmt = _extended(valid)
        cases = [b"", valid[:-2], valid + b"tail", _wav(rate=44100),
                 valid[:20] + b"\x03" + valid[21:], valid[:22] + b"\x02" + valid[23:],
                 valid[:36] + b"LIST" + valid[40:], longfmt[:36] + b"\x01" + longfmt[37:],
                 _wav(b"\xff\x03" * 500), _wav(b"\xff" * 3201), _wav(b"\x00" * 3200),
                 _wav(b"\xff\x03" * (speech.MAX_PCM // 2 + 1))]
        for index, output in enumerate(cases):
            with self.subTest(index=index), patch.object(speech, "_isolated", return_value=(0, output)):
                with self.assertRaises(ValueError):
                    speech.synthesize("hello")

    def test_probe_only_decodes_explicitly_and_retains_no_audio(self):
        data = _wav()
        with (patch.object(speech, "synthesize", return_value=data) as voice,
              patch.object(speech_probe, "_recognize") as check, patch("builtins.print")):
            speech_probe.main()
            voice.assert_called_once_with("Use 0.9 kilograms at 20 dollars a kilo")
            check.assert_not_called()
            speech_probe.main(roundtrip=True)
            check.assert_called_once_with(data[44:])
        self.assertTrue(speech_probe._matches("Use 0.9 kilograms at $20 a kilo."))
        self.assertFalse(speech_probe._matches("Use 9 kilograms at $20 a kilo."))
        self.assertFalse(speech_probe._matches("Use 0.9 kilograms at $12 a kilo."))


if __name__ == "__main__":
    unittest.main()
