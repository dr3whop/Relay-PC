"""Split explicit Desktop instructions and verify window switches."""
import json
import re

from checked_planning import execute_verified


def verify_focus(handle, foreground, guard, retry, failure):
    """Wait for the expected focus without repeating a window activation."""
    execute_verified(foreground, lambda current: current == handle, guard, retry, failure)


_ACTION = re.compile(
    r"(?:please\s+)?(open(?:ing)?|launch|start|switch\s+(?:back\s+)?to|bring up|focus|"
    r"go(?:ing)? to|navigate to|visit|look(?:ing)? up|search(?:ing)?|find|"
    r"(?:double[- ])?click|press|type|enter|select|choose|scroll|copy|paste|"
    r"create|write|fill|save|close|minimize|maximize|restore|read|check|verify|"
    r"compare|summarize|describe|report|tell me|show me|wait)(?=\s|[.!]|$)", re.I)
_QUALIFIED = re.compile(
    r"[?()]|\b(?:text|sentence|phrase|words|instructions)\s*:|"
    r"\b(?:if|when|unless|once|until|before|after|while|otherwise|instead|"
    r"except|without|only|or|maybe|perhaps|possibly|optionally|might|could|"
    r"should|whether|then again|depending|in case|do not|don['’]t|not|never|"
    r"example(?!\.)|the following)\b", re.I)
_NUMBER = re.compile(r"(?<!\S)(?:step[ \t]+)?(\d{1,3})[.):][ \t]+", re.I)
_JOIN = re.compile(r"(?:[,;\n]|\.(?=\s)|\b(?=and\b|then\b))\s*"
                   r"(?:and\s+)?(?:(?:then|next|finally),?\s+)?", re.I)
_BROWSER = re.compile(r"\b(?:firefox|chrome|edge|brave)\b", re.I)
_OPEN_BROWSER = re.compile(
    r"(?:please\s+)?(?:open|launch|start|switch\s+(?:back\s+)?to|bring up|focus)\s+"
    r"(?:(?:mozilla\s+)?firefox|(?:google\s+)?chrome|(?:microsoft\s+)?edge|brave)", re.I)
_ANY_GAME = re.compile(
    r"(?:please\s+)?(?:find|pick|choose|open|start|launch|play|show|suggest)"
    r"(?:\s+(?:me|us))?\s+(?:a|an|any|some|one)\s+"
    r"(?:(?:free|simple|quick|fun|online|browser|puzzle|casual)\s+)*(?:game|puzzle)"
    r"(?:\s+(?:for (?:me|us) )?to play)?[.!]?", re.I)
_ENGINE = re.compile(r"\b(?:google|bing|duckduckgo)\b", re.I)
_SEARCH_PART = re.compile(r"(?:go(?:ing)? to|navigate to|visit|look(?:ing)? up|"
                          r"search(?:ing)?|find|open (?:google|bing|duckduckgo))\b", re.I)
_QUERY = re.compile(r"\b(?:search(?:ing)?|look(?:ing)? up|find)\s+", re.I)
_AFTER_QUERY = re.compile(r"(?:switch back to|tell me|summarize|report|describe|read (?:the|out)|"
                          r"(?:click(?: on)?|open) (?:the |a )?"
                          r"(?:first|second|third|top) (?:search )?(?:result|link))\b", re.I)
_QUOTES = {'"':'"', "'":"'", '“':'”', '‘':'’', '`':'`'}
_USE = re.compile(r"(use)\s+(?=\S)", re.I)


def is_game_request(part):
    """The user delegated the choice of a browser game without naming a site or title."""
    return _ANY_GAME.fullmatch(part.strip()) is not None


def _mask(text):
    """Keep offsets intact, including for escaped quotes and multiline text."""
    masked = list(text)
    end = None
    for i, char in enumerate(text):
        if end:
            masked[i] = "_"
            apostrophe = (char in "'’" and text[i-1].isalnum() and text[i+1:i+2].isalnum())
            if char == end and text[i-1] != "\\" and not apostrophe:
                end = None
        elif char in _QUOTES and not (char == "'" and i and text[i-1].isalnum()):
            end = _QUOTES[char]
            masked[i] = "_"
    return "" if end else "".join(masked)


def split_commands(prompt: str) -> list[str]:
    """Only separate unmistakable imperatives. Leave ambiguous requests to the planner."""
    text = prompt.strip()
    masked = _mask(text)
    numbers = list(_NUMBER.finditer(masked))
    if numbers:
        if (len(numbers) < 2 or numbers[0].start() or
                any(int(m[1]) != i for i, m in enumerate(numbers, 1))):
            return [text]
        spans = [(m.end(), following.start() if following else len(text))
                 for m, following in zip(numbers, numbers[1:] + [None])]
        if any(not _ACTION.match(masked, a, b) or _QUALIFIED.search(masked, a, b) for a, b in spans):
            return [text]
        return [text[a:b].strip() for a, b in spans]
    action = _ACTION.match(masked)
    if not action or _QUALIFIED.search(masked):
        return [text]
    result = []
    start = 0
    for join in _JOIN.finditer(masked):
        following = _ACTION.match(masked, join.end())
        # "Play" and "pick" can be ordinary words. Only separate a complete
        # game request following a literal command to bring up a browser.
        if (not following and _OPEN_BROWSER.fullmatch(masked[start:join.start()].strip())
                and is_game_request(masked[join.end():])):
            return result + [text[start:join.start()].strip(), text[join.end():].strip()]
        # A completed app switch is separate evidence for its next visual task.
        # Never split a search, dictated text, or a standalone "use ..." request here.
        if (not following and re.search(r"\bthen,?\s+$", join[0], re.I)
                and re.fullmatch(r"open|launch|start|switch\s+(?:back\s+)?to|bring up|focus", action[1], re.I)
                and not _QUERY.search(masked, start, join.start())):
            following = _USE.match(masked, join.end())
        if not following:
            continue
        # Keep browser, engine and query together for Relay's verified search path.
        if (_SEARCH_PART.match(masked, join.end()) and _BROWSER.search(masked, start, join.start())
                and not _QUERY.search(masked, start, join.start()) and _ENGINE.search(masked, start)):
            continue
        if not masked[action.end():join.start()].strip() and action[1].lower() not in ("save", "close", "paste"):
            return [text]
        # An unquoted phrase like "search for free and open source" can be data.
        if join[0].strip().lower() == "and" and not masked[start:join.start()].rstrip().endswith("_"):
            if action[1].lower() in ("type", "write", "paste", "enter"):
                return [text]
            if _QUERY.search(masked, start, join.start()) and not _AFTER_QUERY.match(masked, join.end()):
                return [text]
        result.append(text[start:join.start()].strip())
        start = join.end()
        action = following
    return result + [text[start:].strip()]


MACRO_RECEIPT = "Verified every step of the desktop sequence"
_NAME = r"[A-Za-z0-9][A-Za-z0-9 _-]{0,47}"
_PARAMETER = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,31}")
_APP = re.compile(r"[\w][\w &()+-]{0,89}")
_HOST = re.compile(r"(?:https://)?(?:[a-z0-9-]+\.)+[a-z]{2,63}/?", re.I | re.ASCII)
_BROWSERS = ("firefox", "chrome", "edge", "brave")
_QUOTED = r'"(?:[^"\\]|\\.)*"'
_FILL = re.compile(rf"fill\s+({_QUOTED})\s+with\s+({_QUOTED})", re.I)


def _literal(value, limit):
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() and bool(value.strip())


def workspace_preset_name(name):
    name = name.strip()
    if not re.fullmatch(_NAME, name):
        raise ValueError("Use a preset name of 1–48 letters, numbers, spaces, underscores or hyphens.")
    return name


def exact_workspace_preset_command(prompt):
    """The explicit verified layout handoff includes its reviewed digest."""
    match = re.fullmatch(r"apply exact workspace preset (.+) \| ([a-f0-9]{64})",prompt.strip(),re.I)
    return (workspace_preset_name(match[1]),match[2].lower()) if match else None


def workspace_preset_command(prompt):
    """Recognize a standalone, literal workspace command."""
    match = re.fullmatch(r"(?:please\s+)?(save|apply|restore)\s+workspace\s+preset(?:\s+(.*))?",
                         prompt.strip(), re.I)
    if match:
        return match[1].lower(), workspace_preset_name(match[2] or "")
    return None


def macro_command(prompt):
    """Parse explicit management commands before sending desktop requests to a model."""
    if re.fullmatch(r"list (?:desktop )?macros[.!]?", prompt, re.I):
        return "list", "", {}
    match = re.fullmatch(rf"(save|run) (?:desktop )?macro ({_NAME}?)(?: with (\{{.*\}}))?",
                         prompt, re.I)
    if not match:
        if re.match(r"(?:save|run) (?:desktop )?macro(?:\s|$)", prompt, re.I):
            raise ValueError('Use save macro NAME or run macro NAME, optionally followed by with {"parameter":"value"}.')
        return None
    pairs = {}
    if match[3]:
        def unique(items):
            values = {}
            for key, value in items:
                if key in values or not _PARAMETER.fullmatch(key) or not _literal(value, 500):
                    raise ValueError("Use unique parameter names and nonempty text values.")
                values[key] = value
            return values

        try:
            pairs = json.loads(match[3], object_pairs_hook=unique)
        except json.JSONDecodeError:
            raise ValueError("Macro parameters must be a JSON object.") from None
    return match[1].lower(), match[2].strip(), pairs


def macro_steps(prompt):
    """Recognize explicit steps whose outcomes the Desktop operator can verify."""
    parts = split_commands(prompt)
    if not 2 <= len(parts) <= 8:
        return None
    steps = []
    for part in parts:
        app = re.fullmatch(r"(?:open|launch|start) (.+)", part, re.I)
        site = re.fullmatch(r"(?:navigate to|go to|visit) (\S+?)(?: in (firefox|chrome|edge|brave))?", part, re.I)
        fill = _FILL.fullmatch(part)
        if app and _APP.fullmatch(app[1]):
            steps.append(dict(kind="app", value=app[1]))
        elif site and _HOST.fullmatch(site[1]):
            steps.append(dict(kind="site", value=site[1], browser=(site[2] or "").lower()))
        elif fill and steps:
            try:
                field, value = map(json.loads, fill.groups())
            except json.JSONDecodeError:
                return None
            if not _literal(field, 96) or not _literal(value, 500):
                return None
            steps.append(dict(kind="fill", value=value, field=field))
        else:
            return None
    return steps


def macro_template(steps, parameters):
    """Replace complete operands with named placeholders; never store form values."""
    by_value = {value: name for name, value in parameters.items()}
    if len(by_value) != len(parameters):
        raise ValueError("Give each macro parameter a distinct original value.")
    used = set()
    result = []
    for step in steps:
        name = by_value.get(step["value"])
        if name:
            used.add(name)
            step = dict(step, value={"parameter": name})
        elif step["kind"] == "fill":
            raise ValueError("Supply a placeholder for each form value using its original text.")
        result.append(step)
    if used != parameters.keys():
        raise ValueError("Each placeholder must match an entire app name, website, or form value.")
    return result


def bind_macro(steps, parameters):
    """Validate every binding before sending any Windows input."""
    used = set()
    result = []
    for step in steps:
        value = step["value"]
        if isinstance(value, dict):
            name = value["parameter"]
            if name not in parameters:
                raise ValueError(f"Missing macro parameter: {name}.")
            used.add(name)
            value = parameters[name]
        kind = step["kind"]
        if ((kind == "app" and not _APP.fullmatch(value))
                or (kind == "site" and (not _HOST.fullmatch(value) or step["browser"] not in ("", *_BROWSERS)))
                or (kind == "fill" and not _literal(value, 500))):
            raise ValueError("A macro parameter has an invalid value for its step.")
        result.append(dict(step, value=value))
    if used != parameters.keys():
        raise ValueError("The macro doesn't use one or more supplied parameters.")
    return result


def run_macro_steps(steps, execute, guard, stage, log):
    """Advance only after the guarded operator has independently verified a step."""
    results = []
    for index, step in enumerate(steps, 1):
        guard()
        stage(f"Checking desktop sequence step {index} of {len(steps)}")
        try:
            result = execute(step)
            guard()
            if not result:
                raise ValueError("The result could not be verified.")
        except ValueError as exc:
            raise ValueError(f"Verified {len(results)} of {len(steps)} steps. Step {index} stopped. {exc}") from exc
        results.append(result)
        log(f"Verified desktop sequence step {index} of {len(steps)}")
    return "\n".join(results)
