"""Reconcile one monthly expense CSV from exact source values."""

import csv
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO, StringIO
import re

from desk import check, verify_zip

VERIFIED_EXPENSES = "# relay-verified-expenses\n"
_HEADINGS = {"receipt", "date", "merchant", "currency", "amount"}
_AMOUNT = re.compile(r"[+-]?\d{1,10}(?:\.\d{1,2})?")


def _records(raw):
    return csv.reader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)


def _headings(row):
    return ["receipt" if cell.strip().casefold() == "receipt id" else cell.strip().casefold() for cell in row]


def recognizes(raw):
    try:
        headers = _headings(next(_records(raw), ()))
        return len(headers) == len(_HEADINGS) and set(headers) == _HEADINGS
    except (UnicodeDecodeError, csv.Error):
        return False


def reconcile(raw, month, currency):
    """Filter by month and currency, count exact duplicate receipts once and total the signed amounts."""
    check(recognizes(raw), "Attach a CSV with Receipt, Date, Merchant, Currency and Amount columns.")
    check(type(month) is str and re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", month)
          and type(currency) is str and re.fullmatch(r"[A-Z]{3}", currency),
          "Provide one month and one three-letter currency for the expense report.")
    check(len(raw) <= 24000, "Use an expense CSV of up to 24,000 bytes.")
    reader = _records(raw)
    headers = _headings(next(reader))
    included, excluded, seen = [], [], {}
    try:
        for row_number, values in enumerate(reader, 2):
            check(row_number <= 1001, "Use at most 1,000 CSV expense records.")
            if not values:
                continue
            check(len(values) == len(headers), f"Expense CSV record {row_number} has the wrong number of fields.")
            row = dict(zip(headers, (value.strip() for value in values)))
            key, stamp, merchant, code, amount = (row[name] for name in ("receipt", "date", "merchant", "currency", "amount"))
            if not stamp or not code:
                reason = "Date or currency unrecorded"
            elif code.upper() != currency:
                reason = f"Different currency ({code})"
            else:
                try:
                    day = date.fromisoformat(stamp)
                except ValueError:
                    raise ValueError(f"Use a valid ISO date for expense record {row_number}.") from None
                if day.isoformat() != stamp:
                    raise ValueError(f"Use YYYY-MM-DD for expense record {row_number}.")
                if stamp[:7] != month:
                    reason = f"Outside {month} ({stamp})"
                elif not key:
                    reason = "Receipt ID unrecorded"
                else:
                    record = (day, merchant, code.upper(), amount)
                    if key in seen:
                        check(seen[key] == record, f"Conflicting rows for receipt {key}. Confirm which row to keep.")
                        reason = "Identical duplicate receipt already counted"
                    elif not amount:
                        seen[key] = record
                        reason = "Amount unrecorded"
                    else:
                        check(_AMOUNT.fullmatch(amount), f"Use a signed decimal amount with up to two places in expense record {row_number}.")
                        seen[key] = record
                        included.append((key, day, Decimal(amount), merchant))
                        continue
            excluded.append((row_number, key, reason))
    except csv.Error:
        raise ValueError("The expense CSV has invalid quoting. Fix the source before reconciling.") from None
    return included, excluded


def summary(name, month, currency, included, excluded):
    total = sum((record[2] for record in included), Decimal(0))
    answer = [f"Verified net for {month}: **{total:.2f} {currency}** ({len(included)} included receipts from `{name}`)."]
    answer.extend(f"- {key} · {day} · {amount:.2f} {currency} · {merchant or 'merchant unrecorded'}"
                  for key, day, amount, merchant in included)
    if excluded:
        answer += ["", "Excluded records"]
        answer.extend(f"- {key or 'No receipt ID'} (record {number}) · {reason}"
                      for number, key, reason in excluded)
    return "\n".join(answer)


def write_expenses(raw, month, currency):
    from openpyxl import Workbook, load_workbook
    from workbook import _xlsx_bytes

    included, excluded = reconcile(raw, month, currency)
    book = Workbook()
    sheet = book.active
    sheet.title = "Receipts"
    sheet.freeze_panes = "A2"
    sheet.append(("Receipt ID", "Date", f"Amount ({currency})", "Merchant"))
    for key, day, amount, merchant in included:
        sheet.append((key, day, amount, merchant or None))
        sheet.cell(sheet.max_row, 1).data_type = "s"
        sheet.cell(sheet.max_row, 3).number_format = "0.00"
        if merchant:
            sheet.cell(sheet.max_row, 4).data_type = "s"
    last = sheet.max_row
    sheet.auto_filter.ref = f"A1:D{last}"
    formula = f"=SUM(C2:C{last})" if included else "=SUM(0)"
    sheet.append(("Total", None, formula))
    total_cell = sheet.cell(sheet.max_row, 3)
    total_cell.number_format = "0.00"
    notes = book.create_sheet("Exclusions")
    notes.freeze_panes = "A2"
    notes.append(("CSV record", "Receipt ID", "Reason"))
    for record in excluded:
        notes.append(record)
        notes.cell(notes.max_row, 2).data_type = "s"
    for tab, widths in ((sheet, (18, 16, 18, 28)), (notes, (14, 18, 42))):
        for column, width in zip("ABCD", widths):
            tab.column_dimensions[column].width = width
    total = sum((row[2] for row in included), Decimal(0))
    data = _xlsx_bytes(book, formula_cache={total_cell.coordinate: total})
    verify_zip(data)
    for cached in (False, True):
        reopened = load_workbook(BytesIO(data), read_only=True, data_only=cached, keep_links=False)
        try:
            rows = list(reopened["Receipts"].values)[1:-1]
            values = [(key, stamp.date() if isinstance(stamp, datetime) else stamp, Decimal(str(amount)), merchant or "")
                      for key, stamp, amount, merchant in rows]
            cell = reopened["Receipts"][total_cell.coordinate]
            notes = [(number, receipt or "", reason) for number, receipt, reason in
                     list(reopened["Exclusions"].values)[1:]]
            check(values == included and notes == excluded
                  and (Decimal(str(cell.value)) == total if cached else cell.data_type == "f" and cell.value == formula),
                  "The saved workbook did not preserve the reviewed expense reconciliation.")
        finally:
            reopened.close()
    return data
