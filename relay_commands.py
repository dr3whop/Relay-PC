"""Recognize a single direct request about Relay. No model, settings writes or actions."""
import re


_LEAD = re.compile(
    r"^(?:(?:hey |ok |okay )?relay )?(?:please |go ahead and |from now on |(?:can|could|would|will) (?:you|we) "
    r"|(?:i'd like|i would like|i want|i need) (?:you )?to )*")
_VOICE = r"(?:(?:your|the|relay's) (?:own )?)?(?:(?:speaking|assistant|default) )?voice"
_CHANGE = r"(?:change|switch|modify|alter|adjust|update|set|replace)"
_SPEED = r"(?:(?:your|the) )?(?:speaking (?:speed|rate)|speech (?:speed|rate)|voice speed|reading speed)"
_OPTIONS = re.compile(
    r"(?:list(?: off)?|show(?: me)?|give me|tell me|let me hear|preview|hear|can i hear|what are) "
    r"(?:(?:all|the|your|other|available|different) )*(?:voices|voice (?:options|choices|settings))"
    r"|(?:what|which) (?:other |different )?voices?(?: (?:options|choices))? "
    r"(?:are (?:there|available|you using)|do (?:you|i|we) have|can (?:you|i|we) (?:use|choose|choose from|pick|try|switch to))"
    r"|(?:what(?:'s| is)|tell me) your (?:current )?voice(?: name)?"
    r"|(?:can i|how (?:can|do) i) (?:change|choose|switch|pick) (?:a |another |different |a different )?" + _VOICE +
    r"|(?:do you have|are there) (?:any )?(?:other |different |more )?(?:voices|voice (?:options|choices))(?: available)?"
    r"|voice (?:options|choices|settings)")
_SELF = re.compile(
    r"(?:what(?: else)? can you|how can you) (?:change|modify|customize|improve) (?:about )?yourself"
    r"|what(?: else)? can (?:i|we) (?:change|modify|customize) about (?:you|relay)"
    r"|what (?:settings|preferences) can (?:you|i) (?:change|modify|customize)"
    r"|(?:change|modify|customize|adjust) (?:how you (?:talk|sound|speak)|the way you (?:talk|sound|speak))"
    r"|(?:change|modify|edit|update|alter|customize|improve|rewrite|fix|reprogram|adjust|upgrade) "
    r"(?:(?:(?:something|anything|things) about )?(?:yourself|relay)"
    r"|your (?:own )?(?:(?:source )?code|programming|settings|behavior|behaviour|personality|configuration|instructions|"
    r"(?:voice )?(?:volume|pitch|accent)|voice settings))"
    r"(?: (?:to|so|by|for|in order to) .+)?")
_SOUND = r"(?:(?:a|the) )?(?:(?:little|bit|much) )?"
_NATURAL = (r"(?:(?:more )?(?:natural(?:ly)?|human(?:[- ]like)?|realistic|lifelike)|"
            r"less (?:robotic|like a robot)|(?:more )?like a (?:real )?(?:human|person))")
_GENDER = {
    "male": ("michael", "adam", "mark", "david"),
    "female": ("heart", "bella", "zira"),
}
_SPEECH = r"(?:your voice|(?:your )?(?:spoken (?:replies|responses|answers)|voice (?:replies|responses|answers|output)|speech output))"
_MUTE = re.compile(
    r"just (?:give me|use|send|show me) text|(?:give me |use )?only text(?: replies)?|"
    r"mute(?: yourself| " + _SPEECH + r")?|(?:turn|switch) (?:off " + _SPEECH + "|" + _SPEECH + r" off)"
    r"|disable " + _SPEECH +
    r"|(?:use |switch to |give me |reply (?:with|in) |respond (?:with|in) )?(?:just text|text[- ]only)(?: replies| mode)?")
_UNMUTE = re.compile(
    r"unmute(?: yourself| " + _SPEECH + r")?|(?:turn|switch) (?:(?:back )?on " + _SPEECH + "|" + _SPEECH + r" (?:back )?on)"
    r"|enable " + _SPEECH + r"|(?:use|switch to) (?:spoken|voice) (?:replies|responses|answers)(?: again)?"
    r"|(?:reply|respond|answer|speak) (?:aloud|out loud)(?: again)?")
_REPLIES = r"(?:replies|responses|answers)"
_STYLE = re.compile(
    r"(?:(?:make|keep) (?:your |the )?" + _REPLIES + r" (?:a bit )?|(?:be |reply |respond |answer )|"
    r"(?:give me |use |i'd like |i want |i prefer ))"
    r"(short(?:er)?|brief(?:er)?|(?:more )?concise(?:ly)?|(?:more )?briefly|less verbose|less detail(?:ed)?|"
    r"(?:more |in more )?detail(?:ed)?|longer|normal|default)(?: " + _REPLIES + r")?(?: from now on)?")


def _style(words):
    if re.fullmatch(r"(?:restore|reset) (?:your |the )?(?:reply|response|answer) (?:style|length)"
                    r"|(?:reply|respond|answer) normally(?: again)?", words):
        return "normal"
    style = _STYLE.fullmatch(words)
    if not style:
        return None
    # An unqualified "give me more detail" is a follow-up about the current task.
    if (re.match(r"^(?:give me|use|i )", words)
            and not re.search(_REPLIES + r"(?: from now on)?$", words)):
        return None
    if style[1] in ("normal", "default"):
        return "normal"
    if style[1] == "longer" or ("detail" in style[1] and not style[1].startswith("less")):
        return "detailed"
    return "short"


def _match_voice(choice, voices, *, named_only=False):
    """Prefer local neural voices, and only return an ID from the caller's catalog."""
    names = {}
    for voice in voices:
        for alias in (voice["name"], voice["id"]):
            normalized = alias.casefold().removeprefix("microsoft ")
            names[normalized] = voice["id"]
    if named_only:
        name = choice.removeprefix("microsoft ")
        return ("voice", names[name]) if name in names else None
    choice = re.sub(r"^(?:the|a|an|be|sound) ", "", choice)
    name = re.sub(r"^(?:(?:more|natural|realistic|microsoft) )+", "", choice)
    name = re.sub(r"(?:'s)? voice$|'s$", "", name)
    if name in names:
        return "voice", names[name]
    if re.fullmatch(_NATURAL, choice.removesuffix(" voice")):
        candidates = ("heart", "bella", "michael", "adam")
    elif name in ("male","masculine","man","man's"):
        candidates = _GENDER["male"]
    elif name in ("female","feminine","woman","woman's"):
        candidates = _GENDER["female"]
    else:
        return None
    return next((("voice", names[key]) for key in candidates if key in names), ("list", None))


def _speed(words):
    if re.fullmatch(rf"(?:reset|restore) {_SPEED}"
                    r"|(?:talk|read|speak) (?:normally|at (?:a |the )?normal speed)(?: again)?"
                    rf"|{_CHANGE} {_SPEED} to (?:normal|default)", words):
        return "normal"
    speed = re.fullmatch(
        rf"(?:(?:talk|speak|read(?: aloud)?)|make {_VOICE}(?: sound| talk| speak)?"
        rf"|{_CHANGE} {_SPEED} to|{_CHANGE} {_VOICE} to (?:speak|talk)) {_SOUND}"
        r"(slower|faster|more slowly|more quickly|quicker|slowly)", words)
    if speed:
        return "slower" if "slow" in speed[1] else "faster"
    speed = re.fullmatch(rf"(slow down|speed up|increase|decrease|reduce) (?:your voice|{_SPEED})", words)
    if speed:
        return "faster" if speed[1] in ("increase","speed up") else "slower"
    return None


def _voice(words, voices):
    if _OPTIONS.fullmatch(words):
        return "list", None
    if re.fullmatch(rf"(?:reset|restore) {_VOICE}(?: settings)?(?: to default)?"
                    r"|(?:undo|revert) (?:the |your |last )*voice change"
                    r"|(?:go back to|use|switch to) (?:your |the )?(?:original|default) voice"
                    rf"|{_CHANGE} {_VOICE} (?:back|to default|back to default)", words):
        return "reset", None
    if re.fullmatch(rf"{_CHANGE} {_VOICE}s?(?: again| for me)?"
                    r"|(?:have |try |use |select |choose |switch to |change to |give me |speak (?:in|with) |i(?:'d like| want) )?"
                    r"(?:(?:a|the) )?(?:different|new|next|another|other) voice", words):
        return "next", None
    natural = re.fullmatch(r"(?:speak|talk|sound|make (?:yourself|your voice)(?: sound)?|"
                           rf"{_CHANGE} {_VOICE} to sound) {_SOUND}({_NATURAL})", words)
    if natural:
        return _match_voice(natural[1],voices)
    selection = re.fullmatch(
        rf"(?:{_CHANGE} {_VOICE} (?:to|for)|make your voice(?: sound)?|use|select|try|switch to|change to|"
        r"speak (?:in|with)|talk (?:in|with)|give me|i want|i'd like|i would like) (.+)", words)
    if selection:
        target = selection[1]
        if target in ("another voice","a different voice","a new voice","something else","a different one"):
            return ("next", None) if "voice" in words else None
        if "voice" not in words:
            # "Switch to Bella" is specific. "Give me a male" could be any task.
            if words.startswith(("use ","select ","try ","switch to ","change to ")):
                return _match_voice(target, voices, named_only=True)
            return None
        match = _match_voice(target, voices)
        if match:
            return match
        if re.fullmatch(rf"{_CHANGE} {_VOICE} to [a-z]+(?: [a-z]+)?", words):
            return "list", None
    return None


def parse(text, voices):
    """Return (action, value) for a supported request, or None for the usual routing."""
    if type(text) is not str or not 0 < len(text) <= 512:
        return None
    words = " ".join(text.casefold().replace("’","'").replace(","," ").split()).strip(" .?!")
    words = _LEAD.sub("",words,count=1).removesuffix(" please")
    if words in ("don't talk back text only","don't speak just text","don't speak text only"):
        return "spoken",False
    if not words or re.search(r"""["“”]|(?:^| )'|'\s*$|\b(?:not|never|if|unless|when|instead|don't|wouldn't|can't)\b""",words):
        return None
    if _MUTE.fullmatch(words):
        return "spoken", False
    if _UNMUTE.fullmatch(words):
        return "spoken", True
    style = _style(words)
    if style:
        return "style", style
    speed = _speed(words)
    if speed:
        return "speed", speed
    if _SELF.fullmatch(words):
        return "help", None
    return _voice(words, voices)
