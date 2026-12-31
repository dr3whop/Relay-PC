"""Create an editable Report and automatic findings from untrusted CSV."""
import csv
from datetime import date
from decimal import Decimal
from io import StringIO
from math import ceil
import re
from unicodedata import category, east_asian_width

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.chart.axis import DateAxis
from openpyxl.chart.data_source import AxDataSource, NumRef, StrRef
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

from desk import check
from workbook_analysis import IDENTIFIER, findings_rows, profile_columns


_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:[.][0-9]+)?")
_DATE = re.compile(r"(?:^| )(?:date|due|deadline)$")
_ACCENT = "006E68"
_INK = "152D3B"
_MIN_WIDTH, _MAX_WIDTH = 14, 56
VERIFIED_PRINT_LOG = "# relay-verified-print-log\n"
VERIFIED_DATED_LOG = "# relay-verified-dated-log\n"


def _read(body):
    data, kind, _, _, _ = _read_with_insights(body)
    return data, kind


def check_workbook_draft(body):
    """Check that a model draft contains table rows before offering a file review."""
    data, kind, _, title, _ = _read_with_insights(body)
    headers = data[0]
    check(headers and all(0 < len(header) <= 120 for header in headers),
          "Start with short, nonempty CSV column names.")
    check(len(data) > 1 or len(headers) > 1 or len(headers[0].split()) <= 8,
          "Use a short column name for a header-only worksheet. Put values in separate rows.")
    check(all(len(row) == len(headers) for row in data if row),
          "Use the same number of comma-separated cells on every row.")
    return data, kind, title


def _read_with_insights(body):
    body = re.sub(r"^```(?:csv)?\s*", "", body.removeprefix("\ufeff"), flags=re.I)
    body = body.removesuffix("```").rstrip()
    first, _, rest = body.partition("\n")
    title = ""
    if first.startswith("# relay-title: "):
        title = first.removeprefix("# relay-title: ").strip()
        body = rest
        first, _, rest = body.partition("\n")
    insights = first.strip() == "# relay-insights"
    if insights:
        body = rest
    kind = ""
    if body.startswith("# relay-chart:"):
        directive, _, body = body.partition("\n")
        kind = directive.removeprefix("# relay-chart:").strip()
        check(kind in ("bar", "column", "line"), "Choose a bar, column or line chart.")
    total = None
    if body.startswith("# relay-sum:"):
        directive, _, body = body.partition("\n")
        total = directive.removeprefix("# relay-sum:").strip()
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
    column = _sum_column(data, kind, total) if total is not None else None
    return data, kind, insights, title, column


def _heading(name):
    return " ".join(name.casefold().replace("_", " ").split())


def _number(text):
    if len(text) < 16 and _NUMBER.fullmatch(text):
        value = float(text) if "." in text else int(text)
        if Decimal(format(value, ".16g")) == Decimal(text):
            return value
    return None


def _sum_column(data, kind, name):
    headers = data[0]
    columns = [index for index, header in enumerate(headers) if header == name]
    check(name and len(columns) == 1 and not IDENTIFIER.search(_heading(name)),
          "Name one unique numeric CSV column for the SUM.")
    column = columns[0]
    check(1 < len(data) < 1000 and not (kind and column == 0) and
          all(len(row) == len(headers) and _number(row[column]) is not None for row in data[1:]),
          "Use a complete numeric column and leave room for one SUM row.")
    return column + 1


def _value(cell, text, header):
    """Use native types only when the original value survives Excel and Relay read-back."""
    if header is not None and not IDENTIFIER.search(header):
        value = _number(text)
        if value is not None:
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
    series = _point_series(chart, sheet, value_column=2, last_row=len(data))
    if kind == "line":
        series.graphicalProperties.line.solidFill = _ACCENT
        series.smooth = False
    else:
        series.graphicalProperties.solidFill = _ACCENT
    sheet.add_chart(chart, "D2")


def _point_series(chart, sheet, *, value_column, last_row):
    chart.add_data(Reference(sheet, min_col=value_column, min_row=1, max_row=last_row), titles_from_data=True)
    series = chart.series[0]
    categories = Reference(sheet, min_col=1, min_row=2, max_row=last_row)
    series.cat = AxDataSource(strRef=StrRef(f=str(categories)))
    return series


def add_difference_chart(sheet):
    chart = BarChart()
    chart.type = "col"
    chart.title = "Extra grams by part"
    chart.legend = None
    chart.x_axis.delete = chart.y_axis.delete = False
    series = _point_series(chart, sheet, value_column=4, last_row=sheet.max_row - 1)
    series.graphicalProperties.solidFill = _ACCENT
    sheet.add_chart(chart, "F2")


def add_used_by_date_chart(sheet, last_row):
    chart = LineChart()
    chart.title = "Used grams by date"
    chart.legend = None
    chart.x_axis = DateAxis(axId=500, crossAx=100, numFmt="yyyy-mm-dd")
    chart.y_axis.crossAx = 500
    chart.x_axis.delete = chart.y_axis.delete = False
    series = _point_series(chart, sheet, value_column=3, last_row=last_row)
    dates = Reference(sheet, min_col=6, min_row=2, max_row=last_row)
    series.cat = AxDataSource(numRef=NumRef(f=str(dates)))
    series.graphicalProperties.line.solidFill = _ACCENT
    series.smooth = False
    sheet.add_chart(chart, "H2")


def verify_used_by_date_chart(sheet, last_row):
    charts = sheet._charts
    check(len(charts) == 1 and isinstance(charts[0], LineChart)
          and isinstance(charts[0].x_axis, DateAxis) and len(charts[0].series) == 1,
          "The saved workbook lost its dated line chart.")
    series = charts[0].series[0]
    dates = str(Reference(sheet, min_col=6, min_row=2, max_row=last_row))
    values = str(Reference(sheet, min_col=3, min_row=2, max_row=last_row))
    check(series.cat and series.cat.numRef and series.cat.numRef.f == dates
          and series.val and series.val.numRef and series.val.numRef.f == values,
          "The saved chart must reference the verified dates and used grams.")

def verify_difference_chart(sheet, last_row):
    charts = sheet._charts
    check(len(charts)==1 and isinstance(charts[0],BarChart) and len(charts[0].series)==1,
          "The saved print log is missing its difference chart.")
    series = charts[0].series[0]
    cats = str(Reference(sheet, min_col=1, min_row=2, max_row=last_row))
    values = str(Reference(sheet, min_col=4, min_row=2, max_row=last_row))
    check(series.cat and series.cat.strRef and series.cat.strRef.f==cats
          and series.val and series.val.numRef and series.val.numRef.f==values,
          "The saved chart does not reference the verified differences.")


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
    from expense_reconciliation import VERIFIED_EXPENSES

    if body.startswith(VERIFIED_EXPENSES):
        import json
        from expense_reconciliation import write_expenses

        source = json.loads(body.removeprefix(VERIFIED_EXPENSES))
        stream.write(write_expenses(source["csv"].encode("utf-8"), source["month"], source["currency"]))
        return
    if body.startswith(VERIFIED_DATED_LOG):
        from workbook import compute_differences, inspect_dated_log, write_formula_copy

        rows, dates = inspect_dated_log(body.removeprefix(VERIFIED_DATED_LOG).encode())
        stream.write(write_formula_copy(compute_differences(rows), dates=dates))
        return
    if body.startswith(VERIFIED_PRINT_LOG):
        from workbook import compute_differences, inspect_log, write_formula_copy

        report = compute_differences(inspect_log(body.removeprefix(VERIFIED_PRINT_LOG).encode(),".csv"))
        stream.write(write_formula_copy(report))
        return
    data, kind, insights, _, sum_column = _read_with_insights(body)
    table = _can_table(data)
    check(not kind or table, "Use distinct headers and a complete rectangular table for a chart.")
    book = Workbook(iso_dates=True)
    sheet = book.active
    sheet.title = "Report"
    sheet.freeze_panes = "A2"
    sheet.sheet_view.showGridLines = False
    headings = [_heading(name) for name in data[0]]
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
    if sum_column is not None:
        total_row = len(data) + 1
        if len(headings) > 1:
            label = sheet.cell(total_row, 2 if sum_column == 1 else 1, "Total")
            label.font, label.alignment = body_font, left
        letter = get_column_letter(sum_column)
        formula = sheet.cell(total_row, sum_column, f"=SUM({letter}2:{letter}{len(data)})")
        formula.font, formula.alignment = body_font, right
    if insights:
        headers = [data[0][i] if i < len(data[0]) and data[0][i] else f"Column {get_column_letter(i + 1)}"
                   for i in range(sheet.max_column)]
        rows = list(sheet.iter_rows(min_row=2, max_row=len(data), values_only=True))
        summary = book.create_sheet("Summary")
        summary.freeze_panes = "B4"
        summary.sheet_view.showGridLines = False
        for i, width in enumerate((42, 14, 22, 12, 42, 23, 30), 1):
            summary.column_dimensions[get_column_letter(i)].width = width
        for i, row in enumerate(findings_rows(profile_columns(headers, rows)), 1):
            summary.row_dimensions[i].height = 82 if i > 3 else 24
            for j, value in enumerate(row, 1):
                if value is None:
                    continue
                cell = summary.cell(i, j, value)
                if isinstance(value, str):
                    cell.data_type = "s"
                cell.font = head_font if i in (1, 3) else body_font
                cell.alignment = left
                if i in (1, 3):
                    cell.fill = head_fill
    book.save(stream)
