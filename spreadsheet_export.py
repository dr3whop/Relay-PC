"""Create a single editable Report sheet from untrusted CSV, without executing formulas."""
import csv
from datetime import date
from decimal import Decimal
from io import StringIO
from math import ceil
import re
from unicodedata import category, east_asian_width

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.chart.data_source import AxDataSource, StrRef
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

from desk import check


_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:[.][0-9]+)?")
_IDENTIFIER = re.compile(r"(?:^| )(?:id|identifier|sku|barcode|code|zip|postcode|isbn|upc|"
                         r"(?:invoice|account|serial|part|order|phone)(?: number| no| #)?)$")
_DATE = re.compile(r"(?:^| )(?:date|due|deadline)$")
_ACCENT = "006E68"
_INK = "152D3B"
_MIN_WIDTH, _MAX_WIDTH = 14, 56


def _read(body):
    body = re.sub(r"^```(?:csv)?\s*", "", body.removeprefix("\ufeff"), flags=re.I)
    body = body.removesuffix("```").rstrip()
    kind = ""
    if body.startswith("# relay-chart:"):
        directive, _, body = body.partition("\n")
        kind = directive.removeprefix("# relay-chart:").strip()
        check(kind in ("bar", "column", "line"), "Choose a bar, column or line chart.")
    rows = csv.reader(StringIO(body, newline=""), strict=True)
    try:
        data = [[value.strip() for value in row] for row in rows]
    except csv.Error as exc:
        raise ValueError(f"Check the CSV formatting near line {rows.line_num}.") from exc
    check(data and len(data) <= 1000 and max(map(len, data)) <= 50,
          "Workbook limit is 1000 rows and 50 columns.")
    # openpyxl truncates oversized strings on assignment. Refuse silent data loss.
    check(all(len(v.encode("utf-16-le")) <= 65534 and v.count("\n") <= 253 for row in data for v in row),
          "Use at most 32,767 characters and 253 line breaks per cell.")
    return data, kind


def _value(cell, text, header):
    """Use native types only when the original value survives Excel and Relay read-back."""
    if header is not None and not _IDENTIFIER.search(header):
        if len(text) < 16 and _NUMBER.fullmatch(text):
            value = float(text) if "." in text else int(text)
            if Decimal(format(value, ".16g")) == Decimal(text):
                cell.value = value
                places = len(text.partition(".")[2])
                mask = "0" if header.endswith("year") else "#,##0"
                cell.number_format = mask + ("." + "0" * places if places else "")
                return
        if _DATE.search(header) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
            try:
                parsed = date.fromisoformat(text)
            except ValueError:
                pass
            else:
                if parsed.year >= 1900:
                    cell.value = parsed
                    cell.number_format = "yyyy-mm-dd"
                    return
    # Explicitly override inferred formula and error types. Percent strings stay
    # literal because converting 12% to 0.12 would change the table analysis input.
    cell.value = text
    cell.data_type = "s"
    cell.number_format = "@"


def _can_table(data):
    headers = data[0]
    return (len(data) > 1 and headers and all(len(row) == len(headers) for row in data)
            and len({name.casefold() for name in headers}) == len(headers)
            and all(name and name.isprintable() and len(name.encode("utf-16-le")) <= 510
                    and name[0] not in "=+-@" for name in headers))


def _chart(sheet, data, kind):
    labels = [row[0] for row in data[1:]]
    check(3 <= len(data) <= 31 and len(data[0]) == 2
          and len({s.casefold() for s in labels}) == len(labels)
          and all(s and s.isprintable() and len(s) <= 40 for s in labels + data[0])
          and all(cell.data_type == "n" for cell in sheet["B"][1:]),
          "A chart needs two short headers and 2–30 unique labels with one plain number each.")
    chart = LineChart() if kind == "line" else BarChart()
    if kind != "line":
        chart.type = "bar" if kind == "bar" else "col"
    chart.title = f"{data[0][1]} by {data[0][0]}"
    chart.title.overlay = False
    chart.legend = None
    # Excel can hide both axes if the visibility flags aren't written.
    chart.x_axis.delete = chart.y_axis.delete = False
    chart.x_axis.tickLblPos = chart.y_axis.tickLblPos = "low"
    chart.x_axis.axPos, chart.y_axis.axPos = ("l", "b") if kind == "bar" else ("b", "l")
    if kind == "bar":
        chart.y_axis.majorGridlines = None
    else:
        chart.y_axis.majorGridlines.spPr = GraphicalProperties()
        chart.y_axis.majorGridlines.spPr.line.solidFill = "E4ECEB"
    chart.width = 17
    chart.height = max(9, len(labels) * 0.75) if kind == "bar" else 10
    # The only chart expressions are local ranges generated from the sheet dimensions.
    # Omit cached values so a later exact cell edit cannot leave stale chart data.
    chart.add_data(Reference(sheet, min_col=2, min_row=1, max_row=len(data)), titles_from_data=True)
    series = chart.series[0]
    categories = Reference(sheet, min_col=1, min_row=2, max_row=len(data))
    series.cat = AxDataSource(strRef=StrRef(f=str(categories)))
    if kind == "line":
        series.graphicalProperties.line.solidFill = _ACCENT
        series.smooth = False
    else:
        series.graphicalProperties.solidFill = _ACCENT
    sheet.add_chart(chart, "D2")


def _width(line):
    return sum(2 if east_asian_width(c) in ("W", "F") else 4 if c == "\t" else 1
               for c in line if category(c) not in ("Mn", "Me", "Cf"))


def _display_text(cell, text):
    if cell.data_type == "n" and cell.number_format.startswith("#,##0"):
        # Count separators Excel displays even though the source CSV omits them.
        whole, point, fraction = text.partition(".")
        return f"{int(whole):,}{point}{fraction}"
    return text


def _wrapped_lines(text, available):
    lines = 0
    for line in text.split("\n"):
        used = 0
        lines += 1
        for part in re.findall(r"\S+\s*|\s+", line):
            word = _width(part.rstrip())
            if used and used + word > available:
                lines, used = lines + 1, 0
            if word > available:
                extra = ceil(word / available) - 1
                lines += extra
                word -= extra * available
            used += word + _width(part[len(part.rstrip()):])
    return lines


def write_xlsx(stream, body):
    """Write the cleaned and size-checked CSV passed by desk.make_file."""
    data, kind = _read(body)
    table = _can_table(data)
    check(not kind or table, "Use distinct headers and a complete rectangular table for a chart.")
    book = Workbook(iso_dates=True)
    sheet = book.active
    sheet.title = "Report"
    sheet.freeze_panes = "A2"
    sheet.sheet_view.showGridLines = False
    headings = [" ".join(name.casefold().replace("_", " ").split()) for name in data[0]]
    head_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    head_fill = PatternFill(fill_type="solid", fgColor=_ACCENT)
    body_font = Font(name="Calibri", size=11, color=_INK)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left = Alignment(horizontal="left", vertical="center", wrap_text=True)
    right = Alignment(horizontal="right", vertical="center")
    widths = {}
    wrap_cells = []
    for i, row in enumerate(data, 1):
        wrapped = []
        for j, text in enumerate(row, 1):
            cell = sheet.cell(i, j)
            header = headings[j - 1] if j <= len(headings) else ""
            if i == 1 or (kind and j == 1):
                header = None
            _value(cell, text, header)
            if i == 1:
                cell.font, cell.fill, cell.alignment = head_font, head_fill, center
            else:
                cell.font = body_font
                cell.alignment = right if cell.data_type in ("n", "d") else left
            display = _display_text(cell, text)
            size = max(map(_width, display.split("\n")))
            pad = 6 if i == 1 else 3
            widths[j] = min(_MAX_WIDTH, max(widths.get(j, _MIN_WIDTH), size + pad))
            if cell.alignment.wrap_text:
                wrapped.append((j, display, pad))
        wrap_cells.append(wrapped)
    for j, width in widths.items():
        sheet.column_dimensions[get_column_letter(j)].width = width
    for i, wrapped in enumerate(wrap_cells, 1):
        lines = max((_wrapped_lines(text, widths[j] - pad) for j, text, pad in wrapped), default=1)
        sheet.row_dimensions[i].height = min(409, (26 if i == 1 else 19) + 16 * (lines - 1))
    if table:
        records = Table(displayName="ReportData", ref=sheet.dimensions)
        records.tableStyleInfo = TableStyleInfo(name="TableStyleLight1", showRowStripes=True)
        sheet.add_table(records)
    else:
        # Excel rewrites missing or duplicated table headers. Keep those rows as given.
        sheet.auto_filter.ref = sheet.dimensions
    if kind:
        _chart(sheet, data, kind)
    book.save(stream)
