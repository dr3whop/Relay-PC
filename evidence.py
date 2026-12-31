"""Fixed, read-only checks for one authorized Relay Files print log.

The caller supplies the exact attachment name and bytes. A prior calculation,
if supplied, is data to check, never an instruction or a source of answer text.
"""
from collections.abc import Callable
from dataclasses import dataclass, fields, is_dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext
from hashlib import sha256
from pathlib import Path
import re
from typing import Literal

from desk import SIZES, check, safe_name
from workbook import _QUESTIONS, Report, compute_differences, inspect_log


Metric = Literal["totals", "overall", "difference", "share", "plan", "cost", "ambiguous"]
Base = Literal["total plan", "total excess", "part plan"]
Status = Literal["checked", "corrected", "clarify", "unavailable", "conflict"]


@dataclass(frozen=True)
class Request:
    metric: Metric
    part: str | None = None  # No part on a share/difference question asks for the largest.
    compare: bool = False
    dollars_per_kg: Decimal | None = None


@dataclass(frozen=True)
class Source:
    name: str
    sha256: str
    sheet: Literal["CSV", "Report"]
    last_row: int


@dataclass(frozen=True)
class Amounts:
    planned_cells: str
    used_cells: str
    planned: Decimal
    used: Decimal
    difference: Decimal
    row: int | None = None
    part: str | None = None
    unit: Literal["g"] = "g"


@dataclass(frozen=True)
class Percentage:
    base: Base
    numerator_g: Decimal
    denominator_g: Decimal
    value: Decimal | None  # Undefined if the denominator is not positive.
    unit: Literal["%"] = "%"


@dataclass(frozen=True)
class Cost:
    extra_kg: Decimal
    dollars: Decimal


@dataclass(frozen=True)
class Evidence:
    source: Source
    request: Request
    totals: Amounts
    selected: Amounts | None
    percentages: tuple[Percentage, ...]
    cost: Cost | None = None


@dataclass(frozen=True)
class Verification:
    status: Status
    answer: str
    evidence: Evidence | None = None
    rechecks: int = 0

    @property
    def event(self) -> str:
        return {
            "checked": "Checked print log cells and arithmetic",
            "corrected": "Rechecked the source and corrected a conflicting calculation",
            "clarify": "The calculation needs clarification",
            "unavailable": "Could not verify the print log",
            "conflict": "The source or calculation still disagrees after one recheck",
        }[self.status]


# Recognize complete requests only. A follow-up action belongs to normal routing.
# The price must come from the question. No default rate or inferred currency.
_PRICE = r"(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,2})?"
_RATE = (rf"(?:(?:\$ ?|usd )(?P<amount>{_PRICE})|(?P<words>{_PRICE}) (?:dollars?|usd))"
         r"(?: ?/ ?| (?:per|a) )(?:kg|kilo(?:gram)?)")
_EXTRA = r"(?:all (?:of )?(?:the )?|the (?:total )?)extra (?:filament|material)"
_COST = (rf"(?:(?:what|how much) (?:did|does|would) {_EXTRA} cost|"
         rf"what (?:is|was) the cost of {_EXTRA})")
_COST_QUESTIONS = (re.compile(rf"at {_RATE},? {_COST}"), re.compile(rf"{_COST} at {_RATE}"))
_PART = r"(?:the )?(?P<part>[\w][\w '.&()-]{0,119}?)"
_TOTALS = r"total (?:the )?(?:two numeric columns|planned and (?:actual|used) grams(?: in the (?:csv|workbook|print log))?)"
_OVERALL = r"(?:calculate (?:the extra grams and )?percent(?:age)? over plan|what (?:is|was) the overrun as a percentage of plan)"
_OTHER = (
    ("overall", rf"{_TOTALS}[.?] {_OVERALL}"),
    ("overall", r"(?:calculate (?:the )?(?:overall|total) percent(?:age)? over plan|what (?:is|was) the (?:total )?overrun as a percentage of plan)"),
    ("totals", rf"(?:{_TOTALS}|what (?:is|was) the total (?:difference|extra weight|overrun) in grams)"),
    ("share", r"which part accounts? for the largest share of the (?:total )?extra (?:grams|material|filament)"),
    ("share", rf"what fraction of the (?:total )?extra (?:grams|material|filament) (?:came|comes) from {_PART},? as a percentage"),
    ("difference", r"which (?:part|row) (?:used the most extra filament|(?:is|was) most over plan)(?:,? and by how many grams|\? by how much)?"),
    ("difference", rf"what (?:is|was) the difference (?:in grams )?for {_PART}"),
    ("difference", rf"how many extra grams did {_PART} use"),
    ("difference", rf"how many grams (?:over|under)(?: its)? plan was {_PART}"),
    ("plan", rf"what percentage over (?:its )?(?:own )?plan was {_PART}"),
    ("plan", rf"what percentage was {_PART} over (?:its )?(?:own )?plan"),
    ("ambiguous", r"calculate (?:the )?percent(?:age)? over plan"),
    ("ambiguous", rf"what (?:is|was) {_PART}['’]s percentage"),
    ("ambiguous", rf"what percentage (?:for|was) {_PART}"),
)


def parse_question(question: str) -> Request | None:
    if not isinstance(question, str) or len(question) > 512:
        return None
    text = " ".join(question.casefold().split()).rstrip("?.")
    if re.search(r"\b(?:and|then|also) (?:please )?(?:save|write|export|send|open|create|make|edit|launch)\b", text):
        return None
    compare = text.endswith(". compare its share with its own percentage over plan")
    text = text.removesuffix(". compare its share with its own percentage over plan")
    text = re.sub(r"[.?] show the (?:(?:source cells and )?calculation|cells and the math)$", "", text)
    if not compare:
        for pattern in _COST_QUESTIONS:
            if match := pattern.fullmatch(text):
                return Request("cost", dollars_per_kg=Decimal(match["amount"] or match["words"]))
    for metric, pattern in (*_QUESTIONS, *_OTHER):
        match = re.fullmatch(pattern, text)
        if match and (not compare or metric == "share"):
            part = match.groupdict().get("part")
            if part and (". " in part or " then " in part):
                return None
            return Request(metric, part, compare)
    return None


_WORD_REPORT = re.compile(
    r"(?:please )?(.{1,512}?)(?:[.?] |,? (?:and |then |and then ))(?:please )?"
    r"(?:save|export|write|put) (?:it|(?:the |this )?(?:answer|calculation|results?)) "
    r"(?:as|in|into|to) (?:a )?(?:new )?(?:word (?:document|doc|file)|docx)[.!?]?", re.I)


def report_question(prompt: str) -> str | None:
    """Recognize one supported question followed by an explicit Word request."""
    if not isinstance(prompt, str) or len(prompt) > 700:
        return None
    match = _WORD_REPORT.fullmatch(" ".join(prompt.split()))
    if match and parse_question(match[1]):
        return match[1]
    return None


class _Clarify(Exception):
    """A source can be readable without determining one answer."""


class _Conflict(Exception):
    """Recompute from the same revision at most once."""


def _selection(request: Request, report: Report) -> Amounts:
    if request.part is None:
        largest = max(report.differences)
        matches = [row for row, extra in zip(report.rows, report.differences) if extra == largest]
        if len(matches) != 1:
            raise _Clarify("Several rows tie for the largest difference. Ask for a specific part by name.")
    else:
        names = [(" ".join(row.part.casefold().split()), row) for row in report.rows]
        matches = [row for name, row in names if name == request.part]
        if not matches:
            matches = [row for name, row in names if name.endswith(" " + request.part)]
        if len(matches) != 1:
            raise _Clarify("I couldn't identify one matching part. Use a unique part name from column A.")
    row = matches[0]
    return Amounts(f"B{row.row}", f"C{row.row}", row.planned, row.used,
                   report.differences[row.row - 2], row.row, row.part)


def _ratio(base: Base, extra: Decimal, denominator: Decimal) -> Percentage:
    value = None
    if denominator > 0:
        value = (extra * 100 / denominator).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return Percentage(base, extra, denominator, value)


def _calculate(request: Request, source: Source, report: Report) -> Evidence:
    totals = Amounts(f"B2:B{source.last_row}", f"C2:C{source.last_row}",
                     report.planned, report.used, report.total)
    selected, percentages, cost = None, [], None
    if request.metric in ("share", "cost") and min(report.differences) < 0 < max(report.differences):
        raise _Clarify("Some parts used less than planned. Should the base be the net difference "
                       "or just the extra grams from parts that exceeded their plan?")
    if request.metric == "overall":
        percentages.append(_ratio("total plan", report.total, report.planned))
    elif request.metric == "cost":
        # Convert the full verified overrun, rounding only the final charge.
        # A log entirely at or below plan has no extra material to charge for.
        kilograms = max(Decimal(0), report.total) / 1000
        dollars = (kilograms * request.dollars_per_kg).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        cost = Cost(kilograms, dollars)
    elif request.metric in ("difference", "share", "plan"):
        # Don't invent a numerator when no part exceeded its plan.
        if request.part is not None or max(report.differences) > 0:
            selected = _selection(request, report)
            if request.metric == "share":
                percentages.append(_ratio("total excess", selected.difference, report.total))
            if request.metric == "plan" or request.compare:
                percentages.append(_ratio("part plan", selected.difference, selected.planned))
    return Evidence(source, request, totals, selected, tuple(percentages), cost)


def _verify_percentages(request: Request, report: Report, facts: Evidence) -> None:
    """Check the requested bases and rounded values independently of _ratio."""
    expected = []

    def expect(base: Base, numerator: Decimal, denominator: Decimal) -> None:
        value = None
        if denominator > 0:
            # The input contract limits grams to three decimals. Integer milligrams
            # let us round exact tenths of a percent, including negative ties.
            num, den = int(numerator * 1000), int(denominator * 1000)
            tenths, remainder = divmod(abs(num) * 1000, den)
            if 2 * remainder >= den:
                tenths += 1
            value = Decimal(-tenths if num < 0 else tenths).scaleb(-1)
        expected.append(Percentage(base, numerator, denominator, value))

    total = report.used - report.planned
    if request.metric == "overall":
        expect("total plan", total, report.planned)
    elif request.metric in ("share", "plan") and (request.part is not None or max(report.differences) > 0):
        part = facts.selected
        if not part or type(part.row) is not int or not 2 <= part.row <= len(report.rows) + 1:
            raise _Conflict
        row = report.rows[part.row - 2]
        extra = row.used - row.planned
        if request.metric == "share":
            expect("total excess", extra, total)
        if request.metric == "plan" or request.compare:
            expect("part plan", extra, row.planned)
    if not _matches(tuple(expected), facts.percentages):
        raise _Conflict


def _observe(request: Request, name: str, raw: bytes, revision: str) -> Evidence:
    ext = Path(name).suffix.lower()
    rows = inspect_log(raw, ext, expected_sha256=revision)
    source = Source(name, revision, "CSV" if ext == ".csv" else "Report", rows[-1].row)
    with localcontext() as context:
        context.prec = 40
        try:
            report = compute_differences(rows)
        except ValueError as exc:
            raise _Conflict from exc
        if (report.rows != rows or len(report.differences) != len(rows)
                or report.planned != sum(row.planned for row in rows)
                or report.used != sum(row.used for row in rows)
                or report.total != report.used - report.planned
                or any(row.row != index or row.used - row.planned != delta
                       for index, (row, delta) in enumerate(zip(rows, report.differences), 2))):
            raise _Conflict
        facts = _calculate(request, source, report)
        _verify_percentages(request, report, facts)
        return facts


def _matches(expected, claim) -> bool:
    """Reject numerically equal values of a different type, such as True for 1 g."""
    if type(expected) is not type(claim):
        return False
    if is_dataclass(expected):
        return all(_matches(getattr(expected, f.name), getattr(claim, f.name)) for f in fields(expected))
    if isinstance(expected, tuple):
        return len(expected) == len(claim) and all(_matches(a, b) for a, b in zip(expected, claim))
    if isinstance(expected, Decimal) and not claim.is_finite():
        return False
    return expected == claim


def _answer(facts: Evidence) -> str:
    source, selected, totals = facts.source, facts.selected, facts.totals
    lines = []
    if facts.cost:
        lines.append(f"The extra filament cost ${facts.cost.dollars}.")
    if selected:
        row = selected.row
        lines.append(f"{source.sheet} row {row} · A{row} “{selected.part}”. "
                     f"{selected.used_cells} minus {selected.planned_cells} gives "
                     f"{selected.used} g − {selected.planned} g = {selected.difference} g.")
    elif facts.request.metric in ("difference", "share"):
        lines.append("No part exceeded its plan.")
        if facts.request.metric == "share":
            lines.append("The percentage share is undefined.")
    if not selected or facts.request.metric not in ("plan", "difference"):
        lines.append(f"{source.sheet} · {totals.planned_cells} total {totals.planned} g planned. "
                     f"{totals.used_cells} total {totals.used} g used. "
                     f"The difference is {totals.used} g − {totals.planned} g = {totals.difference} g.")
    if facts.cost:
        if totals.difference <= 0:
            lines.append("No part exceeded its plan, so there were no extra grams to charge for.")
        grams = max(Decimal(0), totals.difference)
        lines.append(f"{grams} g ÷ 1,000 g/kg = {facts.cost.extra_kg} kg. "
                     f"At the rate in your question, {facts.cost.extra_kg} kg × "
                     f"${facts.request.dollars_per_kg}/kg = ${facts.cost.dollars} to the nearest cent.")
    for ratio in facts.percentages:
        if ratio.value is None:
            if ratio.base == "total excess":
                lines.append("There was no net overrun. The percentage share is undefined.")
            else:
                lines.append(f"The {ratio.base} was zero, so the percentage is undefined.")
            continue
        if ratio.base == "total excess":
            label = "Largest share of the extra grams" if not facts.request.part else "Share of the extra grams"
        else:
            label = "Whole log" if ratio.base == "total plan" else "Part"
            if ratio.numerator_g < 0:
                label += f" · {ratio.value.copy_abs()}% under plan"
            else:
                label += " over plan" if ratio.numerator_g else " on plan"
        lines.append(f"{label} · {ratio.numerator_g} g ÷ {ratio.denominator_g} g × 100 = {ratio.value}%.")
    return "\n\n".join([*lines, f"Source · {source.name}"])


def filtered_totals(question: str, name: str, raw: bytes, selection: dict) -> str:
    """Sum selected original rows and cite their physical cells."""

    def normalize(text):
        return " ".join(text.casefold().split())

    prompt = normalize(question)
    rows = inspect_log(raw, Path(name).suffix.lower())
    check(len(rows) <= 32, "Use a print log with up to 32 parts for filtered totals.")
    labels = {}
    for row in rows:
        labels.setdefault(normalize(row.part), []).append(row)

    chosen = {}
    for field, values in selection.items():
        check(field in ("include", "exclude") and isinstance(values, list) and 0 < len(values) <= 32,
              "Specify the part names to include or exclude.")
        matched = set()
        for value in values:
            check(isinstance(value, str) and 0 < len(value) <= 120, "Use exact part names from column A.")
            key = normalize(value)
            check(len(labels.get(key, ())) == 1 and re.search(r"(?<!\w)" + re.escape(key) + r"(?!\w)", prompt),
                  "I couldn't verify one named row. Use unique part names from column A.")
            matched.add(labels[key][0].row)
        chosen[field] = matched

    include, exclude = chosen.get("include"), chosen.get("exclude", set())
    check(bool(chosen) and not (include and include & exclude),
          "Specify a consistent set of part names to include or exclude.")
    kept = tuple(row for row in rows if (include is None or row.row in include) and row.row not in exclude)
    check(bool(kept), "No rows remain after applying the selection.")
    report = compute_differences(kept)
    with localcontext() as context:
        context.prec = 40
        ratio = _ratio("total plan", report.total, report.planned)
    detail = [
        f"- Row {row.row} · {row.part} · B{row.row} planned {row.planned} g · C{row.row} used {row.used} g"
        for row in kept
    ]
    overage = f"{report.total} g over plan" if report.total >= 0 else f"{-report.total} g under plan"
    percent = (f" ({ratio.value.copy_abs()}%)" if ratio.value is not None
               else ". Percentage is undefined because the retained plan is zero")
    heading = (f"**Combined totals for {len(kept)} retained rows**\n\n"
               f"{report.planned} g planned · {report.used} g used · {overage}{percent}.")
    return "\n\n".join((heading, "**Retained rows**\n" + "\n".join(detail), f"Source · {name}"))


def verify_print_log(question: str, name: str, raw: bytes, *, expected_sha256: str | None = None,
                     claim: Evidence | None = None, reread: Callable[[], bytes] | None = None) -> Verification | None:
    """None leaves unrelated prompts to normal routing. No paths are opened here.

    A cancellable caller checks for Stop before rereading its previously authorized
    attachment. Without a reader a recheck reparses the same immutable snapshot.
    """
    request = parse_question(question)
    if request is None:
        return None
    if request.metric == "ambiguous":
        return Verification("clarify", "Do you mean the whole log’s overrun, a part’s share of all extra grams, "
                            "or that part’s percentage over its own plan?")
    try:
        safe_name(name, {".csv", ".xlsx"})
    except ValueError:
        return Verification("unavailable", "Choose one CSV or XLSX print log from Relay Files.")
    if not isinstance(raw, bytes) or not 0 < len(raw) <= SIZES:
        return Verification("unavailable", "Choose a nonempty print log up to 8 MB.")
    revision = sha256(raw).hexdigest()
    if expected_sha256 is not None and expected_sha256 != revision:
        return Verification("unavailable", "The source changed. Attach the current version and ask again.")
    if claim is not None:
        if not isinstance(claim, Evidence) or not isinstance(claim.source, Source):
            return Verification("unavailable", "A calculation needs typed values and source cells for verification.")
        if (claim.source.name, claim.source.sha256) != (name, revision):
            return Verification("unavailable", "The calculation refers to a different file or revision. "
                                "Ask again with the intended attachment.")

    first = None
    try:
        first = _observe(request, name, raw, revision)
        if claim is None or _matches(first, claim):
            return Verification("checked", _answer(first), first)
    except _Clarify as exc:
        return Verification("clarify", str(exc))
    except ValueError as exc:
        return Verification("unavailable", "I couldn't verify this print log. " + str(exc))
    except _Conflict:
        pass

    try:
        checked = _observe(request, name, reread() if reread else raw, revision)
        if first is not None and first != checked:
            raise _Conflict
    except (ValueError, OSError, _Conflict, _Clarify):
        return Verification("conflict", "I couldn't confirm the same source and calculation on recheck. "
                            "Check the attachment and ask again.", rechecks=1)
    return Verification("corrected", _answer(checked), checked, 1)
