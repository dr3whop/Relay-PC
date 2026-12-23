"""Expose only numeric Relay measurements and recognized model IDs to Settings."""
from datetime import datetime
import json
import os
from pathlib import Path
import re
import stat
from statistics import median
from time import monotonic


_FILENAME = re.compile(r"evaluation-([0-9]{8}T[0-9]{12}Z)\.jsonl")
_CASES = {f"{n:02d}" for n in range(1, 9)}
_TIMED = ("01", "04", "07")
_VISION = {"04", "05"}
_EXPECTED = ({("relay", case, 0) for case in _CASES} |
             {("relay", case, n) for case in _TIMED for n in range(1, 4)} |
             {("direct", case, 0) for case in _VISION})
_FOOTER = 1 + len(_TIMED)
_BODY = len(_EXPECTED) + _FOOTER
_LIMIT = 256 * 1024


def _unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("Duplicate key")
    return obj


def _invalid(_):
    raise ValueError("Nonfinite value")


def _rows(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_size > _LIMIT or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("Expected a regular report")
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError("Report changed")
        data = stream.read(_LIMIT + 1)
    # v1 moved the selected models from the header into a separate metadata row.
    if len(data) > _LIMIT or data.count(b"\n") - _BODY not in (2, 3) or not data.endswith(b"\n"):
        raise ValueError("Incomplete report")
    rows = [json.loads(line.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_invalid)
            for line in data.splitlines()]
    if any(type(row) is not dict for row in rows):
        raise ValueError("Expected objects")
    return rows


def _summarize(rows, allowed):
    header, decline = rows[:2]
    if (type(header["version"]) is not int or header["version"] != 1 or
            header["phase"] != "preloaded" or header["cold"] != "pending" or
            decline.get("calculator_declined") is not True):
        return None
    models = (header if len(rows) - _BODY == 2 else rows[2])["models"]
    if not isinstance(models, dict) or not 1 <= len(models) <= 2 or not models.keys() <= allowed:
        return None
    roles = {}
    remaining = _EXPECTED.copy()
    times = {case: [] for case in _TIMED}
    peaks = []
    matched = 0
    for row in rows[-_BODY:-_FOOTER]:
        case, repeat, route = row["case"], row["repeat"], row["route"]
        if type(repeat) is not int or (route, case, repeat) not in remaining:
            return None
        remaining.remove((route, case, repeat))
        role = "vision" if case in _VISION else "text"
        model = row["model"]
        if model not in models or roles.setdefault(role, model) != model:
            return None
        if route != "relay":
            continue
        seconds = row["elapsed_s"]
        if (row["state"] != "done" or type(row["signals_match"]) is not bool or
                type(seconds) not in (int, float) or not 0 < seconds <= 3600):
            return None
        if repeat:
            times[case].append(float(seconds))
        else:
            matched += row["signals_match"]
        peak = row["peak_device_mib"]
        if peak is not None:
            if type(peak) is not int or not 0 <= peak <= 1048576:
                return None
            peaks.append(peak)
    if remaining or set(roles.values()) != models.keys():
        return None
    # A fully flushed summary is the completion marker. Rebuild all displayed
    # measurements from unique Relay trials, ignoring text, direct runs and host data.
    totals, *warm = rows[-_FOOTER:]
    if (any(type(v) is not int for v in totals.values()) or
            totals != dict(attempted=len(_CASES), matched=matched, pending=0)):
        return None
    medians = {case: median(values) for case, values in times.items()}
    if {r["case"] for r in warm} != set(_TIMED):
        return None
    for row in warm:
        recorded = row["medians"]["elapsed_s"]
        if (type(row["warm_completed"]) is not int or row["warm_completed"] != 3 or
                type(recorded) not in (int, float) or recorded != medians[row["case"]]):
            return None
    return dict(**roles, matched=matched, medians=medians, peak=max(peaks, default=None))


def recent(folder: Path, models: list[str]) -> list[dict]:
    """Newest complete preloaded comparison per installed pair, newest first."""
    deadline = monotonic() + .15
    allowed = {m for m in models if isinstance(m, str) and 0 < len(m) <= 256 and m.isprintable()}
    pairs = {}
    try:
        if not allowed or folder.absolute() != folder.resolve(strict=True):
            return []
        names = []
        with os.scandir(folder) as entries:
            for i, entry in enumerate(entries):
                if i >= 1024 or monotonic() >= deadline:
                    return []
                if _FILENAME.fullmatch(entry.name):
                    names.append(entry.name)
    except (OSError, RuntimeError, ValueError):
        return []
    for name in sorted(names, reverse=True)[:48]:
        if monotonic() >= deadline or len(pairs) >= 8:
            break
        try:
            stamp = _FILENAME.fullmatch(name)[1]
            day = datetime.strptime(stamp, "%Y%m%dT%H%M%S%fZ").date().isoformat()
            summary = _summarize(_rows(folder / name), allowed)
            if summary:
                pair = summary["text"], summary["vision"]
                pairs.setdefault(pair, dict(**summary, date=day))
        except (ValueError, TypeError, KeyError, OSError, RecursionError, OverflowError):
            continue
    return list(pairs.values())
