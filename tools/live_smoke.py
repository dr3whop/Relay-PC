"""Opt-in Windows exercise. Only the test process's native Batch code field may change."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import sys
from threading import Event
import time
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import live_desktop
import live_overlay
import test_relay
import window_control as windows
from noca_win.inputs import WindowsInput
from noca_win.native import _Point


MODEL = "qwen3.5-9b"
TITLE = "Relay practice form"
CODE = "R-728"
ASK = "Show me the center of the empty white Batch code input field."
ACT = "Click the empty Batch code field and type exactly R-728 once. Do not submit. Stop when R-728 is visible."


def require(ok, message):
    if not ok:
        raise ValueError(message)


class Board:
    """Tk owns the message loop. Only the GUI thread can ever modify the EDIT."""
    def __init__(self, root, api):
        import tkinter as tk
        self.root = root
        self.api = api
        self.closing = Event()
        self.sent = []
        self.guide = True
        self.marked = False
        self.pending = None
        root.title(TITLE)
        root.geometry("640x340")
        root.resizable(False, False)
        root.configure(bg="#edf3f8")
        root.protocol("WM_DELETE_WINDOW", self.closing.set)
        tk.Label(root, text="Batch code", font=("Segoe UI", -27, "bold"), fg="#112b43",
                 bg="#edf3f8").place(x=52, y=78)
        tk.Button(root, text="Stop", command=self.closing.set, font=("Segoe UI", -18),
                  takefocus=False).place(x=248, y=253, width=144, height=46)
        root.update()
        self.user = u = C.WinDLL("user32")
        bind = live_overlay._bind
        bind(u, "CreateWindowExW", W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD,
             C.c_int, C.c_int, C.c_int, C.c_int, W.HWND, W.HMENU, W.HINSTANCE, C.c_void_p)
        bind(u, "SendMessageW", C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
        bind(u, "GetWindowTextW", C.c_int, W.HWND, W.LPWSTR, C.c_int)
        bind(u, "GetFocus", W.HWND)
        bind(u, "SetFocus", W.HWND, W.HWND)
        bind(u, "IsChild", W.BOOL, W.HWND, W.HWND)
        # WS_EX_CLIENTEDGE, child, visible, auto horizontal scroll. No default action.
        self.field = u.CreateWindowExW(0x200, "EDIT", "", 0x50000080, 52, 134, 536, 72,
                                       root.winfo_id(), None, None, None)
        require(self.field, "Could not create the native practice field.")
        gdi = C.WinDLL("gdi32")
        bind(gdi, "CreateFontW", W.HFONT, *([C.c_int] * 5 + [W.DWORD] * 8 + [W.LPCWSTR]))
        self.font = gdi.CreateFontW(-31, 0, 0, 0, 500, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
        require(self.font, "Could not select the practice font.")
        u.SendMessageW(self.field, 0x30, self.font, 1)  # WM_SETFONT
        root.update()
        handle = api._root_handle(root.winfo_id())
        self.target = windows.target(api.window_snapshot(handle))
        require(self.target and self.target.pid == os.getpid() and self.target.title == TITLE,
                "Unable to identify this process's practice form.")
        self.verify()

    def verify(self, selected=None):
        require(not self.closing.is_set(), "Practice stopped.")
        require(selected is None or selected == self.target, "Unrecognized target.")
        windows.verify(self.api, self.target)
        require(self.user.IsChild(self.target.handle, self.field), "The practice field disappeared.")

    def read(self):
        self.verify()
        data = C.create_unicode_buffer(48)
        self.user.GetWindowTextW(self.field, data, len(data))
        return data.value

    def point(self, action):
        self.verify()
        require(action.get("action") == "click", "Only a click in Batch code is supported.")
        left, top, w, h = windows.client_rect(self.api, self.target.handle)
        dx, dy = windows.point_for(action, w, h)
        x, y = left + dx, top + dy
        fx, fy, fw, fh = windows.client_rect(self.api, self.field)
        require(fx + 3 <= x < fx + fw - 3 and fy + 3 <= y < fy + fh - 3
                and self.api._user32.WindowFromPoint(_Point(x, y)) == self.field,
                "Proposed point is outside the visible Batch code field.")

    def validate(self, action):
        self.verify()
        require(not self.guide and self.api.active_root_handle() == self.target.handle
                and not self.read(), "Expected the active practice form with an empty field.")
        if not self.sent:
            self.point(action)
        else:
            require(self.sent == ["click"] and action.get("action") == "type"
                    and action.get("text") == CODE
                    and windows.focused_control(self.api, self.target.handle) == self.field,
                    "Expected only the literal R-728 in the focused practice field.")

    def submit(self, records):
        """Replace the process-wide SendInput boundary with a private field operation."""
        action = self.pending
        require(action is not None and len(records) == (3 if not self.sent else 2 * len(CODE)),
                "Unexpected input batch.")
        completed = Event()
        accepted = []

        def perform():
            try:
                self.monitor.check()
                self.validate(action)
                if action["action"] == "click":
                    self.user.SetFocus(self.field)
                    require(self.user.GetFocus() == self.field, "The field did not receive focus.")
                else:
                    for character in CODE:
                        self.monitor.check()
                        self.verify()
                        require(self.user.GetFocus() == self.field
                                and self.api.active_root_handle() == self.target.handle,
                                "The field lost focus.")
                        self.user.SendMessageW(self.field, 0x102, ord(character), 1)  # WM_CHAR
                    require(self.read() == CODE, "The field readback did not match.")
                self.sent.append(action["action"])
                accepted.append(True)
            except Exception:
                self.closing.set()
            finally:
                completed.set()

        self.root.after(0, perform)
        if not completed.wait(2):
            self.closing.set()
        require(accepted, "Practice field refused the operation.")
        return len(records)


def _scripted(studio, stack):
    click = dict(action="click", x=500, y=500, explanation="The Batch code field.")
    ok = dict(status="ok", evidence="The practice field is visible.")
    replies = iter([click, click, ok, dict(action="type", text=CODE, explanation="Fill the field."), ok,
                    dict(action="done", explanation="The code is visible."),
                    dict(status="complete", evidence="The field contains R-728.")])

    def respond(*args, **kwargs):
        return {"content": json.dumps(next(replies))}, "stop"

    stack.enter_context(patch.object(live_desktop, "_loaded", return_value="practice-script"))
    stack.enter_context(patch.object(studio, "generate", respond))
    stack.enter_context(patch.object(studio, "http", side_effect=ValueError("Unexpected request.")))


def _restrict(board, stack):
    original_capture = windows._read_client
    original_apply = windows.apply_step
    original_watch = live_overlay.watch

    def only_board():
        board.verify()
        return [board.target]

    def capture(target, method):
        board.verify(target)
        return original_capture(target, method)

    @contextmanager
    def watch(target, stop):
        board.verify(target)
        with original_watch(target, stop) as monitor:
            board.monitor = monitor
            show = monitor.show

            def preview(action=None, *, guide=False):
                if guide:
                    require(board.guide and not board.marked, "Unexpected guide.")
                    board.point(action)
                show(action, guide=guide)
                if guide:
                    board.marked = True

            with patch.object(monitor, "show", preview):
                yield monitor

    def apply(target, frame, action, *args, **kwargs):
        board.verify(target)
        board.validate(action)
        board.pending = action.copy()
        try:
            return original_apply(target, frame, action, *args, **kwargs)
        finally:
            board.pending = None

    stack.enter_context(patch.object(windows, "list_windows", only_board))
    stack.enter_context(patch.object(windows, "_read_client", capture))
    stack.enter_context(patch.object(windows, "apply_step", apply))
    stack.enter_context(patch.object(live_overlay, "watch", watch))
    stack.enter_context(patch.object(WindowsInput, "submit_batch", lambda device, records: board.submit(records)))


def trial(board, scripted):
    with ExitStack() as stack:
        _restrict(board, stack)
        app = test_relay.HTTPTests()
        stack.callback(app.doCleanups)
        # Use the temporary profile only. HTTPTests.setUp would open another server.
        test_relay.Base.setUp(app)
        core = app.r
        core.studio.port = 1234
        token = core.login("desktop", core.pin)["token"]

        def post(name, **data):
            session = core.auth("desktop", token)
            require(session, "Practice session expired.")
            return core.dispatch(name, data, "desktop", session)

        if scripted:
            _scripted(core.studio, stack)
        else:
            require(live_desktop._loaded(core.studio, MODEL) == MODEL,
                    "Load the local Qwen3.5 9B vision instance on port 1234.")
        core.persist("model", MODEL)
        core.persist("vision_model", MODEL)
        core.start()
        for guide in (True, False):
            board.guide = guide
            mode = "Guide" if guide else "Act"
            window, = post("desktop_windows")["windows"]
            started = time.monotonic()
            job = post("submit", mode="desktop", desktopAuto="live", desktopLive=True,
                       desktopGuide=guide, desktopEpoch=core.desktop_epoch,
                       window=window["id"], prompt=ASK if guide else ACT)
            last = None
            while True:
                state = post("progress", id=job["id"])
                if state["state"] not in ("queued", "running"):
                    break
                if state["stage"] != last:
                    last = state["stage"]
                    print(mode, last, flush=True)
                if board.closing.wait(.1) or time.monotonic() - started > 180:
                    board.closing.set()
                    post("action", id=job["id"], action="cancel")
                    raise RuntimeError("Practice closed or timed out.")
            if state["state"] != "done":
                detail = core.job(job["id"]).get("error") or ""
                if state["state"] == "cancelled" and getattr(board, "monitor", None):
                    detail = ("Input takeover." if board.monitor.activity.is_set() else
                              board.monitor.reason if board.monitor.failed.is_set() else "Stop requested.")
                raise RuntimeError(f"{mode} {state['state']} {detail}")
            if guide:
                require(board.marked and not board.sent and not board.read(), "Guide did not locate the empty field.")
                for _ in range(50):
                    with core.lock:
                        if core.running is None:
                            break
                    time.sleep(.02)
            else:
                require(board.sent == ["click", "type"] and board.read() == CODE, "No verified field readback.")
            print(mode, "verified", round(time.monotonic() - started, 2), "s", flush=True)
        print("Scripted" if scripted else MODEL, "verified R-728 in the test EDIT. No global input or submission.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", required=True)
    parser.add_argument("--scripted", action="store_true")
    options = parser.parse_args()
    if sys.platform != "win32":
        parser.error("Windows is required.")
    import tkinter as tk
    sys.stdout.reconfigure(encoding="utf-8")
    api = windows.native()
    root = tk.Tk()
    board = None
    try:
        board = Board(root, api)
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(trial, board, options.scripted)
            def poll():
                if job.done():
                    root.quit()
                else:
                    root.after(50, poll)
            try:
                poll()
                root.mainloop()
                job.result()
            finally:
                board.closing.set()
    finally:
        root.destroy()
        if board is not None:
            api._gdi32.DeleteObject(board.font)


if __name__ == "__main__":
    main()
