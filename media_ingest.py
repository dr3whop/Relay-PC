"""Turn existing video captions and digital PDF text into Markdown.

Install yt-dlp for HTTP(S) video URLs and PyMuPDF for fast PDF extraction.
Local subtitle files need neither package. PDF extraction can also use pypdf,
which is part of Relay's standard requirements.
"""

import json
import re
from html import unescape
from pathlib import Path
from urllib.parse import urlsplit


_CAPTION_FORMATS = ("vtt", "srt", "json3")
_CUE_TIMING = re.compile(
    r"(?P<start>(?:\d+:)?[0-5]\d:[0-5]\d[.,]\d{3})[ \t]+-->[ \t]+"
    r"(?P<end>(?:\d+:)?[0-5]\d:[0-5]\d[.,]\d{3})(?=\s|$)"
)
_CAPTION_TAG = re.compile(r"<(?:/?[a-zA-Z][^<>]*|\d{2}:\d{2}[^<>]*)>")


def _single_line(text):
    return " ".join(text.split())


def _markdown_inline(text):
    return re.sub(r"([\\`*_{}\[\]<>#&~$])", r"\\\1", _single_line(text))


def _timestamp_ms(timestamp):
    clock, millis = timestamp.replace(",", ".").split(".")
    seconds = 0
    for part in clock.split(":"):
        seconds = seconds * 60 + int(part)
    return seconds * 1000 + int(millis)


def _caption_cues(data, extension):
    if extension == "json3":
        feed = json.loads(data)
        if not isinstance(feed, dict) or not isinstance(feed.get("events"), list):
            raise ValueError("Invalid JSON3 caption data.")
        for event in feed["events"]:
            if not isinstance(event, dict):
                continue
            start = event.get("tStartMs")
            segments = event.get("segs")
            if type(start) is not int or start < 0 or not isinstance(segments, list):
                continue
            text = "".join(segment["utf8"] for segment in segments
                           if isinstance(segment, dict) and isinstance(segment.get("utf8"), str))
            duration = event.get("dDurationMs")
            duration = duration if type(duration) is int and duration > 0 else 0
            yield start, start + duration, text
        return

    for block in re.split(r"\n[ \t]*\n", data.replace("\r\n", "\n").replace("\r", "\n")):
        lines = block.strip().splitlines()
        if not lines or lines[0].split(maxsplit=1)[0] in ("WEBVTT", "NOTE", "STYLE", "REGION"):
            continue
        for index, line in enumerate(lines[:2]):
            timing = _CUE_TIMING.match(line.strip())
            if timing:
                start = _timestamp_ms(timing["start"])
                end = _timestamp_ms(timing["end"])
                if end > start:
                    yield start, end, "\n".join(lines[index + 1:])
                break


def _transcript_markdown(title, cues):
    lines = []
    last_text, last_end = "", -1
    for start, end, raw_text in sorted(cues, key=lambda cue: cue[0]):
        text = _markdown_inline(unescape(_CAPTION_TAG.sub("", raw_text)))
        if not text:
            continue
        if text == last_text and start <= last_end:
            last_end = max(last_end, end)
            continue
        seconds, millis = divmod(start, 1000)
        hours, seconds = divmod(seconds, 3600)
        minutes, seconds = divmod(seconds, 60)
        lines.append(f"- [{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}] {text}")
        last_text, last_end = text, end
    if not lines:
        return ""
    return "\n".join([f"# {_markdown_inline(title) or 'Video'}", "", "## Transcript", "", *lines]) + "\n"


def _language_order(language):
    normalized = language.lower()
    return normalized != "en", not normalized.startswith("en-"), normalized


def _caption_tracks(info):
    for key in ("subtitles", "automatic_captions"):
        languages = info.get(key) or {}
        for language in sorted(languages, key=_language_order):
            if language.lower() == "live_chat":
                continue
            tracks = languages[language] or []
            for extension in _CAPTION_FORMATS:
                for track in reversed(tracks):
                    if track.get("ext") == extension:
                        yield extension, track


def _remote_transcript(url):
    try:
        from yt_dlp import YoutubeDL
        from yt_dlp.networking import Request
        from yt_dlp.networking.exceptions import RequestError
    except ImportError as exc:
        raise RuntimeError("Install yt-dlp to extract captions from video URLs.") from exc

    options = {
        "quiet": True,
        "skip_download": True,
        "noplaylist": True,
        "playlistend": 1,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "socket_timeout": 15,
    }
    last_error = None
    with YoutubeDL(options) as downloader:
        info = downloader.extract_info(url, download=False)
        if not info or "entries" in info:
            raise ValueError("Provide a URL for a single video.")
        for extension, track in _caption_tracks(info):
            data = track.get("data")
            try:
                if data is None:
                    caption_url = track.get("url") or ""
                    if urlsplit(caption_url).scheme not in ("http", "https"):
                        continue
                    request = Request(caption_url, headers=track.get("http_headers"))
                    with downloader.urlopen(request) as response:
                        data = response.read()
                if isinstance(data, bytes):
                    data = data.decode("utf-8-sig")
                markdown = _transcript_markdown(
                    info.get("title") or "Video", _caption_cues(data.lstrip("\ufeff"), extension)
                )
            except (RequestError, OSError, ValueError) as exc:
                last_error = exc
                continue
            if markdown:
                return markdown
    raise ValueError("No usable VTT, SRT or JSON3 captions were found for this video.") from last_error


def extract_video_transcript(url_or_path: str | Path) -> str:
    """Return timestamped Markdown from an HTTP(S) video or local captions.

    Prefer uploaded tracks, then auto-captions, with English first within each
    group. A local video uses a same-stem VTT, SRT or JSON3 sidecar (optionally
    with a language suffix such as .en.vtt). A caption file can be passed
    directly. Raises ValueError if no supported, usable captions exist.
    """
    if isinstance(url_or_path, str) and url_or_path.lower().startswith(("http://", "https://")):
        return _remote_transcript(url_or_path)

    path = Path(url_or_path).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"Video or caption file does not exist: {path}")
    if path.suffix.lower().lstrip(".") in _CAPTION_FORMATS:
        candidates = [path]
    else:
        candidates = [candidate for candidate in path.parent.iterdir()
                      if candidate.is_file()
                      and candidate.name.lower().startswith(path.stem.lower() + ".")
                      and candidate.suffix.lower().lstrip(".") in _CAPTION_FORMATS]
        candidates.sort(key=lambda item: (
            _language_order("en" if item.stem.lower() == path.stem.lower()
                            else item.stem[len(path.stem) + 1:]),
            _CAPTION_FORMATS.index(item.suffix.lower().lstrip(".")),
            item.name,
        ))
    last_error = None
    for candidate in candidates:
        try:
            cues = _caption_cues(candidate.read_text(encoding="utf-8-sig"),
                                 candidate.suffix.lower().lstrip("."))
            markdown = _transcript_markdown(path.stem, cues)
        except (OSError, ValueError) as exc:
            last_error = exc
            continue
        if markdown:
            return markdown
    raise ValueError("No usable sidecar or local VTT, SRT or JSON3 captions were found.") from last_error


def _pdf_pages(path):
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            fitz = None

    if fitz is not None and hasattr(fitz, "open"):
        with fitz.open(path) as document:
            if document.needs_pass:
                raise ValueError("The PDF is password-protected.")
            for page in document:
                yield page.get_text("text", sort=True)
        return

    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError("Install PyMuPDF or pypdf to extract PDF text.") from exc
    with path.open("rb") as stream:
        document = PdfReader(stream)
        if document.is_encrypted and not document.decrypt(""):
            raise ValueError("The PDF is password-protected.")
        for page in document.pages:
            yield page.extract_text()


def extract_fast_pdf_markdown(pdf_path: str | Path) -> str:
    """Return one Markdown section per PDF page, including pages without text.

    Uses PyMuPDF when available, otherwise pypdf. Scanned pages are identified
    by the lack of extractable text. File and PDF reader errors propagate.
    """
    path = Path(pdf_path).expanduser()
    sections = [f"# {_markdown_inline(path.stem) or 'PDF'}"]
    for number, text in enumerate(_pdf_pages(path), 1):
        contents = (text or "").strip() or "*No extractable text.*"
        sections.append(f"## Page {number}\n\n{contents}")
    return "\n\n".join(sections) + "\n"
