"""Build a daily digest for a scheduler to publish or read aloud.

Configure morning and evening triggers in the caller. At each trigger call
build_briefing with the period and provider callbacks, then consume .markdown
and .voice_text. Each callback receives the same time and period. It
returns already summarized items in priority order and owns source-specific
filtering, such as selecting queued overnight diffs. Callbacks should bound
their own I/O. The builder does not run jobs, change tasks, or publish output.
"""

from dataclasses import dataclass
from datetime import datetime
import re
from typing import Callable, Iterable, Literal


Period = Literal["morning", "evening"]


@dataclass(frozen=True)
class BriefingContext:
    period: Period
    as_of: datetime


Provider = Callable[[BriefingContext], Iterable[str]]


@dataclass(frozen=True)
class BriefingProviders:
    overnight_diffs: Provider
    active_prints: Provider
    spool_alerts: Provider
    pending_tasks: Provider
    weather: Provider | None = None
    smart_home: Provider | None = None
    print_alerts: Provider | None = None
    reflexes: Provider | None = None


@dataclass(frozen=True)
class Briefing:
    markdown: str
    voice_text: str
    unavailable_sources: tuple[str, ...]


_SECTIONS = (
    ("overnight_diffs", "Overnight changes", "No changes queued."),
    ("active_prints", "Active prints", "No prints active."),
    ("print_alerts", "Print watchdog", "No active print watchdog alerts."),
    ("reflexes", "Event reflexes", "No recent events."),
    ("spool_alerts", "Spool alerts", "No spool alerts."),
    ("pending_tasks", "Pending tasks", "No tasks pending."),
    ("weather", "Weather", "No weather update."),
    ("smart_home", "Smart home", "No smart home update."),
)


def print_watch_diagnosis(status, material=""):
    """Explain current telemetry alerts and add known-material nozzle guidance."""
    from log_doctor import diagnose_printer_alert
    from nozzle_advisor import recommend_slicer_settings

    alerts = status["alerts"]
    observations = [alert["message"] + " " + diagnose_printer_alert(alert["kind"], alert["code"])
                    for alert in alerts]
    if material and any(alert["kind"] in {"ams_feed", "nozzle_cold", "bed_cold"} for alert in alerts):
        try:
            recommendation = recommend_slicer_settings(material)
        except ValueError:
            observations.append("Provide a supported filament material for baseline nozzle advice.")
        else:
            observations.append(recommendation.to_markdown())
    return status | {"diagnosis": observations}


def _summaries(provider: Provider, context: BriefingContext, limit: int) -> list[str]:
    values = provider(context)
    if isinstance(values, (str, bytes)):
        raise TypeError("Briefing providers must return an iterable of summaries")
    summaries = []
    for value in values:
        item = " ".join(value.split())
        if item:
            summaries.append(item if len(item) <= 200 else item[:197].rstrip() + "...")
        if len(summaries) > limit:
            break
    return summaries


def build_briefing(
    providers: BriefingProviders,
    *,
    period: Period | None = None,
    as_of: datetime | None = None,
    items_per_section: int = 3,
) -> Briefing:
    """Return Markdown and speech text, keeping healthy sources if one fails."""
    if items_per_section < 1:
        raise ValueError("items_per_section must be positive")
    if as_of is None:
        as_of = datetime.now().astimezone()
    elif as_of.utcoffset() is None:
        as_of = as_of.astimezone()
    if period is None:
        period = "morning" if as_of.hour < 12 else "evening"
    if period not in ("morning", "evening"):
        raise ValueError("period must be morning or evening")

    context = BriefingContext(period, as_of)
    date = as_of.date().isoformat()
    markdown = [f"# {period.title()} briefing ({date})"]
    voice = [f"Good {period}. Here's your briefing."]
    unavailable = []
    for field, heading, empty in _SECTIONS:
        provider = getattr(providers, field)
        if provider is None:
            continue
        try:
            items = _summaries(provider, context, items_per_section)
        except Exception:
            unavailable.append(field)
            items = ["Source unavailable."]
        if not items:
            items = [empty]
        if len(items) > items_per_section:
            items = items[:items_per_section] + ["More items available."]

        markdown.extend(("", f"## {heading}"))
        for item in items:
            # Render provider output as text, including any Markdown or HTML punctuation.
            markdown.append("- " + re.sub(r"([\\`*_{}\[\]()<>!&#~|])", r"\\\1", item))
        voice.append(f"{heading}.")
        for item in items:
            spoken = re.sub(r"(\*\*|__)(\S(?:.*?\S)?)\1", r"\2", item)
            voice.append(spoken if spoken.endswith((".", "?", "!")) else spoken + ".")
    return Briefing("\n".join(markdown) + "\n", " ".join(voice), tuple(unavailable))
