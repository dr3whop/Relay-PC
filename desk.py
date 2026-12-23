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
from http.client import HTTPConnection

from vision_images import IMAGE_TYPES, validate_image

TEXT = {".txt", ".md", ".csv", ".json", ".log", ".tsv"}
OFFICE = {".docx", ".xlsx", ".pptx"}
TYPES = TEXT | OFFICE | {".pdf"} | IMAGE_TYPES
SIZES = 8 * 1024 * 1024
OUT_TYPES = TEXT | OFFICE
APPS = ("Notepad", "Calculator", "Files folder")
NAME_LIMIT = 110  # Also enforced by the download endpoint.
CONTROL = re.compile(r'[\x00-\x1f\u202a-\u202e\u2066-\u2069\ud800-\udfff]')
PUNCTUATION = re.compile(r'[<>"|?*]')
BAD = re.compile(r'[\\/:]|' + CONTROL.pattern + '|' + PUNCTUATION.pattern)
RESERVED = re.compile(r'^(?:CON|PRN|NUL|AUX|CLOCK\$|CONIN\$|CONOUT\$|(?:LPT|COM)[0-9¹²³]) *[.]', re.I)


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
            return {"rows": used, "truncated": limit, "scope": "First sheet, row 1 headers, up to 50 columns and 10000 data rows. Numeric cells only, US separators. XLSX uses cached values.",
                    "columns": [{"name": n, "numbers": k, "sum": str(s) if k else None,
                                 "mean": str(round(s / k, 5)) if k else None}
                                 for n,k,s in zip(names, counts, sums)]}
        finally:
            rows.close()


def sheet_preview(raw, limit):
    """Label actual nonempty cells on the first sheet, retaining physical row numbers."""
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter
    wb=load_workbook(io.BytesIO(raw),read_only=True,data_only=True,keep_links=False)
    try:
        check(wb.worksheets,"No worksheet found.")
        sheet=wb.worksheets[0]
        values=[]
        used=0
        clipped=bool((sheet.max_column or 0)>50)
        for i,row in enumerate(sheet.iter_rows(values_only=True,max_col=min(50,sheet.max_column or 50)),1):
            if i>10001:
                clipped=True
                break
            cells={get_column_letter(j)+str(i):cell_str(value)
                   for j,value in enumerate(row,1) if value is not None}
            if not cells:
                continue
            line=json.dumps(cells,ensure_ascii=False)
            if used+len(line)+1>limit:
                clipped=True
                break
            values.append(line)
            used+=len(line)+1
        return dict(worksheet=sheet.title,preview="\n".join(values),preview_clipped=clipped)
    finally:
        wb.close()


def extract(raw, ext, cap=80000):
    if ext in TEXT:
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
        return clean("\n".join(s.text for slide in deck.slides for s in slide.shapes if s.has_text_frame))[:cap]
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


def make_file(name, body):
    ext = Path(name).suffix.lower()
    if ext in TEXT:
        return prepare_text(body, ext).encode("utf-8")
    body = clean(body.strip())
    check(body and len(body) <= 50000, "Use 1–50,000 characters per export.")
    stream = io.BytesIO()
    if ext == ".docx":
        from docx import Document
        doc = Document()
        check(len(body.splitlines()) <= 800, "Use no more than 800 lines per Word file.")
        for line in body.splitlines():
            if line.startswith("#"):
                level = len(line) - len(line.lstrip("#"))
                doc.add_heading(line.lstrip("# "), min(3, level - 1))
            elif line.startswith(("- ", "* ")):
                doc.add_paragraph(line[2:], style="List Bullet")
            else:
                doc.add_paragraph(line)
        doc.save(stream)
    elif ext == ".xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter
        book = Workbook()
        sheet = book.active
        sheet.title = "Report"
        sheet.freeze_panes = "A2"
        body = re.sub(r"^```(?:csv)?\s*|\s*```$", "", body.strip(), flags=re.I)
        data = list(csv.reader(io.StringIO(body)))
        check(data and len(data) <= 1000 and max(map(len,data)) <= 50, "Workbook limit is 1000 rows and 50 columns.")
        widths = {}
        for i,row in enumerate(data, 1):
            for j,val in enumerate(row, 1):
                val = val.strip()
                cell = sheet.cell(i,j)
                if i > 1 and re.fullmatch(r"-?(?:0|[1-9]\d*)(?:[.]\d+)?", val) and len(val)<16:
                    cell.value = float(val) if "." in val else int(val)
                else:
                    cell.value = val
                    cell.data_type = "s"
                if i == 1:
                    cell.font = Font(color="FFFFFF", bold=True)
                    cell.fill = PatternFill(fill_type="solid", fgColor="17564D")
                widths[j] = max(len(val), widths.get(j, 10))
        for j, width in widths.items():
            sheet.column_dimensions[get_column_letter(j)].width = min(60,width+4)
        sheet.auto_filter.ref = sheet.dimensions
        book.save(stream)
    elif ext == ".pptx":
        from pptx import Presentation
        from pptx.util import Pt, Inches
        from pptx.dml.color import RGBColor
        prs = Presentation()
        prs.slide_width = Inches(13.333)
        prs.slide_height = Inches(7.5)
        sections = [s.strip() for s in re.split(r"(?m)^\s*---\s*$", body) if s.strip()]
        check(1 <= len(sections) <= 30, "Decks need 1–30 slides.")
        for pos,sec in enumerate(sections):
            parts = [x.strip().lstrip("#*- ") for x in sec.splitlines() if x.strip()]
            slide = prs.slides.add_slide(prs.slide_layouts[6])
            def box(x,y,w,h,txt,pt,rgb,bold=False):
                frame = slide.shapes.add_textbox(*[Inches(k) for k in (x,y,w,h)]).text_frame
                frame.word_wrap=True
                frame.auto_size=None
                p = frame.paragraphs[0]
                p.text = txt
                p.font.size=Pt(pt)
                p.font.name="Calibri"
                p.font.bold=bold
                p.font.color.rgb=RGBColor.from_string(rgb)
            box(.7,.45,2,.42,f"{pos+1:02d} / {len(sections):02d}",14,"197365",True)
            box(.7,1.02,11.9,1.35,parts[0],33 if len(parts[0])<60 else 24,"17342F",True)
            rest = "\n\n".join("•   "+s for s in parts[1:])
            box(.75,2.4,11.8,4.7,rest,22 if len(rest)<420 and len(parts)<7 else 16,"23423F")
        prs.save(stream)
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


class Desk:
    def __init__(self, root):
        self.offline=os.getenv("RELAY_OFFLINE")=="1"
        self.root = Path(root)
        self.files = self.root / "Files"
        self.flows = self.root / "Workflows"
        for d in (self.root,self.files,self.flows):
            d.mkdir(parents=True, exist_ok=True)
            directory(d)

    def listing(self, flow=False):
        if flow and self.offline:
            return []
        items = []
        for p in directory(self.flows if flow else self.files).iterdir():
            try:
                safe_name(p.name, {".json"} if flow else TYPES)
                if regular(p):
                    a = p.stat()
                    items.append(dict(name=p.name, size=a.st_size, ts=a.st_mtime))
            except (OSError,ValueError):
                continue
        return sorted(items,key=lambda x:x["ts"],reverse=True)

    def read(self, name, flow=False):
        safe_name(name, {".json"} if flow else TYPES)
        p = directory(self.flows if flow else self.files) / name
        check(p.exists() and regular(p) and p.stat().st_size <= SIZES, "File is missing, linked or over 8 MB.")
        with p.open("rb") as src:
            b = src.read(SIZES + 1)
        check(len(b) <= SIZES, "File exceeds 8 MB.")
        if p.suffix.lower() in OFFICE:
            verify_zip(b)
        return b

    def store(self, name, content, upload=False):
        name = new_name(name, upload=True) if upload else safe_name(name, OUT_TYPES)
        check(0 < len(content) <= SIZES,"Use a nonempty file up to 8 MB.")
        if upload:
            ext = Path(name).suffix.lower()
            if ext in OFFICE:
                verify_zip(content)
            elif ext in IMAGE_TYPES:
                validate_image(content, ext)
            check(sum(f["size"] for f in self.listing())+len(content) <= 512*1024*1024,
                  "Move old files from the Relay Files folder before uploading more.")
        for n in range(200):
            candidate = numbered_name(name, n) if n else name
            p = directory(self.files) / candidate
            try:
                with p.open("xb") as dst:
                    dst.write(content)
                return candidate
            except FileExistsError:
                continue
        raise ValueError("Choose a different filename.")

    def flow_data(self, name, prompt):
        raw = self.read(name, True)
        data = json.loads(raw.decode("utf-8-sig"))
        check(isinstance(data,dict) and 0 < len(data) < 500, "Select a ComfyUI API workflow.")
        matches = []
        for k,v in data.items():
            check(isinstance(v,dict) and isinstance(v.get("inputs"),dict) and "class_type" in v,
                  "Use ComfyUI API-format JSON, not the editor canvas.")
            if v["class_type"] == "CLIPTextEncode" and v["inputs"].get("text") == "{{prompt}}":
                matches.append(k)
        check(len(matches)==1,"Set one CLIPTextEncode text to {{prompt}} in the trusted template.")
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

    def perform(self, plan):
        """Only called by explicit user approval. Never execute model-produced commands."""
        kind=plan["kind"]
        check(not self.offline or kind=="write_file","App launches and workflows are unavailable in offline mode.")
        name=plan["name"]
        if kind=="write_file":
            safe_name(name,OUT_TYPES)
            filename=self.store(name,make_file(name,plan["content"]))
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
            data,ver,node=self.flow_data(name,plan["content"])
            check(ver==plan["version"] and node==plan["node"],"The workflow changed. Please prepare a new job.")
            conn=HTTPConnection("127.0.0.1",int(os.environ.get("RELAY_COMFY_PORT","8188")),timeout=25)
            try:
                conn.request("POST","/prompt",json.dumps({"prompt":data}).encode(),{"Content-Type":"application/json"})
                res=conn.getresponse()
                buf=res.read(150000)
                check(res.status==200, "ComfyUI rejected the workflow. Check its nodes and models.")
                prompt_id=json.loads(buf).get("prompt_id")
                check(isinstance(prompt_id,str) and prompt_id,"No queue ID received. Check ComfyUI before resubmitting.")
                return "Queued in ComfyUI. Job ID "+prompt_id+". See the ComfyUI queue for progress and output.",None
            finally:
                conn.close()
        raise ValueError("Unsupported action.")
