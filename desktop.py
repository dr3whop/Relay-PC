"""In-memory Desktop capabilities. Relay stores only explicit PC/chat opt-ins."""
import base64
from dataclasses import dataclass, field
import hashlib
import secrets
import time

import desktop_model
import window_control as windows
from desk import check
from vision_models import select_vision


TTL = 600
MAX_STEPS = 8
EXPIRED = "Desktop permission expired. Choose the window again and send a new request."


def _summary(action):
    summary = desktop_model.describe(action)
    if "x" in action:
        summary += f' at ({action["x"]}, {action["y"]})'
    return summary


@dataclass
class Choice:
    owner: str
    target: windows.Target | None
    expires: float
    token: str
    topic: str = ""
    entire: bool = False
    remembered: bool = False
    live_version: int | None = None

    @property
    def scope(self):
        return "entire" if self.entire else "window"


@dataclass
class Task:
    choice: Choice
    expires: float
    automatic: bool = False
    count: int = 0
    history: list = field(default_factory=list)
    recent: list = field(default_factory=list)
    action: dict | None = None
    frame: windows.Frame | None = None
    review: dict | None = None
    approved: bool = False
    live: bool = False
    guide: bool = False
    arm_by: float = 0
    guide_grant: Choice | None = None
    voice_session: object | None = None

    def approve(self, request):
        check(not self.approved and self.review and self.review["reviewId"] == request.get("reviewId"),
              "This preview is out of date. Review the current step.")
        check(time.monotonic() < self.expires, EXPIRED)
        check(not request.get("allowChat"), "File permissions do not apply to Desktop.")
        check(request.get("desktopAuto",False) is False or request.get("desktopAuto") is True,
              "Choose whether to allow Desktop for this chat.")
        scope = request.get("desktopScope","window")
        check(scope == "window" or (scope == "entire" and request.get("desktopAuto") is True),
              "Choose a valid Desktop access level.")
        point = request.get("point")
        if self.review["point"] is not None:
            check(isinstance(point, list) and len(point) == 2 and
                  all(type(p) is int and 0 <= p <= 1000 for p in point), "Choose a point in the preview.")
            self.action.update(x=point[0], y=point[1])
        else:
            check(point is None, "This step does not take coordinates.")
        self.review = None
        self.approved = True
        self.expires = time.monotonic() + 30

    def run(self, studio, job, stage, log, cancelled, guard, commit, model_chosen):
        if self.choice.entire:
            from desktop_navigation import run_desktop
            check(self.automatic, "Allow the entire desktop in this chat first.")
            return run_desktop(self, studio, job, stage, log, cancelled, guard, commit, model_chosen)
        # Resolve the model once per run. Each call still sees a fresh screenshot.
        model = None
        first_input = True
        while True:
            guard()
            if self.approved:
                description = _summary(self.action)
                stage(f"Step {self.count+1} · {self.action['action'].replace('_',' ')}")
                windows.apply_step(self.choice.target, self.frame, self.action, stage, guard, commit,
                                   activate=first_input)
                first_input = False
                self.count += 1
                self.history.append(description)
                del self.history[:-12]
                log(f"Step {self.count} sent · " + self.action["action"].replace("_", " "))
                self.action = self.frame = None
                self.approved = False
                if not self.automatic:
                    self.expires = time.monotonic() + TTL
                time.sleep(.45)
                guard()
                if not self._same_window():
                    if self.automatic:
                        raise ValueError("The window changed. Desktop stopped. Check the result and choose the window again.")
                    return "The window changed after the approved step. Check the result and choose the window again."
            if not model:
                model = select_vision(studio, job["model"], job["context"].get("vision_model", ""), stage)
                model_chosen(model)
            guard()
            stage("Reading the selected window")
            frame = windows.capture(self.choice.target, guard=guard, stage=stage)
            guard()
            preview = "data:image/jpeg;base64," + base64.b64encode(frame.jpeg).decode("ascii")
            stage(f"Checking step {self.count} and planning what’s next" if self.count else "Examining the window")
            action = desktop_model.propose(studio, model, job["prompt"], preview, self.history, cancelled,
                                          frame.controls)
            guard()
            if action["action"] == "done":
                return action["explanation"]
            if not self.automatic and self.count >= MAX_STEPS:
                return "Stopped after eight actions. Check the selected window before requesting more steps."
            if self._repeating(frame, action):
                return "The same steps keep coming up. Check the app and describe what to do next."
            self.frame, self.action = frame, action
            if self.automatic:
                self.approved = True
                continue
            self.review = dict(kind="desktop", reviewId=secrets.token_hex(16), step=self.count+1,
                               name=self.choice.target.name, explanation=action["explanation"], action=action["action"],
                               content=desktop_model.describe(action), preview=preview,
                               point=[action["x"], action["y"]] if "x" in action else None)
            self.expires = time.monotonic() + TTL
            return ""

    def _repeating(self, frame, action):
        # A repeated scroll on a changing page is useful. The same input over
        # the same screen, including cycling between two screens, is a stall.
        summary = _summary(action)
        attempt = (hashlib.sha256(frame.jpeg).digest(), summary)
        stalled = self.recent.count(attempt) >= 2
        self.recent.append(attempt)
        del self.recent[:-12]
        return stalled or (len(self.history) >= 2 and self.history[-1] == self.history[-2] == summary
                           and action["action"] not in ("scroll", "key"))

    def _same_window(self):
        selected = self.choice.target
        # Editors can add a leading * when a document has unsaved changes.
        current = windows.target(windows.native().window_snapshot(selected.handle))
        if not selected.matches(current) or current.title.lstrip("* ") != selected.title.lstrip("* "):
            return False
        self.choice.target = current
        return True


class Desktop:
    """Accessed under Relay's lock. Only the worker can dispatch input."""
    def __init__(self, forget=None):
        self.forget = forget
        self.choices = {}
        self.tasks = {}
        self.grants = {}

    def offer(self, owner, targets, *, live_version=None):
        now = time.monotonic()
        self.choices = {k: c for k, c in self.choices.items()
                        if c.expires > now and (c.owner != owner or c.topic)}
        result = []
        for selected in targets:
            token = secrets.token_hex(16)
            self.choices[token] = Choice(owner, selected, now + TTL, token, live_version=live_version)
            result.append(dict(id=token, name=selected.name))
        response = {"windows": result}
        if live_version is not None:
            # A separate one-shot capability. Never interpret a missing selection
            # or an ordinary window ID as permission for the entire desktop.
            response["liveEntire"] = self.one_shot(owner, live_version)
        return response

    def one_shot(self, owner, version):
        token = secrets.token_hex(16)
        self.choices[token] = Choice(owner, None, time.monotonic()+TTL, token, entire=True, live_version=version)
        return token

    def status(self, owner, topic):
        choice = self.grants.get((owner, topic))
        if choice and choice.entire:
            result = dict(id=choice.token, name="Entire desktop", auto=True, scope="entire")
            if choice.remembered:
                result["remembered"] = True
            return result
        return dict(id=choice.token, name=choice.target.name, auto=True) if choice else None

    def restore(self, owner, topic):
        # A saved opt-in never restores input, screenshots, window handles or old tokens.
        self.grants[owner, topic] = Choice(owner, None, float("inf"), secrets.token_hex(16),
                                            topic, entire=True, remembered=True)

    def revoke(self, owner, topic):
        choice = self.grants.pop((owner, topic), None)
        if choice:
            choice.expires = time.monotonic() + TTL
            if choice.entire and self.forget:
                self.forget(owner, topic)
                choice.remembered = False
        return choice

    def allow(self, task, entire=False):
        choice = task.choice
        check(not task.live and choice.live_version is None, EXPIRED)
        self.revoke(choice.owner, choice.topic)
        if entire and not choice.entire:
            # A one-window token never becomes a whole-desktop token.
            choice = task.choice = Choice(choice.owner, choice.target, choice.expires,
                                          secrets.token_hex(16), choice.topic, True)
        self.grants[choice.owner, choice.topic] = choice
        task.automatic = True
        task.expires = choice.expires = float("inf")

    def start(self, owner, token, topic, jid, auto=False, scope="window", *, guide=False, version=0):
        check(auto is False or auto is True or auto in ("continue", "live"),
              "Choose a valid Desktop permission.")
        check(scope in ("window","entire"),"Choose a valid Desktop access level.")
        if scope == "entire" and auto != "live":
            if auto is True:
                check(token is None, "Choose Entire desktop separately from a single window.")
                choice = Choice(owner, None, float("inf"), secrets.token_hex(16), topic, True)
                self.tasks[jid] = Task(choice, choice.expires)
                self.allow(self.tasks[jid])
            else:
                choice = self.grants.get((owner,topic))
                check(auto == "continue" and choice and choice.entire and choice.token == token,
                      "Entire desktop access is off. Allow it again in this chat.")
                self.tasks[jid] = Task(choice, choice.expires, automatic=True)
            return
        choice = self.choices.get(token) if isinstance(token, str) else None
        check(choice and choice.owner == owner and choice.expires > time.monotonic()
              and choice.topic in ("", topic) and scope == choice.scope, EXPIRED)
        if auto=="live":
            check(type(guide) is bool and type(version) is int and
                  (choice.live_version == version or (choice.live_version is None and not choice.entire)),
                  EXPIRED)
            grant = self.grants.get((owner, topic))
            check(not choice.topic and (not grant or (guide and choice.entire and grant.entire)),
                  "Turn off existing Desktop access and choose a fresh target for Live Desktop.")
            self.choices.pop(token)
            choice.live_version = version
            choice.topic = topic
            self.tasks[jid] = Task(choice, choice.expires, automatic=True, live=True, guide=guide, guide_grant=grant,
                                   arm_by=time.monotonic()+5)
            return
        check(choice.live_version is None, EXPIRED)
        if auto == "continue":
            check(self.grants.get((owner,topic)) is choice, EXPIRED)
        self.revoke(owner, topic)
        choice.topic = topic
        choice.expires = time.monotonic() + TTL
        self.tasks[jid] = Task(choice, choice.expires)
        if auto:
            self.allow(self.tasks[jid])
