"""Standalone PC Project Handoff request adapter.

The caller supplies an authenticated session and owns the chooser, popup and
local Blob download. There is no listener, folder access, queue or file write.
"""
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import re
from secrets import token_hex
import sys
from time import monotonic

from code_repair_journal import Owner as JournalOwner
from project_handoff import HandoffError, LocalHandoff, Owner, Preview, parse_result


REFERENCE_SECONDS = 120
MAX_REFERENCES = 64
_REFERENCE = re.compile(r"[a-f0-9]{32}")
_INPUTS = {
    "import-goal": {"previewId"},
    "create-draft": {"taskId", "repoAlias"},
    "preview-result": {"taskId"},
    "release-result": {"exportId"},
}


def _require(condition, code):
    if not condition:
        raise HandoffError(code)


@dataclass(frozen=True)
class _Reference:
    owner: Owner
    kind: str
    expires: float
    payload: object


@dataclass(frozen=True)
class _GoalPreview:
    raw: bytes
    preview: Preview


@dataclass(frozen=True)
class _ResultPreview:
    task_id: str
    result: dict


class ProjectHandoffHost:
    """Scope and replay checks for the standalone Project Handoff dialog."""
    def __init__(self, exchange, journal, lock, *, resolve_owner, timer=None, new_reference=None):
        self.exchange = exchange
        self.journal = journal
        self.lock = lock
        self.resolve_owner = resolve_owner
        self.timer = timer or monotonic
        self.new_reference = new_reference or (lambda: token_hex(16))
        self.references = {}

    def invalidate_actor(self, actor):
        """Called by the host when the current actor loses scope or signs out."""
        with self.lock:
            self.references = {key:ref for key, ref in self.references.items() if ref.owner.actor != actor}

    def _purge(self, owner, now):
        self.references = {
            key:ref for key, ref in self.references.items()
            if ref.expires > now and (ref.owner.actor != owner.actor or ref.owner == owner)
        }

    def _issue(self, owner, kind, payload):
        now = self.timer()
        self._purge(owner, now)
        self.references = {
            key:ref for key, ref in self.references.items() if (ref.owner, ref.kind) != (owner, kind)
        }
        _require(len(self.references) < MAX_REFERENCES, "quota_reached")
        key = self.new_reference()
        _require(type(key) is str and _REFERENCE.fullmatch(key) and key not in self.references, "unavailable")
        self.references[key] = _Reference(owner, kind, now + REFERENCE_SECONDS, payload)
        return key

    def _consume(self, owner, kind, key, stale_error):
        _require(type(key) is str and _REFERENCE.fullmatch(key), "invalid_document")
        self._purge(owner, self.timer())
        ref = self.references.get(key)
        _require(ref is not None and ref.owner == owner and ref.kind == kind, stale_error)
        del self.references[key]
        return ref.payload

    def _preview_goal(self, owner, raw):
        preview = self.exchange.preview(owner, raw)
        token = self._issue(owner, "goal", _GoalPreview(raw, preview))
        return dict(previewId=token, alreadyImported=preview.already_imported, document=preview.goal.document())

    def _import_goal(self, owner, data):
        pending = self._consume(owner, "goal", data["previewId"], "stale_preview")
        record = self.exchange.import_goal(owner, pending.raw, pending.preview, confirmed=True)
        return dict(taskId=record.goal.task_id, replayed=record.replayed)

    def _create_draft(self, owner, data):
        """Explicit action after import. Persist only a bounded, unqueued draft."""
        task_id = data["taskId"]
        accepted, linked = self.exchange.accepted_goal(owner, task_id)
        _require(type(data["repoAlias"]) is str and data["repoAlias"] == accepted.repo_alias, "invalid_alias")
        journal_owner = JournalOwner(owner.actor, owner.workspace, owner.selection_version)
        if linked is not None:
            self.journal.owner_receipt(journal_owner, linked)
            return dict(taskId=task_id, goalId=linked, replayed=True)
        # A lost response between draft creation and linking reuses the same
        # independent journal request. The owner must explicitly retry.
        request = sha256(b"relay/project-handoff/draft/v1\x00" + task_id.encode("ascii")).hexdigest()[:32]
        created = self.journal.create_goal(journal_owner, request, accepted.goal,
                                           criteria=accepted.acceptance_criteria)
        self.exchange.link_goal(owner, task_id, created["goalId"], confirmed=True)
        return dict(taskId=task_id, goalId=created["goalId"], replayed=False)

    def _preview_result(self, owner, data):
        task_id = data["taskId"]
        result = self.exchange.preview_result(owner, task_id)
        # Cache an independent private copy. Callers may mutate DTOs in place.
        reference = self._issue(owner, "result", _ResultPreview(task_id, deepcopy(result)))
        return dict(exportId=reference, result=result)

    def _release_result(self, owner, data):
        pending = self._consume(owner, "result", data["exportId"], "stale_result")
        fresh = self.exchange.preview_result(owner, pending.task_id)
        _require(fresh == pending.result, "stale_result")
        raw = self.exchange.export_result(owner, pending.task_id, confirmed=True)
        released = parse_result(raw)
        _require(released == pending.result, "stale_result")
        return released

    def linked_draft(self, session, task_id, prompt):
        """Resolve an imported goal for the separate, explicitly scoped coding submission."""
        with self.lock:
            owner = self.resolve_owner("desktop", session)
            _require(type(owner) is Owner, "unavailable")
            accepted, goal_id = self.exchange.accepted_goal(owner, task_id)
            _require(goal_id is not None and prompt == accepted.goal, "journal_conflict")
            return goal_id

    def dispatch(self, scope, session, operation, *, raw=None, data=None):
        """Route an already-authenticated synthetic or future local PC request."""
        with self.lock:
            owner = self.resolve_owner(scope, session)
            if owner is None and scope == "desktop" and isinstance(session, dict):
                if type(session.get("id")) is str:
                    self.invalidate_actor(session["id"])
            _require(type(owner) is Owner, "unavailable")
            if operation == "preview-goal":
                _require(data is None, "invalid_document")
                return self._preview_goal(owner, raw)
            _require(type(operation) is str and operation in _INPUTS and raw is None
                     and type(data) is dict and data.keys() == _INPUTS[operation], "invalid_document")
            handler = {
                "import-goal":self._import_goal, "create-draft":self._create_draft,
                "preview-result":self._preview_result, "release-result":self._release_result,
            }[operation]
            return handler(owner, data)


def relay_host(core, journal, *, clock=None, timer=None, new_reference=None):
    """Reuse Relay's current Personal selection and live desktop-session checks."""
    import project_spaces

    def authorized(owner):
        if (sys.platform != "win32" or core.offline or core.stopping.is_set()
                or owner.workspace != "owner" or not core.desktop_session(owner.actor)):
            return False
        try:
            project_spaces.require_current(core, {"id":owner.actor}, owner.workspace, owner.selection_version)
        except ValueError:
            return False
        return True

    def resolve(scope, session):
        if scope != "desktop" or type(session) is not dict:
            return None
        actor, version = session.get("id"), session.get("_version", 0)
        workspace = session.get("_space", "owner")
        if type(actor) is not str or not actor or type(version) is not int or version < 0:
            return None
        owner = Owner(actor, workspace, version)
        return owner if authorized(owner) else None

    def read_journal(owner, goal_id):
        journal_owner = JournalOwner(owner.actor, owner.workspace, owner.selection_version)
        return journal.owner_receipt(journal_owner, goal_id)

    exchange = LocalHandoff(core.db, core.lock, authorize=authorized, read_journal=read_journal, clock=clock)
    return ProjectHandoffHost(exchange, journal, core.lock, resolve_owner=resolve,
                              timer=timer, new_reference=new_reference)
