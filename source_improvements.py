"""One PC-wide source proposal at a time. Model output is data until explicit approval."""
from difflib import unified_diff
import json
from pathlib import Path
import re
import secrets
from tempfile import TemporaryDirectory
import threading
import time

from desk import check
import project_spaces
import source_checks
import source_proposal
import source_update as update


_STALE = "This review changed. Refresh Improve Relay and check the current diff."
_BUSY = "Finish current jobs, pending reviews and Talk before updating Relay."
_NEW_WORK = 10
_INTERVAL = 6*3600


def review(files, summary, replacements):
    available = update.sources(files)
    check(type(summary) is str and 0 < len(summary.strip()) <= 3000 and
          type(replacements) is dict and 1 <= len(replacements) <= 3 and
          replacements.keys() <= available.keys(), _STALE)
    changes, diff = {}, []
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
        for line in unified_diff(before.splitlines(True), text.splitlines(True),
                                 "a/"+name, "b/"+name, n=4):
            diff.append(line if line.endswith("\n") else line+"\n\\ No newline at end of file\n")
    patch = "".join(diff)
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
    touched = []
    for name, after in sorted(changes.items()):
        lines = unified_diff(files[name].decode().splitlines(True),after.decode().splitlines(True))
        next(lines)  # skip file headers, including for names beginning with a sign
        next(lines)
        prefixes = [line[0] for line in lines]
        touched.append(dict(path=name,added=prefixes.count("+"),removed=prefixes.count("-")))
    return dict(text, files=touched)


def _eligible(core):
    return bool(core.one("""SELECT 1 FROM project_spaces p LEFT JOIN learning_controls c
        ON c.project=p.id WHERE p.id='owner' AND p.memory=1 AND coalesce(c.paused,0)=0"""))


def _metrics(core, since=0):
    # No prompts, model answers, exception text, filenames, user IDs or attached content.
    if not _eligible(core):
        return []
    return core.many("""SELECT mode,state,count(*) AS total FROM
        (SELECT mode,state FROM jobs WHERE project='owner' AND origin='desktop'
         AND mode IN ('chat','agent','code','desktop','docx','xlsx','pptx')
         AND state IN ('failed','done') AND modified>?
         AND coalesce(json_extract(context,'$.temporary'),0)=0
         AND coalesce(json_extract(context,'$.memoryOff'),0)=0
         AND coalesce(json_extract(context,'$.offline'),0)=0
         ORDER BY modified DESC LIMIT 64)
         GROUP BY mode,state""", max(since,time.time()-90*86400))


def _quiet(core):
    gpu = core.gpu.status()
    return (not core.stopping.is_set() and not core.running and core.live is None and
            not core.talk_session and not gpu["busy"] and not gpu["waiting"] and
            not core.one("SELECT 1 FROM jobs WHERE state IN ('running','applying','queued','review') LIMIT 1"))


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
        explanation = None
        if self.proposal:
            summary, diff = self.proposal["summary"], self.proposal["diff"]
            explanation = self.proposal["explanation"]
        elif active and not self.task:
            plan = update.read(update.revision(self.base,active)/"plan.json")
            summary = "Installed change · "+plan["summary"][:2950]
            diff = plan["diff"]
            explanation = plan.get("explanation")
        if self.pending.exists():
            state, message = "restarting", "Checking the new server. Reload Relay after restart."
        binding = [self.core.desktop_epoch, session["id"], session.get("_version",0), self.boot,
                   state, self.key, active, summary, diff, explanation]
        token = update.digest(json.dumps(binding).encode())
        return dict(id=token,state=state,message=message,summary=summary,diff=diff,explanation=explanation,
                    automatic=self._automatic(),canRollback=bool(active))

    def _begin(self, actor, goal, automatic=False):
        check(self._idle_locked() and not self.proposal, _BUSY)
        check(type(goal) is str and len(goal)<=1000 and "\0" not in goal, "Use a focus of up to 1,000 characters.")
        model = self.core.pref("model")
        check(model, "Choose a local chat model first.")
        metrics = json.dumps(_metrics(self.core))
        self.core.persist("sourceLastReview", str(time.time()))
        self._launch("generating","Reading Relay’s source with the local model.",self._generate,
                     actor, model, goal.strip(), metrics, automatic)

    def _launch(self, state, message, target, *args):
        self.key, self.state, self.message = secrets.token_hex(24), state, message
        self.stop = threading.Event()
        self.task = threading.Thread(target=self._run, args=(target,args), daemon=True)
        self.task.start()

    def _cancelled(self):
        return self.stop.is_set() or self.core.stopping.is_set()

    def _run(self, target, args):
        try:
            target(*args)
        except Exception:
            with self.core.lock:
                self.proposal = None
                self.message = ("Cancelled. Your installation is unchanged." if self._cancelled() else
                    "No usable edit was produced. Check the model and source, or try a more specific focus."
                    if self.state=="generating" else
                    "The session, source or queue changed, or staging failed. Relay did not install the change.")
                self.state = "failed"
        finally:
            with self.core.lock:
                self.task = None

    def _generate(self, actor, model, goal, metrics, automatic):
        files = self._snapshot()
        with self.core.gpu.reserve("improve-"+self.key,"source review",idle=True,
                                   cancelled=self._cancelled, timeout=15) as lease:
            summary, replacements = source_proposal.propose(self.core.studio, model,
                update.sources(files), goal, metrics, lease.cancelled)
            check(not lease.cancelled(), _STALE)
            changes, diff = review(files, summary, replacements)
            with self.core.lock:
                self._current(actor)
                self.message = "Explaining what would change and why it would help."
            try:
                details = source_proposal.explain(self.core.studio,model,goal,summary,diff,lease.cancelled)
                explanation = describe(files, changes, details)
            except ValueError:
                with self.core.lock:
                    self.state = "failed"
                    self.message = ("Cancelled. Your installation is unchanged." if lease.cancelled() else
                                    "Relay could not explain the edit clearly. Nothing was run or installed. Try again.")
                return
            check(not lease.cancelled(), _STALE)
        with self.core.lock:
            self._current(actor)
            check(not self._cancelled() and (not automatic or self._automatic() and _eligible(self.core)), _STALE)
            self.proposal = dict(summary=summary,diff=diff,changes=changes,snapshot=update.stamp(files),
                                 explanation=explanation)
            self.state, self.message = "proposed","Check the model’s proposal. No code has run or changed."
            if re.search(r"(?mi)^-(?!-).*\b(if|unless|require|check|assert\w*|validate\w*|permission\w*|auth\w*|typeof|isinstance)\b",diff):
                self.message = "This edit replaces or removes a condition or check. Verify what it still protects before approving."

    def _test(self, actor, proposal):
        files = self._snapshot()
        check(update.stamp(files)==proposal["snapshot"],_STALE)
        changes = proposal["changes"]
        check(review(files,proposal["summary"],{n:b.decode() for n,b in changes.items()})[1]
              == proposal["diff"], _STALE)
        with TemporaryDirectory(dir=self.base) as tmp:
            stage = Path(tmp)/"candidate"
            update.tree(stage,files | changes)
            update.verify(stage,files | changes)
            with self.core.lock:
                self._current(actor)
                check(not self._cancelled(), _STALE)
            try:
                report = source_checks.run(stage,self._cancelled,sorted(changes))
            except ValueError as exc:
                with self.core.lock:
                    self.proposal = None
                    self.state, self.message = "failed",str(exc)[:400]+" Nothing was installed."
                return
            update.verify(stage,files | changes)
        check(not self._cancelled() and report, _STALE)
        slot = update.freeze(self.root,self.profile,self.base,files,changes,report,
                             proposal["summary"],proposal["diff"],proposal["explanation"])
        with self.core.lock:
            self._current(actor)
            check(not self._cancelled() and _quiet(self.core),_BUSY)
            self._restart(slot,False)

    def _restart(self, slot, undo):
        self.state, self.message = "restarting","Saving a stopped backup and restarting Relay."
        self.handoff = (slot,undo)
        self.shutdown()

    def idle(self):
        # Only the opt-in changes below schedule model work. Never approve automatically.
        with self.core.lock:
            if time.monotonic() < self.next_check:
                return
            self.next_check = time.monotonic()+60
            try:
                if (not self.owner or self.proposal or not self._automatic() or
                        not self._idle_locked() or not _eligible(self.core)):
                    return
                self._current(self.owner)
                since = float(self.core.pref("sourceLastReview") or 0)
                if (time.time()-since >= _INTERVAL and
                        sum(row["total"] for row in _metrics(self.core,since)) >= _NEW_WORK):
                    self._begin(self.owner,"",True)
            except Exception:
                # An expired session or unavailable model must not stop the queue.
                return

    def dispatch(self, session, data):
        with self.core.lock:
            self._current(session)
            op = data.get("op")
            valid = {"status":{"op"},"propose":{"op","goal"},"automatic":{"op","enabled"}}
            check(op in (*valid,"approve","rollback","dismiss","cancel") and
                  data.keys()==valid.get(op,{"op","id"}),_STALE)
            current = self._view(session)
            if op=="status":
                return current
            check(not self.pending.exists() and not self.handoff,_BUSY)
            actor = dict(id=session["id"],_version=session.get("_version",0))
            if op=="automatic":
                check(type(data["enabled"]) is bool and not self.task,_STALE)
                self.core.persist("sourceSuggestions","1" if data["enabled"] else "0")
                self.core.persist("sourceLastReview",str(time.time()))
                self.owner = actor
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
                        self.proposal = None
                        self.state, self.message = "", ""
                    else:
                        check(self._idle_locked(),_BUSY)
                        self._launch("testing","Running the full test suite on a separate copy.",
                                     self._test,actor,self.proposal)
            return self._view(session)
