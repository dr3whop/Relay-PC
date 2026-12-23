"""Read-only previews of untrusted local mail and calendar exports.

Only the caller's bytes are read. Never open referenced URLs, local paths or
attachments. The caller owns authorization, import date, storage and escaping
all returned text for its display context. No recurrence rules are expanded.
"""
from datetime import datetime, timezone
from email import policy
from email.header import decode_header
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import re


MAX_BYTES = 8 * 1024 * 1024
MAX_ENTRIES = 100
MAX_TEXT = 4_000
MAX_TOTAL = 64_000
MAX_TITLE = 200
_MAX_PREVIEW_BYTES = 64 * 1024
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff]")
_ENVELOPE = re.compile(rb"^From [^ \r\n]+ [^\r\n]{0,200}\b\d{1,2}:\d{2}(?::\d{2})?\b[^\r\n]{0,80}\r?$", re.M)


def _clean(value):
    return _CONTROL.sub("", value.replace("\r\n", "\n").replace("\r", "\n")).strip()


def _entry(title, body, *, clipped=False, omitted=False, **metadata):
    title = " ".join(_clean(title).split())
    body = _clean(body)
    return dict(title=title[:MAX_TITLE], text=body[:MAX_TEXT],
                truncated=clipped or len(title) > MAX_TITLE or len(body) > MAX_TEXT,
                omitted_attachments=omitted, **metadata)


class _VisibleText(HTMLParser):
    """Collect visible text only. Discard tag attributes and active content."""
    _hidden = {"head", "script", "style", "template", "noscript", "iframe", "object", "svg"}
    _blocks = {"p", "br", "div", "li", "tr", "td", "hr", "h1", "h2", "h3"}

    def __init__(self):
        super().__init__()
        self.skip = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self._hidden:
            self.skip.append(tag)
        elif not self.skip and tag in self._blocks:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.skip and self.skip[-1] == tag:
            self.skip.pop()
        elif not self.skip and tag in self._blocks:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)

    def text(self):
        return "\n".join(line.strip() for line in "".join(self.parts).splitlines() if line.strip())


def _decode(raw, charset):
    # Never select arbitrary Python codecs using a field from the export.
    enc = (charset or "utf-8").lower().replace("_", "-")
    if enc not in {"utf-8", "utf8", "us-ascii", "ascii", "latin-1", "iso-8859-1",
                   "windows-1252", "cp1252", "utf-16", "utf-16le", "utf-16be"}:
        enc = "utf-8"
    return raw.decode(enc, errors="replace")


def _mail_date(value):
    if not value or len(value) > 256:
        return None
    try:
        return parsedate_to_datetime(value).isoformat()
    except (ValueError, OverflowError, TypeError, IndexError):
        return None


def _mail(raw):
    # Cap part count and nesting before constructing a MIME tree.
    if raw.count(b"\n--") > 256 or raw.lower().count(b"content-type:") > 256:
        raise ValueError
    msg = BytesParser(policy=policy.compat32).parsebytes(raw)
    if not any(k in msg for k in ("From", "To", "Subject", "Date", "Received", "Message-ID")):
        raise ValueError
    for part in msg.walk():
        if part.defects or sum(len(value) for _, value in part.raw_items()) > 64 * 1024:
            raise ValueError
        for key in ("Content-Type", "Content-Disposition", "Content-Transfer-Encoding"):
            values = part.get_all(key, [])
            if len(values) > 1 or (values and len(str(values[0])) > 2048):
                raise ValueError
    # compat32 exposes raw RFC 6532 UTF-8 bytes as surrogate-escaped ASCII.
    header = next((v for k, v in msg.raw_items() if k.lower() == "subject"), "")
    header = header.encode("ascii", "surrogateescape").decode("utf-8", "replace")
    title = "".join(_decode(value, charset) if isinstance(value, bytes) else value
                    for value, charset in decode_header(header[:4096]))
    candidates = {}
    omitted = False

    def visit(part):
        nonlocal omitted
        kind = part.get_content_type()
        if (part.get_content_disposition() not in (None, "inline")
                or part.get_filename() is not None or kind.startswith("message/")):
            omitted = True
        elif part.is_multipart():
            for item in part.get_payload():
                visit(item)
        elif kind in ("text/plain", "text/html") and kind not in candidates:
            candidates[kind] = part
        else:
            omitted = True

    visit(msg)
    body = ""
    clipped = len(header) > 4096 or "\ufffd" in title
    chosen = candidates.get("text/plain") or candidates.get("text/html")
    if chosen is not None:
        transfer = str(chosen.get("Content-Transfer-Encoding", "7bit")).lower().strip()
        if transfer not in ("7bit", "8bit", "binary", "base64", "quoted-printable"):
            raise ValueError
        content = chosen.get_payload(decode=True)
        if not isinstance(content, bytes) or chosen.defects:
            raise ValueError
        clipped |= len(content) > _MAX_PREVIEW_BYTES
        body = _decode(content[:_MAX_PREVIEW_BYTES], chosen.get_content_charset())
        clipped |= "\ufffd" in body
        if chosen.get_content_type() == "text/html":
            parser = _VisibleText()
            parser.feed(body)
            parser.close()
            body = parser.text()
    received = str(msg.get("Received", "")).rpartition(";")[-1]
    return _entry(title or "(No subject)", body, clipped=clipped, omitted=omitted,
                  sent=_mail_date(str(msg.get("Date", ""))), received=_mail_date(received))


def _mailbox(raw):
    boundaries = _ENVELOPE.finditer(raw)
    marker = next(boundaries, None)
    if not marker or marker.start() != 0:
        raise ValueError
    while marker:
        start = marker.end() + 1
        marker = next(boundaries, None)
        message = raw[start:marker.start() if marker else len(raw)]
        yield _mail(re.sub(rb"^>(>*From )", rb"\1", message, flags=re.M))


def _event_date(field):
    params, value = field
    match = re.fullmatch(r"(\d{8})(T\d{6})?(Z)?", value, re.ASCII)
    if not match:
        raise ValueError
    tzid = params.get("TZID")
    if tzid is not None and (not tzid or len(tzid) > 120 or _CONTROL.search(tzid)):
        raise ValueError
    date_only = not match[2]
    expected = "DATE" if date_only else "DATE-TIME"
    if params.get("VALUE", expected).upper() != expected:
        raise ValueError
    if date_only:
        if match[3] or tzid:
            raise ValueError
        return datetime.strptime(value, "%Y%m%d").date().isoformat(), None, True
    dt = datetime.strptime(value.rstrip("Z"), "%Y%m%dT%H%M%S")
    if match[3]:
        if tzid:
            raise ValueError
        dt = dt.replace(tzinfo=timezone.utc)
        tzid = "UTC"
    # Preserve wall time and the export's TZID. Never consult a TZURL or infer
    # the host timezone for floating timestamps.
    return dt.isoformat(), tzid, False


def _event(fields, recurring, omitted):
    start, zone, day = _event_date(fields["DTSTART"])
    end = None
    if "DTEND" in fields:
        end, end_zone, end_day = _event_date(fields["DTEND"])
        if day != end_day or zone != end_zone or end <= start:
            raise ValueError

    def value(key):
        raw = fields.get(key, ({}, ""))[1]
        return re.sub(r"\\([nN,;\\])", lambda m: "\n" if m[1] in "nN" else m[1], raw)

    return _entry(value("SUMMARY") or "(Untitled event)", value("DESCRIPTION"),
                  start=start, end=end, timezone=zone, all_day=day, recurring=recurring,
                  omitted=omitted)


def _calendar(raw):
    # Unfold before decoding. Some calendar exporters fold inside a UTF-8 character.
    lines = re.sub(rb"\r?\n[ \t]", b"", raw).decode("utf-8-sig").split("\n")
    stack, ended = [], False
    fields = {}
    recurring = omitted = False
    for line in lines:
        line = line.rstrip("\r")
        if not line:
            continue
        if ended or "\r" in line or len(line) > 128 * 1024:
            raise ValueError
        # A quoted property parameter may itself contain a colon.
        head = re.match(r'((?:[^":]|"[^"]*")*):', line)
        if not head or len(head[1]) > 2048:
            raise ValueError
        name, *options = head[1].split(";")
        name, content = name.upper(), line[head.end():]
        if name == "BEGIN":
            component = content.upper()
            if (len(stack) >= 8 or not re.fullmatch(r"[A-Z0-9-]{1,64}", component)
                    or (not stack) != (component == "VCALENDAR")
                    or (component == "VEVENT" and stack != ["VCALENDAR"])):
                raise ValueError
            if component == "VEVENT":
                fields, recurring, omitted = {}, False, False
            stack.append(component)
        elif name == "END":
            if not stack or stack.pop() != content.upper():
                raise ValueError
            if content.upper() == "VEVENT":
                yield _event(fields, recurring, omitted)
            ended = not stack
        elif not stack:
            raise ValueError
        elif stack == ["VCALENDAR", "VEVENT"]:
            if name in {"SUMMARY", "DESCRIPTION", "DTSTART", "DTEND"}:
                if name in fields:
                    raise ValueError
                params = {}
                for option in options:
                    key, sep, val = option.partition("=")
                    if not sep or key.upper() in params or key.upper() == "ENCODING":
                        raise ValueError
                    params[key.upper()] = val.strip('"')
                fields[name] = params, content
            elif name in ("RRULE", "RDATE", "RECURRENCE-ID", "EXDATE"):
                recurring = True
            elif name == "ATTACH":
                omitted = True
    if stack or not ended:
        raise ValueError


def parse_snapshot(filename, raw):
    """Return a JSON-compatible preview. Positions are one-based source ordinals."""
    if (not isinstance(filename, str) or not 1 <= len(filename) <= 255
            or re.search(r"[/\\:]", filename) or _CONTROL.search(filename)):
        raise ValueError("Choose a simple snapshot filename.")
    base, _, ext = filename.rpartition(".")
    ext = ext.lower()
    if not base.strip() or ext not in ("eml", "mbox", "ics"):
        raise ValueError("Choose a local EML, MBOX or ICS export.")
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_BYTES:
        raise ValueError("Choose a nonempty snapshot up to 8 MB.")
    if max(raw.count(b"\n"), raw.count(b"\r")) > 100_000 or b"\x00" in raw:
        raise ValueError("Choose a smaller text-based mail or calendar export.")
    entries, remaining, truncated = [], MAX_TOTAL, False
    try:
        records = _calendar(raw) if ext == "ics" else _mailbox(raw) if ext == "mbox" else [_mail(raw)]
        for record in records:
            if len(entries) == MAX_ENTRIES or not remaining:
                truncated = True
                break
            if len(record["text"]) > remaining:
                record["text"] = record["text"][:remaining]
                record["truncated"] = True
            remaining -= len(record["text"])
            truncated |= record["truncated"]
            entries.append(dict(position=len(entries) + 1, **record))
        if not entries:
            raise ValueError
    except Exception:
        # Parser errors may embed private headers, message text or filenames.
        raise ValueError("Cannot read this snapshot. Check its format and export a smaller copy.") from None
    return dict(kind="calendar" if ext == "ics" else "mail", format=ext, entries=entries,
                truncated=truncated)
