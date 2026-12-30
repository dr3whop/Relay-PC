"""Whole-desktop jobs. Choices are resolved from local snapshots, never model-supplied paths."""
from collections import Counter
import ctypes
from ctypes import wintypes
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import time

from desk import check
import desktop_apps as apps
import desktop_model
import desktop_plan
from desktop_sequences import MACRO_RECEIPT, macro_command, macro_steps, run_macro_steps, split_commands
from desktop_sequences import exact_workspace_preset_command, workspace_preset_command, workspace_preset_name
import window_control as windows
from desktop_browser import browser_search, desktop_website, game_options, game_plan, open_game, open_website, parse_website
from vision_models import select_vision


_BROWSERS = {"firefox.exe", "chrome.exe", "msedge.exe", "brave.exe", "vivaldi.exe"}
_ALIASES = {"mozilla firefox":"firefox", "edge":"microsoft edge", "chrome":"google chrome",
            "explorer":"file explorer", "windows explorer":"file explorer", "calc":"calculator",
            "microsoft word":"word", "microsoft excel":"excel", "microsoft powerpoint":"powerpoint"}


def _name(value):
    value = value.strip().strip('."“”').casefold()
    return _ALIASES.get(value, value)


# A conversation has no authority to enumerate the installed programs. Bind a
# literal mention to the fixed GUI names first, then check installation at use.
_APP_NAMES={_name(name):name for name in (*apps._SYSTEM,*apps._OFFICE.values(),
                                           *(row[0] for row in apps._BROWSERS.values()))}
_APP_MENTION=re.compile(r"(?<![\w.\\/-])(?:"+"|".join(map(re.escape,sorted(
    _APP_NAMES.keys()|_ALIASES.keys(),key=len,reverse=True)))+r")(?![\w\\/-]|\.\w)",re.I|re.ASCII)


def literal_app(prompt):
    names={_name(m[0]) for m in _APP_MENTION.finditer(prompt)}
    return _APP_NAMES.get(next(iter(names))) if len(names)==1 else None


def _rank(items, query, label, limit):
    words = set(re.findall(r"\w{3,}", query.casefold()))
    def score(item):
        name = label(item).casefold()
        return (name in query.casefold(), len(words.intersection(re.findall(r"\w{3,}", name))))
    return sorted(items, key=score, reverse=True)[:limit]


def _identity(target):
    return target.handle, target.pid, target.generation


class _MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("monitor", wintypes.RECT),
        ("work", wintypes.RECT), ("flags", wintypes.DWORD),
    ]


def _preset_path(name):
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        raise ValueError("Windows local app data is unavailable.")
    key = sha256(workspace_preset_name(name).casefold().encode()).hexdigest()
    return Path(local) / "Relay" / "WorkspacePresets" / (key + ".json")


def quick_layout_prompt(name, *, exact=False):
    """Check the saved preset before opening the scoped Desktop flow."""
    path = _preset_path(name)
    if not path.is_file():
        raise ValueError("That workspace preset is not saved.")
    if exact:
        check(path.stat().st_size<=65536 and not path.is_symlink(),"Choose a regular saved workspace preset.")
        return f"apply exact workspace preset {name} | {sha256(path.read_bytes()).hexdigest()}"
    return f"apply workspace preset {name}"


def _window_keys(target):
    # Keep document titles and executable names out of the preset file.
    return (sha256(repr(_identity(target)).encode()).hexdigest(),
            sha256(repr((target.app.casefold(), target.name)).encode()).hexdigest())


def _visible_handle(api, target):
    handle = wintypes.HWND(target.handle)
    pid = wintypes.DWORD()
    api.GetWindowThreadProcessId(handle, ctypes.byref(pid))
    if pid.value == target.pid and api.IsWindowVisible(handle):
        return handle
    return None


def _window_bounds(target):
    api = ctypes.windll.user32
    handle = _visible_handle(api, target)
    rect = wintypes.RECT()
    if handle and not api.IsIconic(handle) and api.GetWindowRect(handle, ctypes.byref(rect)):
        if rect.right > rect.left and rect.bottom > rect.top:
            return rect.left, rect.top, rect.right, rect.bottom
    return None


def _monitor_work_area(bounds):
    api = ctypes.windll.user32
    monitor_from_rect = api.MonitorFromRect
    monitor_from_rect.restype = wintypes.HMONITOR
    rect = wintypes.RECT(*bounds)
    # Use the display with the largest intersection, or the nearest remaining display.
    monitor = monitor_from_rect(ctypes.byref(rect), 2)  # MONITOR_DEFAULTTONEAREST
    info = _MonitorInfo()
    info.size = ctypes.sizeof(info)
    if not monitor or not api.GetMonitorInfoW(wintypes.HMONITOR(monitor), ctypes.byref(info)):
        raise ValueError("Windows could not read the monitor work area.")
    return info.work.left, info.work.top, info.work.right, info.work.bottom


def _clamp_window(bounds, work):
    left, top, right, bottom = work
    width = min(bounds[2] - bounds[0], right - left)
    height = min(bounds[3] - bounds[1], bottom - top)
    x = min(max(bounds[0], left), right - width)
    y = min(max(bounds[1], top), bottom - height)
    return x, y, x + width, y + height


def _place_window(target, bounds):
    api = ctypes.windll.user32
    handle = _visible_handle(api, target)
    if not handle:
        return False
    if api.IsIconic(handle) or api.IsZoomed(handle):
        api.ShowWindow(handle, 4)  # SW_SHOWNOACTIVATE
    left, top, right, bottom = bounds
    # SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOOWNERZORDER
    return (bool(api.SetWindowPos(handle, None, left, top, right - left, bottom - top, 0x214))
            and not api.IsZoomed(handle) and _window_bounds(target) == bounds)


def save_workspace_preset(name, *, guard=lambda: None, commit=None):
    """Save visible, non-minimized windows under a case-insensitive local name."""
    path = _preset_path(name)
    layout = []
    guard()
    for target in windows.desktop_windows():
        guard()
        if bounds := _window_bounds(target):
            layout.append((*_window_keys(target), bounds))
    if not layout:
        raise ValueError("There are no visible window positions to save.")

    def write():
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            pending = Path(file.name)
        try:
            pending.write_text(json.dumps(layout), encoding="utf-8")
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)

    guard()
    try:
        commit(write) if commit else write()
    except OSError as exc:
        raise ValueError("Relay could not save the workspace preset.") from exc
    return f"Saved workspace preset {name.strip()} with {len(layout)} window(s)."


def apply_workspace_preset(name, *, guard=lambda: None, commit=None, expected_digest=None):
    """Place matching open windows within the current monitor work areas."""
    path = _preset_path(name)
    guard()
    try:
        if expected_digest is not None:
            check(path.stat().st_size<=65536 and not path.is_symlink(),"Choose a regular saved workspace preset.")
        data = path.read_bytes()
        if expected_digest is not None:
            check(sha256(data).hexdigest()==expected_digest,"The reviewed workspace preset changed.")
        layout = json.loads(data.decode("utf-8"))
        for identity, label, bounds in layout:
            if (not isinstance(identity, str) or not isinstance(label, str) or len(bounds) != 4
                    or any(type(edge) is not int or not -(2**31) <= edge < 2**31 for edge in bounds)
                    or bounds[2] <= bounds[0] or bounds[3] <= bounds[1]):
                raise ValueError
        if not isinstance(layout, list) or not layout:
            raise ValueError
    except FileNotFoundError:
        raise ValueError(f"No workspace preset named {name.strip()} was found.") from None
    except (OSError, ValueError, TypeError):
        raise ValueError("Relay could not read the workspace preset.") from None

    current = {_window_keys(target): target for target in windows.desktop_windows()}
    by_identity = {identity: target for (identity, _), target in current.items()}
    by_label = {label: target for (_, label), target in current.items()}
    saved_labels = Counter(label for _, label, _ in layout)
    open_labels = Counter(label for _, label in current)
    reserved = {identity for identity, _, _ in layout if identity in by_identity}
    if expected_digest is not None:
        check(len({identity for identity,_,_ in layout})==len(layout)
              and all(identity in by_identity for identity,_,_ in layout),
              "An exact saved window is unavailable. Nothing was moved.")
    moved = 0
    for identity, label, bounds in layout:
        guard()
        target = by_identity.pop(identity, None)
        if target is None and expected_digest is None and saved_labels[label] == open_labels[label] == 1:
            candidate = by_label[label]
            if _window_keys(candidate)[0] not in reserved:
                target = candidate
        if target is None:
            continue
        try:
            rect = _clamp_window(bounds, _monitor_work_area(bounds))
        except ValueError:
            continue
        def place():
            if expected_digest is not None:
                check(any(_window_keys(item)[0]==identity for item in windows.desktop_windows()),
                      "The exact saved window changed during the layout.")
            return _place_window(target, rect)

        moved += bool(commit(place) if commit else place())
    if not moved:
        raise ValueError("Relay could not restore any matching windows for this workspace preset.")
    return f"Applied workspace preset {name.strip()} to {moved} of {len(layout)} saved window(s)."


def _capture_class(app):
    name = app.casefold()
    if name in _BROWSERS:
        return "browser"
    if name in ("notepad.exe", "wordpad.exe", "winword.exe", "notepad++.exe"):
        return "editor"
    return "other"


_PASTE = re.compile(r"paste text:(?:[ \t]*\r?\n|[ \t]?)", re.I)
_PASTE_FOCUS = "Focus a writable Windows Edit or RichEdit field in the target app."


def _message(control, message, wparam=0, lparam=0):
    send = ctypes.WinDLL("user32").SendMessageTimeoutW
    send.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                     wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t))
    send.restype = ctypes.c_ssize_t
    result = ctypes.c_size_t()
    # Abort on a hung target or a window destroyed while processing the message.
    if not send(control, message, wparam, lparam, 0x22, 600, ctypes.byref(result)):
        raise ValueError("Windows could not confirm the field operation. Check the field before trying again.")
    return result.value


def _quick_paste(task, text, stage, guard, commit):
    """Use the already focused native edit control under an automatic Desktop grant."""
    from form_control import PasteField, paste_field
    from pdf_copy import MAX_CLIPBOARD_BYTES

    if not task.automatic or not task.choice.entire:
        raise ValueError("Allow the entire desktop for this chat to use quick paste.")
    api = windows.native()
    selected = None

    def writable_focus(hwnd):
        control = windows.focused_control(api, hwnd)
        if not control or api.focus_root_handle() != hwnd:
            return None
        handle = wintypes.HWND(control)
        name = api._window_class(handle).casefold()
        if ((name != "edit" and not name.startswith("richedit"))
                or api._user32.GetWindowLongW(handle, -16) & 0x800):  # ES_READONLY
            return None
        return control, name

    stage("Focus the target text field within eight seconds")
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        guard()
        current = windows.current_target()
        if current and writable_focus(current.handle):
            selected = current
            break
        time.sleep(.1)
    if selected is None:
        raise ValueError(_PASTE_FOCUS)
    windows.verify(api, selected)

    def focus():
        hwnd = api.active_root_handle()
        if hwnd != selected.handle or not selected.matches(windows.current_target()):
            raise ValueError("The target window changed. " + _PASTE_FOCUS)
        field = writable_focus(hwnd)
        if field is None:
            raise ValueError(_PASTE_FOCUS)
        return field

    def observe():
        control, name = focus()
        length = _message(control, 0x000E)  # WM_GETTEXTLENGTH
        if length > MAX_CLIPBOARD_BYTES:
            raise ValueError("The field is too large to verify.")
        buffer = ctypes.create_unicode_buffer(length + 1)
        _message(control, 0x000D, len(buffer), ctypes.addressof(buffer))  # WM_GETTEXT
        start, end = wintypes.DWORD(), wintypes.DWORD()
        _message(control, 0x00B0, ctypes.addressof(start), ctypes.addressof(end))  # EM_GETSEL
        if focus() != (control, name):
            raise ValueError("Keyboard focus changed. Check the target field.")
        # RichEdit counts paragraph breaks as one character when reporting a selection.
        value = buffer.value if name == "edit" else buffer.value.replace("\r\n", "\r")
        return PasteField(control, value, start.value, end.value)

    def paste(control):
        if focus()[0] != control:
            raise ValueError("Keyboard focus changed. No paste sent.")
        _message(control, 0x0302)  # WM_PASTE

    stage("Pasting into the focused field and checking the result")
    clipboard_version = api._user32.GetClipboardSequenceNumber
    clipboard_version.restype = wintypes.DWORD
    def remember(value):
        from clipboard_history import remember_desktop

        # Do not retain a Windows password edit's clipboard content.
        if not api._user32.GetWindowLongW(wintypes.HWND(focus()[0]), -16) & 0x20:
            remember_desktop(task, "verified paste", value)

    paste_field(text, observe=observe, paste=paste, guard=guard, commit=commit,
                clipboard_version=clipboard_version, remember=remember)
    return "Pasted and verified the text in the focused field."


class Progress:
    """One literal part. Discard transient screen signatures when the part ends."""
    def __init__(self):
        self.sent = set()
        self.inputs = 0
        self.last_check = 0
        self.checks = []
        self.needs_check = False
        self.previous_click = None
        self.page = None

    def signature(self, selected, frame, action):
        kind = action["action"]
        # Timing, explanations and pointer jitter must not turn an uncertain
        # write or click into a second attempt against the same observation.
        if kind == "type":
            effect = ("type", sha256(action["text"].encode()).digest())
        elif kind in ("click","double_click"):
            effect = ("click", action["x"]//10, action["y"]//10)
        elif kind == "key" and action["key"] in ("enter","space"):
            effect = ("key",action["key"])
        else:
            return None
        return (_identity(selected), frame.focus, sha256(frame.jpeg).digest(), effect)

    def pagination(self, studio, vision, request, signature, frame, action, cancelled):
        if (action["action"] != "click" or not self.previous_click
                or not re.search(r"\bnext\b", request["current_part"], re.I)):
            return None
        prior, previous = self.previous_click
        if prior[:2]!=signature[:2] or prior[2]==signature[2] or prior[3]!=signature[3]:
            return None
        advance = desktop_plan.page_advance(studio, vision, request, previous, frame, action, cancelled)
        if advance and (not self.page or self.page == (advance[0], advance[2])):
            return advance[1:]
        return None

    def record(self, signature, frame, action, page):
        if signature is not None:
            self.sent.add(signature)
        self.previous_click = (signature,frame) if action["action"]=="click" else None
        self.page = page
        self.inputs += 1

    def due(self):
        return self.needs_check or self.inputs-self.last_check >= 4

    def checked(self, evidence):
        self.last_check = self.inputs
        self.needs_check = False
        self.checks.append(" ".join(evidence.casefold().split()))
        if self.checks.count(self.checks[-1]) >= 3:
            raise ValueError("Desktop could not confirm the requested result. " + evidence)


class Navigator:
    def __init__(self, task, stage, log, guard, commit):
        self.task, self.stage, self.log = task, stage, log
        self.guard, self.commit = guard, commit
        self.selected = None
        self.previous = task.choice.target
        self.history = task.history
        self.routes = []
        self.capture_methods = {}
        self.practice = None
        self.reasoner = None
        self.launched = set()
        self.apps = apps.catalog()

    def record(self, label, result=""):
        self.task.count += 1
        self.history.append(label + (" · " + result[:300] if result else ""))
        del self.history[:-12]
        self.log(f"Step {self.task.count} · {label}")

    def revise(self, studio, planner, request, cancelled):
        """Only use an explicitly selected, already loaded Reasoning role on a miss."""
        if self.reasoner and self.reasoner != planner:
            from second_opinion import _loaded
            self.guard()
            try:
                planner = _loaded(studio, self.reasoner)
            except ValueError:
                self.log("Reasoning model unavailable · continuing with the original planner")
            else:
                self.log("Using the selected Reasoning model to revise the remaining work")
            self.guard()
        return desktop_plan.plan(studio, planner, request, cancelled, self.stage, practice=self.practice)

    def observe(self):
        """Follow a loading title only on the original, still-foreground window."""
        key = _identity(self.selected)
        group = _capture_class(self.selected.app)
        method = self.capture_methods.get(key)
        if method is None:
            method = self.practice.preferred(group, "print") if self.practice else "print"
            if method == "graphics":
                self.log("Using the capture method that recovered this chat's earlier task")
        for attempt in range(4):
            self.guard()
            try:
                frame = windows.capture(self.selected, guard=self.guard, stage=self.stage,
                                        preferred=method)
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
            if self.practice and frame.attempts>1 and frame.method!=method:
                self.practice.recovered(group,frame.method)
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
            op, name = match[1].lower(), _name(match[2].rstrip("?!"))
            matches=[a for a in self.apps if _name(a.name)==name]
            if not matches and name.startswith("the "):
                matches=[a for a in self.apps if _name(a.name)==_name(name[4:])]
            if len(matches)>1 or (not matches and literal_app(name) and _name(literal_app(name))==name):
                raise ValueError("I couldn't identify one installed copy of that app.")
            if not matches:
                return None
            instructions.append((op, matches[0]))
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
    fill = request.get("macro_fill")
    form = nav.selected if fill else None
    field_selected = False
    options = None if fill else game_options(nav.selected,request["current_part"])
    if options:
        request = dict(request, game_options=options)
    goals = desktop_plan.plan(studio, planner, request, cancelled, nav.stage, practice=nav.practice)
    nav.guard()
    if options:
        goals = game_plan(options, goals)
    if goals:
        nav.log("Plan · " + " → ".join(goals)[:600])
    task = nav.task
    feedback = ""
    if options:
        game = open_game(nav,request["current_part"],goals)
        if game:
            request = dict(request, expected_result=game+" · "+options[game])
            nav.stage("Checking that the game is playable")
            for attempt in range(2):
                if attempt:
                    nav.log("Rechecking · Looking for the playable board before any input")
                    nav.guard()
                    time.sleep(.6)
                observed = nav.observe()
                try:
                    status, evidence = desktop_plan.check_result(
                        studio, vision, request, task.history, desktop_plan.image_url(observed), "", cancelled)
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
    progress = Progress()
    revisions = 0
    revised_at = -1
    rejected = set()
    # A successful input alone cannot reset every retry budget. Allow long
    # requests to advance while bounding cycles across changing windows.
    for _ in range(64):
        if form and not form.matches(nav.selected):
            raise ValueError("The original form is no longer in front.")
        other, programs, info = nav.view(request["current_part"] + " " + " ".join(goals))
        info.update(current_part=request["current_part"] if request["current_part"]!=request["user_request"]
                    else "The entire user_request", previous_results=request["previous_results"],
                    plan=goals, feedback=feedback, inputs_sent=progress.inputs)
        if "expected_result" in request:
            info["expected_result"] = request["expected_result"]
        frame = None
        if nav.selected:
            nav.guard()
            nav.stage("Reading " + nav.selected.app)
            frame = nav.observe()
            info["current"] = nav.selected.name
        nav.guard()
        try:
            if frame and progress.due():
                nav.stage("Checking progress before sending more input")
                status, evidence = desktop_plan.check_result(
                    studio, vision, dict(request, progress_checkpoint=True), task.history,
                    desktop_plan.image_url(frame), "", cancelled)
                nav.guard()
                if status == "blocked":
                    raise ValueError("Desktop needs your help. " + evidence)
                if status == "complete":
                    nav.log("Checked the requested outcome in " + nav.selected.app)
                    return evidence
                stalled = progress.needs_check
                progress.checked(evidence)
                nav.log("Progress check · " + evidence[:360])
                if stalled:
                    raise desktop_plan.InvalidDecision("Avoid the repeated input. " + evidence)
                feedback = "Progress check: " + evidence[:360]
                # Re-observe after a slow verifier. Never use its frame to click.
                continue
            nav.stage("Choosing the next action" if frame else "Choosing a program or window")
            numbered = bool(frame and frame.controls and not (task.history and task.history[-1].startswith("Type ")))
            action = desktop_model.propose(studio, vision if frame else planner, request["user_request"],
                                           desktop_plan.image_url(frame, mark_controls=numbered) if frame else None,
                                           task.history, cancelled,
                                           frame.controls if frame else (), info)
            nav.guard()
            kind = action["action"]
            if fill and (kind not in ("blocked", "wait", "done", "click", "type")
                         or kind == "click" and field_selected
                         or kind == "type" and (not field_selected or action["text"] != fill)):
                raise desktop_plan.InvalidDecision("Click only the named field once, then type the exact literal value.")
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
                progress.checked(evidence)
                raise desktop_plan.InvalidDecision("The result is incomplete. " + evidence)
            if kind in ("open", "switch"):
                nav.route(action, other, programs)
            elif frame:
                signature = progress.signature(nav.selected, frame, action)
                if signature is not None and signature in progress.sent:
                    raise desktop_model.RepeatedInput(
                        "This input was already sent on the same screen. Inspect the result without repeating it.")
                if kind in ("click","double_click") or action.get("key") in ("enter","space"):
                    target = (hash(frame.jpeg),action.get("x"),action.get("y"),action.get("key"))
                    if target in rejected:
                        raise desktop_plan.InvalidDecision("That target was already rejected. " + feedback[:240])
                    nav.stage("Checking the proposed control against your request")
                    current_request = dict(request, observed_app=nav.selected.app)
                    status, evidence = desktop_plan.check_target(
                        studio, vision, current_request, task.history, frame, action, cancelled)
                    nav.guard()
                    if status == "blocked":
                        raise ValueError("Desktop needs your help. " + evidence)
                    if status == "adjust":
                        rejected.add(target)
                        location = f'({action["x"]}, {action["y"]})' if "x" in action else action["key"]
                        raise desktop_plan.InvalidDecision(f"Skipped {location}. " + evidence)
                before = task.recent.copy()
                page = None
                if task._repeating(frame, action):
                    task.recent[:] = before
                    page = progress.pagination(studio, vision, request, signature, frame, action, cancelled)
                    nav.guard()
                    if not page:
                        raise desktop_plan.InvalidDecision("This action is repeating. Choose a different approach.")
                    nav.log(f"Verified page {page[0]} of {page[1]} before continuing")
                try:
                    nav.apply(frame, action)
                except windows.PreviewChanged:
                    # Nothing was dispatched. Never re-use stale coordinates or debit this as an action.
                    task.recent[:] = before
                    raise desktop_plan.InvalidDecision("The view changed before input. Inspect the new screen.") from None
                progress.record(signature, frame, action, page)
                if fill and kind == "click":
                    field_selected = True
                if fill and kind == "type":
                    nav.stage("Verifying the field value before continuing")
                    if not form.matches(nav.selected):
                        raise ValueError("The original form is no longer in front.")
                    observed = nav.observe()
                    try:
                        status, evidence = desktop_plan.check_result(
                            studio, vision, request, task.history, desktop_plan.image_url(observed), "", cancelled)
                    except desktop_plan.InvalidDecision:
                        raise ValueError("Relay could not verify the field after typing.") from None
                    nav.guard()
                    if status != "complete":
                        raise ValueError("Relay could not verify the field after typing.")
                    return evidence
            else:
                raise ValueError("Choose an app before entering desktop input.")
            retries = waits = 0
            rejected.clear()
            feedback = ""
        except desktop_plan.InvalidDecision as exc:
            nav.guard()
            if isinstance(exc, desktop_model.RepeatedInput) and progress.last_check != progress.inputs:
                progress.needs_check = True
            retries += 1
            if retries > 3:
                raise ValueError("Desktop could not make further progress. " + str(exc)) from None
            feedback = str(exc)[:360]
            nav.log("Rechecking · " + feedback)
            if (revisions<3 and revised_at!=progress.inputs and
                    (progress.checks or retries>=2) and not progress.needs_check):
                revisions += 1
                revised_at = progress.inputs
                revision = dict(request, previous_plan=goals, recent_actions=task.history[-8:],
                                issue=feedback)
                replacement = nav.revise(studio, planner, revision, cancelled)
                nav.guard()
                if replacement:
                    goals = replacement
                    nav.log("Revised plan · " + " → ".join(goals)[:600])
            nav.stage("Rechecking the screen and adjusting the next step")
            time.sleep(.35)
    raise ValueError("Desktop reached the planning limit before it could verify the result. Check the last visible step.")


def _verified_sequence(nav, steps, studio, job, cancelled, model_chosen):
    """Resolve literal app and site targets before starting the verified sequence."""
    targets = []
    for step in steps:
        value = step["value"]
        if step["kind"] == "app":
            matches = [app for app in nav.apps if _name(app.name) == _name(value)]
            if not matches and _name(value).startswith("the "):
                matches = [app for app in nav.apps if _name(app.name) == _name(value[4:])]
            if len(matches) != 1:
                raise ValueError("Relay couldn't identify one installed copy of a sequence app.")
            targets.append((step, matches[0]))
        elif step["kind"] == "site":
            site = "Visit " + value + (" in " + step["browser"] if step["browser"] else "")
            if not parse_website(site):
                raise ValueError("Give the sequence a website domain.")
            targets.append((step, site))
        else:
            targets.append((step, None))

    vision = None

    def execute(item):
        nonlocal vision
        step, target = item
        if step["kind"] == "app":
            nav.open(target)
            return f"{target.name} is in front."
        if step["kind"] == "site":
            return open_website(nav, target)
        if not nav.selected:
            raise ValueError("Open the form's app or website before filling a field.")
        if vision is None:
            vision = select_vision(studio, job["model"], job["context"].get("vision_model", ""), nav.stage)
            model_chosen(vision)
        field, value = step["field"], step["value"]
        instruction = (f"Fill only the field labeled {json.dumps(field)} with the exact literal text "
                       f"{json.dumps(value)} in the current window. Click the field before typing. "
                       "Do not submit the form.")
        request = dict(user_request=instruction, current_part=instruction, previous_results=[],
                       expected_result=f"The field {json.dumps(field)} visibly contains exactly {json.dumps(value)}.",
                       macro_fill=value)
        planner = job["context"].get("desktop_planner") or vision
        return _operate(nav, studio, planner, vision, request, cancelled)

    def verify_window():
        nav.guard()
        if nav.selected and not nav.selected.matches(windows.current_target()):
            raise ValueError("The foreground window changed. Desktop stopped without sending input.")

    return run_macro_steps(targets, execute, verify_window, nav.stage, nav.log)


def run_desktop(task, studio, job, stage, log, cancelled, guard, commit, model_chosen):
    guard()
    prompt = job["prompt"]
    if not task.approved:
        if exact := exact_workspace_preset_command(prompt):
            check(job["context"].get("relaySkill"),"Open the exact layout from a reviewed skill.")
            name,digest=exact
            stage("Restoring exact saved window positions")
            return apply_workspace_preset(name,guard=guard,commit=commit,expected_digest=digest)
        if preset := workspace_preset_command(prompt):
            action, name = preset
            if action == "save":
                stage("Saving visible window positions")
                return save_workspace_preset(name, guard=guard, commit=commit)
            stage("Restoring saved window positions")
            return apply_workspace_preset(name, guard=guard, commit=commit)
        if prompt.casefold() == "paste clipboard":
            return _quick_paste(task, None, stage, guard, commit)
        if paste := _PASTE.match(prompt):
            return _quick_paste(task, prompt[paste.end():], stage, guard, commit)
    channel = getattr(task, "conversation", None)
    command = macro_command(prompt) if channel and not task.approved else None
    sequence = None
    if command:
        result = channel.macro(command)
        if command[0] != "run":
            return result
        sequence = result
    elif channel and not task.approved and not channel.core.offline:
        sequence = macro_steps(prompt)
    stage("Checking installed programs and open windows")
    nav = Navigator(task,stage,log,guard,commit)
    nav.practice = job.get("_desktopLearning")
    nav.reasoner = job["context"].get("roleMap",{}).get("roles",{}).get("reasoning",{}).get("selected")
    guard()
    if sequence:
        result = _verified_sequence(nav, sequence, studio, job, cancelled, model_chosen)
        guard()
        if not command:
            log(MACRO_RECEIPT)
        return result
    reviewed = task.approved
    if reviewed:
        # Never replay a reviewed step or split a request that is already in progress.
        nav.selected = task.choice.target
        nav.apply(task.frame,task.action,activate=True)
        task.approved = False
        task.action = task.frame = None
        parts = [prompt]
    else:
        # Keep a named browser attached to its destination before splitting on "and".
        planner = job["context"].get("desktop_planner") or job["model"]
        site = desktop_website(prompt, studio, planner, cancelled, guard)
        simple = open_website(nav, site or prompt) or nav.simple(prompt)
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
            stage(f"Working on part {index} of {len(parts)}")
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
            if len(parts)>1:
                log(f"Confirmed part {index} of {len(parts)}")
        except ValueError as exc:
            if len(parts)==1:
                raise
            raise ValueError(f"Completed {len(results)} of {len(parts)} parts. Part {index} stopped. {exc}") from exc
    return "\n".join(results)
