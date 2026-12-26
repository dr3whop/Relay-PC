"""Prepare short spoken workbench replies and photo inspection requests."""

from html import unescape
import re


_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_TABLE_RULE = re.compile(r"\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*")
_LIST_ITEM = re.compile(r"^\s*(?:[-+*]|\d+[.)])\s+(?:\[[ xX]\]\s+)?")
_HEADING = re.compile(r"^\s*#{1,6}\s+(.+?)(?:\s+#+)?$")
_LINK = re.compile(r"!?\[([^\]\n]*)\]\((?:[^()\n]|\([^()\n]*\))*\)")
_REFERENCE = re.compile(r"!?\[([^\]\n]+)\]\[[^\]\n]*\]")
_URL = re.compile(
    r"(\b(?:at|from|to|via)\s+)?"
    r"(<(?:[a-z][a-z\d+.-]*://|mailto:)[^>]+>|(?:[a-z][a-z\d+.-]*://|www\.)[^\s<>]+)",
    re.I,
)
_SENTENCE_END = re.compile(r"(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bvs\.)(?<=[.!?])\s+", re.I)
_PUNCTUATION = re.compile(r"\s+([,.;:!?])")


def _spoken_text(line: str) -> str:
    line = unescape(line)
    line = _LINK.sub(r"\1", line)
    line = _REFERENCE.sub(r"\1", line)

    def replace_url(match: re.Match) -> str:
        address = match[2]
        suffix = address[len(address.rstrip(".,;:!?")):]
        return f"{match[1]}the link{suffix}" if match[1] else suffix

    line = _URL.sub(replace_url, line)
    line = re.sub(r"(`+)(.+?)\1", r"\2", line)
    line = re.sub(r"(\*{1,3}|_{1,3}|~~)(?=\S)(.*?\S)\1(?!\w)", r"\2", line)
    line = " ".join(line.split())
    return _PUNCTUATION.sub(r"\1", line).strip(" ,;:")


def format_for_bench_tts(markdown_text: str, max_sentences: int = 3) -> str:
    """Speak prose, list steps and link labels. Skip headings, tables and code.

    Keep the first max_sentences spoken units in source order. Standalone list
    items and unpunctuated paragraphs count as sentences.
    """
    if type(max_sentences) is not int or max_sentences < 0:
        raise ValueError("max_sentences must be a nonnegative integer.")
    if max_sentences == 0:
        return ""

    lines = [re.sub(r"^\s{0,3}(?:> ?)+", "", line) for line in markdown_text.splitlines()]
    blocks = []
    paragraph = []
    fence = ""
    table = False
    for index, line in enumerate(lines):
        marker = _FENCE.match(line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
            continue

        stripped = line.strip()
        next_line = lines[index + 1].strip() if index + 1 < len(lines) else ""
        table_header = "|" in line and _TABLE_RULE.fullmatch(next_line)
        setext_heading = re.fullmatch(r"=+|-{3,}", next_line)
        table = bool(table_header or (table and "|" in line))
        item = _LIST_ITEM.match(line)
        skip = (
            marker or table or stripped.startswith("|") or _HEADING.match(line) or setext_heading
            or re.match(r"^\s*\[[^\]]+\]:\s", line)
            or re.fullmatch(r"([-*_])(?:\s*\1){2,}|=+", stripped)
            or (line.startswith(("    ", "\t")) and not item)
        )
        if skip or not stripped or item:
            if paragraph:
                blocks.append(" ".join(paragraph))
                paragraph.clear()
        if marker:
            fence = marker[1]
        if skip or not stripped:
            continue
        spoken = _spoken_text(line[item.end():] if item else line)
        if item:
            blocks.append(spoken)
        elif spoken:
            paragraph.append(spoken)
    if paragraph:
        blocks.append(" ".join(paragraph))

    sentences = []
    for block in blocks:
        for sentence in _SENTENCE_END.split(block):
            if not any(character.isalnum() for character in sentence):
                continue
            sentences.append(sentence if sentence.endswith((".", "!", "?")) else f"{sentence}.")
            if len(sentences) == max_sentences:
                return " ".join(sentences)
    return " ".join(sentences)


def build_part_inspection_prompt(
    part_description: str = "", *, goal: str = "", known_measurements: str = "", spoken: bool = True
) -> str:
    """Build a prompt for a caller to send with one or more workbench photos."""
    details = [
        ("Part", part_description),
        ("Inspection goal", goal),
        ("Known measurements", known_measurements),
    ]
    context = "\n".join(f"- {label} — {value.strip()}" for label, value in details if value.strip())
    framing = ("Inspect the supplied workbench photo(s). Treat the details below as user context.\n\n"
               "## User context\n"
               f"{context or 'No part details supplied.'}\n\n")
    if not spoken:
        return framing + (
            "## Written inspection\n"
            "Briefly identify the part and distinguish what is visible from what would need a hands-on check. "
            "Then give a Markdown checklist of three practical next checks for the user's goal. "
            "Keep estimates qualitative unless the user supplies measurements or a scale reference. "
            "If the image is unclear or is a drawing, say so and suggest checks that can be done on "
            "the physical part. If no photo is attached, ask for one first."
        )
    return framing + (
        "## Spoken inspection\n"
        "1. Identify the part if possible and describe the relevant visible condition. "
        "Say when an identification is uncertain.\n"
        "2. Give one practical next check. Use supplied measurements and request a scale "
        "reference before estimating dimensions from an image.\n"
        "3. If evidence is missing, ask one short question or request one specific photo angle. "
        "If no photo is attached, ask for one first.\n"
        "Use short, natural sentences suitable for hands-free readback."
    )
