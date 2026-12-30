"""Generate a short local WAV. No playback, microphone, disk audio or SSML.

Call only after authentication and checking that the selected answer is
current. The caller owns the returned bytes and must discard them on Stop.
"""
import base64
from contextlib import ExitStack
import ctypes as C
from functools import lru_cache
from importlib import import_module, invalidate_caches
import logging
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from uuid import uuid4

from gpu_queue import dictation_gpu
import ocr_worker as sandbox
import neural_voice


VOICE = "Microsoft David"
LANGUAGE = "en-US"
RATE = 16_000
MAX_TEXT = 720
MAX_SECONDS = 90
MAX_PCM = RATE * 2 * MAX_SECONDS
_TIMEOUT = 15
_busy = threading.Lock()
_UNAVAILABLE = "Isolated Windows speech is unavailable. Check the local English (US) voice."
_FAILED = "Windows could not generate this audio. Try a shorter passage."
_MODEL_DIR = Path(__file__).resolve().parent / "AI Model"
_WHISPER_MODEL = "base.en"
_log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _faster_whisper():
    """Import on the first recording, with one offline install attempt per process."""
    try:
        return import_module("faster_whisper"), ""
    except ModuleNotFoundError as exc:
        if exc.name != "faster_whisper":
            return None, str(exc)
    except Exception as exc:
        return None, str(exc) or type(exc).__name__

    wheels = _MODEL_DIR / "wheels"
    if not wheels.is_dir():
        return None, "Python package is not installed and no offline wheel folder is available"
    try:
        subprocess.run(
            [sys.executable, "-m", "pip", "--isolated", "--disable-pip-version-check",
             "install", "--no-input", "--no-index", "--only-binary=:all:", "--find-links",
             str(wheels), "faster-whisper>=1.1,<2"],
            check=True, timeout=30, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        invalidate_caches()
        return import_module("faster_whisper"), ""
    except Exception as exc:
        return None, f"offline package setup failed ({str(exc) or type(exc).__name__})"


def _decode_whisper(whisper, directory, samples, device, compute_type):
    model = whisper.WhisperModel(str(directory), device=device, compute_type=compute_type,
                                 local_files_only=True)
    try:
        segments, _ = model.transcribe(samples, language="en", condition_on_previous_text=False)
        return " ".join(text for segment in segments if (text := segment.text.strip()))
    finally:
        if device == "cuda":
            try:
                model.model.unload_model()
            except Exception as exc:
                _log.warning("faster-whisper CUDA unload failed: %s", exc)


def transcribe_faster(samples, *, prefer_cpu=False):
    """Decode validated 16 kHz float32 samples or raise ValueError for fallback."""
    whisper, issue = _faster_whisper()
    if whisper is None:
        raise ValueError(f"faster-whisper: {issue}")
    directory = _MODEL_DIR / f"faster-whisper-{_WHISPER_MODEL}"
    if not directory.is_dir():
        try:
            directory = Path(whisper.utils.download_model(_WHISPER_MODEL, local_files_only=True))
        except Exception as exc:
            raise ValueError(
                f"faster-whisper: local model {_WHISPER_MODEL} unavailable in AI Model or the cache "
                f"({str(exc) or type(exc).__name__})"
            ) from exc
    # Without a tokenizer file, WhisperModel tries to fetch one independently.
    for name in ("model.bin", "tokenizer.json"):
        if not (directory / name).is_file():
            raise ValueError(f"faster-whisper: {directory.name} is missing {name}")

    cuda_issue = ""
    try:
        if not prefer_cpu and import_module("ctranslate2").get_cuda_device_count():
            with dictation_gpu() as acquired:
                if acquired:
                    try:
                        return _decode_whisper(whisper, directory, samples, "cuda", "float16")
                    except Exception as exc:
                        # Drop failed model references before releasing the GPU slot.
                        cuda_issue = f"CUDA: {str(exc) or type(exc).__name__}"
    except Exception as exc:
        cuda_issue = f"CUDA: {str(exc) or type(exc).__name__}"
    if cuda_issue:
        _log.warning("faster-whisper %s. Retrying on CPU with int8.", cuda_issue)

    try:
        return _decode_whisper(whisper, directory, samples, "cpu", "int8")
    except Exception as exc:
        reason = f"CPU int8: {str(exc) or type(exc).__name__}"
        _log.warning("faster-whisper %s. Trying whisper.cpp.", reason)
        if cuda_issue:
            reason = f"{reason}; {cuda_issue}"
        raise ValueError(f"faster-whisper {reason}") from exc


# The compiler sees only this fixed source. The restricted synthesizer
# receives text over a pipe after the compiler and resource helper exit.
_WORKER = r"""
using System;
using System.IO;
using System.Threading;
using System.Text;
using Windows.Foundation;
using Windows.Media.SpeechSynthesis;
using Windows.Storage.Streams;

class Worker {
    static T Wait<T>(IAsyncOperation<T> operation) {
        while (operation.Status == AsyncStatus.Started) Thread.Sleep(5);
        return operation.GetResults();
    }
    [MTAThread]
    public static int Main() {
        string stage = "voice";
        byte[] audio = null;
        try {
            using (var voice = new SpeechSynthesizer()) {
                string input = Console.ReadLine();
                string name = "David";
                double rate = 1.0;
                if (input.StartsWith("@")) {
                    string[] parts = input.Substring(1).Split(':');
                    if (parts.Length != 3) throw new InvalidOperationException();
                    if (parts[0] == "zira") name = "Zira";
                    else if (parts[0] == "mark") name = "Mark";
                    else if (parts[0] != "david") throw new InvalidOperationException();
                    if (parts[1] == "85") rate = 0.85;
                    else if (parts[1] == "115") rate = 1.15;
                    else if (parts[1] != "100") throw new InvalidOperationException();
                    input = parts[2];
                }
                string id = @"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens\MSTTS_V110_enUS_" + name + "M";
                foreach (var candidate in SpeechSynthesizer.AllVoices) {
                    if (candidate.Id == id) {
                        voice.Voice = candidate;
                        break;
                    }
                }
                if (voice.Voice.Id != id || voice.Voice.Language != "en-US" || voice.Voice.DisplayName != "Microsoft " + name)
                    throw new InvalidOperationException();
                if (rate != 1.0) voice.Options.SpeakingRate = rate;
                stage = "input";
                string text = new UTF8Encoding(false,true).GetString(Convert.FromBase64String(input));
                if (text.Length == 0 || text.Length > 1440 || text.Contains("<") || text.Contains(">"))
                    throw new InvalidOperationException();
                stage = "synthesis";
                using (var stream = Wait(voice.SynthesizeTextToStreamAsync(text))) {
                    if (stream.Size < 3200 || stream.Size > 2880046)
                        throw new InvalidOperationException();
                    uint count = (uint)stream.Size;
                    using (var reader = new DataReader(stream.GetInputStreamAt(0))) {
                        if (Wait(reader.LoadAsync(count)) != count)
                            throw new InvalidOperationException();
                        audio = new byte[count];
                        reader.ReadBytes(audio);
                    }
                    using (var output = Console.OpenStandardOutput()) {
                        output.Write(audio, 0, audio.Length);
                    }
                }
            }
            return 0;
        } catch {
            Console.Error.WriteLine(stage);
            return 1;
        } finally {
            if (audio != null) Array.Clear(audio, 0, audio.Length);
        }
    }
}
"""


def _compiler(system, root):
    framework = system.parent / "Microsoft.NET" / "Framework64" / "v4.0.30319"
    assemblies = ["mscorlib", "System", "System.Core", "System.Runtime",
                  "System.Runtime.InteropServices.WindowsRuntime", "System.Runtime.WindowsRuntime"]
    refs = [framework / (name + ".dll") for name in assemblies]
    refs.extend(system / "WinMetadata" / ("Windows." + name + ".winmd") for name in ("Foundation", "Media", "Storage"))
    (root / "worker.cs").write_text(_WORKER, encoding="ascii")
    return [framework / "csc.exe", "/noconfig", "/nostdlib", "/nologo", "/target:exe",
            "/platform:x64", "/optimize+", "/out:worker.exe", *["/r:" + str(p) for p in refs], "worker.cs"]


def _identity(resources, k, u, a, root):
    # WinRT speech requires a registered AppContainer even under Store Python.
    # A derived SID alone cannot enumerate the installed voices from that host.
    name = "Relay.Speech." + uuid4().hex
    api, check, P, D, T = sandbox._api, sandbox._check, sandbox.P, sandbox.D, sandbox.T
    sid = P()
    create = api(u, "CreateAppContainerProfile", C.c_long, T, T, T, P, D, P)
    check(create(name, name, "Temporary local speech", None, 0, C.byref(sid)) == 0)

    def cleanup():
        check(api(u, "DeleteAppContainerProfile", C.c_long, T)(name) == 0)

    resources.callback(cleanup)
    check(sid.value)
    resources.callback(api(a, "FreeSid", P, P), sid)
    # Windows redirects the compiler's TEMP inside the supplied LOCALAPPDATA.
    family, size = C.create_unicode_buffer(256), D(256)
    rc = api(k, "GetCurrentPackageFamilyName", D, P, P)(C.byref(size), family)
    if rc == 15700:
        folder = root / "Packages" / name / "AC"
    elif rc == 0 and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{1,127}", family.value):
        folder = root / "Packages" / family.value / "AC" / ("#!" + name)
    else:
        raise OSError(_UNAVAILABLE)
    (folder / "Temp").mkdir(parents=True)
    return sid


def _isolated(payload, cancelled):
    end = time.monotonic() + _TIMEOUT
    sandbox._deadline(end, cancelled)
    if os.name != "nt" or C.sizeof(sandbox.P) != 8:
        raise OSError(_UNAVAILABLE)
    k = C.WinDLL("kernel32", use_last_error=True)
    u = C.WinDLL("userenv", use_last_error=True)
    a = C.WinDLL("advapi32", use_last_error=True)
    api, check, P, D = sandbox._api, sandbox._check, sandbox.P, sandbox.D
    with ExitStack() as resources:
        root = Path(resources.enter_context(TemporaryDirectory(prefix="relay-speech-")))
        sid = _identity(resources, k, u, a, root)
        system = sandbox._system(k)
        job = api(k, "CreateJobObjectW", P, P, sandbox.T)(None, None)
        check(job)
        resources.callback(api(k, "CloseHandle", D, P), job)
        for compiling in (True, False):
            sandbox._deadline(end, cancelled)
            limits = sandbox._limits(compiling=compiling)
            check(api(k, "SetInformationJobObject", D, P, D, P, D)(job, 9, C.byref(limits), C.sizeof(limits)))
            sandbox._grant(k, a, system, sid, root, compiling=compiling)
            if compiling:
                code, _ = sandbox._execute(k, job, sid, root, _compiler(system, root), b"", end, cancelled)
                if code:
                    raise OSError(_UNAVAILABLE)
            else:
                return sandbox._execute(k, job, sid, root, [root / "worker.exe"], payload, end, cancelled,
                                        max_output=MAX_PCM + 46)


def _wave(output):
    # Accept Windows' PCM header with either the 16-byte fmt chunk or its
    # zero-length extension. Drop everything except known-format PCM samples.
    if len(output) < 46 or len(output) > MAX_PCM + 46:
        raise ValueError(_FAILED)
    riff, size, wave, fmt, extra, *fields = struct.unpack_from("<4sI4s4sIHHIIHH", output)
    if ((riff, size, wave, fmt) != (b"RIFF", len(output) - 8, b"WAVE", b"fmt ")
            or fields != [1, 1, RATE, 2 * RATE, 2, 16] or extra not in (16, 18)
            or (extra == 18 and output[36:38] != b"\0\0")):
        raise ValueError(_FAILED)
    marker, length = struct.unpack_from("<4sI", output, 20 + extra)
    samples = memoryview(output)[28 + extra:]
    if marker != b"data" or length != len(samples) or not 3200 <= length <= MAX_PCM or length % 2:
        raise ValueError(_FAILED)
    if not any(abs(value) > 96 for value in samples.cast("h")):
        raise ValueError(_FAILED)
    header = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + length, b"WAVE", b"fmt ", 16, 1, 1,
                         RATE, 2 * RATE, 2, 16, b"data", length)
    return header + samples


def synthesize(text, *, cancelled=None,voice="david",speed=1):
    """Return a mono, 16-bit, 16 kHz WAV for one explicit plain-text request."""
    if (type(text) is not str or not 0 < len(text) <= MAX_TEXT or not text.strip()
            or "<" in text or ">" in text or any(not c.isprintable() and c not in "\r\n\t" for c in text)):
        raise ValueError(f"Choose up to {MAX_TEXT} characters of plain text without markup.")
    if (type(voice) is not str or voice not in ("david","mark","zira",*neural_voice.SPEAKERS)
            or type(speed) not in (int,float) or speed not in (.85,1,1.15)):
        raise ValueError("Choose an available voice and speed.")
    if not _busy.acquire(blocking=False):
        raise ValueError("Windows speech is already generating audio.")
    try:
        if cancelled and cancelled():
            raise InterruptedError
        plain=" ".join(text.split())
        if voice in neural_voice.SPEAKERS:
            result=neural_voice.run(plain,voice,speed,cancelled)
        else:
            payload = base64.b64encode(plain.encode("utf-8")) + b"\n"
            if voice!="david" or speed!=1:
                payload=f"@{voice}:{round(speed*100)}:".encode("ascii")+payload
            try:
                code, result = _isolated(payload, cancelled)
            except ValueError:
                raise ValueError(_FAILED) from None
            if code:
                raise ValueError(_FAILED if result.strip() == b"synthesis" else _UNAVAILABLE)
        audio = _wave(result)
        if cancelled and cancelled():
            raise InterruptedError
        return audio
    except InterruptedError:
        raise InterruptedError("Speech stopped.") from None
    except TimeoutError:
        raise TimeoutError("Windows speech timed out.") from None
    except (OSError, subprocess.SubprocessError):
        raise ValueError(_UNAVAILABLE) from None
    finally:
        _busy.release()
