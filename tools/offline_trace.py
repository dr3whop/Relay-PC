"""Count outbound Winsock attempts for an isolated Windows job, without an ETL file.

Use a fresh job, enter the context before launching anything and close all child
processes before leaving it. Keep the job handle open until the context exits.
No address, hostname, PID, packet or unrelated event is included in the report.
This observes two Windows event providers. It cannot certify the entire OS.
"""
import ctypes as C
from ipaddress import ip_address
import os
from struct import unpack_from
from threading import Thread
from uuid import UUID, uuid4


_AFD = UUID("e53c6823-7bb8-44bb-90dc-3f86090d48a6").bytes_le
_DNS = UUID("1c95126e-7eea-49a9-a3fe-a378b03ddb4d").bytes_le
# Event pairs for sendto, connect and ConnectEx in the Windows 11 AFD manifest.
_EVENTS = {_AFD: (1005, 1007, 1017, 1018, 1020, 1021), _DNS: (3006,)}


def _local(addr):
    ip = ip_address(addr)
    return ip.is_loopback or (ip.version == 6 and ip.ipv4_mapped is not None
                              and ip.ipv4_mapped.is_loopback)


def _destination(kind, raw):
    """Read only the sockaddr in a 64-bit v0 Winsock entry event."""
    if len(raw) < 4:
        raise ValueError("Missing entry marker")
    if unpack_from("<I", raw)[0] == 1:  # Completion of an earlier attempt.
        return None
    if raw[:4] != bytes(4) or kind not in (1007, 1018, 1021):
        raise ValueError("An attempt had no recognized destination")
    offset = 48 if kind == 1007 else 44
    addr = raw[offset:]
    if len(addr) < 2 or len(addr) != unpack_from("<I", raw, offset - 4)[0]:
        raise ValueError("Invalid socket address length")
    family = unpack_from("<H", addr)[0]
    if family == 2 and len(addr) == 16:  # AF_INET
        return _local(addr[4:8])
    if family == 23 and len(addr) == 28:  # AF_INET6
        return _local(addr[8:24])
    raise ValueError("Unknown socket address family")


def _local_query(raw):
    text = raw[:512]
    end = next((i for i in range(0, len(text), 2) if text[i:i+2] == b"\0\0"), None)
    if not end:
        raise ValueError("Malformed DNS query")
    name = text[:end].decode("utf-16-le").lower().rstrip(".")
    if name == "localhost":
        return True
    try:
        return _local(name)
    except ValueError:
        return False


# Native x64 layouts from evntrace.h, evntcons.h, evntprov.h and winnt.h.
# Unused fixed-size sections are opaque. Assert offsets before registering.
_B, _W, _D, _Q, _P = C.c_ubyte, C.c_uint16, C.c_uint32, C.c_uint64, C.c_void_p
_GUID = _B * 16


class _Properties(C.Structure):
    _fields_ = [("total", _D), ("wnode_unused", _B * 36), ("clock", _D), ("flags", _D),
                ("buffer_config", _D * 4), ("mode", _D), ("flush", _D),
                ("unused", _D * 4), ("lost", _D), ("written", _D),
                ("lost_log", _D), ("lost_real", _D), ("thread", _P),
                ("file_offset", _D), ("name_offset", _D), ("names", C.c_wchar * 2048)]


class _Filter(C.Structure):
    _fields_ = [("ptr", _Q), ("size", _D), ("kind", _D)]


class _Enable(C.Structure):
    _fields_ = [("version", _D), ("options", _D * 2), ("source", _GUID),
                ("filters", C.POINTER(_Filter)), ("count", _D)]


class _Record(C.Structure):
    _fields_ = [("size", _W), ("kind", _W), ("flags", _W), ("property", _W),
                ("thread", _D), ("pid", _D), ("time", _Q), ("provider", _GUID),
                ("event", _W), ("version", _B), ("unused", _B * 13),
                ("cpu", _Q), ("activity", _GUID), ("buffer", _D), ("count", _W),
                ("length", _W), ("extensions", _P), ("data", _P), ("context", _P)]


_Callback = getattr(C, "WINFUNCTYPE", C.CFUNCTYPE)(None, C.POINTER(_Record))


class _Log(C.Structure):
    _fields_ = [("file", _P), ("name", C.c_wchar_p), ("now", _Q), ("buffers", _D),
                ("mode", _D), ("current_event", _B * 88), ("log_header", _B * 280),
                ("buffer_callback", _P), ("size", _D), ("filled", _D), ("lost", _D),
                ("callback", _Callback), ("kernel", _D), ("context", _P)]


def _check(code):
    if code:
        raise C.WinError(code)


class _Job:
    """Receive only this job's process notifications, including short-lived pip jobs."""
    def __init__(self, handle):
        self.handle = _P(handle)
        self.api = C.WinDLL("kernel32", use_last_error=True)
        self.api.CreateIoCompletionPort.restype = _P
        self.port = _P(self.api.CreateIoCompletionPort(_P(-1), None, None, 1))
        if not self.port:
            raise C.WinError(C.get_last_error())
        try:
            self._associate(self.port)
        except BaseException:
            self.api.CloseHandle(self.port)
            raise

    def _associate(self, port):
        association = (_P * 2)(1, port)
        # JobObjectAssociateCompletionPortInformation
        if not self.api.SetInformationJobObject(self.handle, 7, association, C.sizeof(association)):
            raise C.WinError(C.get_last_error())

    def drain(self, pids):
        msg, key, payload = _D(), _P(), _P()
        while self.api.GetQueuedCompletionStatus(self.port, C.byref(msg), C.byref(key),
                                                 C.byref(payload), 0):
            if msg.value == 6:  # JOB_OBJECT_MSG_NEW_PROCESS
                pids.add(payload.value)
        error = C.get_last_error()
        if error != 258:  # WAIT_TIMEOUT, queue empty
            _check(error)

    def counts(self):
        # Four LARGE_INTEGER times, then PageFaults, TotalProcesses, ActiveProcesses,
        # TotalTerminatedProcesses in JOBOBJECT_BASIC_ACCOUNTING_INFORMATION.
        accounting = (_D * 12)()
        if not self.api.QueryInformationJobObject(self.handle, 1, accounting,
                                                  C.sizeof(accounting), None):
            raise C.WinError(C.get_last_error())
        return accounting[9], accounting[10]

    def close(self):
        try:
            self._associate(None)
        finally:
            self.api.CloseHandle(self.port)


class NetworkTrace:
    """Real-time session. Register roots with watch(pid) before resuming them."""
    def __init__(self, job=None):
        self.job = job
        self._watcher = None
        self._pids = set()
        self._roots = set()
        self._issues = set()
        self._done = False
        self._lost = self._local = self._external = self._dns = 0
        self._session = _Q()
        self._consumer = None
        self._thread = None

    def watch(self, pid):
        if type(pid) is not int or pid <= 0 or self._done:
            raise ValueError("Register a live test process before it starts")
        self._roots.add(pid)
        if self.job is None:
            self._pids.add(pid)

    def _receive(self, pointer):
        try:
            record = pointer.contents
            provider = bytes(record.provider)
            if record.event not in _EVENTS.get(provider, ()):
                return
            if record.pid not in self._pids:
                if self._watcher:
                    self._watcher.drain(self._pids)
                if record.pid not in self._pids:
                    return  # Discard before reading any unrelated payload.
            if record.version != 0 or not record.data:
                raise ValueError("Unrecognized event version")
            if provider == _DNS:
                if not _local_query(C.string_at(record.data, min(record.length, 512))):
                    self._dns += 1
            else:
                if not record.flags & 0x40:  # EVENT_HEADER_FLAG_64_BIT_HEADER
                    raise ValueError("Expected x64 AFD")
                local = _destination(record.event, C.string_at(record.data, min(record.length, 128)))
                if local is True:
                    self._local += 1
                elif local is False:
                    self._external += 1
        except Exception:
            self._issues.add("Unrecognized network event or missing process notification")

    def _enable(self, provider, ids):
        # EVENT_FILTER_TYPE_EVENT_ID limits the live feed. The callback applies
        # the job filter before reading any destination. No trace file is created.
        events = (_W * (len(ids) + 2))(1, len(ids), *ids)
        descriptor = _Filter(C.addressof(events), C.sizeof(events), 0x80000200)
        params = _Enable(version=2, filters=C.pointer(descriptor), count=1)
        guid = _GUID.from_buffer_copy(provider)
        _check(self._api.EnableTraceEx2(self._session, C.byref(guid), 1, 5, _Q(-1),
                                        _Q(0), 2000, C.byref(params)))

    def _consume(self):
        if self._api.ProcessTrace(C.byref(self._consumer), 1, None, None):
            self._issues.add("Windows trace consumer failed")

    def __enter__(self):
        if (os.name != "nt" or C.sizeof(_P) != 8 or _Record.data.offset != 96
                or _Log.callback.offset != 424 or _Properties.names.offset != 120):
            raise OSError("The native network check needs 64-bit Windows and 64-bit Python")
        if self._done or self._session.value:
            raise ValueError("Create a fresh trace for each run")
        self._api = C.WinDLL("advapi32", use_last_error=True)
        self._api.OpenTraceW.restype = _Q
        self._props = _Properties(total=C.sizeof(_Properties), clock=1, flags=0x20000,
                                  mode=0x100, flush=1, name_offset=_Properties.names.offset)
        name = "Relay-Offline-" + uuid4().hex
        _check(self._api.StartTraceW(C.byref(self._session), name, C.byref(self._props)))
        try:
            if self.job is not None:
                self._watcher = _Job(self.job)
            for provider, ids in _EVENTS.items():
                self._enable(provider, ids)
            self._log = _Log(name=name, mode=0x10000100, callback=_Callback(self._receive))
            handle = self._api.OpenTraceW(C.byref(self._log))
            if handle == _Q(-1).value:
                raise C.WinError(C.get_last_error())
            self._consumer = _Q(handle)
            self._thread = Thread(target=self._consume, name="Relay network audit", daemon=True)
            self._thread.start()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *args):
        try:
            code = self._api.ControlTraceW(self._session, None, C.byref(self._props), 1)
            self._lost = self._props.lost + self._props.lost_real + self._props.lost_log
            if self._thread and self._thread.ident is not None:
                self._thread.join(5)
                if self._thread.is_alive():
                    self._issues.add("Windows trace consumer did not drain")
            if self._consumer:
                if self._api.CloseTrace(self._consumer):
                    self._issues.add("Windows trace did not close cleanly")
            _check(code)
            if self._watcher:
                self._watcher.drain(self._pids)
                total, active = self._watcher.counts()
                if total != len(self._pids) or not self._roots.issubset(self._pids):
                    self._issues.add("Incomplete job membership")
                if active:
                    self._issues.add("Processes still running at trace shutdown")
            self._done = True
        finally:
            if self._watcher:
                self._watcher.close()

    def report(self):
        issues = set(self._issues)
        if not self._done:
            issues.add("Audit has not finished")
        if self._lost:
            issues.add("Lost trace events or buffers")
        if not self._local:
            issues.add("No loopback socket control observed")
        status = "FAIL" if self._external or self._dns else "INCOMPLETE" if issues else "PASS"
        return dict(status=status, loopback=self._local, external=self._external, dns=self._dns,
                    lost=self._lost, processes=len(self._pids), issues=sorted(issues))
