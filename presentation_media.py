"""Resolve PowerPoint pictures and literal links from authorized sources."""
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import re

from PIL import Image

from desk import check
import projects
from vision_images import IMAGE_TYPES, _frame


MAX_PICTURES = 4
_MAX_SIDE = 1600
_MAX_BYTES = 1024 * 1024  # Leave room for the rest of the 8 MiB Office file.


@dataclass(frozen=True)
class Picture:
    data: bytes
    width: int
    height: int
    alt: str


def from_bytes(raw: bytes, ext: str, number: int) -> Picture:
    """Sanitize already-authorized bytes. Never interpret a path, URL or model description."""
    check(type(number) is int and 1 <= number <= MAX_PICTURES, "Choose a numbered picture from 1 to 4.")
    check(isinstance(raw, bytes) and isinstance(ext, str) and ext.lower() in IMAGE_TYPES,
          "Choose a supported picture attachment.")
    # The vision decoder verifies the container, dimensions and first frame,
    # corrects orientation and flattens transparency onto a metadata-free canvas.
    with _frame(raw, ext, _MAX_SIDE) as image:
        for side, quality in ((_MAX_SIDE, None), (_MAX_SIDE, 90), (1200, 84), (800, 80)):
            image.thumbnail((side, side), Image.Resampling.LANCZOS)
            with BytesIO() as output:
                if quality is None:
                    image.save(output, "PNG")
                else:
                    image.save(output, "JPEG", quality=quality)
                if output.tell() <= _MAX_BYTES:
                    alt = f"Picture {number}, {image.width} by {image.height} pixels"
                    return Picture(output.getvalue(), image.width, image.height, alt)
    raise ValueError("Choose a smaller picture for this presentation.")


def resolve(core, job) -> tuple[Picture, ...]:
    """Use the same one-based picture order as the model's attached image inputs."""
    if job.get("mode") != "pptx" or "document" not in job.get("context", {}):
        return ()
    names = job["files"]
    check(isinstance(names, list) and len(names) <= MAX_PICTURES and all(isinstance(n, str) for n in names),
          "Use up to four attached files.")
    pictures = [(name, ext) for name in names if (ext := Path(name).suffix.lower()) in IMAGE_TYPES]
    if not pictures:
        return ()
    # The operation owns the grant, session and immutable input revisions.
    # ProjectDesk also checks the digest of the exact bytes sent to the decoder.
    from document_operations import validate
    inputs = job["context"]["document"]["inputs"]
    check(names == [item["name"] for item in inputs], "An attachment changed. Send a new request.")
    validate(core, job)
    desk = projects.ProjectDesk(core, projects.OWNER, inputs=inputs)
    return tuple(from_bytes(desk.read(name), ext, n) for n, (name, ext) in enumerate(pictures, 1))

_LITERAL_LINK_REQUEST = re.compile(
    r"\bclickable (?:source )?(?:https )?(?:links?|urls?|hyperlinks?)\b"
    r"|\b(?:links?|urls?)\b[^.!?]{0,65}\bclickable\b", re.I)
_HTTPS_LITERAL = re.compile(r"""(?<![^\s(<\[])https://[^\s<>"'`]+""", re.I)


_PROSE_CLOSERS = {"(": ")", "[": "]"}


def _literal_target(line, match):
    url = match[0]
    start, end = match.span()
    # Angle brackets delimit an exact URL, including punctuation in its path.
    if line[start-1:start] == "<" and line[end:end+1] == ">":
        return url

    url = url.rstrip(".,;!?")
    opener_start = start
    while opener_start and line[opener_start-1] in _PROSE_CLOSERS:
        opener_start -= 1
    if opener_start == start:
        return url

    # Match outside wrappers first, leaving balanced URL delimiters intact.
    # Count literal characters without interpreting percent escapes.
    excess = {closer: url.count(closer) - url.count(opener)
              for opener, closer in _PROSE_CLOSERS.items()}
    end = len(url)
    for opener in line[opener_start:start]:
        closer = _PROSE_CLOSERS[opener]
        if url[end-1] != closer or excess[closer] <= 0:
            break
        end -= 1
        excess[closer] -= 1
    return url[:end]


def literal_links(core, job):
    """Copy safe HTTPS literals supplied by the owner. Never retrieve them."""
    if (job["mode"] != "pptx" or job["origin"] != "desktop" or job["project"] != projects.OWNER
            or not _LITERAL_LINK_REQUEST.search(job.get("prompt", ""))):
        return ()
    from desk import extract
    from web_pages import allowed

    sources = job["context"].get("officeSourceInputs", ())
    if not sources:
        return ()
    check(job["files"] == [source["name"] for source in sources],
          "A presentation source changed. Send a new request.")
    text = [job["prompt"]]
    desk = projects.ProjectDesk(core, projects.OWNER, inputs=sources)
    for source in sources:
        name = source["name"]
        current = core.one("SELECT id,revision FROM artifacts WHERE normalized=?",name.casefold())
        check(current == source["artifact"], "A presentation source changed. Send a new request.")
        text.append(extract(desk.read(name), Path(name).suffix.lower())[:50000])
    result = []
    for line in text:
        for match in _HTTPS_LITERAL.finditer(line):
            url = _literal_target(line, match)
            if allowed(url) and url not in result:
                result.append(url)
                if len(result) == 4:
                    return tuple(result)
    return tuple(result)
