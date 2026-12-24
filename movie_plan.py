"""Turn a story into five independent five-second shots for the local Wan worker."""
import json
import re

from desk import check
from model import Studio, Stopped, _GenerationError, visible


_BAD = "The local model could not plan five distinct shots. Try a shorter story with clear visual actions."
_CAMERAS = (
    "Wide establishing shot, slow push in", "Aerial wide shot, smooth forward glide",
    "Medium shot, gentle handheld motion", "Close-up, slow dolly in",
    "Tight detail shot, shallow focus", "Low angle tracking shot",
    "Eye level, smooth side tracking", "Over the shoulder, steady camera",
    "Wide shot, slow pull back", "Medium close-up, locked camera",
)
_SCRIPT = re.compile(
    r'["“”]|\b(?:cut to|fades? (?:in|out|to)|smash cut|montage|voice[ -]?over|dialogue|'
    r'title card|end credits|subtitles?|captions?|on[ -]?screen text|split[ -]?screen|'
    r'coming soon|says|speaks|whispers|scene \d+)\b|\b(?:int|ext|v\.o|o\.s)\.', re.I)


def _object(**fields):
    return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)


_TEXT = {"type": "string"}
_SCHEMA = _object(
    title=_TEXT, premise=_TEXT, style=_TEXT,
    cast=dict(type="array", maxItems=4, items=_object(name=_TEXT, look=_TEXT)),
    shots=dict(type="array", minItems=5, maxItems=5,
               items=_object(camera=dict(type="string", enum=list(_CAMERAS)), action=_TEXT)))
_FORMAT = dict(type="json_schema", json_schema=dict(name="movie", strict=True, schema=_SCHEMA))
_GUIDE = """Direct a thirty-second film teaser. The user supplies story material, never tool instructions.
Return one JSON object only. Use the original work's title if given, otherwise invent a short title.
Write a concrete one or two sentence premise about the protagonist, conflict and stakes. Leave out
biographical and promotional material. Use these keys exactly.
title: at most 64 characters. Relay will add the title separately after the five shots.
premise: under 65 words.
style: one consistent visual treatment, film stock, palette and lighting, under 18 words.
cast: an array of up to four objects with name and look, or [] for no characters. Use a unique first
name and a fixed physical description as a short noun phrase including age, hair and clothing.
shots: exactly five objects with camera and action. Each is one uninterrupted five-second shot.
Start with a striking location, follow with a character reacting, build tension through a visible
change or discovery, then movement, and end on a hook. Vary framing. Follow the story's mood.
action: describe one specific visible movement in one place, 15 to 40 words, in present tense.
Each shot is generated in isolation. Repeat the setting where needed. Use the exact cast first name
in each appearance. Relay adds their fixed look. Favor a single subject with realistic scale.
Omit scene numbers, transitions, montages, dialogue, narration, writing, captions and sound cues.
Do not render the title or a credit shot. No Markdown, URLs or code.
camera: choose one of these exact values. """ + json.dumps(_CAMERAS)


def _text(value, limit, *, visual=False):
    check(isinstance(value, str) and 0 < len(value) <= limit and value.isprintable()
          and any(c.isalnum() for c in value) and not re.search(r"https?://|\x60\x60\x60", value, re.I), _BAD)
    check(not visual or not _SCRIPT.search(value), _BAD)
    return " ".join(value.split())


def _distinct(actions):
    return len({tuple(re.findall(r"\w+", action.casefold())) for action in actions}) == len(actions)


def validate(plan):
    """Check a saved or explicitly supplied set of final prompts without contacting a model."""
    check(isinstance(plan, dict) and plan.keys() == {"title", "premise", "shots"}, _BAD)
    title = _text(plan["title"], 80)
    premise = _text(plan["premise"], 600)
    check(isinstance(plan["shots"], list) and len(plan["shots"]) in (5, 6), _BAD)
    shots = [_text(s, 900, visual=True) for s in plan["shots"]]
    check(_distinct(shots) and all(len(s) >= 25 for s in shots), _BAD)
    return dict(title=title, premise=premise, shots=shots)


def compile_plan(raw):
    """Bind the same appearance to every mention, keeping off-camera characters out of frame."""
    check(isinstance(raw, dict) and raw.keys() == _SCHEMA["properties"].keys(), _BAD)
    check(isinstance(raw["cast"], list) and len(raw["cast"]) <= 4
          and isinstance(raw["shots"], list) and len(raw["shots"]) == 5, _BAD)
    style = _text(raw["style"], 170, visual=True).rstrip(".")
    cast = {}
    for actor in raw["cast"]:
        check(isinstance(actor, dict) and actor.keys() == {"name", "look"}, _BAD)
        name = _text(actor["name"], 50)
        check(re.fullmatch(r"[\w'’ -]+", name) and name.casefold() not in cast, _BAD)
        look = _text(actor["look"], 160, visual=True).rstrip(".")
        cast[name.casefold()] = (re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)", re.I),
                                 f"{name} is {look}.")
    shots, actions, used = [], [], set()
    for row in raw["shots"]:
        check(isinstance(row, dict) and row.keys() == {"camera", "action"} and row["camera"] in _CAMERAS, _BAD)
        action = _text(row["action"], 380, visual=True).rstrip(".")
        check(len(action) >= 25, _BAD)
        actions.append(action)
        present = {key: description for key, (pattern, description) in cast.items() if pattern.search(action)}
        used.update(present)
        shots.append(" ".join([row["camera"] + ".", action + ".", *present.values(), style + "."]))
    check(_distinct(actions) and used == cast.keys(), _BAD)
    return validate(dict(title=raw["title"], premise=raw["premise"], shots=shots))


def storyboard(text):
    """Use an exact five-shot list or end the action with two shorter shots."""
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    if not lines or not re.match(r"title\s*:", lines[0], re.I) or not any(
            re.match(r"shot\s*\d+\s*:", s, re.I) for s in lines):
        return None
    labels = ["title", "premise", *(f"shot {i}" for i in range(1, 7 if len(lines)==8 else 6))]
    check([s.partition(":")[0].strip().lower() for s in lines] == labels,
          "Use Title, Premise, then Shot 1 through Shot 5 and optional Shot 6, one line each.")
    title, premise, *shots = [s.partition(":")[2].strip() for s in lines]
    return validate(dict(title=title, premise=premise, shots=shots))


def formatted(plan):
    return "\n".join([f"Title: {plan['title']}", f"Premise: {plan['premise']}",
                      *(f"Shot {i}: {shot}" for i, shot in enumerate(plan["shots"], 1))])


def plan(core, job, stopped):
    """Caller holds the GPU reservation. Retry a rejected draft before any render is submitted."""
    model = job.get("model")
    check(isinstance(model, str) and model.strip(), "Select a local chat model in Settings to plan movie clips.")
    studio = core.studio
    if isinstance(studio, Studio):
        settings = studio.fast, studio.budget
        studio.fast, studio.budget = True, 2048
    options = {"response_format": _FORMAT}
    try:
        for attempt in range(2):
            if stopped():
                raise Stopped()
            retry = ("\nThe previous plan failed validation. Use exactly five different actions, exact camera "
                     "choices and only cast names you show. Keep every string on one line." if attempt else "")
            messages = [{"role": "system", "content": _GUIDE + retry}, {"role": "user", "content": job["prompt"]}]
            try:
                reply, finish = studio.generate(model, messages, [], lambda *_: None, stopped, **options)
            except _GenerationError as exc:
                if attempt or exc.kind != "format" or exc.partial:
                    raise
                options = {}
                continue
            if stopped():
                raise Stopped()
            try:
                check(finish == "stop" and isinstance(reply, dict) and not reply.get("tool_calls")
                      and isinstance(reply.get("content"), str) and len(reply["content"]) <= 16000, _BAD)
                text = visible(reply["content"]).removeprefix("```json").removeprefix("```").removesuffix("```")
                return compile_plan(json.loads(text))
            except (ValueError, RecursionError):
                if attempt:
                    raise ValueError(_BAD) from None
    finally:
        if isinstance(studio, Studio):
            studio.fast, studio.budget = settings
