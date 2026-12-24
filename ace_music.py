"""Local ACE Music V1 Flash adapter. No model downloads or shell commands from a request."""
from contextlib import contextmanager, suppress
from http.client import HTTPConnection, HTTPException
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import time
import wave

from desk import check


_PORT = 23765
_SETUP = ("Set up ACE Music V1 Flash on this PC. Start its local service on port 23765 "
          "or set RELAY_ACE_MUSIC_EXE to the installed acemusic.exe and restart Relay.")
_SERVER = "Check the local ACE Music service and select Flash. No other service can handle this request."
_FAILED = "ACE Music could not finish. Check the local model, free GPU memory and try again."
_AUDIO = "ACE Music returned missing, silent or damaged audio. Check the song in ACE Music."
_STOP = "Stopped working on the music."
_RATE = 48000
_probe = (0, False)


def _executable():
    configured = os.environ.get("RELAY_ACE_MUSIC_EXE")
    if configured:
        path = Path(configured)
    else:
        path = Path(os.environ.get("LOCALAPPDATA", "")) / "RelayDevelopment" / "ACE-Music" / "acemusic.exe"
    if (path.is_absolute() and path.name.lower() == "acemusic.exe"
            and not str(path).startswith("\\") and path.is_file()):
        return path
    return None


def _call(path, body=None, *, timeout=5, wav_limit=None):
    """Direct IPv4 loopback only. Never follow redirects or include upstream errors in a job."""
    conn = HTTPConnection("127.0.0.1", _PORT, timeout=timeout)
    try:
        payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        conn.request("GET" if payload is None else "POST", "/api/"+path, payload,
                     {"Content-Type": "application/json"})
        with conn.getresponse() as reply:
            check(reply.status in (200, 201, 202), _FAILED)
            limit = wav_limit or 512*1024
            check(reply.length is None or reply.length <= limit, _AUDIO if wav_limit else _SERVER)
            raw = reply.read(limit+1)
            check(len(raw) <= limit and not reply.length, _AUDIO if wav_limit else _SERVER)
            if wav_limit:
                return raw
            try:
                obj = json.loads(raw)
            except (ValueError, RecursionError):
                raise ValueError(_SERVER) from None
            check(isinstance(obj, dict), _SERVER)
            return obj
    finally:
        conn.close()


def _identity(timeout=.25):
    try:
        check(_call("identity", timeout=timeout).get("service") == "acemusic", _SERVER)
        return True
    except (ConnectionRefusedError, TimeoutError):
        return False


def available():
    """A setup hint for Home. Never start a model during polling."""
    global _probe
    if os.getenv("RELAY_OFFLINE") == "1":
        return False
    try:
        if _executable():
            return True
        now = time.monotonic()
        if now >= _probe[0]:
            _probe = (now+15, False)
            _probe = (now+15, _identity(.08))
        return _probe[1]
    except (ValueError, OSError, HTTPException):
        return False


def _flash():
    config = _call("service/config")
    check(config.get("model") == "flash" and not config.get("audiocpp")
          and not config.get("upstream-port"), _SERVER)


def preflight():
    check(os.getenv("RELAY_OFFLINE") != "1", _SETUP)
    try:
        if _identity():
            _flash()
        else:
            check(_executable(), _SETUP)
    except (OSError, HTTPException):
        raise ValueError(_SETUP) from None


def _guard(stopped):
    check(not stopped() and os.getenv("RELAY_OFFLINE") != "1", _STOP)


def _launch():
    cli = _executable()
    check(cli, _SETUP)
    # The foreground process owns its worker tree. Avoid auto-installation on a job.
    env = dict(os.environ, UV_OFFLINE="1", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
               HF_HUB_DISABLE_TELEMETRY="1")
    env.pop("ACEMUSIC_HOST", None)
    library = Path(os.environ.get("LOCALAPPDATA", "")) / "RelayDevelopment" / "ACE-Music" / "library"
    check(library.is_absolute() and not str(library).startswith("\\"), _SETUP)
    return subprocess.Popen([str(cli), "serve", "--port", str(_PORT), "--model", "flash", "--staged",
                             "--out", str(library)],
                            cwd=cli.parent, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _release(child, sid):
    """Only a service launched for this job may be stopped. Leave user-started ACE alone."""
    if child.poll() is not None:
        return
    with suppress(ValueError, OSError, HTTPException):
        if _identity() and child.poll() is None:
            info = _call("info")
            if (info.get("queued") or (info.get("busy") and
                    (not sid or info.get("running") != [sid]))):
                return
            if child.poll() is None:
                _call("shutdown", {})
    try:
        child.wait(timeout=15)
    except subprocess.TimeoutExpired:
        child.terminate()
        child.wait(timeout=10)


@contextmanager
def _service(stopped, stage):
    _guard(stopped)
    child = None
    session = {}
    try:
        if not _identity():
            stage("Loading ACE Music V1 Flash")
            _guard(stopped)
            child = _launch()
        deadline = time.monotonic()+900
        while True:
            _guard(stopped)
            check(time.monotonic() < deadline, _FAILED)
            if child:
                check(child.poll() is None, _SETUP)
            if _identity():
                _flash()
                info = _call("info", timeout=15)
                if info.get("readiness") == "ready":
                    check(not info.get("busy") and not info.get("queued"),
                          "ACE Music is busy. Wait for it to finish and try again.")
                    break
                check(info.get("readiness") == "warming", _FAILED)
            time.sleep(.5)
        yield session
    finally:
        if child:
            _release(child, session.get("id"))


def _wav(raw, seconds):
    """Flash 0.4 exports PCM24. Keep the high 16 bits and return a metadata-free stereo WAV."""
    check(len(raw) >= 44 and int.from_bytes(raw[4:8], "little") == len(raw)-8, _AUDIO)
    try:
        with wave.open(BytesIO(raw), "rb") as song:
            width, count = song.getsampwidth(), song.getnframes()
            check(song.getnchannels() == 2 and song.getframerate() == _RATE and width in (2, 3)
                  and _RATE <= count <= (seconds+1)*_RATE, _AUDIO)
            pcm = song.readframes(count)
            check(len(pcm) == count*2*width, _AUDIO)
    except (wave.Error, EOFError, OSError):
        raise ValueError(_AUDIO) from None
    frames = min(count, seconds*_RATE)
    if width == 3:
        data = bytearray(frames*4)
        data[0::2] = pcm[1:frames*6:3]
        data[1::2] = pcm[2:frames*6:3]
    else:
        data = pcm[:frames*4]
    check(data.count(0) != len(data), _AUDIO)
    output = BytesIO()
    with wave.open(output, "wb") as result:
        result.setparams((2, 2, _RATE, frames, "NONE", ""))
        result.writeframes(data)
    return output.getvalue()


def generate(caption, seconds, lyrics, stopped, stage, *, seed=None):
    """Submit once, poll a validated song ID, return only a complete, bounded WAV."""
    check(isinstance(caption, str) and 0 < len(caption.strip()) <= 2000
          and isinstance(lyrics, str) and len(lyrics) <= 6000
          and type(seconds) is int and 5 <= seconds <= 600
          and (seed is None or type(seed) is int and 0 <= seed < 2**31),
          "Check the ACE Music description, lyrics and duration.")
    options = dict(caption=caption, duration=seconds, max_duration=seconds, lyrics=lyrics)
    if seed is not None:
        options["seed"] = seed
    try:
        with _service(stopped, stage) as session:
            stage(f"Creating {seconds} seconds of music with ACE Music")
            _guard(stopped)
            song = _call("sessions", options, timeout=15)
            sid = song.get("id")
            check(isinstance(sid, str) and re.fullmatch("[0-9a-f]{32}", sid), _SERVER)
            session["id"] = sid
            path = "sessions/"+sid
            deadline = time.monotonic()+max(600, seconds*5)
            try:
                while song.get("status") != "complete":
                    _guard(stopped)
                    check(song.get("status") in ("queued", "running") and time.monotonic() < deadline, _FAILED)
                    time.sleep(.75)
                    song = _call(path)
                    check(song.get("id") == sid, _SERVER)
                _guard(stopped)
                stage("Checking the ACE Music recording")
                raw = _call(path+"/wav", timeout=60, wav_limit=(seconds+1)*_RATE*6+65536)
                _guard(stopped)
                return _wav(raw, seconds)
            finally:
                if song.get("status") in ("queued", "running"):
                    with suppress(OSError, HTTPException, ValueError):
                        _call(path+"/stop", {})
    except (OSError, HTTPException, subprocess.SubprocessError):
        raise ValueError(_FAILED) from None
