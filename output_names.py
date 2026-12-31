"""Readable, bounded suggestions for new files. Explicit names use desk's normal checks."""
import re
import unicodedata

from desk import RENDER_TYPES, check, numbered_name, safe_name


_REQUEST = re.compile(
    r"^(?:(?:can|would|could|will) you )?(?:please )?"
    r"(?:create|generate|render|produce|draw|paint|illustrate|make|design|write|prepare|build|give|show)"
    r"(?: me)?\s+", re.I)
_KIND = re.compile(
    r"^(?:(?:an?|the|some) )?(?:\d+[- ](?:slide|page) )?"
    r"(?:(?:microsoft )?(?:word|powerpoint|excel|pptx|docx|xlsx) )?"
    r"(?:image|photo(?:graph)?|picture|illustration|drawing|painting|sketch|render|slide deck|deck|presentation|"
    r"slides|powerpoint|word document|document|report|essay|memo|outline|summary|excel|spreadsheet|workbook|sheet)\b"
    r"\s*(?::|(?:of|for|on|about|showing|depicting|featuring|with|tracking|to track)\b)\s*", re.I)
_PRIVATE = re.compile(
    r"(?:://|[a-z]:[\\/]|\\\\|\.\.[\\/]|\S+@\S+|\b(?:password|passphrase|token|api[_ -]?key|"
    r"authorization|bearer|ssn)\b|secret\s*[:=]|\b[0-9a-f]{16,}\b|\b[a-z0-9_-]{32,}\b|"
    r"\b(?:pin|account|routing|card)(?: number)?\s*(?:[:=#-]|is)?\s*\d|"
    r"\b(?:\d[- .()]?){8,}\d\b)", re.I)
_MAX_NUMBER = 10000

# Bind an explicit filename only after the request has selected Excel export.
_WORKBOOK_DESTINATION = re.compile(
    r"(?:(?:name|call)\s+(?:this |the )?(?:new |output |separate )?(?:workbook|spreadsheet|output|copy|file)\s+"
    r"|(?:new|separate|output)\s+(?:Excel\s+)?(?:workbook|spreadsheet|copy|file)\s+(?:named|called|as)\s+"
    r"|save\s+(?:it |this |the )?(?:new |output )?(?:(?:workbook|spreadsheet|copy|file)\s+)?as\s+)"
    r"(?:[\"'\x60](?P<quoted>[^\"'\x60\\/\r\n]{1,115}\.xlsx)[\"'\x60]|(?P<bare>[\w.-]{1,115}\.xlsx))(?![\w-]|\.[\w.])", re.I)


def workbook_destination(prompt):
    matches = list(_WORKBOOK_DESTINATION.finditer(prompt))
    if not matches:
        return "", prompt
    names = {match.group("quoted") or match.group("bare") for match in matches}
    check(len(names) == 1, "Name one destination for the new workbook.")
    name = safe_name(names.pop(), {".xlsx"})
    return name, _WORKBOOK_DESTINATION.sub("", prompt)


def descriptive_name(text, extension, fallback):
    """Take a short subject from the first heading or request, never a directory or file type."""
    ext = "." + extension.lower().removeprefix(".")
    check(ext in RENDER_TYPES, "Unsupported output file type.")
    for value in (text, fallback, "File"):
        if not isinstance(value, str) or not value.strip():
            continue
        line = " ".join(value.strip().splitlines()[0][:512].split()).strip(" #*_\x60\"'")
        if not line or _PRIVATE.search(line):
            continue
        line = re.sub(r"^(?:title|subject)\s*:\s*", "", line, flags=re.I)
        subject = _KIND.sub("", _REQUEST.sub("", line))
        if subject != line:
            line = re.sub(r"^an?\s+", "", subject, flags=re.I)
        line = re.sub(r"(?:\s+for me)?\s+please[.!?]*$|\s+for me[.!?]*$", "", line, flags=re.I)
        line = re.split(r"[,;!?]|\.\s", line, maxsplit=1)[0]
        if (len(line)>64 or len(line.split())>10) and ": " in line and len(line.partition(": ")[0].split())>=3:
            line = line.partition(": ")[0]
        if line.lower().endswith(ext):
            line = line[:-len(ext)]
        line = unicodedata.normalize("NFC", line)
        words = "".join(c if c.isalnum() or unicodedata.category(c).startswith("M") else " "
                        for c in line).split()
        stem = " ".join(words[:10])
        if len(stem) > 64:
            stem = stem[:65].rsplit(" ", 1)[0][:64]
        if len(words) > len(stem.split()):
            stem = re.sub(r" (?:a|an|the|and|or|of|with|at|in|on|for|to|from|by)$", "", stem, flags=re.I)
        if not any(c.isalpha() for c in stem):
            continue
        try:
            return safe_name(numbered_name(stem[:1].upper() + stem[1:] + ext), {ext})
        except ValueError:  # A Windows device name such as CON.
            continue


def available_name(name, taken):
    """Suggest the first available leaf. The caller still publishes without replacing files."""
    safe_name(name, RENDER_TYPES)
    for index in range(1, _MAX_NUMBER + 1):
        candidate = name if index == 1 else numbered_name(name, index)
        if not taken(candidate):
            return candidate
    raise ValueError("Choose a different title for this file.")


def matches_name(base, name):
    """Verify the exact title or one of the collision variants available_name can produce."""
    if name == base:
        return True
    suffix = re.search(r" \(([1-9][0-9]{0,4})\)\.[a-z0-9]+$", name)
    return bool(suffix and 2 <= int(suffix[1]) <= _MAX_NUMBER and name == numbered_name(base, int(suffix[1])))
