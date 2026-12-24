"""Assemble staged stock ComfyUI shots in its PyAV environment, never on a URL.

The Relay process needs only the standard library. The disposable worker receives
private paths over stdin and has no service, queue, database or publication role.
"""
from io import BytesIO
from itertools import chain
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

_LIMIT = 8 * 1024 * 1024
_FPS, _SIZE, _RATE = 16, (1280, 720), 48000
_FRAMES = 5 * _FPS
_WAV = "Choose a mono or stereo PCM WAV up to 8 MB, sampled at 8 to 96 kHz."
_CHECK = "Could not decode and check the movie. Check PyAV, NumPy and Pillow in the ComfyUI environment."
_TIMING = "Expected complete five-second shots at 16 fps."
_STOP = "Stopped editing the movie."


class _InvalidCut(ValueError):
    """Only deliberate checks may send a message out of the worker."""


def _require(condition, message):
    if not condition:
        raise _InvalidCut(message)


def validate_wav(raw):
    """Validate uploaded PCM or float RIFF/WAVE bytes before planning or rendering."""
    _require(type(raw) is bytes and 44 <= len(raw) <= _LIMIT and raw[:4] == b"RIFF"
             and int.from_bytes(raw[4:8], "little") == len(raw)-8 and raw[8:12] == b"WAVE", _WAV)
    offset, stride, size = 12, 0, 0
    for _ in range(128):
        if offset == len(raw):
            break
        _require(offset+8 <= len(raw), _WAV)
        kind, length = struct.unpack_from("<4sI", raw, offset)
        offset += 8
        _require(offset+length <= len(raw), _WAV)
        if kind == b"fmt ":
            _require(not stride and length in (16, 18, 40), _WAV)
            fmt, channels, rate, speed, stride, bits = struct.unpack_from("<HHIIHH", raw, offset)
            if fmt == 65534:
                _require(length == 40 and raw[offset+16:offset+18] == b"\x16\x00"
                         and raw[offset+26:offset+40] == bytes.fromhex("000000001000800000aa00389b71"), _WAV)
                fmt = int.from_bytes(raw[offset+24:offset+26], "little")
            else:
                _require(length == 16 or length == 18 and raw[offset+16:offset+18] == b"\0\0", _WAV)
            _require((fmt == 1 and bits in (8,16,24,32) or fmt == 3 and bits == 32)
                     and channels in (1,2) and 8000 <= rate <= 96000
                     and stride == channels * bits // 8 and speed == rate * stride, _WAV)
        elif kind == b"data":
            _require(stride and not size and length and length % stride == 0, _WAV)
            size = length
        offset += length + (length % 2)
    _require(size and offset == len(raw), _WAV)


def _lengths(count):
    """With six sources, split the last five seconds between the two closing shots."""
    if count == 6:
        return (_FRAMES,)*4 + (_FRAMES//2,)*2
    return (_FRAMES,)*count


def _run(python, request, stopped):
    _require(Path(python).is_absolute() and Path(python).is_file(), _CHECK)
    _require(not stopped(), _STOP)
    deadline = time.monotonic()+240
    payload = json.dumps(request).encode()
    try:
        with subprocess.Popen([str(python), "-I", "-B", str(Path(__file__).resolve())],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
            try:
                while True:
                    _require(not stopped(), _STOP)
                    _require(time.monotonic() < deadline, "The local movie editor timed out.")
                    try:
                        out, _ = proc.communicate(input=payload, timeout=.25)
                        break
                    except subprocess.TimeoutExpired:
                        payload = None
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()
    except OSError:
        raise ValueError(_CHECK) from None
    _require(proc.returncode == 0 and len(out) <= 4096, _CHECK)
    try:
        report = json.loads(out)
    except (ValueError, RecursionError):
        raise ValueError(_CHECK) from None
    _require(isinstance(report, dict), _CHECK)
    if "error" in report:
        raise ValueError(report["error"])
    _require(not stopped(), _STOP)
    if request.get("preflight"):
        _require(report == {"ready":True}, _CHECK)
    elif request.get("shot"):
        value = report.get("motion")
        _require(isinstance(value, float) and math.isfinite(value) and value > 0, _CHECK)
    else:
        total = sum(_lengths(request["count"])) + _FRAMES
        _require(report.get("shots") == request["count"] and report.get("audio") is request["audio"]
                 and report.get("frames") == total and report.get("seconds") == total//_FPS
                 and isinstance(report.get("motion"), list) and len(report["motion"]) == request["count"]
                 and (report.get("width"), report.get("height")) == _SIZE, _CHECK)
    return report


def _source(path):
    path = Path(path).absolute()
    _require(not str(path).startswith("\\\\") and not path.is_symlink() and path.is_file()
             and 0 < path.stat().st_size <= _LIMIT, "Check the local movie files and the 8 MB limit.")
    return str(path)


def preflight(python):
    """Check dependencies and codecs before starting any GPU work."""
    _run(python, {"preflight":True}, lambda:False)


def check_shot(python, path, *, stopped=lambda:False):
    """Reject a bad source as soon as its render arrives."""
    return _run(python, {"shot":_source(path)}, stopped)["motion"]


def verify(python, path, count, *, audio=False, stopped=lambda:False):
    """Reopen a finished movie and inspect all expected streams, frames and cuts."""
    _require(type(count) is int and 1 <= count <= 6 and type(audio) is bool, _TIMING)
    return _run(python, dict(path=_source(path), count=count, audio=audio), stopped)


def assemble(python, shots, title, target, *, soundtrack=None, stopped=lambda:False):
    """Finish a private cut, then link its verified bytes to a new staging path."""
    _require(1 <= len(shots) <= 6, _TIMING)
    _require(isinstance(title, str) and 0 < len(title.strip()) <= 80 and title.isprintable(),
             "Use a one-line movie title up to 80 characters.")
    target = Path(target).absolute()
    _require(not target.exists() and not str(target).startswith("\\\\"), "Choose a new local movie file.")
    request = dict(shots=[_source(p) for p in shots], title=title.strip(), count=len(shots),
                   audio=soundtrack is not None, wav=_source(soundtrack) if soundtrack is not None else None)
    try:
        with TemporaryDirectory(dir=target.parent) as folder:
            movie = Path(folder) / "cut.mp4"
            report = _run(python, dict(request, path=str(movie)), stopped)
            os.link(movie, target)
            return report
    except OSError:
        raise ValueError("Could not stage the movie. Check local storage and the destination.") from None


def _sound(wav, samples):
    """Read only the caller's WAV, resample to the movie clock and fade its edges."""
    with open(wav, "rb") as stream:
        raw = stream.read(_LIMIT+1)
    validate_wav(raw)
    mix = np.zeros((2, samples), dtype=np.float32)
    resampler = av.AudioResampler(format="fltp", layout="stereo", rate=_RATE)
    pos = 0
    with av.open(BytesIO(raw), format="wav") as source:
        _require(len(source.streams) == len(source.streams.audio) == 1, _WAV)
        for frame in chain(source.decode(audio=0), [None]):
            for block in resampler.resample(frame):
                n = min(block.samples, samples-pos)
                mix[:,pos:pos+n] = block.to_ndarray()[:,:n]
                pos += n
            if pos == samples:
                break
    peak = float(np.max(np.abs(mix)))
    _require(np.isfinite(peak) and peak > .0001, "The attached WAV is silent or damaged.")
    mix *= min(1, .94/peak)
    attack, release = min(_RATE//40, pos//2), min(_RATE//2, pos//2)
    mix[:,:attack] *= np.linspace(0, 1, attack)
    mix[:,pos-release:pos] *= np.linspace(1, 0, release)
    return mix


def _sample(picture):
    gray = picture.convert("L").resize((160,90), Image.Resampling.BOX)
    return np.asarray(gray, dtype=np.int16)


def _inspect(picture, samples, index, length=_FRAMES):
    """Measure each shot independently, clear of the opening and closing fades."""
    if (12 if length == _FRAMES else 4) <= index < length-12 and index % 4 == 0:
        samples.append(_sample(picture))


def _motion(samples, number):
    subject = f"Shot {number}" if number else "This shot"
    _require(len(samples) >= 3 and sum(s.std() > 3 for s in samples) > len(samples)//2,
             f"{subject} looks blank. Review it before assembling the movie.")
    changes = [np.abs(a-b) for a,b in zip(samples,samples[2:])]
    _require(sum(np.count_nonzero(d > 6) >= d.size//300 for d in changes) >= 2,
             f"{subject} looks frozen. Review it before assembling the movie.")
    return round(float(max(d.mean() for d in changes)), 3)


def _read(path, count=0, audio=False, number=None, motion=None):
    """Yield source frames or check the final cut in presentation order."""
    # For a single source (count=0) there is no title, only one full-length shot.
    lengths = _lengths(count) + (_FRAMES,)
    total = sum(lengths)
    with open(_source(path), "rb") as stream, av.open(stream, format="mov") as movie:
        _require(len(movie.streams) == 1+int(audio) and len(movie.streams.video) == 1
                 and len(movie.streams.audio) == int(audio), "Unexpected movie tracks.")
        track = movie.streams.video[0]
        _require(track.codec_context.name == "h264" and track.average_rate == _FPS and track.frames == total
                 and track.duration * track.time_base == total // _FPS, _TIMING)
        size = track.width, track.height
        _require(size == _SIZE if count else (640 <= track.width <= 1280 and 352 <= track.height <= 720
                 and 1.65 <= track.width/track.height <= 1.9), "Unexpected shot dimensions.")
        if audio:
            sound = movie.streams.audio[0]
            _require(sound.codec_context.name == "aac" and sound.rate == _RATE
                     and abs(sound.duration*sound.time_base - total//_FPS) < .03, "Unexpected audio duration.")
        frames = heard = part = index = 0
        peak = 0
        samples = []
        for frame in movie.decode():
            _require(not frame.is_corrupt, "A frame could not be decoded.")
            if isinstance(frame, av.AudioFrame):
                _require(frame.pts is not None and frame.pts*frame.time_base*_RATE == heard,
                         "The audio is out of sync.")
                heard += frame.samples
                peak = max(peak, np.abs(frame.to_ndarray()).max())
                continue
            _require(frames < total and (frame.width,frame.height) == size
                     and frame.pts is not None and frame.pts * frame.time_base * _FPS == frames, _TIMING)
            picture = frame.to_image()
            if count and part == count:
                if index == _FRAMES//2:
                    _require(picture.convert("L").getextrema()[1] > 100, "The title card looks blank.")
            else:
                _inspect(picture, samples, index, lengths[part])
                if index == lengths[part]-1:
                    score = _motion(samples, part+1 if count else number)
                    if motion is not None:
                        motion.append(score)
                    samples = []
            frames += 1
            index += 1
            if index == lengths[part]:
                part += 1
                index = 0
            yield picture
        _require(frames == total, _TIMING)
        if audio:
            _require(abs(heard-total*_RATE//_FPS) <= 1024 and peak > .0001, "The movie audio is incomplete.")


def _line(card, text, center, size, spacing, ink):
    """Fit tracked capitals inside the title-safe area."""
    fonts = Path(os.environ.get("WINDIR", "")) / "Fonts"
    name = next((str(fonts/f) for f in ("georgia.ttf", "times.ttf") if (fonts/f).is_file()), "DejaVuSerif.ttf")
    draw = ImageDraw.Draw(card)
    while True:
        try:
            font = ImageFont.truetype(name, size)
        except OSError:
            font = ImageFont.load_default(size=size)
        advances = [font.getlength(c)+spacing for c in text]
        width = sum(advances)-spacing
        if width <= 1080 or size <= 8:
            break
        ratio = 1079/width
        size, spacing = max(8, int(size*ratio)), spacing*ratio
    x = (_SIZE[0]-width)/2
    for char, advance in zip(text, advances):
        draw.text((x, center), char, font=font, fill=ink, anchor="lm")
        x += advance
    return width


def _title(text):
    words = text.upper().split()
    card = Image.new("RGB", _SIZE, (5, 9, 14))
    if len(words) >= 3:
        split = len(words)-1 if len(text) <= 25 and len(words[-1]) >= 4 else len(words)//2
        width = _line(card, " ".join(words[:split]), 274, 31, 10, (218,178,129))
        draw = ImageDraw.Draw(card)
        for side in (-1,1):
            x = 640 + side * (width/2+28)
            length = min(76, 570-width/2-28)
            if length > 10:
                draw.line((x,274,x+side*length,274), fill=(166,117,72), width=1)
        _line(card, " ".join(words[split:]), 388, 119, 22, (242,235,221))
    else:
        _line(card, " ".join(words), 350, 108, 18, (242,235,221))
    for i in range(_FRAMES):
        scale = 1 - .048*i/(_FRAMES-1)
        move = (scale,0,640*(1-scale),0,scale,360*(1-scale))
        yield card.transform(_SIZE, Image.Transform.AFFINE, move, resample=Image.Resampling.BICUBIC)


def _montage_start(path, number):
    """Choose continuous action without retaining a second full-resolution clip."""
    samples = [_sample(frame) for i,frame in enumerate(_read(path,number=number)) if i % 4 == 0]
    span = _FRAMES//2
    choices = []
    # Match the edited motion check (frames 4..24), keeping both ends off the source boundary.
    for start in range(4, _FRAMES-span, 4):
        window = samples[start//4+1:(start+span-12)//4]
        try:
            _motion(window, number)
        except _InvalidCut:
            continue
        # A median favors sustained motion over a single flash. Prefer the center on ties.
        score = float(np.median([np.abs(a-b).mean() for a,b in zip(window,window[2:])]))
        choices.append((score, -abs(start-(_FRAMES-span)//2), start))
    _require(choices, f"Shot {number} has no usable moving segment for the closing montage.")
    return max(choices)[2]


def _pictures(shots, title):
    # Preserve continuity with hard cuts and a short fade at each end of the sequence.
    grade = [min(255, max(0, round((i-108)*1.035+108))) for i in range(256)]*3
    for number, (path, length) in enumerate(zip(shots, _lengths(len(shots))), 1):
        start = _montage_start(path, number) if length < _FRAMES else 0
        for i, frame in enumerate(_read(path, number=number)):
            if start <= i < start+length:
                yield ImageOps.fit(frame, _SIZE, method=Image.Resampling.LANCZOS).point(grade)
    yield from _title(title)


def _edit(path, shots, title, wav):
    cut = sum(_lengths(len(shots)))
    step = _RATE//_FPS
    mix = _sound(wav, (cut+_FRAMES)*step) if wav else None
    black = Image.new("RGB", _SIZE)
    with av.open(path, "w", format="mp4", options={"movflags":"+faststart"}) as movie:
        video = movie.add_stream("libx264", rate=_FPS)
        video.width, video.height = _SIZE
        video.pix_fmt = "yuv420p"
        # Reserve space for the moving title, AAC, mux overhead and encoder buffer.
        video.options = {"crf":"16", "preset":"medium", "maxrate":str(55_000//(cut//_FPS))+"k",
                         "bufsize":"1900k", "threads":"4"}
        if wav:
            audio = movie.add_stream("aac", rate=_RATE)
            audio.layout, audio.bit_rate = "stereo", 160000
        for i, picture in enumerate(_pictures(shots,title)):
            factor = min(1, i/8, (cut-1-i)/11) if i < cut else min(1, (i-cut)/14, (cut+_FRAMES-1-i)/15)
            if factor < 1:
                picture = Image.blend(black, picture, factor*factor*(3-2*factor))
            frame = av.VideoFrame.from_image(picture)
            frame.pts = i
            movie.mux(video.encode(frame))
            if wav:
                chunk = mix[:,i*step:(i+1)*step].copy()
                block = av.AudioFrame.from_ndarray(chunk, format="fltp", layout="stereo")
                block.sample_rate, block.pts = _RATE, i*step
                movie.mux(audio.encode(block))
        movie.mux(video.encode())
        if wav:
            movie.mux(audio.encode())


def _worker(request):
    if request.get("preflight"):
        for name in ("libx264", "aac"):
            av.Codec(name, "w")
        return {"ready":True}
    if request.get("shot"):
        motion = []
        for _ in _read(request["shot"], motion=motion):
            pass
        return {"motion":motion[0]}
    path, count, audio = request["path"], request["count"], request["audio"]
    if "shots" in request:
        _edit(path, request["shots"], request["title"], request["wav"])
    motion = []
    frames = sum(1 for _ in _read(path, count, audio, motion=motion))
    return dict(shots=count, frames=frames, seconds=frames//_FPS, width=_SIZE[0], height=_SIZE[1],
                audio=audio, motion=motion)


if __name__ == "__main__":
    import av
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont, ImageOps

    try:
        result = _worker(json.load(sys.stdin.buffer))
    except _InvalidCut as exc:
        result = {"error":str(exc)}
    except Exception:
        result = {"error":_CHECK}
    print(json.dumps(result))
