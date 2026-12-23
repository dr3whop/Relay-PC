"""Whole-desktop jobs. Choices are resolved from local snapshots, never model-supplied paths."""
import re
import time

import desktop_apps as apps
import desktop_model
import desktop_plan
from desktop_sequences import split_commands
import window_control as windows
from desktop_browser import browser_search, game_options, open_game
from vision_models import select_vision


_BROWSERS = {"firefox.exe", "chrome.exe", "msedge.exe", "brave.exe", "vivaldi.exe"}
_ALIASES = {"mozilla firefox":"firefox", "edge":"microsoft edge", "chrome":"google chrome",
            "explorer":"file explorer", "windows explorer":"file explorer", "calc":"calculator",
            "microsoft word":"word", "microsoft excel":"excel", "microsoft powerpoint":"powerpoint"}


def _name(value):
    value = value.strip().strip('."“”').casefold()
    return _ALIASES.get(value, value)


def _rank(items, query, label, limit):
    words = set(re.findall(r"\w{3,}", query.casefold()))
    def score(item):
        name = label(item).casefold()
        return (name in query.casefold(), len(words.intersection(re.findall(r"\w{3,}", name))))
    return sorted(items, key=score, reverse=True)[:limit]


def _identity(target):
    return target.handle, target.pid, target.generation


class Navigator:
    def __init__(self, task, stage, log, guard, commit):
        self.task, self.stage, self.log = task, stage, log
        self.guard, self.commit = guard, commit
        self.selected = None
        self.previous = task.choice.target
        self.history = task.history
        self.routes = []
        self.capture_methods = {}
        self.launched = set()
        self.apps = apps.catalog()

    def record(self, label, result=""):
        self.task.count += 1
        self.history.append(label + (" · " + result[:300] if result else ""))
        del self.history[:-12]
        self.log(f"Step {self.task.count} · {label}")

    def observe(self):
        """Follow a loading title only on the original, still-foreground window."""
        key = _identity(self.selected)
        for attempt in range(4):
            self.guard()
            try:
                frame = windows.capture(self.selected, guard=self.guard, stage=self.stage,
                                        preferred=self.capture_methods.get(key,"print"))
            except windows.TitleChanged:
                self.guard()
                current = windows.current_target()
                if not self.selected.matches(current) or attempt==3:
                    raise
                self.selected = self.task.choice.target = current
                self.stage("Waiting for the same window to finish navigating")
                time.sleep(.3)
                continue
            self.guard()
            self.capture_methods[key] = frame.method
            if frame.attempts>1:
                method = "Windows Graphics Capture" if frame.method=="graphics" else "PrintWindow"
                self.log(f"Recovered the window image on attempt {frame.attempts} using {method}")
            return frame

    def select(self, target, reason=""):
        self.guard()
        self.stage("Switching to " + target.app)
        self.selected = windows.activate(target, self.guard, self.commit)
        self.guard()
        self.task.choice.target = self.selected
        self.record("Switched to " + self.selected.app, reason)

    def open(self, app, reason="", *, require_open=False, snapshot=None):
        """Prefer a running instance. Match the launched app before taking any input."""
        self.guard()
        before = windows.desktop_windows() if snapshot is None else snapshot
        existing = next((t for t in before if apps.matches(app, t)), None)
        if existing:
            self.select(existing, reason)
            return
        if require_open:
            raise ValueError(f"{app.name} is not open.")
        if app in self.launched:
            raise ValueError("The app did not stay open. Desktop stopped to avoid launching it repeatedly.")
        self.stage("Opening " + app.name)
        def start():
            windows.native()
            return apps.launch(app)
        pid = self.commit(start)
        self.launched.add(app)
        self.record("Started " + app.name, reason)
        limit = time.monotonic() + 20
        prior = {_identity(t) for t in before}
        while time.monotonic() < limit:
            self.guard()
            for target in windows.desktop_windows():
                if (target.pid == pid and _identity(target) not in prior) or apps.matches(app, target):
                    self.select(target)
                    return
            time.sleep(.2)
        raise ValueError(f"Windows started {app.name}, but Relay could not identify its window.")

    def simple(self, prompt):
        """Handle exact app commands without asking a model or capturing unrelated windows."""
        pieces = re.split(r"\s*(?:,\s*(?:and\s+)?(?:then\s+)?|\s+(?:and\s+)?then\s+|\s+and\s+)(?=(?:open|launch|start|switch|focus|bring)\b)", prompt, flags=re.I)
        instructions = []
        for part in pieces:
            match = re.fullmatch(r"(?:please\s+)?(open|launch|start|switch (?:back )?to|focus|bring up)\s+(.{1,90})", part.strip(),re.I)
            if not match:
                return None
            op, name = match[1].lower(), _name(match[2])
            candidate = next((a for a in self.apps if _name(a.name) == name), None)
            if not candidate:
                return None
            instructions.append((op, candidate))
        for op, app in instructions:
            self.open(app, require_open=op.startswith(("switch","focus")))
        return f"{instructions[-1][1].name} is in front."

    def view(self, prompt):
        self.guard()
        choices = windows.desktop_windows()
        if self.selected:
            # Navigation or a loading document can change the title between observations.
            current = next((w for w in choices if self.selected.matches(w)), None)
            if current and current != self.selected:
                self.selected = self.task.choice.target = current
        if self.previous:
            choices.sort(key=lambda t:not t.matches(self.previous))
        other = [t for t in choices if not t.matches(self.selected)]
        programs = _rank(self.apps, prompt, lambda a:a.name, 30)
        other = _rank(other, prompt, lambda t:t.name, 30)
        return other, programs, {
            "current":self.selected.name if self.selected else "",
            "windows":[t.name for t in other],
            "apps":[a.name for a in programs],
            "browser":bool(self.selected and self.selected.app.casefold() in _BROWSERS),
        }

    def route(self, action, other, programs):
        opening = action["action"] == "open"
        obj = (programs if opening else other)[action["index"] - 1]
        key = ("open",obj.name) if opening else ("switch",_identity(obj))
        if self.routes.count(key) >= 2:
            raise ValueError("Desktop stopped because it kept returning to the same apps without doing any work.")
        self.routes.append(key)
        del self.routes[:-12]
        if opening:
            self.open(obj,action["explanation"])
        else:
            self.select(obj,action["explanation"])

    def apply(self, frame, action, *, activate=False):
        self.guard()
        windows.apply_step(self.selected,frame,action,self.stage,self.guard,self.commit,activate=activate)
        self.routes.clear()
        self.record(action["action"].replace("_"," ").capitalize() + " in " + self.selected.app)
        self.history[-1] = desktop_model.describe(action)
        if "x" in action:
            self.history[-1] += f' at ({action["x"]}, {action["y"]})'
        time.sleep(.45)
        self.guard()
        current = windows.current_target()
        if current and self.selected.matches(current):
            # Title and content can change after a tab switch or document edit.
            self.selected = self.task.choice.target = current
        elif (current and current.pid == self.selected.pid
              and current.generation == self.selected.generation):
            self.selected = self.task.choice.target = current
            self.record("Switched to a new window in " + current.app)
        else:
            # Never type into an unexpected foreground app. Re-plan against a
            # fresh inventory, without carrying coordinates over to a new window.
            self.selected = self.task.choice.target = None


def _operate(nav, studio, planner, vision, request, cancelled):
    """Plan an outcome, inspect a fresh screen per decision and check the result separately."""
    nav.guard()
    options = game_options(nav.selected,request["current_part"])
    if options:
        request = dict(request, game_options=options)
    goals = desktop_plan.plan(studio, planner, request, cancelled, nav.stage)
    nav.guard()
    if goals:
        nav.log("Plan · " + " → ".join(goals)[:600])
    task = nav.task
    feedback = ""
    if options:
        game = open_game(nav,request["current_part"],goals)
        if game:
            request = dict(request, expected_result=game+" · "+options[game])
            nav.stage("Checking that the game is playable")
            observed = nav.observe()
            try:
                status, evidence = desktop_plan.check_result(studio, vision, request, task.history,
                                                              desktop_plan.image_url(observed), "", cancelled)
            except desktop_plan.InvalidDecision:
                status, evidence = "incomplete", "Check the actual game board before claiming success."
            nav.guard()
            if status == "complete":
                nav.log(f"Verified that {game} is ready to play")
                return f"{game} is ready to play. " + evidence
            if status == "blocked":
                raise ValueError("Desktop needs your help. " + evidence)
            feedback = evidence
    retries = waits = 0
    revised = False
    missing = []
    rejected = set()
    while True:
        other, programs, info = nav.view(request["current_part"] + " " + " ".join(goals))
        info.update(current_part=request["current_part"] if request["current_part"]!=request["user_request"]
                    else "The entire user_request", previous_results=request["previous_results"],
                    plan=goals, feedback=feedback)
        if "expected_result" in request:
            info["expected_result"] = request["expected_result"]
        frame = None
        if nav.selected:
            nav.guard()
            nav.stage("Reading " + nav.selected.app)
            frame = nav.observe()
            info["current"] = nav.selected.name
        nav.guard()
        nav.stage("Choosing the next action" if frame else "Choosing a program or window")
        try:
            numbered = bool(frame and frame.controls and not (task.history and task.history[-1].startswith("Type ")))
            action = desktop_model.propose(studio, vision if frame else planner, request["user_request"],
                                           desktop_plan.image_url(frame, mark_controls=numbered) if frame else None,
                                           task.history, cancelled,
                                           frame.controls if frame else (), info)
            nav.guard()
            kind = action["action"]
            if kind == "blocked":
                raise ValueError("Desktop needs your help. " + action["explanation"])
            if kind == "wait":
                waits += 1
                if waits > 5:
                    raise ValueError("The app still appears to be loading. Check its status before continuing.")
                nav.stage("Waiting for the app to finish loading")
                for _ in range(6):
                    nav.guard()
                    time.sleep(.2)
                feedback = "Waited for loading. Check the new view for progress."
                continue
            if kind == "done":
                if not frame:
                    raise desktop_plan.InvalidDecision("Select the relevant app before claiming the result.")
                nav.stage("Checking the result against your request")
                observed = nav.observe()
                nav.guard()
                status, evidence = desktop_plan.check_result(studio, vision, request, task.history,
                                                              desktop_plan.image_url(observed), action["explanation"], cancelled)
                nav.guard()
                if status == "complete":
                    nav.log("Checked the requested outcome in " + nav.selected.app)
                    return evidence
                if status == "blocked":
                    raise ValueError("Desktop needs your help. " + evidence)
                missing.append(evidence)
                if missing.count(evidence) >= 3:
                    raise ValueError("Desktop could not confirm the requested result. " + evidence)
                raise desktop_plan.InvalidDecision("The result is incomplete. " + evidence)
            if kind in ("open", "switch"):
                nav.route(action, other, programs)
            elif frame:
                if kind in ("click","double_click") or action.get("key") in ("enter","space"):
                    target = (hash(frame.jpeg),action.get("x"),action.get("y"),action.get("key"))
                    if target in rejected:
                        raise desktop_plan.InvalidDecision("That target was already rejected. " + feedback[:240])
                    nav.stage("Checking the proposed control against your request")
                    status, evidence = desktop_plan.check_target(studio,vision,request,task.history,frame,action,cancelled)
                    nav.guard()
                    if status == "blocked":
                        raise ValueError("Desktop needs your help. " + evidence)
                    if status == "adjust":
                        rejected.add(target)
                        location = f'({action["x"]}, {action["y"]})' if "x" in action else action["key"]
                        raise desktop_plan.InvalidDecision(f"Skipped {location}. " + evidence)
                before = task.recent.copy()
                if task._repeating(frame, action):
                    raise desktop_plan.InvalidDecision("This action is repeating. Choose a different approach.")
                try:
                    nav.apply(frame, action)
                except windows.PreviewChanged:
                    # Nothing was dispatched. Never re-use stale coordinates or debit this as an action.
                    task.recent[:] = before
                    raise desktop_plan.InvalidDecision("The view changed before input. Inspect the new screen.") from None
            else:
                raise ValueError("Choose an app before entering desktop input.")
            retries = waits = 0
            rejected.clear()
            feedback = ""
        except desktop_plan.InvalidDecision as exc:
            nav.guard()
            retries += 1
            if retries > 3:
                raise ValueError("Desktop could not make further progress. " + str(exc)) from None
            feedback = str(exc)[:360]
            nav.log("Rechecking · " + feedback)
            if not revised and (missing or retries>=2):
                revised = True
                revision = dict(request, previous_plan=goals, recent_actions=task.history[-8:],
                                issue=feedback)
                replacement = desktop_plan.plan(studio, planner, revision, cancelled, nav.stage)
                nav.guard()
                if replacement:
                    goals = replacement
                    nav.log("Revised plan · " + " → ".join(goals)[:600])
            nav.stage("Rechecking the screen and adjusting the next step")
            time.sleep(.35)


def run_desktop(task, studio, job, stage, log, cancelled, guard, commit, model_chosen):
    guard()
    stage("Checking installed programs and open windows")
    nav = Navigator(task,stage,log,guard,commit)
    guard()
    prompt = job["prompt"]
    reviewed = task.approved
    if reviewed:
        # Never replay a reviewed step or split a request that is already in progress.
        nav.selected = task.choice.target
        nav.apply(task.frame,task.action,activate=True)
        task.approved = False
        task.action = task.frame = None
        parts = [prompt]
    else:
        simple = nav.simple(prompt)
        if simple:
            return simple
        parts = split_commands(prompt)
    results = []
    vision = None
    for index, part in enumerate(parts, 1):
        guard()
        nav.routes.clear()
        if len(parts)>1:
            log(f"Part {index} of {len(parts)}")
        try:
            # Native shortcuts accept only literal parts of the user's original command.
            result = None if reviewed else browser_search(nav,part) or nav.simple(part)
            if result:
                nav.selected = task.choice.target
            else:
                if not vision:
                    vision = select_vision(studio,job["model"],job["context"].get("vision_model",""),stage)
                    model_chosen(vision)
                request = dict(user_request=prompt, current_part=part,
                               previous_results=[r[:400] for r in results[-5:]])
                planner = job["context"].get("desktop_planner") or vision
                result = _operate(nav, studio, planner, vision, request, cancelled)
            guard()
            results.append(result)
        except ValueError as exc:
            if len(parts)==1:
                raise
            raise ValueError(f"Completed {len(results)} of {len(parts)} parts. Part {index} stopped. {exc}") from exc
    return "\n".join(results)
