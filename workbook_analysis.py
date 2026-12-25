"""Profile typed table cells and format deterministic workbook findings."""

from collections import Counter
from decimal import Decimal, localcontext
import re
from statistics import correlation, median, quantiles


IDENTIFIER = re.compile(r"(?:^| )(?:id|identifier|sku|barcode|code|zip|postcode|isbn|upc|"
                        r"(?:invoice|account|serial|part|order|phone)(?: number| no| #)?)$")


def _display(value):
    return str(value.quantize(Decimal(1))) if value == value.to_integral_value() and abs(value) < 1e16 else format(value, ".8g")


def _numeric_profile(points):
    values = [value for _, value in points]
    low, high = min(values), max(values)
    unusual = []
    if len(values) >= 4:
        q1, _, q3 = quantiles(values, n=4, method="inclusive")
        spread = (q3 - q1) * Decimal("1.5")
        unusual = [(row, value) for row, value in points if not q1 - spread <= value <= q3 + spread]
    middle = median(values)
    strongest = sorted(unusual, key=lambda point: (-abs(point[1] - middle), point[0]))[:3]
    flagged_rows = {row for row, _ in unusual}
    regular = [(row, value) for row, value in points if row not in flagged_rows]
    trend = "Too few values"
    if len(regular) >= 3:
        positions, levels = zip(*regular)
        minimum, maximum = min(levels), max(levels)
        if minimum == maximum:
            trend = "Flat"
        else:
            normalized = [float((value - minimum) / (maximum - minimum)) for value in levels]
            coefficient = correlation(positions, normalized)
            trend = "Rising" if coefficient >= 0.5 else "Falling" if coefficient <= -0.5 else "No clear direction"
    return dict(min=_display(low), max=_display(high), median=_display(middle),
                mean=_display(sum(values) / len(values)), trend=trend, outlierCount=len(unusual),
                outliers=[dict(row=row, value=_display(value)) for row, value in strongest])


def profile_columns(headers, rows, *, first_row=2):
    """Profile finite typed numbers and text, preserving source row numbers across blanks."""
    columns = []
    with localcontext() as ctx:
        ctx.prec = 32
        for index, header in enumerate(headers):
            present = [(row_number, row[index]) for row_number, row in enumerate(rows, first_row)
                       if index < len(row) and row[index] is not None and str(row[index]).strip()]
            numeric = []
            counts = Counter()
            for row_number, value in present:
                if type(value) in (int, float, Decimal):
                    number = Decimal(str(value))
                    if number.is_finite():
                        numeric.append((row_number, number))
                        value = number.normalize()
                counts[value] += 1
            column = dict(name=_preview(header, 120), missing=len(rows) - len(present), distinct=len(counts))
            if numeric and len(numeric) == len(present):
                column.update(kind="Numeric", **_numeric_profile(numeric))
            else:
                column.update(kind="Mixed" if numeric else "Text" if counts else "Empty",
                              frequent=[dict(value=_preview(str(value), 120), count=count)
                                        for value, count in counts.most_common(3)])
            columns.append(column)
    return dict(rowCount=len(rows), columns=columns,
                missingCount=sum(column["missing"] for column in columns))


def _preview(value, size):
    value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "�", value)
    value = " ".join(value.split())
    return value if len(value) <= size else value[:size - 1] + "…"


def findings_rows(profile, source=None):
    """Return a seven-column findings block suitable for literal XLSX cells."""
    rows = [("Automatic findings", source),
            ("Data rows", profile["rowCount"], "Columns", len(profile["columns"]),
             "Missing cells", profile["missingCount"]),
            ("Column", "Type", "Missing data", "Distinct", "Distribution", "Row-order trend", "Potential outliers")]
    for column in profile["columns"]:
        missing = column["missing"]
        if column["kind"] == "Numeric":
            distribution = (f"Min {column['min']} · Max {column['max']}\n"
                            f"Mean {column['mean']} · Median {column['median']}")
            outliers = "\n".join(f"Row {item['row']}: {item['value']}" for item in column["outliers"])
            if outliers:
                outliers = f"{column['outlierCount']} flagged\n" + outliers
        else:
            distribution = "\n".join(f"{_preview(item['value'], 24)} ({item['count']})"
                                     for item in column["frequent"])
            outliers = ""
        warning = f"{missing} of {profile['rowCount']} blank" if missing else "0"
        rows.append((_preview(column["name"], 40), column["kind"], warning, column["distinct"],
                     distribution or None, column.get("trend"), outliers or None))
    return rows
