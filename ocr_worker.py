"""Read one already-authorized PDF page in a disposable Windows AppContainer.

The parent passes only bytes, never paths or a user's environment. There is no
unsandboxed retry. Recheck the source hash and session before displaying the
returned text as an unverified OCR transcription.
"""
import base64
import binascii
from concurrent.futures import Future
from contextlib import ExitStack, contextmanager
import ctypes as C
import logging
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
from uuid import uuid4


MAX_PDF = 8 * 1024 * 1024
MAX_PAGE = 160
MAX_CHARS = 8192
_MAX_OUTPUT = 44_000
_SECONDS = 15
_MEMORY = 384 * 1024 * 1024
_running = threading.Lock()
_UNAVAILABLE = "Windows OCR could not start in isolation. No other reader was used."


# The installed .NET Framework and Windows metadata project WinRT directly.
# Compiler inputs are fixed source and system assemblies, never PDF data.
_WORKER = r"""
using System;
using System.Text;
using System.Threading;
using Windows.Foundation;
using Windows.Data.Pdf;
using Windows.Globalization;
using Windows.Graphics.Imaging;
using Windows.Media.Ocr;
using Windows.Storage.Streams;

class Worker {
    static string stage = "runtime";
    static void Require(bool pass) { if (!pass) throw new InvalidOperationException(); }

    static T Wait<T>(IAsyncOperation<T> operation) {
        while (operation.Status == AsyncStatus.Started) Thread.Sleep(5);
        return operation.GetResults();
    }
    static void Wait(IAsyncAction operation) {
        while (operation.Status == AsyncStatus.Started) Thread.Sleep(5);
        operation.GetResults();
    }
    static string ReadPage() {
        stage = "language";
        var engine = OcrEngine.TryCreateFromLanguage(new Language("en-US"));
        Require(engine != null);
        stage = "input";
        int number = int.Parse(Console.ReadLine());
        var bytes = Convert.FromBase64String(Console.ReadLine());
        Require(number >= 1 && number <= 160 && bytes.Length <= 8388608);
        using (var input = new InMemoryRandomAccessStream()) {
            using (var writer = new DataWriter(input)) {
                writer.WriteBytes(bytes);
                Require(Wait(writer.StoreAsync()) == bytes.Length);
                writer.DetachStream();
            }
            input.Seek(0);
            stage = "pdf";
            var pdf = Wait(PdfDocument.LoadFromStreamAsync(input));
            Require(!pdf.IsPasswordProtected && pdf.PageCount <= 160 && number <= pdf.PageCount);
            using (var page = pdf.GetPage((uint)(number - 1)))
            using (var image = new InMemoryRandomAccessStream()) {
                stage = "render";
                double width = page.Size.Width, height = page.Size.Height;
                Require(width >= 1 && height >= 1 && width <= 10000 && height <= 10000);
                uint side = Math.Min(2400u, OcrEngine.MaxImageDimension);
                // Windows may scale the requested dimensions with desktop DPI.
                double scale = Math.Min(2.5, (side / 2.0) / Math.Max(width, height));
                var options = new PdfPageRenderOptions {
                    DestinationWidth = (uint)Math.Round(width * scale),
                    DestinationHeight = (uint)Math.Round(height * scale)
                };
                Require(options.DestinationWidth > 0 && options.DestinationHeight > 0);
                Wait(page.RenderToStreamAsync(image, options));
                Require(image.Size > 0 && image.Size <= 16777216);
                image.Seek(0);
                stage = "decode";
                var decoder = Wait(BitmapDecoder.CreateAsync(image));
                Require(decoder.PixelWidth <= side && decoder.PixelHeight <= side);
                using (var bitmap = Wait(decoder.GetSoftwareBitmapAsync())) {
                    stage = "recognize";
                    var result = Wait(engine.RecognizeAsync(bitmap));
                    Require(result.Text.Length <= 8192);
                    return result.Text;
                }
            }
        }
    }

    [MTAThread]
    public static int Main() {
        try {
            var text = ReadPage();
            Console.WriteLine(Convert.ToBase64String(Encoding.UTF8.GetBytes(text)));
            return 0;
        } catch {
            Console.Error.WriteLine(stage);
            return 1;
        }
    }
}
"""


# 64-bit Win32 structures. Child creation follows tools/offline_container.py,
# adding a restricted handle list and bounded job without a filesystem profile.
P, D, S, T = C.c_void_p, C.c_uint32, C.c_size_t, C.c_wchar_p
ref = C.byref


class _Startup(C.Structure):
    _fields_ = [("cb", D), ("reserved", P), ("desktop", P), ("title", P),
                ("geometry", D * 7), ("flags", D), ("show", C.c_uint16),
                ("reserved_size", C.c_uint16), ("reserved_pointer", P),
                ("stdin", P), ("stdout", P), ("stderr", P), ("attributes", P)]


class _Process(C.Structure):
    _fields_ = [("handle", P), ("thread", P), ("pid", D), ("tid", D)]


class _Capabilities(C.Structure):
    _fields_ = [("sid", P), ("capabilities", P), ("count", D), ("reserved", D)]


class _Limits(C.Structure):
    _fields_ = [("process_time", C.c_int64), ("job_time", C.c_int64), ("flags", D),
                ("min_ws", S), ("max_ws", S), ("processes", D), ("affinity", S),
                ("priority", D), ("schedule", D), ("io", C.c_uint64 * 6),
                ("memory", S), ("total", S), ("peak", S), ("peak_total", S)]


def _limits(*, compiling=False):
    # Kill on close, job and process memory, active process count, CPU time.
    # The compiler alone needs one child for the Windows resource compiler.
    return _Limits(flags=0x2000 | 0x200 | 0x100 | 0x8 | 0x2, processes=2 if compiling else 1,
                   process_time=10 * 10_000_000, memory=_MEMORY, total=_MEMORY)


def _api(lib, name, result, *types):
    f = getattr(lib, name)
    f.argtypes, f.restype = types, result
    return f


def _check(ok):
    if not ok:
        raise C.WinError(C.get_last_error())


def _identity_only(container, capability):
    # A packaged host can produce a child SID with four private subauthorities.
    # Windows then supplies its parent identity as S-1-15-3-<same seven IDs>.
    # Accept no general network, filesystem or extra capability SID.
    return (len(container) == 56 and container.startswith(b"\x01\x0c\0\0\0\0\0\x0f\x02\0\0\0")
            and capability == b"\x01\x08\0\0\0\0\0\x0f\x03\0\0\0" + container[12:40])


def _check_token(process, sid, close):
    """Check AppContainer identity and reject any other grants before resuming."""
    a = C.WinDLL("advapi32", use_last_error=True)
    token, used = P(), D()
    _check(_api(a, "OpenProcessToken", D, P, D, P)(process, 8, ref(token)))
    try:
        query = _api(a, "GetTokenInformation", D, P, D, P, D, P)
        flag, caps, identity = D(), C.create_string_buffer(256), C.create_string_buffer(256)
        _check(query(token, 29, ref(flag), 4, ref(used)))
        _check(query(token, 30, caps, C.sizeof(caps), ref(used)))
        _check(query(token, 31, identity, C.sizeof(identity), ref(used)))
        count = D.from_buffer(caps).value
        if (flag.value != 1 or count > 1 or not P.from_buffer(identity).value
                or not _api(a, "EqualSid", D, P, P)(P.from_buffer(identity), sid)):
            raise OSError("Unverified OCR process.")
        if count:
            length = _api(a, "GetLengthSid", D, P)
            cap = P.from_buffer(caps, 8)
            if not cap.value or not _identity_only(C.string_at(sid, length(sid)), C.string_at(cap, length(cap))):
                raise OSError("Unverified OCR capability.")
    finally:
        close(token)


def _system(k):
    path = C.create_unicode_buffer(32768)
    size = _api(k, "GetSystemDirectoryW", D, P, D)(path, len(path))
    _check(0 < size < len(path))
    return Path(path.value)


def _grant(k, a, system, sid, root, *, compiling):
    value = C.c_wchar_p()
    _check(_api(a, "ConvertSidToStringSidW", D, P, P)(sid, ref(value)))
    identity = value.value
    _api(k, "LocalFree", P, P)(value)
    permissions = "M" if compiling else "RX"
    changes = [["/grant:r", f"*{identity}:(OI)(CI){permissions}"]]
    if compiling:
        changes.append(["/setintegritylevel", "(OI)(CI)L"])
    for args in changes:
        subprocess.run([system/"icacls.exe", root, *args], check=True, timeout=3,
                       cwd=system, stdin=subprocess.DEVNULL, capture_output=True,
                       env={"SystemRoot":str(system.parent), "PATH":str(system)},
                       creationflags=subprocess.CREATE_NO_WINDOW)


def _temporary_paths(k, root, identity):
    # Packaged Python causes Windows to redirect TEMP into this subdirectory
    # of the supplied disposable LOCALAPPDATA. Do not use the actual profile.
    family, length = C.create_unicode_buffer(256), D(256)
    rc = _api(k, "GetCurrentPackageFamilyName", D, P, P)(ref(length), family)
    if rc == 15700:  # APPMODEL_ERROR_NO_PACKAGE
        (root / "Packages" / identity / "AC" / "Temp").mkdir(parents=True)
        return
    if rc or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{1,127}", family.value):
        raise OSError("Invalid package identity.")
    (root / "Packages" / family.value / "AC" / ("#!" + family.value) / "Temp").mkdir(parents=True)


def _compiler(system, root):
    framework = system.parent / "Microsoft.NET" / "Framework64" / "v4.0.30319"
    assemblies = ["mscorlib", "System", "System.Core", "System.Runtime",
                  "System.Runtime.InteropServices.WindowsRuntime", "System.Runtime.WindowsRuntime"]
    contracts = ["Data", "Media", "Foundation", "Graphics", "Storage", "Globalization"]
    refs = [framework / (name + ".dll") for name in assemblies]
    refs.extend(system / "WinMetadata" / ("Windows." + name + ".winmd") for name in contracts)
    (root / "worker.cs").write_text(_WORKER, encoding="ascii")
    return [framework / "csc.exe", "/noconfig", "/nostdlib", "/nologo", "/target:exe",
            "/platform:x64", "/optimize+", "/out:worker.exe", *["/r:" + str(p) for p in refs], "worker.cs"]


def _start(k, stack, sid, child_in, child_out, root, command):
    import msvcrt
    system = _system(k)
    env = {"SystemRoot": str(system.parent), "WINDIR": str(system.parent),
           "PATH": str(system)}
    env.update({key:str(root) for key in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "TMP", "TEMP")})
    block = C.create_unicode_buffer("".join(f"{n}={v}\0" for n,v in sorted(env.items())))
    args = C.create_unicode_buffer(subprocess.list2cmdline(list(map(str, command))))
    handles = (P * 2)(msvcrt.get_osfhandle(child_in.fileno()), msvcrt.get_osfhandle(child_out.fileno()))
    caps = _Capabilities(sid=sid)
    init = _api(k, "InitializeProcThreadAttributeList", D, P, D, D, P)
    needed = S()
    init(None, 2, 0, ref(needed))
    attributes = C.create_string_buffer(needed.value)
    _check(init(attributes, 2, 0, ref(needed)))
    stack.callback(_api(k, "DeleteProcThreadAttributeList", None, P), attributes)
    update = _api(k, "UpdateProcThreadAttribute", D, P, D, S, P, S, P, P)
    _check(update(attributes, 0, 0x20009, ref(caps), C.sizeof(caps), None, None))
    _check(update(attributes, 0, 0x20002, handles, C.sizeof(handles), None, None))
    info = _Startup(cb=C.sizeof(_Startup), flags=0x100, stdin=handles[0], stdout=handles[1],
                    stderr=handles[1], attributes=C.cast(attributes, P))
    proc = _Process()
    # Only these two pipe handles may enter the suspended worker.
    for handle in handles:
        os.set_handle_inheritable(handle, True)
    create = _api(k, "CreateProcessW", D, T, P, P, P, D, D, P, T, P, P)
    _check(create(str(command[0]), args, None, None, True, 0x08080404, block,
                  str(root), ref(info), ref(proc)))
    return proc


def _deadline(end, cancelled):
    if cancelled and cancelled():
        raise InterruptedError("OCR stopped.")
    if time.monotonic() >= end:
        raise TimeoutError("Windows OCR timed out.")


def _pipe(read_stack, write_stack):
    reader, writer = os.pipe()
    read_stack.callback(os.close, reader)
    write_stack.callback(os.close, writer)
    return (read_stack.enter_context(os.fdopen(reader, "rb", closefd=False)),
            write_stack.enter_context(os.fdopen(writer, "wb", closefd=False)))


def _pipe_io(resources, call, *args):
    """Give the I/O thread sole ownership of the pipe until it finishes."""
    result = Future()

    def run():
        try:
            with owned:
                output = call(*args)
        except BaseException as exc:
            result.set_exception(exc)
        else:
            result.set_result(output)

    thread = threading.Thread(target=run, name="relay-worker-pipe", daemon=True)
    owned = resources.pop_all()
    try:
        thread.start()
    except RuntimeError:
        owned.close()
        raise
    return result


def _stop_worker(k, wait, process, job=None):
    """Best-effort termination with at most two bounded waits."""
    if job is not None:
        try:
            if _api(k, "TerminateJobObject", D, P, D)(job, 1) and wait(process, 1000) == 0:
                return
        except OSError:
            pass
    try:
        _api(k, "TerminateProcess", D, P, D)(process, 1)
        if wait(process, 1000) == 0:
            return
    except OSError:
        pass
    # The caller still closes its kill-on-close Job Object when it unwinds.
    logging.getLogger(__name__).warning("Could not confirm that an isolated worker stopped. Its output was discarded.")


@contextmanager
def _worker_resources():
    """Keep a cleanup failure from replacing an existing worker failure."""
    with ExitStack() as resources:
        try:
            yield resources
        except BaseException:
            try:
                resources.close()
            except OSError:
                logging.getLogger(__name__).warning("Could not fully clean up an isolated worker.")
            raise


def _identity(resources, k, u, a):
    sid = P()
    name = "Relay.Worker." + uuid4().hex
    family, length = C.create_unicode_buffer(256), D(256)
    rc = _api(k, "GetCurrentPackageFamilyName", D, P, P)(ref(length), family)
    if rc == 15700:
        # A standalone Python host needs a registered, disposable profile.
        create = _api(u, "CreateAppContainerProfile", C.c_long, T,T,T,P,D,P)
        _check(create(name, name, "Temporary Relay worker", None, 0, ref(sid)) == 0)
        def cleanup():
            _check(_api(u, "DeleteAppContainerProfile", C.c_long, T)(name) == 0)
        resources.callback(cleanup)
    elif rc == 0:
        derive = _api(u, "DeriveAppContainerSidFromAppContainerName", C.c_long, T, P)
        _check(derive(name, ref(sid)) == 0)
    else:
        raise OSError(_UNAVAILABLE)
    _check(sid.value)
    resources.callback(_api(a, "FreeSid", P, P), sid)
    return sid, name


def _isolated(payload, cancelled):
    end = time.monotonic() + _SECONDS
    _deadline(end, cancelled)
    if os.name != "nt" or C.sizeof(P) != 8:
        raise OSError(_UNAVAILABLE)
    k = C.WinDLL("kernel32", use_last_error=True)
    u = C.WinDLL("userenv", use_last_error=True)
    a = C.WinDLL("advapi32", use_last_error=True)
    close = _api(k, "CloseHandle", D, P)
    with _worker_resources() as resources:
        # Only this disposable directory is shared with the fresh identity.
        sid, identity = _identity(resources, k, u, a)
        root = Path(resources.enter_context(TemporaryDirectory(prefix="relay-ocr-")))
        system = _system(k)
        job = _api(k, "CreateJobObjectW", P, P, T)(None, None)
        _check(job)
        resources.callback(close, job)
        _temporary_paths(k, root, identity)
        for compiling in (True, False):
            _deadline(end, cancelled)
            limits = _limits(compiling=compiling)
            _check(_api(k, "SetInformationJobObject", D, P, D, P, D)(job, 9, ref(limits), C.sizeof(limits)))
            _grant(k, a, system, sid, root, compiling=compiling)
            command = _compiler(system, root) if compiling else [root / "worker.exe"]
            code, output = _execute(k, job, sid, root, command, b"" if compiling else payload, end, cancelled)
            if compiling and code:
                raise OSError("Worker unavailable.")
        return code, output


def _execute(k, job, sid, root, command, payload, end, cancelled, *, max_output=_MAX_OUTPUT):
    if type(max_output) is not int or not 1 <= max_output <= 8 * 1024 * 1024:
        raise ValueError("Invalid worker output limit.")
    close = _api(k, "CloseHandle", D, P)
    wait = _api(k, "WaitForSingleObject", D, P, D)
    with ExitStack() as resources, ExitStack() as send_pipe, ExitStack() as receive_pipe:
        with ExitStack() as child:
            child_in, writer = _pipe(child, send_pipe)
            reader, child_out = _pipe(receive_pipe, child)
            proc = _start(k, child, sid, child_in, child_out, root, command)
            resources.callback(close, proc.handle)
            child.callback(close, proc.thread)
            assigned = False
            try:
                _check(_api(k, "AssignProcessToJobObject", D, P, P)(job, proc.handle))
                assigned = True
                _check_token(proc.handle, sid, close)
                _deadline(end, cancelled)
                _check(_api(k, "ResumeThread", D, P)(proc.thread) != 0xffffffff)
            except BaseException:
                _stop_worker(k, wait, proc.handle, job if assigned else None)
                raise
        try:
            sent = _pipe_io(send_pipe, writer.write, payload)
            received = _pipe_io(receive_pipe, reader.read, max_output + 1)
            while True:
                _deadline(end, cancelled)
                rc = wait(proc.handle, 80)
                _check(rc in (0, 258))
                if received.done() and len(received.result()) > max_output:
                    raise ValueError("The OCR result is too long.")
                if rc == 0:
                    if sent.done() and received.done():
                        break
                    time.sleep(0.005)
        except BaseException:
            # Only the I/O threads may close their streams. Joining here can
            # hang if the worker or an inherited pipe endpoint survives.
            _stop_worker(k, wait, proc.handle, job)
            raise
        code = D()
        _check(_api(k, "GetExitCodeProcess", D, P, P)(proc.handle, ref(code)))
        if not code.value and sent.result() != len(payload):
            raise OSError("The isolated worker did not receive the full request.")
        _deadline(end, cancelled)
        return code.value, received.result()


def recognize_page(raw, page, *, cancelled=None):
    """Read the selected page in English, counting from 1. No paths or fallback."""
    if type(page) is not int or not 1 <= page <= MAX_PAGE:
        raise ValueError("Choose a PDF page from 1 to 160.")
    if not isinstance(raw, bytes) or len(raw) > MAX_PDF or not raw.startswith(b"%PDF-"):
        raise ValueError("Choose a PDF up to 8 MB.")
    if not _running.acquire(blocking=False):
        raise ValueError("Windows OCR is busy. Try again when the current page finishes.")
    try:
        payload = str(page).encode("ascii") + b"\n" + base64.b64encode(raw) + b"\n"
        code, output = _isolated(payload, cancelled)
    except (InterruptedError, TimeoutError):
        raise
    except (OSError, subprocess.SubprocessError):
        raise ValueError(_UNAVAILABLE) from None
    finally:
        _running.release()
    if code:
        stage = output.strip()
        if stage == b"language":
            raise ValueError("Windows OCR requires the English (US) language pack.")
        if stage in (b"pdf", b"render", b"decode", b"recognize"):
            raise ValueError("Windows OCR could not read this PDF page.")
        raise ValueError(_UNAVAILABLE)
    try:
        if len(output) > _MAX_OUTPUT:
            raise ValueError
        text = base64.b64decode(output.strip(), validate=True).decode("utf-8")
        if len(text) > MAX_CHARS or not text.strip() or "\0" in text:
            raise ValueError
    except (ValueError, binascii.Error):
        raise ValueError("No readable OCR text on this page.") from None
    return text.strip()
