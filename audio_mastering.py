"""Analyze PCM WAV files and master WAV tracks with a local FFmpeg installation."""

import json
import math
from pathlib import Path
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory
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


def _wav_timing(path):
    try:
        with wave.open(str(path), "rb") as source:
            rate = source.getframerate()
            return source.getnframes() / rate, rate
    except wave.Error:
        # FFmpeg can read encodings such as float WAV that older wave cannot.
        ffprobe = shutil.which("ffprobe")
        if ffprobe is None:
            raise ValueError("This WAV encoding requires ffprobe on PATH") from None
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
                 fade_out_sec=1.5):
    """Master a WAV to WAV, MP3 or FLAC, returning the output Path.

    Fades are capped at the track duration and applied before single-pass
    loudness normalization. If FFmpeg is unavailable, warn and return None
    without writing an output. FFmpeg failures raise CalledProcessError and
    preserve any existing output.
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
    if ffmpeg is None:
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
        command = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-n",
            "-i", str(source), "-map", "0:a:0", "-af", ",".join(filters),
            "-ar", str(rate), "-c:a", codec,
        ]
        if codec == "libmp3lame":
            command.extend(["-q:a", "2"])
        command.append(str(temporary))
        subprocess.run(command, check=True, capture_output=True, text=True)
        temporary.replace(destination)
    return destination
