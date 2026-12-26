"""Analyze and master recordings with local FFmpeg libraries or the executable."""

import json
import math
from pathlib import Path
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock
import warnings
import wave


def analyze_wav(path):
    """Return duration, format, and peak/RMS in full-scale units and dBFS.

    All channels contribute to RMS. Integer PCM widths from 8 to 32 bits are
    supported. Empty or silent audio has zero amplitude and -inf dBFS.
    """
    with wave.open(str(path), "rb") as source:
        channels = source.getnchannels()
        rate = source.getframerate()
        width = source.getsampwidth()
        if width not in (1, 2, 3, 4):
            raise ValueError('WAV analysis requires 8-, 16-, 24-, or 32-bit integer PCM')
        frame_count = source.getnframes()
        sample_count = 0
        peak = 0
        squared_sum = 0
        while data := source.readframes(8192):
            if len(data) % (channels * width):
                raise ValueError("WAV data ends with an incomplete frame")
            if width == 1:
                samples = (value - 128 for value in data)
            elif width == 3:
                samples = (
                    int.from_bytes(data[offset:offset + 3], "little", signed=True)
                    for offset in range(0, len(data), 3)
                )
            else:
                fmt = "<h" if width == 2 else "<i"
                samples = (value for (value,) in struct.iter_unpack(fmt, data))
            for sample in samples:
                peak = max(peak, abs(sample))
                squared_sum += sample * sample
            sample_count += len(data) // width

    if sample_count != frame_count * channels:
        raise ValueError("WAV data is shorter than its declared frame count")

    full_scale = 1 << (8 * width - 1)
    peak /= full_scale
    rms = math.sqrt(squared_sum / sample_count) / full_scale if sample_count else 0.0
    return {
        "duration_sec": frame_count / rate,
        "channels": channels,
        "sample_rate": rate,
        "sample_width": width,
        "peak": peak,
        "rms": rms,
        "peak_dbfs": 20 * math.log10(peak) if peak else -math.inf,
        "rms_dbfs": 20 * math.log10(rms) if rms else -math.inf,
    }



_FFMPEG_LOG_LOCK = Lock()
_LOUDNESS_GATE = -70.0


def _filtered_frames(av, source, stream, filters):
    codec = stream.codec_context
    graph = av.filter.Graph()
    nodes = [graph.add_abuffer(sample_rate=codec.sample_rate, format=codec.format.name,
                               layout=codec.layout.name, time_base=stream.time_base)]
    nodes.extend(graph.add(name, arguments) for name, arguments in filters)
    nodes.append(graph.add("abuffersink"))
    graph.link_nodes(*nodes)
    graph.configure()

    def drain():
        while True:
            try:
                yield graph.pull()
            except (av.error.BlockingIOError, av.error.EOFError):
                return

    for frame in source.decode(stream):
        graph.push(frame)
        yield from drain()
    graph.push(None)
    yield from drain()


def _loudness_from_log(av, source, stream):
    # PyAV versions without frame metadata expose FFmpeg's final input reading in the filter log.
    with _FFMPEG_LOG_LOCK:
        previous = av.logging.get_level()
        av.logging.set_level(av.logging.INFO)
        try:
            with av.logging.Capture(local=True) as messages:
                for _ in _filtered_frames(av, source, stream, [("loudnorm", "print_format=json")]):
                    pass
        finally:
            av.logging.set_level(previous)
    for _, component, message in reversed(messages):
        if component == "loudnorm" and '"input_i"' in message:
            return float(json.loads(message)["input_i"])
    return None


def integrated_loudness(path):
    """Measure the first audio stream in LUFS. Return None below the EBU R128 gate."""
    import av

    try:
        with av.open(str(path), format="wav") as source:
            stream = source.streams.audio[0]
            if hasattr(av.AudioFrame, "metadata"):
                value = None
                for frame in _filtered_frames(av, source, stream, [("ebur128", "metadata=1")]):
                    if "lavfi.r128.I" in frame.metadata:
                        value = float(frame.metadata["lavfi.r128.I"])
            else:
                value = _loudness_from_log(av, source, stream)
    except (av.FFmpegError, IndexError, KeyError) as error:
        raise ValueError("Could not measure integrated loudness for this WAV.") from error
    return value if value is not None and math.isfinite(value) and value > _LOUDNESS_GATE else None


def _write_bundled_wav(input_path, output_path, input_format, filters, codec, *, max_bytes):
    import av

    try:
        with av.open(str(input_path), format=input_format) as source:
            stream = source.streams.audio[0]
            decoder = stream.codec_context
            channels = len(decoder.layout.channels)
            width = 2 if codec == "pcm_s16le" else 3
            remaining = max_bytes - 128
            with av.open(str(output_path), "w", format="wav") as target:
                encoder = target.add_stream(codec, rate=decoder.sample_rate)
                encoder.codec_context.layout = decoder.layout.name
                for frame in _filtered_frames(av, source, stream, filters):
                    remaining -= frame.samples * channels * width
                    if remaining < 0:
                        raise ValueError("The decoded WAV exceeds Relay’s 8 MB file limit.")
                    target.mux(encoder.encode(frame))
                target.mux(encoder.encode(None))
    except (av.FFmpegError, IndexError) as error:
        raise ValueError(f"Could not process the attached {input_format.upper()} audio.") from error


def decode_mp3(input_path, output_path, *, max_bytes):
    """Decode the first local MP3 stream to bounded PCM without a separate executable."""
    _write_bundled_wav(input_path, output_path, "mp3", [], "pcm_s16le", max_bytes=max_bytes)


def _wav_timing(path):
    try:
        with wave.open(str(path), "rb") as source:
            rate = source.getframerate()
            return source.getnframes() / rate, rate
    except wave.Error:
        # FFmpeg can read encodings such as float WAV that older wave cannot.
        ffprobe = shutil.which("ffprobe")
        if ffprobe is None:
            import av

            with av.open(str(path), format="wav") as source:
                stream = source.streams.audio[0]
                if stream.duration is None:
                    raise ValueError("Could not read WAV duration and sample rate") from None
                return float(stream.duration * stream.time_base), stream.codec_context.sample_rate
        result = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "a:0",
             "-show_entries", "stream=duration,sample_rate", "-of", "json", str(path)],
            check=True, capture_output=True, text=True,
        )
        try:
            stream = json.loads(result.stdout)["streams"][0]
            duration = float(stream["duration"])
            rate = int(stream["sample_rate"])
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ValueError("Could not read WAV duration and sample rate") from exc
        return duration, rate


def master_audio(input_path, output_path, target_lufs=-14.0, fade_in_sec=0.0,
                 fade_out_sec=1.5, *, bundled_limit=None):
    """Master a WAV to WAV, MP3 or FLAC, returning the output Path.

    Fades are capped at the track duration and applied before single-pass
    loudness normalization. An explicit bundled limit enables local WAV
    export when the FFmpeg executable is unavailable. Failed exports preserve
    any existing destination.
    """
    source = Path(input_path).resolve(strict=True)
    destination = Path(output_path).resolve()
    if not source.is_file():
        raise ValueError("input_path must be a WAV file")
    if source == destination:
        raise ValueError("input and output must be different files")
    codec = {".wav": "pcm_s24le", ".mp3": "libmp3lame", ".flac": "flac"}.get(
        destination.suffix.lower()
    )
    if codec is None:
        raise ValueError("output_path must end in .wav, .mp3 or .flac")
    if not -70 <= target_lufs <= -5:
        raise ValueError("target_lufs must be between -70 and -5")
    if any(not math.isfinite(value) or value < 0 for value in (fade_in_sec, fade_out_sec)):
        raise ValueError("fade durations must be finite and nonnegative")

    ffmpeg = shutil.which("ffmpeg")
    bundled = ffmpeg is None and bundled_limit is not None and destination.suffix.lower() == ".wav"
    if ffmpeg is None and not bundled:
        warnings.warn("FFmpeg is unavailable. No mastered audio was exported.", RuntimeWarning,
                      stacklevel=2)
        return None

    duration, rate = _wav_timing(source)
    if not math.isfinite(duration) or duration <= 0 or rate <= 0:
        raise ValueError("input WAV must contain audio with a valid duration and sample rate")

    filters = []
    if fade_in_sec:
        filters.append(f"afade=t=in:st=0:d={min(fade_in_sec, duration):.9f}")
    if fade_out_sec:
        fade = min(fade_out_sec, duration)
        filters.append(f"afade=t=out:st={duration - fade:.9f}:d={fade:.9f}")
    filters.append(f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11")

    with TemporaryDirectory(prefix=".relay-master-", dir=destination.parent) as folder:
        temporary = Path(folder) / ("master" + destination.suffix.lower())
        if bundled:
            settings = [tuple(item.split("=", 1)) for item in filters]
            settings.append(("aresample", str(rate)))
            _write_bundled_wav(source, temporary, "wav", settings, codec, max_bytes=bundled_limit)
            temporary.replace(destination)
            return destination
        command = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-n",
            "-i", str(source), "-map", "0:a:0", "-af", ",".join(filters),
            "-ar", str(rate), "-c:a", codec,
        ]
        if codec == "libmp3lame":
            command.extend(["-q:a", "2"])
        command.append(str(temporary))
        subprocess.run(command, check=True, capture_output=True, text=True, timeout=60 if bundled_limit else None)
        temporary.replace(destination)
    return destination
