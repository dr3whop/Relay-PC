"""Measure the installed synthetic worker probe and its complete process tree on Windows.

Run python -B -m tools.worker_trace ocr. The parent test harness uses one
loopback socket as a positive control. The OCR children run inside their own
restricted AppContainer. No real profile, CLI document, PID or trace file.
"""
import argparse
import ctypes as C
from ctypes import wintypes as W
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory
import time

from tools.disconnected import _control, _interpreter
from tools.offline_container import Container, D, H, P, T, Startup, Process, _api, _check, ref
from tools.offline_trace import NetworkTrace


ROOT = Path(__file__).resolve().parents[1]
PROBES = {"ocr": "tools.ocr_probe", "code": "tools.code_probe", "speech": "tools.speech_probe",
          "repository": "tests.test_repository_worker"}
CHECK = """
import socket,sys,runpy
from pathlib import Path
with socket.socket() as server, socket.socket() as client:
    server.bind(('127.0.0.1',0))
    server.listen()
    client.settimeout(2)
    client.connect(server.getsockname())
sys.path[:0] = sys.argv[1:3]
runpy.run_module(sys.argv[3],run_name="__main__")
Path("completed").write_text(sys.argv[3], encoding="ascii")
"""


def _launch(box, trace, name):
    # The synthetic driver needs the normal Windows host to create its own
    # isolated workers. Use only the outer job for tracking and cleanup.
    system = Path(os.environ["SystemRoot"])
    env = dict(SYSTEMROOT=system, WINDIR=system, PATH=system/"System32",
               TEMP=box.root, TMP=box.root, LOCALAPPDATA=box.root, APPDATA=box.root, USERPROFILE=box.root)
    block = C.create_unicode_buffer("".join(f"{n}={v}\0" for n,v in sorted(env.items())))
    # A Store activation alias can hand execution to a process outside this
    # job. Run the copied interpreter directly and skip site-specific startup.
    python = str(_interpreter(box.root))
    command = [python, "-I", "-S", "-B", "-X", "utf8", "-c", CHECK, str(ROOT),
               sysconfig.get_path("purelib"), PROBES[name]]
    args = C.create_unicode_buffer(subprocess.list2cmdline(command))
    k = box.k
    info, proc = Startup(cb=Startup.attributes.offset), Process()
    _check(_api(k, "CreateProcessW", W.BOOL, T,P,P,P,W.BOOL,D,P,T,P,P)(
        python, args, None, None, False, 0x08000404, block, str(box.root), ref(info), ref(proc)))
    box.handles.append(proc.handle)
    try:
        _check(_api(k, "AssignProcessToJobObject", W.BOOL, H,H)(box.job,proc.handle))
        trace.watch(proc.pid)
        _check(_api(k, "ResumeThread", D, H)(proc.thread) != 0xffffffff)
    except BaseException:
        _api(k, "TerminateProcess", W.BOOL, H,D)(proc.handle, 1)
        raise
    finally:
        box.close(proc.thread)
    return box.wait(proc, 90)


def measure(name):
    if os.name != "nt" or C.sizeof(P) != 8 or name not in PROBES:
        raise ValueError("Use a supported probe on 64-bit Windows.")
    _control()
    with TemporaryDirectory(prefix="relay-probe-") as folder:
        job = Container(Path(folder), None)
        try:
            with NetworkTrace(job=job.job) as trace:
                code = _launch(job, trace, name)
                time.sleep(0.5)
            report = trace.report()
            print(name, "probe exit", code, report)
            if (code != 0 or report["status"] != "PASS" or report["loopback"] != 1
                    or report["processes"] < 4 or (job.root/"completed").read_text("ascii") != PROBES[name]):
                raise ValueError("Worker check failed or observation incomplete.")
        finally:
            job.finish()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("probe", choices=sorted(PROBES))
    measure(parser.parse_args().probe)
