"""Synthetic PCM and simulated failures only. Use tools.speech_probe for Windows."""
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
import struct
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch
import wave

import local_speech as speech
import speech as dictation
from gpu_queue import GPUQueue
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


class DictationTests(unittest.TestCase):
    def setUp(self):
        speech._faster_whisper.cache_clear()
        self.addCleanup(speech._faster_whisper.cache_clear)
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.directory = self.root / "faster-whisper-base.en"
        self.directory.mkdir()
        (self.directory / "tokenizer.json").touch()
        (self.directory / "model.bin").touch()
        self.enterContext(patch.object(speech, "_MODEL_DIR", self.root))
        self.whisper = Mock()
        self.cuda = Mock(return_value=1)
        self.modules = {
            "faster_whisper": self.whisper,
            "ctranslate2": SimpleNamespace(get_cuda_device_count=self.cuda),
        }
        self.load = self.enterContext(patch.object(speech, "import_module",
                                                   side_effect=self.modules.__getitem__))
        self.model = self.whisper.WhisperModel.return_value
        self.model.transcribe.return_value = (iter([SimpleNamespace(text=" Hello ")]), None)
        self.legacy_original = dictation._recognizer.__wrapped__
        self.legacy = self.enterContext(patch.object(dictation, "_recognizer"))
        self.legacy.return_value.transcribe.return_value = [SimpleNamespace(text=" Legacy ")]
        self.pcm = b"\xff\x03" * 4000

    def test_cuda_holds_queue_through_decode_and_unload(self):
        queue = GPUQueue()
        waiting = Event()
        order = []
        self.model.model.unload_model.side_effect = lambda: order.append("unload")

        def heavy_job():
            with queue.reserve("render", "comfy", stage=lambda _: waiting.set(), timeout=2):
                order.append("render")

        with ThreadPoolExecutor(max_workers=1) as pool:
            def segments():
                self.assertEqual(queue.status()["kind"], "dictation")
                pool.submit(heavy_job)
                if not waiting.wait(2):
                    raise RuntimeError("Render did not wait for GPU dictation")
                yield SimpleNamespace(text=" Hello ")

            self.model.transcribe.return_value = (segments(), None)
            self.assertEqual(dictation.transcribe(self.pcm), "Hello")
        self.assertEqual(order, ["unload", "render"])
        self.whisper.WhisperModel.assert_called_once_with(
            str(self.directory), device="cuda", compute_type="float16", local_files_only=True,
        )
        self.legacy.assert_not_called()

    def test_uses_cpu_without_cuda_or_while_gpu_is_busy_or_paused(self):
        queue = GPUQueue()
        self.addCleanup(queue.close)
        for state, devices, slot in (("no CUDA", 0, nullcontext()),
                                     ("chat", 1, queue.reserve("chat", "chat")),
                                     ("paused", 1, nullcontext())):
            with self.subTest(state=state), slot:
                queue.set_paused(state == "paused")
                self.cuda.return_value = devices
                self.model.transcribe.return_value = ([SimpleNamespace(text=" Hello ")], None)
                self.assertEqual(dictation.transcribe(self.pcm), "Hello")
                self.whisper.WhisperModel.assert_called_with(
                    str(self.directory), device="cpu", compute_type="int8", local_files_only=True,
                )
        self.model.model.unload_model.assert_not_called()
        self.legacy.assert_not_called()

    def test_cuda_initialization_failure_retries_on_cpu_after_releasing_gpu(self):
        queue = GPUQueue()

        def model_for_device(*args, device, **kwargs):
            if device == "cuda":
                self.assertEqual(queue.status()["kind"], "dictation")
                raise RuntimeError("cublas DLL is missing")
            with queue.reserve("chat", "chat", blocking=False):
                return self.model

        self.whisper.WhisperModel.side_effect = model_for_device
        with self.assertLogs(speech.__name__, level="WARNING") as logs:
            self.assertEqual(dictation.transcribe(self.pcm), "Hello")
        self.assertIn("cublas DLL is missing", logs.output[0])
        self.assertEqual(self.whisper.WhisperModel.call_args_list, [
            call(str(self.directory), device="cuda", compute_type="float16", local_files_only=True),
            call(str(self.directory), device="cpu", compute_type="int8", local_files_only=True),
        ])
        self.legacy.assert_not_called()

    def test_cuda_probe_failure_still_uses_cpu(self):
        self.cuda.side_effect = OSError("CUDA driver could not load")
        with self.assertLogs(speech.__name__, level="WARNING"):
            self.assertEqual(dictation.transcribe(self.pcm), "Hello")
        self.whisper.WhisperModel.assert_called_once_with(
            str(self.directory), device="cpu", compute_type="int8", local_files_only=True,
        )
        self.legacy.assert_not_called()

    def test_lazy_cuda_and_cpu_failures_use_whisper_cpp(self):
        def failing_segments():
            yield SimpleNamespace(text="Partial")
            raise RuntimeError("cuDNN DLL is missing")

        cpu = Mock()
        cpu.transcribe.side_effect = RuntimeError("CPU decoder failed")
        self.model.transcribe.return_value = (failing_segments(), None)
        self.whisper.WhisperModel.side_effect = [self.model, cpu]
        with self.assertLogs(speech.__name__, level="WARNING"):
            self.assertEqual(dictation.transcribe(self.pcm), "Legacy")
        self.model.model.unload_model.assert_called_once_with()
        cpu.transcribe.assert_called_once()
        self.legacy.return_value.transcribe.assert_called_once()

    def test_missing_local_weights_use_legacy_without_downloading(self):
        (self.directory / "tokenizer.json").unlink()
        (self.directory / "model.bin").unlink()
        self.directory.rmdir()
        self.whisper.utils.download_model.side_effect = FileNotFoundError("cache is empty")
        with self.assertLogs(dictation.__name__, level="DEBUG") as logs:
            self.assertEqual(dictation.transcribe(self.pcm), "Legacy")
        self.assertIn("local model base.en unavailable", logs.output[0])
        self.whisper.utils.download_model.assert_called_once_with("base.en", local_files_only=True)
        self.whisper.WhisperModel.assert_not_called()

    def test_missing_files_and_native_errors_are_reported(self):
        (self.directory / "model.bin").unlink()
        self.legacy.side_effect = ImportError("DLL load failed while importing _pywhispercpp")
        with self.assertLogs(dictation.__name__, level="WARNING") as logs:
            with self.assertRaises(ValueError) as error:
                dictation.transcribe(self.pcm)
        for detail in ("DLL load failed while importing _pywhispercpp", "missing model.bin"):
            self.assertIn(detail, str(error.exception))
            self.assertIn(detail, logs.output[0])
        self.whisper.WhisperModel.assert_not_called()

    def test_missing_whisper_cpp_model_is_reported_without_importing_backend(self):
        with patch.object(dictation, "MODEL", self.root / dictation.MODEL.name):
            with self.assertRaisesRegex(ValueError, "ggml-small.en-q5_1.bin in Relay's AI Model"):
                self.legacy_original()

    def test_missing_package_tries_offline_install_once_and_imports_again(self):
        (self.root / "wheels").mkdir()
        missing = ModuleNotFoundError(name="faster_whisper")
        self.load.side_effect = [missing, self.whisper, self.modules["ctranslate2"]]
        with patch.object(speech.subprocess, "run") as install:
            self.assertEqual(dictation.transcribe(self.pcm), "Hello")
            self.assertEqual(speech._faster_whisper(), (self.whisper, ""))
        install.assert_called_once()
        args = install.call_args.args[0]
        self.assertIn("--no-index", args)
        self.assertIn(str(self.root / "wheels"), args)
        self.assertEqual([call.args[0] for call in self.load.call_args_list],
                         ["faster_whisper", "faster_whisper", "ctranslate2"])

    def test_install_timeout_uses_legacy_and_does_not_reinstall_next_request(self):
        (self.root / "wheels").mkdir()
        self.load.side_effect = ModuleNotFoundError(name="faster_whisper")
        with patch.object(speech.subprocess, "run", side_effect=TimeoutExpired("pip", 30)) as install:
            self.assertEqual(dictation.transcribe(self.pcm), "Legacy")
            self.assertEqual(dictation.transcribe(self.pcm), "Legacy")
        install.assert_called_once()


if __name__ == "__main__":
    unittest.main()
