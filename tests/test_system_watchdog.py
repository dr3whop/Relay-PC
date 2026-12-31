from datetime import datetime
import json
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import system_watchdog as watchdog


class HardwareTierTests(unittest.TestCase):
    def test_hardware_tiers_and_host_limits(self):
        ram = 64 * 1024**3
        for vram, name, context in ((8192,"compact",4096),(16303,"balanced",8192),
                                    (24564,"enthusiast",16384),(49128,"workstation",32768)):
            with self.subTest(tier=name):
                profile = watchdog.choose_hardware([{"vram_total_mib":vram}],ram,16)
                self.assertEqual((profile["tier"],profile["context"]),(name,context))
                self.assertEqual(profile["warm"], name in ("enthusiast","workstation"))
        low = watchdog.choose_hardware([{"vram_total_mib":8192}]*2,12*1024**3,4)
        self.assertEqual((low["tier"],low["context"],low["workers"],low["warm"]),
                         ("workstation",4096,1,False))
        override = watchdog.choose_hardware([{"vram_total_mib":24564}],ram,16,"compact")
        self.assertEqual((override["tier"],override["automatic"]),("compact","enthusiast"))


class ProcessError(Exception):
    pass


def process(pid, name, rss, cpu_samples):
    item = Mock(pid=pid)
    item.name.return_value = name
    item.memory_info.return_value = SimpleNamespace(rss=rss)
    item.cpu_times.side_effect = [
        SimpleNamespace(user=sample, system=0) for sample in cpu_samples
    ]
    item.is_running.return_value = True
    return item


def host(processes=(), cpu=25, ram=30):
    return SimpleNamespace(
        Error=ProcessError,
        cpu_count=Mock(return_value=4),
        cpu_percent=Mock(side_effect=[0, cpu]),
        virtual_memory=Mock(return_value=SimpleNamespace(percent=ram, total=1000, available=700)),
        process_iter=Mock(return_value=processes),
    )


class SystemWatchdogTests(unittest.TestCase):
    def setUp(self):
        sleep = patch.object(watchdog.time, "sleep")
        self.addCleanup(sleep.stop)
        sleep.start()

    @patch.object(watchdog.subprocess, "run")
    @patch.object(watchdog.shutil, "which", return_value="nvidia-smi")
    def test_reports_pressure_and_ranks_cpu_ram_and_vram(self, which, run):
        renderer = process(11, "Renderer", 200, [1, 3])
        browser = process(12, "Browser", 500, [2, 3])
        exited = process(13, "Exited", 50, [1, 8])
        exited.is_running.return_value = False
        inaccessible = process(14, "Restricted", 25, [])
        inaccessible.cpu_times.side_effect = ProcessError
        inaccessible.memory_info.side_effect = ProcessError
        run.side_effect = [
            SimpleNamespace(stdout=(
                'GPU-a, 0, "Example, GPU", 87, 97, 950, 1000, 31\n'
                "GPU-b, 1, Cool GPU, 40, 20, 100, 2000, 1850\n"
            )),
            SimpleNamespace(stdout="GPU-b, 12, Browser, 40\nGPU-a, 11, Renderer, 800\n"),
        ]
        with (
            patch.object(watchdog, "psutil", host([renderer, browser, exited, inaccessible], 95, 92)),
            patch.object(watchdog.time, "monotonic", side_effect=[10, 10, 10, 11, 11, 11]),
        ):
            snapshot = watchdog.collect_system_health_snapshot()

        self.assertEqual(snapshot["cpu"], {"usage_percent": 95, "logical_cores": 4})
        self.assertEqual(snapshot["ram"]["used_percent"], 92)
        self.assertEqual(snapshot["gpus"][0]["name"], "Example, GPU")
        self.assertEqual(snapshot["gpus"][0]["vram_used_percent"], 95)
        self.assertEqual(snapshot["gpus"][1]["temperature_c"], 40)
        self.assertEqual([gpu["vram_free_mib"] for gpu in snapshot["gpus"]],[31,1850])
        self.assertEqual(datetime.fromisoformat(snapshot["captured_at_utc"]).utcoffset().total_seconds(),0)
        ranks = snapshot["top_processes"]
        self.assertEqual([(row["pid"], row["cpu_percent"]) for row in ranks["cpu"]],
                         [(11, 50), (12, 25)])
        self.assertEqual([row["pid"] for row in ranks["ram"]], [12, 11, 13])
        self.assertEqual([(row["pid"], row["gpu_index"]) for row in ranks["vram"]],
                         [(11, 0), (12, 1)])
        self.assertEqual(len(snapshot["warnings"]), 5)
        for phrase in ("CPU usage", "RAM is nearly full", "87 °C", "97% utilization", "VRAM"):
            self.assertTrue(any(phrase in warning for warning in snapshot["warnings"]))
        self.assertEqual(snapshot["notes"], [])
        self.assertEqual(json.loads(json.dumps(snapshot)), snapshot)
        which.assert_called_once_with("nvidia-smi")
        self.assertEqual(run.call_count, 2)
        for call in run.call_args_list:
            self.assertEqual(call.kwargs["timeout"], watchdog.GPU_TIMEOUT_SECONDS)
            self.assertEqual(call.args[0][0], "nvidia-smi")

    @patch.object(watchdog.subprocess, "run")
    @patch.object(watchdog.shutil, "which", return_value="nvidia-smi")
    def test_preserves_supported_gpu_metrics_when_driver_hides_process_vram(self, which, run):
        run.side_effect = [
            SimpleNamespace(stdout="GPU-a, 0, Example GPU, 42, N/A, N/A, 1000\nmalformed\n"),
            SimpleNamespace(stdout="GPU-a, 11, Renderer, [Not Supported]\nGPU-a, 12, Worker, 35\n"),
        ]
        with patch.object(watchdog, "psutil", host()):
            snapshot = watchdog.collect_system_health_snapshot()
        gpu, = snapshot["gpus"]
        self.assertEqual(gpu["temperature_c"], 42)
        self.assertIsNone(gpu["utilization_percent"])
        self.assertIsNone(gpu["vram_used_percent"])
        self.assertIsNone(gpu["vram_free_mib"])
        entry, = snapshot["top_processes"]["vram"]
        self.assertEqual(entry["pid"], 12)
        self.assertEqual(entry["vram_used_mib"], 35)
        self.assertIn("incomplete or unavailable", snapshot["notes"][0])
        self.assertFalse(snapshot["warnings"])

    @patch.object(watchdog.shutil, "which", return_value=None)
    def test_falls_back_to_windows_system_counters_without_psutil(self, which):
        with (
            patch.object(watchdog, "psutil", None),
            patch.object(watchdog.os, "name", "nt"),
            patch.object(watchdog, "_windows_cpu_times", side_effect=[(100, 200), (120, 400)]),
            patch.object(watchdog, "_windows_ram", return_value={
                "used_percent": 95, "total_bytes": 1000, "available_bytes": 50,
            }),
        ):
            snapshot = watchdog.collect_system_health_snapshot()

        self.assertEqual(snapshot["cpu"]["usage_percent"], 90)
        self.assertEqual(snapshot["ram"]["available_bytes"], 50)
        self.assertEqual(snapshot["gpus"], [])
        self.assertEqual(snapshot["top_processes"], {"cpu": [], "ram": [], "vram": []})
        self.assertEqual(len(snapshot["warnings"]), 2)
        self.assertIn("psutil is unavailable", snapshot["notes"][0])
        self.assertIn("NVIDIA GPU metrics are unavailable", snapshot["notes"][1])

    @patch.object(watchdog.subprocess, "run")
    @patch.object(watchdog.shutil, "which", return_value="nvidia-smi")
    def test_gpu_timeout_keeps_host_snapshot(self, which, run):
        run.side_effect = subprocess.TimeoutExpired("nvidia-smi", 2)
        with patch.object(watchdog, "psutil", host()):
            snapshot = watchdog.collect_system_health_snapshot()
        self.assertEqual(snapshot["cpu"]["usage_percent"], 25)
        self.assertEqual(snapshot["gpus"], [])
        self.assertIn("NVIDIA GPU metrics are unavailable", snapshot["notes"][0])
        run.assert_called_once()

    @patch.object(watchdog.shutil, "which", return_value=None)
    def test_rankings_are_bounded(self, which):
        processes = [process(pid, "Worker", pid * 100, [0, 0]) for pid in range(1, 9)]
        with patch.object(watchdog, "psutil", host(processes)):
            snapshot = watchdog.collect_system_health_snapshot()
        self.assertEqual([row["pid"] for row in snapshot["top_processes"]["ram"]], [8, 7, 6, 5, 4])
        self.assertEqual(snapshot["top_processes"]["cpu"], [])


if __name__ == "__main__":
    unittest.main()
