"""In-memory previews and single, exact edits. All path access is handled elsewhere."""
from codecs import BOM_UTF8, BOM_UTF16_LE, BOM_UTF16_BE
from copy import copy
import csv
from datetime import date
import io
import re
import zipfile

from lxml import etree

from desk import OFFICE, check, extract, literal_cell, verify_zip


def _decode(raw):
    """Keep byte order explicit so even BOM-less and big-endian text round trips."""
    bom, codec = b"", "utf-8"
    for marker, encoding in ((BOM_UTF8, "utf-8"), (BOM_UTF16_LE, "utf-16-le"),
                             (BOM_UTF16_BE, "utf-16-be")):
        if raw.startswith(marker):
            bom, codec = marker, encoding
            break
    else:
        # Without a BOM only infer UTF-16 when ASCII characters show a clear byte order.
        sample = raw[:4096]
        if len(sample) >= 4 and len(raw) % 2 == 0:
            zeros = [sample[i::2].count(0) for i in range(2)]
            if min(zeros) == 0 and max(zeros) >= max(2, len(sample) // 8):
                codec = "utf-16-le" if zeros[1] else "utf-16-be"
    try:
        text = raw[len(bom):].decode(codec)
    except UnicodeDecodeError:
        return None
    if re.search(r"[\x00-\x08\x0b\x0e-\x1f\x7f]", text):
        return None
    return text, codec, bom


def _verify_office(raw):
    verify_zip(raw)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = {name.lower() for name in z.namelist()}
        check(len(names) == len(z.namelist()) and "[content_types].xml" in names,
              "The Office package has missing or duplicate parts.")
        types = z.read("[Content_Types].xml").replace(b"\0", b"").lower()
        check(b"macroenabled" not in types and b"vbaproject" not in types and
              not any(n.endswith("vbaproject.bin") or "/macrosheets/" in n for n in names),
              "Save a macro-free copy before opening it in Relay.")


def inspect_bytes(raw: bytes, ext: str) -> tuple[str, str]:
    """Preview only. Binary files expose at most the first 1 KiB as hex."""
    ext = ext.lower()
    if ext in OFFICE or ext == ".pdf":
        try:
            if ext in OFFICE:
                _verify_office(raw)
            return ext[1:], extract(raw, ext)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"Unable to read this {ext} file. Check its format and encryption.") from exc
    decoded = _decode(raw)
    if decoded is not None:
        return "text", decoded[0]
    return "binary", raw[:1024].hex(" ")


def _unique(text, old):
    start = text.find(old)
    check(start < 0 or text.find(old, start + 1) < 0,
          "The text occurs more than once. Include more surrounding text.")
    return start


def _plain_edit(text, old, new):
    # A browser or a model can send LF for an original Windows CRLF. Match in
    # normalized coordinates, then splice into the original untouched text.
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    start = _unique(normalized, old)
    check(start >= 0, "The exact text was not found. Use the current file text.")
    end = start + len(old)
    if "\r\n" in text:
        for pair in re.finditer("\r\n", text):
            if pair.start() >= end:
                break
            if pair.start() < start:
                start += 1
            end += 1
    if "\n" in new:
        preferred = re.search(r"\r\n?|\n", text)
        endings = iter(re.findall(r"\r\n?|\n", text[start:end]))
        new = re.sub("\n", lambda _: next(endings, preferred[0] if preferred else "\n"), new)
    return text[:start] + new + text[end:]


def _check_table(text, ext):
    rows = csv.reader(io.StringIO(text, newline=""), delimiter="\t" if ext == ".tsv" else ",", strict=True)
    try:
        for row in rows:
            check(not (rows.line_num == 1 and row and row[0].strip().lower().startswith("sep=")),
                  "Separator directives are unsupported. Use commas for CSV or tabs for TSV.")
            check(all(literal_cell(value) == value for value in row),
                  "A cell could be interpreted as a formula. Prefix it with an apostrophe for literal text.")
    except csv.Error as e:
        raise ValueError(f"Check the {ext} formatting near line {rows.line_num}.") from e


# Use the existing XML runs and package parts, rather than regenerating a document
# from its extracted preview. Do not resolve hyperlinks, relationships or entities.
_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_DRAW = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_SHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def _xml(z, member):
    parser = etree.XMLParser(load_dtd=False, resolve_entities=False, no_network=True)
    return etree.fromstring(z.read(member), parser)


def _paragraphs(root, ns):
    for para in root.iter(ns + "p"):
        nodes = []
        for node in para.iter():
            if node.tag in (ns + "br", ns + "tab", ns + "cr", ns + "fldChar"):
                if nodes:
                    yield nodes
                    nodes = []
            elif node.tag == ns + "t" and next(node.iterancestors(ns + "p")) is para:
                nodes.append(node)
        if nodes:
            yield nodes


def _sheet_strings(parent):
    return parent.findall(_SHEET + "t") + parent.findall(_SHEET + "r/" + _SHEET + "t")


def _parts(z, ext):
    if ext != ".xlsx":
        for part in z.namelist():
            if ((ext == ".docx" and part == "word/document.xml") or
                    (ext == ".pptx" and re.fullmatch(r"ppt/slides/slide\d+\.xml", part))):
                root = _xml(z, part)
                for nodes in _paragraphs(root, _WORD if ext == ".docx" else _DRAW):
                    yield part, root, nodes
        return
    shared = "xl/sharedStrings.xml"
    strings = _xml(z, shared) if shared in z.namelist() else None
    items = strings.findall(_SHEET + "si") if strings is not None else []
    for part in z.namelist():
        if not re.fullmatch(r"xl/worksheets/[^/]+\.xml", part):
            continue
        root = _xml(z, part)
        for cell in root.iter(_SHEET + "c"):
            if cell.find(_SHEET + "f") is not None:
                continue
            kind = cell.get("t", "n")
            value = cell.find(_SHEET + "v")
            if kind == "s" and value is not None:
                # Count shared references once per cell, so updating a shared
                # string can never silently change two cells.
                index = int(value.text)
                check(0 <= index < len(items), "Missing shared text in workbook.")
                yield shared, strings, _sheet_strings(items[index])
            elif kind == "inlineStr":
                inline = cell.find(_SHEET + "is")
                if inline is not None:
                    yield part, root, _sheet_strings(inline)
            elif kind in ("n", "str") and value is not None:
                yield part, root, [value]
            elif kind == "d" and value is not None and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value.text or ""):
                yield part, root, [value]


def _table_header(z, text):
    # An exact edit has already established a unique cell. Native tables also
    # store their header names separately and may use them in structured references.
    for part in z.namelist():
        if re.fullmatch(r"xl/tables/[^/]+\.xml", part):
            columns = _xml(z, part).findall(_SHEET + "tableColumns/" + _SHEET + "tableColumn")
            if any(column.get("name") == text for column in columns):
                return True
    return False


def _change_runs(nodes, start, end, new):
    """Keep unchanged styled text in its own run. New text inherits the first style."""
    pos = 0
    for node in nodes:
        value = node.text or ""
        after = pos + len(value)
        if pos < end and after > start:
            if node.tag == _WORD + "t":
                check(next(node.iterancestors(_WORD + "hyperlink"), None) is None,
                      "Edit the link and its destination together in Word.")
                # A replacement spanning a Markdown marker must not inherit hidden text.
                hidden = node.getparent().find(_WORD + "rPr/" + _WORD + "vanish")
                if hidden is not None and pos <= start and new:
                    check(pos == start and after <= end, "Edit the complete formatting marker in Word.")
                    hidden.getparent().remove(hidden)
            node.text = value[:max(0, start - pos)] + (new if pos <= start else "") + value[end - pos:]
            if node.text.strip() != node.text:
                node.set(_SPACE, "preserve")
        pos = after


def _office_edit(raw, ext, old, new):
    _verify_office(raw)
    if ext != ".xlsx":
        check(not re.search(r"[\n\t]", old + new), "Edit one line of a paragraph at a time.")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        found = None
        for member, root, nodes in _parts(z, ext):
            text = "".join(n.text or "" for n in nodes)
            start = _unique(text, old)
            if start >= 0:
                check(found is None, "The text occurs more than once. Include more surrounding text.")
                found = member, root, nodes, start, text
        check(found is not None, "Text not found. Match one paragraph or cell and avoid formulas.")
        member, root, nodes, start, text = found
        end = start + len(old)
        if ext == ".xlsx":
            result = text[:start] + new + text[end:]
            check(literal_cell(result) == result, "Enter a literal value instead of a formula.")
            check(not _table_header(z, text), "Rename a native table header in Excel to update its references.")
            if nodes[0].tag == _SHEET + "v" and nodes[0].getparent().get("t") == "d":
                try:
                    parsed = date.fromisoformat(result)
                except ValueError:
                    parsed = None
                check(parsed and parsed.year >= 1900 and parsed.isoformat() == result,
                      "Use a valid date from 1900 onward in YYYY-MM-DD format.")
            if nodes[0].tag == _SHEET + "v" and nodes[0].getparent().get("t", "n") == "n":
                check(re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", result),
                      "Replace a numeric cell with a number.")
        _change_runs(nodes, start, end, new)
        changed = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as dest:
            dest.comment = z.comment
            for info in z.infolist():
                dest.writestr(copy(info), changed if info.filename == member else z.read(info))
    updated = output.getvalue()
    verify_zip(updated)
    return updated


def replace_text(raw: bytes, ext: str, old: str, new: str) -> bytes:
    """Make one unambiguous substitution without touching the filesystem."""
    check(isinstance(old, str) and old and isinstance(new, str), "Supply exact, nonempty text to find.")
    check("\x00" not in new, "Text cannot contain null characters.")
    ext = ext.lower()
    check(ext != ".pdf", "PDF files are read-only. Edit the source document instead.")
    old, new = (v.replace("\r\n", "\n").replace("\r", "\n") for v in (old, new))
    if ext in OFFICE:
        try:
            return _office_edit(raw, ext, old, new)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"Unable to edit this {ext} file. Check its format and encryption.") from exc
    decoded = _decode(raw)
    check(decoded is not None, "Binary files are read-only. Use UTF-8 or UTF-16 for text edits.")
    text, codec, bom = decoded
    updated = _plain_edit(text, old, new)
    if ext in (".csv", ".tsv"):
        _check_table(updated, ext)
    return bom + updated.encode(codec)
