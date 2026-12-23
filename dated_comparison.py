"""Conservative comparisons across dated, freshly verified Library quotes."""
from datetime import date
from decimal import Decimal
import re


_LINE = re.compile(
    r"(?P<date>\d{4}-\d\d-\d\d)(?:\s*[|:–-]\s*|\s+)"
    r"(?P<label>[A-Za-z][A-Za-z0-9 -]{0,55}?)"
    r"(?:\s*(?:=|:)\s*|\s+(?:was|is)\s+)"
    r"(?P<value>(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,6})?)\s+"
    r"(?P<unit>units?|items?|pieces?|kg|g|mm|cm|hours?|minutes?)\.?", re.ASCII | re.I)


def summarize(hits):
    """Compare like labels and units only. Never infer chronology from indexing times."""
    groups = {}
    for number, hit in enumerate(hits):
        if hit.get("locator", {}).get("ocr"):
            continue
        match = _LINE.fullmatch(hit["quote"].strip())
        if not match:
            continue
        try:
            when = date.fromisoformat(match["date"])
        except ValueError:
            continue
        name = " ".join(match["label"].split())
        unit = match["unit"]
        key = (name.casefold(), unit.casefold())
        groups.setdefault(key, []).append((when, number, match["value"], name, unit))
    result = []
    for entries in groups.values():
        if len(entries) != 2:
            continue
        (first, i, a, label, unit), (last, j, b, _, _) = sorted(entries)
        change = Decimal(b) - Decimal(a)
        if not change or hits[i]["id"] == hits[j]["id"]:
            continue
        if first==last:
            text=f"{label} has conflicting values on {first}. The sources report {a} and {b} {unit}."
        else:
            text=f"{label} changed from {a} {unit} on {first} to {b} {unit} on {last}."
        result.append(dict(text=text, first=i, second=j))
    return result
