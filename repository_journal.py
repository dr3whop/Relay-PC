"""Owner-scoped journal adapter for the existing single-file repository task."""
from contextlib import ExitStack, contextmanager
from hashlib import sha256
import json
from pathlib import PurePath
from secrets import token_hex

from code_repair_journal import Candidate, Effect, FileInput, Journal, Owner, Scope, Trial
from desk import check
import git_connection
from model import Stopped
import project_spaces
import repository_coding
import workspace_files


def _check_owner(core, owner):
    if core.offline or core.stopping.is_set() or not core.desktop_session(owner.actor):
        return False
    try:
        project_spaces.require_current(core, {"id": owner.actor}, "owner", owner.selection_version)
    except ValueError:
        return False
    return True


def journal(core):
    return Journal(core.db, core.lock, authorize=lambda owner: _check_owner(core, owner),
                   project_verified=lambda goal, operation: _project_verified(core, goal, operation))


def _project_verified(core, goal, operation):
    """Set the generic completion in the journal's transaction."""
    linked = core.one("SELECT job_id FROM repair_scopes WHERE goal_id=?", goal)
    check(linked.get("job_id"), "Repair task unavailable.")
    job = core.job(linked["job_id"])
    meta = job["context"]
    restore = meta.get("codeRestore", {})
    check(meta.get("repairGoal") == goal and restore.get("operationId") == operation,
          "The save remains unconfirmed.")
    verified = dict(restore, status="verified", phase="readback_verified")
    core.update(job["id"], state="done", plan=None, error="",
                answer="Working file save verified. Open the repair journal.",
                context=json.dumps(dict(meta, codeRestore=verified)))


def owner_for(session):
    return Owner(session["id"], "owner", session.get("_version", 0))


def can_view(core, session, actor, project):
    """Match the receipt route's live owner and current Personal selection."""
    return bool(session and actor == session.get("id") and project == "owner"
                and _check_owner(core, owner_for(session)))


def scope_for(spec, topic, stamp=None):
    stamp = stamp or spec["stamp"]
    hashes = stamp["hashes"]
    def file(path):
        return FileInput(path, hashes[path] or None)
    return Scope(
        root_fingerprint=":".join(str(value) for value in stamp["directory"]),
        branch=spec["branch"], head=spec["commit"], topic_id=topic,
        target=file(spec["path"]), symbol=spec["symbol"],
        test=file(spec["test"]) if spec["test"] else None,
        support=tuple(file(path) for path in spec["support"]),
        initializers_sha256=sha256(json.dumps(stamp["initializers"], sort_keys=True).encode()).hexdigest(),
    )


def register(core, session, job_id, topic, prompt, spec, *, handoff_task=None):
    """Inside the existing Relay submission transaction. Grant was checked by prepare."""
    draft = None if handoff_task is None else core.project_handoff.linked_draft(session, handoff_task, prompt)
    return core.code_repairs.register_queued_child(owner_for(session), job_id, prompt, scope_for(spec, topic),
                                                  draft_id=draft)


def _job_owner(job):
    return Owner(job["actor"], "owner", job["context"]["repository"]["version"])


class RunEvents:
    def __init__(self, core, job):
        self.core = core
        self.journal = core.code_repairs
        self.owner = _job_owner(job)
        self.goal = job["context"]["repairGoal"]
        self.job_id = job["id"]
        receipt = self.journal.owner_receipt(self.owner, self.goal)
        self.revision = receipt["revision"] + 1
        self.goal_text = receipt["goalText"]
        if receipt["criteria"]:
            self.goal_text += "\n\nAccepted criteria:\n" + "\n".join("- " + item for item in receipt["criteria"])
        self.lease = self.journal.begin_run(self.owner, self.goal, receipt["revision"], self.job_id)

    def phase(self, phase):
        """Label only the active job. Restarts continue to use durable journal events."""
        with self.core.lock:
            if self.core.running == self.job_id and self.core.live is not None:
                self.core.live.repository_phase = phase

    def claim(self, slot):
        with self.core.lock:
            receipt = self.journal.claim_attempt(self.owner, self.lease, self.revision, slot)
            self.revision = receipt["revision"]
            self.phase("drafting" if slot else None)

    def finish(self, slot, status, source=None, result=None):
        trial = Trial(
            status, sha256(source.encode("utf-8")).hexdigest() if source is not None else None,
            result["count"] if result is not None else None,
            result["output"][-1600:] if result is not None else "",
        )
        receipt = self.journal.finish_attempt(self.owner, self.lease, self.revision, slot, trial)
        self.revision = receipt["revision"]

    def review(self, slot, raw, diff):
        self.journal.open_review(self.owner, self.lease, self.revision, Candidate(slot, raw, diff))

def cancel(core, session, job, *, decline=False):
    owner = owner_for(session)
    goal = job["context"]["repairGoal"]
    receipt = core.code_repairs.owner_receipt(owner, goal)
    operation = core.code_repairs.decline if decline else core.code_repairs.stop
    operation(owner, goal, receipt["revision"], token_hex(16))


def _linked_job(core, owner, goal):
    receipt = core.code_repairs.owner_receipt(owner, goal)
    scope = receipt.get("scope") or {}
    check(scope.get("jobId"), "Repair task unavailable.")
    job = core.job(scope["jobId"])
    check(job["context"].get("repairGoal") == goal and job["topic"] == scope["topicId"]
          and job["origin"] == "desktop" and job["mode"] == "code" and job["project"] == "owner"
          and job["actor"] == owner.actor and core.pc_only(job["topic"]), "Repair task unavailable.")
    return receipt, job


def _rebind(core, owner, job, root_id):
    """Build fresh, in-memory grant bindings for an existing coding job."""
    meta = job["context"]
    actor = {"id": owner.actor}
    grant, root = git_connection._grant(core, actor, dict(root=root_id, topic=job["topic"]))
    check(root["write"] is True, "Reconnect a writable repository in Personal.")
    spec = dict(meta["repository"], root=root_id, version=owner.selection_version)
    return dict(job, context=dict(meta, revision=grant.revision, repository=spec))


def _snapshot(core, job, *, target_may_have_changed=False):
    root = repository_coding._authorize(core, job)
    spec = job["context"]["repository"]
    inspected = {key:value for key,value in spec.items() if key != "stamp"} if target_may_have_changed else spec
    stamp, _ = repository_coding._snapshot(root, inspected)
    return root, scope_for(spec, job["topic"], stamp)


def _receipt(core, owner, data):
    receipt = core.code_repairs.owner_receipt(owner, data["goalId"],
                                              after_sequence=data["afterSequence"], limit=data["limit"])
    if (receipt["state"] == "running" and core.live is not None and core.running is not None
            and receipt.get("scope", {}).get("jobId") == core.running):
        phase = getattr(core.live, "repository_phase", None)
        if phase in ("drafting", "checking_original", "checking_candidate"):
            receipt["activePhase"] = phase
    return receipt


def _reconnect(core, owner, data):
    goal = data["goalId"]
    receipt, prior = _linked_job(core, owner, goal)
    check(receipt["state"] == "review" or receipt.get("reconnectFrom") == "review",
          "This task has no saved review. Stop it before creating a new repair.")
    job = _rebind(core, owner, prior, data["rootId"])
    _, scope = _snapshot(core, job, target_may_have_changed=True)
    def project_review():
        core.update(job["id"], state="review", error="", plan=None, context=json.dumps(job["context"]))

    result = core.code_repairs.confirm_reconnect(
        owner, goal, data["revision"], data["requestId"], scope, project_review=project_review,
    )
    current = core.code_repairs.owner_receipt(owner, goal)
    if current["revision"] != result["revision"]:
        return dict(goalId=goal, state=current["state"], revision=current["revision"])
    return result


def _set_restore(core, job, restore):
    core.update(job["id"], state="applying", plan=None, context=json.dumps(dict(job["context"], codeRestore=restore)))


def _apply(core, owner, data):
    goal = data["goalId"]
    _, job = _linked_job(core, owner, goal)
    _, scope = _snapshot(core, job, target_may_have_changed=True)
    approval = core.code_repairs.record_approval(
        owner, goal, data["revision"], data["requestId"], data["candidateId"], data["publishSha256"],
        diff_sha256=data["diffSha256"], verified_scope=scope, for_save=True,
    )
    ack = approval.acknowledgement
    if approval.permit is None:
        if ack["state"] == "stale" and job["state"] == "review":
            core.update(job["id"], state="failed", plan=None, error="Repository inputs changed.")
        return ack
    operation = ack["operationId"]
    claim = None
    try:
        _, scope = _snapshot(core, job)
        claim = core.code_repairs.claim_save(owner, goal, ack["revision"], operation,
                                            verified_scope=scope, permit=approval.permit)
        spec = job["context"]["repository"]
        receipt = core.code_repairs.owner_receipt(owner, goal)
        restore = dict(operationId=operation, phase="intent", branch=spec["branch"], commit=spec["commit"],
                       path=spec["path"], beforeSha256=scope.target.sha256, publishSha256=claim.publish_sha256,
                       backup="", created=scope.target.sha256 is None, status="applying")
        _set_restore(core, job, restore)
        job = core.job(job["id"])
        plan = dict(kind="repository", path=spec["path"], test=spec["test"], diff=receipt["candidate"]["diff"])
        observed_ms = repository_coding._save(core, job, plan, job["answer"], journal_claim=claim)
    except Exception as exc:
        latest = core.job(job["id"])
        facts = latest["context"].get("codeRestore", {})
        # A failed claim cannot return bytes. Once armed, a failed save is
        # uncertain even if the caller did not observe a replacement.
        armed = facts.get("operationId") == operation and facts.get("phase") in ("replace_armed", "readback_verified")
        if armed:
            effect = Effect("uncertain")
        else:
            effect = Effect("confirmed_no_write", reason="stopped" if isinstance(exc, Stopped) else "failed")
        core.code_repairs.record_effect(operation, effect, claim=claim)
        if latest["state"] != "cancelled":
            core.update(job["id"], state="failed", plan=None,
                        error="Could not verify the journal save. Reopen the journal.")
        raise
    return core.code_repairs.record_effect(
        operation, Effect("verified", "initial_readback", claim.publish_sha256, observed_ms),
        claim=claim,
    )


@contextmanager
def _recovery_evidence(core, root, head, tag, backup, original):
    """Read exact recovery evidence while denying Windows writes and renames."""
    with ExitStack() as handles:
        identity = None
        if original is not None:
            try:
                folder = handles.enter_context(workspace_files._folder(core.desk.root / "Backups"))
                path = folder / backup
                handles.enter_context(git_connection._pin(path, protect_contents=True))
                info = path.lstat()
                raw = workspace_files.read(str(folder), backup)
            except (ValueError, OSError):
                raise ValueError("The backup remains unconfirmed.") from None
            check(sha256(raw).hexdigest() == original, "The backup remains unconfirmed.")
            identity = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        try:
            refs = handles.enter_context(workspace_files._folder(root, (".git", "refs", "tags"), allow_drive=False))
            path = refs / tag
            handles.enter_context(git_connection._pin(path, protect_contents=True))
            checkpoint = git_connection._read(path)
        except (ValueError, OSError):
            raise ValueError("The checkpoint remains unconfirmed.") from None
        check(checkpoint == head, "The checkpoint remains unconfirmed.")
        yield identity


def _verified_recovery(core, owner, data):
    goal = data["goalId"]
    receipt, stored = _linked_job(core, owner, goal)
    check(receipt["state"] == "reconcile_required", "This save does not need reconciliation.")
    job = _rebind(core, owner, stored, data["rootId"])
    root, observed = _snapshot(core, job, target_may_have_changed=True)
    restore = job["context"].get("codeRestore", {})
    publication = receipt["localPublication"]
    original = receipt["scope"]["manifest"]["target"]["sha256"]
    check(restore.get("operationId") == publication["operation_id"]
          and restore.get("phase") in ("replace_armed", "readback_verified")
          and restore.get("branch") == observed.branch and restore.get("commit") == observed.head
          and restore.get("path") == observed.target.path and restore.get("beforeSha256") == original
          and restore.get("publishSha256") == observed.target.sha256, "The save remains unconfirmed.")
    tag, backup = restore.get("tag"), restore.get("backup")
    check(type(tag) is str and tag.startswith("relay-checkpoint-") and PurePath(tag).name == tag
          and "/" not in tag and "\\" not in tag and ":" not in tag, "The checkpoint remains unconfirmed.")
    if original is None:
        check(restore.get("created") is True and backup == "", "The original-file evidence changed.")
    else:
        check(restore.get("created") is False and type(backup) is str and backup.endswith(".bak")
              and PurePath(backup).name == backup and "/" not in backup and "\\" not in backup
              and ":" not in backup, "The backup remains unconfirmed.")
    with _recovery_evidence(core, root, observed.head, tag, backup, original) as original_backup:
        pass
    latest_root, latest = _snapshot(core, job, target_may_have_changed=True)
    changed = "The recovery inputs changed. The save remains unconfirmed."
    check(latest_root == root and latest == observed, changed)
    with _recovery_evidence(core, root, latest.head, tag, backup, original) as final_backup:
        check(final_backup == original_backup, "The backup identity changed. The save remains unconfirmed.")
        # Check scope again while the backup and checkpoint are pinned through commit.
        final_root, final = _snapshot(core, job, target_may_have_changed=True)
        observed_ms = core.code_repairs.clock()
        check(final_root == root and final == latest, changed)
        ticket = core.code_repairs.begin_reconcile(owner, goal, data["revision"], final)
        return core.code_repairs.record_effect(
            publication["operation_id"],
            Effect("verified", "recovered_readback", final.target.sha256, observed_ms),
            ticket=ticket,
        )


_FIELDS = {
    "receipt": {"op", "goalId", "afterSequence", "limit"},
    "reconnect": {"op", "goalId", "rootId", "revision", "requestId"},
    "approve": {"op", "goalId", "revision", "requestId", "candidateId", "publishSha256", "diffSha256"},
    "reconcile": {"op", "goalId", "rootId", "revision"},
}
_HANDLERS = {"receipt":_receipt, "reconnect":_reconnect, "approve":_apply, "reconcile":_verified_recovery}


def dispatch(core, session, data):
    op = data.get("op") if isinstance(data, dict) else None
    check(type(op) is str and op in _FIELDS and data.keys() == _FIELDS[op], "Invalid journal request.")
    with core.lock:
        return _HANDLERS[op](core, owner_for(session), data)
