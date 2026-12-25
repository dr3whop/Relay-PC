"""Optional, local Kokoro worker. One plain-text turn per child, no audio files."""
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import urlsplit
import wave


# Stable menu order. These are sherpa-onnx's Kokoro v1.0 speaker IDs.
SPEAKERS = {"heart":3, "michael":16, "bella":2, "adam":11,
            "nicole":6, "sarah":9, "fenrir":14, "puck":18, "emma":21, "george":26}
BRITISH = frozenset({"emma","george"})
EXTRA_WORDS = Path(__file__).with_name("voice_en.txt")
MODEL = "kokoro-int8-multi-lang-v1_0"
UNAVAILABLE = "The local natural voice is unavailable. Try a Windows voice in Settings."

_SMALL = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "zero ten twenty thirty forty fifty sixty seventy eighty ninety".split()
_SCALES = ("", "thousand", "million", "billion", "trillion")
_NUMBER = re.compile(r"(?P<currency>\$)?(?P<whole>[0-9]{1,3}(?:,[0-9]{3})+(?![0-9])|[0-9]+)"
                     r"(?:\.(?P<fraction>[0-9]+))?(?P<percent>%)?")
_OPERATORS = {"×":"times", "x":"times", "X":"times", "*":"times", "÷":"divided by",
              "/":"divided by", "=":"equals", "+":"plus", "-":"minus", "−":"minus"}

_CODE_BLOCK = re.compile(r"(?ms)^ {0,3}(`{3,}|~{3,})[^\n]*\n.*?(?:^ {0,3}\1[ `~\t]*$|\Z)")
_LINK_DESTINATION = r"(?:[^\s<>()\[\]]|\([^\s()]*\))+"
_URL = re.compile(r'(?i)(<)?\b(?:https?://|www\.)(?:[^\s<>()\[\]`"“”]|\([^\s()]*\))+(?(1)>)')
_HEADING = re.compile(r"(?m)^ {0,3}#{1,6}[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
_CITATION = re.compile(
    r"\[\s*(?:\^[-\w]+|(?:\d+\s*[,;–—-]\s*)*\d+|(?:source|ref(?:erence)?|citation)\s+\d+"
    r"|citation needed)\s*\]"
    r"|【[^】\n]+】|\ue200cite[^\ue201\n]*\ue201", re.IGNORECASE)


def _spoken_url(match):
    url = match[0]
    if match[1]:
        url, punctuation = url[1:-1], ""
    else:
        address = url.rstrip(".,;:!?*'’")
        url, punctuation = address, url[len(address):].replace("*", "")
    try:
        host = urlsplit(url if "://" in url else "//" + url).hostname
    except ValueError:
        host = None
    domain = (host or "").rstrip(".").removeprefix("www.")
    return (domain or "link") + punctuation


def prepare_text_for_speech(text):
    """Keep prose, link labels and bare link domains for the voice worker."""
    text = _CODE_BLOCK.sub("\n", text.replace("\r\n", "\n"))
    text = re.sub(r"(?m)^ {0,3}\[(?:\^)?[^\]\n]+\]:[^\n]*$", "", text)
    text = re.sub(r"\[([^\[\]\n]+)\]\(<?" + _LINK_DESTINATION + r'>?(?:\s+"[^"\n]*")?\)',
                  r"\1", text)
    text = _CITATION.sub("", text)
    text = re.sub(r"\[([^\[\]\n]+)\]\[[^\[\]\n]*\]", r"\1", text)
    text = _URL.sub(_spoken_url, text)
    text = re.sub(r"\(\s*\)|\[\s*\]", " ", text)
    text = _HEADING.sub(r"\1", text)
    text = re.sub(r"(?m)^ {0,3}(?:>|[-+*]|\d+[.)])[ \t]+", "", text)
    text = re.sub(r"(?<=\d)\s*(\*)\s*(?=\$?\d)|\*|`+", r"\1", text)
    text = re.sub(r"(?<!\w)(_+)(\S(?:[^\n]*?\S)?)\1(?!\w)", r"\2", text)
    return re.sub(r" +([.,;:!?])", r"\1", " ".join(text.split()))


def _digits(text):
    return " ".join(_SMALL[int(d)] for d in text)


def _integer(text):
    if len(text)>3*len(_SCALES) or (len(text)>1 and text.startswith("0")):
        return _digits(text)
    n=int(text)
    if n<20:
        return _SMALL[n]
    groups=[]
    for scale in _SCALES:
        n,group=divmod(n,1000)
        if not group:
            continue
        hundreds,rest=divmod(group,100)
        words=[_SMALL[hundreds],"hundred"] if hundreds else []
        if rest>=20:
            words.append(_TENS[rest//10])
            rest%=10
        if rest:
            words.append(_SMALL[rest])
        if scale:
            words.append(scale)
        groups.append(" ".join(words))
    return " ".join(reversed(groups))


def _quantity(match):
    currency,whole,fraction,percent=match.groups()
    whole=whole.replace(",","")
    words=_integer(whole)
    if currency and (not fraction or len(fraction)==2):
        words+=" dollar" if whole=="1" else " dollars"
        if fraction and int(fraction):
            words+=" and "+_integer(str(int(fraction)))+(" cent" if fraction=="01" else " cents")
    else:
        if fraction:
            words+=" point "+_digits(fraction)
        if currency:
            words+=" dollars"
    if percent:
        words+=" percent"
    return " "+words+" "


def spoken_numbers(text):
    """The English dictionaries expect straight apostrophes and words instead of digits."""
    text=text.replace("’","'")
    if not re.search("[0-9]",text):
        return text
    text=re.sub(r"(?<=[0-9])\s*([×xX*÷/=+−])\s*(?=\$?[0-9])",
                lambda m:" "+_OPERATORS[m[1]]+" ",text)
    text=re.sub(r"(?<=[0-9])\s+[-−]\s+(?=\$?[0-9])"," minus ",text)
    text=re.sub(r"(?<![\w.])[-−](?=\$?[0-9])","negative ",text)
    text=re.sub(r"(?<![\w.])\.(?=[0-9])","0.",text)
    text=" ".join(_NUMBER.sub(_quantity,text).split())
    return re.sub(r" +([.,;:!?)])",r"\1",text)


def folder():
    return Path(os.environ.get("LOCALAPPDATA",""))/"RelayDevelopment"/"Voices"/"kokoro-1"


def british_available():
    try:
        return (folder()/MODEL/"lexicon-gb-en.txt").is_file()
    except OSError:
        return False


def available():
    try:
        root=folder()
        return (os.name=="nt" and sys.version_info[:2]==(3,12) and root.is_absolute()
                and os.getenv("RELAY_OFFLINE")!="1"
                and (root/"version").read_bytes()==b"kokoro-1.0-sherpa-2.0.4"
                and (root/"runtime"/"sherpa_onnx"/"__init__.py").is_file()
                and EXTRA_WORDS.is_file() and (root/MODEL/"lexicon-us-en.txt").is_file()
                and (root/MODEL/"model.int8.onnx").stat().st_size==114202993
                and (root/MODEL/"voices.bin").stat().st_size==28200960)
    except OSError:
        return False


def _load(root,voice="heart"):
    # Only the dedicated worker imports the optional binaries. Keep them out
    # of the web server, the GPU queue and the disconnected application.
    sys.path.insert(0,str(root/"runtime"))
    import sherpa_onnx as engine
    if engine.__version__!="2.0.4":
        raise ValueError(UNAVAILABLE)
    files=root/MODEL
    # The last matching entry wins. Prefer the speaker's own accent and
    # retain the US vocabulary when a British spelling is missing.
    # The lexicon list uses commas as separators, including in folder names.
    extra=EXTRA_WORDS.name if EXTRA_WORDS.parent==Path.cwd() else EXTRA_WORDS
    lexicons=[extra,files/"lexicon-us-en.txt"]
    if voice in BRITISH:
        lexicons.append(files/"lexicon-gb-en.txt")
    model=engine.OfflineTtsKokoroModelConfig(
        model=str(files/"model.int8.onnx"),voices=str(files/"voices.bin"),tokens=str(files/"tokens.txt"),
        lexicon=",".join(map(str,lexicons)))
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
            or not 0<len(text)<=720):
        raise ValueError(UNAVAILABLE)
    text=prepare_text_for_speech(text)
    if not any(c.isalnum() for c in text) or not text.isprintable() or "<" in text or ">" in text:
        raise ValueError(UNAVAILABLE)
    text=spoken_numbers(text)
    if len(text)>1440:
        raise ValueError(UNAVAILABLE)
    reader=_load(folder(),voice)
    # Group short clauses so the voice can carry a question through a comma.
    # Keep more of the model's pauses without stretching the words themselves.
    from sherpa_onnx import GenerationConfig
    config=GenerationConfig()
    config.sid=SPEAKERS[voice]
    config.speed=float(speed)
    config.silence_scale=.45
    config.extra={"min_words_in_sentence":"12","max_words_in_sentence":"32"}
    audio=reader.generate(text,config=config)
    if audio.sample_rate!=24000:
        raise ValueError(UNAVAILABLE)
    sys.stdout.buffer.write(_convert(audio.samples))


def run(text,voice,speed,cancelled):
    if not available() or voice not in SPEAKERS:
        raise ValueError(UNAVAILABLE)
    payload=json.dumps(dict(text=text,voice=voice,speed=speed),ensure_ascii=False).encode("utf8")
    deadline=time.monotonic()+15
    args=[sys.executable,"-I","-B","-X","utf8",str(Path(__file__).resolve())]
    with subprocess.Popen(args,cwd=EXTRA_WORDS.parent,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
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
