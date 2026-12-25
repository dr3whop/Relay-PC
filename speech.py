"""Offline dictation. Only signed 16-bit mono PCM at 16 kHz enters the decoder."""
from functools import lru_cache
from pathlib import Path
from threading import Lock

from local_speech import transcribe_faster

RATE = 16000
MAX_BYTES = 2 * RATE * 120
MODEL = Path(__file__).resolve().parent / "AI Model" / "ggml-small.en-q5_1.bin"
_lock = Lock()


@lru_cache(maxsize=1)
def _recognizer():
    # Passing an existing absolute path keeps the library out of download mode.
    if not MODEL.is_file():
        raise ValueError(f"Dictation needs {MODEL.name} in Relay's AI Model folder.")
    try:
        from pywhispercpp.model import Model
        return Model(str(MODEL), context_params={"use_gpu": False}, language="en",
                     n_threads=6, no_context=True, suppress_nst=True,
                     print_progress=False, print_realtime=False, print_timestamps=False)
    except (ImportError, OSError, RuntimeError) as exc:
        raise ValueError("Could not load Whisper. Check the speech model and restart Relay using Start.cmd.") from exc


def transcribe(raw):
    if len(raw) % 2 or not RATE // 2 <= len(raw) <= MAX_BYTES:
        raise ValueError("Record between a quarter second and two minutes of audio.")
    import numpy as np
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768
    if np.max(np.abs(samples)) < 0.003:
        raise ValueError("No sound detected. Check your microphone and try again.")
    # The decoder context is shared by authenticated clients. Never overlap calls.
    if not _lock.acquire(blocking=False):
        raise ValueError("Relay is still transcribing another recording. Please retry in a moment.")
    try:
        result = transcribe_faster(samples)
        if result is None:
            segments = _recognizer().transcribe(samples)
            result = " ".join(s.text.strip() for s in segments if s.text.strip())
    finally:
        _lock.release()
    if not result:
        raise ValueError("No speech detected. Try speaking a little closer to the microphone.")
    return result
