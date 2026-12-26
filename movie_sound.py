"""Private, offline ComfyUI speech plugins for cinematic voice-over."""
import json
import os
from pathlib import Path
import subprocess
import time
import wave

from desk import check
import movie_voice
from movie_voice import VOICES


_FAILED = "Check the local RelaySpeech environment, selected ComfyUI voice plugin and model files."
_BRIEF = "Use a shorter, plain-English premise for local narration, up to 46 words."
_STOP = "Local movie narration stopped."


def lines(movie):
    """Use the director's lines or break a fixed premise at punctuation."""
    if movie.get("direction"):
        import movie_plan
        script = movie_plan.validate_direction(movie["direction"])["narration"]
    else:
        words = movie["plan"]["premise"].split()
        check(1 <= len(words) <= 46, _BRIEF)
        if len(words) < 9:
            script = [" ".join(words)]
        else:
            def cost(cut):
                if words[cut-1].endswith((".", "!", "?")):
                    return 0
                if words[cut-1].endswith((",", ";", ":", "—")):
                    return 2
                if words[cut].lower() in ("and","but","until","before","when","where","while","as","to"):
                    return 10
                return 16

            n = len(words)
            _, a, b = min((cost(i)+cost(j)+sum((k-n/3)**2 for k in (i,j-i,n-j))/12, i, j)
                          for i in range(2,n-3) for j in range(i+2,n-1))
            script = [" ".join(chunk) for chunk in (words[:a], words[a:b], words[b:])]
    movie_voice.validate(script, movie.get("voice", "qwen"))
    return script


def preflight(voice):
    """Resolve only the installed local interpreter and models, never a job-supplied path."""
    import comfy_runtime
    check(voice in tuple(VOICES), _FAILED)
    configured = os.getenv("RELAY_SPEECH_ROOT")
    if configured:
        root = Path(configured)
    else:
        comfy = comfy_runtime.configured_root()
        check(comfy.is_absolute() and not str(comfy).startswith("\\\\"), _FAILED)
        root = comfy.parent.parent/"RelaySpeech"
    check(root.is_absolute() and not str(root).startswith("\\\\") and root.is_dir(), _FAILED)
    python = root/"venv"/"Scripts"/"python.exe"
    check(python.is_file(), _FAILED)
    if voice == "qwen":
        check((root/movie_voice.SUITE/"qwen_tts/inference/qwen3_tts_model.py").is_file()
              and all((root/movie_voice.QWEN/name).is_file() for name in (
                  "model.safetensors","config.json","generation_config.json","preprocessor_config.json",
                  "tokenizer_config.json","speech_tokenizer/model.safetensors","speech_tokenizer/config.json",
                  "speech_tokenizer/preprocessor_config.json","vocab.json","merges.txt")), _FAILED)
    else:
        cache = root/"hf/hub/models--hexgrad--Kokoro-82M"
        ref = cache/"refs/main"
        check((root/movie_voice.GEEKY).is_file() and ref.is_file() and ref.stat().st_size <= 64, _FAILED)
        rev = ref.read_text(encoding="ascii").strip()
        check(len(rev)==40 and all(c in "0123456789abcdef" for c in rev), _FAILED)
        check(all((cache/"snapshots"/rev/name).is_file() for name in (
            "config.json","kokoro-v1_0.pth","voices/"+voice+".pt")), _FAILED)
        check((root/"venv/Lib/site-packages/en_core_web_sm").is_dir(), _FAILED)
    return root, python


def installed():
    """Choose the first complete local model. Machines without speech keep the score menu."""
    for voice in ("qwen", "am_michael", "af_heart", "am_adam"):
        try:
            preflight(voice)
        except (OSError, ValueError):
            continue
        return voice
    return ""


def record(target, script, stopped, voice, *, mood="suspense", parallel=False):
    import comfy_runtime
    import movie_edit
    check(not stopped(), _STOP)
    movie_voice.validate(script, voice)
    root, python = preflight(voice)
    check(target.is_absolute() and not os.path.lexists(target) and not str(target).startswith("\\\\"), _FAILED)
    check(mood in ("suspense","drama","adventure"), _FAILED)
    payload = json.dumps(dict(lines=script, voice=voice, mood=mood, target=str(target))).encode()
    env = dict(os.environ, HF_HOME=str(root/"hf"), HF_HUB_CACHE=str(root/"hf/hub"),
               CUDA_VISIBLE_DEVICES="-1",
               HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    if voice == "qwen" and not parallel:
        comfy_runtime.release_idle()
    try:
        with subprocess.Popen([str(python), "-I", "-B", "-X", "utf8", str(Path(movie_voice.__file__).resolve())],
                              env=env, cwd=root, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)) as proc:
            limit = time.monotonic()+360
            try:
                while True:
                    check(not stopped(), _STOP)
                    check(time.monotonic()<limit, _FAILED)
                    try:
                        proc.communicate(payload, timeout=.4)
                        break
                    except subprocess.TimeoutExpired:
                        payload = None
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
            check(proc.returncode != 2, movie_voice.LONG)
            frames = movie_voice.DURATION*movie_voice.RATE
            check(proc.returncode == 0 and target.stat().st_size == 44+2*frames, _FAILED)
        check(not stopped(), _STOP)
        with wave.open(str(target), "rb") as narration:
            check((narration.getnchannels(), narration.getsampwidth(), narration.getframerate(),
                   narration.getnframes()) == (1, 2, movie_voice.RATE, frames),
                  _FAILED)
        movie_edit.validate_wav(target.read_bytes())
    except (OSError, EOFError, wave.Error, subprocess.SubprocessError):
        raise ValueError(_FAILED) from None


def create(python, root, movie, track, guard, stage, stopped, *, recorded=False):
    import movie_edit
    guard()
    narrator = movie.get("voice","qwen")
    voice = root / "narration.wav"
    if not recorded:
        stage("Recording locally with " + VOICES[narrator])
        record(voice, lines(movie), stopped, narrator, mood=narration_mood(movie))
    guard()
    if track is None:
        return voice
    stage("Ducking the movie score under local narration")
    mixed = root / "mix.wav"
    movie_edit.mix(python, voice, track, mixed, generated="aceSeed" in movie, stopped=stopped)
    guard()
    return mixed


def narration_mood(movie):
    return movie.get("direction",{}).get("mood") or movie.get("localScore",{}).get("movieScore","suspense")
