"""Reconcile explicit quantity ranges and stage a separate, editable XLSX.

Inputs and outputs are bytes. The caller owns project access, revision checks
before publication, exclusive storage and receipt persistence. No formula runs.
"""
from contextlib import contextmanager
import csv
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.chart.data_source import AxDataSource, StrRef
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter as letter, column_index_from_string as column

from desk import SIZES, safe_name, verify_zip
from workbook import _xlsx_bytes
from workbook_analysis import IDENTIFIER, findings_rows, profile_columns


VERSION = 1
INSIGHTS_VERSION = 2
LIMITS = dict(bytes=SIZES, sheets=24, sourceCells=80_000, ranges=8, width=32, rows=2000, chartRows=24)
_X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_ROLES = {"planned": {"planned", "plan", "target", "budget", "estimated"},
          "used": {"used", "actual", "spent", "measured"}}
_UNITS = {
    "g": ("g", "gram", "grams"), "kg": ("kg", "kilogram", "kilograms"), "mg": ("mg",),
    "m": ("m",), "cm": ("cm",), "mm": ("mm",), "L": ("l", "litre", "liter"), "mL": ("ml",),
    "h": ("h", "hr", "hours"), "min": ("min", "minutes"), "s": ("s", "seconds"),
    "USD": ("usd",), "EUR": ("eur",), "units": ("units", "unit", "count", "pieces"),
}
_SOURCE = "Choose a readable, supported CSV, TSV or XLSX file up to 8 MB."
_STALE = "The source changed. Check the current workbook and select the ranges again."
_FAILED = "The saved table or chart does not match the checked report."


class _Invalid(ValueError):
    pass


def _check(ok, message):
    if not ok:
        raise _Invalid(message)


def _cell_ref(address):
    match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", address)
    _check(match and column(match[1]) <= 16_384 and int(match[2]) <= 1_048_576, "Invalid cell reference.")
    return column(match[1]), int(match[2])


def _bounds(ref):
    _check(isinstance(ref, str) and ref.count(":") == 1, "Select a rectangular range such as A1:C4.")
    start, end = ref.split(":")
    left, top = _cell_ref(start)
    right, bottom = _cell_ref(end)
    _check(left <= right and top <= bottom, "Select the range from top left to bottom right.")
    return left, top, right, bottom


def _overlap(a, b):
    return max(a[0], b[0]) <= min(a[2], b[2]) and max(a[1], b[1]) <= min(a[3], b[3])


@dataclass
class _Table:
    name: str
    sheet: object = None
    cells: dict = field(default_factory=dict)
    excluded: list = field(default_factory=list)
    formulas: int = 0
    uncached: int = 0

    def description(self):
        first, top, last, bottom = 16_385, 1_048_577, 0, 0
        for address in self.cells:
            col, row = _cell_ref(address)
            first, top, last, bottom = min(first, col), min(top, row), max(last, col), max(bottom, row)
        ref = f"{letter(first)}{top}:{letter(last)}{bottom}" if last else None
        return dict(name=self.name, range=ref, cells=len(self.cells), formulas=self.formulas, uncached=self.uncached)

    def window(self, bounds):
        _check(not any(_overlap(bounds, item) for item in self.excluded),
               f"{self.name} contains merged or hidden cells in this selection.")
        if self.sheet is None:
            return self.cells
        left, top, right, bottom = bounds
        values = {}
        for row in self.sheet.iter_rows(min_col=left, min_row=top, max_col=right, max_row=bottom):
            for cell in row:
                if cell.value is None:
                    continue
                ref = cell.coordinate
                raw, formula, kind = self.cells[ref]
                plain = re.fullmatch(r"General|(?:#,##)?0(?:[.]0+)?", cell.number_format or "")
                if formula is not None:
                    values[ref] = ("formula", formula if plain and kind == "n" else "", raw)
                elif cell.data_type == "s" and isinstance(cell.value, str):
                    values[ref] = ("text", cell.value, None)
                elif cell.data_type == kind == "n" and plain:
                    # Use stored digits directly to avoid a float round trip.
                    values[ref] = ("number", raw, None)
                else:
                    values[ref] = ("unsupported", None, None)
        return values


def _sheet(table, xml):
    tree = ET.fromstring(xml)
    _check(tree.tag == _X + "worksheet", _SOURCE)
    for col in tree.iterfind(_X + "cols/" + _X + "col"):
        if col.get("hidden") in ("1", "true"):
            table.excluded.append((int(col.get("min")), 1, int(col.get("max")), 1_048_576))
    for merge in tree.iterfind(_X + "mergeCells/" + _X + "mergeCell"):
        table.excluded.append(_bounds(merge.get("ref")))
    last = 0
    for row in tree.iterfind(_X + "sheetData/" + _X + "row"):
        pos = int(row.get("r", "0"))
        _check(last < pos <= 1_048_576, "Worksheet rows are missing their position or out of order.")
        last = pos
        if row.get("hidden") in ("1", "true"):
            table.excluded.append((1, pos, 16_384, pos))
        previous = 0
        for cell in row.findall(_X + "c"):
            ref = cell.get("r", "")
            col, line = _cell_ref(ref)
            _check(line == pos and col > previous, "Worksheet cells are duplicated or out of order.")
            previous = col
            value = cell.findtext(_X + "v")
            formulas = cell.findall(_X + "f")
            _check(len(formulas) <= 1 and len(cell.findall(_X + "v")) <= 1, "Conflicting cell values.")
            formula = None
            if formulas:
                f = formulas[0]
                formula = (f.text or "") if not f.attrib else ""
                table.formulas += 1
                table.uncached += int(not value)
            table.cells[ref] = (value, formula, cell.get("t", "n"))


def _csv(raw, ext):
    table = _Table(ext[1:].upper())
    stream = StringIO(raw.decode("utf-8-sig"), newline="")
    _check("\0" not in stream.getvalue(), _SOURCE)
    def lines():
        nonlocal length
        for line in stream:
            length += len(line)
            _check(length <= 131_072, "A table record is too long.")
            yield line
    length = 0
    for i, row in enumerate(csv.reader(lines(), delimiter="," if ext == ".csv" else "\t", strict=True), 1):
        length = 0
        _check(i <= LIMITS["sourceCells"] and len(row) <= 16_384
               and len(table.cells) + len(row) <= LIMITS["sourceCells"], "This table exceeds the cell limit.")
        for k, value in enumerate(row, 1):
            table.cells[letter(k) + str(i)] = ("csv", value, None)
    return table


@contextmanager
def _source(name, raw, expected):
    safe_name(name, {".xlsx", ".csv", ".tsv"})
    _check(isinstance(raw, bytes) and 0 < len(raw) <= SIZES, _SOURCE)
    digest = sha256(raw).hexdigest()
    _check(expected is None or digest == expected, _STALE)
    ext = Path(name).suffix.lower()
    book = None
    try:
        if ext != ".xlsx":
            table = _csv(raw, ext)
            tables = {table.name: table}
        else:
            verify_zip(raw)
            tables = {}
            with ZipFile(BytesIO(raw)) as archive:
                names = archive.namelist()
                _check(len({n.casefold() for n in names}) == len(names)
                       and not any(n.lower().endswith((".bin", ".zip", ".xlsx")) or "/embeddings/" in n
                                   for n in names), "Use an XLSX without embedded packages or macros.")
                elements = 0
                for path in names:
                    if path.lower().endswith((".xml", ".rels")):
                        elements += archive.read(path).count(b"<")
                        _check(elements <= 500_000, "Workbook XML exceeds the supported size.")
                book = load_workbook(BytesIO(raw), read_only=True, data_only=False, keep_links=False)
                _check(0 < len(book.worksheets) <= LIMITS["sheets"], "Select a workbook with 1 to 24 sheets.")
                count = 0
                for ws in book.worksheets:
                    if ws.sheet_state != "visible":
                        continue
                    _check(ws.title.isprintable() and len(ws.title) <= 31 and ws.title not in tables, _SOURCE)
                    table = _Table(ws.title, ws)
                    # Read-only mode omits hidden and merged coordinates and caches.
                    _sheet(table, archive.read(ws._worksheet_path))
                    count += len(table.cells)
                    _check(count <= LIMITS["sourceCells"], "This workbook exceeds the cell limit.")
                    tables[ws.title] = table
            _check(tables, "Choose a workbook with a visible sheet.")
        yield digest, tables
    except _Invalid:
        raise
    except Exception:
        raise ValueError(_SOURCE) from None
    finally:
        if book is not None:
            book.close()


def audit_workbook_cells(name, raw, selection, question, *, expected_sha256):
    """Report stored cell data without evaluating formulas or attributing cached values."""
    _check(Path(name).suffix.lower() == ".xlsx", "Choose one XLSX workbook.")
    references = selection.get("cells")
    _check(isinstance(references, list) and 0 < len(references) <= 24, "Choose up to 24 individual workbook cells.")
    addresses = []
    for token in references:
        _check(isinstance(token, str) and len(token) <= 12, "Use exact workbook cell addresses.")
        address = token.replace("$", "").upper()
        col, row = _cell_ref(address)
        _check(re.search(rf"(?<![\w$])\$?{letter(col)}\$?{row}(?![\w$])", question, re.I),
               "Use exact cell addresses from the request.")
        if address not in addresses:
            addresses.append(address)
    sheet_name = selection.get("worksheet")
    with _source(name, raw, expected_sha256) as (_, tables):
        if (isinstance(sheet_name, str) and sheet_name and sheet_name.casefold() != name.casefold()
                and sheet_name.casefold() in question.casefold()):
            matches = [table for title, table in tables.items() if title.casefold() == sheet_name.casefold()]
        else:
            matches = list(tables.values())
        _check(len(matches) == 1, "Name the visible worksheet you want to audit.")
        table = matches[0]
        lines = [f"**Workbook · {name} · Worksheet {table.name}**"]
        for address in addresses:
            col, row = _cell_ref(address)
            if any(_overlap((col, row, col, row), block) for block in table.excluded):
                lines.append(f"- **{table.name}!{address}** · Stored data could not be verified in a hidden or merged range.")
                continue
            cache, stored_formula, kind = table.cells.get(address, (None, None, None))
            cell = table.sheet[address]
            if stored_formula is None:
                detail = "Empty cell." if cell.value is None else f"Stored literal value: {str(cell.value)[:200]}."
            else:
                formula = cell.value if isinstance(cell.value, str) else getattr(cell.value, "text", None)
                detail = f"Stored formula: `{formula}`." if formula else "Formula present. Formula text unavailable."
                if cache is None or cache == "":
                    detail += " Uncached. No stored result to verify."
                elif kind in ("n", "str", "e") or kind == "b" and cache in ("0", "1"):
                    value = {"0": "FALSE", "1": "TRUE"}[cache] if kind == "b" else cache
                    detail += f" Cached value: {value}."
                else:
                    detail += " A cache entry exists. Its value could not be verified."
            lines.append(f"- **{table.name}!{address}** · {detail}")
        return "\n\n".join((lines[0], "\n".join(lines[1:])))


def catalog(name, raw):
    """Offer actual stored extents for visible sheets, never an automatic selection."""
    with _source(name, raw, None) as (digest, tables):
        return dict(name=name, sha256=digest, sheets=[t.description() for t in tables.values()],
                    units=list(_UNITS), limits=dict(LIMITS))


def _selection(data):
    roles = {"label", "planned", "used"}
    _check(type(data) is dict and data.keys() <= (roles | {"sheet", "range", "totals"})
           and isinstance(data.get("sheet"), str) and type(data.get("totals", False)) is bool,
           "Select a visible sheet, range and optional total row.")
    bounds = _bounds(data.get("range"))
    left, top, right, bottom = bounds
    totals = data.get("totals", False)
    _check(3 <= right - left + 1 <= LIMITS["width"] and bottom - top > int(totals),
           "Select headers and at least one data row across 3 to 32 columns.")
    if not roles.intersection(data) and right - left == 2:
        data = dict(data, label=letter(left), planned=letter(left + 1), used=letter(right))
    _check(all(isinstance(data.get(k), str) and re.fullmatch("[A-Z]{1,3}", data[k])
               and left <= column(data[k]) <= right for k in roles)
           and len({data[k] for k in roles}) == 3, "Choose three different columns inside the selected range.")
    return dict(data, totals=totals), bounds


def _unit(value):
    if isinstance(value, str):
        for unit, aliases in _UNITS.items():
            if value.casefold() in aliases:
                return unit
    raise _Invalid("Choose a supported unit. Relay does not convert between units.")


def _header(text):
    match = re.fullmatch(r"([a-z]+)(?:[ _]+([a-z]+)|\s*\(([a-z]+)\)|\s*\[([a-z]+)\])?", text.casefold())
    if match:
        for role, aliases in _ROLES.items():
            if match[1] in aliases:
                return role, match[2] or match[3] or match[4]
    return None, None


def _quantity(value, loc, total=False):
    pattern = r"[0-9]{1,12}(?:\.[0-9]{1,3})?" if total else r"[0-9]{1,8}(?:\.[0-9]{1,3})?"
    _check(isinstance(value, str) and re.fullmatch(pattern, value.strip()),
           f"{loc} needs a nonnegative number with up to three decimal places and no unit text.")
    return Decimal(value.strip())


def _number(value):
    return format(value, "f").rstrip("0").rstrip(".") if value.as_tuple().exponent < 0 else str(value)


def _totals(rows):
    sums = {key: sum((Decimal(row[key]) for row in rows), Decimal(0))
            for key in ("planned", "used", "difference")}
    _check(sums["used"] - sums["planned"] == sums["difference"], "The selected quantities do not reconcile.")
    return {key: _number(value) for key, value in sums.items()}


def _analyze_range(table, spec, bounds, requested, insights):
    left, top, right, bottom = bounds
    end = bottom - int(spec["totals"])
    def location(ref):
        return "'" + table.name.replace("'", "''") + "'!" + ref

    # Check the complete rectangle, including intervening columns in a
    # non-contiguous mapping. Do not silently ignore formula cells within it.
    if table.sheet is not None:
        totals = {spec[k] + str(bottom) for k in ("planned", "used")} if spec["totals"] else set()
        for i in range(top, bottom + 1):
            for j in range(left, right + 1):
                ref = letter(j) + str(i)
                raw = table.cells.get(ref)
                if raw and raw[1] is not None and ref not in totals:
                    raise _Invalid(f"{location(ref)} contains a formula. Use literal inputs and reserve SUM for the final total.")
    values = table.window(bounds)

    def value(ref, *, text=False, total=False):
        kind, raw, _ = values.get(ref, ("blank", None, None))
        _check(kind != "formula", f"{location(ref)} contains a formula. Use literal inputs and reserve SUM for the final total.")
        _check(raw is not None and str(raw).strip(), f"{location(ref)} is blank or has an unsupported cell format.")
        _check(kind in (("csv", "text") if text else ("csv", "number")),
               f"{location(ref)} needs " + ("a text label." if text else "a literal number, not text."))
        if text:
            _check(0 < len(raw) <= 120 and raw.isprintable(), f"Use a short plain label at {location(ref)}.")
            return raw.strip()
        return _quantity(raw, location(ref), total)

    headers, names, units = set(), [], []
    for i in range(left, right + 1):
        key = letter(i)
        ref = key + str(top)
        header = value(ref, text=True)
        _check(header.casefold() not in headers, f"Duplicate header at {location(ref)}.")
        headers.add(header.casefold())
        names.append(header)
        role, unit = _header(header)
        wanted = next((k for k in ("planned", "used") if spec[k] == key), None)
        _check(role == wanted, f"Conflicting column at {location(ref)}. Choose a label, Planned or Target, and Used or Actual.")
        if role:
            units.append(_unit(unit) if unit else None)
    _check(units[0] == units[1], f"{table.name} has missing or conflicting quantity units.")
    unit = units[0] or requested
    _check(unit is not None and (requested is None or unit == requested),
           "Select one unit for unlabelled columns or match the units printed on both headers.")
    rows = []
    total_labels = {"total", "grand total", "subtotal", "sub-total", "sub total"}
    for i in range(top + 1, end + 1):
        label, plan, used = (spec[k] + str(i) for k in ("label", "planned", "used"))
        title = value(label, text=True)
        _check(title.casefold() not in total_labels, f"{location(label)} looks like a total. Select a separate final total row.")
        p, u = value(plan), value(used)
        rows.append(dict(sheet=table.name, label=title, labelCell=label, plannedCell=plan, usedCell=used,
                         planned=_number(p), used=_number(u), difference=_number(u - p)))
    totals = _totals(rows)
    checks = {}
    if spec["totals"]:
        label = spec["label"] + str(bottom)
        _check(value(label, text=True).casefold() in total_labels, f"Expected a Total label at {location(label)}.")
        for role in ("planned", "used"):
            col = spec[role]
            ref, target = col + str(bottom), Decimal(totals[role])
            kind, formula, cache = values.get(ref, (None, None, None))
            if kind == "formula":
                expected = f"SUM({col}{top + 1}:{col}{end})"
                pattern = rf"\s*SUM\s*\(\s*\$?{col}\$?{top + 1}\s*:\s*\$?{col}\$?{end}\s*\)\s*"
                _check(isinstance(formula, str) and re.fullmatch(pattern, formula, re.I | re.ASCII),
                       f"{location(ref)} only supports ={expected} over the selected input rows.")
                if cache:
                    _check(re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,3})?", cache) and Decimal(cache) == target,
                           f"The formula cache at {location(ref)} conflicts with the recomputed total.")
                checks[role] = dict(cell=ref, method="SUM", cache="matches" if cache else "missing")
            else:
                _check(value(ref, total=True) == target, f"The literal total at {location(ref)} disagrees with the selected rows.")
                checks[role] = dict(cell=ref, method="literal")
    summary = dict(sheet=table.name, range=spec["range"], rowCount=len(rows), totals=totals, checks=checks)
    if insights:
        identifier = [IDENTIFIER.search(" ".join(name.casefold().replace("_", " ").split())) is not None
                      for name in names]

        def profile_value(j, i):
            ref = letter(j) + str(i)
            kind, raw, _ = values.get(ref, (None, None, None))
            if kind == "unsupported":
                return str(table.sheet[ref].value)
            if not identifier[j - left] and (kind == "number" or
                    kind == "csv" and re.fullmatch(r"-?(?:0|[1-9][0-9]{0,14})(?:\.[0-9]{1,15})?", raw.strip())):
                return Decimal(raw.strip())
            return raw

        inputs = [tuple(profile_value(j, i) for j in range(left, right + 1))
                  for i in range(top + 1, end + 1)]
        summary["insights"] = profile_columns(names, inputs, first_row=top + 1)
    return unit, rows, summary


def analyze(name, raw, selections, *, expected_sha256, unit=None, insights=False):
    """Compute Used minus Planned with precise input addresses and an independent sum."""
    _check(isinstance(expected_sha256, str), _STALE)
    _check(type(selections) is list and 1 <= len(selections) <= LIMITS["ranges"], "Select 1 to 8 ranges.")
    requested = _unit(unit) if unit is not None else None
    with _source(name, raw, expected_sha256) as (digest, tables), localcontext() as ctx:
        ctx.prec = 32
        rows, summaries, specs, seen = [], [], [], []
        result_unit = None
        for selection in selections:
            spec, bounds = _selection(selection)
            sheet = spec["sheet"]
            _check(sheet in tables, "Choose an exact visible sheet name.")
            _check(not any(sheet == other and _overlap(bounds, prior) for other, prior in seen),
                   "Overlapping ranges would count the same cells twice.")
            _check(len(rows) + bounds[3] - bounds[1] - int(spec["totals"]) <= LIMITS["rows"],
                   "Select up to 2,000 data rows across all ranges.")
            seen.append((sheet, bounds))
            measured, data, summary = _analyze_range(tables[sheet], spec, bounds, requested, insights)
            _check(result_unit is None or measured == result_unit, "The selected sheets use different units.")
            result_unit = measured
            specs.append(spec)
            summaries.append(summary)
            rows.extend(data)
        totals = _totals(rows)
        _check(totals == _totals([s["totals"] for s in summaries]), "Range totals disagree with the report.")
        detailed = len(rows) <= LIMITS["chartRows"]
        title, category, points = ("Report", "I", len(rows)) if detailed else ("Summary", "A", len(summaries))
        def ref(col):
            start = "'%s'!$%s$2" % (title, col)
            return start if points == 1 else start + ":$%s$%s" % (col, points + 1)
        chart = dict(scope="rows" if detailed else "ranges", points=points,
                     categories=ref(category), values=ref("D"))
        return dict(version=INSIGHTS_VERSION if insights else VERSION, name=name, sha256=digest,
                    unit=result_unit, selections=specs,
                    rows=rows, ranges=summaries, totals=totals, chart=chart)


def _matrices(report):
    unit = report["unit"]
    measures = tuple(f"{label} ({unit})" for label in ("Planned", "Used", "Difference"))
    def amounts(row):
        return tuple(Decimal(row[key]) for key in ("planned", "used", "difference"))

    def checked(row, key):
        info = row["checks"].get(key)
        if not info:
            return "No total selected"
        if info["method"] == "SUM":
            return info["cell"] + " · SUM checked, cache " + info["cache"]
        return info["cell"] + " · literal checked"

    report_rows = [("Item", *measures, "Sheet", "Label cell", "Plan cell", "Used cell", "Chart label")]
    for row in report["rows"]:
        category = row["label"] + " · " + row["sheet"] + "!" + row["labelCell"]
        report_rows.append((row["label"], *amounts(row), row["sheet"], row["labelCell"],
                            row["plannedCell"], row["usedCell"], category))
    report_rows.append(("Total", *amounts(report["totals"])))
    summary = [("Selected range", *measures, "Rows", "Planned check", "Used check")]
    for row in report["ranges"]:
        source = "'" + row["sheet"].replace("'", "''") + "'!" + row["range"]
        summary.append((source, *amounts(row["totals"]), row["rowCount"], checked(row, "planned"), checked(row, "used")))
    summary.extend([("Total", *amounts(report["totals"]), len(report["rows"])),
                    ("Original", report["name"]), ("Source SHA-256", report["sha256"]),
                    ("Calculation", "Used minus planned. Values are a snapshot of the selected source cells.")])
    if report["version"] == INSIGHTS_VERSION:
        for row in report["ranges"]:
            source = "'" + row["sheet"].replace("'", "''") + "'!" + row["range"]
            summary.extend(findings_rows(row["insights"], source))
    return {"Report": report_rows, "Summary": summary}


def _render(report):
    book = Workbook()
    book.active.title = "Report"
    book.create_sheet("Summary")
    for title, matrix in _matrices(report).items():
        sheet = book[title]
        last = len(report["rows" if title == "Report" else "ranges"]) + 2
        sheet.freeze_panes = "B2"
        sheet.sheet_view.showGridLines = False
        widths = (33, 21, 21, 21, 21, 15, 15, 15, 52) if title == "Report" else (46, 21, 21, 21, 12, 39, 39)
        for i, width in enumerate(widths, 1):
            sheet.column_dimensions[letter(i)].width = width
        findings_start = last + 4 if title == "Summary" and report["version"] == INSIGHTS_VERSION else len(matrix) + 1
        for r, row in enumerate(matrix, 1):
            finding = r >= findings_start
            heading = r == 1 or finding and (len(row) == 2 or row[:2] == ("Column", "Type"))
            sheet.row_dimensions[r].height = (26 if heading or r == last else
                                              82 if finding and len(row) == 7 else 20)
            for c, value in enumerate(row, 1):
                cell = sheet.cell(r, c, value)
                if isinstance(value, str):
                    cell.data_type = "s"  # Even a formula-shaped CSV label is inert.
                if isinstance(value, Decimal):
                    cell.number_format = '#,##0.000;[Red](#,##0.000);0.000'
                if finding:
                    cell.alignment = Alignment(vertical="center", wrap_text=True)
                if heading or r == last or (r <= last and c == 4):
                    cell.font = Font(name="Calibri", bold=True, color="FFFFFF" if heading else "13483F")
                    cell.fill = PatternFill("solid", fgColor="135247" if heading else "DEF0E6" if r == last else "F2F7F3")
    summary = book["Summary"]
    spec = report["chart"]
    details = spec["scope"] == "rows"
    source = book["Report"] if details else summary
    chart = BarChart()
    chart.type = "bar"
    chart.title = ("Difference by item" if details else "Difference by selected range") + f" ({report['unit']})"
    chart.height, chart.width = max(8, 4 + spec["points"] * .75), 30
    chart.legend = None
    chart.add_data(Reference(source, min_col=4, min_row=2, max_row=spec["points"] + 1))
    series = chart.series[0]
    series.cat = AxDataSource(strRef=StrRef(f=spec["categories"]))
    series.graphicalProperties.solidFill = "16705A"
    series.graphicalProperties.line.noFill = True
    anchor = "I" if report["version"] == INSIGHTS_VERSION else "A"
    summary.add_chart(chart, f"{anchor}{len(report['ranges']) + 7}")
    output = _xlsx_bytes(book)
    _check(0 < len(output) <= SIZES, "The generated workbook is too large.")
    return output


def _reopen(output, report):
    """Verify all reopened cells, fresh arithmetic and the chart's actual local references."""
    book = load_workbook(BytesIO(output), data_only=False, keep_links=False)
    try:
        _check(book.sheetnames == ["Report", "Summary"] and not book["Report"]._charts, _FAILED)
        for title, matrix in _matrices(report).items():
            sheet = book[title]
            _check(sheet.max_row == len(matrix) and sheet.max_column == len(matrix[0])
                   and sheet.sheet_state == "visible", _FAILED)
            for cells, expected in zip(sheet.iter_rows(), matrix):
                for i, cell in enumerate(cells):
                    value = expected[i] if i < len(expected) else None
                    if isinstance(value, (Decimal, int)):
                        _check(cell.data_type == "n" and type(cell.value) in (int, float)
                               and Decimal(str(cell.value)) == value, _FAILED)
                    else:
                        _check(cell.value == value and (value is None or cell.data_type == "s"), _FAILED)
            last = len(report["rows" if title == "Report" else "ranges"]) + 2
            totals = [Decimal(0)] * 3
            for i in range(2, last):
                values = [Decimal(str(sheet.cell(i, c).value)) for c in (2, 3, 4)]
                _check(values[1] - values[0] == values[2], _FAILED)
                totals = [a + b for a, b in zip(totals, values)]
            _check(totals == [Decimal(str(sheet.cell(last, c).value)) for c in (2, 3, 4)], _FAILED)
        charts = book["Summary"]._charts
        _check(len(charts) == 1 and isinstance(charts[0], BarChart) and len(charts[0].series) == 1, _FAILED)
        series, spec = charts[0].series[0], report["chart"]
        _check(series.val and series.val.numRef and series.val.numRef.f == spec["values"]
               and series.val.numRef.numCache is None and series.cat and series.cat.strRef
               and series.cat.strRef.f == spec["categories"] and series.cat.strRef.strCache is None, _FAILED)
    finally:
        book.close()


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _receipt(report, output):
    return dict(version=report["version"], name=report["name"], sourceSha256=report["sha256"],
                outputSha256=sha256(output).hexdigest(), reportSha256=sha256(_canonical(report)).hexdigest(),
                unit=report["unit"], selections=report["selections"], rowCount=len(report["rows"]),
                totals=report["totals"], ranges=report["ranges"], chart=report["chart"])


def export(name, raw, selections, *, expected_sha256, unit=None, insights=False):
    """Return new XLSX bytes and a JSON-safe receipt only after reopening the staged output."""
    report = analyze(name, raw, selections, expected_sha256=expected_sha256, unit=unit, insights=insights)
    output = _render(report)
    _reopen(output, report)
    return output, _receipt(report, output)


def verify(name, raw, output, receipt):
    """Use the stored server receipt and fresh authorized source and output bytes."""
    _check(type(receipt) is dict and receipt.get("name") == name and type(receipt.get("version")) is int
           and receipt["version"] in (VERSION, INSIGHTS_VERSION) and isinstance(output, bytes) and 0 < len(output) <= SIZES
           and sha256(output).hexdigest() == receipt.get("outputSha256"), _FAILED)
    report = analyze(name, raw, receipt.get("selections"), expected_sha256=receipt.get("sourceSha256"),
                     unit=receipt.get("unit"), insights=receipt["version"] == INSIGHTS_VERSION)
    _check(_canonical(_receipt(report, output)) == _canonical(receipt) and _render(report) == output, _FAILED)
    _reopen(output, report)
    return report
