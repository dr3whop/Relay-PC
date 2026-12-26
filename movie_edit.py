"""Assemble staged movie files in a local PyAV worker, never on a URL.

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
from textwrap import wrap
import time
import wave

_LIMIT = 8 * 1024 * 1024
SHOT_LIMIT = 24 * 1024 * 1024
_FPS, _SIZE, _RATE = 16, (1280, 720), 48000
_WAV = "Choose a mono or stereo PCM WAV up to 8 MB, sampled at 8 to 96 kHz."
_CHECK = "Could not decode and check the movie. Check PyAV, NumPy and Pillow in the movie editor environment."
_TIMING = "Expected complete five-second shots at the selected speed of 16 or 24 fps."
_STOP = "Stopped editing the movie."


class _InvalidCut(ValueError):
    """Only deliberate checks may send a message out of the worker."""


def _require(condition, message):
    if not condition:
        raise _InvalidCut(message)


def validate_wav(raw):
    """Validate PCM or float RIFF/WAVE bytes and return the duration in seconds."""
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
    return size / speed


def _fps(request):
    fps = request.get("fps", _FPS)
    _require(type(fps) is int and fps in (16, 24), _TIMING)
    return fps


def _late_frames(fps):
    """Between 3.75 and 4.75 seconds, including both endpoints."""
    return range(15*fps//4, 19*fps//4+1)


def _lengths(count, fps=_FPS, *, draft=False):
    """With six sources, split the last five seconds between the two closing shots."""
    frames = (2 if draft else 5)*fps
    if count == 6:
        return (frames,)*4 + (frames//2,)*2
    return (frames,)*count


def _run(python, request, stopped):
    fps = _fps(request)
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
    elif request.get("voice"):
        _require(report == {"samples":30*_RATE}, _CHECK)
    elif request.get("continuity"):
        _require(type(report.get("frame")) is int and report["frame"] in _late_frames(fps), _CHECK)
    elif request.get("shot"):
        value = report.get("motion")
        _require(isinstance(value, float) and math.isfinite(value) and value > 0, _CHECK)
    else:
        total = sum(_lengths(request["count"], fps, draft=request.get("draft", False))) + 5*fps
        moving_shots = 0 if "storyboard" in request else request["count"]
        _require(report.get("shots") == request["count"] and report.get("audio") is request["audio"]
                 and report.get("frames") == total and report.get("seconds") == total//fps
                 and isinstance(report.get("motion"), list) and len(report["motion"]) == moving_shots
                 and (report.get("width"), report.get("height")) == _SIZE, _CHECK)
    return report


def _source(path, *, shot=False):
    path = Path(path).absolute()
    limit = SHOT_LIMIT if shot else _LIMIT
    _require(not str(path).startswith("\\\\") and not path.is_symlink() and path.is_file()
             and 0 < path.stat().st_size <= limit, f"Check the local movie files and the {limit // 1024**2} MB limit.")
    return str(path)


def preflight(python):
    """Check dependencies and codecs before starting any GPU work."""
    _run(python, {"preflight":True}, lambda:False)


def check_shot(python, path, *, fps=_FPS, native=False, stopped=lambda:False):
    """Reject a bad source as soon as its render arrives."""
    _require(type(native) is bool and (not native or fps == _FPS), _TIMING)
    return _run(python, dict(shot=_source(path,shot=True), fps=fps, native=native), stopped)["motion"]


def verify(python, path, count, *, audio=False, fps=_FPS, stopped=lambda:False):
    """Reopen a finished movie and inspect all expected streams, frames and cuts."""
    _require(type(count) is int and 1 <= count <= 6 and type(audio) is bool, _TIMING)
    return _run(python, dict(path=_source(path), count=count, audio=audio, fps=fps), stopped)


def assemble(python, shots, title, target, *, soundtrack=None, fps=_FPS, stopped=lambda:False):
    """Finish a private cut, then link its verified bytes to a new staging path."""
    _require(1 <= len(shots) <= 6, _TIMING)
    _require(isinstance(title, str) and 0 < len(title.strip()) <= 80 and title.isprintable(),
             "Use a one-line movie title up to 80 characters.")
    request = dict(shots=[_source(p,shot=True) for p in shots], title=title.strip(), count=len(shots), fps=fps,
                   audio=soundtrack is not None, wav=_source(soundtrack) if soundtrack is not None else None)
    return _stage(python, request, target, "cut.mp4", stopped)


def assemble_animatic(python, plan, target, *, soundtrack=None, fps=_FPS, stopped=lambda:False, draft=False):
    """Encode the checked storyboard as a timed preview when ComfyUI cannot render."""
    import movie_plan
    plan = movie_plan.validate(plan)
    request = dict(title=plan["title"], storyboard=plan["shots"], count=len(plan["shots"]),
                   fps=fps, audio=soundtrack is not None,
                   wav=_source(soundtrack) if soundtrack is not None else None)
    if draft:
        request["draft"] = True
    return _stage(python, request, target, "animatic.mp4", stopped)


def mix(python, voice, music, target, *, generated=False, stopped=lambda:False):
    """Balance a supplied voice recording over an instrumental for a thirty-second movie."""
    return _stage(python, dict(voice=_source(voice), music=_source(music), generated=generated),
                  target, "mix.wav", stopped)


def continuity_frame(python, shot, target, *, fps=_FPS, stopped=lambda:False):
    """Carry the visible subject forward using a clear frame from late in a checked shot."""
    return _stage(python, dict(continuity=_source(shot,shot=True), fps=fps), target, "reference.png", stopped)


def _stage(python, request, target, name, stopped):
    target = Path(target).absolute()
    _require(not os.path.lexists(target) and not str(target).startswith("\\\\"), "Choose a new local movie file.")
    try:
        with TemporaryDirectory(dir=target.parent) as folder:
            result = Path(folder) / name
            report = _run(python, dict(request, path=str(result)), stopped)
            _source(result)
            os.link(result, target)
            return report
    except OSError:
        raise ValueError("Could not stage the movie. Check local storage and the destination.") from None


def _sound(wav, samples, *, full=False):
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
    _require(not full or pos >= samples-_RATE//20, "Choose an instrumental covering the full 30 seconds.")
    mix *= min(1, .94/peak)
    attack, release = min(_RATE//40, pos//2), min(_RATE//2, pos//2)
    mix[:,:attack] *= np.linspace(0, 1, attack)
    mix[:,pos-release:pos] *= np.linspace(1, 0, release)
    return mix


def _mixdown(voice, music):
    """Use active 20 ms levels so dramatic pauses do not inflate the dialogue gain."""
    block = _RATE//50
    def levels(track):
        rms = np.sqrt(np.mean(track.reshape(2,-1,block)**2, axis=(0,2)))
        loud = rms[rms > .035*rms.max()]
        _require(len(loud) >= 10, "A soundtrack recording has too little audible sound.")
        return rms, float(np.percentile(loud, 85))

    speaking, voice_level = levels(voice)
    _, music_level = levels(music)
    # Look ahead by 140 ms, hold between syllables, and ease back over 400 ms.
    active = (speaking > voice_level*.055).astype(float)
    held = np.minimum(1, np.convolve(active, np.ones(24), mode="full")[7:7+len(active)])
    release = np.linspace(1,0,20)**2
    envelope = np.convolve(held, release/release.sum(), mode="full")[:len(active)]
    t = np.arange(len(active))/50
    # Open at full strength and lift the score under the closing title.
    level = np.interp(t, [0, .9, 2, 24, 25, 30], [.095,.095,.070,.070,.105,.105])
    gain = (level*(1-envelope) + .022*envelope) / music_level
    bed = np.interp(np.arange(voice.shape[1]), np.arange(len(active))*block, gain)
    mixed = voice*(.1/voice_level) + music*bed
    peak = float(np.max(np.abs(mixed)))
    _require(np.isfinite(peak) and peak > .001, "The mixed audio is silent or damaged.")
    mixed *= min(1, .90/peak)
    return mixed


def _mix(voice, music, target, *, generated=False):
    samples = 30*_RATE
    # A checked ACE score can finish up to two seconds early. Fade before the silent tail.
    mixed = _mixdown(_sound(voice, samples), _sound(music, samples, full=not generated))
    with wave.open(target, "wb") as output:
        output.setparams((2,2,_RATE,0,"NONE","raw"))
        output.writeframes(np.rint(mixed.T*32767).astype("<i2").tobytes())
    validate_wav(Path(target).read_bytes())
    return {"samples":samples}


def _sample(picture):
    gray = picture.convert("L").resize((160,90), Image.Resampling.BOX)
    return np.asarray(gray, dtype=np.int16)


def _continuity(path, target, fps=_FPS):
    """Rank late frames by resolved midtone detail, discounting clipping and blank frames."""
    best, selected, index = 0, None, None
    late = _late_frames(fps)
    for i, picture in enumerate(_read(path, fps=fps)):
        if i in late:
            gray = np.asarray(picture.convert("L").resize((416,240), Image.Resampling.BOX), dtype=np.int16)
            if gray.std() <= 3:
                continue
            center = gray[1:-1,1:-1]
            edges = np.abs(4*center-gray[2:,1:-1]-gray[:-2,1:-1]-gray[1:-1,2:]-gray[1:-1,:-2])
            detail = np.minimum(edges, 64) * ((center > 8) & (center < 248))
            score = detail.mean()+detail[30:-30,80:-80].mean()
            if score > best:
                best, selected, index = score, picture, i
    _require(selected is not None, "No clear late frame was available for the returning character.")
    selected.save(target, format="PNG")
    return {"frame":index}


def _inspect(picture, samples, index, length=None, fps=_FPS):
    """Measure each shot independently, clear of the opening and closing fades."""
    quarter = fps//4
    length = 5*fps if length is None else length
    if (3*quarter if length == 5*fps else quarter) <= index < length-3*quarter and index % quarter == 0:
        samples.append(_sample(picture))


def _motion(samples, number):
    subject = f"Shot {number}" if number else "This shot"
    _require(len(samples) >= 3 and sum(s.std() > 3 for s in samples) > len(samples)//2,
             f"{subject} looks blank. Review it before assembling the movie.")
    changes = [np.abs(a-b) for a,b in zip(samples,samples[2:])]
    _require(sum(np.count_nonzero(d > 6) >= d.size//300 for d in changes) >= 2,
             f"{subject} looks frozen. Review it before assembling the movie.")
    return round(float(max(d.mean() for d in changes)), 3)


def _read(path, count=0, audio=False, number=None, motion=None, fps=_FPS, native=False, animatic=False, draft=False):
    """Yield source frames or check the final cut in presentation order."""
    # For a single source (count=0) there is no title, only one full-length shot.
    lengths = _lengths(count, fps, draft=draft) + (5*fps,)
    total = sum(lengths)
    with open(_source(path,shot=not count), "rb") as stream, av.open(stream, format="mov") as movie:
        _require(len(movie.streams) == 1+int(audio) and len(movie.streams.video) == 1
                 and len(movie.streams.audio) == int(audio), "Unexpected movie tracks.")
        track = movie.streams.video[0]
        _require(track.codec_context.name == "h264" and track.average_rate == fps and track.frames == total
                 and track.duration * track.time_base == total // fps, _TIMING)
        size = track.width, track.height
        if count or native:
            _require(size == _SIZE, "Expected 1280 × 720 footage.")
        elif fps == 24:
            _require(size == (1280,704), "Expected 1280 × 704 footage.")
        else:
            _require(640 <= track.width <= 1280 and 352 <= track.height <= 720
                     and 1.65 <= track.width/track.height <= 1.9, "Unexpected shot dimensions.")
        if audio:
            sound = movie.streams.audio[0]
            _require(sound.codec_context.name == "aac" and sound.rate == _RATE
                     and abs(sound.duration*sound.time_base - total//fps) < .03, "Unexpected audio duration.")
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
                     and frame.pts is not None and frame.pts * frame.time_base * fps == frames, _TIMING)
            picture = frame.to_image()
            if animatic or (count and part == count):
                if index == lengths[part]//2:
                    _require(picture.convert("L").getextrema()[1] > 100, "A storyboard or title card looks blank.")
            else:
                _inspect(picture, samples, index, lengths[part], fps)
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
            _require(abs(heard-total*_RATE//fps) <= 1024 and peak > .0001, "The movie audio is incomplete.")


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


def _title(text, fps=_FPS):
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
    for i in range(5*fps):
        scale = 1 - .048*i/(5*fps-1)
        move = (scale,0,640*(1-scale),0,scale,360*(1-scale))
        yield card.transform(_SIZE, Image.Transform.AFFINE, move, resample=Image.Resampling.BICUBIC)


def _montage_start(path, number, fps=_FPS):
    """Choose continuous action without retaining a second full-resolution clip."""
    quarter = fps//4
    samples = [_sample(frame) for i,frame in enumerate(_read(path,number=number,fps=fps)) if i % quarter == 0]
    span = 5*fps//2
    choices = []
    # Inspect each 2.5-second window at quarter seconds, clear of both ends.
    for start in range(quarter, span, quarter):
        window = samples[start//quarter+1:(start+span)//quarter-3]
        try:
            _motion(window, number)
        except _InvalidCut:
            continue
        # A median favors sustained motion over a single flash. Prefer the center on ties.
        score = float(np.median([np.abs(a-b).mean() for a,b in zip(window,window[2:])]))
        choices.append((score, -abs(start-span//2), start))
    _require(choices, f"Shot {number} has no usable moving segment for the closing montage.")
    return max(choices)[2]


def _pictures(shots, title, fps):
    # Preserve continuity with hard cuts and a short fade at each end of the sequence.
    grade = [min(255, max(0, round((i-108)*1.035+108))) for i in range(256)]*3
    for number, (path, length) in enumerate(zip(shots, _lengths(len(shots), fps)), 1):
        start = _montage_start(path, number, fps) if length < 5*fps else 0
        for i, frame in enumerate(_read(path, number=number, fps=fps)):
            if start <= i < start+length:
                yield ImageOps.fit(frame, _SIZE, method=Image.Resampling.LANCZOS).point(grade)
    yield from _title(title, fps)


def _fade(i, cut, fps):
    """Keep the same fade durations in seconds when switching frame rates."""
    if i < cut:
        return min(1, i/(fps*.5), (cut-1-i)/(fps*11/16))
    return min(1, (i-cut)/(fps*14/16), (cut+5*fps-1-i)/(fps*15/16))


def _storyboard_frames(shots, title, fps, *, draft=False):
    for number, (shot, length) in enumerate(zip(shots, _lengths(len(shots), fps, draft=draft)), 1):
        card = Image.new("RGB", _SIZE, (12, 21, 33))
        _line(card, f"STORYBOARD   /   SHOT {number}", 130, 34, 3, (218, 178, 129))
        rows = wrap(shot, width=58)[:12]
        for index, row in enumerate(rows):
            _line(card, row, 360+37*index-18*(len(rows)-1), 27, 0, (242, 235, 221))
        for _ in range(length):
            yield card
    yield from _title(title, fps)


def _edit(path, shots, title, wav, fps, *, animatic=False, draft=False):
    cut = sum(_lengths(len(shots), fps, draft=draft))
    step = _RATE//fps
    mix = _sound(wav, (cut+5*fps)*step) if wav else None
    black = Image.new("RGB", _SIZE)
    with av.open(path, "w", format="mp4", options={"movflags":"+faststart"}) as movie:
        video = movie.add_stream("libx264", rate=fps)
        video.width, video.height = _SIZE
        video.pix_fmt = "yuv420p"
        # Reserve space for the moving title, AAC, mux overhead and encoder buffer.
        video.options = {"crf":"16", "preset":"ultrafast" if draft else "medium", "maxrate":str(55_000//(cut//fps))+"k",
                         "bufsize":"1900k", "threads":"4"}
        if wav:
            audio = movie.add_stream("aac", rate=_RATE)
            audio.layout, audio.bit_rate = "stereo", 160000
        pictures = _storyboard_frames(shots, title, fps, draft=draft) if animatic else _pictures(shots, title, fps)
        for i, picture in enumerate(pictures):
            factor = _fade(i, cut, fps)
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
    fps = _fps(request)
    if request.get("preflight"):
        for name in ("libx264", "aac"):
            av.Codec(name, "w")
        return {"ready":True}
    if request.get("voice"):
        return _mix(request["voice"], request["music"], request["path"], generated=request.get("generated", False))
    if request.get("continuity"):
        return _continuity(request["continuity"], request["path"], fps)
    if request.get("shot"):
        motion = []
        for _ in _read(request["shot"], motion=motion, fps=fps, native=request.get("native", False)):
            pass
        return {"motion":motion[0]}
    path, count, audio = request["path"], request["count"], request["audio"]
    draft = request.get("draft", False)
    if "shots" in request:
        _edit(path, request["shots"], request["title"], request["wav"], fps)
    if "storyboard" in request:
        _edit(path, request["storyboard"], request["title"], request["wav"], fps, animatic=True, draft=draft)
    motion = []
    frames = sum(1 for _ in _read(path, count, audio, motion=motion, fps=fps,
                                 animatic="storyboard" in request, draft=draft))
    return dict(shots=count, frames=frames, seconds=frames//fps, width=_SIZE[0], height=_SIZE[1],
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
