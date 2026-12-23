"""Launch only disposable Relay test copies inside a fresh Windows AppContainer.

No network capabilities, loopback exemptions, global policy changes or inherited
handles. Only the temporary directory is given an ACL for this random SID.
"""
from contextlib import contextmanager
import ctypes as C
from ctypes import wintypes as W
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4


P = C.c_void_p
D = W.DWORD
S = C.c_size_t
H = W.HANDLE
T = W.LPCWSTR
ref = C.byref


class Startup(C.Structure):
    _fields_ = [("cb", D), ("reserved", P), ("desktop", P), ("title", P),
                ("geometry", D * 7), ("flags", D), ("show", W.WORD),
                ("reserved_size", W.WORD), ("reserved_pointer", P),
                ("stdin", H), ("stdout", H), ("stderr", H), ("attributes", P)]


class Process(C.Structure):
    _fields_ = [("handle", H), ("thread", H), ("pid", D), ("tid", D)]


class Capabilities(C.Structure):
    _fields_ = [("sid", P), ("list", P), ("count", D), ("reserved", D)]


class JobLimits(C.Structure):
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, 64-bit Windows only.
    _fields_ = [("process_time", C.c_int64), ("job_time", C.c_int64),
                ("flags", D), ("rest", C.c_byte * 124)]


def _check(ok):
    if not ok:
        raise C.WinError(C.get_last_error())


def _api(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.argtypes = args
    fn.restype = result
    return fn


class Container:
    def __init__(self, root, sid):
        self.root = root
        self.sid = sid
        self.handles = []
        self.k = k = C.WinDLL("kernel32", use_last_error=True)
        self.close = _api(k, "CloseHandle", W.BOOL, H)
        self.job = _api(k, "CreateJobObjectW", H, P, T)(None, None)
        _check(self.job)
        # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE. Children automatically stay in this job.
        limits = JobLimits(flags=0x2000)
        try:
            _check(_api(k, "SetInformationJobObject", W.BOOL, H, D, P, D)(
                self.job, 9, ref(limits), C.sizeof(limits)))
        except BaseException:
            self.close(self.job)
            raise

    def start(self, command, env, monitor=None):
        k = self.k
        caps = Capabilities(sid=self.sid)
        init = _api(k, "InitializeProcThreadAttributeList", W.BOOL, P, D, D, P)
        size = S()
        init(None, 1, 0, ref(size))
        buf = C.create_string_buffer(size.value)
        _check(init(buf, 1, 0, ref(size)))
        try:
            _check(_api(k, "UpdateProcThreadAttribute", W.BOOL, P,D,S,P,S,P,P)(
                buf, 0, 0x20009, ref(caps), C.sizeof(caps), None, None))
            info = Startup(cb=C.sizeof(Startup), attributes=C.cast(buf, P))
            proc = Process()
            args = C.create_unicode_buffer(subprocess.list2cmdline(list(map(str, command))))
            block = C.create_unicode_buffer("".join(f"{n}={v}\0" for n,v in sorted(env.items())))
            # EXTENDED_STARTUPINFO_PRESENT, CREATE_UNICODE_ENVIRONMENT,
            # CREATE_NO_WINDOW, CREATE_SUSPENDED.
            _check(_api(k, "CreateProcessW", W.BOOL, T,P,P,P,W.BOOL,D,P,T,P,P)(
                str(command[0]), args, None, None, False, 0x08080404, block,
                str(self.root), ref(info), ref(proc)))
        finally:
            _api(k, "DeleteProcThreadAttributeList", None, P)(buf)
        self.handles.append(proc.handle)
        try:
            _check(_api(k, "AssignProcessToJobObject", W.BOOL, H,H)(self.job,proc.handle))
            if monitor:
                monitor.watch(proc.pid)
            _check(_api(k, "ResumeThread", D, H)(proc.thread) != 0xffffffff)
        except BaseException:
            _api(k, "TerminateProcess", W.BOOL, H,D)(proc.handle, 1)
            raise
        finally:
            self.close(proc.thread)
        return proc

    def wait(self, proc, seconds):
        rc = _api(self.k, "WaitForSingleObject", D,H,D)(proc.handle, int(seconds*1000))
        if rc == 258:
            return None
        _check(rc == 0)
        code = D()
        _check(_api(self.k,"GetExitCodeProcess",W.BOOL,H,P)(proc.handle, ref(code)))
        return code.value

    def contains(self, pid):
        # Query only the identities of our own disposable processes.
        result = (D * 258)()
        _check(_api(self.k,"QueryInformationJobObject",W.BOOL,H,D,P,D,P)(
            self.job, 3, ref(result), C.sizeof(result), None))
        return pid in C.cast(ref(result, 8), C.POINTER(S * result[1])).contents

    def finish(self):
        self.close(self.job)
        for handle in self.handles:
            _api(self.k, "WaitForSingleObject", D,H,D)(handle, 5000)
            self.close(handle)


@contextmanager
def isolated():
    if os.name != "nt" or C.sizeof(P) != 8:
        raise OSError("Use a 64-bit Windows interpreter.")
    u = C.WinDLL("userenv", use_last_error=True)
    a = C.WinDLL("advapi32", use_last_error=True)
    k = C.WinDLL("kernel32", use_last_error=True)
    name = "Relay.Offline." + uuid4().hex
    sid = P()
    status = _api(u, "CreateAppContainerProfile", C.c_long, T,T,T,P,D,P)(
        name, name, "Temporary Relay offline checks", None, 0, ref(sid))
    if status:
        raise OSError(f"Could not create the temporary AppContainer ({status:#x}).")
    try:
        ptr = W.LPWSTR()
        _check(_api(a, "ConvertSidToStringSidW",W.BOOL,P,P)(sid,ref(ptr)))
        identity = ptr.value
        _api(k,"LocalFree",P,P)(ptr)
        system = Path(os.environ["SystemRoot"]) / "System32"
        with TemporaryDirectory(prefix="relay-check-", dir=Path.home()) as tmp:
            root = Path(tmp)
            for flags in (["/grant", f"*{identity}:(OI)(CI)M"],
                          ["/setintegritylevel", "(OI)(CI)L"]):
                subprocess.run([system/"icacls.exe",root,*flags],check=True,capture_output=True)
            session = Container(root, sid)
            try:
                yield session
            finally:
                session.finish()
    finally:
        _api(a, "FreeSid", P,P)(sid)
        if _api(u, "DeleteAppContainerProfile", C.c_long,T)(name):
            raise OSError("Windows could not remove the temporary offline test profile.")
