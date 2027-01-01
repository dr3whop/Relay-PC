"""Constrained PC tools. All destinations and programs are fixed here."""
import ast
import csv
import hashlib
import io
import json
import math
import operator
import os
import re
import stat
import subprocess
import sys
import zipfile
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path
from typing import Callable, NamedTuple

from maker_assistant import PRINT_TYPES
from vision_images import IMAGE_TYPES, validate_image

TEXT = {".txt", ".md", ".csv", ".json", ".log", ".tsv"}
OFFICE = {".docx", ".xlsx", ".pptx"}
TYPES = TEXT | OFFICE | {".pdf", ".wav", ".mp3", ".stl", ".scad", ".zip", ".html", ".yaml", ".yml"} | IMAGE_TYPES | PRINT_TYPES
UTILITY_TYPES = {".txt", ".svg", ".stl", ".3mf", ".scad", ".wav", ".zip", ".html", ".json", ".md", ".yaml", ".jsonl", ".png"}
RENDER_TYPES = TYPES | UTILITY_TYPES | {".mp4"}
SIZES = 8 * 1024 * 1024
OUT_TYPES = TEXT | OFFICE
APPS = ("Notepad", "Calculator", "Files folder")
NAME_LIMIT = 110  # Also enforced by the download endpoint.
CONTROL = re.compile(r'[\x00-\x1f\u202a-\u202e\u2066-\u2069\ud800-\udfff]')
PUNCTUATION = re.compile(r'[<>"|?*]')
BAD = re.compile(r'[\\/:]|' + CONTROL.pattern + '|' + PUNCTUATION.pattern)
RESERVED = re.compile(r'^(?:CON|PRN|NUL|AUX|CLOCK\$|CONIN\$|CONOUT\$|(?:LPT|COM)[0-9¹²³]) *[.]', re.I)


# Output preference only. Tool selection and typed inputs stay independent.
_RAW_RESULT = re.compile(
    r"\b(?:as|in|return|show|give me|output)\s+(?:me\s+)?(?:the\s+)?(?:raw\s+)?json\b"
    r"|\braw\s+(?:json|code|script|source)\b"
    r"|\b(?:show|return|include|give me)\s+(?:me\s+)?(?:the\s+)?(?:source code|code|script)\s+"
    r"(?:inline|in (?:the )?chat)\b", re.I
)


def wants_raw_tool_result(prompt):
    request = re.split(r"(?m)^ {0,3}(?:~{3,}|\x60{3,})", prompt, maxsplit=1)[0]
    return bool(_RAW_RESULT.search(request))


def tool_result_markdown(value, prompt="", *, title=""):
    """Render structured results without changing API data or chained inputs."""
    if wants_raw_tool_result(prompt):
        return "~~~json\n" + json.dumps(value, indent=2, ensure_ascii=False) + "\n~~~"

    labels = {"gpus": "GPUs", "rss_bytes": "Resident memory", "pid": "Process ID",
              "captured_at_utc": "Sample time (UTC)", "vram_free_mib": "Driver-reported free VRAM"}
    units = (("_bytes", 1000 ** 3, " GB", 2), ("_mib", 1000 ** 3 / 1024 ** 2, " GB", 2),
             ("_percent", 1, "%", 0), ("_c", 1, " °C", 0))
    lines = [f"## {title}", ""] if title else []

    def literal(text):
        text = " ".join(str(text).split())
        if len(text) > 380:
            text = text[:377] + "…"
        return text.translate(str.maketrans({"*": "∗", "\x60": "′", "[": "［", "]": "］"}))

    def append(item, key="", depth=0):
        key = str(key)
        suffix = next((spec for spec in units if key.endswith(spec[0])), None)
        stem = key.removesuffix(suffix[0]) if suffix else key
        label = labels.get(key) or " ".join(
            part.upper() if part in {"cpu", "gpu", "ram", "vram", "url", "id"} else part
            for part in literal(stem).replace("_", " ").split())
        label = label[:1].upper() + label[1:]
        prefix = "  " * depth + "- "
        if isinstance(item, (dict, list, tuple)) and item and depth < 5:
            if label:
                lines.append(f"{prefix}**{label}**")
            children = item.items() if isinstance(item, dict) else (
                (f"Item {index}" if isinstance(child, (dict, list, tuple)) else "", child)
                for index, child in enumerate(item, 1))
            for child_key, child in children:
                if len(lines) >= 160:
                    break
                append(child, child_key, depth + bool(label))
            return
        if item is None:
            detail = "Unavailable"
        elif isinstance(item, bool):
            detail = "Yes" if item else "No"
        elif isinstance(item, (dict, list, tuple)):
            detail = f"{len(item)} entries" if item else "None reported"
        elif suffix and isinstance(item, (float, int)):
            _, scale, unit, precision = suffix
            detail = f"{item / scale:.{precision}f}".removesuffix(".00") + unit
        else:
            detail = literal(item) or "None reported"
        lines.append(f"{prefix}**{label}** · {detail}" if label else prefix + detail)

    append(value)
    if len(lines) >= 160:
        lines.extend(("", "Additional details were omitted from this summary."))
    return "\n".join(lines)


_TOOL_FENCE = re.compile(
    r"^ {0,3}(?P<fence>\x60{3,}|~{3,})(?P<language>[a-zA-Z0-9_+.#-]*)[ \t]*\r?\n"
    r"(?P<body>.*?)^ {0,3}(?P=fence)[ \t]*(?:\r?\n|$)", re.M | re.S
)
_TOOL_CODE = frozenset(
    "bash bat c c++ cmd cpp csharp cs go html java javascript js json mermaid php "
    "powershell ps1 py python rb ruby rust scad sh sql ts typescript xml yaml yml zsh".split()
)
_BARE_SCRIPT = re.compile(
    r"(?m)^\s*(?:#![^\r\n]+|<\?(?:php|xml)\b|<!doctype html\b|"
    r"(?:const|let|var)\s+[\w$]+\s*=|(?:async\s+)?function\s+[\w$]+\s*\(|"
    r"\$\w+\s*=|(?:SELECT|INSERT INTO|UPDATE|DELETE FROM)\s+.+;\s*$)", re.I
)


def _structured_tool_text(text):
    if len(text) > 100_000 or not text.startswith(("{", "[")):
        return None
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        try:
            value = ast.literal_eval(text)
        except (ValueError, SyntaxError, RecursionError):
            return None
    return value if isinstance(value, (dict, list)) else None


def present_tool_result(answer, prompt):
    """Translate a tool result at chat delivery, leaving the handoff value intact."""
    value = getattr(answer, "value", answer)
    if isinstance(value, (dict, list, tuple)):
        return tool_result_markdown(value, prompt, title="Tool results"), None
    if wants_raw_tool_result(prompt):
        return answer, None
    source = answer.strip()
    structured = _structured_tool_text(source)
    if structured is not None:
        return tool_result_markdown(structured, title="Tool results"), None
    scripts = []

    def replace_fence(match):
        language, body = match["language"].casefold(), match["body"].strip("\r\n")
        if language in {"", "json"}:
            structured = _structured_tool_text(body.lstrip())
            if structured is not None:
                return tool_result_markdown(structured, title="Tool results") + "\n\n"
        if body and (language in _TOOL_CODE or _looks_like_script(body)):
            scripts.append(body)
            return ""
        return match[0]

    summary = _TOOL_FENCE.sub(replace_fence, answer).strip()
    if not scripts and summary == source and _looks_like_script(source):
        scripts.append(source)
        summary = ""
    if not scripts:
        return (summary if summary != source else answer), None
    if not summary:
        summary = "The tool provided source text."
    content = "\n\n".join(scripts).encode("utf-8")
    if len(content) > SIZES:
        return summary + "\n\nThe source text exceeds Relay's file size limit.", None
    return summary + "\n\nDownload the source as a text file.", ("Relay-tool-source.txt", content)


def _looks_like_script(text):
    if _BARE_SCRIPT.match(text):
        return True
    if len(text) > 100_000 or not text:
        return False
    try:
        body = ast.parse(text).body
    except (ValueError, SyntaxError, RecursionError):
        return False
    return any(isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Import, ast.ImportFrom,
                                 ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.With,
                                 ast.For, ast.While, ast.Try, ast.If))
               or isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
               for node in body)


def check(condition, message):
    if not condition:
        raise ValueError(message)


def safe_name(name, extensions):
    """Check an exact leaf name. Never redirect reads or approved writes."""
    check(isinstance(name, str) and name.strip(), "Please provide a filename.")
    check(len(name) <= NAME_LIMIT, f"Use at most {NAME_LIMIT} characters for the filename.")
    check(not re.search(r'[\\/:]', name), "Use a filename without folders, drive letters or streams.")
    check(not BAD.search(name),
          'Remove control characters and the Windows filename characters < > " | ? *.')
    check(not name.startswith(".") and name.strip(" .") == name,
          "Remove spaces and dots from the beginning and end of the filename.")
    check(not RESERVED.match(name), "Windows reserves this filename. Choose a different name.")
    ext = Path(name).suffix.lower()
    if ext not in extensions:
        reason = f"Unsupported file type {ext[:24]}." if ext else "The filename needs an extension."
        action = "Relay can create" if extensions == OUT_TYPES else "Relay accepts"
        raise ValueError(f"{reason} {action} {', '.join(sorted(extensions))}.")
    return name


def numbered_name(name, n=0):
    """Keep the extension and collision number intact when shortening a name."""
    path = Path(name)
    tail = (f" ({n})" if n else "") + path.suffix
    stem = path.stem[:NAME_LIMIT - len(tail)]
    if os.name != "nt":  # Most POSIX filesystems also cap UTF-8 filenames at 255 bytes.
        stem = stem.encode()[:255 - len(tail.encode())].decode(errors="ignore")
    return stem.rstrip(" .") + tail


def new_name(name, *, upload):
    """Normalize new names before showing an attachment or an approval request."""
    if not upload and (name is None or name == ""):
        name = "Relay"
    check(isinstance(name, str) and not CONTROL.search(name),
          "Provide a filename without control or text direction characters.")
    name = name.strip()
    if not upload:
        # Suggested output locations are ignored. Only use the final label.
        if len(name) >= 2 and name[0] == name[-1] and name[0] in "\"'\x60":
            name = name[1:-1].strip()
        path = name.replace("\\", "/")
        check(not path.startswith("//") and ".." not in path.split("/") and "://" not in path,
              "Use just a filename. Relay saves files in Relay Files.")
        name = path.rsplit("/", 1)[-1].strip()
    check(name and not name.startswith(".") and "/" not in name and "\\" not in name
          and not re.match(r"^[A-Za-z]:", name),
          "Use a filename without folders or a leading dot.")
    # Clean punctuation in titles and times. Refuse alternate data streams.
    name = re.sub(r'(?<=\d):(?=\d{2}\b)|:(?= )', "-", name)
    check(":" not in name, "Remove drive letters and colons from the filename.")
    name = PUNCTUATION.sub("_", name).rstrip(" .")
    ext = Path(name).suffix
    if not upload:
        aliases = {".doc": ".docx", ".xls": ".xlsx", ".ppt": ".pptx", ".markdown": ".md", ".text": ".txt"}
        name = Path(name).stem + aliases.get(ext.lower(), ext or ".txt")
    extensions = TYPES if upload else OUT_TYPES
    if Path(name).suffix.lower() in extensions:
        name = numbered_name(name)
    return safe_name(name, extensions)


def regular(p):
    a = p.lstat()
    return stat.S_ISREG(a.st_mode) and not getattr(a, "st_file_attributes", 0) & 1024


def directory(p):
    a = p.lstat()
    check(stat.S_ISDIR(a.st_mode) and not getattr(a, "st_file_attributes", 0) & 1024,
          "Relay folders must be local directories without junctions or links.")
    return p


def cell_str(x):
    return "" if x is None else str(x)


def clean(s):
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', s)


def as_text(b):
    return b.decode("utf-16") if b[:2] in (b"\xff\xfe", b"\xfe\xff") else b.decode("utf-8-sig", "replace")


def verify_zip(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        infos = z.infolist()
        check(len(infos) <= 1800 and sum(i.file_size for i in infos) <= 36_000_000,
              "Office file expands beyond the size limit.")
        for i in infos:
            check(not i.flag_bits & 1, "Password protected document.")
            if i.filename.lower().endswith((".xml", ".rels")):
                content = z.read(i).replace(b"\x00", b"").upper()
                check(b"<!DOCTYPE" not in content and b"<!ENTITY" not in content,
                      "Unsupported XML declarations.")


def rows_of(raw, ext):
    if ext in {".csv", ".tsv"}:
        data = csv.reader(io.StringIO(as_text(raw)), delimiter="\t" if ext == ".tsv" else ",")
        for row in data:
            yield row[:50]
    elif ext == ".xlsx":
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
        try:
            if not wb.worksheets:
                return
            sheet = wb.worksheets[0]
            for row in sheet.iter_rows(values_only=True, max_col=min(50, sheet.max_column or 50)):
                yield [cell_str(cell) for cell in row]
        finally:
            wb.close()
    else:
        raise ValueError("Select a CSV, TSV or XLSX for table calculations.")


def table_summary(raw, ext):
    """Compute with Decimal, not generated code. Treat only literal numeric cells as numeric."""
    with localcontext() as c:
        c.prec = 64
        rows = rows_of(raw, ext)
        try:
            names = [x[:96] for x in next(rows, [])]
            check(names, "The table has no header row.")
            sums = [Decimal(0)] * len(names)
            counts = [0] * len(names)
            used = 0
            limit = False
            for i, row in enumerate(rows):
                if i == 10000:
                    limit = True
                    break
                if not any(v.strip() for v in row):
                    continue
                used += 1
                for j, val in enumerate(row[:len(names)]):
                    val = val.strip()
                    if len(val) > 44 or not re.fullmatch(r'[+-]?\$?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?', val):
                        continue
                    try:
                        x = Decimal(val.replace("$","").replace(",",""))
                    except InvalidOperation:
                        continue
                    sums[j] += x
                    counts[j] += 1
            summary = {"rows": used, "truncated": limit, "scope": "First sheet, row 1 headers, up to 50 columns and 10000 data rows. Numeric cells only, US separators. XLSX uses cached values.",
                    "columns": [{"name": n, "numbers": k, "sum": str(s) if k else None,
                                 "mean": str(round(s / k, 5)) if k else None}
                                 for n,k,s in zip(names, counts, sums)]}
            if (not limit and 0 < used <= 32 and ext in (".csv", ".xlsx")
                    and names == ["Part", "Planned_g", "Used_g"]):
                # Attach verified row differences and distinct denominators as
                # reference data instead of relying on the model to redo math.
                # The strict print-log parser rejects cached/formula cells,
                # malformed rows, clipped inputs and other unsupported layouts.
                from workbook import print_log_row_summary
                checked = print_log_row_summary(raw, ext)
                if checked is not None:
                    summary["checked_print_log"] = checked
            return summary
        finally:
            rows.close()


def sheet_preview(raw, limit):
    """Label stored cells in the first sheet and distinguish formulas from blanks."""
    from contextlib import closing
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    with (closing(load_workbook(io.BytesIO(raw),read_only=True,data_only=False,keep_links=False)) as formulas,
          closing(load_workbook(io.BytesIO(raw),read_only=True,data_only=True,keep_links=False)) as cached):
        check(formulas.worksheets,"No worksheet found.")
        sheet=formulas.worksheets[0]
        values=[]
        first_row_cells=[]
        used=0
        width=min(50,sheet.max_column or 50)
        clipped=bool((sheet.max_column or 0)>50)
        source_rows=sheet.iter_rows(max_col=width)
        cached_rows=cached.worksheets[0].iter_rows(max_col=width,values_only=True)
        for i,(row,cache) in enumerate(zip(source_rows,cached_rows),1):
            if i>10001:
                clipped=True
                break
            cells={}
            for j,(cell,value) in enumerate(zip(row,cache),1):
                if cell.value is None:
                    continue
                address=get_column_letter(j)+str(i)
                if cell.data_type=="f":
                    formula=cell.value if isinstance(cell.value,str) else getattr(cell.value,"text",None)
                    cells[address]={"formula":formula,"cached_value":cell_str(value) if value is not None else None,
                                    "status":"cached" if value is not None else "uncached"}
                else:
                    cells[address]=cell_str(cell.value)
            if not cells:
                continue
            line=json.dumps(cells,ensure_ascii=False)
            if used+len(line)+1>limit:
                clipped=True
                break
            values.append(line)
            if not first_row_cells:
                first_row_cells = list(cells)
            used+=len(line)+1
        first_row_range = ":".join((first_row_cells[0], first_row_cells[-1])) if first_row_cells else None
        return dict(worksheet=sheet.title, worksheet_count=len(formulas.worksheets), first_row_range=first_row_range,
                    preview="\n".join(values), preview_clipped=clipped)


def extract(raw, ext, cap=80000):
    if ext in TEXT or ext in (".yaml", ".yml"):
        return clean(as_text(raw))[:cap]
    if ext == ".pdf":
        from pypdf import PdfReader
        pdf = PdfReader(io.BytesIO(raw))
        check(not pdf.is_encrypted, "Password protected PDF.")
        pieces = []
        for page in pdf.pages[:40]:
            pieces.append(page.extract_text() or "")
            if sum(map(len, pieces)) >= cap:
                break
        check(any(x.strip() for x in pieces), "No text layer found. Use a text PDF or paste the text.")
        return clean("\n".join(pieces))[:cap]
    if ext == ".xlsx":
        lines = []
        total = 0
        for i,row in enumerate(rows_of(raw, ext)):
            line = " | ".join(row)
            lines.append(line)
            total += len(line)
            if total >= cap or i >= 10000:
                break
        return clean("\n".join(lines))[:cap]
    if ext == ".docx":
        from docx import Document
        f = Document(io.BytesIO(raw))
        lines = [p.text for p in f.paragraphs]
        for t in f.tables:
            lines += [" | ".join(c.text for c in row.cells) for row in t.rows[:300]]
        return clean("\n".join(lines))[:cap]
    if ext == ".pptx":
        from pptx import Presentation
        deck = Presentation(io.BytesIO(raw))
        lines = []
        for slide in deck.slides:
            for shape in slide.shapes:
                if shape.has_text_frame:
                    lines.append(shape.text)
                elif shape.has_table:
                    lines.extend(" | ".join(cell.text for cell in row.cells) for row in shape.table.rows)
                elif shape.has_chart:
                    # Read the display cache as text. Never load external data
                    # or expand sparse point counts from uploaded workbooks.
                    chart = shape.chart
                    lines.extend(node.text for node in chart._chartSpace.xpath(".//c:v") if node.text)
            if slide.has_notes_slide:
                frame=slide.notes_slide.notes_text_frame
                if frame and frame.text:
                    lines.append(frame.text)
        return clean("\n".join(lines))[:cap]
    raise ValueError("Unsupported file type.")


def literal_cell(value):
    """Store formula-like CSV and TSV cells as literal text, including headers."""
    clean_value = re.sub(r"^[\s\ufeff\u200b]+", "", value)
    if clean_value.startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        if not re.fullmatch(r"[+-](?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", clean_value.rstrip()):
            return "'" + value
    return value


def prepare_text(body, ext):
    """Validate and prepare the same text for both the review and the file."""
    check(ext in TEXT, "Choose a supported text format.")
    check(isinstance(body, str) and body.strip() and len(body) <= 50000,
          "Use 1–50,000 characters per export.")
    if ext == ".json":
        def bad_constant(value):
            raise ValueError(f"{value} is not a valid JSON value.")
        try:
            json.loads(body, parse_constant=bad_constant)
        except json.JSONDecodeError as e:
            raise ValueError(f"Invalid JSON at line {e.lineno}, column {e.colno}. {e.msg}.") from e
        except RecursionError as e:
            raise ValueError("The JSON has too many nested levels.") from e
        return body
    body = clean(body)
    check(body.strip(), "The file needs some text.")
    if ext in (".csv", ".tsv"):
        sep = "\t" if ext == ".tsv" else ","
        source = io.StringIO(body.removeprefix("\ufeff"), newline="")
        rows = csv.reader(source, delimiter=sep, strict=True)
        output = io.StringIO(newline="")
        writer = csv.writer(output, delimiter=sep)
        try:
            for row in rows:
                if rows.line_num == 1 and row:
                    check(not row[0].strip().lower().startswith("sep="),
                          "Remove the separator directive. Use commas for CSV or tabs for TSV.")
                writer.writerow(literal_cell(cell) for cell in row)
        except csv.Error as e:
            raise ValueError(f"Check the {ext} formatting near line {rows.line_num}.") from e
        body = output.getvalue()
        check(0 < len(body) <= 50000, "Use 1–50,000 characters in the formatted table.")
    return body


def slide_sections(body):
    return [s.strip() for s in re.split(r"(?m)^\s*---\s*$", body) if s.strip()]


def make_file(name, body, *, pictures=(), sources=(), literal_links=()):
    ext = Path(name).suffix.lower()
    if ext in TEXT:
        return prepare_text(body, ext).encode("utf-8")
    body = clean(body.strip())
    check(body and len(body) <= 50000, "Use 1–50,000 characters per export.")
    stream = io.BytesIO()
    if ext == ".docx":
        from paper_export import write_docx
        lines = body.splitlines()
        check(len(lines) <= 800, "Use no more than 800 lines per Word file.")
        write_docx(stream, lines)
    elif ext == ".xlsx":
        from spreadsheet_export import write_xlsx
        write_xlsx(stream, body)
    elif ext == ".pptx":
        from presentation_export import write_pptx
        write_pptx(stream, body, pictures, sources, literal_links=literal_links)
    else:
        raise ValueError("Unsupported output type.")
    return stream.getvalue()


def calculate(expr):
    check(isinstance(expr,str) and len(expr) <= 200, "Use a short arithmetic expression.")
    funcs = {ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.Div:operator.truediv,
             ast.Mod:operator.mod,ast.FloorDiv:operator.floordiv,ast.Pow:operator.pow}
    def calc(n):
        if isinstance(n,ast.Constant) and type(n.value) in (int,float):
            result = n.value
        elif isinstance(n,ast.UnaryOp) and type(n.op) in (ast.UAdd,ast.USub):
            result = calc(n.operand) * (-1 if type(n.op)==ast.USub else 1)
        elif isinstance(n,ast.BinOp) and type(n.op) in funcs:
            a,b = calc(n.left),calc(n.right)
            if type(n.op)==ast.Pow:
                check(abs(b)<=10 and int(b)==b,"Use integer exponents up to 10.")
            result=funcs[type(n.op)](a,b)
        else:
            raise ValueError("Only numbers, parentheses and arithmetic operators are supported.")
        check(abs(result)<=1e24 and math.isfinite(result), "Number out of bounds.")
        return result
    return calc(ast.parse(expr.strip(),mode="eval").body)


class VerifiedFileSave(NamedTuple):
    filename: str
    sha256: str


class UnconfirmedFileSave(ValueError):
    def __init__(self):
        super().__init__("The saved file could not be verified. Check Relay Files before trying again.")


class Desk:
    def __init__(self, root):
        self.offline=os.getenv("RELAY_OFFLINE")=="1"
        self.root = Path(root)
        self.files = self.root / "Files"
        self.flows = self.root / "Workflows"
        for d in (self.root,self.files,self.flows):
            d.mkdir(parents=True, exist_ok=True)
            directory(d)

    def tray_hotkey(self):
        from spotlight_bar import hotkey

        return hotkey()

    def mcp_config(self):
        """The active profile owns the bridge configuration and approved server list."""
        from mcp_bridge import CONFIG_NAME

        return self.root / CONFIG_NAME

    def listing(self, flow=False):
        if flow and self.offline:
            return []
        items = []
        for p in directory(self.flows if flow else self.files).iterdir():
            try:
                safe_name(p.name, {".json"} if flow else RENDER_TYPES)
                if regular(p):
                    a = p.stat()
                    items.append(dict(name=p.name, size=a.st_size, ts=a.st_mtime))
            except (OSError,ValueError):
                continue
        return sorted(items,key=lambda x:x["ts"],reverse=True)

    def read(self, name, flow=False):
        safe_name(name, {".json"} if flow else RENDER_TYPES)
        p = directory(self.flows if flow else self.files) / name
        check(p.exists() and regular(p) and p.stat().st_size <= SIZES, "File is missing, linked or over 8 MB.")
        with p.open("rb") as src:
            b = src.read(SIZES + 1)
        check(len(b) <= SIZES, "File exceeds 8 MB.")
        if p.suffix.lower() in OFFICE:
            verify_zip(b)
        return b

    def store(self, name, content, upload=False, *, utility=False, verify_write=False):
        if utility:
            name = safe_name(name, UTILITY_TYPES)
        else:
            name = new_name(name, upload=True) if upload else safe_name(name, OUT_TYPES)
        check(0 < len(content) <= SIZES,"Use a nonempty file up to 8 MB.")
        if upload:
            ext = Path(name).suffix.lower()
            if ext in OFFICE:
                verify_zip(content)
            elif ext in IMAGE_TYPES:
                validate_image(content, ext)
            elif ext == ".wav":
                from movie_edit import validate_wav
                validate_wav(content)
            check(sum(f["size"] for f in self.listing())+len(content) <= 512*1024*1024,
                  "Move old files from the Relay Files folder before uploading more.")
        if utility and Path(name).suffix.lower() == ".png":
            validate_image(content, ".png")
        for n in range(200):
            candidate = numbered_name(name, n) if n else name
            p = directory(self.files) / candidate
            try:
                dst = p.open("xb")
            except FileExistsError:
                continue
            try:
                with dst:
                    dst.write(content)
            except OSError:
                if verify_write:
                    raise UnconfirmedFileSave() from None
                raise
            return candidate
        raise ValueError("Choose a different filename.")

    def store_verified(self, name, content, *, upload=False):
        """Reopen a new copy before the caller acknowledges or registers it."""
        saved = self.store(name, content, upload, verify_write=True)
        try:
            matches = self.read(saved) == content
        except (OSError, ValueError, zipfile.BadZipFile):
            raise UnconfirmedFileSave() from None
        if not matches:
            raise UnconfirmedFileSave()
        return saved

    def flow_data(self, name, prompt):
        raw = self.read(name, True)
        data = json.loads(raw.decode("utf-8-sig"))
        check(isinstance(data,dict) and 0 < len(data) < 500, "Select a ComfyUI API workflow.")
        matches = []
        for k,v in data.items():
            check(isinstance(v,dict) and isinstance(v.get("inputs"),dict) and "class_type" in v,
                  "Use ComfyUI API-format JSON, not the editor canvas.")
            if v["class_type"] in ("CLIPTextEncode","TextOverlay") and v["inputs"].get("text") == "{{prompt}}":
                matches.append(k)
        check(len(matches)==1,"Set one CLIPTextEncode or TextOverlay text to {{prompt}} in the trusted template.")
        data[matches[0]]["inputs"]["text"]=prompt
        return data,hashlib.sha256(raw).hexdigest(),matches[0]

    def proposal(self, kind, args):
        check(not self.offline or kind=="write_file","App launches and workflows are unavailable in offline mode.")
        check(isinstance(args,dict), "Missing tool arguments.")
        if kind=="write_file":
            name=new_name(args.get("name"), upload=False)
            body=args.get("content")
            check(isinstance(body,str) and 0<len(body.strip())<=50000,"Empty or oversize content.")
            ext=Path(name).suffix.lower()
            if ext in TEXT:
                body=prepare_text(body, ext)
            return dict(kind=kind,name=name,content=body)
        if kind=="open_app":
            app=args.get("app")
            check(app in APPS, "Only allowlisted applications can open.")
            return dict(kind=kind,name=app,content="Launch "+app+" on the Windows desktop. No additional arguments.")
        if kind=="comfy":
            prompt=args.get("prompt")
            check(isinstance(prompt,str) and 0<len(prompt.strip())<=8000,"Use a prompt under 8,000 characters.")
            name=args.get("workflow")
            _,version,node=self.flow_data(name,prompt)
            return dict(kind=kind,name=name,content=prompt,version=version,node=node)
        raise ValueError("Unsupported PC action.")

    def perform(self, plan, *, literal_links=(),
                on_verified_save: Callable[[VerifiedFileSave], None] | None = None):
        """Perform an approved action. Never execute model-produced commands."""
        kind=plan["kind"]
        check(not self.offline or kind=="write_file","App launches and workflows are unavailable in offline mode.")
        name=plan["name"]
        if kind=="write_file":
            safe_name(name,OUT_TYPES)
            if literal_links:
                from document_operations import _verify

                raw=make_file(name,plan["content"],literal_links=literal_links)
                _verify(raw,"pptx",plan["content"],literal_links=literal_links)
            else:
                raw=make_file(name,plan["content"])
            filename=self.store_verified(name,raw)
            if on_verified_save is not None:
                on_verified_save(VerifiedFileSave(filename, hashlib.sha256(raw).hexdigest()))
            return "Created "+filename+" in Relay Files.",filename
        if kind=="open_app":
            check(sys.platform=="win32" and name in APPS, "This action is available on Windows only.")
            if name=="Files folder":
                os.startfile(str(directory(self.files)))
            else:
                program=Path(os.environ["SystemRoot"])/"System32"/{"Notepad":"notepad.exe","Calculator":"calc.exe"}[name]
                subprocess.Popen([str(program)], cwd=str(program.parent), close_fds=True)
            return "Sent a launch request for "+name+" to Windows.",None
        if kind=="comfy":
            raise ValueError("Use the approved render queue so Relay can verify the image.")
        raise ValueError("Unsupported action.")
