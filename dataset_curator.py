"""Curate explicitly accepted conversation records into local JSONL datasets.

Pass mappings such as {"accepted": True, "messages": [
    {"role": "user", "content": "Summarize the available results."},
    {"role": "assistant", "content": "The latest run passed all checks."},
]} to export_dataset(records, output_dir). Flat records with "prompt" and
"response" strings also work. Put system messages and tool traces in the ordered
"messages" list. Tool payloads may use JSON values as content; they are exported
as sanitized text. The caller supplies acceptance and scopes which chats to read.

Only role and sanitized content are exported. Redaction is pattern-based; review
the JSONL locally for sensitive data outside the supported patterns before use.
Deduplication is against retained examples and is intended for local datasets.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from difflib import SequenceMatcher
import json
from pathlib import Path
from random import Random
import re
from tempfile import TemporaryDirectory
from typing import Any
from unicodedata import normalize


REDACTED = "[REDACTED]"
_ROLES = {"system": "system", "user": "human", "assistant": "gpt", "tool": "observation"}
_SECRET_FIELD = (
    r"(?:api[ _-]?key|(?:access|refresh|auth|session)[ _-]?token|"
    r"token|client[ _-]?secret|private[ _-]?key|secret(?:[ _-]?key)?|"
    r"pass(?:word|phrase|code)|pin(?:[ _-]?code)?|authorization)"
)
_SECRET_KEY = re.compile(rf"(?:^|[._-]){_SECRET_FIELD}$", re.IGNORECASE)
_LABELLED_SECRET = re.compile(
    rf"""(?P<label>(?<![^\W_]){_SECRET_FIELD}["']?(?:[ \t]*[:=][ \t]*|[ \t]+is[ \t]+))"""
    r"""(?P<value>(?:(?:Bearer|Basic)[ \t]+)?(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\[REDACTED\]|[^\s,;'"<>\]}]+))""",
    re.IGNORECASE,
)
_PIN = re.compile(r"\b(pin(?:[ _-]?code)?[ \t]+)\d{4,12}\b", re.IGNORECASE)
_PRIVATE_KEY = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----[\s\S]*?"
    r"(?:-----END (?:[A-Z0-9]+ )*PRIVATE KEY-----|\Z)"
)
_TOKEN = re.compile(
    r"\b(?:sk-(?:[A-Za-z0-9_-]{16,})|(?:gh[pousr]_|github_pat_|hf_|xox[baprs]-)"
    r"[A-Za-z0-9_-]{12,}|AIza[A-Za-z0-9_-]{35}|(?:AKIA|ASIA)[A-Z0-9]{16}|"
    r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\b"
)
_AUTH = re.compile(r"\b(Bearer)([ \t]+)[A-Za-z0-9._~+/\-=]+", re.IGNORECASE)
_URL_CREDENTIALS = re.compile(r"(\b[a-z][a-z0-9+.-]*://)[^/\s@]+:[^/\s@]+@", re.IGNORECASE)
_QUERY_SECRET = re.compile(rf"([?&]{_SECRET_FIELD}=)[^\s&#\"']+", re.IGNORECASE)
_EMAIL = re.compile(r"[\w.+-]+@(?:[a-z0-9-]+\.)+[a-z]{2,}\b", re.IGNORECASE)


def _mask_value(match: re.Match[str]) -> str:
    value = match["value"]
    quote = value[0] if value[0] in "\"'" else ""
    return f"{match['label']}{quote}{REDACTED}{quote}"


def redact_secrets(text: str) -> str:
    """Mask credential labels and common token, header, URL and key formats."""
    text = _PRIVATE_KEY.sub(REDACTED, text.replace("\x00", ""))
    text = _URL_CREDENTIALS.sub(rf"\g<1>{REDACTED}@", text)
    text = _QUERY_SECRET.sub(rf"\g<1>{REDACTED}", text)
    text = _AUTH.sub(rf"\g<1>\g<2>{REDACTED}", text)
    text = _TOKEN.sub(REDACTED, text)
    text = _LABELLED_SECRET.sub(_mask_value, text)
    return _PIN.sub(rf"\g<1>{REDACTED}", text)


def _sanitize_payload(value: Any) -> Any:
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, dict):
        return {
            redact_secrets(key): REDACTED if _SECRET_KEY.search(key) else _sanitize_payload(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_sanitize_payload(item) for item in value]
    return value


def _clean_messages(record: Mapping[str, Any], min_chars: int, redact_emails: bool) -> list[dict[str, str]]:
    raw = record.get("messages")
    if "messages" not in record:
        raw = [
            {"role": "user", "content": record.get("prompt")},
            {"role": "assistant", "content": record.get("response")},
        ]
    if not isinstance(raw, (list, tuple)):
        return []

    messages = []
    for message in raw:
        if not isinstance(message, Mapping):
            return []
        role, content = message.get("role"), message.get("content")
        if not isinstance(role, str) or role not in _ROLES:
            return []
        structured_tool = role == "tool" and isinstance(content, (dict, list))
        if structured_tool:
            try:
                content = json.dumps(
                    _sanitize_payload(content), ensure_ascii=False, sort_keys=True, allow_nan=False
                )
            except (TypeError, ValueError, RecursionError):
                return []
        if not isinstance(content, str):
            return []
        if not structured_tool:
            content = redact_secrets(content.replace("\r\n", "\n").replace("\r", "\n")).strip()
        if redact_emails:
            content = _EMAIL.sub(REDACTED, content)
        if not content or any("\ud800" <= char <= "\udfff" for char in content):
            return []
        if role in {"user", "assistant"}:
            visible = content.replace(REDACTED, "")
            if sum(char.isalnum() for char in visible) < min_chars:
                return []
        messages.append({"role": role, "content": content})

    dialogue = [message["role"] for message in messages if message["role"] != "system"]
    if not dialogue or dialogue[0] != "user" or dialogue[-1] != "assistant":
        return []
    return messages


def _near_match(left: tuple[str, ...], right: tuple[str, ...], threshold: float) -> bool:
    for left_text, right_text in zip(left, right):
        if left_text == right_text:
            continue
        # A consistent orientation makes SequenceMatcher's result independent of arrival order.
        matcher = SequenceMatcher(None, *sorted((left_text, right_text)), autojunk=False)
        if matcher.real_quick_ratio() < threshold or matcher.quick_ratio() < threshold:
            return False
        if matcher.ratio() < threshold:
            return False
    return True


def curate_dataset(
    records: Iterable[Mapping[str, Any]],
    *,
    dataset_format: str = "chatml",
    min_chars: int = 8,
    near_duplicate_threshold: float | None = 0.92,
    redact_emails: bool = False,
) -> list[dict[str, Any]]:
    """Keep the first eligible example in input order. Use None for exact-only dedup."""
    if dataset_format not in {"chatml", "sharegpt"}:
        raise ValueError("dataset_format must be chatml or sharegpt")
    if isinstance(min_chars, bool) or not isinstance(min_chars, int) or min_chars < 1:
        raise ValueError("min_chars must be a positive integer")
    if near_duplicate_threshold is not None and not 0 < near_duplicate_threshold <= 1:
        raise ValueError("near_duplicate_threshold must be in (0, 1]")

    seen = set()
    retained = defaultdict(list)
    rows = []
    for record in records:
        if not isinstance(record, Mapping) or record.get("accepted") is not True:
            continue
        messages = _clean_messages(record, min_chars, redact_emails)
        if not messages:
            continue

        roles = tuple(message["role"] for message in messages)
        content = tuple(
            " ".join(normalize("NFKC", message["content"]).casefold().split())
            for message in messages
        )
        fingerprint = roles, content
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        if near_duplicate_threshold is not None:
            if any(
                _near_match(content, previous, near_duplicate_threshold)
                for previous in retained[roles]
            ):
                continue
            retained[roles].append(content)

        if dataset_format == "chatml":
            rows.append({"messages": messages})
        else:
            rows.append({"conversations": [
                {"from": _ROLES[message["role"]], "value": message["content"]}
                for message in messages
            ]})
    return rows


def export_dataset(
    records: Iterable[Mapping[str, Any]],
    output_dir: str | Path,
    *,
    dataset_format: str = "chatml",
    validation_fraction: float = 0.2,
    seed: int = 0,
    min_chars: int = 8,
    near_duplicate_threshold: float | None = 0.92,
) -> dict[str, int]:
    """Write train.jsonl and validation.jsonl and return their row counts.

    Deduplication precedes the seeded split. For two or more examples, a positive
    validation fraction produces at least one row per split. A singleton goes to
    training. Both files are staged before replacing the destination files.
    """
    if not 0 <= validation_fraction < 1:
        raise ValueError("validation_fraction must be in [0, 1)")
    rows = curate_dataset(
        records, dataset_format=dataset_format, min_chars=min_chars,
        near_duplicate_threshold=near_duplicate_threshold,
    )
    Random(seed).shuffle(rows)
    validation_count = 0
    if validation_fraction and len(rows) > 1:
        validation_count = min(len(rows) - 1, max(1, round(len(rows) * validation_fraction)))
    splits = {"train": rows[validation_count:], "validation": rows[:validation_count]}

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output_dir) as staging_dir:
        staging = Path(staging_dir)
        for name, examples in splits.items():
            with (staging / f"{name}.jsonl").open("w", encoding="utf-8", newline="\n") as stream:
                for example in examples:
                    stream.write(json.dumps(example, ensure_ascii=False) + "\n")
        for name in splits:
            (staging / f"{name}.jsonl").replace(output_dir / f"{name}.jsonl")
    return {name: len(examples) for name, examples in splits.items()}
