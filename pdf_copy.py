"""Verified plain-text PDF copies and bounded plain-text clipboard access.

Line endings are normalized and tabs advance to the next four-column stop.
All other characters, spaces and blank lines are preserved. The verifier is
only for copies produced by this version of the writer.
"""
from functools import lru_cache
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
from threading import RLock

from PIL import ImageFont
from pypdf import PdfReader
import reportlab
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from desk import SIZES, check

try:
    import pyperclip
except ImportError:
    pyperclip = None


_NAME = "RelayEmbeddedVera"
_SIZE = 11
_LETTER = (612, 792)
_LEFT, _TOP, _LEADING = 66, 720, 16
_WIDTH = _LETTER[0] - 2 * _LEFT
_ROWS, MAX_PAGES = 41, 40
_LIMIT = "Use up to 50,000 characters and 40 pages of plain text per PDF."
_FAILED = "The PDF copy failed verification. Check the text before trying again."
# ReportLab's TrueType font registration and subsetting use shared font objects.
_LOCK = RLock()
MAX_CLIPBOARD_BYTES = 1024 * 1024
_CLIPBOARD_LIMIT = "Use up to 1 MiB of Unicode text on the clipboard, without NUL characters."
_CLIPBOARD_ERROR = "Windows clipboard access failed. Check the clipboard and try again."


def _clipboard_bytes(text):
    if isinstance(text, str) and len(text) <= MAX_CLIPBOARD_BYTES and "\0" not in text:
        try:
            data = text.encode("utf-8")
        except UnicodeEncodeError:
            pass
        else:
            if len(data) <= MAX_CLIPBOARD_BYTES:
                return data
    raise ValueError(_CLIPBOARD_LIMIT)


def _clipboard_powershell(script, data=b""):
    if sys.platform != "win32":
        raise ValueError(_CLIPBOARD_ERROR)
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        return subprocess.run(
            [str(powershell), "-NoProfile", "-NonInteractive", "-STA", "-Command",
             "$ErrorActionPreference = 'Stop'; " + script],
            input=data, capture_output=True, check=True, timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        raise ValueError(_CLIPBOARD_ERROR) from None


def read_clipboard_text(*, powershell_only=False):
    """Read Unicode text, returning an empty string for a non-text or empty clipboard."""
    if not powershell_only and pyperclip is not None:
        try:
            value = pyperclip.paste()
        except (OSError, pyperclip.PyperclipException):
            pass
        else:
            _clipboard_bytes(value)
            return value
    raw = _clipboard_powershell(
        "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); "
        "$text = Get-Clipboard -Raw -TextFormatType UnicodeText; "
        f"if ([Text.Encoding]::UTF8.GetByteCount([string]$text) -gt {MAX_CLIPBOARD_BYTES}) "
        "{ [Console]::Write([char]0) } else { [Console]::Write([string]$text) }"
    )
    try:
        value = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(_CLIPBOARD_ERROR) from None
    _clipboard_bytes(value)
    return value


def write_clipboard_text(text, *, powershell_only=False):
    """Replace clipboard contents with text. An empty string clears the clipboard."""
    data = _clipboard_bytes(text)
    if not powershell_only and pyperclip is not None:
        try:
            pyperclip.copy(text)
        except (OSError, pyperclip.PyperclipException):
            pass
        else:
            return
    _clipboard_powershell(
        "[Console]::InputEncoding = [Text.UTF8Encoding]::new($false); "
        "$text = [Console]::In.ReadToEnd(); "
        "if ($text.Length) { Set-Clipboard -Value $text } "
        "else { Add-Type -AssemblyName System.Windows.Forms; [Windows.Forms.Clipboard]::Clear() }",
        data,
    )


@lru_cache(maxsize=1)
def _font():
    try:
        raw = (Path(reportlab.__file__).parent / "fonts" / "Vera.ttf").read_bytes()
        pdfmetrics.registerFont(TTFont(_NAME, BytesIO(raw), validate=1, asciiReadable=True))
        return pdfmetrics.getFont(_NAME), raw
    except Exception:
        raise ValueError("The bundled PDF font is unavailable. Use a Word copy instead.") from None


def _layout(content):
    check(isinstance(content, str) and 0 < len(content) <= 50000 and content.strip(), _LIMIT)
    body = content.replace("\r\n", "\n").replace("\r", "\n").expandtabs(4)
    check(len(body) <= 50000 and body.count("\n") < MAX_PAGES * _ROWS, _LIMIT)
    face = _font()[0].face
    widths = {}
    for ch in dict.fromkeys(body):
        if ch == "\n":
            continue
        code = ord(ch)
        width = face.charWidths.get(code, 0)
        check(ch.isprintable() and face.charToGlyph.get(code) and width > 0,
              f"The PDF font cannot display U+{code:04X}. Replace this character or save a Word copy.")
        widths[ch] = width * _SIZE / 1000

    rows = []
    for line in body.split("\n"):
        if not line:
            rows.append("")
        start = 0
        while start < len(line):
            end = space = start
            used = 0
            while end < len(line) and used + widths[line[end]] <= _WIDTH:
                used += widths[line[end]]
                if line[end] == " ":
                    space = end + 1
                end += 1
            if end < len(line) and space > start and line[start:space].strip():
                end = space
            check(end > start, _FAILED)
            rows.append(line[start:end])
            start = end
        check(len(rows) <= MAX_PAGES * _ROWS, _LIMIT)
    return [rows[i:i+_ROWS] for i in range(0, len(rows), _ROWS)]


def validate(content):
    """Check the entire draft before queuing and return its page count."""
    with _LOCK:
        return len(_layout(content))


def _render(pages):
    stream = BytesIO()
    pdf = Canvas(stream, pagesize=_LETTER, invariant=1, pageCompression=1,
                 initialFontName=_NAME, initialFontSize=_SIZE)
    pdf.setTitle("Edited text")
    pdf.setCreator("Relay")
    pdf.setAuthor("")
    for rows in pages:
        for i, line in enumerate(rows):
            pdf.drawString(_LEFT, _TOP - i * _LEADING, line)
        pdf.showPage()
    pdf.save()
    raw = stream.getvalue()
    check(0 < len(raw) <= SIZES, _LIMIT)
    return raw


def _glyph(font, ch):
    mask = font.getmask(ch, mode="L")
    return font.getbbox(ch), font.getlength(ch), bytes(mask)


def _reopen(raw, pages):
    """Compare decoded text, line positions and the shapes actually embedded."""
    try:
        reader = PdfReader(BytesIO(raw), strict=True)
        check(not reader.is_encrypted and len(reader.pages) == len(pages), _FAILED)
        check(set(reader.root_object) <= {"/Type", "/Pages", "/PageMode"}, _FAILED)
        options = dict(size=48, layout_engine=ImageFont.Layout.BASIC)
        source = ImageFont.truetype(BytesIO(_font()[1]), **options)
        subsets, checked = {}, set()
        for page, rows in zip(reader.pages, pages):
            check(tuple(page.mediabox) == tuple(page.cropbox) == (0, 0, *_LETTER)
                  and not page.rotation and not any(k in page for k in ("/Annots", "/A", "/AA")), _FAILED)
            expected = [s for s in rows if s]
            check(page.extract_text() == "".join(s + "\n" for s in expected), _FAILED)
            resources = page["/Resources"]["/Font"]
            check(len(resources) == 1, _FAILED)
            name, ref = next(iter(resources.items()))
            if ref.idnum not in subsets:
                font = ref.get_object()
                check(font["/Subtype"] == "/TrueType" and "/ToUnicode" in font, _FAILED)
                embedded = font["/FontDescriptor"]["/FontFile2"].get_data()
                # ReportLab's simple TrueType subset has a Mac Roman byte cmap.
                # Render those bytes directly, independent of the PDF text layer.
                subsets[ref.idnum] = ImageFont.truetype(BytesIO(embedded), encoding="armn", **options)
            subset = subsets[ref.idnum]
            positions, strings = [], []
            for args, op in page.get_contents().operations:
                if op == b"Tm":
                    positions.append(tuple(args))
                elif op == b"Tf":
                    check(tuple(args) == (name, _SIZE), _FAILED)
                elif op == b"Tj":
                    strings.append(args[0].original_bytes)
                elif op == b"cm":
                    check(tuple(args) == (1,0,0,1,0,0), _FAILED)
                else:
                    check(op in (b"BT", b"TL", b"T*", b"ET"), _FAILED)
            check(positions == [(1,0,0,1,_LEFT,_TOP-i*_LEADING) for i in range(len(rows))], _FAILED)
            for codes, line in zip(strings, expected, strict=True):
                for code, ch in zip(codes, line, strict=True):
                    key = (ref.idnum, code, ch)
                    if key not in checked:
                        original = _glyph(source, ch)
                        check(code and (ch == " " or any(original[2]))
                              and _glyph(subset, chr(code)) == original, _FAILED)
                        checked.add(key)
    except Exception:
        raise ValueError(_FAILED) from None


def build(content):
    """Build and reopen a plain-text copy entirely in memory."""
    with _LOCK:
        pages = _layout(content)
        raw = _render(pages)
        _reopen(raw, pages)
        return raw


def verify(raw, content):
    """Verify staged or published bytes against the entire original draft."""
    check(isinstance(raw, bytes) and 0 < len(raw) <= SIZES, _FAILED)
    with _LOCK:
        pages = _layout(content)
        # Reject overlays, extra objects, scripts and foreign PDFs before parsing.
        check(raw == _render(pages), _FAILED)
        _reopen(raw, pages)
        return len(pages)
