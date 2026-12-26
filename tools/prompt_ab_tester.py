"""Run paired prompt or model evaluations with a synchronous local runner.

Create two Variant objects, one or more BenchmarkCase objects, and invoke
run_benchmark(cases, variants, runner, repeats=3). The runner receives
(model, rendered_prompt) and returns a completion string. Use "{input}" in
each template where the case input belongs. Other braces remain literal.
Use render_markdown(results) to turn the ranked summaries into a report.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from html import escape
import json
import re
from statistics import mean
from time import perf_counter


@dataclass(frozen=True)
class Variant:
    name: str
    model: str
    prompt_template: str = "{input}"


@dataclass(frozen=True)
class BenchmarkCase:
    name: str
    input: str
    require_json: bool = False
    json_keys: tuple[str, ...] = ()
    format_pattern: str | None = None
    required_keywords: tuple[str, ...] = ()
    forbidden_keywords: tuple[str, ...] = ()
    rubric: Mapping[str, Callable[[str], bool]] = field(default_factory=dict)


@dataclass(frozen=True)
class Trial:
    case: str
    seconds: float
    estimated_tokens: int
    format_passed: bool | None
    rubric_passed: bool | None
    runner_error: str | None = None


@dataclass(frozen=True)
class VariantResult:
    variant: Variant
    trials: tuple[Trial, ...]

    @property
    def failures(self) -> int:
        return sum(trial.runner_error is not None for trial in self.trials)

    @property
    def latency_ms(self) -> float:
        return mean(trial.seconds for trial in self.trials) * 1000

    @property
    def tokens_per_second(self) -> float | None:
        successful = [trial for trial in self.trials if trial.runner_error is None]
        seconds = sum(trial.seconds for trial in successful)
        return sum(trial.estimated_tokens for trial in successful) / seconds if seconds else None

    @property
    def format_pass_rate(self) -> float | None:
        return _pass_rate(trial.format_passed for trial in self.trials)

    @property
    def rubric_pass_rate(self) -> float | None:
        return _pass_rate(trial.rubric_passed for trial in self.trials)


def _pass_rate(outcomes: Iterable[bool | None]) -> float | None:
    scored = [outcome for outcome in outcomes if outcome is not None]
    return mean(scored) if scored else None


def _reject_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant {value}")


def _passes_format(case: BenchmarkCase, pattern: re.Pattern[str] | None, text: str) -> bool:
    if case.require_json or case.json_keys:
        try:
            parsed = json.loads(text, parse_constant=_reject_constant)
        except (ValueError, RecursionError):
            return False
        if case.json_keys and (
            not isinstance(parsed, dict) or not all(key in parsed for key in case.json_keys)
        ):
            return False
    return pattern is None or pattern.fullmatch(text.strip()) is not None


def _has_keyword(text: str, keyword: str) -> bool:
    tag = re.escape(keyword.casefold().strip())
    return re.search(rf"(?<!\w){tag}(?!\w)", text) is not None


def _passes_rubric(case: BenchmarkCase, text: str) -> bool:
    folded = text.casefold()
    return (
        all(_has_keyword(folded, word) for word in case.required_keywords)
        and not any(_has_keyword(folded, word) for word in case.forbidden_keywords)
        and all(check(text) for check in case.rubric.values())
    )


def _run_trial(
    case: BenchmarkCase,
    pattern: re.Pattern[str] | None,
    variant: Variant,
    runner: Callable[[str, str], str],
) -> Trial:
    check_format = bool(case.require_json or case.json_keys or pattern is not None)
    check_rubric = bool(case.required_keywords or case.forbidden_keywords or case.rubric)
    prompt = variant.prompt_template.replace("{input}", case.input)
    start = perf_counter()
    try:
        response = runner(variant.model, prompt)
    except Exception as error:
        return Trial(case.name, perf_counter() - start, 0, False if check_format else None,
                     False if check_rubric else None, type(error).__name__)
    seconds = perf_counter() - start
    if not isinstance(response, str) or not response.strip():
        return Trial(case.name, seconds, 0, False if check_format else None,
                     False if check_rubric else None, "InvalidCompletion")

    # Rough estimate using one token per four completion characters, rounded up.
    tokens = (len(response) + 3) // 4
    return Trial(
        case.name, seconds, tokens,
        _passes_format(case, pattern, response) if check_format else None,
        _passes_rubric(case, response) if check_rubric else None,
    )


def _ranking_key(result: VariantResult) -> tuple[int, float, float, float, str]:
    return (
        result.failures, -(result.rubric_pass_rate or 0), -(result.format_pass_rate or 0),
        result.latency_ms, result.variant.name,
    )


def run_benchmark(
    cases: Iterable[BenchmarkCase],
    variants: Iterable[Variant],
    runner: Callable[[str, str], str],
    *,
    repeats: int = 1,
) -> list[VariantResult]:
    """Return variants ranked by failures, rubric, format, then average latency.

    Run sequentially and alternate the leading variant across pairs. Latency
    covers each complete runner call, including failures. Throughput is estimated
    output tokens divided by total successful-call time. Only configured rubrics
    and format checks affect their respective rates; each must pass all of its
    checks. Runner errors fail configured checks. Exceptions in caller-supplied
    rubric functions propagate so broken scoring rules can be fixed.
    """
    cases, variants = tuple(cases), tuple(variants)
    if not cases or len({case.name for case in cases}) != len(cases):
        raise ValueError("Provide at least one case with a unique name")
    if len(variants) != 2 or len({variant.name for variant in variants}) != 2:
        raise ValueError("Provide two variants with distinct names")
    if any("{input}" not in variant.prompt_template for variant in variants):
        raise ValueError("Each prompt_template must contain {input}")
    if isinstance(repeats, bool) or not isinstance(repeats, int) or repeats < 1:
        raise ValueError("repeats must be a positive integer")

    patterns = []
    for case in cases:
        if any(not word.strip() for word in (*case.required_keywords, *case.forbidden_keywords)):
            raise ValueError("Rubric keywords must be nonempty")
        patterns.append(re.compile(case.format_pattern) if case.format_pattern is not None else None)

    trials: tuple[list[Trial], list[Trial]] = ([], [])
    for case_index, (case, pattern) in enumerate(zip(cases, patterns)):
        for repeat in range(repeats):
            first = (case_index + repeat) % 2
            for index in (first, 1 - first):
                trials[index].append(_run_trial(case, pattern, variants[index], runner))
    results = [VariantResult(variant, tuple(outcomes)) for variant, outcomes in zip(variants, trials)]
    return sorted(results, key=_ranking_key)


def _cell(value: str) -> str:
    return escape(" ".join(value.split()), quote=False).replace("|", "&#124;")


def _metric(value: float | None, format_spec: str) -> str:
    return "—" if value is None else format(value, format_spec)


def render_markdown(results: Iterable[VariantResult]) -> str:
    """Render a ranked side-by-side summary with no prompts or completion text."""
    lines = [
        "| Rank | Variant | Model | Trials | Failures | Avg latency (ms) | Est. tokens/s | Format pass | Rubric pass |",
        "| ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for rank, result in enumerate(sorted(results, key=_ranking_key), start=1):
        columns = [
            str(rank), _cell(result.variant.name), _cell(result.variant.model),
            str(len(result.trials)), str(result.failures), f"{result.latency_ms:.2f}",
            _metric(result.tokens_per_second, ".2f"), _metric(result.format_pass_rate, ".1%"),
            _metric(result.rubric_pass_rate, ".1%"),
        ]
        lines.append("| " + " | ".join(columns) + " |")
    return "\n".join(lines) + "\n"
