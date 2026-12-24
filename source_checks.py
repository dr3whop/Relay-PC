"""Run the installed regression harness against an owner-approved source copy.

Only the caller grants execution. Temporary profiles and process lifetime limits
are for recovery, not a sandbox. Approved tests run as the current user.
"""
from contextlib import suppress
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time


_ROOT = Path(__file__).resolve().parent
_TIMEOUT = 600
_PHASES = {"dependencies": "Dependency checks", "python": "Python checks",
           "node": "JavaScript checks"}


def _ids(items):
    if not isinstance(items, list) or not items or any(
            not isinstance(item, str) or not item.strip() for item in items):
        raise ValueError
    names = set(items)
    if len(names) != len(items):
        raise ValueError
    return names


def _required(root):
    raw = (root / "tools/required_tests.json").read_text(encoding="utf-8-sig")
    suites = json.loads(raw)
    return {key: _ids(suites[key]) for key in ("python", "node")}


def _environment(home, node):
    paths = [node.parent, Path(sys.executable).parent]
    env = dict(USERPROFILE=home, HOME=home, LOCALAPPDATA=home, APPDATA=home,
               TMP=home, TEMP=home, TMPDIR=home, RELAY_NO_BROWSER="1")
    if os.name == "nt":
        system = Path(os.environ["SystemRoot"])
        # The offline launcher rehearsal runs Start.cmd in its own disposable copy.
        env.update(SYSTEMROOT=system, WINDIR=system, COMSPEC=system/"System32/cmd.exe",
                   PATHEXT=".COM;.EXE;.BAT;.CMD", SYSTEMDRIVE=home, PROGRAMDATA=home)
        paths.extend([system/"System32", system])
    else:
        paths.extend(os.defpath.split(os.pathsep))
    env["PATH"] = os.pathsep.join(map(str, paths))
    return {key: str(value) for key, value in env.items()}


def _windows(command, home, env, stop, healthy=None):
    """Assign before resuming the venv launcher, which spawns the real Python."""
    from tools.offline_container import C, Container, D, H, JobLimits, P, Process, S, Startup, T, W, _api, _check, ref
    job = Container(None, None)
    k = job.k
    try:
        info = Startup(cb=Startup.attributes.offset)
        proc = Process()
        args = C.create_unicode_buffer(subprocess.list2cmdline(command))
        block = C.create_unicode_buffer("".join(f"{key}={env[key]}\0" for key in sorted(env, key=str.upper)))
        flags = 0x404  # CREATE_UNICODE_ENVIRONMENT, CREATE_SUSPENDED.
        if healthy is None:
            flags |= 0x08000000  # CREATE_NO_WINDOW
        elif env.get("RELAY_NO_BROWSER"):
            # Give a hidden installation its own console for a future graceful stop.
            flags |= 0x10  # CREATE_NEW_CONSOLE
            info.flags, info.show = 1, 0  # STARTF_USESHOWWINDOW, SW_HIDE
        _check(_api(k, "CreateProcessW", W.BOOL, T,P,P,P,W.BOOL,D,P,T,P,P)(
            str(command[0]), args, None, None, False, flags, block, str(home), ref(info), ref(proc)))
        job.handles.append(proc.handle)
        try:
            _check(_api(k, "AssignProcessToJobObject", W.BOOL, H,H)(job.job, proc.handle))
            _check(_api(k, "ResumeThread", D,H)(proc.thread) != 0xffffffff)
        except BaseException:
            _api(k, "TerminateProcess", W.BOOL, H,D)(proc.handle, 1)
            raise
        finally:
            job.close(proc.thread)
        while (rc := job.wait(proc, 0.25 if healthy else 0.1)) is None:
            stop()
            if healthy is not None and healthy():
                stop()
                if job.wait(proc, 0) is not None:
                    raise OSError
                # This worker is now the active server. Release it without killing
                # either the venv launcher or its child interpreter.
                limits = JobLimits()
                _check(_api(k, "SetInformationJobObject", W.BOOL, H,D,P,D)(
                    job.job, 9, ref(limits), C.sizeof(limits)))
                job.close(job.handles.pop())
                return
        if healthy is not None:
            raise OSError
        return rc
    finally:
        try:
            if job.handles:
                # A job can report zero active children before Windows releases
                # their directory handles. Wait on the actual processes, too.
                ids = (D * 2050)()
                _check(_api(k, "QueryInformationJobObject", W.BOOL, H,D,P,D,P)(
                    job.job, 3, ids, C.sizeof(ids), None))
                for pid in C.cast(ref(ids, 8), C.POINTER(S * ids[1])).contents:
                    if pid != proc.pid:
                        handle = _api(k, "OpenProcess", H,D,W.BOOL,D)(0x100000, False, pid)
                        if handle:
                            job.handles.append(handle)
        finally:
            job.finish()


def probe_server(command, root, env, healthy):
    """Release only a live, healthy Windows service. Terminate unsuccessful trials."""
    deadline = time.monotonic() + 35
    def timeout():
        if time.monotonic() >= deadline:
            raise TimeoutError
    try:
        if os.name != "nt" or not callable(healthy):
            raise OSError
        _windows(command, root, env, timeout, healthy)
    except Exception:
        raise ValueError("The updated server failed its startup check.") from None


def _execute(command, home, env, stop):
    if os.name == "nt":
        return _windows(command, home, env, stop)
    with subprocess.Popen(command, cwd=home, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          start_new_session=True) as proc:
        try:
            while proc.poll() is None:
                stop()
                time.sleep(0.1)
            return proc.returncode
        finally:
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)


class _Interrupted(Exception):
    pass


def _wait_for_folder(folder):
    """Wait out transient Windows sharing violations before temporary cleanup."""
    from tools.offline_container import C, D, H, P, T, W, _api
    kernel = C.WinDLL("kernel32", use_last_error=True)
    open_dir = _api(kernel, "CreateFileW", H, T,D,D,P,D,D,H)
    deadline = time.monotonic() + 3
    while True:
        # Request DELETE access without changing the directory. Share all modes.
        handle = open_dir(str(folder), 0x10000, 7, None, 3, 0x02000000, None)
        if handle != H(-1).value:
            _api(kernel, "CloseHandle", W.BOOL, H)(handle)
            return
        error = C.get_last_error()
        if error != 32 or time.monotonic() >= deadline:
            raise C.WinError(error)
        time.sleep(0.05)


def _phase(candidate, phase, node, stop):
    with TemporaryDirectory(prefix="relay-check-") as folder:
        home = Path(folder)
        command = [sys.executable, "-I", "-B", str(_ROOT/"source_checks.py"),
                   phase, str(candidate), str(node)]
        stop()
        try:
            status = _execute(command, home, _environment(home, node), stop)
        finally:
            if os.name == "nt":
                _wait_for_folder(home)
                _wait_for_folder(candidate)
        receipt = home / "passed.json"
        if status or receipt.stat().st_size > 4 * 1024 * 1024:
            raise ValueError
        return json.loads(receipt.read_text(encoding="utf-8"))


def run(candidate, cancelled, changed=()):
    """Check the entire candidate, including unchanged files and both test lists."""
    deadline = time.monotonic() + _TIMEOUT

    def stop():
        if cancelled():
            raise _Interrupted("Testing cancelled.")
        if time.monotonic() >= deadline:
            raise _Interrupted("Testing timed out.")

    failure = "The source copy or required test list is incomplete."
    try:
        stop()
        root = Path(candidate).resolve(strict=True)
        if _ROOT.is_relative_to(root) or not (root / "relay.py").is_file():
            raise ValueError
        required, proposed = _required(_ROOT), _required(root)
        if any(not ids <= proposed[key] for key, ids in required.items()):
            raise ValueError
        failure = "Node.js is unavailable for testing."
        node = Path(shutil.which("node.exe" if os.name == "nt" else "node"))
        if not node.is_absolute() or node.resolve(strict=True).is_relative_to(root):
            raise ValueError
        counts = {}
        for phase, label in _PHASES.items():
            stop()
            failure = label + " failed or did not finish."
            result = _phase(root, phase, node, stop)
            stop()
            if phase == "dependencies":
                if result is not True:
                    raise ValueError
            else:
                passed = _ids(result)
                if not proposed[phase] <= passed:
                    raise ValueError
                counts[phase] = len(passed)
        return (f"{counts['python']} Python and {counts['node']} JavaScript tests "
                "and dependency checks passed.")
    except _Interrupted as exc:
        failure = str(exc)
    except Exception:
        pass
    raise ValueError(failure) from None


def _worker(phase, root, node):
    # Keep this module distinct from candidate tests importing tools.patch_report.
    spec = importlib.util.spec_from_file_location("_installed_report", _ROOT/"tools/patch_report.py")
    report = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(report)
    sys.path.remove(str(_ROOT))
    report.ROOT = root
    if phase == "dependencies":
        # -I keeps the candidate off pip's module search path.
        command = report.run_command
        report.run_command = lambda args: command([sys.executable, "-I", *args[1:]])
        return report.dependencies()[0]
    required = _required(root)[phase]
    if phase == "python":
        for path in root.rglob("*.py"):
            compile(path.read_bytes(), str(path), "exec", dont_inherit=True)
        os.chdir(root)
        sys.path.insert(0, str(root))
        summary = report.run_python(required)
    elif phase == "node":
        from types import SimpleNamespace
        report.shutil = SimpleNamespace(which=lambda _: str(node))
        for path in root.rglob("*.js"):
            if report.run_command([str(node), "--check", str(path)]).returncode:
                raise ValueError
        summary = report.run_node(required)
    if not summary["ok"]:
        raise ValueError
    return sorted(summary["results"])


if __name__ == "__main__":
    output = Path.cwd() / "passed.json"
    result = _worker(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
    with output.open("x", encoding="utf-8") as f:
        json.dump(result, f)
