"""Compare shipped setup guidance with saved local GitHub history."""
from pathlib import Path
import re
from subprocess import SubprocessError

from capability_registry import TOOLS
from git_connection import merged_pr_summary
from relay_commands import help_sections

_ROOT = Path(__file__).resolve().parent


def report(capability=None, search=None, *, root=_ROOT):
    # A human-readable feature name is searchable history, not a catalog grant.
    if capability and capability not in TOOLS:
        search, capability = search or capability, None
    query = (search or "").strip()
    if len(query) > 120:
        raise ValueError("Use a short phrase from the merged pull request title.")
    try:
        history = merged_pr_summary(root, query)
    except (OSError, SubprocessError, ValueError):
        history = {"note": "The saved origin/main history is unavailable in this installation."}
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    releases = re.findall(r"^## ([^\r\n]+)", changelog, re.MULTILINE)[:4]
    guide_query = (capability or query or "Relay self diagnostics").replace("_", " ")
    guides = [{"file": item.source, "section": item.heading} for item in help_sections(guide_query, root=root)]
    selected = {}
    if capability:
        tool = TOOLS[capability]
        selected = {"capability": capability, "output": tool["output"], "scope": tool["scope"],
                    "downstream": list(tool["downstream"])}
    return {**history, "changelog_headings": releases, "guide_sections": guides, **selected}
