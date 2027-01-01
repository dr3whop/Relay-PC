"""Private, standalone repair journal. Trusted coordinators own all effects.

Use Relay's autocommit SQLite connection, Row factory and application RLock.
The owner authorizer must recheck the authenticated PC session and its current
Personal selection on each call. Scope, child, trial and effect inputs come
from trusted in-process adapters only. This module has no filesystem authority.
"""
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
import re
from secrets import token_hex
from time import time_ns


_VERSION = 1
_STORAGE_VERSION = 2
_PROCESS = object()
_SCHEMA = """
CREATE TABLE IF NOT EXISTS repair_schema (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    version INTEGER NOT NULL CHECK (version > 0)
);
INSERT INTO repair_schema (singleton, version) VALUES (1, 1)
ON CONFLICT (singleton) DO NOTHING;

CREATE TABLE IF NOT EXISTS repair_goals (
    id TEXT PRIMARY KEY NOT NULL,
    owner_actor TEXT NOT NULL,
    workspace TEXT NOT NULL CHECK (workspace = 'owner'),
    origin TEXT NOT NULL CHECK (origin IN ('pc', 'shared_draft')),
    goal_text TEXT NOT NULL CHECK (length(goal_text) BETWEEN 1 AND 2000),
    criteria_json TEXT NOT NULL DEFAULT '[]' CHECK (length(criteria_json) <= 8192),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    state TEXT NOT NULL CHECK (state IN (
        'draft', 'ready', 'running', 'review', 'needs_reconnect', 'applying',
        'reconcile_required', 'applied', 'failed', 'stopped', 'declined', 'stale'
    )),
    reconnect_from TEXT CHECK (reconnect_from IN ('ready', 'running', 'review')),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    CHECK ((state = 'needs_reconnect') = (reconnect_from IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS repair_owner_goals
ON repair_goals(owner_actor, workspace, updated_ms DESC, id);

-- One scope and optional current child per goal in v1.
CREATE TABLE IF NOT EXISTS repair_scopes (
    goal_id TEXT PRIMARY KEY NOT NULL REFERENCES repair_goals(id) ON DELETE CASCADE,
    topic_id TEXT,
    job_id TEXT UNIQUE,
    resume_after_slot INTEGER CHECK (resume_after_slot BETWEEN 1 AND 2),
    root_fingerprint TEXT NOT NULL CHECK (length(root_fingerprint) BETWEEN 1 AND 256),
    branch TEXT NOT NULL CHECK (length(branch) BETWEEN 1 AND 255),
    head TEXT NOT NULL CHECK (length(head) IN (40, 64) AND head NOT GLOB '*[^0-9a-f]*'),
    manifest_json TEXT NOT NULL CHECK (length(manifest_json) BETWEEN 2 AND 8192),
    manifest_sha256 TEXT NOT NULL CHECK (
        length(manifest_sha256) = 64 AND manifest_sha256 NOT GLOB '*[^0-9a-f]*'
    )
);

CREATE TABLE IF NOT EXISTS repair_attempts (
    goal_id TEXT NOT NULL REFERENCES repair_scopes(goal_id) ON DELETE CASCADE,
    slot INTEGER NOT NULL CHECK (slot BETWEEN 0 AND 3),
    status TEXT NOT NULL CHECK (status IN (
        'claimed', 'passed', 'failed', 'invalid_output', 'timed_out',
        'worker_unavailable', 'interrupted', 'cancelled'
    )),
    check_kind TEXT NOT NULL CHECK (check_kind IN ('syntax', 'isolated_unittest')),
    manifest_sha256 TEXT NOT NULL CHECK (
        length(manifest_sha256) = 64 AND manifest_sha256 NOT GLOB '*[^0-9a-f]*'
    ),
    staged_target_sha256 TEXT CHECK (
        length(staged_target_sha256) = 64 AND staged_target_sha256 NOT GLOB '*[^0-9a-f]*'
    ),
    case_count INTEGER CHECK (case_count BETWEEN 0 AND 100000),
    private_diagnostic TEXT CHECK (length(private_diagnostic) <= 1600),
    claimed_ms INTEGER NOT NULL,
    finished_ms INTEGER,
    PRIMARY KEY (goal_id, slot),
    CHECK ((status = 'claimed') = (finished_ms IS NULL)),
    CHECK (check_kind <> 'syntax' OR case_count IS NULL OR case_count = 0),
    CHECK (status <> 'passed' OR (
        staged_target_sha256 IS NOT NULL AND case_count IS NOT NULL
        AND (check_kind = 'syntax' OR case_count > 0)
    ))
);
CREATE UNIQUE INDEX IF NOT EXISTS repair_one_claim
ON repair_attempts(goal_id) WHERE status = 'claimed';

-- Insert only when the accepted trial and review transition commit.
CREATE TABLE IF NOT EXISTS repair_candidates (
    goal_id TEXT PRIMARY KEY NOT NULL REFERENCES repair_scopes(goal_id) ON DELETE CASCADE,
    id TEXT NOT NULL UNIQUE,
    slot INTEGER NOT NULL CHECK (slot BETWEEN 1 AND 3),
    publish_bytes BLOB NOT NULL CHECK (typeof(publish_bytes) = 'blob' AND length(publish_bytes) BETWEEN 1 AND 262144),
    publish_sha256 TEXT NOT NULL CHECK (length(publish_sha256) = 64 AND publish_sha256 NOT GLOB '*[^0-9a-f]*'),
    diff TEXT NOT NULL CHECK (length(diff) <= 524288),
    FOREIGN KEY (goal_id, slot) REFERENCES repair_attempts(goal_id, slot)
);

-- Journal projection of the adapter's evidence. Contains no backup or ref locator.
CREATE TABLE IF NOT EXISTS repair_publications (
    goal_id TEXT PRIMARY KEY NOT NULL REFERENCES repair_candidates(goal_id) ON DELETE CASCADE,
    operation_id TEXT NOT NULL UNIQUE,
    approved_revision INTEGER NOT NULL CHECK (approved_revision >= 1),
    approved_ms INTEGER NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN (
        'pending', 'verified', 'confirmed_no_write', 'uncertain'
    )),
    method TEXT CHECK (method IN ('initial_readback', 'recovered_readback')),
    observed_sha256 TEXT CHECK (
        length(observed_sha256) = 64 AND observed_sha256 NOT GLOB '*[^0-9a-f]*'
    ),
    observed_ms INTEGER,
    effect_reason TEXT,
    CHECK (
        (outcome = 'verified' AND method IS NOT NULL AND observed_sha256 IS NOT NULL AND observed_ms IS NOT NULL)
        OR (outcome <> 'verified' AND method IS NULL AND observed_sha256 IS NULL AND observed_ms IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS repair_events (
    goal_id TEXT NOT NULL REFERENCES repair_goals(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL CHECK (seq >= 1),
    event_code TEXT NOT NULL,
    slot INTEGER CHECK (slot BETWEEN 0 AND 3),
    at_ms INTEGER NOT NULL,
    PRIMARY KEY (goal_id, seq)
);

CREATE TABLE IF NOT EXISTS repair_requests (
    owner_actor TEXT NOT NULL,
    workspace TEXT NOT NULL CHECK (workspace = 'owner'),
    operation TEXT NOT NULL,
    request_id TEXT NOT NULL CHECK (
        length(request_id) = 32 AND request_id NOT GLOB '*[^0-9a-f]*'
    ),
    request_sha256 TEXT NOT NULL CHECK (
        length(request_sha256) = 64 AND request_sha256 NOT GLOB '*[^0-9a-f]*'
    ),
    goal_id TEXT NOT NULL REFERENCES repair_goals(id) ON DELETE CASCADE,
    result_json TEXT NOT NULL CHECK (length(result_json) <= 2048),
    PRIMARY KEY (owner_actor, workspace, operation, request_id)
);

CREATE TABLE IF NOT EXISTS repair_children (
    job_id TEXT PRIMARY KEY NOT NULL,
    goal_id TEXT NOT NULL REFERENCES repair_scopes(goal_id) ON DELETE CASCADE
);
"""
_SAVE_SCHEMA = """
CREATE TABLE IF NOT EXISTS repair_review_digests (
    goal_id TEXT PRIMARY KEY NOT NULL REFERENCES repair_candidates(goal_id) ON DELETE CASCADE,
    diff_sha256 TEXT NOT NULL CHECK (length(diff_sha256)=64 AND diff_sha256 NOT GLOB '*[^0-9a-f]*')
);
CREATE TABLE IF NOT EXISTS repair_save_approvals (
    operation_id TEXT PRIMARY KEY NOT NULL REFERENCES repair_publications(operation_id) ON DELETE CASCADE,
    candidate_id TEXT NOT NULL REFERENCES repair_candidates(id) ON DELETE CASCADE,
    publish_sha256 TEXT NOT NULL CHECK (length(publish_sha256)=64 AND publish_sha256 NOT GLOB '*[^0-9a-f]*'),
    diff_sha256 TEXT NOT NULL CHECK (length(diff_sha256)=64 AND diff_sha256 NOT GLOB '*[^0-9a-f]*'),
    selection_version INTEGER NOT NULL CHECK (selection_version >= 0)
);
CREATE TABLE IF NOT EXISTS repair_save_claims (
    operation_id TEXT PRIMARY KEY NOT NULL REFERENCES repair_save_approvals(operation_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    claimed_ms INTEGER NOT NULL
);
"""
_ID = re.compile(r"[0-9a-f]{32}")
_SHA = re.compile(r"[0-9a-f]{64}")
_HEAD = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_PART = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
_STOPPABLE = ("draft", "ready", "running", "review", "needs_reconnect")
_TRIAL_OUTCOMES = ("passed", "failed", "invalid_output", "timed_out", "worker_unavailable")
_NEXT = {
    "draft": "select_scope_on_pc", "ready": "queue_on_pc", "running": "wait",
    "review": "review_on_pc", "needs_reconnect": "reconnect_on_pc",
    "applying": "wait_for_readback", "reconcile_required": "reconcile_on_pc",
    "applied": "none", "failed": "none", "stopped": "none", "declined": "none", "stale": "new_goal",
}
_EVENTS = frozenset((
    "goal_created", "scope_selected", "child_attached", "run_started",
    "attempt_claimed", "attempt_finished", "review_ready", "stopped", "declined",
    "restart_reconnect", "restart_reconcile", "scope_stale", "run_resumable",
    "review_reconnected", "attempt_budget_exhausted", "baseline_interrupted",
    "approval_recorded", "publication_uncertain", "publication_verified",
    "publication_no_write", "save_claimed", "run_failed",
))


class JournalError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _check(condition, code):
    if not condition:
        raise JournalError(code)


def _matches(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def _text(value, limit, *, blank=False):
    return (type(value) is str and len(value) <= limit and (blank or bool(value.strip()))
            and "\x00" not in value and not re.search(r"[\ud800-\udfff]", value))


def _integer(value, minimum=0, maximum=(1 << 63) - 1):
    return type(value) is int and minimum <= value <= maximum


def _json(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _digest(value):
    return sha256(value).hexdigest()


def migrate(db):
    """Add journal tables inside a transaction owned by the profile migrator."""
    _check(db.in_transaction and db.execute("PRAGMA foreign_keys").fetchone()[0], "migration_context")
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='repair_schema'").fetchone()
    version = 1
    if exists:
        row = db.execute("SELECT version FROM repair_schema WHERE singleton=1").fetchone()
        _check(row is not None and row[0] in (1, _STORAGE_VERSION), "unsupported_schema")
        version = row[0]
    for statement in (_SCHEMA + _SAVE_SCHEMA).split(";"):
        if statement.strip():
            db.execute(statement)
    if version == 1:
        # Bind retained reviews to the exact stored diff. An old approval has
        # no user acknowledgement of this digest and receives no save claim.
        rows = db.execute("SELECT goal_id,diff FROM repair_candidates").fetchall()
        db.executemany("INSERT INTO repair_review_digests VALUES (?,?)",
                       ((goal_id, _digest(diff.encode("utf-8"))) for goal_id, diff in rows))
        db.execute("UPDATE repair_schema SET version=? WHERE singleton=1", (_STORAGE_VERSION,))


@dataclass(frozen=True)
class Owner:
    actor: str
    workspace: str
    selection_version: int


@dataclass(frozen=True)
class FileInput:
    path: str
    sha256: str | None


@dataclass(frozen=True)
class Scope:
    root_fingerprint: str
    branch: str
    head: str
    topic_id: str
    target: FileInput
    symbol: str = ""
    test: FileInput | None = None
    support: tuple[FileInput, ...] = ()
    initializers_sha256: str | None = None


@dataclass(frozen=True)
class Trial:
    outcome: str
    staged_sha256: str | None
    case_count: int | None
    private_diagnostic: str = ""


@dataclass(frozen=True)
class Candidate:
    slot: int
    publish_bytes: bytes
    diff: str


@dataclass(frozen=True, eq=False)
class _ApprovalPermit:
    owner: Owner
    goal_id: str
    operation_id: str
    revision: int
    issuer: object = field(repr=False)


@dataclass(frozen=True)
class ApprovalForSave:
    """Internal adapter result. Send only acknowledgement to the PC client."""
    acknowledgement: dict
    permit: _ApprovalPermit | None = field(repr=False)


@dataclass(frozen=True, eq=False)
class SaveClaim:
    """Private result for the in-process save adapter. Never serialize it."""
    operation_id: str
    candidate_id: str
    revision: int
    publish_sha256: str
    diff_sha256: str
    publish_bytes: bytes = field(repr=False)
    _token: object = field(repr=False)


@dataclass(frozen=True)
class Effect:
    outcome: str
    method: str | None = None
    observed_sha256: str | None = None
    observed_ms: int | None = None
    reason: str | None = None


@dataclass(frozen=True, eq=False)
class _Run:
    owner: Owner
    goal_id: str
    job_id: str


@dataclass(frozen=True, eq=False)
class _Reconcile:
    owner: Owner
    goal_id: str
    revision: int
    operation_id: str
    target_sha256: str | None


def _file(item, *, target=False):
    _check(type(item) is FileInput and _text(item.path, 180), "invalid_scope")
    parts = item.path.split("/")
    _check(parts[-1].endswith(".py"), "invalid_scope")
    names = [*parts[:-1], parts[-1][:-3]]
    _check(all(_matches(_PART, name) for name in names), "invalid_scope")
    _check(_matches(_SHA, item.sha256) or (target and item.sha256 is None), "invalid_scope")
    return asdict(item)


def _scope(scope):
    _check(type(scope) is Scope and _text(scope.root_fingerprint, 256)
           and _text(scope.branch, 255) and _matches(_HEAD, scope.head)
           and _text(scope.topic_id, 128) and _text(scope.symbol, 120, blank=True)
           and type(scope.support) is tuple and len(scope.support) <= 4, "invalid_scope")
    _check(not scope.symbol or all(part.isidentifier() for part in scope.symbol.split(".")), "invalid_scope")
    target = _file(scope.target, target=True)
    test = _file(scope.test) if scope.test is not None else None
    support = [_file(item) for item in scope.support]
    items = [target, *support] + ([test] if test else [])
    _check(len({item["path"].casefold() for item in items}) == len(items), "invalid_scope")
    manifest = dict(target=target, symbol=scope.symbol, test=test, support=support)
    if scope.initializers_sha256 is not None:
        _check(_matches(_SHA, scope.initializers_sha256), "invalid_scope")
        manifest["initializersSha256"] = scope.initializers_sha256
    manifest = _json(manifest)
    _check(len(manifest) <= 8192, "invalid_scope")
    return dict(root_fingerprint=scope.root_fingerprint, branch=scope.branch, head=scope.head,
                topic_id=scope.topic_id, manifest_json=manifest, manifest_sha256=_digest(manifest.encode()))


def _same_scope(saved, scope, *, compare_target=True):
    manifest = json.loads(scope["manifest_json"])
    prior = json.loads(saved["manifest_json"])
    if not compare_target:
        manifest["target"]["sha256"] = prior["target"]["sha256"]
    return manifest == prior and all(
        saved[key] == scope[key] for key in ("root_fingerprint", "branch", "head", "topic_id")
    )


def _publish_staged_digest(raw):
    try:
        return _digest(raw.decode("utf-8-sig").encode("utf-8"))
    except UnicodeError:
        raise JournalError("invalid_candidate") from None


class Journal:
    """Local storage. Call one instance per profile process with its Relay lock."""

    def __init__(self, db, lock, *, authorize, clock=None, new_id=None, project_verified=None):
        self.db = db
        self.lock = lock
        self.authorize = authorize
        self.project_verified = project_verified
        self.clock = clock or (lambda: time_ns() // 1_000_000)
        self.new_id = new_id or (lambda: token_hex(16))
        self.runs = {}
        self.reconciliations = {}
        self.save_tokens = {}

    @contextmanager
    def _transaction(self, *, write=False):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield
                self.db.commit()
            except BaseException:
                self.db.rollback()
                raise

    def _one(self, sql, *args):
        return self.db.execute(sql, args).fetchone()

    def _owner(self, owner):
        _check(type(owner) is Owner and owner.workspace == "owner" and _text(owner.actor, 128)
               and _integer(owner.selection_version) and self.authorize(owner), "not_found")

    def _goal(self, owner, goal_id):
        self._owner(owner)
        _check(_matches(_ID, goal_id), "not_found")
        row = self._one("SELECT * FROM repair_goals WHERE id=? AND owner_actor=? AND workspace=?",
                        goal_id, owner.actor, owner.workspace)
        _check(row is not None, "not_found")
        return row

    @staticmethod
    def _expect(row, expected_revision, states):
        _check(_integer(expected_revision, 1) and row["revision"] == expected_revision, "revision_conflict")
        _check(row["state"] in states, "invalid_transition")

    def _event(self, goal_id, seq, code, at_ms, slot=None):
        _check(code in _EVENTS, "invalid_event")
        self.db.execute("INSERT INTO repair_events VALUES (?,?,?,?,?)", (goal_id, seq, code, slot, at_ms))

    def _advance(self, row, state, code, *, slot=None, reconnect_from=None, at_ms=None):
        at_ms = self.clock() if at_ms is None else at_ms
        revision = row["revision"] + 1
        changed = self.db.execute(
            """UPDATE repair_goals SET revision=?,state=?,reconnect_from=?,updated_ms=?
               WHERE id=? AND revision=?""",
            (revision, state, reconnect_from, at_ms, row["id"], row["revision"]),
        )
        _check(changed.rowcount == 1, "revision_conflict")
        self._event(row["id"], revision, code, at_ms, slot)
        return dict(goalId=row["id"], revision=revision, state=state)

    def _new_id(self):
        value = self.new_id()
        _check(_matches(_ID, value), "invalid_identifier")
        return value

    def _command(self, owner, operation, request_id, payload, apply, *, goal_id=None):
        with self._transaction(write=True):
            row = None if operation == "create" else self._goal(owner, goal_id)
            if row is None:
                self._owner(owner)
            _check(_matches(_ID, request_id), "invalid_request")
            fingerprint = _digest(_json(dict(goal=goal_id, arguments=payload)).encode())
            key = (owner.actor, owner.workspace, operation, request_id)
            prior = self._one(
                """SELECT request_sha256,result_json FROM repair_requests
                   WHERE owner_actor=? AND workspace=? AND operation=? AND request_id=?""", *key,
            )
            if prior is not None:
                _check(prior["request_sha256"] == fingerprint, "request_conflict")
                return json.loads(prior["result_json"])
            result = apply(row)
            self.db.execute("INSERT INTO repair_requests VALUES (?,?,?,?,?,?,?)",
                            (*key, fingerprint, result["goalId"], _json(result)))
            return result

    def register_queued_child(self, owner, job_id, goal_text, verified_scope, *, draft_id=None):
        """Link the journal in Relay's existing queue transaction."""
        scope = _scope(verified_scope)
        _check(_text(job_id, 128) and _text(goal_text, 2000), "invalid_request")
        with self.lock:
            _check(self.db.in_transaction, "submission_transaction_required")
            self._owner(owner)
            at = self.clock()
            if draft_id is None:
                _check(self._one("SELECT count(*) FROM repair_goals")[0] < 100, "quota_reached")
                goal = self._new_id()
                self.db.execute(
                    """INSERT INTO repair_goals
                       (id,owner_actor,workspace,origin,goal_text,revision,state,created_ms,updated_ms)
                       VALUES (?,?,'owner','pc',?,3,'ready',?,?)""",
                    (goal, owner.actor, goal_text, at, at),
                )
                for seq, code in enumerate(("goal_created", "scope_selected", "child_attached"), 1):
                    self._event(goal, seq, code, at)
            else:
                draft = self._goal(owner, draft_id)
                _check(draft["state"] == "draft" and draft["goal_text"] == goal_text, "invalid_transition")
                goal = draft["id"]
                scoped = self._advance(draft, "ready", "scope_selected", at_ms=at)
                self._advance(dict(draft, revision=scoped["revision"]), "ready", "child_attached", at_ms=at)
            self.db.execute(
                """INSERT INTO repair_scopes
                   (goal_id,topic_id,job_id,root_fingerprint,branch,head,manifest_json,manifest_sha256)
                   VALUES (:goal,:topic_id,:job_id,:root_fingerprint,:branch,:head,:manifest_json,:manifest_sha256)""",
                dict(goal=goal, job_id=job_id, **scope),
            )
            self.db.execute("INSERT INTO repair_children VALUES (?,?)", (job_id, goal))
            return goal

    def end_child(self, goal_id, job_id, *, stopped):
        """Trusted worker failure after the linked job stops or loses access."""
        with self._transaction(write=True):
            row = self._one(
                """SELECT g.* FROM repair_goals g JOIN repair_scopes s ON g.id=s.goal_id
                   WHERE g.id=? AND s.job_id=? AND g.state IN ('running','ready')""",
                goal_id, job_id,
            )
            if row is not None:
                at = self.clock()
                self._close_claim(goal_id, "cancelled" if stopped else "interrupted", at)
                return self._advance(row, "stopped" if stopped else "failed",
                                     "stopped" if stopped else "run_failed", at_ms=at)

    def create_goal(self, owner, request_id, goal_text, criteria=()):
        _check(_text(goal_text, 2000) and type(criteria) is tuple and len(criteria) <= 8
               and all(_text(item, 256) for item in criteria), "invalid_request")
        criteria_json = _json(criteria)
        _check(len(criteria_json) <= 8192, "invalid_request")

        def apply(_):
            total = self._one("SELECT count(*) FROM repair_goals")[0]
            _check(total < 100, "quota_reached")
            goal_id, at = self._new_id(), self.clock()
            self.db.execute(
                """INSERT INTO repair_goals
                   (id,owner_actor,workspace,origin,goal_text,criteria_json,revision,state,created_ms,updated_ms)
                   VALUES (?,?,?,'pc',?,?,1,'draft',?,?)""",
                (goal_id, owner.actor, owner.workspace, goal_text, criteria_json, at, at),
            )
            self._event(goal_id, 1, "goal_created", at)
            return dict(goalId=goal_id, revision=1, state="draft")

        return self._command(owner, "create", request_id, (goal_text, criteria), apply)

    def select_scope(self, owner, goal_id, expected_revision, request_id, verified_scope):
        scope = _scope(verified_scope)

        def apply(row):
            self._expect(row, expected_revision, ("draft",))
            self.db.execute(
                """INSERT INTO repair_scopes
                   (goal_id,topic_id,root_fingerprint,branch,head,manifest_json,manifest_sha256)
                   VALUES (:goal,:topic_id,:root_fingerprint,:branch,:head,:manifest_json,:manifest_sha256)""",
                dict(goal=goal_id, **scope),
            )
            return self._advance(row, "ready", "scope_selected")

        return self._command(owner, "select_scope", request_id, (expected_revision, scope), apply, goal_id=goal_id)

    def attach_child(self, owner, goal_id, expected_revision, request_id, job_id):
        """Store the protected job ID supplied by the trusted queue adapter."""
        _check(_text(job_id, 128), "invalid_request")

        def apply(row):
            self._expect(row, expected_revision, ("ready",))
            _check(self._one("SELECT 1 FROM repair_children WHERE job_id=?", job_id) is None,
                   "invalid_transition")
            changed = self.db.execute("UPDATE repair_scopes SET job_id=? WHERE goal_id=? AND job_id IS NULL",
                                      (job_id, goal_id))
            _check(changed.rowcount == 1, "invalid_transition")
            self.db.execute("INSERT INTO repair_children VALUES (?,?)", (job_id, goal_id))
            return self._advance(row, "ready", "child_attached")

        return self._command(owner, "attach_child", request_id, (expected_revision, job_id), apply, goal_id=goal_id)

    def begin_run(self, owner, goal_id, expected_revision, job_id):
        _check(_text(job_id, 128), "invalid_request")
        with self.lock:
            with self._transaction(write=True):
                row = self._goal(owner, goal_id)
                self._expect(row, expected_revision, ("ready",))
                scope = self._one("SELECT job_id FROM repair_scopes WHERE goal_id=?", goal_id)
                _check(scope is not None and scope["job_id"] == job_id, "invalid_transition")
                self._advance(row, "running", "run_started")
            lease = _Run(owner, goal_id, job_id)
            self.runs[goal_id] = lease
            return lease

    def _running(self, owner, lease, expected_revision):
        self._owner(owner)
        _check(type(lease) is _Run and lease.owner == owner and self.runs.get(lease.goal_id) is lease,
               "invalid_transition")
        row = self._goal(owner, lease.goal_id)
        self._expect(row, expected_revision, ("running",))
        return row

    def claim_attempt(self, owner, lease, expected_revision, slot):
        with self._transaction(write=True):
            row = self._running(owner, lease, expected_revision)
            scope = self._one("SELECT * FROM repair_scopes WHERE goal_id=?", row["id"])
            trial = self._one("SELECT slot,status FROM repair_attempts WHERE goal_id=? ORDER BY slot DESC LIMIT 1", row["id"])
            manifest = json.loads(scope["manifest_json"])
            first = 0 if manifest["test"] and manifest["target"]["sha256"] else 1
            next_slot = first if trial is None else trial["slot"] + 1
            _check(_integer(slot, 0, 3) and slot == next_slot
                   and (trial is None or trial["status"] != "claimed")
                   and (trial is None or trial["slot"] == 0 or trial["status"] != "passed"
                        or trial["slot"] == scope["resume_after_slot"]),
                   "invalid_transition")
            kind = "isolated_unittest" if manifest["test"] else "syntax"
            at = self.clock()
            self.db.execute(
                """INSERT INTO repair_attempts
                   (goal_id,slot,status,check_kind,manifest_sha256,claimed_ms)
                   VALUES (?,?,'claimed',?,?,?)""",
                (row["id"], slot, kind, scope["manifest_sha256"], at),
            )
            return self._advance(row, "running", "attempt_claimed", slot=slot, at_ms=at)

    def finish_attempt(self, owner, lease, expected_revision, slot, trial):
        _check(type(trial) is Trial and trial.outcome in _TRIAL_OUTCOMES
               and (trial.staged_sha256 is None or _matches(_SHA, trial.staged_sha256))
               and (trial.case_count is None or _integer(trial.case_count, 0, 100_000))
               and _text(trial.private_diagnostic, 1600, blank=True)
               and _integer(slot, 0, 3), "invalid_trial")
        with self._transaction(write=True):
            row = self._running(owner, lease, expected_revision)
            attempt = self._one("SELECT * FROM repair_attempts WHERE goal_id=? AND slot=?", row["id"], slot)
            _check(attempt is not None and attempt["status"] == "claimed", "invalid_transition")
            if slot == 0 and trial.outcome in ("passed", "failed"):
                scope = self._one("SELECT manifest_json FROM repair_scopes WHERE goal_id=?", row["id"])
                # The worker sees normalized bytes. The adapter has checked those
                # against the selected original, even if it had a UTF-8 BOM.
                _check(json.loads(scope[0])["target"]["sha256"] is not None
                       and trial.staged_sha256 is not None and trial.case_count is not None, "invalid_trial")
            minimum = 0
            if trial.outcome == "passed":
                _check(trial.staged_sha256 is not None, "invalid_trial")
                if attempt["check_kind"] == "isolated_unittest":
                    baseline = self._one("SELECT case_count FROM repair_attempts WHERE goal_id=? AND slot=0", row["id"])
                    minimum = max(1, (baseline["case_count"] or 0) if baseline else 0)
                _check(_integer(trial.case_count, minimum, 100_000), "invalid_trial")
            if attempt["check_kind"] == "syntax":
                _check(trial.case_count in (None, 0), "invalid_trial")
            at = self.clock()
            self.db.execute(
                """UPDATE repair_attempts SET status=?,staged_target_sha256=?,case_count=?,
                   private_diagnostic=?,finished_ms=? WHERE goal_id=? AND slot=? AND status='claimed'""",
                (trial.outcome, trial.staged_sha256, trial.case_count, trial.private_diagnostic, at, row["id"], slot),
            )
            fatal = trial.outcome in ("timed_out", "worker_unavailable") or (slot == 0 and trial.outcome == "invalid_output")
            exhausted = slot == 3 and trial.outcome != "passed"
            return self._advance(row, "failed" if fatal or exhausted else "running",
                                 "attempt_finished", slot=slot, at_ms=at)

    def open_review(self, owner, lease, expected_revision, candidate):
        _check(type(candidate) is Candidate and _integer(candidate.slot, 1, 3)
               and type(candidate.publish_bytes) is bytes and 1 <= len(candidate.publish_bytes) <= 262_144
               and _text(candidate.diff, 524_288), "invalid_candidate")
        with self._transaction(write=True):
            row = self._running(owner, lease, expected_revision)
            trial = self._one("SELECT * FROM repair_attempts WHERE goal_id=? ORDER BY slot DESC LIMIT 1", row["id"])
            scope = self._one("SELECT resume_after_slot, manifest_sha256 FROM repair_scopes WHERE goal_id=?", row["id"])
            _check(trial is not None and trial["slot"] == candidate.slot and trial["status"] == "passed"
                   and trial["slot"] != scope["resume_after_slot"]
                   and trial["manifest_sha256"] == scope["manifest_sha256"]
                   and trial["staged_target_sha256"] == _publish_staged_digest(candidate.publish_bytes),
                   "invalid_candidate")
            publish_sha256 = _digest(candidate.publish_bytes)
            manifest = self._one("SELECT manifest_json FROM repair_scopes WHERE goal_id=?", row["id"])
            _check(publish_sha256 != json.loads(manifest[0])["target"]["sha256"], "invalid_candidate")
            candidate_id = self._new_id()
            self.db.execute("INSERT INTO repair_candidates VALUES (?,?,?,?,?,?)",
                            (row["id"], candidate_id, candidate.slot, candidate.publish_bytes,
                             publish_sha256, candidate.diff))
            diff_sha256 = _digest(candidate.diff.encode("utf-8"))
            self.db.execute("INSERT INTO repair_review_digests VALUES (?,?)", (row["id"], diff_sha256))
            result = self._advance(row, "review", "review_ready")
            return dict(result, candidateId=candidate_id, diffSha256=diff_sha256)

    def _close_claim(self, goal_id, status, at):
        self.db.execute(
            "UPDATE repair_attempts SET status=?, finished_ms=? WHERE goal_id=? AND status='claimed'",
            (status, at, goal_id),
        )

    def stop(self, owner, goal_id, expected_revision, request_id):
        def apply(row):
            self._expect(row, expected_revision, _STOPPABLE)
            at = self.clock()
            self._close_claim(goal_id, "cancelled", at)
            return self._advance(row, "stopped", "stopped", at_ms=at)

        return self._command(owner, "stop", request_id, expected_revision, apply, goal_id=goal_id)

    def decline(self, owner, goal_id, expected_revision, request_id):
        def apply(row):
            self._expect(row, expected_revision, ("review",))
            return self._advance(row, "declined", "declined")

        return self._command(owner, "decline", request_id, expected_revision, apply, goal_id=goal_id)

    def record_approval(self, owner, goal_id, expected_revision, request_id,
                        candidate_id, candidate_sha256, *, diff_sha256, verified_scope, for_save=False):
        """Record PC approval. Only a fresh trusted adapter call receives a permit."""
        _check(_matches(_ID, candidate_id) and _matches(_SHA, candidate_sha256)
               and _matches(_SHA, diff_sha256) and type(for_save) is bool, "invalid_request")
        scope = _scope(verified_scope)
        fresh = False

        def apply(row):
            nonlocal fresh
            self._expect(row, expected_revision, ("review",))
            candidate = self._one(
                """SELECT c.id,c.publish_sha256,c.diff,d.diff_sha256 FROM repair_candidates c
                   JOIN repair_review_digests d USING(goal_id) WHERE c.goal_id=?""", goal_id,
            )
            _check(candidate is not None and candidate["id"] == candidate_id
                   and candidate["publish_sha256"] == candidate_sha256
                   and candidate["diff_sha256"] == diff_sha256
                   and _digest(candidate["diff"].encode("utf-8")) == diff_sha256, "invalid_candidate")
            saved = self._one("SELECT * FROM repair_scopes WHERE goal_id=?", goal_id)
            if not _same_scope(saved, scope):
                return self._advance(row, "stale", "scope_stale")
            operation_id, at = self._new_id(), self.clock()
            self.db.execute(
                """INSERT INTO repair_publications (goal_id,operation_id,approved_revision,approved_ms,outcome)
                   VALUES (?,?,?,?,'pending')""",
                (goal_id, operation_id, expected_revision, at),
            )
            self.db.execute("INSERT INTO repair_save_approvals VALUES (?,?,?,?,?)",
                            (operation_id, candidate_id, candidate_sha256, diff_sha256, owner.selection_version))
            result = self._advance(row, "applying", "approval_recorded", at_ms=at)
            fresh = True
            return dict(result, operationId=operation_id)

        result = self._command(owner, "approve", request_id,
                               (expected_revision, candidate_id, candidate_sha256, diff_sha256),
                               apply, goal_id=goal_id)
        if not for_save:
            return result
        permit = (_ApprovalPermit(owner, goal_id, result["operationId"], result["revision"], _PROCESS)
                  if fresh else None)
        return ApprovalForSave(result, permit)

    def claim_save(self, owner, goal_id, expected_revision, operation_id, *, verified_scope, permit=None):
        """Return approved bytes once, after the durable claim commits.

        The trusted host must freshly verify the PC grant, repository scope,
        and owning job under its save lock. This method grants no file access.
        """
        _check(_matches(_ID, operation_id), "invalid_request")
        scope = _scope(verified_scope)
        with self.lock:
            with self._transaction(write=True):
                row = self._goal(owner, goal_id)
                approval = self._one(
                    """SELECT p.approved_ms,p.outcome,a.* FROM repair_publications p
                       JOIN repair_save_approvals a USING(operation_id)
                       WHERE p.operation_id=? AND p.goal_id=?""", operation_id, goal_id,
                )
                _check(approval is not None, "invalid_transition")
                _check(approval["selection_version"] == owner.selection_version, "invalid_scope")
                saved_scope = self._one("SELECT * FROM repair_scopes WHERE goal_id=?", goal_id)
                _check(_same_scope(saved_scope, scope), "invalid_scope")
                claimed = self._one("SELECT 1 FROM repair_save_claims WHERE operation_id=?", operation_id)
                _check(claimed is None, "save_already_claimed")
                self._expect(row, expected_revision, ("applying",))
                _check(type(permit) is _ApprovalPermit and permit.issuer is _PROCESS
                       and permit.owner == owner and permit.goal_id == goal_id
                       and permit.operation_id == operation_id and permit.revision == expected_revision,
                       "save_permit_required")
                _check(approval["outcome"] == "pending", "invalid_transition")
                candidate = self._one(
                    """SELECT c.id,c.publish_bytes,c.publish_sha256,c.diff,d.diff_sha256,
                              t.status,t.manifest_sha256,t.staged_target_sha256
                       FROM repair_candidates c JOIN repair_review_digests d USING(goal_id)
                       JOIN repair_attempts t ON t.goal_id=c.goal_id AND t.slot=c.slot
                       WHERE c.goal_id=?""", goal_id,
                )
                _check(candidate is not None and candidate["id"] == approval["candidate_id"]
                       and candidate["publish_sha256"] == approval["publish_sha256"]
                       and candidate["diff_sha256"] == approval["diff_sha256"]
                       and _digest(candidate["publish_bytes"]) == approval["publish_sha256"]
                       and _digest(candidate["diff"].encode("utf-8")) == approval["diff_sha256"]
                       and candidate["status"] == "passed"
                       and candidate["manifest_sha256"] == saved_scope["manifest_sha256"]
                       and _publish_staged_digest(candidate["publish_bytes"]) == candidate["staged_target_sha256"],
                       "invalid_candidate")
                at = self.clock()
                result = self._advance(row, "applying", "save_claimed", at_ms=at)
                self.db.execute("INSERT INTO repair_save_claims VALUES (?,?,?)",
                                (operation_id, result["revision"], at))
            token = object()
            self.save_tokens[operation_id] = token
            return SaveClaim(operation_id, approval["candidate_id"], result["revision"],
                             approval["publish_sha256"], approval["diff_sha256"],
                             candidate["publish_bytes"], token)

    def recover_on_startup(self):
        """Normalize records without inspecting folders, granting access, or running jobs."""
        with self.lock:
            with self._transaction(write=True):
                rows = self.db.execute(
                    "SELECT * FROM repair_goals WHERE state IN ('ready','running','review','applying')"
                ).fetchall()
                for row in rows:
                    at = self.clock()
                    if row["state"] == "applying":
                        self.db.execute(
                            "UPDATE repair_publications SET outcome='uncertain' WHERE goal_id=? AND outcome='pending'",
                            (row["id"],),
                        )
                        self._advance(row, "reconcile_required", "restart_reconcile", at_ms=at)
                    else:
                        self._close_claim(row["id"], "interrupted", at)
                        self._advance(row, "needs_reconnect", "restart_reconnect", reconnect_from=row["state"], at_ms=at)
            self.runs.clear()
            self.reconciliations.clear()
            self.save_tokens.clear()
            return len(rows)

    def confirm_reconnect(self, owner, goal_id, expected_revision, request_id, verified_scope, *, project_review=None):
        scope = _scope(verified_scope)

        def apply(row):
            self._expect(row, expected_revision, ("needs_reconnect",))
            saved = self._one("SELECT * FROM repair_scopes WHERE goal_id=?", goal_id)
            if not _same_scope(saved, scope):
                return self._advance(row, "stale", "scope_stale")
            if row["reconnect_from"] == "review":
                result = self._advance(row, "review", "review_reconnected")
                if project_review is not None:
                    project_review()
                return result
            baseline = self._one("SELECT status FROM repair_attempts WHERE goal_id=? AND slot=0", goal_id)
            if baseline and baseline["status"] == "interrupted":
                return self._advance(row, "failed", "baseline_interrupted")
            latest = self._one("SELECT slot,status FROM repair_attempts WHERE goal_id=? ORDER BY slot DESC LIMIT 1", goal_id)
            if latest and latest["slot"] == 3:
                return self._advance(row, "failed", "attempt_budget_exhausted")
            # Keep a completed passing trial if the process exited before it
            # stored a review. Its candidate bytes are unavailable on resume.
            discarded = latest["slot"] if latest and latest["slot"] > 0 and latest["status"] == "passed" else None
            self.db.execute("UPDATE repair_scopes SET job_id=NULL,resume_after_slot=? WHERE goal_id=?",
                            (discarded, goal_id))
            return self._advance(row, "ready", "run_resumable")

        return self._command(owner, "reconnect", request_id, (expected_revision, scope), apply, goal_id=goal_id)

    def begin_reconcile(self, owner, goal_id, expected_revision, verified_scope):
        """Bind a fresh authorized read to an unresolved publication, without granting anything."""
        scope = _scope(verified_scope)
        with self.lock:
            with self._transaction():
                row = self._goal(owner, goal_id)
                self._expect(row, expected_revision, ("reconcile_required",))
                saved = self._one("SELECT * FROM repair_scopes WHERE goal_id=?", goal_id)
                _check(_same_scope(saved, scope, compare_target=False), "invalid_scope")
                effect = self._one("SELECT operation_id FROM repair_publications WHERE goal_id=?", goal_id)
                _check(effect is not None, "invalid_transition")
            ticket = _Reconcile(owner, goal_id, expected_revision, effect[0], verified_scope.target.sha256)
            self.reconciliations[goal_id] = ticket
            return ticket

    def record_effect(self, operation_id, effect, *, claim=None, ticket=None):
        """Trusted save adapter only. A verified fact means required evidence was checked."""
        _check(_matches(_ID, operation_id) and type(effect) is Effect
               and effect.outcome in ("verified", "confirmed_no_write", "uncertain"), "invalid_evidence")
        if effect.outcome == "verified":
            _check(effect.method in ("initial_readback", "recovered_readback") and effect.reason is None
                   and _matches(_SHA, effect.observed_sha256) and _integer(effect.observed_ms), "invalid_evidence")
        else:
            reasons = ("stale", "stopped", "failed") if effect.outcome == "confirmed_no_write" else (None,)
            _check(effect.reason in reasons and effect.method is None
                   and effect.observed_sha256 is None and effect.observed_ms is None, "invalid_evidence")
        with self._transaction(write=True):
            saved = self._one("SELECT * FROM repair_publications WHERE operation_id=?", operation_id)
            _check(saved is not None, "invalid_transition")
            row = self._one("SELECT * FROM repair_goals WHERE id=?", saved["goal_id"])
            if ticket is not None:
                _check(type(ticket) is _Reconcile and self.reconciliations.get(row["id"]) is ticket
                       and ticket.operation_id == operation_id, "invalid_transition")
                self._owner(ticket.owner)
            durable = self._one("SELECT revision,claimed_ms FROM repair_save_claims WHERE operation_id=?",
                                operation_id)
            if claim is not None:
                _check(type(claim) is SaveClaim and claim.operation_id == operation_id and ticket is None
                       and durable is not None and claim.revision == durable["revision"]
                       and self.save_tokens.get(operation_id) is claim._token, "invalid_transition")
            if effect.method == "initial_readback":
                _check(claim is not None, "invalid_transition")
            if effect.method == "recovered_readback":
                _check(ticket is not None and durable is not None, "invalid_transition")
            prior = Effect(saved["outcome"], saved["method"], saved["observed_sha256"],
                           saved["observed_ms"], saved["effect_reason"])
            if effect == prior:
                return dict(goalId=row["id"], revision=row["revision"], state=row["state"])
            if row["state"] == "reconcile_required":
                _check(ticket is not None and ticket.revision == row["revision"]
                       and (effect.method != "initial_readback"), "invalid_transition")
            else:
                _check(row["state"] == "applying" and effect.method != "recovered_readback"
                       and ticket is None and (durable is None or claim is not None), "invalid_transition")
            if effect.outcome == "verified":
                binding = self._one("SELECT publish_sha256 FROM repair_save_approvals WHERE operation_id=?",
                                    operation_id)
                _check(binding is not None and durable is not None and effect.observed_sha256 == binding[0]
                       and effect.observed_ms >= max(saved["approved_ms"], durable["claimed_ms"])
                       and (ticket is None or ticket.target_sha256 == effect.observed_sha256), "invalid_evidence")
                state, event = "applied", "publication_verified"
            elif effect.outcome == "confirmed_no_write":
                if ticket is not None:
                    scope = self._one("SELECT manifest_json FROM repair_scopes WHERE goal_id=?", row["id"])
                    original = json.loads(scope[0])["target"]["sha256"]
                    _check(ticket.target_sha256 == original, "invalid_evidence")
                state, event = effect.reason, "publication_no_write"
            else:
                state, event = "reconcile_required", "publication_uncertain"
            self.db.execute(
                """UPDATE repair_publications SET outcome=?,method=?,observed_sha256=?,observed_ms=?,effect_reason=?
                   WHERE operation_id=?""",
                (effect.outcome, effect.method, effect.observed_sha256, effect.observed_ms, effect.reason, operation_id),
            )
            result = self._advance(row, state, event)
            if state == "applied" and self.project_verified is not None:
                self.project_verified(row["id"], operation_id)
            return result

    @staticmethod
    def _check_summary(trial):
        if trial is None:
            return dict(kind="none")
        return dict(kind=trial["check_kind"], outcome=trial["status"], count=trial["case_count"],
                    observedAtMs=trial["finished_ms"])

    @staticmethod
    def _publication_summary(goal, publication):
        if publication is None:
            return dict(state="pending_approval" if goal["state"] == "review" else "none")
        if publication["outcome"] == "verified":
            return dict(state="applied", readback="verified", method=publication["method"],
                        observedAtMs=publication["observed_ms"])
        return dict(state={
            "pending": "pending_readback", "uncertain": "reconcile_required",
            "confirmed_no_write": "confirmed_no_write",
        }[publication["outcome"]])

    def _receipt(self, owner, goal_id, after_sequence, limit, *, private):
        with self._transaction():
            goal = self._goal(owner, goal_id)
            _check(_integer(after_sequence, 0, goal["revision"]) and _integer(limit, 1, 50), "invalid_cursor")
            rows = self.db.execute(
                """SELECT seq,event_code,slot,at_ms FROM repair_events
                   WHERE goal_id=? AND seq>? ORDER BY seq LIMIT ?""",
                (goal_id, after_sequence, limit + 1),
            ).fetchall()
            _check(all(row["event_code"] in _EVENTS for row in rows), "invalid_event")
            events = [
                dict(seq=row["seq"], code=row["event_code"], atMs=row["at_ms"])
                for row in rows[:limit]
            ]
            trial = self._one(
                """SELECT * FROM repair_attempts WHERE goal_id=? AND slot>0 AND finished_ms IS NOT NULL
                   ORDER BY slot DESC LIMIT 1""", goal_id,
            )
            publication = self._one("SELECT * FROM repair_publications WHERE goal_id=?", goal_id)
            result = dict(schemaVersion=_VERSION, goalId=goal_id, revision=goal["revision"], state=goal["state"],
                          check=self._check_summary(trial), publication=self._publication_summary(goal, publication),
                          nextAction=_NEXT[goal["state"]], events=events,
                          nextCursor=events[-1]["seq"] if events else after_sequence, hasMore=len(rows) > limit)
            if private:
                for event, row in zip(events, rows):
                    if row["slot"] is not None:
                        event["slot"] = row["slot"]
                scope = self._one("SELECT * FROM repair_scopes WHERE goal_id=?", goal_id)
                candidate = self._one(
                    """SELECT c.id,c.slot,c.publish_sha256,c.diff,d.diff_sha256 FROM repair_candidates c
                       JOIN repair_review_digests d USING(goal_id) WHERE c.goal_id=?""", goal_id,
                )
                criteria = json.loads(goal["criteria_json"])
                result.update(goalText=goal["goal_text"], criteria=criteria,
                              reconnectFrom=goal["reconnect_from"],
                              attempts=[dict(row) for row in self.db.execute(
                                  "SELECT * FROM repair_attempts WHERE goal_id=? ORDER BY slot", (goal_id,)
                              )])
                manifest = json.loads(scope["manifest_json"]) if scope is not None else {}
                candidate_check = None
                selected_test = None
                if candidate is not None:
                    observed = next((attempt for attempt in result["attempts"]
                                     if attempt["slot"] == candidate["slot"]
                                     and attempt["finished_ms"] is not None), None)
                    if observed is not None:
                        candidate_check = dict(attemptSlot=observed["slot"], **self._check_summary(observed))
                        if (scope is not None and observed["check_kind"] == "isolated_unittest"
                                and observed["status"] == "passed"
                                and observed["manifest_sha256"] == scope["manifest_sha256"]):
                            selected_test = manifest.get("test")
                # An accepted criterion can link evidence already bound to the reviewed bytes.
                rows = [dict(source="goal", status="not_separately_tested")]
                for index, text in enumerate(criteria):
                    requirement = dict(source="criterion", index=index, status="not_separately_tested")
                    body, marker, reference = text.rpartition(" [selected-test:")
                    # Handoff text disallows slashes. Scope path components are identifiers,
                    # so dotted file references map back to one exact repository-relative path.
                    if (selected_test and marker and body and body == body.rstrip()
                            and "[selected-test:" not in body
                            and reference == selected_test["path"].replace("/", ".") + "]"):
                        requirement.update(status="linked_selected_suite", attemptSlot=candidate_check["attemptSlot"])
                    rows.append(requirement)
                result["requirementCoverage"] = dict(requirements=rows, reviewedCandidateCheck=candidate_check)
                if scope is not None:
                    result["scope"] = dict(manifest=manifest,
                                           manifestSha256=scope["manifest_sha256"], branch=scope["branch"],
                                           head=scope["head"], jobId=scope["job_id"], topicId=scope["topic_id"])
                if candidate is not None:
                    result["candidate"] = dict(candidate)
                if publication is not None:
                    result["localPublication"] = dict(publication)
            return result

    def owner_receipt(self, owner, goal_id, *, after_sequence=0, limit=50):
        return self._receipt(owner, goal_id, after_sequence, limit, private=True)

    def sanitized_receipt(self, owner, goal_id, *, after_sequence=0, limit=50):
        """PC-authorized manual copy. No export key, connection, or sharing authority."""
        return self._receipt(owner, goal_id, after_sequence, limit, private=False)
