"""Boundary tests with mocked isolation only. Real synthetic checks use tools.code_probe."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import code_worker as worker
import bootstrap
from tools import code_probe


class PackageTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(mock.patch.object(bootstrap, "ROOT", root))
        self.enterContext(mock.patch.dict("os.environ", {
            "RELAY_OFFLINE": "0", "RELAY_DISABLE_TOOL_PROVISIONING": "0", "PIP_INDEX_URL": "https://invalid.test",
        }))
        self.python = bootstrap.interpreter(root / ".venv")
        self.python.parent.mkdir(parents=True)
        self.python.touch()
        self.run = self.enterContext(mock.patch("bootstrap.subprocess.run"))

    def test_installs_only_the_curated_wheel_and_verifies_its_import(self):
        self.run.side_effect = [subprocess.CompletedProcess([], 0, b'{"numpy": "2.5.5"}'),
                                subprocess.CompletedProcess([], 0), subprocess.CompletedProcess([], 0)]
        self.assertEqual(bootstrap.ensure_local_tool("pyperclip"), self.python)
        _, install, verify = self.run.call_args_list
        self.assertEqual(install.args[0][:3], [str(self.python), "-I", "-B"])
        self.assertIn("--only-binary=:all:", install.args[0])
        self.assertIn("https://pypi.org/simple", install.args[0])
        self.assertNotIn("PIP_INDEX_URL", install.kwargs["env"])
        self.assertEqual(install.args[0][-1], bootstrap.LOCAL_TOOLS["pyperclip"][0])
        self.assertEqual(verify.args[0][-2:], ["import", "pyperclip"])

    def test_existing_import_skips_pip_and_invalid_requests_never_spawn(self):
        self.run.side_effect = [subprocess.CompletedProcess([], 0, b'{"pyperclip": "1.11.0"}'),
                                subprocess.CompletedProcess([], 0)]
        bootstrap.ensure_local_tool("pyperclip")
        self.assertEqual(self.run.call_count, 2)
        self.run.reset_mock()
        for args in (("pyperclip --upgrade",), ("pyperclip", "os"), ("playwright", None, ("cmd",))):
            with self.assertRaises(ValueError):
                bootstrap.ensure_local_tool(*args)
        with mock.patch.dict("os.environ", {"RELAY_OFFLINE": "1"}), self.assertRaises(ValueError):
            bootstrap.ensure_local_tool("pyperclip")
        self.run.assert_not_called()

    def test_post_install_only_runs_after_import_verification(self):
        self.run.side_effect = [subprocess.CompletedProcess([], 0, b"{}"),
                                subprocess.CompletedProcess([], 0),
                                subprocess.CalledProcessError(1, "import")]
        with self.assertRaisesRegex(ValueError, "could not install or verify playwright"):
            bootstrap.ensure_local_tool("playwright", "playwright", ["-m", "playwright", "install", "chromium"])
        self.assertEqual(self.run.call_count, 3)

    def test_detects_new_static_imports_and_honors_worker_cancellation(self):
        files = {"orchestrator.py": b"import psutil\n"}
        changes = {"orchestrator.py":
                   b"import psutil, pyperclip\nfrom faster_whisper import WhisperModel\nfrom . import chromadb\n"}
        tools = worker.proposed_tools(files, changes)
        self.assertEqual(tools, ("faster-whisper", "pyperclip"))
        with mock.patch("code_worker.ensure_local_tool") as ensure:
            with self.assertRaises(InterruptedError):
                worker.install_proposed_tools(tools, mock.Mock(side_effect=[False, True]))
            ensure.assert_called_once_with("faster-whisper")


class CodeWorkerTests(TestCase):
    def test_patch_runner_requires_success_in_every_selected_suite(self):
        first = """from unittest import TestCase

class First(TestCase):
    def test_first(self):
        self.assertEqual(1, 1)
"""
        second = """from unittest import TestCase, skip

class Second(TestCase):
    @skip('synthetic dependency unavailable')
    def test_second(self):
        self.assertEqual(2, 2)
"""
        with TemporaryDirectory() as folder:
            root = Path(folder)
            package = root / "candidate"
            (package / "tests").mkdir(parents=True)
            (root / "scratch").mkdir()
            for path, content in (
                ("example_one.py", "value = 1"),
                ("example_two.py", "value = 2"),
                ("tests/test_first.py", first),
                ("tests/test_second.py", second),
            ):
                (package / path).write_text(content, encoding="utf-8")
            command = [sys.executable, "-I", "-B", "-c", worker._TEST_RUNNER]
            payload = b'[["example_one.py", "example_two.py"], ["test_first", "test_second"]]'
            for unavailable in (
                second, "from unittest import TestCase\n", second.replace("skip", "expectedFailure")
                .replace("@expectedFailure('synthetic dependency unavailable')", "@expectedFailure")
                .replace("assertEqual(2, 2)", "assertEqual(2, 3)"),
            ):
                (package / "tests/test_second.py").write_text(unavailable, encoding="utf-8")
                run = subprocess.run(command, cwd=folder, input=payload, capture_output=True, timeout=10)
                self.assertEqual(run.returncode, 1, run.stdout)
                self.assertIn(b"No successful tests in required suites: test_second", run.stderr)
            (package / "tests/test_second.py").write_text(
                second.replace("    @skip('synthetic dependency unavailable')\n", ""), encoding="utf-8",
            )
            run = subprocess.run(command, cwd=folder, input=payload, capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn(b"Relay sandbox unit checks passed.", run.stdout)


    def test_copied_values_and_source_are_data_in_a_bounded_pipe(self):
        values = [12, 66, 12]
        with mock.patch.object(worker, "_isolated", return_value=(0, b"ok 90\r\n")) as run:
            reply = worker.check_python(code_probe.TOTAL, values)
        values.clear()
        self.assertEqual(reply, "90")
        run.assert_called_once_with(b"12 66 12\nprint(sum(differences))", None)
        self.assertEqual(worker._pack("sum(differences)", []), b"\nsum(differences)")
        full = worker._pack("a"*worker.MAX_SOURCE, [-worker.MAX_VALUE]*worker.MAX_ROWS)
        self.assertLess(len(full), 65536)

    def test_rejects_untyped_values_paths_and_unbounded_sources_before_start(self):
        with mock.patch.object(worker, "_isolated") as run:
            for values in ([True], [3.0], ["3"], [None], "file.csv", ["local.txt"], {}, (), None,
                           [worker.MAX_VALUE + 1], [-worker.MAX_VALUE - 1], [0]*(worker.MAX_ROWS + 1)):
                with self.assertRaises(ValueError):
                    worker.check_python("sum(differences)", values)
            for source in ("", "\t \n", "\x00", "½", "x\x7f", "x"*(worker.MAX_SOURCE+1), b"print(1)", None):
                with self.assertRaises(ValueError):
                    worker.check_python(source, [])
            run.assert_not_called()

    def test_only_one_in_range_signed_integer_can_be_returned(self):
        for n in (0, -1, -(2**63), 2**63-1):
            with mock.patch.object(worker, "_isolated", return_value=(0, f"ok {n}\n".encode())):
                self.assertEqual(worker.check_python("1", []), str(n))
        for output in (b"", b"ok 1\nok 2\n", b"ok 1.5", b"ok True", b"ok -0", b"ok +6",
                       b"ok 00", b"ok 2\x00", b"ok 2\nprivate", b"secret trace", b"ok 3"+b"\n"*100,
                       b"ok 9223372036854775808", b"ok -9223372036854775809", b"\xff\xfe"):
            with mock.patch.object(worker, "_isolated", return_value=(0, output)):
                with self.assertRaisesRegex(ValueError, "unavailable"):
                    worker.check_python("1", [])

    def test_errors_leave_no_unverified_output_and_no_unisolated_fallback(self):
        for result in (OSError("private location"), subprocess.CalledProcessError(1, "private command"),
                       ValueError("private worker details"), (1, b"ok 123\n"), (2, b"private output")):
            with mock.patch.object(worker, "_isolated", side_effect=[result]) as run:
                with self.assertRaisesRegex(ValueError, "unavailable") as raised:
                    worker.check_python("sum(differences)", [])
                self.assertNotIn("private", str(raised.exception))
                self.assertEqual(run.call_count, 1)
                self.assertFalse(worker._BUSY.locked())

    def test_syntax_arithmetic_and_step_errors_are_explicit(self):
        for signal, hint in ((b"syntax", "syntax"), (b"unsupported", "integer arithmetic"),
                             (b"arithmetic", "division by zero"), (b"limit", "step or depth")):
            with mock.patch.object(worker, "_isolated", return_value=(0, signal+b"\r\n")):
                with self.assertRaisesRegex(ValueError, hint):
                    worker.check_python("sum(differences)", [])

    def test_stop_busy_and_timeout_release_the_worker(self):
        with worker._BUSY, mock.patch.object(worker, "_isolated") as run:
            with self.assertRaisesRegex(ValueError, "already running"):
                worker.check_python("1", [])
            run.assert_not_called()
        with self.assertRaisesRegex(InterruptedError, "Code check stopped"):
            worker.check_python("1", [], cancelled=lambda:True)
        with mock.patch.object(worker, "_isolated", side_effect=TimeoutError()):
            with self.assertRaisesRegex(TimeoutError, "Code check timed out"):
                worker.check_python("1", [])
        self.assertFalse(worker._BUSY.locked())

    def test_one_process_cpu_and_memory_limits_are_bounded(self):
        limits = worker._job_limits()
        self.assertEqual(limits.flags, 0x230A)
        self.assertEqual(limits.processes, 1)
        self.assertEqual(limits.process_time, 20_000_000)
        self.assertEqual(limits.total, 128 * 1024 * 1024)
        self.assertEqual(limits.memory, limits.total)
        self.assertEqual(worker._TIME, 6)

    def test_stage_only_required_runtime_files_and_do_not_load_site_packages(self):
        name = f"python{sys.version_info.major}{sys.version_info.minor}"
        with TemporaryDirectory() as temp:
            base, copy = Path(temp) / "installed", Path(temp) / "copy"
            (base / "Lib" / "encodings").mkdir(parents=True)
            (base / "Lib" / "site-packages").mkdir()
            copy.mkdir()
            required = {"python.exe", name+".dll", "vcruntime140.dll", "vcruntime140_1.dll"}
            required.update("Lib/encodings/"+codec+".py" for codec in
                            ("__init__", "aliases", "utf_8", "mbcs", "ascii", "latin_1"))
            for item in required | {"secret.txt", "Lib/site-packages/custom.py", "Lib/sitecustomize.py", "Lib/os.py"}:
                (base / item).write_bytes(b"fake runtime")
            with mock.patch.object(sys, "base_prefix", str(base)):
                args = worker._copy_runtime(copy)
            self.assertEqual(args[0], copy / "python.exe")
            self.assertEqual(args[1:-1], ["-I", "-S", "-B", "-X", "utf8", "-c"])
            self.assertEqual(args[-1], worker._INTERPRETER)
            self.assertEqual((copy / (name+"._pth")).read_bytes(), b"Lib\n")
            self.assertEqual({item.relative_to(copy).as_posix() for item in copy.rglob("*") if item.is_file()},
                             required | {name+"._pth"})

    def test_probe_verifies_nonempty_empty_and_changed_inputs_and_rejections(self):
        good = ["90", "0", "37"]*2 + [ValueError("Use integer arithmetic") for _ in range(7)]
        with mock.patch.object(code_probe, "check_python", side_effect=good) as check, mock.patch("builtins.print"):
            code_probe.main()
        self.assertEqual(check.call_args_list[0].args, (code_probe.TOTAL, [12, 66, 12]))
        self.assertEqual(check.call_args_list[1].args, (code_probe.TOTAL, []))
        self.assertEqual(check.call_args_list[3].args, (code_probe.LOOP, [12, 66, 12]))
        with mock.patch.object(code_probe, "check_python", return_value="90"):
            with self.assertRaises(AssertionError):
                code_probe.main()
