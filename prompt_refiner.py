"""Parse prompt intent without executing actions or inspecting the workspace.

The parser uses English request cues and keeps the original wording in each
task's goal. Context hints are caller-supplied defaults for a single task or
an explicit follow-up. Pass only context that is relevant and unambiguous.
"""

import re
from collections.abc import Mapping


_FILE_TYPES = (
    "py|pyw|js|jsx|ts|tsx|html|css|json|yaml|yml|toml|ini|cfg|xml|"
    "md|txt|rst|csv|tsv|pdf|docx?|xlsx?|pptx?|png|jpe?g|webp|gif|svg|"
    "mp[34]|wav|flac|ogg|mov|webm|mkv|zip|tar|gz|sql|sh|ps1|bat|cmd|"
    "java|kt|go|rs|cs|cpp|c|h|rb|php|exe|log"
)
_FILE_NAME = rf"[\w@.+~-]+\.(?:{_FILE_TYPES})(?![\w-]|\.[\w-])"
_FILE = (
    rf"(?<![\w./\\:@-])(?:"
    rf"(?P<quote>[\x60\"'])(?P<quoted>(?:[A-Z]:)?[^<>:\"'\x60\r\n]*?"
    rf"{_FILE_NAME})(?P=quote)|"
    rf"(?P<bare>(?:[A-Z]:)?(?:[\w.@+~-]*[\\/])*"
    rf"(?:{_FILE_NAME}|Dockerfile|Makefile|\.gitignore|\.env))(?![\w/\\-]|\.[\w-]))"
)
_REFERENCE = re.compile(rf"(?P<url>https?://[^\s<>\"'\x60]+)|{_FILE}", re.I)
_QUOTED = re.compile(r"""["\x60][^"\x60\r\n]*["\x60]|(?<!\w)'[^'\r\n]+'(?!\w)""")
_ACTION = (
    r"add|implement|fix|debug|refactor|patch|edit|update|test|run|write|build|create|"
    r"generate|make|design|render|draw|compose|produce|draft|research|find|compare|"
    r"verify|summarize|review|look up|search for|open|launch|visit|click|switch to|"
    r"scroll|type|paste|close|navigate(?: to)?|delete|remove|rename|move|copy|"
    r"organize|list|convert|save|export|explain"
)
_PREFIX = re.compile(
    r"^(?:(?:please|could you|can you|would you|i want you to|i need you to)\s+)+", re.I
)
_SPLIT = re.compile(
    rf"(?:[;.!?]\s+|\n\s*|\s*,?\s+(?:and\s+then|then|and)\s+)"
    rf"(?:[-*]\s+|\d+[.)]\s+)?(?=(?:please\s+)?(?:{_ACTION})\b)", re.I
)
_FORMAT = re.compile(
    r"\b(?:as|in|into|to|format\s*[:=])\s+(?:an?\s+)?"
    r"\.?(json|yaml|csv|tsv|markdown|md|plain text|text|bullet points|"
    r"table|pdf|docx|xlsx|pptx|png|jpe?g|webp|svg|gif|mp[34]|wav|webm|"
    r"unified diff|diff|patch)\b(?![\w/\\-]|\.[\w-])", re.I
)
_CONSTRAINT = re.compile(
    r"\b(?:without|avoid|do not|don't|never|only|at most|at least|no more than|"
    r"no fewer than|under|within|using|limited to|must|keep|include|exclude)\s+[^,;\n]+"
    r"|\b(?:with (?:citations|sources|references)|no (?:new )?(?:dependencies|network access))\b"
    r"|\b(?:\d+(?:\.\d+)?[- ](?:second|minute|word|page|slide)s?\b|"
    r"\d{2,5}\s*[x×]\s*\d{2,5}\b|offline\b|read-only\b)", re.I
)
_MEDIA = re.compile(
    r"\b(?:images?|photos?|pictures?|illustrations?|videos?|clips?|animations?|"
    r"posters?|logos?|music|songs?|audio|soundtracks?|sound effects?|podcasts?|"
    r"presentations?|slide decks?|slideshows?|decks?|spreadsheets?|workbooks?|"
    r"reports?|documents?|invoices?|charts?|diagrams?|emails?|memos?)\b", re.I
)
_CODE = re.compile(
    r"\b(?:python|javascript|typescript|rust|code|scripts?|functions?|classes?|"
    r"modules?|unit tests?|bugs?|repos?|repository|apis?|websites?|apps?|endpoints?|"
    r"sql queries|sql query|programs?|components?)\b", re.I
)
_CODE_FILES = {
    "py", "pyw", "js", "jsx", "ts", "tsx", "html", "css", "sql", "sh", "ps1",
    "bat", "cmd", "java", "kt", "go", "rs", "cs", "cpp", "c", "h", "rb", "php",
}
_CREATE = {"write", "build", "create", "generate", "make", "design", "render",
           "draw", "compose", "produce", "draft"}
_MEDIA_FORMATS = {
    "png", "jpeg", "jpg", "webp", "svg", "gif", "mp3", "mp4", "wav", "webm",
    "pdf", "docx", "xlsx", "pptx",
}
_CATEGORIES = {"coding", "media_creation", "research", "desktop_action", "file_ops",
               "general_chat"}
_FOLLOW_UP = re.compile(
    r"^(?:it|this|that|them|those|the (?:same|previous|selected|current)\b.*|"
    r"(?:this|that|these|those) (?:one|ones|file|files|document|image|report|app|"
    r"page|article|paper)|the (?:file|document|image|report|app|page|article|paper))$", re.I
)
_VAGUE_TARGET = re.compile(
    r"^(?:something|stuff|things?|anything|everything|whatever|some files|"
    r"(?:the |a )?(?:folder|directory|files?|bug|issue|problem)|"
    r"the (?:thing|stuff)|a (?:website|app))$", re.I
)
_GENERIC_MEDIA = re.compile(rf"^(?:(?:an?|the|new)\s+)*{_MEDIA.pattern}$", re.I)


def _unique(items):
    return list(dict.fromkeys(items))


def _references(value):
    files, urls = [], []
    for match in _REFERENCE.finditer(value):
        url = match["url"]
        if url:
            url = url.rstrip(".,;:!?]")
            while url.endswith(")") and url.count(")") > url.count("("):
                url = url[:-1]
            urls.append(url)
        else:
            files.append(match["quoted"] or match["bare"])
    return _unique(files), _unique(urls)


def _mask_literals(value):
    masked = _QUOTED.sub(lambda match: "_" * len(match[0]), value)
    for match in _REFERENCE.finditer(value):
        literal = (match["url"] or match[0]).rstrip(".,;:!?")
        end = match.start() + len(literal)
        masked = masked[:match.start()] + "_" * len(literal) + masked[end:]
    return masked


def _task_texts(value):
    # A URL or quoted title cannot start a new task.
    start = 0
    for split in _SPLIT.finditer(_mask_literals(value)):
        yield value[start:split.start()]
        start = split.end()
    yield value[start:]


def _category(action, subject, files, urls, output_format):
    if action in {"open", "launch", "visit", "click", "switch to", "scroll", "type",
                  "paste", "close", "navigate", "navigate to"}:
        return "desktop_action"
    if action in {"delete", "remove", "rename", "move", "copy", "organize", "list",
                  "convert", "save", "export"}:
        return "file_ops"
    if action in {"research", "compare", "verify", "summarize", "look up", "search for"} or (
        action == "find"
        and not (files or re.search(r"\b(?:files?|folders?|directories)\b", subject, re.I))
    ):
        return "research"
    if action == "find":
        return "file_ops"
    if action in {"fix", "debug", "refactor", "patch", "implement", "test", "run", "add"}:
        return "coding"
    if action in _CREATE | {"edit", "update", "review"}:
        extensions = {path.rsplit(".", 1)[-1].lower() for path in files}
        if extensions & _CODE_FILES or (
            _CODE.search(subject) and not _MEDIA.search(subject)
        ):
            return "coding"
        if _MEDIA.search(subject) or output_format in _MEDIA_FORMATS or (
            action != "review" and extensions & _MEDIA_FORMATS
        ):
            return "media_creation"
        if action in {"edit", "update", "review"} and files:
            return "file_ops"
        if action == "review" and urls:
            return "research"
    return "general_chat"


def _hint_text(hints, key):
    value = hints.get(key)
    return value.strip() if isinstance(value, str) and value.strip() else None


def _analyze_task(goal, hints, use_defaults):
    goal = re.sub(r"^(?:[-*]\s+|\d+[.)]\s+)", "", goal.strip())
    request = _PREFIX.sub("", goal)
    action_match = re.match(rf"^(?:{_ACTION})\b", request, re.I)
    action = action_match[0].lower() if action_match else ""
    body = request[action_match.end():].strip() if action_match else request
    files, urls = _references(goal)
    masked_body = _mask_literals(body)
    format_match = _FORMAT.search(masked_body)
    output_format = format_match[1].lower() if format_match else None
    if output_format == "md":
        output_format = "markdown"
    target_end = format_match.start() if format_match else len(body)
    constraint_matches = list(_CONSTRAINT.finditer(masked_body))
    constraints = [body[match.start():match.end()].strip(" .?!") for match in constraint_matches]
    # Leading sizes and durations can be part of the artifact phrase.
    for match in constraint_matches:
        if match.start() and not match[0][0].isdigit():
            target_end = min(target_end, match.start())
    subject = body[:target_end].strip().rstrip(" ,.!?;:")
    destination = None
    if action in {"move", "copy", "rename"}:
        separator = re.search(r"\s+(?:(?:in)?to|as)\s+", _mask_literals(subject), re.I)
        if separator:
            destination_text = subject[separator.end():].strip(" \x60\"'")
            subject = subject[:separator.start()]
            if not (_FOLLOW_UP.fullmatch(destination_text) or _VAGUE_TARGET.fullmatch(destination_text)):
                destination = destination_text or None
    target_files, target_urls = _references(subject)
    follow_up = bool(_FOLLOW_UP.fullmatch(subject))
    target = subject.strip("\x60\"'") or None
    if action not in _CREATE and (target_files or target_urls):
        target = (target_files or target_urls)[0]
    if follow_up or _VAGUE_TARGET.fullmatch(subject):
        target = None
    use_hints = use_defaults or follow_up
    if use_hints and not target:
        target = _hint_text(hints, "target")
        if target:
            hinted_files, hinted_urls = _references(target)
            files = _unique(files + hinted_files)
            urls = _unique(urls + hinted_urls)
    if use_hints:
        output_format = output_format or _hint_text(hints, "output_format")
        destination = destination or _hint_text(hints, "destination")
        defaults = hints.get("constraints")
        if not constraints and isinstance(defaults, (list, tuple)):
            constraints = _unique(item.strip() for item in defaults
                                  if isinstance(item, str) and item.strip())
    category = _category(action, target or subject, target_files or files, urls, output_format)
    hinted_category = _hint_text(hints, "category")
    if use_hints and category == "general_chat" and hinted_category in _CATEGORIES:
        category = hinted_category

    question = None
    if action in _CREATE and not target:
        question = "What should I create?"
    elif action in _CREATE and _GENERIC_MEDIA.fullmatch(target or ""):
        question = "What should the requested artifact be about?"
    elif action in _CREATE and re.fullmatch(
        r"(?:(?:an?|the|new)\s+)*(?:(?:python|javascript|shell)\s+)?"
        r"(?:script|program|function|module|code|website|app)", target or "", re.I
    ):
        question = "What should the code do?"
    elif action == "convert" and not target:
        question = "What file should I convert?"
    elif action == "convert" and not output_format:
        question = "What format should I convert it to?"
    elif action and not target and action != "scroll":
        question = {
            "coding": "What code, file, or behavior should I work on?",
            "research": "What topic or source should I look into?",
            "desktop_action": "What app, website, or control should I use?",
            "file_ops": "Which file or folder should I work on?",
        }.get(category, "What should I work on?")
    elif action in {"move", "copy", "rename"} and not destination:
        question = {
            "move": "Where should I move it?",
            "copy": "Where should I copy it?",
            "rename": "What should the new name be?",
        }[action]
    elif not goal or re.fullmatch(
        r"(?:help(?: me)?(?: with (?:it|this|that))?|do (?:it|this|that|something)|"
        r"what now)[.!?]*", request, re.I
    ):
        question = "What would you like me to help with?"

    return {
        "category": category, "goal": goal, "target": target, "files": files, "urls": urls,
        "constraints": constraints, "output_format": output_format, "destination": destination,
        "clarifying_question": question,
    }


_REWRITE_REQUEST = re.compile(
    r"^\s*(?:please\s+)?(?:(?:can|could|would) you\s+)?"
    r"(?:rewrite|refine|improve|polish)\s+(?:(?:this|my|the)\s+)?prompt\b"
    r"(?P<brief>[^:\n?!]*)(?:(?:[:?]\s*|\n+)(?P<source>.*))?$",
    re.I | re.S,
)


def rewrite_request(prompt):
    """Separate a request to rewrite a prompt from the quoted task itself."""
    match = _REWRITE_REQUEST.fullmatch(prompt)
    if match is None:
        return None
    brief = match["brief"].strip(" .")
    if brief and not re.match(r"^(?:for\b|so\b|to\b|and\b)", brief, re.I):
        return None
    return brief, (match["source"] or "").strip()


def analyze_prompt_intent(user_text, context_hints=None):
    """Return first-task slots, ordered tasks and the first blocking question.

    Top-level files, URLs and constraints aggregate all tasks. The remaining
    slots describe the first task, except the clarification fields, which cover
    the whole request. A context mapping may supply target, category,
    constraints (a list or tuple of strings), output_format and destination.
    Explicit prompt values take precedence. Unsupported hint keys are ignored.
    """
    if not isinstance(user_text, str):
        raise TypeError("user_text must be a string")
    if context_hints is not None and not isinstance(context_hints, Mapping):
        raise TypeError("context_hints must be a mapping")
    hints = context_hints if context_hints is not None else {}
    parts = list(_task_texts(user_text.strip()))
    tasks = [_analyze_task(part, hints, len(parts) == 1) for part in parts]
    question = next((task["clarifying_question"] for task in tasks
                     if task["clarifying_question"]), None)
    return {
        **tasks[0],
        **{key: _unique(item for task in tasks for item in task[key])
           for key in ("files", "urls", "constraints")},
        "tasks": tasks,
        "needs_clarification": question is not None,
        "clarifying_question": question,
    }


def expand_structured_prompt(user_text, context_hints=None):
    """Return one blocking question or a readable prompt with ordered slots."""
    intent = analyze_prompt_intent(user_text, context_hints)
    if intent["needs_clarification"]:
        return intent["clarifying_question"]

    sections = []
    for number, task in enumerate(intent["tasks"], 1):
        lines = [f"{number}. [{task['category']}] {task['goal']}"]
        for key, label in (("target", "Target"), ("destination", "Destination"),
                           ("output_format", "Output format"), ("files", "Files"),
                           ("urls", "URLs"), ("constraints", "Constraints")):
            value = task[key]
            if value:
                lines.append(f"   {label}: {', '.join(value) if isinstance(value, list) else value}")
        sections.append("\n".join(lines))
    return "\n".join(sections)
