"""Mocked tests for the standalone ACE Music and ComfyUI studio."""

from collections import namedtuple
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import call, patch

import comfy_ace_studio as studio


class StudioTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.output = self.root / "missing" / "renders"
        self.plan = studio.build_plan("Neon waves swallowing a pier")
        offline = patch.dict(os.environ, {"RELAY_OFFLINE": "0"})
        offline.start()
        self.addCleanup(offline.stop)

    def test_payloads_include_shared_concept_preset_and_seed(self):
        plan = studio.build_plan("  Ocean glass  ", preset="uplifting", bpm=120,
                                 lyrics="Original words", seconds=45, seed=17)
        self.assertEqual(plan["concept"], "Ocean glass")
        self.assertEqual(plan["music"], {
            "caption": "Ocean glass. indie electronic, bright, hopeful, 120 BPM.",
            "seconds": 45, "lyrics": "Original words", "seed": 17,
        })
        self.assertEqual(plan["cover"]["seed"], 17)
        self.assertEqual(plan["cover"]["kind"], "image")
        for phrase in ("Ocean glass", "bright, hopeful", "warm gold", "no text"):
            self.assertIn(phrase, plan["cover"]["prompt"])
        self.assertEqual(self.plan["bpm"], 88)
        self.assertIn("Instrumental", self.plan["music"]["caption"])

    def test_out_of_range_payloads_are_rejected(self):
        for options in ({"bpm": True}, {"bpm": 301}, {"seconds": 4}, {"seconds": 601},
                        {"seed": -1}, {"seed": 2**31}, {"lyrics": "x" * 6001},
                        {"preset": "unknown"}):
            with self.subTest(options=options.keys()), self.assertRaises(ValueError):
                studio.build_plan("Concept", **options)
        for concept in (" ", "x\0", "x" * 2000):
            with self.subTest(concept=concept[:10]), self.assertRaises(ValueError):
                studio.build_plan(concept)

    @patch.object(studio, "check_preflight")
    @patch.object(studio, "_comfy_request")
    @patch.object(studio.ace_music, "preflight")
    def test_cli_preview_and_offline_do_not_probe_or_create_files(self, ace, request, preflight):
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(studio.main(["A cold sunrise", "--preset", "cinematic",
                                          "--output-dir", str(self.output), "--visualizer"]), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["status"], "dry-run")
        self.assertEqual(result["plan"]["bpm"], 72)
        self.assertTrue(result["visualizer_requested"])
        with patch.dict(os.environ, {"RELAY_OFFLINE": "1"}):
            result = studio.run_studio(self.plan, self.output, dry_run=False)
        self.assertEqual(result["status"], "stub")
        self.assertEqual(result["artifacts"], {})
        self.assertFalse(self.output.exists())
        for mock in (ace, request, preflight):
            mock.assert_not_called()

    @patch.object(studio.shutil, "which", return_value="nvidia-smi.exe")
    @patch.object(studio.subprocess, "run")
    @patch.object(studio.shutil, "disk_usage")
    def test_preflight_probes_output_volume_and_only_target_gpu(self, disk, run, which):
        disk.return_value = namedtuple("Usage", "free")(studio.GIB)
        run.return_value.stdout = "NVIDIA GeForce RTX 4090, 24000\nNVIDIA GeForce RTX 5070 Ti, 8192\n"
        report = studio.check_preflight(self.output)
        disk.assert_called_once_with(self.root)
        which.assert_called_once_with("nvidia-smi")
        command = run.call_args.args[0]
        self.assertEqual(command, ["nvidia-smi.exe", "--query-gpu=name,memory.free",
                                   "--format=csv,noheader,nounits"])
        self.assertTrue(report.ready)
        self.assertEqual(report.vram_free_mib, 8192)
        disk.return_value = namedtuple("Usage", "free")(studio.GIB - 1)
        run.return_value.stdout = "NVIDIA GeForce RTX 5070 Ti, 8191\n"
        report = studio.check_preflight(self.output)
        self.assertFalse(report.ready)
        self.assertEqual(len(report.problems), 2)
        self.assertIn("8191 MiB", report.problems[1])

    @patch.object(studio, "_disk_free", side_effect=OSError("No volume"))
    @patch.object(studio.shutil, "which", return_value=None)
    def test_unavailable_probes_are_reported(self, which, disk):
        report = studio.check_preflight(self.output)
        self.assertFalse(report.ready)
        self.assertIsNone(report.vram_free_mib)
        self.assertIsNone(report.disk_free_bytes)
        self.assertIn("No volume", report.problems[0])
        self.assertIn("nvidia-smi", report.problems[1])

    @patch.object(studio, "check_preflight", return_value=studio.Preflight(1, 2, ("Not enough VRAM.",)))
    @patch.object(studio, "_comfy_request")
    @patch.object(studio.ace_music, "preflight")
    def test_failed_preflight_blocks_both_services(self, ace, request, preflight):
        result = studio.run_studio(self.plan, self.output, dry_run=False)
        self.assertEqual(result["status"], "stub")
        self.assertIn("VRAM", result["reason"])
        ace.assert_not_called()
        request.assert_not_called()
        self.assertFalse(self.output.exists())

    @patch.object(studio, "check_preflight", return_value=studio.Preflight(studio.GIB, 9000, ()))
    @patch.object(studio, "_comfy_request")
    @patch.object(studio.ace_music, "preflight")
    @patch.object(studio.ace_music, "generate")
    def test_each_offline_service_leaves_a_stub_without_queued_jobs(self, generate, ace, request, probe):
        ace.side_effect = ValueError("ACE offline")
        result = studio.run_studio(self.plan, self.output, dry_run=False)
        self.assertEqual((result["status"], result["reason"]), ("stub", "ACE offline"))
        request.assert_not_called()
        ace.side_effect = None
        request.side_effect = ConnectionRefusedError("ComfyUI offline")
        result = studio.run_studio(self.plan, self.output, dry_run=False)
        self.assertEqual((result["status"], result["reason"]), ("stub", "ComfyUI offline"))
        request.assert_called_once_with(8188, "/object_info")
        generate.assert_not_called()
        self.assertFalse(self.output.exists())

    @patch.object(studio, "check_preflight", return_value=studio.Preflight(studio.GIB, 9000, ()))
    @patch.object(studio.ace_music, "preflight")
    @patch.object(studio.ace_music, "generate", return_value=b"RIFF mock WAV")
    @patch.object(studio.comfy_auto, "build", return_value={"90": {"class_type": "SaveImage"}})
    @patch.object(studio, "_comfy_request")
    @patch.object(studio.shutil, "which", return_value=None)
    def test_render_preserves_valid_inputs_when_visualizer_is_unavailable(
        self, which, request, build, generate, ace, probe
    ):
        png = studio.PNG_SIGNATURE + b"test"
        request.side_effect = [
            {"schema": {}}, {"prompt_id": "test-job"},
            {"test-job": {"status": {"status_str": "success"}, "outputs": {
                "90": {"images": [{"filename": "Relay_00001.png", "type": "output"}]},
            }}}, png,
        ]
        result = studio.run_studio(self.plan, self.output, dry_run=False, visualizer=True,
                                   comfy_port=8190)
        self.assertEqual(result["status"], "partial")
        self.assertIn("FFmpeg", result["reason"])
        self.assertEqual(probe.call_count, 2)
        build.assert_called_once_with({"schema": {}}, **self.plan["cover"])
        for key, value in self.plan["music"].items():
            self.assertEqual(generate.call_args.kwargs[key], value)
        self.assertEqual(request.call_args_list[1],
                         call(8190, "/prompt", {"prompt": build.return_value}, limit=2**20))
        self.assertEqual(request.call_args_list[-1],
                         call(8190, "/view?filename=Relay_00001.png&type=output"))
        self.assertEqual(Path(result["artifacts"]["audio"]).read_bytes(), generate.return_value)
        self.assertEqual(Path(result["artifacts"]["cover"]).read_bytes(), png)
        self.assertNotIn("visualizer", result["artifacts"])

    @patch.object(studio, "check_preflight")
    @patch.object(studio.ace_music, "preflight")
    @patch.object(studio.ace_music, "generate", return_value=b"RIFF mock WAV")
    @patch.object(studio.comfy_auto, "build")
    @patch.object(studio, "_comfy_request", return_value={})
    def test_second_preflight_blocks_cover_when_vram_drops(self, request, build, generate, ace, probe):
        probe.side_effect = [studio.Preflight(studio.GIB, 9000, ()),
                             studio.Preflight(studio.GIB, 4000, ("VRAM dropped.",))]
        result = studio.run_studio(self.plan, self.output, dry_run=False)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["reason"], "VRAM dropped.")
        self.assertEqual(set(result["artifacts"]), {"audio"})
        request.assert_called_once_with(8188, "/object_info")

    @patch.object(studio.time, "monotonic", side_effect=[0, 1, 2, 3])
    @patch.object(studio.time, "sleep")
    @patch.object(studio, "_comfy_request", side_effect=[{"prompt_id": "cover-id"}, {}])
    def test_cover_timeout_does_not_resubmit(self, request, sleep, clock):
        with self.assertRaisesRegex(TimeoutError, "cover-id"):
            studio._render_cover(8188, {}, 2)
        self.assertEqual([entry.args[1] for entry in request.call_args_list],
                         ["/prompt", "/history/cover-id"])

    @patch.object(studio.shutil, "which", return_value="ffmpeg.exe")
    @patch.object(studio.subprocess, "run")
    def test_mux_command_maps_streams_and_only_publishes_completed_mp4(self, run, which):
        cover, audio, output = (self.root / name for name in ("cover art.png", "track.wav", "final.mp4"))
        cover.touch()
        audio.touch()

        def render(argv, **options):
            self.assertEqual(argv[0], "ffmpeg.exe")
            self.assertEqual([argv[i + 1] for i, arg in enumerate(argv) if arg == "-i"],
                             [str(cover), str(audio)])
            self.assertEqual([argv[i + 1] for i, arg in enumerate(argv) if arg == "-map"],
                             ["0:v:0", "1:a:0"])
            for arg in ("-loop", "-shortest", "-nostdin", "-n", "libx264", "aac", "yuv420p", "+faststart"):
                self.assertIn(arg, argv)
            self.assertTrue(options["check"])
            self.assertGreater(options["timeout"], 0)
            self.assertFalse(output.exists())
            Path(argv[-1]).write_bytes(b"mock MP4")

        run.side_effect = render
        self.assertEqual(studio.mux_visualizer(cover, audio, output),
                         {"status": "complete", "path": str(output)})
        self.assertEqual(output.read_bytes(), b"mock MP4")
        with self.assertRaisesRegex(ValueError, "new .mp4"):
            studio.mux_visualizer(cover, audio, output)
        self.assertCountEqual(list(self.root.iterdir()), [cover, audio, output])

    @patch.object(studio.shutil, "which", return_value="ffmpeg.exe")
    @patch.object(studio.subprocess, "run")
    def test_failed_mux_removes_partial_output(self, run, which):
        cover, audio, output = (self.root / name for name in ("cover.png", "track.wav", "final.mp4"))
        cover.touch()
        audio.touch()

        def fail(argv, **options):
            Path(argv[-1]).write_bytes(b"incomplete")
            raise subprocess.CalledProcessError(1, argv, stderr="encoder unavailable")

        run.side_effect = fail
        with self.assertRaisesRegex(ValueError, "encoder unavailable"):
            studio.mux_visualizer(cover, audio, output)
        self.assertCountEqual(list(self.root.iterdir()), [cover, audio])


if __name__ == "__main__":
    unittest.main()
