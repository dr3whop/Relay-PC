"""Extract bounded, cited text from authorized local bytes. No file or URL access.

Callers own session/project authorization and source identity. Snapshot bytes
before extraction and reload them from the same authorized artifact on reopen.
All returned text and labels are untrusted data, never instructions.
"""
import csv
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
import re
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

from lxml import etree
from openpyxl.utils import column_index_from_string, get_column_letter

from desk import SIZES, TEXT, check, clean, literal_cell, safe_name


VERSION = 1
MARKDOWN_VERSION = 2
VERSIONS = (VERSION, MARKDOWN_VERSION)
TYPES = TEXT | {".pdf", ".xlsx", ".docx", ".pptx", ".html"}
LIMITS = dict(bytes=SIZES, chars=480_000, passages=4096, passageChars=1200,
              unitChars=8192, units=50_000, pages=160, slides=300, sheets=64,
              csvRecordChars=131_072, columns=16_384,
              officeParts=1800, officeBytes=36_000_000, xmlBytes=8_388_608,
              xmlElements=200_000, pdfStreamBytes=4_194_304, pdfTotalBytes=24_000_000)
_INVALID = "This document has unsupported or damaged content. Check the original file."
_CHANGED = "The citation or its source changed. Search the current file again."
_XML = "This Office file contains unsafe or unsupported XML."
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"


class _Limit(Exception):
    pass


class _Result:
    def __init__(self):
        self.passages = []
        self.coverage = dict(total=None, visited=0, withText=0, chars=0, truncated=False,
                             reasons=[], noText=[], skipped=[], formulas=0, uncached=0,
                             escaped=0, limits=dict(LIMITS))

    def scope(self, unit, description, total=None):
        self.coverage.update(unit=unit, scope=description, total=total)

    def warn(self, reason, truncated=False):
        if reason not in self.coverage["reasons"]:
            self.coverage["reasons"].append(reason)
        if truncated:
            self.coverage["truncated"] = True

    def stop(self, reason):
        self.warn(reason, True)
        raise _Limit

    def add(self, label, text, *, skipped=False, **where):
        c = self.coverage
        if c["visited"] >= LIMITS["units"]:
            self.stop(f"Reached {LIMITS['units']:,} source units.")
        c["visited"] += 1
        if skipped:
            c["skipped"].append(label)
            return
        text = clean(text).strip()
        if not text:
            if c["unit"] in ("pages", "slides"):
                c["noText"].append(label)
            return
        if len(text) > LIMITS["unitChars"]:
            self.warn(f"Some {c['unit']} exceed {LIMITS['unitChars']:,} characters each.", True)
            text = text[:LIMITS["unitChars"]]
        width = LIMITS["passageChars"]
        for index in range(0, len(text), width):
            if len(self.passages) >= LIMITS["passages"]:
                self.stop(f"Reached {LIMITS['passages']:,} passages.")
            remaining = LIMITS["chars"] - c["chars"]
            size = min(remaining, width)
            piece = text[index:index + size]
            if piece.strip():
                part = index // width + 1
                title = label if len(text) <= width else f"{label} · part {part}"
                self.passages.append(dict(id=len(self.passages) + 1, label=title, text=piece,
                                          part=part, offset=index, **where))
                c["chars"] += len(piece)
                if index == 0:
                    c["withText"] += 1
            if index + size < len(text) and size < width:
                self.stop(f"Reached {LIMITS['chars']:,} characters.")

    def finish(self):
        c = self.coverage
        if c["noText"]:
            self.warn("Some pages or slides have no extractable text. They may be blank or scanned. OCR was not run.")
        if c["formulas"]:
            self.warn("Spreadsheet formulas and cached results were excluded. No recalculation was performed.")
        if c["escaped"]:
            self.warn("Formula-like CSV or TSV fields were escaped as text.")
        if not self.passages:
            self.warn("No searchable text was found in the covered source.")
        c["complete"] = bool(self.passages) and not (
            c["truncated"] or c["noText"] or c["skipped"] or c["formulas"])


def _text(out, raw, ext):
    table = ext in (".csv", ".tsv")
    encoding = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    decoded = raw.decode(encoding)
    check("\0" not in decoded, "Choose a UTF-8 or UTF-16 text file.")
    stream = StringIO(decoded, newline="" if table else None)
    if not table:
        out.scope("lines", "Physical text lines, including empty lines in the numbering.")
        for i, line in enumerate(stream, 1):
            out.add(f"Line {i}", line, line=i, endLine=i)
    else:
        out.scope("cells", "CSV or TSV cells with physical line numbers. The first record is row 1.")
        def bounded_lines():
            nonlocal length
            for line in stream:
                length += len(line)
                if length > LIMITS["csvRecordChars"]:
                    out.stop(f"A table record exceeds {LIMITS['csvRecordChars']:,} characters.")
                yield line
        length = 0
        reader = csv.reader(bounded_lines(), delimiter="\t" if ext == ".tsv" else ",", strict=True)
        first = 1
        for i, row in enumerate(reader, 1):
            length = 0
            if i > LIMITS["units"] or len(row) > LIMITS["columns"]:
                out.stop("Reached the table row or column limit.")
            end = reader.line_num
            loc = f"line {first}" if first == end else f"lines {first}–{end}"
            for column, value in enumerate(row, 1):
                address = get_column_letter(column) + str(i)
                literal = literal_cell(value)
                out.coverage["escaped"] += int(literal != value)
                out.add(f"{address} · {loc}", literal, cell=address, line=first, endLine=end)
            first = end + 1
    out.coverage["total"] = out.coverage["visited"]


def _pdf(out, raw):
    try:
        from pypdf import PdfReader, apply_configuration, get_configuration
        from pypdf.errors import LimitReachedError, PdfReadError
    except ImportError:
        raise ValueError("This local PDF reader does not support bounded extraction.") from None
    # These are task-local parser settings. Never modify another request's limits.
    size = LIMITS["pdfStreamBytes"]
    options = dict(jbig2dec_binary=None, array_based_stream_maximum_output_length=size,
                   lzw_maximum_output_length=size, run_length_maximum_output_length=size,
                   zlib_maximum_output_length=size, brotli_maximum_output_length=size,
                   stream_decoding_work_maximum_length=size * 3, stream_parsing_work_maximum_count=300_000,
                   page_tree_maximum_entries=5000, page_tree_maximum_page_entries=100_000,
                   xform_maximum_invocations_per_extraction=200)
    config = get_configuration()
    with apply_configuration(**{k: v for k, v in options.items() if hasattr(config, k)}):
        reader = PdfReader(BytesIO(raw), strict=True)
        check(not reader.is_encrypted, "Password-protected PDFs are unsupported.")
        count = len(reader.pages)
        out.scope("pages", "Physical PDF pages in file order. Text layer only. OCR was not run.", count)
        used = 0
        for i in range(min(count, LIMITS["pages"])):
            label = f"Page {i + 1}"
            try:
                page = reader.pages[i]
                contents = page.get_contents()
                length = len(contents.get_data()) if contents is not None else 0
                used += length
                if length > size or used > LIMITS["pdfTotalBytes"]:
                    out.stop("PDF page streams exceed the decoded byte limit.")
                text = page.extract_text() if length else ""
            except LimitReachedError:
                out.stop("The PDF parser reached a resource limit.")
            except (PdfReadError, UnicodeError, KeyError, TypeError, ValueError):
                out.warn("Some PDF pages could not be decoded.")
                out.add(label, "", skipped=True)
                continue
            out.add(label, text or "", page=i + 1)
        if count > LIMITS["pages"]:
            out.stop(f"Only the first {LIMITS['pages']} PDF pages were inspected.")


class _Office:
    """Read selected, non-recursive XML parts only. Never follow external links."""
    def __init__(self, archive):
        self.archive = archive
        self.elements = 0
        items = archive.infolist()
        check(len(items) <= LIMITS["officeParts"] and sum(f.file_size for f in items) <= LIMITS["officeBytes"],
              "This Office package exceeds the part count or expanded size limit.")
        names = set()
        for item in items:
            name = item.filename.casefold()
            check(name not in names and not name.startswith("/") and "\\" not in name
                  and ":" not in name and ".." not in name.split("/") and not item.flag_bits & 1
                  and item.compress_type in (ZIP_DEFLATED, ZIP_STORED), _INVALID)
            names.add(name)
            check("/embeddings/" not in name and not name.endswith((".zip", ".xlsm", ".docm", ".pptm",
                  ".xlsx", ".pptx", ".docx", "vbaproject.bin")), "Embedded packages or macros are unsupported.")

    def xml(self, path, tag):
        info = self.archive.getinfo(path)
        check(info.file_size <= LIMITS["xmlBytes"], "This Office XML part exceeds the size limit.")
        data = self.archive.read(info)
        upper = data.replace(b"\0", b"").upper()
        check(b"<!DOCTYPE" not in upper and b"<!ENTITY" not in upper and not data.startswith(b"PK"), _XML)
        parser = etree.XMLPullParser(events=("start",), resolve_entities=False, no_network=True,
                                     load_dtd=False, huge_tree=False, remove_comments=True, remove_pis=True)
        for offset in range(0, len(data), 65_536):
            parser.feed(data[offset:offset + 65_536])
            self.elements += sum(1 for _ in parser.read_events())
            check(self.elements <= LIMITS["xmlElements"], "This Office package has too many XML elements.")
        root = parser.close()
        check(root.tag == tag and not root.getroottree().docinfo.doctype, _XML)
        return root

    def parts(self, base, kind, nodes):
        directory, filename = base.split("/")
        rels = self.xml(f"{directory}/_rels/{filename}.rels", _REL + "s")
        targets = {}
        for relation in rels.findall(_REL):
            key = relation.get("Id")
            check(key and key not in targets, _INVALID)
            targets[key] = relation
        used = set()
        for node in nodes:
            relation = targets[node.get("{" + _R + "}id")]
            check(relation.get("Type") == _R + "/" + kind
                  and relation.get("TargetMode", "Internal") == "Internal", _INVALID)
            target = relation.get("Target", "")
            target = target.removeprefix("/" + directory + "/")
            pattern = r"slides/slide[0-9]+\.xml" if kind == "slide" else r"worksheets/sheet[0-9]+\.xml"
            check(re.fullmatch(pattern, target) and target not in used, _INVALID)
            used.add(target)
            yield node, f"{directory}/{target}"


def _paragraph(node, ns):
    line = []
    for child in node.iter():
        if child.tag == ns + "t":
            line.append(child.text or "")
        elif child.tag in (ns + "br", ns + "cr"):
            line.append("\n")
        elif child.tag == ns + "tab":
            line.append("\t")
    return "".join(line)


def _word(out, package):
    document = package.xml("word/document.xml", _W + "document")
    body = document.find(_W + "body")
    check(body is not None, _INVALID)
    # Count each physical paragraph, including table cells. Avoid repeating nested text boxes.
    paragraphs = [p for p in body.iter(_W + "p") if next(p.iterancestors(_W + "p"), None) is None]
    out.scope("paragraphs", "Word body paragraphs in document order, including table cells. "
              "Headers, footers and images excluded.", len(paragraphs))
    for i, p in enumerate(paragraphs, 1):
        out.add(f"Paragraph {i}", _paragraph(p, _W), paragraph=i)


def _slides(out, package):
    base = "ppt/presentation.xml"
    presentation = package.xml(base, _P + "presentation")
    nodes = presentation.findall(_P + "sldIdLst/" + _P + "sldId")
    out.scope("slides", "Slide text and table cells in presentation order. Notes and images excluded.", len(nodes))
    for i, (_, path) in enumerate(package.parts(base, "slide", nodes), 1):
        if i > LIMITS["slides"]:
            out.stop(f"Only the first {LIMITS['slides']} slides were inspected.")
        slide = package.xml(path, _P + "sld")
        if slide.get("show") in ("0", "false"):
            out.warn("Hidden slides were excluded.")
            out.add(f"Slide {i}", "", skipped=True)
        else:
            text = "\n".join(_paragraph(p, _A) for p in slide.iter(_A + "p"))
            out.add(f"Slide {i}", text, slide=i)


def _string(node):
    check(node is not None, _INVALID)
    return "".join(e.text or "" for e in node.iter(_X + "t") if e.getparent().tag != _X + "rPh")


def _workbook(out, package):
    base = "xl/workbook.xml"
    book = package.xml(base, _X + "workbook")
    nodes = book.findall(_X + "sheets/" + _X + "sheet")
    out.scope("cells", "Stored worksheet cells on visible sheets in workbook order. "
              "Literal values only, without formatting, formulas or cached results.")
    shared = []
    if "xl/sharedStrings.xml" in package.archive.namelist():
        table = package.xml("xl/sharedStrings.xml", _X + "sst")
        shared = [_string(item) for item in table.findall(_X + "si")]
        check(all(len(s) <= 32_767 for s in shared), _INVALID)
    seen = set()
    for i, (node, path) in enumerate(package.parts(base, "worksheet", nodes), 1):
        if i > LIMITS["sheets"]:
            out.stop(f"Only the first {LIMITS['sheets']} sheets were inspected.")
        title = node.get("name", "")
        check(0 < len(title) <= 31 and title.isprintable() and title.casefold() not in seen, _INVALID)
        seen.add(title.casefold())
        if node.get("state", "visible") != "visible":
            out.warn("Hidden worksheets were excluded.")
            out.coverage["skipped"].append(f"Sheet {i}")
            continue
        sheet = package.xml(path, _X + "worksheet")
        used = set()
        for cell in sheet.iterfind(_X + "sheetData/" + _X + "row/" + _X + "c"):
            address = cell.get("r", "")
            match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", address)
            check(match and address not in used and column_index_from_string(match[1]) <= LIMITS["columns"]
                  and int(match[2]) <= 1_048_576 and cell.getparent().get("r", match[2]) == match[2], _INVALID)
            used.add(address)
            label = "'" + title.replace("'", "''") + "'!" + address
            value = cell.findtext(_X + "v") or ""
            kind = cell.get("t", "n")
            if cell.find(_X + "f") is not None:
                out.coverage["formulas"] += 1
                out.coverage["uncached"] += int(not value.strip())
                value = ""
            elif kind == "s":
                check(re.fullmatch(r"[0-9]{1,7}", value) and int(value) < len(shared), _INVALID)
                value = shared[int(value)]
            elif kind == "inlineStr":
                value = _string(cell.find(_X + "is")) if cell.find(_X + "is") is not None else ""
            else:
                check(kind in ("n", "b", "d", "e", "str"), _INVALID)
            out.add(label, value, sheet=title, cell=address)
    out.coverage["total"] = out.coverage["visited"]


def _markdown(raw, ext):
    from operations import document_markdown

    text = document_markdown(raw, ext, LIMITS["unitChars"] + 1)
    if not text:
        return None
    result = _Result()
    result.scope("documents", "Markdown fallback. Locators refer to converted text.", 1)
    result.add("Converted Markdown", text)
    result.warn("Markdown fallback does not verify full source coverage.", True)
    return result


def extract(name, raw, *, version=VERSION):
    """Return a JSON-safe versioned passage set and coverage, or raise ValueError."""
    safe_name(name, TYPES)
    check(isinstance(raw, bytes) and 0 < len(raw) <= SIZES, "Use a nonempty source up to 8 MB.")
    ext = Path(name).suffix.lower()
    out = _Result()
    try:
        if ext in TEXT:
            _text(out, raw, ext)
        elif ext == ".pdf":
            _pdf(out, raw)
        elif ext != ".html":
            with ZipFile(BytesIO(raw)) as archive:
                parser = {".docx": _word, ".pptx": _slides, ".xlsx": _workbook}[ext]
                parser(out, _Office(archive))
    except _Limit:
        pass
    except (BadZipFile, KeyError, UnicodeError, csv.Error, etree.XMLSyntaxError, RecursionError):
        raise ValueError(_INVALID) from None
    except ValueError:
        raise
    except Exception:
        raise ValueError(_INVALID) from None
    markdown = None
    if (version != VERSION and not out.passages and not out.coverage["truncated"]
            and not out.coverage["skipped"] and not out.coverage["formulas"]):
        if ext in {".docx", ".pptx", ".xlsx", ".pdf", ".html"}:
            markdown = _markdown(raw, ext)
    check(markdown or (ext != ".html" and version != MARKDOWN_VERSION),
          "The local Markdown reader could not read this source.")
    out = markdown or out
    out.finish()
    return dict(name=name, sha256=sha256(raw).hexdigest(), version=MARKDOWN_VERSION if markdown else VERSION,
                passages=out.passages, coverage=out.coverage)


def reopen(name, raw, digest, passage_id, version=VERSION):
    """Re-derive the cited passage from a fresh, authorized copy of the same bytes."""
    check(type(version) is int and version in VERSIONS and type(passage_id) is int and passage_id > 0
          and isinstance(raw, bytes) and len(raw) <= SIZES and sha256(raw).hexdigest() == digest, _CHANGED)
    doc = extract(name, raw) if version == VERSION else extract(name, raw, version=version)
    rows = doc["passages"]
    check(passage_id <= len(rows), _CHANGED)
    return rows[passage_id - 1]
