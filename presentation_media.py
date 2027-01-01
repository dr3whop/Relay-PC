"""Resolve PowerPoint pictures and literal links from authorized sources."""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import secrets
from time import monotonic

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


def _eligible_links(core, job, text):
    from desk import extract
    from web_pages import allowed

    sources = job["context"].get("officeSourceInputs", ())
    if not sources:
        return ()
    check(job["files"] == [source["name"] for source in sources],
          "A presentation source changed. Send a new request.")
    desk = projects.ProjectDesk(core, projects.OWNER, inputs=sources)
    for source in sources:
        name = source["name"]
        current = core.one("SELECT id,revision FROM artifacts WHERE normalized=?", name.casefold())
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


def literal_links(core, job):
    """Reconstruct links only when verifying an already published legacy copy."""
    if (job["mode"] != "pptx" or job["origin"] != "desktop" or job["project"] != projects.OWNER
            or not _LITERAL_LINK_REQUEST.search(job.get("prompt", ""))):
        return ()
    return _eligible_links(core, job, [job["prompt"]])


_LINK_REVIEW_ERROR = "The link review changed or expired. Review the supplied links again."
_LINK_REVIEW_SECONDS = 300
_MAX_LINK_REVIEWS = 32


@dataclass(frozen=True, slots=True)
class LinkReview:
    token: str
    version: float
    workspace_version: int
    binding: str
    urls: tuple[str, ...]
    expires: float


def can_review_links(core, session, job, meta):
    plan = job.get("plan") or {}
    sources = meta.get("officeSourceInputs", ())
    return bool(session and job.get("actor") == session.get("id") and core.desktop_session(session.get("id"))
                and job.get("state") == "review" and job.get("project") == projects.OWNER
                and job.get("origin") == "desktop" and job.get("mode") == "pptx"
                and plan.get("kind") == "write_file" and plan.get("name", "").lower().endswith(".pptx")
                and bool(meta.get("offline")) == core.offline and sources
                and all(source.get("artifact") and source.get("sha256") for source in sources))


def _link_binding(job):
    fields = [job[key] for key in ("id", "actor", "project", "origin", "mode", "files", "plan")]
    fields.append(job["context"]["officeSourceInputs"])
    return sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def review_links(core, session, job, version):
    """Show inert links associated with the exact draft displayed to the owner."""
    check(can_review_links(core, session, job, job["context"]), _LINK_REVIEW_ERROR)
    check(type(version) in (int, float) and version == job["modified"], _LINK_REVIEW_ERROR)
    import project_spaces

    workspace_version = session.get("_version", 0)
    project_spaces.require_current(core, session, projects.OWNER, workspace_version)
    urls = _eligible_links(core, job, [])
    project_spaces.require_current(core, session, projects.OWNER, workspace_version)
    reviews = core.presentation_link_reviews
    now = monotonic()
    for jid, review in tuple(reviews.items()):
        if review.expires <= now:
            del reviews[jid]
    reviews.pop(job["id"], None)
    if not urls:
        return dict(id=job["id"], version=version, urls=[], reviewId=None)
    if len(reviews) >= _MAX_LINK_REVIEWS:
        del reviews[next(iter(reviews))]
    token = secrets.token_hex(16)
    reviews[job["id"]] = LinkReview(token, version, workspace_version, _link_binding(job), urls,
                                    now + _LINK_REVIEW_SECONDS)
    return dict(id=job["id"], version=version, urls=list(urls), reviewId=token)


def claim_link_review(core, session, job, token):
    """Validate author and the displayed review before transitioning to applying."""
    review = core.presentation_link_reviews.get(job["id"])
    check(can_review_links(core, session, job, job["context"]) and review is not None
          and type(token) is str and token == review.token and job["modified"] == review.version,
          _LINK_REVIEW_ERROR)
    confirmed_links(core, session, job, review)
    return review


def confirmed_links(core, session, job, review):
    """Recheck the claimed binding and source bytes under the publication lock."""
    import project_spaces

    check(monotonic() < review.expires and session.get("id") == job["actor"]
          and session.get("_version", 0) == review.workspace_version and _link_binding(job) == review.binding,
          _LINK_REVIEW_ERROR)
    project_spaces.require_current(core, session, projects.OWNER, review.workspace_version)
    check(_eligible_links(core, job, []) == review.urls and monotonic() < review.expires, _LINK_REVIEW_ERROR)
    project_spaces.require_current(core, session, projects.OWNER, review.workspace_version)
    return review.urls
