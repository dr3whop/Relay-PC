from copy import deepcopy
import math
from pathlib import Path
import struct
from subprocess import CalledProcessError, CompletedProcess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import wave

from audio_mastering import analyze_wav, integrated_loudness, master_audio
from comfy_workflow_manager import format_workflow_summary, inspect_workflow, patch_workflow


def node(class_type, **inputs):
    return {"class_type": class_type, "inputs": inputs}


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflow = {
            "10": node("CLIPTextEncode", text="misty hillside", clip=["1", 1]),
            "11": node("CLIPTextEncode", text="grain", clip=["1", 1]),
            "12": node("CLIPTextEncode", text="spare prompt"),
            "13": node("CLIPTextEncode", text="titled prompt"),
            "14": node("ConditioningSetArea", conditioning=["10", 0]),
            "20": node("KSampler", positive=["14", 0], negative=["11", 0],
                       seed=42, steps=20, cfg=7.0, sampler_name="euler",
                       scheduler="normal", latent_image=["30", 0]),
            "21": node("KSampler", positive=["10", 0], negative=["11", 0],
                       seed=["31", 0], steps=10, cfg=2.0),
            "30": node("EmptyLatentImage", width=512, height=768, batch_size=2),
            "31": node("PrimitiveInt", value=15),
            "32": node("EmptyLatentImage", width=["31", 0], height=256),
        }
        self.workflow["10"]["_meta"] = {"title": "Negative prompt"}
        self.workflow["13"]["_meta"] = {"title": "CLIP Text Encode (Positive Prompt)"}

    def test_inspection_follows_sampler_connections_and_falls_back_to_titles(self):
        summary = inspect_workflow(self.workflow)
        self.assertEqual(summary["prompts"], {
            "positive": {"10": "misty hillside", "13": "titled prompt"},
            "negative": {"11": "grain"},
            "unclassified": {"12": "spare prompt"},
        })
        self.assertEqual(summary["samplers"]["20"], {
            "seed": 42, "steps": 20, "cfg": 7.0, "sampler_name": "euler",
            "scheduler": "normal",
        })
        self.assertEqual(summary["latent_images"]["30"], {"width": 512, "height": 768, "batch_size": 2})
        summary["samplers"]["21"]["seed"][0] = "changed"
        self.assertEqual(self.workflow["21"]["inputs"]["seed"], ["31", 0])
        formatted = format_workflow_summary(self.workflow)
        for expected in ("Positive prompt [10]", "Negative prompt [11]",
                         "KSampler [20] seed=42", "EmptyLatentImage [30] width=512"):
            self.assertIn(expected, formatted)

    def test_patch_copies_workflow_and_preserves_graph_links(self):
        before = deepcopy(self.workflow)
        updated = patch_workflow(self.workflow, "sunny hillside", "", seed=0, steps=30,
                                 cfg=0, width=1024, height=576)
        self.assertEqual(updated["10"]["inputs"]["text"], "sunny hillside")
        self.assertEqual(updated["13"]["inputs"]["text"], "sunny hillside")
        self.assertEqual(updated["11"]["inputs"]["text"], "")
        self.assertEqual(updated["12"], self.workflow["12"])
        self.assertEqual(updated["20"]["inputs"], {
            "positive": ["14", 0], "negative": ["11", 0], "latent_image": ["30", 0],
            "seed": 0, "steps": 30, "cfg": 0, "sampler_name": "euler", "scheduler": "normal",
        })
        self.assertEqual(updated["21"]["inputs"]["seed"], ["31", 0])
        self.assertEqual(updated["21"]["inputs"]["steps"], 30)
        self.assertEqual(updated["30"]["inputs"], {"width": 1024, "height": 576, "batch_size": 2})
        self.assertEqual(updated["32"]["inputs"], {"width": ["31", 0], "height": 576})
        updated["10"]["inputs"]["clip"][0] = "changed"
        self.assertEqual(self.workflow, before)
        self.assertEqual(patch_workflow(self.workflow), before)

    def test_shared_encoder_requires_compatible_overrides(self):
        self.workflow["21"]["inputs"]["negative"] = ["10", 0]
        with self.assertRaisesRegex(ValueError, "shared"):
            patch_workflow(self.workflow, prompt="new")
        self.assertEqual(
            patch_workflow(self.workflow, "same", "same")["10"]["inputs"]["text"],
            "same",
        )

    def test_cycle_and_linked_text_are_safe(self):
        self.workflow["14"]["inputs"]["cycle"] = ["14", 0]
        self.workflow["10"]["inputs"]["text"] = ["40", 0]
        updated = patch_workflow(self.workflow, prompt="text")
        self.assertEqual(updated["10"]["inputs"]["text"], ["40", 0])

    def test_invalid_overrides(self):
        for kwargs in ({"seed": -1}, {"seed": 2**64}, {"steps": True},
                       {"cfg": math.nan}, {"width": 0}, {"height": 2.5}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                patch_workflow(self.workflow, **kwargs)


class AudioTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve(strict=True)
        self.wav = self.root / "input track.wav"

    def write_wav(self, payload, width=2, channels=1, rate=8000):
        with wave.open(str(self.wav), "wb") as out:
            out.setnchannels(channels)
            out.setsampwidth(width)
            out.setframerate(rate)
            out.writeframes(payload)

    def test_pcm_peak_rms_and_duration_across_channels(self):
        self.write_wav(struct.pack("<hhhh", 16384, 0, -16384, 0), channels=2)
        result = analyze_wav(self.wav)
        self.assertEqual(result["peak"], 0.5)
        self.assertAlmostEqual(result["rms"], math.sqrt(0.125))
        self.assertAlmostEqual(result["peak_dbfs"], -6.0206, places=4)
        self.assertAlmostEqual(result["rms_dbfs"], -9.0309, places=4)
        self.assertEqual(result["duration_sec"], 2 / 8000)
        self.assertEqual(result["channels"], 2)

    def test_pcm_bit_depths_and_empty_audio(self):
        for width, data in ((1, bytes([0, 128])),
                            (3, b"\x00\x00\x80\x00\x00\x00"),
                            (4, struct.pack("<ii", -(2**31), 0))):
            with self.subTest(width=width):
                self.write_wav(data, width)
                result = analyze_wav(self.wav)
                self.assertEqual(result["peak"], 1.0)
                self.assertAlmostEqual(result["rms"], math.sqrt(0.5))
        self.write_wav(b"")
        result = analyze_wav(self.wav)
        self.assertEqual(result["peak_dbfs"], -math.inf)
        self.assertEqual(result["rms_dbfs"], -math.inf)

    def test_integrated_loudness_reads_bundled_r128_filters(self):
        rate = 24000
        samples = (int(4096 * math.sin(2 * math.pi * 440 * frame / rate)) for frame in range(3 * rate))
        self.write_wav(b"".join(struct.pack("<h", value) for value in samples), rate=rate)
        self.assertAlmostEqual(integrated_loudness(self.wav), -21.73, delta=0.2)

        self.write_wav(b"\x00\x00" * rate, rate=rate)
        self.assertIsNone(integrated_loudness(self.wav))

    @patch("audio_mastering.shutil.which", return_value=None)
    def test_mastering_without_ffmpeg_preserves_timing_and_applies_the_fade(self, which):
        rate = 24000
        samples = (int(4096 * math.sin(2 * math.pi * 440 * frame / rate)) for frame in range(3 * rate))
        self.write_wav(b"".join(struct.pack("<h", value) for value in samples), rate=rate)
        output = self.root / "mastered.wav"
        self.assertEqual(master_audio(self.wav, output, fade_out_sec=.5, bundled_limit=1024**2), output)
        with wave.open(str(output), "rb") as exported:
            self.assertEqual(exported.getnframes(), 3 * rate)
            self.assertEqual(exported.getframerate(), rate)
            first = exported.readframes(rate // 8)
            exported.setpos(exported.getnframes() - rate // 8)
            last = exported.readframes(rate // 8)
        def energy(data):
            return sum(int.from_bytes(data[i:i+3], "little", signed=True)**2
                       for i in range(0, len(data), 3))
        self.assertLess(energy(last), energy(first) / 8)

        verified = output.read_bytes()
        with self.assertRaisesRegex(ValueError, "file limit"):
            master_audio(self.wav, output, bundled_limit=256)
        self.assertEqual(output.read_bytes(), verified)

    @patch("audio_mastering.shutil.which", return_value="ffmpeg")
    @patch("audio_mastering.subprocess.run")
    def test_mastering_command_and_export_for_each_format(self, run, which):
        self.write_wav(b"\x00\x00" * 24000)
        run.side_effect = lambda command, **kwargs: Path(command[-1]).write_bytes(b"mastered")
        for suffix, codec in ((".mp3", "libmp3lame"), (".flac", "flac"), (".wav", "pcm_s24le")):
            with self.subTest(suffix=suffix):
                out = self.root / ("output track" + suffix)
                self.assertEqual(master_audio(self.wav, out, fade_in_sec=0.25), out.resolve())
                command = run.call_args.args[0]
                self.assertEqual(command[command.index("-i") + 1], str(self.wav.resolve()))
                self.assertEqual(command[command.index("-ar") + 1], "8000")
                self.assertEqual(command[command.index("-c:a") + 1], codec)
                self.assertEqual(command[command.index("-af") + 1],
                                 "afade=t=in:st=0:d=0.250000000,"
                                 "afade=t=out:st=1.500000000:d=1.500000000,"
                                 "loudnorm=I=-14.0:TP=-1.5:LRA=11")
                self.assertEqual(out.read_bytes(), b"mastered")
        which.assert_called_with("ffmpeg")

    @patch("audio_mastering.shutil.which", side_effect=lambda name: name)
    @patch("audio_mastering.subprocess.run")
    def test_float_wav_uses_ffprobe_for_timing(self, run, which):
        self.wav.write_bytes(
            b"RIFF" + struct.pack("<I", 40) + b"WAVEfmt " +
            struct.pack("<IHHIIHH", 16, 3, 1, 48000, 192000, 4, 32) +
            b"data" + struct.pack("<If", 4, 0.25)
        )

        def probe_or_export(command, **kwargs):
            if command[0] == "ffprobe":
                return CompletedProcess(command, 0, '{"streams":[{"duration":"2","sample_rate":48000}]}')
            Path(command[-1]).touch()
            return CompletedProcess(command, 0)

        run.side_effect = probe_or_export
        output = self.root / "output.flac"
        self.assertEqual(master_audio(self.wav, output), output.resolve())
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("-ar") + 1], "48000")
        self.assertIn("afade=t=out:st=0.500000000:d=1.500000000",
                      command[command.index("-af") + 1])

    @patch("audio_mastering.shutil.which", return_value=None)
    @patch("audio_mastering.subprocess.run")
    def test_missing_ffmpeg_warns_and_skips_export(self, run, which):
        self.write_wav(b"\x00\x00")
        output = self.root / "output.flac"
        with self.assertWarnsRegex(RuntimeWarning, "FFmpeg"):
            self.assertIsNone(master_audio(self.wav, output))
        self.assertFalse(output.exists())
        run.assert_not_called()

    @patch("audio_mastering.shutil.which", return_value="ffmpeg")
    @patch("audio_mastering.subprocess.run")
    def test_failed_export_leaves_previous_output_and_cleans_partial(self, run, which):
        self.write_wav(b"\x00\x00" * 4000)
        output = self.root / "output.flac"
        output.write_bytes(b"previous export")

        def fail_after_writing(command, **kwargs):
            Path(command[-1]).write_bytes(b"partial")
            raise CalledProcessError(1, command)

        run.side_effect = fail_after_writing
        with self.assertRaises(CalledProcessError):
            master_audio(self.wav, output)
        command = run.call_args.args[0]
        self.assertIn("afade=t=out:st=0.000000000:d=0.500000000",
                      command[command.index("-af") + 1])
        self.assertEqual(output.read_bytes(), b"previous export")
        self.assertFalse(Path(command[-1]).parent.exists())


if __name__ == "__main__":
    unittest.main()
