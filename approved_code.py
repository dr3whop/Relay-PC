"""Install a single reviewed answer function without replacing the running app.

The only activation point is the committed SQLite row. An unreferenced module
cannot run, even if a write, test or commit was interrupted. The unchanged
Relay implementation is always the previous version for each independent hook.
"""
from hashlib import sha256
import json
import os
import re
import secrets
import time

from desk import check
import patch_sources
import project_spaces
import workspace_files


_STALE = "This code review changed. Refresh Memory and review the current suggestion."
_DAMAGED = "The installed code or its checks changed. Relay restored its original behavior."
_EXPIRED = "The supporting chats are unavailable or expired. Relay restored its original behavior."
_DEFAULT = "Relay restored its original behavior for future requests."


# The model can edit only these Python modules. Test files remain fixed.
PATCH_TESTS = {
    "capability_registry.py": "test_capability_registry",
    "checked_planning.py": "test_checked_planning",
    "orchestrator.py": "test_orchestrator",
    "desktop_navigation.py": "test_live_desktop",
    "live_desktop.py": "test_live_desktop",
    "relay.py": "test_orchestrator",
    "code_worker.py": "test_code_worker",
}


def verify_patch(files, changes, cancelled, *, approved_tools=()):
    from code_worker import check_patch, install_proposed_tools, proposed_tools

    if not 1 <= len(changes) <= 3 or not changes.keys() <= PATCH_TESTS.keys():
        raise ValueError("Choose one to three source modules with matching local tests.")
    modules = {PATCH_TESTS[name] for name in changes}
    if any("tests/" + module + ".py" not in files for module in modules):
        raise ValueError("The candidate is missing a matching test file.")
    if approved_tools:
        if approved_tools != proposed_tools(files, changes):
            raise ValueError("The approved tool list changed. Review the patch again.")
        install_proposed_tools(approved_tools, cancelled)
    failure = check_patch(files | changes, changes, modules, cancelled=cancelled)
    report = "Syntax and targeted unit tests passed (" + ", ".join(sorted(modules)) + ")."
    return report, failure


def repository_checkpoint(root, commit, *, branch):
    """Tag the reviewed repository base without touching HEAD or the index."""
    from git_connection import _inspect, _read as read_ref

    current = _inspect(root)
    check(current["branch"] and current["branch"] == branch and current["commit"] == commit, _STALE)
    timestamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    tag = "relay-checkpoint-" + timestamp + "-" + secrets.token_hex(4)
    try:
        with workspace_files._folder(root, (".git", "refs", "tags"), allow_drive=False, create=True) as folder:
            ref, lock = folder / tag, folder / (tag + ".lock")
            stream = lock.open("xb")
            try:
                with stream:
                    workspace_files._write(stream, (commit + "\n").encode("ascii"))
                if os.name == "nt":
                    lock.rename(ref)  # Windows rename fails if the destination exists.
                else:
                    os.link(lock, ref)  # Publish atomically without replacing an existing tag.
            finally:
                lock.unlink(missing_ok=True)
            check(read_ref(ref) == commit, _STALE)
    except OSError:
        raise ValueError("Could not save the local Git checkpoint. Check repository access and retry.") from None
    return dict(tag=tag, commit=commit)


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS approved_changes(
        project TEXT NOT NULL REFERENCES project_spaces(id) ON DELETE CASCADE,
        profile TEXT NOT NULL, config INTEGER NOT NULL, mode TEXT NOT NULL, kind TEXT NOT NULL,
        revision TEXT NOT NULL UNIQUE, digest TEXT NOT NULL, state TEXT NOT NULL,
        passed INTEGER NOT NULL, reason TEXT NOT NULL, expires REAL NOT NULL,
        first_job TEXT REFERENCES jobs(id) ON DELETE SET NULL,
        second_job TEXT REFERENCES jobs(id) ON DELETE SET NULL,
        PRIMARY KEY(project, profile, config, mode, kind))""")


def _revert(core, revision, reason):
    core.sql("""UPDATE approved_changes SET state='reverted', reason=?, first_job=NULL,
                second_job=NULL WHERE revision=? AND state='active'""", reason, revision)


def _current(core, project, scope, *, read_only=False):
    rows = core.many("""SELECT * FROM approved_changes WHERE project=? AND profile=? AND config=?""",
                     project, scope["profile"], scope["config"])
    for row in rows:
        if row["state"] != "active":
            continue
        reason = ""
        if not row["first_job"] or not row["second_job"] or row["expires"] <= time.time():
            reason = _EXPIRED
        elif (row["kind"] not in patch_sources.KINDS or
              row["digest"] != sha256(patch_sources.source(row["kind"]).encode()).hexdigest()):
            reason = _DAMAGED
        if reason:
            if not read_only:
                _revert(core, row["revision"], reason)
            row.update(state="reverted", reason=reason)
    return {(r["mode"], r["kind"]):r for r in rows if r["kind"] in patch_sources.KINDS}


def active_checks(core, project, scope):
    """Read current approvals without retiring any rows during a sidebar poll."""
    return {pair for pair,row in _current(core,project,scope,read_only=True).items()
            if row["state"]=="active"}


def _candidates(core, session, project, version, state, progress, method, lifetime):
    """Derive every choice on the PC. Never accept a source, test, filename or command."""
    if not state["memory"] or not state["config"]:
        return
    existing = _current(core, project, state)
    suggestions = {(r["mode"], r["kind"]):r["suggestion"] for r in progress if r["suggestion"]}
    for mode, kind in sorted(existing.keys() | suggestions.keys()):
        row = existing.get((mode, kind), {})
        status = row.get("state", "proposed")
        proposal = suggestions.get((mode, kind))
        evidence = []
        if proposal and status != "active":
            evidence = core.many("""SELECT a.job,a.result,a.created FROM review_attempts a
                JOIN jobs j ON j.id=a.job AND j.project=a.project
                WHERE a.project=? AND a.profile=? AND a.config=? AND a.method=? AND a.kind=?
                AND j.mode=? AND j.state='done' AND a.result!='unknown' AND a.created>?
                ORDER BY a.created DESC,a.rowid DESC LIMIT 5""",
                project, state["profile"], state["config"], method, kind, mode, time.time()-lifetime)
        misses = [a for a in evidence if a["result"] in ("corrected", "unresolved")]
        source = patch_sources.source(kind) if status == "active" or len(misses) >= 2 else ""
        # Bind to exact evidence, even when the aggregate counts stayed the same.
        binding = [core.desktop_epoch, session["id"], project, version, state["memory_revision"],
                   state["epoch"], state["profile"], state["config"], mode, kind, method,
                   row.get("revision"), status, proposal, evidence, source]
        token = sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()
        item = dict(kind=kind, mode=mode, state=status, id=token, source=source,
                    reason=row.get("reason", ""), passed=row.get("passed", 0))
        if source:
            from code_worker import preview_patch

            preview = preview_patch({}, {f"ApprovedCode/{kind}.py": source.encode("utf-8")})
            item["diff"] = preview.pop("diff")
            item["patchSummary"] = preview
        yield item, row, misses[:2]


def summary(*args):
    return [item for item, _, _ in _candidates(*args)]


def _read(folder, revision, kind):
    check(re.fullmatch(r"[a-f0-9]{32}", revision), _DAMAGED)
    path = folder / (revision + ".py")
    raw, _ = workspace_files._read(path, 4096, full=True)
    fn = patch_sources.load(kind, raw.decode("utf-8"))
    passed = patch_sources.verify(kind, fn)
    check(type(passed) is int and 0 < passed <= 100, _DAMAGED)
    return fn, passed, sha256(raw).hexdigest()


def _write_and_test(core, item, revision):
    raw = item["source"].encode("utf-8")
    with workspace_files._folder(core.desk.root, ("ApprovedCode",), create=True) as folder:
        with (folder / (revision + ".py")).open("xb") as out:
            workspace_files._write(out, raw)
        _, passed, digest = _read(folder, revision, item["kind"])
        check(digest == sha256(raw).hexdigest(), _DAMAGED)
        return passed, digest


def decide(core, session, project, version, state, progress, method, lifetime, data):
    """Called inside the learning transaction with the worker lock held."""
    token = data["id"]
    check(type(token) is str and re.fullmatch(r"[a-f0-9]{64}", token), _STALE)
    match = next((entry for entry in _candidates(core, session, project, version, state,
                  progress, method, lifetime) if entry[0]["id"] == token), None)
    check(match, _STALE)
    item, row, misses = match
    check(not core.stopping.is_set() and not core.running and core.live is None and not core.one(
        """SELECT 1 FROM jobs WHERE state IN ('running','applying')
           OR (state='queued' AND due<=?) LIMIT 1""", time.time()),
        "Wait for Relay to finish its current work, then review the code again.")
    if data["op"] == "rollback_code":
        check(item["state"] == "active", _STALE)
        _revert(core, row["revision"], _DEFAULT)
        return
    check(state["enabled"] and item["state"] != "active" and item["source"] and len(misses) == 2, _STALE)
    revision = secrets.token_hex(16)
    try:
        passed, digest = _write_and_test(core, item, revision)
    except Exception:
        status, passed, digest = "failed", 0, ""
        reason = "Installation or testing failed. The original behavior is unchanged."
    else:
        status = "active"
        reason = "The approved function passed its checks and is installed for new matching requests."
    project_spaces.require_current(core, session, project, version)
    expires = min(m["created"] for m in misses) + lifetime
    check(not core.stopping.is_set() and expires > time.time(), _STALE)
    core.sql("""INSERT OR REPLACE INTO approved_changes VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
             project, state["profile"], state["config"], item["mode"], item["kind"], revision,
             digest, status, passed, reason, expires, misses[0]["job"], misses[1]["job"])


def _rollback(core, revision, log, reason=_DAMAGED):
    with core.lock:
        _revert(core, revision, reason)
        log("Approved code rolled back · using original behavior")


def prepare(core, job, scope, log, current):
    """Reopen only the matching committed versions. Never execute a path or unverified bytes."""
    checks = job["_checks"]
    active = _current(core, job["project"], scope)
    changes = {}
    for kind in checks.kinds:
        row = active.get((job["mode"], kind))
        if not row or row["state"] != "active":
            continue
        revision = row["revision"]
        try:
            with workspace_files._folder(core.desk.root, ("ApprovedCode",)) as folder:
                fn, passed, digest = _read(folder, revision, kind)
            check(digest == row["digest"] and passed == row["passed"], _DAMAGED)
            result = fn(checks, None)
            check(type(result) is str and 0 < len(result) <= 2048, _DAMAGED)
            if checks.arithmetic:
                check(result == checks.arithmetic, _DAMAGED)
                log("Used approved calculator code · no model call")
                return result
        except Exception:
            _rollback(core, revision, log)
            continue
        changes[kind] = (revision, fn)
        job.setdefault("_formatInstructions", []).append(result)
    if not changes:
        return None

    def repair(draft, errors):
        # Generation may take minutes. Reset, sign-out or a scope change wins.
        with core.lock:
            if not current():
                return None
            for kind in errors:
                if kind not in changes:
                    continue
                revision, fn = changes[kind]
                if not core.one("""SELECT 1 FROM approved_changes WHERE revision=? AND state='active'
                                    AND first_job IS NOT NULL AND second_job IS NOT NULL AND expires>?""",
                                revision, time.time()):
                    continue
                try:
                    answer = fn(checks, draft)
                    if answer is None:
                        continue
                    check(type(answer) is str and answer and not checks.failed(answer), _DAMAGED)
                    return answer
                except Exception:
                    _rollback(core, revision, log)
        return None

    job["_formatRepair"] = repair
    job["_codeRevisions"] = {k:rev for k, (rev, _) in changes.items()}
    log("Applied approved formatting code")


def check_result(core, job, log, *, failed=False):
    """Retire an unsuccessful change. The original bounded review already ran."""
    for kind, revision in job.get("_codeRevisions", {}).items():
        if failed:
            _rollback(core, revision, log, "A request using this change failed. Relay restored its original behavior.")
        elif job.get("_reviewFirst", {}).get(kind) == "unresolved" and kind not in job.get("_repaired", ()):
            _rollback(core, revision, log, "The final format check failed. Relay restored its original behavior.")
