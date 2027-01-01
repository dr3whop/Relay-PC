"""Local Project Mode file exchange. No I/O outside a caller-supplied SQLite DB.

The PC host supplies live owner authorization and reads the v2 journal through
its authorized APIs. Documents carry review material and evidence summaries.
They supply no access, execution policy or proof of producer identity.
"""
from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
import json
import re
from time import time_ns
import unicodedata


VERSION = 1
MAX_BYTES = 16 * 1024
DAY_MS = 86_400_000
MAX_AGE_MS = 7 * DAY_MS
CLOCK_SKEW_MS = 300_000
MAX_TIME_MS = 253_402_300_799_999
MAX_TASKS = 256
_NO_TASK = object()
_TASK = re.compile(r"task-[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}")
_ALIAS = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
_GOAL_ID = re.compile(r"[0-9a-f]{32}")
_SECRET = re.compile(
    r"(?i)(?:\b(?:password|passphrase|passwd|(?:client[ _-]*)?secret|"
    r"(?:(?:access|refresh)[ _-]*)?token|api[ _-]*key|authorization)\b"
    r"""["']?\s*[:=]|\bbearer\s+\S|\b(?:sk|ghp|github_pat|xox[baprs])[-_][a-z0-9]"""
    r"|[a-z0-9_+=-]{24,}|\b(?:https?|file|smb|ssh|sftp)\s*:)"
)
# Ignore invisible variation selectors while screening. Preserve visible text
# and its original presentation when a document passes validation.
_VARIATION_SELECTORS = re.compile(r"[\ufe00-\ufe0f\U000e0100-\U000e01ef]")
_OUTPUTS = frozenset(("repair_preview", "selected_test_result", "verified_save_receipt"))
_GOAL_KEYS = frozenset(("schemaVersion", "kind", "taskId", "repoAlias", "issuedAtMs", "expiresAtMs",
                        "goal", "desiredOutputs", "acceptanceCriteria"))
_RESULT_KEYS = frozenset(("schemaVersion", "kind", "taskId", "status", "evidence", "nextTasks"))
_CHECKS = frozenset(("passed", "failed", "invalid_output", "timed_out", "worker_unavailable",
                     "interrupted", "cancelled"))
_STATES = {
    "unlinked": ("planned", "choose_repository_on_pc"),
    "draft": ("planned", "choose_repository_on_pc"),
    "ready": ("planned", "start_check_on_pc"),
    "running": ("attempted", "wait_for_check"),
    "review": ("reviewed", "review_candidate_on_pc"),
    "applying": ("reviewed", "wait_for_readback"),
    "applied": ("verified", "inspect_verified_result"),
    "needs_reconnect": ("blocked", "reconnect_repository_on_pc"),
    "reconcile_required": ("blocked", "reconcile_save_on_pc"),
    "stale": ("blocked", "start_new_task_on_pc"),
    "failed": ("blocked", "inspect_failed_check_on_pc"),
    "stopped": ("blocked", "start_new_task_on_pc"),
    "declined": ("blocked", "start_new_task_on_pc"),
}
_PUBLICATION = {
    "review": ("pending_approval",), "applying": ("pending_readback",),
    "applied": ("applied",), "reconcile_required": ("reconcile_required",),
    "failed": ("none", "confirmed_no_write"), "stopped": ("none", "confirmed_no_write"),
    "stale": ("none", "confirmed_no_write"),
}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS project_handoff_schema (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS project_handoff_imports (
    owner_actor TEXT NOT NULL,
    workspace TEXT NOT NULL CHECK (workspace = 'owner'),
    task_id TEXT NOT NULL,
    document_sha256 TEXT NOT NULL CHECK (length(document_sha256) = 64),
    document TEXT NOT NULL CHECK (length(document) <= 16384),
    imported_ms INTEGER NOT NULL,
    journal_goal_id TEXT,
    PRIMARY KEY (owner_actor, workspace, task_id),
    UNIQUE (owner_actor, workspace, journal_goal_id)
);
"""


class HandoffError(ValueError):
    """Finite code suitable for a host error message without echoing input."""
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _require(condition, code):
    if not condition:
        raise HandoffError(code)


def _matches(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def _integer(value, minimum=0, maximum=MAX_TIME_MS):
    return type(value) is int and minimum <= value <= maximum


def _keys(value, keys, code="invalid_document"):
    _require(type(value) is dict and value.keys() == keys, code)


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _object(pairs):
    result = {}
    for name, value in pairs:
        _require(name not in result, "duplicate_key")
        result[name] = value
    return result


def _bad_number(_):
    raise HandoffError("invalid_document")


def _decode(raw):
    _require(type(raw) is bytes and 0 < len(raw) <= MAX_BYTES, "invalid_size")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_object,
                          parse_constant=_bad_number, parse_float=_bad_number)
    except HandoffError:
        raise
    except (ValueError, RecursionError):
        raise HandoffError("invalid_document") from None


def _header(data, kind, keys):
    _keys(data, keys)
    _require(type(data["schemaVersion"]) is int and data["schemaVersion"] == VERSION,
             "unsupported_schema")
    _require(data["kind"] == kind and _matches(_TASK, data["taskId"]), "invalid_document")


def _readable(text, limit):
    _require(type(text) is str and 0 < len(text) <= limit and text.isprintable()
             and text == text.strip() and text == unicodedata.normalize("NFKC", text), "invalid_text")
    _require("/" not in text and "\\" not in text and not re.search(r"%[0-9a-fA-F]{2}", text)
             and not _SECRET.search(_VARIATION_SELECTORS.sub("", text)),
             "unsafe_text")
    return text


@dataclass(frozen=True)
class Owner:
    actor: str
    workspace: str
    selection_version: int


@dataclass(frozen=True)
class Goal:
    task_id: str
    repo_alias: str
    issued_at_ms: int
    expires_at_ms: int
    goal: str
    desired_outputs: tuple[str, ...]
    acceptance_criteria: tuple[str, ...]

    def document(self):
        return dict(schemaVersion=VERSION, kind="relay-project-goal", taskId=self.task_id,
                    repoAlias=self.repo_alias, issuedAtMs=self.issued_at_ms, expiresAtMs=self.expires_at_ms,
                    goal=self.goal, desiredOutputs=list(self.desired_outputs),
                    acceptanceCriteria=list(self.acceptance_criteria))


@dataclass(frozen=True)
class Preview:
    goal: Goal
    already_imported: bool
    owner: Owner = field(repr=False)
    digest: str = field(repr=False)


@dataclass(frozen=True)
class ImportResult:
    goal: Goal
    imported_at_ms: int
    replayed: bool


def parse_goal(raw, *, now_ms):
    """Validate a version 1 goal without recording it or resolving its alias."""
    data = _decode(raw)
    _header(data, "relay-project-goal", _GOAL_KEYS)
    issued, expires = data["issuedAtMs"], data["expiresAtMs"]
    _require(_integer(now_ms, 1) and _integer(issued, 1) and _integer(expires, 1)
             and 0 < expires - issued <= MAX_AGE_MS, "invalid_time")
    _require(issued <= now_ms + CLOCK_SKEW_MS, "future_task")
    _require(now_ms < expires, "expired_task")
    alias = data["repoAlias"]
    _require(_matches(_ALIAS, alias) and len(alias) <= 32 and not _SECRET.search(alias), "invalid_alias")
    outputs = data["desiredOutputs"]
    _require(type(outputs) is list and 1 <= len(outputs) <= len(_OUTPUTS)
             and all(type(item) is str and item in _OUTPUTS for item in outputs)
             and len(set(outputs)) == len(outputs), "invalid_outputs")
    criteria = data["acceptanceCriteria"]
    _require(type(criteria) is list and 1 <= len(criteria) <= 8, "invalid_criteria")
    checked = tuple(_readable(item, 256) for item in criteria)
    _require(len(set(checked)) == len(checked), "invalid_criteria")
    return Goal(data["taskId"], alias, issued, expires, _readable(data["goal"], 2000), tuple(outputs), checked)


def migrate(db):
    """Add local import and link records inside the host migration transaction."""
    _require(db.in_transaction, "migration_context")
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='project_handoff_schema' AND type='table'").fetchone():
        row = db.execute("SELECT version FROM project_handoff_schema WHERE singleton=1").fetchone()
        _require(row and row[0] == VERSION, "unsupported_storage")
    for statement in _SCHEMA.split(";"):
        if statement.strip():
            db.execute(statement)
    db.execute("INSERT INTO project_handoff_schema VALUES (1,?) ON CONFLICT(singleton) DO NOTHING", (VERSION,))


def _check_summary(check):
    _require(type(check) is dict, "invalid_receipt")
    kind = check.get("kind")
    if kind == "none":
        return {"kind":"none"}
    outcome, count, observed = check.get("outcome"), check.get("count"), check.get("observedAtMs")
    _require(kind in ("syntax", "isolated_unittest") and type(outcome) is str and outcome in _CHECKS
             and (count is None or _integer(count, 0, 100_000)) and _integer(observed)
             and (kind != "syntax" or count in (None, 0))
             and (outcome != "passed" or (count == 0 if kind == "syntax" else _integer(count, 1, 100_000))),
             "invalid_receipt")
    return dict(kind=kind, outcome=outcome, count=count, observedAtMs=observed)


def _publication(state, source, check):
    _require(type(source) is dict and source.get("state") in _PUBLICATION.get(state, ("none",)),
             "invalid_receipt")
    if state in ("review", "applying", "applied", "reconcile_required"):
        _require(check.get("outcome") == "passed", "invalid_receipt")
    if state != "applied":
        return dict(state=source["state"])
    observed = source.get("observedAtMs")
    _require(source.get("readback") == "verified"
             and source.get("method") in ("initial_readback", "recovered_readback")
             and _integer(observed, check["observedAtMs"]), "invalid_receipt")
    return dict(state="applied", readback="verified", method=source["method"], observedAtMs=observed)


def _result(task_id, state, revision, source_check, source_publication):
    _require(type(state) is str and state in _STATES and (
        revision is None if state == "unlinked" else _integer(revision, 1)
    ), "invalid_receipt")
    check = _check_summary(source_check)
    _require(state != "unlinked" or check["kind"] == "none", "invalid_receipt")
    publication = _publication(state, source_publication, check)
    status, next_step = _STATES[state]
    return dict(schemaVersion=VERSION, kind="relay-project-result", taskId=task_id, status=status,
                evidence=dict(journalState=state, journalRevision=revision, check=check, publication=publication),
                nextTasks=[next_step])


def parse_result(raw):
    """Check a result file's shape and consistency. This is not producer authentication."""
    data = _decode(raw)
    _header(data, "relay-project-result", _RESULT_KEYS)
    evidence = data["evidence"]
    _keys(evidence, {"journalState", "journalRevision", "check", "publication"})
    rebuilt = _result(data["taskId"], evidence["journalState"], evidence["journalRevision"],
                      evidence["check"], evidence["publication"])
    _require(data == rebuilt, "invalid_result")
    return rebuilt


class LocalHandoff:
    """Owner-only handoff ledger using Relay's autocommit DB, Row factory and lock.

    authorize and read_journal are trusted PC host callbacks. read_journal takes
    (owner, goal_id) and resolves the actual owner receipt locally.
    """
    def __init__(self, db, lock, *, authorize, read_journal, clock=None):
        self.db = db
        self.lock = lock
        self.authorize = authorize
        self.read_journal = read_journal
        self.clock = clock or (lambda: time_ns() // 1_000_000)

    @contextmanager
    def _write(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def _key(self, owner, task_id=_NO_TASK):
        _require(type(owner) is Owner and owner.workspace == "owner"
                 and type(owner.actor) is str and 0 < len(owner.actor) <= 128
                 and _integer(owner.selection_version) and self.authorize(owner), "unavailable")
        if task_id is _NO_TASK:
            return owner.actor, owner.workspace
        _require(_matches(_TASK, task_id), "invalid_task_id")
        return owner.actor, owner.workspace, task_id

    def _find(self, key):
        return self.db.execute(
            "SELECT * FROM project_handoff_imports WHERE owner_actor=? AND workspace=? AND task_id=?", key,
        ).fetchone()

    def _read_receipt(self, owner, goal_id):
        try:
            receipt = self.read_journal(owner, goal_id)
        except (KeyError, ValueError):
            raise HandoffError("unavailable") from None
        _require(type(receipt) is dict and type(receipt.get("schemaVersion")) is int
                 and receipt["schemaVersion"] == 1 and receipt.get("goalId") == goal_id, "invalid_receipt")
        return receipt

    @staticmethod
    def _document(goal):
        raw = _canonical(goal.document())
        _require(len(raw) <= MAX_BYTES, "invalid_size")
        return raw, sha256(raw).hexdigest()

    @staticmethod
    def _same(existing, fingerprint):
        if existing is not None:
            _require(existing["document_sha256"] == fingerprint, "task_conflict")
        return existing is not None

    def preview(self, owner, raw):
        """Inspect a local document. This never creates a draft or changes any row."""
        with self.lock:
            self._key(owner)
            goal = parse_goal(raw, now_ms=self.clock())
            _, fingerprint = self._document(goal)
            exists = self._same(self._find(self._key(owner, goal.task_id)), fingerprint)
            return Preview(goal, exists, owner, fingerprint)

    def import_goal(self, owner, raw, preview, *, confirmed=False):
        """Accept the exact preview after a separate PC confirmation."""
        _require(confirmed is True, "confirmation_required")
        with self.lock:
            self._key(owner)
            now = self.clock()
            goal = parse_goal(raw, now_ms=now)
            document, fingerprint = self._document(goal)
            _require(type(preview) is Preview and preview.owner == owner and preview.goal == goal
                     and preview.digest == fingerprint, "stale_preview")
            key = self._key(owner, goal.task_id)
            with self._write():
                prior = self._find(key)
                if self._same(prior, fingerprint):
                    return ImportResult(goal, prior["imported_ms"], True)
                total = self.db.execute(
                    "SELECT count(*) FROM project_handoff_imports WHERE owner_actor=? AND workspace=?", key[:2],
                ).fetchone()[0]
                _require(total < MAX_TASKS, "quota_reached")
                self.db.execute(
                    """INSERT INTO project_handoff_imports
                       (owner_actor,workspace,task_id,document_sha256,document,imported_ms)
                       VALUES (?,?,?,?,?,?)""", (*key, fingerprint, document.decode("utf-8"), now),
                )
                return ImportResult(goal, now, False)

    def accepted_goal(self, owner, task_id):
        """Read a still-current accepted goal and its private draft link."""
        with self.lock:
            key = self._key(owner, task_id)
            record = self._find(key)
            _require(record is not None, "unavailable")
            goal = parse_goal(record["document"].encode("utf-8"), now_ms=self.clock())
            return goal, record["journal_goal_id"]

    def link_goal(self, owner, task_id, journal_goal_id, *, confirmed=False):
        """Link a host-created, owner-reviewed journal draft. Does not create or start it."""
        _require(confirmed is True, "confirmation_required")
        with self.lock:
            key = self._key(owner, task_id)
            _require(_matches(_GOAL_ID, journal_goal_id), "invalid_journal_id")
            prior = self._find(key)
            _require(prior is not None, "unavailable")
            if prior["journal_goal_id"] is not None:
                _require(prior["journal_goal_id"] == journal_goal_id, "journal_conflict")
                self._read_receipt(owner, journal_goal_id)
                return
            document = parse_goal(prior["document"].encode("utf-8"), now_ms=self.clock())
            receipt = self._read_receipt(owner, journal_goal_id)
            _require(receipt.get("state") in ("draft", "ready") and receipt.get("goalText") == document.goal
                     and receipt.get("criteria") == list(document.acceptance_criteria), "journal_mismatch")
            with self._write():
                self._key(owner, task_id)
                other = self.db.execute(
                    """SELECT 1 FROM project_handoff_imports WHERE owner_actor=? AND workspace=?
                       AND journal_goal_id=?""", (*key[:2], journal_goal_id),
                ).fetchone()
                _require(other is None, "journal_conflict")
                changed = self.db.execute(
                    """UPDATE project_handoff_imports SET journal_goal_id=?
                       WHERE owner_actor=? AND workspace=? AND task_id=? AND journal_goal_id IS NULL""",
                    (journal_goal_id, *key),
                )
                _require(changed.rowcount == 1, "journal_conflict")

    def preview_result(self, owner, task_id):
        """Read typed evidence for owner review without approving a release."""
        with self.lock:
            key = self._key(owner, task_id)
            imported = self._find(key)
            _require(imported is not None, "unavailable")
            goal_id = imported["journal_goal_id"]
            if goal_id is None:
                result = _result(task_id, "unlinked", None, {"kind":"none"}, {"state":"none"})
            else:
                receipt = self._read_receipt(owner, goal_id)
                result = _result(task_id, receipt.get("state"), receipt.get("revision"),
                                 receipt.get("check"), receipt.get("publication"))
            self._key(owner, task_id)
            return result

    def export_result(self, owner, task_id, *, confirmed=False):
        """Return an explicitly requested result document. The host controls file saving."""
        _require(confirmed is True, "confirmation_required")
        return _canonical(self.preview_result(owner, task_id)) + b"\n"
