"""Optional, local Kokoro worker. One plain-text turn per child, no audio files."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import wave


SPEAKERS = {"heart":3, "bella":2, "michael":16, "adam":11}
MODEL = "kokoro-int8-multi-lang-v1_0"
UNAVAILABLE = "The local natural voice is unavailable. Try a Windows voice in Settings."


def folder():
    return Path(os.environ.get("LOCALAPPDATA",""))/"RelayDevelopment"/"Voices"/"kokoro-1"


def available():
    try:
        root=folder()
        return (os.name=="nt" and sys.version_info[:2]==(3,12) and root.is_absolute()
                and os.getenv("RELAY_OFFLINE")!="1"
                and (root/"version").read_bytes()==b"kokoro-1.0-sherpa-2.0.4"
                and (root/"runtime"/"sherpa_onnx"/"__init__.py").is_file()
                and (root/MODEL/"model.int8.onnx").stat().st_size==114202993
                and (root/MODEL/"voices.bin").stat().st_size==28200960)
    except OSError:
        return False


def _load(root):
    # Only the dedicated worker imports the optional binaries. Keep them out
    # of the web server, the GPU queue and the disconnected application.
    sys.path.insert(0,str(root/"runtime"))
    import sherpa_onnx as engine
    if engine.__version__!="2.0.4":
        raise ValueError(UNAVAILABLE)
    files=root/MODEL
    model=engine.OfflineTtsKokoroModelConfig(
        model=str(files/"model.int8.onnx"),voices=str(files/"voices.bin"),tokens=str(files/"tokens.txt"),
        lexicon=str(files/"lexicon-us-en.txt"))
    config=engine.OfflineTtsConfig(model=engine.OfflineTtsModelConfig(
        kokoro=model,provider="cpu",num_threads=4,debug=False),max_num_sentences=1)
    if not config.validate():
        raise ValueError(UNAVAILABLE)
    reader=engine.OfflineTts(config)
    if reader.sample_rate!=24000 or reader.num_speakers<=max(SPEAKERS.values()):
        raise ValueError(UNAVAILABLE)
    return reader


def _convert(samples):
    """Resample the worker's 24 kHz output to Relay's 16 kHz mono playback format."""
    import numpy as np
    pcm=np.asarray(samples,dtype=np.float32)
    if pcm.ndim!=1 or not 2400<=len(pcm)<=90*24000 or not np.isfinite(pcm).all():
        raise ValueError(UNAVAILABLE)
    # Filter out frequencies above the new Nyquist frequency. Every other
    # output sample is halfway between two input samples.
    taps=np.arange(-24,25)
    kernel=np.sinc(taps*.625)*np.hamming(len(taps))
    filtered=np.convolve(pcm,kernel/kernel.sum(),mode="same")
    even=filtered[::3]
    odd=(filtered[1::3][:len(filtered)//3]+filtered[2::3])*.5
    result=np.empty(len(even)+len(odd))
    result[::2],result[1::2]=even,odd
    buf=io.BytesIO()
    with wave.open(buf,"wb") as wav:
        wav.setparams((1,2,16000,0,"NONE","not compressed"))
        wav.writeframes((np.clip(result,-1,1)*32767).astype("<i2").tobytes())
    return buf.getvalue()


def _main():
    if len(sys.argv)==3 and sys.argv[1]=="--check":
        engine=_load(Path(sys.argv[2]).resolve(strict=True))
        print("Voice model loaded",engine.num_speakers,"speakers at",engine.sample_rate,"Hz")
        return
    if len(sys.argv)!=1 or not available():
        raise ValueError(UNAVAILABLE)
    data=json.loads(sys.stdin.buffer.read(12000))
    voice,speed,text=data["voice"],data["speed"],data["text"]
    if (voice not in SPEAKERS or speed not in (.85,1,1.15) or type(text) is not str
            or not 0<len(text)<=720 or not text.isprintable() or "<" in text or ">" in text):
        raise ValueError(UNAVAILABLE)
    reader=_load(folder())
    # No markup, external resources, saved recordings or speaker cloning.
    audio=reader.generate(text,sid=SPEAKERS[voice],speed=float(speed))
    if audio.sample_rate!=24000:
        raise ValueError(UNAVAILABLE)
    sys.stdout.buffer.write(_convert(audio.samples))


def run(text,voice,speed,cancelled):
    if not available() or voice not in SPEAKERS:
        raise ValueError(UNAVAILABLE)
    payload=json.dumps(dict(text=text,voice=voice,speed=speed),ensure_ascii=False).encode("utf8")
    deadline=time.monotonic()+15
    args=[sys.executable,"-I","-B","-X","utf8",str(Path(__file__).resolve())]
    with subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                          creationflags=subprocess.CREATE_NO_WINDOW,close_fds=True) as worker:
        try:
            while True:
                if cancelled and cancelled():
                    raise InterruptedError
                if time.monotonic()>=deadline:
                    raise TimeoutError
                try:
                    data,_=worker.communicate(payload,timeout=.08)
                    if worker.returncode or len(data)>2880044:
                        raise ValueError(UNAVAILABLE)
                    return data
                except subprocess.TimeoutExpired:
                    payload=None
        finally:
            if worker.poll() is None:
                worker.kill()
                worker.communicate()


if __name__=="__main__":
    _main()
