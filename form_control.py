"""A draft-only adapter for Relay's local print form.

The host owns the tab registry. Issue a random page ID on each document load
and bind it to the signed-in PC session and the exact local route. Never take a
window identity, page registration, grant or source text from the page.

Bind once in Relay.desktop_step under the existing Desktop grant. An adapter
must independently check the foreground window, local document and controls.
Use run for a synchronous driver or advance for one fresh observation at a
time. Never fall through to model input for this command, including on failure.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
import time

from desk import check
from window_control import Target


FIELDS = ("Part", "Planned_g", "Used_g")
# No form owner, submit control, script, external references or action URL.
MARKUP = """<section aria-label="Print draft">
<label>Part <input id="Part" type="text" autocomplete="off" maxlength="64"></label>
<label>Planned grams <input id="Planned_g" type="text" autocomplete="off" maxlength="6"></label>
<label>Used grams <input id="Used_g" type="text" autocomplete="off" maxlength="6"></label>
</section>"""
_PREFIX = re.compile(r"fill\s+local\s+print\s+form\b", re.I | re.ASCII)
_COMMAND = re.compile(
    r"fill +local +print +form: *Part=([A-Za-z0-9][A-Za-z0-9 _-]{0,63}); *"
    r"Planned_g=(0|[1-9][0-9]{0,5}); *Used_g=(0|[1-9][0-9]{0,5})", re.I | re.ASCII)
_ACCESS = "Use the signed-in PC's current Desktop permission for this chat."
_CHANGED = "The print request, access or target changed. Check the draft and start a new request."
_WINDOW = "Return to the original local print tab. Check its window, focus and controls."
_UNKNOWN = "A field update could not be verified. Check the draft before starting a new request."


@dataclass(frozen=True)
class Control:
    name: str
    value: str
    kind: str
    visible: bool
    editable: bool


@dataclass(frozen=True)
class View:
    # Actor comes from the authenticated request, target from the OS. A local
    # page must be the original registered document, never just a title match.
    actor: str
    target: Target
    page_id: str
    controls: tuple[Control, ...]
    local: bool
    visible: bool
    focused: bool
    can_submit: bool
    submitted: bool


@dataclass(frozen=True)
class Change:
    name: str
    value: str


@dataclass(frozen=True)
class PasteField:
    control: int
    value: str
    start: int
    end: int


def _windows_lines(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


def paste_field(text, *, observe, paste, guard, commit, clipboard_version=lambda: None, remember=None):
    """Paste once into a checked field and verify its complete value independently.

    The driver reports the selection as UTF-16 offsets into its observed value.
    With text=None, paste the clipboard as-is. Supplied text replaces the clipboard.
    """
    from pdf_copy import MAX_CLIPBOARD_BYTES, read_clipboard_text, write_clipboard_text

    guard()
    from_clipboard = text is None
    if from_clipboard:
        text = read_clipboard_text()
        check(text, "The clipboard has no text to paste.")
    else:
        check(text, "Include the text to paste after Paste text:.")
    guard()
    before = observe()
    value = before.value.encode("utf-16-le")
    start, end = 2 * before.start, 2 * before.end
    check(0 <= start <= end <= len(value), "The selection could not be read. No paste sent.")
    try:
        expected = value[:start].decode("utf-16-le") + text + value[end:].decode("utf-16-le")
    except UnicodeDecodeError:
        raise ValueError("The selection could not be read. No paste sent.") from None
    check(len(_windows_lines(expected).replace("\n", "\r\n").encode("utf-16-le")) // 2
          <= MAX_CLIPBOARD_BYTES, "The resulting field would be too large to verify.")
    guard()
    if not from_clipboard:
        write_clipboard_text(text)
        guard()
    version = clipboard_version()
    changed = "The clipboard changed. No paste sent."
    check(read_clipboard_text() == text and clipboard_version() == version, changed)

    def send():
        check(observe() == before, "The field or selection changed. No paste sent.")
        guard()
        check(clipboard_version() == version, changed)
        paste(before.control)

    commit(send)
    guard()
    after = observe()
    check(after.control == before.control and _windows_lines(after.value) == _windows_lines(expected),
          "The paste could not be verified. Check the field before trying again.")
    if remember is not None:
        remember(text)


def read_window_context(target, guard):
    """Read the approved foreground window title and a bounded selection for draft review."""
    from noca_win.uia import selected_text

    guard()
    text = selected_text(target.pid, guard)
    guard()
    return target.name + ("\n" + text if text else ""), bool(text)


def parse(prompt):
    """None for unrelated tasks. Invalid local form commands must stop here."""
    if not isinstance(prompt, str) or not _PREFIX.match(prompt.lstrip()):
        return None
    match = _COMMAND.fullmatch(prompt)
    check(match and match[1] == match[1].strip(),
          "Use Fill local print form: Part=Parts tray; Planned_g=240; Used_g=306")
    return match.groups()


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS print_form_operations (
        job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
        binding TEXT NOT NULL, checked INTEGER NOT NULL CHECK(checked BETWEEN 0 AND 3),
        expected TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('prepared','pending','verified')),
        CHECK ((checked=3) = (state='verified')))""")


def _source(core, job, target, page_id):
    """Re-read authorization and source under Relay's lock, including on retry."""
    jid = job["id"]
    current = core.job(jid)
    actor, topic = current["actor"], current["topic"]
    task = core.desktop.tasks.get(jid)
    check(not core.offline and actor and topic and current["project"] == "owner"
          and current["origin"] == current["mode"] == "desktop"
          and current["state"] == "running" and core.running == jid and not core.stopping.is_set()
          and core.desktop_session(actor) and task and task.automatic is True
          and task.expires > time.monotonic(), _ACCESS)
    choice = task.choice
    check(choice.owner == actor and choice.topic == topic and choice.token
          and core.desktop.grants.get((actor, topic)) is choice
          and (choice.entire is True or choice.target == target), _ACCESS)
    check(type(target) is Target and target.app.lower() in
          {"firefox.exe", "chrome.exe", "msedge.exe", "brave.exe", "vivaldi.exe"}
          and target.title and all(type(n) is int and n > 0 for n in (target.handle, target.pid, target.generation))
          and isinstance(page_id, str) and re.fullmatch("[0-9a-f]{32}", page_id), _WINDOW)
    selection = core.one("SELECT project,version FROM project_selections WHERE actor=?", actor)
    check(selection.get("project", "owner") == "owner", _ACCESS)
    meta = current["context"]
    check(not current["files"] and meta.get("owner") == actor and not meta.get("links")
          and "branch" not in meta and not meta.get("offline")
          and all(job.get(k) == current[k] for k in ("prompt", "actor", "topic", "project", "origin", "mode")),
          _CHANGED)
    values = parse(current["prompt"])
    check(values, _CHANGED)
    # Do not duplicate raw prompts, window titles, page IDs or live grants in the receipt.
    key = [jid, actor, topic, current["prompt"], selection.get("version", 0), choice.token, choice.entire,
           target.handle, target.pid, target.generation, target.app, target.title, page_id]
    return _digest(key), values


def _digest(values):
    return sha256(json.dumps(values).encode()).hexdigest()


def _receipt(core, jid, binding):
    op = core.one("SELECT * FROM print_form_operations WHERE job_id=?", jid)
    check(op and op["binding"] == binding, _CHANGED)
    return op


def bind(core, job, target, page_id):
    """Reserve the original job, grant, document and exact source before any input."""
    with core.lock:
        binding, _ = _source(core, job, target, page_id)
        core.sql("""INSERT INTO print_form_operations VALUES(?,?,0,'','prepared')
                    ON CONFLICT(job_id) DO NOTHING""", job["id"], binding)
        _receipt(core, job["id"], binding)


def _values(view, actor, target, page_id):
    check(type(view) is View and view.actor == actor and view.target == target and view.page_id == page_id
          and view.local is True and view.visible is True and view.focused is True
          and view.can_submit is False and view.submitted is False
          and type(view.controls) is tuple and len(view.controls) == len(FIELDS), _WINDOW)
    for control, name in zip(view.controls, FIELDS):
        check(type(control) is Control and control.name == name and control.kind == "text"
              and control.visible is True and control.editable is True and type(control.value) is str, _WINDOW)
    return tuple(control.value for control in view.controls)


def advance(core, job, target, page_id, view, *, guard):
    """Return one named text assignment, or None after independent readback.

    Only for a registered local tab with a fresh snapshot. A pending assignment
    can be reconciled by observing its value but is never dispatched twice.
    """
    with core.lock:
        guard()
        binding, wanted = _source(core, job, target, page_id)
        jid = job["id"]
        op = _receipt(core, jid, binding)
        actual = _values(view, job["actor"], target, page_id)
        n, state = op["checked"], op["state"]
        if state == "pending":
            # Check every value against the predicted state, including any
            # previously filled field to the right of the one we just edited.
            check(_digest(actual) == op["expected"], _UNKNOWN)
        check(actual[:n] == wanted[:n] and all(a in ("", w) for a, w in zip(actual, wanted)),
              "The draft has changed. Relay will not overwrite existing values.")
        if state == "verified":
            return None
        index = next((i for i, value in enumerate(actual) if not value), len(FIELDS))
        done = index == len(FIELDS)
        expected = actual if done else actual[:index] + (wanted[index],) + actual[index + 1:]
        # Relay uses SQLite autocommit. A pending claim must survive a lost
        # response, cancellation or application exit before any field changes.
        guard()
        check(not core.db.in_transaction, "A durable draft receipt is required.")
        changed = core.sql("""UPDATE print_form_operations SET checked=?,state=?,expected=?
                              WHERE job_id=? AND binding=? AND checked=? AND state=?""",
                           index, "verified" if done else "pending", _digest(expected), jid, binding, n, state)
        check(changed.rowcount == 1, _UNKNOWN)
        return None if done else Change(FIELDS[index], wanted[index])


def run(core, job, target, page_id, driver, *, guard, commit, stage):
    """Synchronous adapter. Use the same guard/commit as Relay.desktop_step.

    Switch to the bound window once, if requested, before calling run. Never
    steal focus back after takeover. observe must read the actual controls.
    set_if_unchanged must compare the complete view again in the local tab at
    the instant of mutation, then assign only the named blank input's value.
    No Enter, click, event dispatch, form submission or generic input fallback.
    Keep that operation bounded and local. Never await an HTTP call under
    Relay's lock. A browser polling the host uses advance directly instead.
    """
    for _ in range(len(FIELDS) + 1):
        guard()
        with core.lock:
            binding, _ = _source(core, job, target, page_id)
            _receipt(core, job["id"], binding)
        stage("Checking the local print draft")
        guard()
        view = driver.observe()

        def apply():
            change = advance(core, job, target, page_id, view, guard=guard)
            if change is None:
                return True
            guard()
            driver.set_if_unchanged(view, change)
            return False

        if commit(apply):
            guard()
            return "Verified all three fields in the local print draft. Nothing was submitted."
    raise ValueError(_UNKNOWN)
