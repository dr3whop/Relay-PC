"""One PC-wide source improvement at a time, with isolated patch checks."""
import json
from pathlib import Path
import re
import secrets
import threading
import time

import approved_code
from code_worker import preview_patch, proposed_tools
from desk import check
import learning
import project_spaces
import source_proposal
import source_update as update


_STALE = "This review changed. Refresh Improve Relay and check the current diff."
_BUSY = "Finish current jobs, pending reviews and Talk before updating Relay."
_INTERVAL = 60


def review(files, summary, replacements):
    available = update.sources(files)
    check(type(summary) is str and 0 < len(summary.strip()) <= 3000 and
          type(replacements) is dict and 1 <= len(replacements) <= 3 and
          replacements.keys() <= available.keys(), _STALE)
    changes = {}
    for name, text in sorted(replacements.items()):
        before = available[name]
        check(type(text) is str and text.strip() and before != text and
              len(text.encode()) <= 1024*1024 and "\0" not in text, _STALE)
        # A browser normalizes line endings. Reject edits that hide a byte change.
        for value in (before, text):
            check("\r" not in value.replace("\r\n","") and
                  not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\u202a-\u202e\u2066-\u2069]",value),
                  _STALE)
        check(("\r\n" in before)==("\r\n" in text) and
              not ("\r\n" in text and "\n" in text.replace("\r\n","")), _STALE)
        changes[name] = text.encode()
    patch = preview_patch(files, changes, context=4)["diff"]
    check(patch and len(patch.encode()) <= 65536, _STALE)
    return changes, patch


def _code_stamp(files):
    # Updating release notes between sessions does not replace running code.
    return update.stamp({k:v for k,v in files.items() if Path(k).suffix.lower()!=".md"})


def describe(files, changes, text):
    """Attach file counts from the approved diff algorithm, never from model output."""
    check(type(text) is dict and text.keys()=={"action","change","purpose"} and
          all(type(v) is str and v.strip() and len(v)<=400 for v in text.values()) and
          len({v.strip().casefold() for v in text.values()})==3, _STALE)
    preview = preview_patch(files, changes)
    del preview["diff"]
    return dict(text, **preview)


def _foreground(core):
    return (core.stopping.is_set() or core.running or core.live is not None or core.talk_session or
            core.one("""SELECT 1 FROM jobs WHERE state IN ('running','applying','review')
                        OR (state='queued' AND due<=?) LIMIT 1""", time.time()))


def _quiet(core):
    gpu = core.gpu.status()
    return not gpu["busy"] and not gpu["waiting"] and not gpu["paused"] and not _foreground(core)


class Controller:
    def __init__(self, core, root, shutdown):
        self.core, self.root, self.shutdown = core, root, shutdown
        self.profile = core.desk.root
        parent = self.profile.parent
        self.base = update.path_in(parent, "RelayDevelopment/SourceUpdates/"+update.digest(str(root).encode())[:16])
        self.base.mkdir(parents=True, exist_ok=True)
        self.pending = self.base/"pending.json"
        self.state, self.key, self.message = "", "", ""
        self.task = self.proposal = self.handoff = self.owner = None
        self.next_check = 0
        self.overnight_run = None
        self.routing_review = None
        # A release or checkout switch invalidates a review from the previous process.
        self.boot = _code_stamp(update.tracked(root))

    def observe(self, session, version):
        with self.core.lock:
            self.owner = dict(id=session["id"], _version=version)

    def _current(self, actor):
        check(not self.core.offline and not self.core.stopping.is_set(), _STALE)
        project_spaces.require_current(self.core, actor, "owner", actor.get("_version",0))

    def _automatic(self):
        return self.core.pref("sourceSuggestions")=="1"

    def _auto_apply(self):
        return self.core.pref("sourceAutoApply") == "1"

    def _idle_locked(self):
        return not self.task and not self.handoff and not self.pending.exists() and _quiet(self.core)

    def _snapshot(self):
        files = update.tracked(self.root)
        check(_code_stamp(files)==self.boot, "The source changed. Restart Relay before requesting a new review.")
        return files

    def _view(self, session):
        saved = update.status(self.base)
        active = saved["active"]
        state = self.state or saved["state"]
        message = self.message if self.state else saved["message"]
        summary = diff = ""
        explanation = checkpoint = None
        if self.proposal:
            summary, diff = self.proposal["summary"], self.proposal["diff"]
            explanation = self.proposal["explanation"]
        elif active and not self.task:
            plan = update.read(update.revision(self.base,active)/"plan.json")
            summary = "Installed change · "+plan["summary"][:2950]
            diff = plan["diff"]
            explanation = plan.get("explanation")
            if plan.get("gitCheckpoint"):
                checkpoint = dict(tag=plan["gitCheckpoint"], commit=plan.get("gitCheckpointCommit"))
        if self.pending.exists():
            state, message = "restarting", "Checking the new server. Reload Relay after restart."
        binding = [self.core.desktop_epoch, session["id"], session.get("_version",0), self.boot,
                   state, self.key, active, summary, diff, explanation, checkpoint]
        token = update.digest(json.dumps(binding).encode())
        return dict(id=token,state=state,message=message,summary=summary,diff=diff,explanation=explanation,
                    gitCheckpoint=checkpoint,automatic=self._automatic(),autoApply=self._auto_apply(),canRollback=bool(active),
                    shadow=self.core.shadow_eval.view() if getattr(self.core, "shadow_eval", None) else None)

    def _begin(self, actor, goal, automatic=False):
        check(self._idle_locked() and not self.proposal, _BUSY)
        check(type(goal) is str and len(goal)<=1000 and "\0" not in goal, "Use a focus of up to 1,000 characters.")
        model = self.core.pref("model")
        check(model, "Choose a local chat model first.")
        candidates = learning.improvement_candidates(self.core)
        candidate = candidates[0] if candidates else None
        if automatic and not candidate:
            return
        self._launch("generating","Preparing a patch with the local model.",self._generate,
                     actor, model, goal.strip(), candidate, automatic, self._auto_apply())

    def queue_routing_review(self, actor, goal, *, model=None):
        """Accept a bounded review request from the active Personal chat."""
        with self.core.lock:
            self._current(actor)
            check(not self.task and not self.proposal and not self.handoff and
                  not self.pending.exists() and not self.routing_review, _BUSY)
            check(self.core.pref("model"), "Choose a local chat model first.")
            self.routing_review = (actor, goal, time.monotonic() + 300, model)
            self.next_check = 0
            self.core.wake.set()

    def queue_shadow_review(self, actor, report):
        drift = ["{} expected {} got {}".format(case["id"], ",".join(case["expected"]) or "chat",
                                                 ",".join(case["actual"]) or "chat")
                 for case in report["cases"] if case["outcome"] == "different"]
        check(drift and report["model"] == self.core.studio.primary_model, "Replay the active model before reviewing.")
        goal = ("Inspect capability_registry.py and checked_planning.py using these synthetic routing differences. "
                "Clarify the semantic contract or the routing instructions if justified. Keep dispatch and fixtures intact. "
                + "; ".join(drift))[:1000]
        self.queue_routing_review(actor, goal, model=report["model"])

    def overnight(self, actor, model, run, finished):
        """Start one review-only proposal while the scheduler holds the core lock."""
        if self.proposal or not self._idle_locked():
            return "busy"
        candidates = learning.improvement_candidates(self.core)
        if not candidates:
            return "no_issues"
        self._current(actor)

        def generate():
            try:
                self._generate(actor, model, "Address recurring Relay friction.", candidates[0],
                               automatic=True, auto_apply=False, overnight=True)
            finally:
                with self.core.lock:
                    outcome = ("review" if self.proposal else "cancelled" if self._cancelled() else "failed")
                    self.overnight_run = None
                    finished(outcome)

        self.overnight_run = run
        self._launch("generating", "Preparing an overnight patch for review.", generate)
        return "running"

    def cancel_overnight(self, schedule):
        if self.overnight_run and self.overnight_run[0] == schedule:
            self.stop.set()

    def _launch(self, state, message, target, *args):
        self.key, self.state, self.message = secrets.token_hex(24), state, message
        self.stop = threading.Event()
        self.task = threading.Thread(target=self._run, args=(target,args), daemon=True)
        self.task.start()

    def _cancelled(self):
        return self.stop.is_set() or bool(_foreground(self.core))

    def _run(self, target, args):
        try:
            target(*args)
        except Exception:
            with self.core.lock:
                self.proposal = None
                self.message = ("Improvement paused for foreground work or cancellation." if self._cancelled() else
                    "The local model, isolated checker, or source snapshot was unavailable. Check the setup and try again.")
                self.state = "failed"
        finally:
            with self.core.lock:
                self.task = None

    def _generate(self, actor, model, goal, candidate, automatic, auto_apply, *, overnight=False):
        with self.core.gpu.reserve("improve-"+self.key, "source review", idle=True,
                                   cancelled=self._cancelled, blocking=False) as lease:
            files = self._snapshot()
            names = [candidate["target"]] if candidate else [
                name for name in approved_code.PATCH_TESTS if name in goal
            ][:3]
            if not names:
                names = ["orchestrator.py", "desktop_navigation.py", "code_worker.py"]
            available = update.sources({name: files[name] for name in names})
            metrics = json.dumps(candidate or {})
            repair = ""
            for attempt in range(1, 4):
                with self.core.lock:
                    self._current(actor)
                    check(not lease.cancelled() and
                          (not automatic or learning.improvement_enabled(self.core)), _STALE)
                    self.state, self.message = "generating", f"Drafting patch {attempt} of 3."
                try:
                    summary, replacements = source_proposal.propose(
                        self.core.studio, model, available, goal, metrics, lease.cancelled,
                        **({"repair": repair} if repair else {}))
                    changes, diff = review(files, summary, replacements)
                    check(changes.keys() <= available.keys(), _STALE)
                    tools = proposed_tools(files, changes)
                except (SyntaxError, ValueError) as exc:
                    repair = str(exc)
                    continue
                if tools and overnight:
                    repair = "Use the existing dependencies. The scheduled checker cannot provision packages."
                    continue
                if tools:
                    report = "Approval will provision " + ", ".join(tools) + " in Relay's .venv and run the isolated checks."
                    break
                with self.core.lock:
                    check(not lease.cancelled(), _STALE)
                    self.state, self.message = "testing", f"Checking patch {attempt} of 3 in the local sandbox."
                report, failure = approved_code.verify_patch(files, changes, lease.cancelled)
                if not failure:
                    break
                repair = diff[:2800] + "\n" + failure
            else:
                with self.core.lock:
                    self._current(actor)
                    check(not lease.cancelled(), _STALE)
                    if not overnight:
                        learning.handle_candidate(self.core, candidate)
                    self.state, self.message = "failed", "Discarded the improvement after three unsuccessful attempts."
                return

            details = source_proposal.explain(self.core.studio, model, goal, summary, diff, lease.cancelled)
            explanation = describe(files, changes, details)
            with self.core.lock:
                check(not lease.cancelled(), _STALE)

        with self.core.lock:
            self._current(actor)
            check(not self._cancelled() and (not overnight or self.core.pref("model") == model) and
                  (not automatic or learning.improvement_enabled(self.core)), _STALE)
            proposal = dict(summary=summary, diff=diff, changes=changes, snapshot=update.stamp(files), tools=tools,
                            explanation=explanation, report=report, candidate=candidate)
            if not tools and auto_apply and self._auto_apply():
                check(_quiet(self.core), _BUSY)
            else:
                self.proposal = proposal
                self.state, self.message = "proposed", report + f" Risk: {explanation['risk']}." + (
                    " Review the diff and tools before approving." if tools else " Review the verified patch before installing.")
                return
        self._install(actor, proposal)

    def _install(self, actor, proposal):
        files = self._snapshot()
        check(update.stamp(files) == proposal["snapshot"], _STALE)
        changes = proposal["changes"]
        check(review(files, proposal["summary"], {n:b.decode() for n,b in changes.items()})[1]
              == proposal["diff"], _STALE)
        report = proposal["report"]
        if proposal["tools"]:
            with self.core.lock:
                self._current(actor)
                check(not self._cancelled() and _quiet(self.core), _BUSY)
                self.message = "Provisioning the approved tools and running isolated checks."
            report, failure = approved_code.verify_patch(files, changes, self._cancelled, approved_tools=proposal["tools"])
            if failure:
                with self.core.lock:
                    self.proposal = None
                    self.state, self.message = "failed", "The patch failed its isolated checks. Source was not installed."
                return
        slot = update.freeze(self.root, self.profile, self.base, files, changes, report,
                             proposal["summary"], proposal["diff"], proposal["explanation"],
                             checkpoint=True)
        with self.core.lock:
            self._current(actor)
            check(not self._cancelled() and _quiet(self.core), _BUSY)
            learning.handle_candidate(self.core, proposal["candidate"])
            self._restart(slot, False)

    def _restart(self, slot, undo):
        self.state, self.message = "restarting","Saving a stopped backup and restarting Relay."
        self.handoff = (slot,undo)
        self.shutdown()

    def idle(self):
        with self.core.lock:
            if self.routing_review:
                actor, goal, deadline, expected_model = self.routing_review
                if time.monotonic() >= deadline or (expected_model and self.core.studio.primary_model != expected_model):
                    self.routing_review = None
                elif self._idle_locked() and not self.proposal:
                    self.routing_review = None
                    try:
                        self._current(actor)
                        model = self.core.pref("model")
                        check(model, "Choose a local chat model first.")
                        self._launch("generating", "Preparing a routing patch for manual review.",
                                     self._generate, actor, model, goal, None, False, False)
                    except ValueError:
                        pass
                return
            # Only opt-in idle maintenance consumes GPU time in the background.
            if time.monotonic() < self.next_check:
                return
            self.next_check = time.monotonic()+_INTERVAL
            try:
                if (not self.owner or self.proposal or not (self._automatic() or self._auto_apply()) or
                        not self._idle_locked() or not learning.improvement_enabled(self.core)):
                    return
                self._current(self.owner)
                self._begin(self.owner,"",True)
            except Exception:
                # An expired session or unavailable model must not stop the queue.
                return

    def dispatch(self, session, data):
        with self.core.lock:
            self._current(session)
            op = data.get("op")
            shadow = {"shadow_run":{"op"}, "shadow_auto":{"op","enabled"}, "shadow_cancel":{"op"}, "shadow_propose":{"op"}}
            if op in shadow:
                check(data.keys()==shadow[op] and not self.pending.exists() and not self.handoff, _STALE)
                self.core.shadow_eval.dispatch(session, data)
                return self._view(session)
            valid = {"status":{"op"},"propose":{"op","goal"},"automatic":{"op","enabled"},
                     "auto_apply":{"op","enabled"}}
            check(op in (*valid,"approve","rollback","dismiss","cancel") and
                  data.keys()==valid.get(op,{"op","id"}),_STALE)
            current = self._view(session)
            if op=="status":
                return current
            check(not self.pending.exists() and not self.handoff,_BUSY)
            actor = dict(id=session["id"],_version=session.get("_version",0))
            if op in ("automatic","auto_apply"):
                check(type(data["enabled"]) is bool and not self.task,_STALE)
                pref = "sourceSuggestions" if op=="automatic" else "sourceAutoApply"
                self.core.persist(pref,"1" if data["enabled"] else "0")
                self.owner = actor
                self.next_check = 0
                self.core.wake.set()
            elif op=="propose":
                self._begin(actor,data["goal"])
            else:
                check(current["id"]==data["id"],_STALE)
                if op=="cancel":
                    check(self.task and self.state in ("generating","testing"),_STALE)
                    self.stop.set()
                    self.message = "Cancelling. Relay will leave the current version in place."
                elif op=="rollback":
                    check(not self.proposal and self._idle_locked(),_BUSY)
                    slot = update.revision(self.base,update.status(self.base)["active"])
                    check(update.read(slot/"plan.json")["after"]==update.stamp(self._snapshot()),_STALE)
                    self._restart(slot,True)
                else:
                    check(self.state=="proposed" and self.proposal and not self.task,_STALE)
                    if op=="dismiss":
                        learning.handle_candidate(self.core, self.proposal["candidate"])
                        self.proposal = None
                        self.state, self.message = "", ""
                    else:
                        check(self._idle_locked(),_BUSY)
                        self._launch("testing","Preparing a Git checkpoint and stopped backup.",
                                     self._install,actor,self.proposal)
            return self._view(session)
