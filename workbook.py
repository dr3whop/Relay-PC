"""Bounded print-log calculations for Relay's verified-copy operation.

The caller resolves an authorized artifact to bytes, checks its revision again
before publishing, and owns any file operations. Never open a source path here.
"""
import csv
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP, localcontext
import hashlib
from math import isclose
from io import BytesIO, StringIO
import re
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from lxml import etree
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from desk import CONTROL, SIZES, check, verify_zip
from spreadsheet_export import (add_difference_chart, add_used_by_date_chart,
                                verify_difference_chart, verify_used_by_date_chart)


HEADERS = ("Part", "Planned_g", "Used_g")
DATED_HEADERS = ("Date", *HEADERS)
OUTPUT_HEADERS = (*HEADERS, "Extra_g")
MAX_ROWS = 10_000
# Eight integer digits plus three decimals allow summing all 10,000 rows
# while staying within Excel's 15 significant digits.
GRAMS = re.compile(r"[0-9]{1,8}(?:[.][0-9]{1,3})?")


@dataclass(frozen=True)
class LogRow:
    row: int
    part: str
    planned: Decimal
    used: Decimal


@dataclass(frozen=True)
class Report:
    rows: tuple[LogRow, ...]
    differences: tuple[Decimal, ...]
    planned: Decimal
    used: Decimal
    total: Decimal


def _xlsx_rows(raw, width, *, sheet_name="Report", summary=False, maker=False):
    """Read literal cells only. Do not trust the worksheet's declared dimensions."""
    check(isinstance(raw, bytes) and 0 < len(raw) <= SIZES, "Choose an XLSX file up to 8 MB.")
    try:
        verify_zip(raw)
        book = load_workbook(BytesIO(raw), read_only=True, data_only=False, keep_links=False)
    except Exception:
        raise ValueError("Select a readable, unencrypted XLSX print log.") from None
    try:
        if maker and book.sheetnames == ["Print log"]:
            sheet_name = "Print log"
        expected = ["Report", "Summary"] if summary else [sheet_name]
        check(book.sheetnames == expected and all(s.sheet_state == "visible" for s in book.worksheets),
              "Use one visible sheet named Report or Print log." if maker else
              "The checked copy must contain the Report and Summary sheets." if summary else
              "Use one visible sheet named Report.")
        sheet = book[sheet_name]
        height = sheet.max_row
        sheet.reset_dimensions()
        rows = []
        iterator = sheet.iter_rows(min_row=1, min_col=1)
        while True:
            try:
                cells = next(iterator, None)
            except Exception:
                raise ValueError("The Report sheet contains unreadable cells.") from None
            if cells is None:
                break
            index = len(rows) + 1
            limit = MAX_ROWS + (7 if sheet_name == "Summary" else 2 if width == 4 or sheet_name == "Print log" else 1)
            check(index <= limit,
                  "The print log exceeds 10,000 parts.")
            if (sheet_name == "Print log" and index > 1 and len(cells) in (2, 3)
                    and cells[0].data_type == "s" and cells[0].value == "Material rate USD/g"
                    and cells[1].data_type == "n" and cells[1].value is not None
                    and (len(cells) == 2 or cells[2].value is None)):
                rows.append((cells[0].value, cells[1].value, None))
                continue
            check(len(cells) == width and all(
                getattr(cell, "row", None) == index and cell.column == column
                and cell.data_type == ("s" if index == 1 or column == 1 else "n")
                and cell.value is not None
                for column, cell in enumerate(cells, 1)),
                f"Check Report row {index}. Use a part name and literal numbers without blanks or formulas.")
            rows.append(tuple(cell.value for cell in cells))
        check(height is None or height == len(rows), "The reported sheet size differs from the actual rows.")
        return rows
    finally:
        book.close()


def _csv_rows(raw):
    try:
        reader = csv.reader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        rows = []
        for row in reader:
            check(len(rows) <= MAX_ROWS, "The print log exceeds 10,000 parts.")
            check(len(row) == 3, f"Use exactly three columns on CSV row {len(rows) + 1}.")
            rows.append(tuple(row))
        return rows
    except (csv.Error, UnicodeError):
        raise ValueError("Use a UTF-8 CSV file with valid quoting.") from None


def inspect_log(raw, ext=".xlsx", *, expected_sha256=None):
    """Normalize one complete print log, retaining its original worksheet row numbers."""
    check(isinstance(raw, bytes) and 0 < len(raw) <= SIZES, "Use a nonempty print log up to 8 MB.")
    if expected_sha256 is not None:
        check(hashlib.sha256(raw).hexdigest() == expected_sha256, "The source changed. Start a new request.")
    ext = ext.lower()
    check(ext in (".csv", ".xlsx"), "Use an XLSX or CSV print log.")
    lines = _csv_rows(raw) if ext == ".csv" else _xlsx_rows(raw, 3)
    check(lines and lines[0] == HEADERS, "Use the headers Part, Planned_g and Used_g in that order.")
    return _parts(lines[1:])


def inspect_dated_log(raw):
    """Read a CSV with an ISO date and the standard three print-log columns."""
    check(isinstance(raw, bytes) and 0 < len(raw) <= SIZES, "Use a nonempty print log up to 8 MB.")
    try:
        reader = csv.reader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        check(tuple(next(reader, ())) == DATED_HEADERS, "Use Date, Part, Planned_g and Used_g.")
        dates, rows = [], []
        for line in reader:
            check(len(rows) < MAX_ROWS and len(line) == 4, "Check the dated print-log rows.")
            stamp = line[0]
            check(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", stamp),
                  "Use an ISO date in each dated print-log row.")
            value = date.fromisoformat(stamp)
            check(value.year >= 1900, "Use dates from 1900 onward.")
            dates.append(value)
            rows.append(line[1:])
    except (csv.Error, UnicodeError):
        raise ValueError("Use a UTF-8 CSV file with valid quoting.") from None
    return _parts(rows), tuple(dates)

def project_input(raw, ext):
    """Read the standard format or the exact Maker layout for a reviewed project report."""
    if ext != ".xlsx":
        return inspect_log(raw, ext), None
    lines = _xlsx_rows(raw, 3, maker=True)
    if lines and lines[0] == HEADERS:
        return _parts(lines[1:]), None
    check(len(lines) >= 3 and lines[0] == ("Part", "Planned grams", "Actual grams")
          and lines[-1][0] == "Material rate USD/g" and lines[-1][2] is None
          and re.fullmatch(r"[0-9]{1,4}(?:[.][0-9]{1,6})?", str(lines[-1][1])),
          "Use the Maker print-log headers and a final literal Material rate USD/g row.")
    rate = Decimal(str(lines[-1][1]))
    check(rate > 0, "Use a positive material rate.")
    return _parts(lines[1:-1]), rate


def _parts(lines):
    check(0 < len(lines) <= MAX_ROWS, "Use 1 to 10,000 parts.")
    rows = []
    for i, (part, planned, used) in enumerate(lines, 2):
        check(isinstance(part, str) and part.strip() and len(part) <= 120 and not CONTROL.search(part),
              f"Use a part name of 1 to 120 characters in A{i}.")
        for col, value in (("B", planned), ("C", used)):
            check(GRAMS.fullmatch(str(value)),
                  f"Use 0 to 99,999,999.999 grams with up to three decimal places in {col}{i}.")
        rows.append(LogRow(i, part, Decimal(str(planned)), Decimal(str(used))))
    return tuple(rows)


def compute_differences(rows):
    """Cross-check the row differences against two independent column sums."""
    rows = tuple(rows)
    check(0 < len(rows) <= MAX_ROWS, "Use 1 to 10,000 parts.")
    with localcontext() as ctx:
        ctx.prec = 32
        planned = sum(row.planned for row in rows)
        used = sum(row.used for row in rows)
        differences = tuple(row.used - row.planned for row in rows)
        total = sum(differences)
        check(total == used - planned, "The differences and column totals disagree.")
        return Report(rows, differences, planned, used, total)


def print_log_row_summary(raw, ext):
    """Small complete literal print log: supply checked row arithmetic to chat.

    Only complete, supported logs supply these values. Other sources use
    the ordinary column summary.
    """
    try:
        rows = inspect_log(raw, ext)
        if len(rows) > 32:
            return None
        report = compute_differences(rows)
    except ValueError:
        return None

    def percent(extra, plan):
        if not plan:
            return None
        with localcontext() as ctx:
            ctx.prec = 32
            return str((extra * 100 / plan).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))

    return {
        "scope": "Complete literal print log. Percentage values use each row's own plan and are rounded to one decimal place. Null means zero planned grams.",
        "parts": [dict(source_row=row.row, part=row.part, planned_g=str(row.planned),
                       used_g=str(row.used), difference_g=str(extra),
                       percent_over_own_plan=percent(extra, row.planned))
                  for row, extra in zip(report.rows, report.differences)],
        "total": dict(planned_g=str(report.planned), used_g=str(report.used),
                      difference_g=str(report.total),
                      percent_over_total_plan=percent(report.total, report.planned)),
    }


# Only answer a single unambiguous question about an attached three-column log.
# Keep these read-only calculations separate from the write and launch path.
_PART = r"(?:the )?(?P<part>[\w][\w '.&()-]{0,119}?)"
_EXCESS = r"(?:the )?(?:total )?(?:extra (?:grams|material|filament)|excess|overrun)"
_QUESTIONS = (
    ("share", rf"what (?:share|percentage|percent) of {_EXCESS} (?:came|comes) from {_PART}"),
    ("share", rf"what (?:share|percentage|percent) of {_EXCESS} did {_PART} (?:use|account for)"),
    ("plan", rf"how far over (?:its )?(?:own )?plan was {_PART},? as a percentage"),
    ("plan", rf"by what (?:percentage|percent) did {_PART} exceed (?:its )?(?:own )?plan"),
)


def percentage_answer(question, raw, ext):
    """Return an evidence-backed answer or None for ordinary model handling."""
    prompt = " ".join(question.casefold().split()).rstrip("?.")
    for kind, pattern in _QUESTIONS:
        match = re.fullmatch(pattern, prompt)
        if match:
            break
    else:
        return None
    try:
        report = compute_differences(inspect_log(raw, ext))
    except ValueError:
        return None
    part = match["part"]
    def name(row):
        return " ".join(row.part.casefold().split())
    hits = [r for r in report.rows if name(r) == part]
    if not hits:
        hits = [r for r in report.rows if name(r).endswith(" " + part)]
    if len(hits) != 1:
        return "I couldn't identify one matching part. Use a unique part name from column A."
    row = hits[0]
    extra = report.differences[row.row - 2]
    source = "Report " if ext == ".xlsx" else "CSV "
    evidence = (f"{source}row {row.row}, C{row.row} minus B{row.row} "
                f"gives {row.used} g − {row.planned} g = {extra} g.")
    if kind == "share":
        base = report.total
        evidence += f" The whole log used {report.used} g against {report.planned} g planned."
        if base <= 0:
            return f"There was no net overrun. Its percentage share is undefined. {evidence}"
        if any(d < 0 for d in report.differences):
            return (f"{evidence} Some parts used less than planned. Should I use net extra grams "
                    "or count only parts that exceeded their plan?")
    else:
        base = row.planned
        if not base:
            return f"The plan for {row.part} was zero, so the percentage is undefined. {evidence}"
    with localcontext() as ctx:
        ctx.prec = 32
        percent = (extra * 100 / base).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        if kind == "share":
            answer = f"{row.part} accounted for {percent}% of the total extra grams."
        elif not extra:
            answer = f"{row.part} matched its plan exactly (0.0% over)."
        else:
            answer = f"{row.part} was {abs(percent)}% {'over' if extra > 0 else 'under'} its plan."
        return f"{answer}\n\n{evidence} {extra} g ÷ {base} g × 100 = {percent}%."


def _xlsx_bytes(book, *, formula_cache=None):
    """Omit volatile metadata so a retry with the same runtime has the same digest."""
    book.properties.creator = "Relay"
    source, result = BytesIO(), BytesIO()
    book.save(source)
    with ZipFile(source) as archive, ZipFile(result, "w") as stable:
        for name in archive.namelist():
            data = archive.read(name)
            if name == "docProps/core.xml":
                root = etree.fromstring(data)
                for tag in ("created", "modified"):
                    for node in root.findall("{http://purl.org/dc/terms/}" + tag):
                        root.remove(node)
                data = etree.tostring(root)
            if formula_cache and name == "xl/worksheets/sheet1.xml":
                root = etree.fromstring(data)
                ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
                for cell in root.iter(ns+"c"):
                    if cell.get("r") not in formula_cache:
                        continue
                    value = formula_cache[cell.get("r")]
                    stored = cell.find(ns+"v")
                    stored.text = None if value is None else str(value)
                    if value is None:
                        cell.set("t","str")
                data = etree.tostring(root)
            stable.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
    return result.getvalue()


def write_formula_copy(report, *, dates=()):
    """Build and reopen a filtered print log with only our own formulas."""
    check(report == compute_differences(report.rows), "The print log changed before export.")
    book = Workbook()
    sheet = book.active
    sheet.title = "Report"
    sheet.freeze_panes = "A2"
    check(not dates or (len(dates) == len(report.rows) and len(dates) >= 2),
          "A chart needs at least two dated rows.")
    headers = (*HEADERS, "Excess_g", "Pct_over_plan", *(("Date",) if dates else ()))
    sheet.append(headers)
    formulas = {}
    cache = {}

    def metric(address, formula, result, percent=False):
        sheet[address] = formula
        if percent:
            sheet[address].number_format = "0.00%"
        formulas[address] = formula
        cache[address] = result

    with localcontext() as ctx:
        ctx.prec = 32
        for index,(row,extra) in enumerate(zip(report.rows,report.differences),2):
            sheet.append((row.part,row.planned,row.used))
            sheet[f"A{index}"].data_type = "s"
            if dates:
                cell = sheet[f"F{index}"]
                cell.value = dates[index - 2]
                cell.number_format = "yyyy-mm-dd"
            metric(f"D{index}",f"=C{index}-B{index}",extra)
            metric(f"E{index}",f'=IF(B{index}=0,"",D{index}/B{index})',
                   extra/row.planned if row.planned else None,True)
        end = sheet.max_row
        total = end+1
        sheet.cell(total,1,"Total")
        metric(f"B{total}",f"=SUM(B2:B{end})",report.planned)
        metric(f"C{total}",f"=SUM(C2:C{end})",report.used)
        metric(f"D{total}",f"=C{total}-B{total}",report.total)
        metric(f"E{total}",f'=IF(B{total}=0,"",D{total}/B{total})',
               report.total/report.planned if report.planned else None,True)
    last_column = "F" if dates else "E"
    sheet.auto_filter.ref = f"A1:{last_column}{end}"
    if dates:
        add_used_by_date_chart(sheet, end)
    for col in ("ABCDEF" if dates else "ABCDE"):
        sheet.column_dimensions[col].width = 24
    for index in (1,total):
        for cell in sheet[index]:
            cell.font = Font(bold=True)

    raw = _xlsx_bytes(book,formula_cache=cache)
    verify_zip(raw)
    expected_rows = [(row.part,float(row.planned),float(row.used)) for row in report.rows]
    for data_only in (False,True):
        reopened = load_workbook(BytesIO(raw),read_only=True,data_only=data_only,keep_links=False)
        try:
            ws = reopened["Report"]
            check(reopened.sheetnames == ["Report"] and ws.max_row==total and ws.max_column==len(headers)
                  and tuple(cell.value for cell in ws[1])==headers and ws[f"A{total}"].value=="Total",
                  "The generated workbook does not contain the complete report.")
            rows = list(ws.iter_rows(min_row=2,max_row=end,max_col=3))
            check([(label.value,float(p.value),float(u.value)) for label,p,u in rows]==expected_rows
                  and all(label.data_type=="s" for label,_,_ in rows),
                  "The exported input rows changed.")
            for address,formula in formulas.items():
                cell = ws[address]
                value = cell.value
                if data_only:
                    expected = cache[address]
                    valid = (value is None if expected is None else
                             type(value) in (float,int) and isclose(value,float(expected),rel_tol=1e-14,abs_tol=1e-15))
                else:
                    valid = cell.data_type=="f" and value==formula
                check(valid and (not address.startswith("E") or cell.number_format=="0.00%"),
                      f"Workbook metric {address} failed verification.")
        finally:
            reopened.close()
    if dates:
        reopened = load_workbook(BytesIO(raw), keep_links=False)
        try:
            ws = reopened["Report"]
            check(ws.freeze_panes == "A2" and ws.auto_filter.ref == f"A1:F{end}"
                  and all(isinstance(ws[f"F{i}"].value, datetime)
                          and ws[f"F{i}"].value.date() == stamp
                          for i, stamp in enumerate(dates, 2)),
                  "The saved workbook lost its dates, filter, or frozen header.")
            verify_used_by_date_chart(ws, end)
        finally:
            reopened.close()
    return raw


def project_summary(report, rate):
    """Ordered literal metrics. Net shares use signed differences and a positive net denominator."""
    with localcontext() as ctx:
        ctx.prec = 32
        rows = [
            ("Planned grams", report.planned), ("Actual grams", report.used),
            ("Net excess grams", report.total),
            ("Positive-only excess grams", sum((max(Decimal(0), d) for d in report.differences), Decimal(0))),
        ]
        if rate is not None:
            cost = (report.used * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            check(cost < Decimal("10000000000000"), "The material cost exceeds Excel's exact cents range.")
            rows.extend((("Material rate USD/g", rate), ("Actual material cost USD", cost)))
        if report.total > 0:
            rows.extend((f"Row {row.row} ({row.part}) share of net excess (%)",
                         (difference * 100 / report.total).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
                        for row, difference in zip(report.rows, report.differences))
        return tuple(rows)


def write_copy(report, *, chart=False, project=False, rate=None):
    """Stage a new workbook in memory. Never copy source formulas, macros, or links."""
    check(report == compute_differences(report.rows), "The print log report changed before export.")
    book = Workbook()
    sheet = book.active
    sheet.title = "Report"
    sheet.freeze_panes = "A2"
    sheet.append(OUTPUT_HEADERS)
    for row, difference in zip(report.rows, report.differences):
        sheet.append((row.part, row.planned, row.used, difference))
        # Even a part name starting with '=' must remain inert in Excel.
        sheet.cell(row.row, 1).data_type = "s"
    sheet.append(("Total", report.planned, report.used, report.total))
    sheet.auto_filter.ref = f"A1:D{sheet.max_row - 1}"
    sheet.column_dimensions["A"].width = min(60, max(18, max(len(r.part) for r in report.rows) + 3))
    for col in "BCD":
        sheet.column_dimensions[col].width = 24
    for cells, bg, fg in ((sheet[1], "17564D", "FFFFFF"), (sheet[sheet.max_row], "E1F0EA", "14382D")):
        for cell in cells:
            cell.font = Font(bold=True, color=fg)
            cell.fill = PatternFill(fill_type="solid", fgColor=bg)
    if chart:
        add_difference_chart(sheet)
    if project:
        summary = book.create_sheet("Summary")
        summary.append(("Metric", "Value"))
        for label, value in project_summary(report, rate):
            summary.append((label, value))
        summary.column_dimensions["A"].width = 42
        summary.column_dimensions["B"].width = 24
        for cell in summary[1]:
            cell.font = Font(bold=True)
    return _xlsx_bytes(book)


def verify_copy(raw, expected, *, chart=False, project=False, rate=None):
    """Reopen the staged or saved XLSX and independently verify every value."""
    rows = _xlsx_rows(raw, 4, summary=project)
    check(len(rows) == len(expected.rows) + 2 and rows[0] == OUTPUT_HEADERS,
          "The saved print log has unexpected headers or rows.")
    with localcontext() as ctx:
        ctx.prec = 32
        planned = used = extra = Decimal(0)
        for index, (values, source) in enumerate(zip(rows[1:-1], expected.rows), 2):
            part, p, u, d = values
            p, u, d = Decimal(str(p)), Decimal(str(u)), Decimal(str(d))
            check((index, part, p, u) == (source.row, source.part, source.planned, source.used)
                  and d == u - p == expected.differences[index - 2],
                  f"Report row {index} failed verification.")
            planned += p
            used += u
            extra += d
        last = rows[-1]
        totals = tuple(Decimal(str(v)) for v in last[1:])
        check(last[0] == "Total" and totals == (planned, used, extra)
              == (expected.planned, expected.used, expected.total) and used - planned == extra,
              "The saved print log totals failed verification.")
    if project:
        summary = _xlsx_rows(raw, 2, sheet_name="Summary", summary=True)
        check(summary and summary[0] == ("Metric", "Value")
              and tuple((key, Decimal(str(value))) for key, value in summary[1:]) == project_summary(expected, rate),
              "The saved workbook summary failed verification.")
    if chart:
        book = load_workbook(BytesIO(raw), keep_links=False)
        try:
            verify_difference_chart(book.active, len(expected.rows) + 1)
        finally:
            book.close()
    return True
