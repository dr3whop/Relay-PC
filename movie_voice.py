"""Isolated speech worker for the two installed ComfyUI extensions.

Only this interpreter loads third-party model code. No server, graph metadata,
network access, or user-configurable module, model or voice sample paths.
"""
import importlib.util
import json
from pathlib import Path
import sys
import wave


VOICES = {"qwen":"Qwen3-TTS · Dramatic trailer", "af_heart":"Geeky Kokoro · Heart",
          "am_michael":"Geeky Kokoro · Michael", "am_adam":"Geeky Kokoro · Adam"}
SUITE = Path("custom_nodes/TTS-Audio-Suite/engines/qwen3_tts/impl")
QWEN = Path("models/TTS/Qwen3-TTS/Qwen3-TTS-12Hz-1.7B-CustomVoice")
GEEKY = Path("custom_nodes/ComfyUI-Geeky-Kokoro-TTS/node.py")
RATE = 24000
DURATION = 30
NARRATION_RMS = .125
NARRATION_PEAK = .88
LONG = "Shorten the narration to leave room for pauses and the closing title."


def _offline(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto", "subprocess.Popen", "os.system"):
        raise PermissionError("Local speech only.")


def validate(lines, voice):
    if (type(voice) is not str or voice not in VOICES or not isinstance(lines, list)
            or not 1 <= len(lines) <= 3
            or any(type(s) is not str or not 1 <= len(s) <= 260 or not s.isprintable()
                   or any(c in s for c in "<>[]{}") or not any(c.isalnum() for c in s) for s in lines)):
        raise ValueError("Choose a listed voice and short lines of plain text.")


def _kokoro(lines, voice):
    spec = importlib.util.spec_from_file_location("relay_geeky", Path.cwd()/GEEKY)
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    node = plugin.NODE_CLASS_MAPPINGS["GeekyKokoroTTS"]()
    node.INPUT_TYPES()
    label = next(name for name, code in node.AVAILABLE_VOICES.items() if code == voice)
    for text in lines:
        audio, _ = node.generate_speech(text, label, speed=.94, use_gpu=False)
        waveform = audio["waveform"]
        if waveform.ndim != 3 or tuple(waveform.shape[:2]) != (1, 1):
            raise ValueError("Expected mono ComfyUI AUDIO.")
        yield waveform[0, 0].detach().cpu().numpy(), audio["sample_rate"]


def _qwen(lines, mood):
    import torch
    sys.path.insert(0, str(Path.cwd()/SUITE))
    from qwen_tts.inference.qwen3_tts_model import Qwen3TTSModel
    model = Qwen3TTSModel.from_pretrained(str(Path.cwd()/QWEN), device_map="cpu",
                                          dtype=torch.bfloat16, attn_implementation="sdpa",
                                          local_files_only=True)
    instruction = {
        "suspense": ("Use a very deep, gravelly American baritone voice. Calm, restrained, suspenseful "
                     "and serious. Narrate a cinematic political thriller in a low, even register with "
                     "clear and precise pronunciation. Speak at a measured pace."),
        "adventure": ("A warm American baritone narrating an adventure trailer. Clear, energetic, "
                      "with growing anticipation. Give every word room. No shouting."),
        "drama": ("A low, warm American voice narrating a dramatic film. Honest and intimate. "
                  "Take a measured pace, with quiet emotion and clear pronunciation."),
    }[mood]
    waves, rate = model.generate_custom_voice(
        text=lines, language="English", speaker="Ryan", instruct=instruction, max_new_tokens=200,
        temperature=.6, subtalker_temperature=.6)
    if len(waves) != len(lines):
        raise ValueError("Incomplete narration.")
    for samples in waves:
        yield samples, rate


def _line(samples, rate):
    import numpy as np
    samples = np.asarray(samples, dtype=np.float32)
    if (rate != RATE or samples.ndim != 1 or not RATE//10 <= samples.size <= 30*RATE
            or not np.isfinite(samples).all() or np.max(np.abs(samples)) < .001):
        raise ValueError("Invalid speech audio.")
    active = np.flatnonzero(np.abs(samples) > .008*np.max(np.abs(samples)))
    clip = samples[max(0, active[0]-RATE//12):active[-1]+RATE//8].copy()
    edge = min(RATE//100, len(clip)//2)
    ramp = np.linspace(0, 1, edge)
    clip[:edge] *= ramp
    clip[-edge:] *= ramp[::-1]
    # Level each line using active 20 ms blocks so pauses do not raise its gain.
    block = RATE//50
    frames = np.pad(clip, (0, -len(clip) % block)).reshape(-1, block)
    rms = np.sqrt(np.mean(frames**2, axis=1, dtype=np.float64))
    peak = float(np.max(np.abs(clip)))
    if not np.isfinite(rms).all() or peak == 0:
        raise ValueError("Invalid speech audio.")
    level = np.percentile(rms[rms > .035*rms.max()], 85)
    return clip * min(NARRATION_RMS/level, NARRATION_PEAK/peak)


def _place(clips):
    """Leave a beat before the opening line and silence over the closing title."""
    import numpy as np
    first, gap = int(1.1*RATE), int(.8*RATE)
    last = int(23.8*RATE)-len(clips[-1])
    if len(clips) == 1:
        starts = (first,)
    elif len(clips) == 2:
        starts = (first, last)
    else:
        earliest, latest = first+len(clips[0])+gap, last-len(clips[1])-gap
        starts = (first, max(earliest, min(latest, 12*RATE-len(clips[1])//2)), last)
    track = np.zeros(DURATION*RATE, dtype="<f4")
    end = 0
    for start, clip in zip(starts, clips, strict=True):
        if start < end+gap or start+len(clip) > int(23.8*RATE):
            raise ValueError(LONG)
        end = start+len(clip)
        track[start:end] = clip
    return track


def run():
    data = json.loads(sys.stdin.buffer.read(12000))
    voice, lines = data["voice"], data["lines"]
    validate(lines, voice)
    sys.addaudithook(_offline)
    import numpy as np
    import torch
    torch.set_num_threads(4)
    torch.manual_seed(42)
    np.random.seed(42)
    with torch.inference_mode():
        source = _qwen(lines, data["mood"]) if voice == "qwen" else _kokoro(lines, voice)
        pcm = _place([_line(samples, rate) for samples, rate in source])
    with open(data["target"], "xb") as stream, wave.open(stream, "wb") as f:
        f.setparams((1,2,RATE,0,"NONE","raw"))
        f.writeframes(np.rint(pcm*32767).astype("<i2").tobytes())


if __name__ == "__main__":
    try:
        run()
    except ValueError as exc:
        if str(exc) == LONG:
            sys.exit(2)
        raise
