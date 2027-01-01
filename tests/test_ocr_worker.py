"""No real processes here. Run python -B -m tools.ocr_probe for the Windows test."""
import base64
from contextlib import ExitStack
import ctypes
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
from unittest import TestCase, mock

import ocr_worker as worker
from tools import ocr_probe


RAW = b"%PDF-1.7\nSynthetic only\n"
OK = 0, base64.b64encode(" Example 742 ".encode()) + b"\r\n"


class OCRWorkerTests(TestCase):
    def test_requests_are_one_based_in_memory_and_never_command_text(self):
        def cancelled():
            return False
        raw = RAW + b"$(untrusted)\n\x00\xff"
        with mock.patch.object(worker, "_isolated", return_value=OK) as start:
            self.assertEqual(worker.recognize_page(raw, 7, cancelled=cancelled), "Example 742")
        start.assert_called_once_with(b"7\n" + base64.b64encode(raw) + b"\n", cancelled)
        self.assertNotIn("untrusted", worker._WORKER)

    def test_bad_input_never_reaches_a_worker(self):
        with mock.patch.object(worker, "_isolated") as start:
            for value, page in ((RAW, False), (RAW, 0), (RAW, 161), (RAW, 1.5),
                                (RAW, "1"), ("sample.pdf", 1), (b"", 1), (b"bad", 1),
                                (RAW + b"x" * worker.MAX_PDF, 1)):
                with self.assertRaises(ValueError):
                    worker.recognize_page(value, page)
        start.assert_not_called()

    def test_lock_prevents_multiple_ocr_jobs_and_stop_prevents_start(self):
        with worker._running, mock.patch.object(worker, "_isolated") as start:
            with self.assertRaisesRegex(ValueError, "busy"):
                worker.recognize_page(RAW, 1)
            start.assert_not_called()
        with self.assertRaises(InterruptedError):
            worker.recognize_page(RAW, 1, cancelled=lambda:True)
        self.assertFalse(worker._running.locked())

    def test_deadline_and_cancellation_never_retry(self):
        with mock.patch.object(worker.time, "monotonic", return_value=16):
            with self.assertRaises(TimeoutError):
                worker._deadline(15, None)
            with self.assertRaises(InterruptedError):
                worker._deadline(20, lambda:True)
        for error in (TimeoutError(), InterruptedError()):
            with mock.patch.object(worker, "_isolated", side_effect=error) as start:
                with self.assertRaises(type(error)):
                    worker.recognize_page(RAW, 1)
                self.assertEqual(start.call_count, 1)
            self.assertFalse(worker._running.locked())

    def test_worker_or_sandbox_failure_is_private_and_has_no_alternative_path(self):
        for event, hint in ((OSError("sensitive path"), "isolation"), ((1, b"language"), "English"),
                            ((1, b"decode"), "PDF page"), ((137, b"sensitive model text"), "isolation"),
                            ((0, b"not base64"), "readable"), ((0, b""), "readable"),
                            ((0, base64.b64encode(b"secret\x00")), "readable"),
                            ((0, base64.b64encode(b"a" * 8193)), "readable"),
                            ((0, b"a" * 44001), "readable")):
            with mock.patch.object(worker, "_isolated", side_effect=[event]) as start:
                with self.assertRaisesRegex(ValueError, hint) as result:
                    worker.recognize_page(RAW, 1)
                self.assertNotIn("sensitive", str(result.exception))
                self.assertEqual(start.call_count, 1)
                self.assertFalse(worker._running.locked())

    def test_compiler_arguments_are_fixed_and_include_only_system_assemblies(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            system = root / "Windows" / "System32"
            args = worker._compiler(system, root)
            self.assertEqual(args[0], system.parent / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe")
            self.assertIn("/noconfig", args)
            self.assertIn("/nostdlib", args)
            self.assertEqual((root / "worker.cs").read_text("ascii"), worker._WORKER)
            self.assertEqual([f.name for f in root.iterdir()], ["worker.cs"])
            for path in (Path(arg[3:]) for arg in args[1:] if arg.startswith("/r:")):
                self.assertTrue(path.is_relative_to(system.parent))

    def test_worker_job_limits_bound_processes_memory_and_cpu(self):
        self.assertEqual(worker._limits(compiling=True).processes, 2)
        limits = worker._limits()
        self.assertEqual(limits.processes, 1)
        self.assertEqual(limits.flags, 0x230A)
        self.assertEqual(limits.memory, 384 * 1024 * 1024)
        self.assertEqual(limits.total, limits.memory)
        self.assertEqual(limits.process_time, 10 * 10_000_000)
        self.assertEqual(worker._SECONDS, 15)
        if ctypes.sizeof(worker.P) == 8:
            self.assertEqual(ctypes.sizeof(limits), 144)
            self.assertEqual(worker._Limits.processes.offset, 40)
            self.assertEqual(worker._Limits.memory.offset, 112)
            self.assertEqual(ctypes.sizeof(worker._Startup), 112)

    def test_only_exact_parent_identity_is_accepted_for_packaged_interpreters(self):
        def sid(*ids):
            return bytes([1, len(ids), 0, 0, 0, 0, 0, 15]) + struct.pack("<" + "I"*len(ids), *ids)
        family = (100, 200, 300, 400, 500, 600, 700)
        child = sid(2, *family, 800, 900, 1000, 1100)
        self.assertTrue(worker._identity_only(child, sid(3, *family)))
        for other in (sid(3, 1), sid(3, 2), sid(3, 3), sid(3, 4), sid(2, *family),
                      sid(3, *reversed(family)), sid(3, *family, 1), b""):
            self.assertFalse(worker._identity_only(child, other))

    def test_generated_sample_is_image_only_and_harness_checks_page_identity(self):
        with mock.patch.object(ocr_probe, "recognize_page", side_effect=[
                "RELAY SAMPLE 732", "FIRST PAGE 154", ValueError("could not read this PDF page")]) as read:
            with mock.patch("builtins.print"):
                ocr_probe.main()
        self.assertEqual([call.args[1] for call in read.call_args_list], [2, 1, 3])
        with mock.patch.object(ocr_probe, "recognize_page", return_value="FIRST PAGE 154"):
            with self.assertRaisesRegex(AssertionError, "page 2"):
                ocr_probe.main()


class WorkerExecutionTests(TestCase):
    def worker_apis(self, wait):
        functions = {name: mock.Mock(name=name, return_value=value) for name, value in (
            ("CloseHandle", 1), ("AssignProcessToJobObject", 1), ("ResumeThread", 1),
            ("TerminateJobObject", 1), ("TerminateProcess", 1), ("GetExitCodeProcess", 1),
        )}
        functions["WaitForSingleObject"] = mock.Mock(side_effect=wait)
        self.enterContext(mock.patch.object(worker, "_api", side_effect=lambda _lib, name, *_: functions[name]))
        self.enterContext(mock.patch.object(worker, "_check_token"))
        return functions

    def test_failure_remains_primary_when_resource_cleanup_is_denied(self):
        close = mock.Mock(side_effect=PermissionError("synthetic locked file"))
        with self.assertLogs(worker.__name__, level="WARNING"):
            with self.assertRaisesRegex(InterruptedError, "stopped"):
                with worker._worker_resources() as resources:
                    resources.callback(close)
                    raise InterruptedError("stopped")
        close.assert_called_once_with()
        with self.assertRaises(PermissionError):
            with worker._worker_resources() as resources:
                resources.callback(close)

    def test_thread_construction_failure_leaves_pipe_with_caller(self):
        close = mock.Mock()
        with mock.patch.object(worker.threading, "Thread", side_effect=RuntimeError("synthetic thread failure")):
            with self.assertRaisesRegex(RuntimeError, "thread failure"):
                with ExitStack() as resources:
                    resources.callback(close)
                    worker._pipe_io(resources, lambda: None)
        close.assert_called_once_with()

    def test_failed_termination_does_not_join_pending_pipe_io(self):
        functions = self.worker_apis(lambda *_: 258)
        functions["TerminateJobObject"].return_value = 0
        functions["TerminateProcess"].return_value = 0
        self.enterContext(mock.patch.object(worker, "_start", return_value=worker._Process(handle=1, thread=2)))
        release = Event()
        self.addCleanup(release.set)
        reader, writer = mock.MagicMock(), mock.MagicMock()
        read_started, write_started, read_closed, write_closed = Event(), Event(), Event(), Event()
        child_ends = iter(((mock.Mock(), writer), (reader, mock.Mock())))
        reader.close.side_effect = read_closed.set
        writer.close.side_effect = write_closed.set

        def pipe(read_stack, write_stack):
            read, write = next(child_ends)
            read_stack.callback(read.close)
            write_stack.callback(write.close)
            return read, write

        def delayed(started, reply):
            started.set()
            release.wait(2)
            return reply

        reader.read.side_effect = lambda _: delayed(read_started, b"late result")
        writer.write.side_effect = lambda data: delayed(write_started, len(data))
        self.enterContext(mock.patch.object(worker, "_pipe", side_effect=pipe))

        def timeout(_end, _cancelled):
            self.assertTrue(read_started.wait(1))
            self.assertTrue(write_started.wait(1))
            raise TimeoutError("synthetic deadline")

        with (mock.patch.object(worker, "_deadline", side_effect=[None, mock.DEFAULT], wraps=timeout),
              self.assertLogs(worker.__name__, level="WARNING") as log):
            with self.assertRaisesRegex(TimeoutError, "synthetic deadline"):
                worker._execute(None, 3, None, None, (), b"fixture", 0, None)

        self.assertIn("Could not confirm", log.output[0])
        self.assertFalse(read_closed.is_set())
        self.assertFalse(write_closed.is_set())
        functions["TerminateJobObject"].assert_called_once_with(3, 1)
        functions["TerminateProcess"].assert_called_once_with(1, 1)
        release.set()
        self.assertTrue(read_closed.wait(1))
        self.assertTrue(write_closed.wait(1))

    def test_normal_exit_collects_output_from_delayed_local_pipes(self):
        # A signalled worker handle can precede delivery of the pipe bytes.
        functions = self.worker_apis(lambda *_: 0)
        received = []

        def start(_k, _stack, _sid, child_in, child_out, _root, _command):
            input_fd, output_fd = os.dup(child_in.fileno()), os.dup(child_out.fileno())

            def echo():
                with os.fdopen(input_fd, "rb") as incoming, os.fdopen(output_fd, "wb") as outgoing:
                    time.sleep(0.02)
                    received.append(incoming.read())
                    outgoing.write(b"bounded result")

            Thread(target=echo, daemon=True).start()
            return worker._Process(handle=1, thread=2)

        with mock.patch.object(worker, "_start", side_effect=start):
            result = worker._execute(None, 3, None, None, (), b"fixture", time.monotonic() + 3, None)
        self.assertEqual(result, (0, b"bounded result"))
        self.assertEqual(received, [b"fixture"])
        functions["TerminateJobObject"].assert_not_called()
        functions["TerminateProcess"].assert_not_called()

    def test_cancellation_keeps_exception_and_stops_only_its_job(self):
        functions = self.worker_apis(lambda *_: 0)
        cancelled = Event()
        functions["ResumeThread"].side_effect = lambda _: cancelled.set() or 1
        with mock.patch.object(worker, "_start", return_value=worker._Process(handle=1, thread=2)):
            with self.assertRaises(InterruptedError):
                worker._execute(None, 3, None, None, (), b"", time.monotonic() + 3, cancelled.is_set)
        functions["TerminateJobObject"].assert_called_once_with(3, 1)
        functions["TerminateProcess"].assert_not_called()

    def test_assignment_failure_terminates_only_the_suspended_worker(self):
        functions = self.worker_apis(lambda *_: 0)
        functions["AssignProcessToJobObject"].side_effect = OSError("synthetic assignment failure")
        with mock.patch.object(worker, "_start", return_value=worker._Process(handle=1, thread=2)):
            with self.assertRaisesRegex(OSError, "synthetic assignment failure"):
                worker._execute(None, 3, None, None, (), b"", time.monotonic() + 3, None)
        functions["ResumeThread"].assert_not_called()
        functions["TerminateJobObject"].assert_not_called()
        functions["TerminateProcess"].assert_called_once_with(1, 1)
