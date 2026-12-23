"""In-memory Windows speech check. Add --roundtrip to test the installed Whisper model."""
import io
import re
import sys
from unittest.mock import patch
import wave

import local_speech


PHRASE = "Use 0.9 kilograms at 20 dollars a kilo"


def _matches(text):
    # Whisper may spell out the quantities or normalize prices to currency.
    return bool(re.fullmatch(
        r"use (?:0\.9|zero point nine) (?:kilograms?|kg) at "
        r"(?:\$20(?:\.00)?|(?:20|twenty) dollars) a kilo[.!]?",
        " ".join(text.lower().split()),
    ))


def _recognize(pcm):
    import speech
    if not speech.MODEL.is_absolute() or not speech.MODEL.is_file():
        raise ValueError("The installed offline dictation model is required.")
    from pywhispercpp import utils
    try:
        with patch.object(utils, "download_model", side_effect=AssertionError("Downloads disabled.")):
            if not _matches(speech.transcribe(pcm)):
                raise ValueError("The synthesized phrase did not survive local dictation.")
    finally:
        speech._recognizer.cache_clear()


def main(*, roundtrip=False):
    audio = local_speech.synthesize(PHRASE)
    with wave.open(io.BytesIO(audio), "rb") as stream:
        frames = stream.getnframes()
        if ((stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) != (1, 2, 16000)
                or not 8000 <= frames <= 160000 or len(audio) != frames * 2 + 44):
            raise ValueError("Unexpected synthetic WAV format or duration.")
        if roundtrip:
            _recognize(stream.readframes(frames))
    print("In-memory speech passed.", frames, "samples.", "Local dictation passed." if roundtrip else "")


if __name__ == "__main__":
    main(roundtrip=sys.argv[1:] == ["--roundtrip"])
