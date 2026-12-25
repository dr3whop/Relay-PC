"""Local JSON prompt templates. Pass a private path and optionally a clipboard reader.

Vault instances in this process share a lock. The JSON file is replaced atomically
after each edit. A single process should own writes to a given vault file.
"""

from dataclasses import asdict, dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import re
import tempfile
from threading import Lock
from typing import Callable, Iterable, Mapping
from uuid import uuid4


_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
_STORE_LOCK = Lock()


class MissingVariablesError(ValueError):
    """The template requires values the caller did not supply."""

    def __init__(self, variables: Iterable[str]):
        self.variables = tuple(variables)
        super().__init__("Missing template variables: " + ", ".join(self.variables))


def template_variables(body: str) -> tuple[str, ...]:
    """Return unique placeholder names in their order of appearance."""
    return tuple(dict.fromkeys(_PLACEHOLDER.findall(body)))


def render_template(
    body: str,
    variables: Mapping[str, str] | None = None,
    *,
    clipboard: Callable[[], str | None] | None = None,
    now: datetime | None = None,
) -> str:
    """Substitute strings once. Date and time use local ISO formats by default.

    Supply clipboard text in variables or provide a reader, which is called only
    when needed. A missing or unavailable clipboard raises MissingVariablesError.
    """
    values = dict(variables or {})
    names = template_variables(body)
    current = datetime.now() if now is None else now
    values["date"] = current.date().isoformat()
    values["time"] = current.time().isoformat(timespec="seconds")
    if "clipboard" in names and "clipboard" not in values and clipboard is not None:
        clipboard_text = clipboard()
        if clipboard_text is not None:
            values["clipboard"] = clipboard_text

    missing = [name for name in names if name not in values]
    if missing:
        raise MissingVariablesError(missing)
    for name in names:
        if not isinstance(values[name], str):
            raise TypeError(f"Template variable {name!r} must be a string")
    return _PLACEHOLDER.sub(lambda match: values[match[1]], body)


@dataclass(frozen=True)
class Snippet:
    id: str
    title: str
    category: str
    tags: tuple[str, ...]
    body: str

    @property
    def variables(self) -> tuple[str, ...]:
        return template_variables(self.body)


STARTER_SNIPPETS = (
    Snippet(
        "3d-print-check", "3D Print Check", "Maker", ("3d-printing", "slicer"),
        "Review these print settings for first-layer adhesion, supports, material "
        "compatibility, and likely failure points. List fixes in priority order.\n\n{{clipboard}}",
    ),
    Snippet(
        "traceback-fix", "Traceback Fix", "Coding", ("debugging", "python"),
        "Find the root cause in this traceback. Explain the smallest fix and how "
        "to verify it.\n\n{{clipboard}}",
    ),
    Snippet(
        "code-review", "Code Review", "Coding", ("review",),
        "Review this change for correctness, edge cases, and missing tests. "
        "Prioritize actionable findings and cite the relevant lines.\n\n{{clipboard}}",
    ),
    Snippet(
        "summarize-page", "Summarize Page", "Research", ("summary",),
        "Summarize this page for {{audience}} as of {{date}}. Separate major "
        "claims, supporting evidence, and open questions.\n\n{{clipboard}}",
    ),
    Snippet(
        "music-track", "Music Track", "Creative", ("music",),
        "Write a production brief for an original {{genre}} instrumental with "
        "a {{mood}} mood. Describe tempo, instrumentation, arrangement, and dynamics.",
    ),
)


def _snippet(
    snippet_id: str, title: str, body: str, category: str, tags: Iterable[str]
) -> Snippet:
    if not title.strip() or not body.strip():
        raise ValueError("Snippet title and body must be nonempty")
    if isinstance(tags, str):
        raise TypeError("Tags must be an iterable of tag strings")
    clean_tags = tuple(dict.fromkeys(tag.strip() for tag in tags if tag.strip()))
    return Snippet(snippet_id, title.strip(), category.strip(), clean_tags, body)


class SnippetVault:
    """Store and search snippets by ID. A new vault starts with five templates."""

    def __init__(
        self,
        path: str | Path,
        *,
        clipboard: Callable[[], str | None] | None = None,
        include_starters: bool = True,
    ):
        self.path = Path(path).resolve()
        self._clipboard = clipboard
        self._include_starters = include_starters

    def _read(self) -> dict[str, Snippet]:
        try:
            with self.path.open(encoding="utf-8") as store:
                records = json.load(store)
        except FileNotFoundError:
            return {item.id: item for item in STARTER_SNIPPETS} if self._include_starters else {}
        if not isinstance(records, list):
            raise ValueError("Snippet vault must contain a JSON list")
        snippets = [
            Snippet(record["id"], record["title"], record["category"],
                    tuple(record["tags"]), record["body"])
            for record in records
        ]
        return {item.id: item for item in snippets}

    def _write(self, snippets: dict[str, Snippet]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent,
                prefix=f".{self.path.name}.", suffix=".tmp", delete=False,
            ) as store:
                temporary = Path(store.name)
                json.dump([asdict(item) for item in snippets.values()], store, ensure_ascii=False, indent=2)
                store.write("\n")
                store.flush()
                os.fsync(store.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def add(
        self, title: str, body: str, *, category: str = "", tags: Iterable[str] = ()
    ) -> Snippet:
        item = _snippet(uuid4().hex, title, body, category, tags)
        with _STORE_LOCK:
            snippets = self._read()
            snippets[item.id] = item
            self._write(snippets)
        return item

    def get(self, snippet_id: str) -> Snippet:
        """Return a snippet or raise KeyError if its ID is unknown."""
        with _STORE_LOCK:
            return self._read()[snippet_id]

    def update(
        self,
        snippet_id: str,
        *,
        title: str | None = None,
        body: str | None = None,
        category: str | None = None,
        tags: Iterable[str] | None = None,
    ) -> Snippet:
        with _STORE_LOCK:
            snippets = self._read()
            current = snippets[snippet_id]
            item = _snippet(
                snippet_id,
                current.title if title is None else title,
                current.body if body is None else body,
                current.category if category is None else category,
                current.tags if tags is None else tags,
            )
            snippets[snippet_id] = item
            self._write(snippets)
        return item

    def delete(self, snippet_id: str) -> None:
        with _STORE_LOCK:
            snippets = self._read()
            del snippets[snippet_id]
            self._write(snippets)

    def search(
        self, query: str = "", *, category: str | None = None, tag: str | None = None
    ) -> list[Snippet]:
        """Match all query words across fields with optional exact category and tag filters."""
        with _STORE_LOCK:
            snippets = self._read()
        words = query.casefold().split()
        category = None if category is None else category.strip().casefold()
        tag = None if tag is None else tag.strip().casefold()
        matches = []
        for item in snippets.values():
            if category is not None and item.category.casefold() != category:
                continue
            if tag is not None and tag not in {value.casefold() for value in item.tags}:
                continue
            searchable = " ".join((item.title, item.category, item.body, *item.tags)).casefold()
            if all(word in searchable for word in words):
                matches.append(item)
        return matches

    def render(
        self,
        snippet_id: str,
        variables: Mapping[str, str] | None = None,
        *,
        now: datetime | None = None,
    ) -> str:
        return render_template(self.get(snippet_id).body, variables, clipboard=self._clipboard, now=now)
