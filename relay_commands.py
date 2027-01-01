"""Recognize a single direct request about Relay. No model, settings writes or actions."""
import re
from hashlib import sha256
from time import perf_counter
from html import escape, unescape
from pathlib import Path
from typing import NamedTuple


_LEAD = re.compile(
    r"^(?:(?:hey |ok |okay )?relay )?(?:please |go ahead and |from now on |(?:can|could|would|will) (?:you|we) "
    r"|(?:i'd like|i would like|i want|i need) (?:you )?to )*")
_OVERVIEW = re.compile(
    r"(?:do you know )?what (?:else )?can (?:you|relay|the orchestrator) (?:do(?: for me)?|help me with)"
    r"|what (?:are your (?:capabilities|tools|skills)|are you capable of|can i ask you to do)"
    r"|(?:what|which) (?:tools(?: and capabilities)?|capabilities|skills|features) (?:do you have|can you use|are available)"
    r"|what (?:kinds? of )?tasks can you (?:do|handle|perform)"
    r"|do you know your (?:own )?capabilities")
_ABILITY = re.compile(
    r"(?:can (?:you|relay|the orchestrator)|could you|are you able to|do you know how to"
    r"|do you have(?: access to| the ability to)?) (.+)")
_IN_BROWSER = r"(?: (?:in|on|using) (?:(?:my|the|a) )?(?:(?:web )?browser|firefox|chrome|edge|brave))?"
_SITE = r"(?:(?:https?://)?(?:[a-z0-9-]+\.)+[a-z]{2,63}/?|(?:the |that |this )?(?:website|site|web page|url|address))"
_MISSED_SITE = re.compile(rf"you (?:never|didn't|did not) (?:open(?:ed)?|visit(?:ed)?|go to|went to) {_SITE}{_IN_BROWSER}")
_MISSED_ENTER = re.compile(
    rf"you (?:typed|entered) {_SITE}{_IN_BROWSER} (?:but |and )?(?:you )?(?:didn't|did not|never) "
    r"(?:press|push|hit) enter")
_MEDIA = r"(?:an? )?(?:images?|pictures?|photos?|videos?|animations?|logos?)"
_WRITE = (r"(?:create|write|make|draft|generate) (?:an? )?(?:(?:word|excel|powerpoint) )?"
          r"(?:documents?|docs?|papers?|essays?|spreadsheets?|workbooks?|slides?|slide decks?|presentations?|powerpoints?)")
_CAPABILITIES = {
    "google": r"(?:use |search (?:on )?)?google(?: search|(?: for)? (?:something|things))?",
    "website": rf"(?:open|visit|go to) (?:a )?(?:websites?|sites?|web pages?){_IN_BROWSER}",
    "web": r"(?:(?:use|access|search|browse|surf) )?(?:the )?(?:web|internet)(?: access)?"
           r"|(?:search|browse|look things up) online|(?:do |perform )?(?:deep |online |web )?research"
           r"|(?:search|use) wikipedia|read (?:web pages|websites|links)",
    "desktop": r"(?:(?:see|read|view|access|control|use|operate) )?(?:(?:my|the|this) )?"
               r"(?:screen|computer|pc|desktop)(?: access)?|(?:open|launch|switch between) (?:apps|applications|programs)"
               r"|click (?:on )?buttons(?: on (?:my|the) screen)?",
    "media": rf"(?:make|generate|create|render|animate|draw) {_MEDIA}(?: (?:and|or) {_MEDIA})?",
    "documents": _WRITE,
    "files": r"(?:(?:read|access|open|analy[sz]e|work with|summari[sz]e) )?(?:(?:my|attached) )?(?:files|pdfs)",
    "handoff": r"(?:use|ask|switch to|choose between) (?:a |the |your )?(?:strongest|stronger|best|larger|bigger|"
               r"reasoning|advanced|other|different|multiple) (?:local )?models?"
               r"|(?:delegate|hand off|pass|hand|route) (?:a )?(?:complex )?(?:work|tasks?|questions?|research)(?: off)?"
               r"(?: to (?:(?:another|other|different|a reasoning) (?:local |ai )?models?|writing))?"
               rf"|(?:do (?:some )?)?(?:deep )?research(?: a topic)? and (?:then )?{_WRITE}",
}


def _words(text):
    if type(text) is not str or not 0 < len(text) <= 512:
        return ""
    return " ".join(text.casefold().replace("’","'").replace(","," ").split()).strip(" .?!")


def _capability(words):
    # Match the whole question before stripping "can you". A concrete subject belongs to the task router.
    words = re.sub(r"^(?:(?:ok|okay|yeah|well|so|um|uh) ){0,4}(?:hey )?(?:relay )?(?:please )?", "", words)
    words = words.removesuffix(" please").removesuffix(" for me")
    if _OVERVIEW.fullmatch(words):
        return "overview"
    # A report of missed input is feedback, never a command to submit the focused field.
    if _MISSED_SITE.fullmatch(words):
        return "website"
    if _MISSED_ENTER.fullmatch(words):
        return "browser_enter"
    match = _ABILITY.fullmatch(words)
    if match:
        target = match[1].removeprefix("please ")
        return next((key for key, pattern in _CAPABILITIES.items() if re.fullmatch(pattern, target)), None)
    return None


def capability(text):
    """Identify a capability question or browser feedback without consulting models or permissions."""
    return _capability(_words(text))


def help_overview_request(prompt):
    """Reuse the existing explicit Help and capability-overview intents."""
    return prompt.strip(" .?!").casefold() == "help" or capability(prompt) == "overview"


class HelpSection(NamedTuple):
    source: str
    heading: str
    text: str


# Use the shipped user guides, including setup procedures and scope limits.
# Engineering plans and test reports are not sources for current capabilities.
WINDOWS_TRAY_SECTION = "Use the Windows command bar"
LOCAL_API_HELP_SECTION = "Connect through the local Chat API"
MCP_HELP_SECTION = "Connect local apps with MCP"
CAPABILITY_REFERENCE = "Personal Auto capability reference"
CAPABILITY_GUIDE = "README.md"
CAPABILITY_REFERENCE_SECTIONS = frozenset({
    CAPABILITY_REFERENCE, "Asking about Relay", "Printing, hardware and workspace",
    "Files, analysis and diagnostics", "Chat, research and media", "Relay self-diagnostics",
    "Episodic project recall", "Mesh satellites", "Modular feature packs",
})

_HELP_GUIDES = {
    "START_HERE.html": None,
    CAPABILITY_GUIDE: None,
    "FIRST_SESSION.html": None,
    "docs/GITHUB_READER.md": ("Configure a separate online session", "Expiry and recovery"),
    "docs/APPS.md": ("Available in Settings → Connections", "Code with Relay", MCP_HELP_SECTION, LOCAL_API_HELP_SECTION, "Integration Studio"),
    "docs/WORKSPACE.md": ("Keep projects separate", "Review a draft locally", "Canvas and reusable artifacts", "Search a project library",
                          "Media gallery files", "Voice and selected media", "Project profiles and schedules"),
    "docs/LEARNING.md": ("Improve Relay's source", "Recover a source update", "What Relay learns today"),
    "docs/BUILD.md": ("Personal Knowledge Vault", "Local Creative Studio", "Teach Relay"),
    "docs/LIVE_DESKTOP.md": ("Start normally", "Talk during one Desktop task", "Taking control", "Try the preview",
                             WINDOWS_TRAY_SECTION),
    "docs/OFFLINE.md": ("Prepare a private kit", "Check and start", "Runtime limits"),
}
_HELP_WORDS = re.compile(r"[a-z0-9]+")
_HELP_STOP = frozenset("a about an app are assistant be between can connect connecting could describe do does "
                       "explain for from get here how i in is it me my of on or pc possible relay should show "
                       "tell that the this to up use was we what when where which who will with work would you your".split())
_HELP_ALIASES = {
    "phone": "phone iphone ios mobile smartphone safari pairing",
    "subaction": "subaction domain grouped print media diagnostics",
    "overage": "filament print log planned used grams retained totals",
    "hardware": "hardware tier compact balanced enthusiast workstation gpu vram ram",
    "storyboard": "storyboard animatic movie draft preview shot",
    "calibrate": "calibrate calibration verify model loaded",
    "shadow": "shadow replay p95 drift regression",
    "palette": "palette find action shortcut ctrl",
    "pair": "pair pairing paired",
    "satellite": "satellite satellites tailnet offload nodes",
    "setup": "setup install installing start started configure configuring run",
    "github": "github",
    "desktop": "desktop screen keyboard mouse click clicks",
    "handoff": "handoff handoffs hand delegate delegation delegating transfer transferring specialist specialists",
    "media": "media comfyui image images video videos music render",
    "mesh": "mesh geometry triangles watertight manifold stl 3mf silhouette extrusion thickness preflight",
    "watchdog": "watchdog monitor monitoring alerts reflex reflexes watches notifications",
    "macro": "macro macros preset presets layout layouts",
    "gallery": "gallery galleries artifacts exports",
    "tool-results": "followup followups suggestion suggestions ghost raw json results screenshot screenshots",
    "clipboard": "clipboard copied snippet snippets",
    "memory": "memory learning learn improve improvement improvements remember mistakes corrections feedback episodic recall receipts",
    "schedule": "schedule schedules scheduled scheduling reminder reminders timed recurring",
    "capabilities": "capability capabilities features tools skills",
}
_HELP_TERMS = {alias: topic for topic, aliases in _HELP_ALIASES.items() for alias in aliases.split()}
_HTML_HELP_HEADING = re.compile(r"<h([1-3])\b[^>]*>(.*?)</h\1>", re.I | re.S)
_MD_HELP_HEADING = re.compile(r"^#{1,3}[ \t]+(.+)$", re.M)


def _help_terms(text):
    text = re.sub(r"\bset up\b", "setup", text.casefold())
    return set(_HELP_WORDS.findall(text)) - _HELP_STOP


def _help_html(text):
    text = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", text, flags=re.I | re.S)
    text = re.sub(r"<ol\b[^>]*>(.*?)</ol>", lambda match: "\n" + "\n".join(
        f"{number}. {item}" for number, item in enumerate(re.findall(r"<li\b[^>]*>(.*?)</li>", match[1], re.S), 1)
    ) + "\n", text, flags=re.I | re.S)
    text = re.sub(r"<li\b[^>]*>", "\n- ", text, flags=re.I)
    text = re.sub(r"</(?:p|li|label|section|div)>|<br\s*/?>", "\n", text, flags=re.I)
    text = unescape(re.sub(r"<[^>]*>", "", text))
    return "\n\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())


def _guide_sections(root, filename, allowed):
    try:
        with (root / filename).open(encoding="utf-8") as guide:
            text = guide.read(128_001)
    except (OSError, UnicodeError):
        return
    if len(text) > 128_000:
        return
    html = filename.endswith(".html")
    pattern = _HTML_HELP_HEADING if html else _MD_HELP_HEADING
    headings = list(pattern.finditer(text))
    for index, match in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        heading = re.sub(r"^\d+\s+", "", _help_html(match[2])) if html else match[1].strip()
        if allowed is not None and heading not in allowed:
            continue
        section = text[match.end():end]
        if html:
            section = _help_html(section)
        else:
            section = re.sub(r"\[([^\]\n]+)\]\([^)\n]+\)", r"\1", section).strip()
        if not section:
            continue
        # Keep the opening instructions and avoid cutting a sentence mid-line.
        if len(section) > 3500:
            excerpt = section[:3500]
            section = (excerpt.rsplit("\n", 1)[0] if "\n" in excerpt else excerpt.rsplit(" ", 1)[0]).rstrip()
        yield HelpSection(filename, heading, section)


OVERVIEW_HEADINGS = {
    "personal": "Personal capability overview",
    "paired": "Paired capability overview",
    "project": "Project capability overview",
    "offline": "Offline capability overview",
}


def _overview_section(scope, root):
    root = Path(__file__).resolve().parent if root is None else root
    return next(_guide_sections(root, CAPABILITY_GUIDE, (OVERVIEW_HEADINGS[scope],)), None)


def capability_overview(scope, *, root=None):
    """Return the bundled scope's overview and a fingerprint of the rendered source."""
    section = _overview_section(scope, root)
    if section is None:
        return ("The capability overview for this workspace is unavailable. Open the bundled "
                "`README.md` or `START_HERE.html` for local guidance."), ""
    revision = sha256(section.text.encode("utf-8")).hexdigest()[:12]
    return f"**What Relay can do**\n\n{section.text}\n\nSource: `{section.source}` · {section.heading} · {revision}", revision


def capability_guide_html(scope):
    """Render only the selected public overview from the bundled user guide."""
    if scope not in OVERVIEW_HEADINGS or (section := _overview_section(scope, None)) is None:
        return None
    heading = escape(section.heading)
    rows = [line.strip().removeprefix("- ").replace("**", "")
            for line in section.text.splitlines() if line.strip()]
    body = "".join(f"<li>{escape(line)}</li>" for line in rows)
    return (f'<!doctype html><html lang="en"><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{heading} · Relay guide</title><link rel="stylesheet" href="/style.css">'
            f'<main class="screen prose"><h1>{heading}</h1><ul>{body}</ul></main></html>')


def help_sections(prompt, *, root=None, timings=None):
    """Return up to three relevant source excerpts for a Relay help question."""
    root = Path(__file__).resolve().parent if root is None else root
    words = _help_terms(prompt)
    query = {_HELP_TERMS.get(word, word) for word in words}
    overview = capability(prompt) == "overview" or not query or query == {"capabilities"}
    started = perf_counter()
    sections = [section for filename, allowed in _HELP_GUIDES.items()
                for section in _guide_sections(root, filename, allowed)
                if section.heading not in OVERVIEW_HEADINGS.values()]
    retrieved = perf_counter()
    ranked = []
    for section in sections:
        filename = section.source
        heading_words = _help_terms(section.heading)
        heading = {_HELP_TERMS.get(word, word) for word in heading_words}
        body_words = _help_terms(section.text)
        body = {_HELP_TERMS.get(word, word) for word in body_words}
        if filename == "docs/GITHUB_READER.md":
            heading.add("github")
        score = (4 * len(query & heading) + 3 * len(words & heading_words)
                 + len(query & body) + len(words & body_words))
        if "phone" in query and "phone" in heading:
            score += 8
        if "schedule" in query and "schedule" in heading:
            score += 8
            if ("reminder" in words or {"one", "off"} <= words) and section.heading == "Documents and scheduled work":
                score += 12
        if overview and section.heading == "What Relay can do":
            score += 10
        if filename == CAPABILITY_GUIDE and section.heading in CAPABILITY_REFERENCE_SECTIONS:
            # Broad reference tables should follow specific setup and workflow instructions.
            score = 1 if score else 0
        if score:
            ranked.append((score, section))
    ranked.sort(key=lambda entry: entry[0], reverse=True)
    if timings is not None:
        timings.update(guide_read_ms=round((retrieved - started) * 1000, 2),
                       guide_rank_ms=round((perf_counter() - retrieved) * 1000, 2))
    return tuple(section for _, section in ranked[:3])


def one_time_schedule_help(prompt):
    """Answer explicit one-time scheduling guidance from the bundled quick start."""
    if (not re.search(r"\b(?:one[- ](?:off|time)|single)\s+(?:reminder|job|task)\b", prompt, re.I)
            or not re.search(r"\b(?:how|steps)\b", prompt, re.I)
            or not re.search(r"\b(?:set up|schedule|create|queue)\b", prompt, re.I)):
        return ""
    return (
        "Write the reminder in the composer. Select the calendar icon, choose the date and time, "
        "and send it. Check Tasks for the result.\n\n"
        "Keep the PC awake with Relay and LM Studio running. You can close the browser tab. "
        "Overdue jobs start when Relay reopens.\n\n"
        "Source: Documents and scheduled work in `START_HERE.html`."
    )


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
_SKILL = r"your (?:own )?(?:reasoning|program|programming|(?:source )?code)"
_IMPROVEMENT = re.compile(
    r"what have you (?:learned|learnt)(?: from your mistakes| so far)?"
    r"|(?:are you|how are you) learning(?: from your mistakes)?"
    r"|(?:how do you )?learn from your mistakes|(?:how do you )?self[- ]improve"
    r"|improve yourself|what can you do to improve(?: yourself)?"
    r"|how (?:have you improved|are you improving)(?: your reasoning)?"
    r"|how (?:can|could) you (?:reason better|get better at reasoning)"
    rf"|(?:how (?:can|could) you|give me a suggestion on how you can) improve(?: yourself| {_SKILL})?"
    rf"|what (?:can|could) you improve about (?:yourself|{_SKILL})"
    rf"|suggest an improvement(?: (?:to|for) (?:relay|{_SKILL}))?")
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
    "male": ("michael", "adam", "puck", "fenrir", "george", "mark", "david"),
    "female": ("heart", "bella", "sarah", "nicole", "emma", "zira"),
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
        candidates = ("sarah", "heart", "bella", "michael", "adam", "puck", "emma", "fenrir", "george", "nicole")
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
    words = _words(text)
    category = _capability(words)
    if category:
        return "capability", category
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
    if _IMPROVEMENT.fullmatch(words):
        return "improvement", None
    if _SELF.fullmatch(words):
        return "help", None
    return _voice(words, voices)
