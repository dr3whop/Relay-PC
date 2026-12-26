"""Compare shipped setup guidance with saved local GitHub history."""
from pathlib import Path
import re
from subprocess import SubprocessError

from capability_registry import TOOLS
from git_connection import merged_pr_summary
from relay_commands import help_sections

_ROOT = Path(__file__).resolve().parent


def report(capability=None, *, root=_ROOT):
    if capability and capability not in TOOLS:
        raise ValueError("Choose a capability from Relay's catalog.")
    try:
        history = merged_pr_summary(root)
    except (OSError, SubprocessError, ValueError):
        history = {"note": "The saved origin/main history is unavailable in this installation."}
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    releases = re.findall(r"^## ([^\r\n]+)", changelog, re.MULTILINE)[:4]
    query = (capability or "Relay self diagnostics").replace("_", " ")
    guides = [{"file": item.source, "section": item.heading} for item in help_sections(query, root=root)]
    selected = {}
    if capability:
        tool = TOOLS[capability]
        selected = {"capability": capability, "output": tool["output"], "scope": tool["scope"],
                    "downstream": list(tool["downstream"])}
    return {**history, "changelog_headings": releases, "guide_sections": guides, **selected}
