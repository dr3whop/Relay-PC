"""Split explicit Desktop instructions and verify window switches."""
import re

from checked_planning import execute_verified


def verify_focus(handle, foreground, guard, retry, failure):
    """Wait for the expected focus without repeating a window activation."""
    execute_verified(foreground, lambda current: current == handle, guard, retry, failure)


_ACTION = re.compile(
    r"(?:please\s+)?(open(?:ing)?|launch|start|switch\s+(?:back\s+)?to|bring up|focus|"
    r"go(?:ing)? to|navigate to|visit|look(?:ing)? up|search(?:ing)?|find|"
    r"(?:double[- ])?click|press|type|enter|select|choose|scroll|copy|paste|"
    r"create|write|save|close|minimize|maximize|restore|read|check|verify|"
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
