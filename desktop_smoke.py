"""Run desktop_smoke.py --e2e for a sandboxed subsystem smoke test.

For the opt-in Windows practice board, run desktop_smoke.py --run [--mirror]
[--force-recovery] on an unlocked PC.

Leave the mouse and keyboard free. Ctrl+Shift+F8 or closing the board stops
the run. Only this temporary board is exposed to the local Desktop planner.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import os
import sys
from threading import Event
import time
from unittest.mock import patch

import desktop_apps
import window_control as windows


TITLE = "Relay practice board"
PROMPT = "Mark me as available for work on the Relay practice board."
MODEL = "qwen4-35b-a3b-uncensored-heretic-v3"


def run_trial(board, closing, ready):
    from test_relay import HTTPTests

    def deny(*args, **kwargs):
        raise ValueError("The smoke test allows only clicks in its own practice board.")

    capture, apply_step, read_client = windows.capture, windows.apply_step, windows._read_client
    force_recovery = "--force-recovery" in sys.argv
    actions, recovered = [], []

    def read(selected, method):
        check(selected)
        if force_recovery and actions and method == "print":
            raise windows.CaptureError("Simulated missing PrintWindow frame")
        result = read_client(selected, method)
        if method == "graphics":
            recovered.append(True)
        return result

    def check(selected):
        if closing.is_set() or selected != board:
            deny()

    def observe(selected, **options):
        check(selected)
        return capture(selected, **options)

    def click(selected, frame, action, *args, **kwargs):
        check(selected)
        if action["action"] != "click":
            deny()
        print("Board click",action["x"],action["y"],"controls",frame.controls,flush=True)
        result = apply_step(selected, frame, action, *args, **kwargs)
        actions.append(action)
        return result

    def board_only():
        check(windows.target(windows.native().window_snapshot(board.handle)))
        return [board]

    with ExitStack() as stack:
        stack.enter_context(patch.object(desktop_apps, "catalog", lambda: []))
        stack.enter_context(patch.object(desktop_apps, "launch", deny))
        stack.enter_context(patch.object(windows, "desktop_windows", board_only))
        stack.enter_context(patch.object(windows, "_read_client", read))
        stack.enter_context(patch.object(windows, "capture", observe))
        stack.enter_context(patch.object(windows, "apply_step", click))
        app = HTTPTests()
        stack.callback(app.doCleanups)
        app.setUp()

        def post(route, **body):
            status, result = app.post(route, body, app.pc)
            if status != 200:
                raise RuntimeError(result.get("error", route))
            return result

        post("configure", model=MODEL, vision_model="")
        job = post("submit", mode="desktop", desktopScope="entire", desktopAuto=True, prompt=PROMPT)
        app.r.start()
        deadline = time.monotonic() + 240
        last = None
        while True:
            progress = post("progress", id=job["id"])
            if progress["state"] not in ("running", "queued"):
                break
            if progress["stage"] != last:
                last = progress["stage"]
                print(last, flush=True)
            if closing.is_set() or time.monotonic() > deadline:
                post("action", id=job["id"], action="cancel")
                raise RuntimeError("Practice board closed or test timed out.")
            closing.wait(.25)
        result = post("thread", topic=job["topic"])["messages"][-1]
        print(*result["events"], result["answer"] or result["error"], sep="\n")
        if result["state"] != "done" or not ready.is_set():
            raise RuntimeError("The planner did not finish both board actions.")
        if force_recovery:
            if not recovered or len(actions)!=2:
                raise RuntimeError("Expected graphics fallback and exactly two submitted clicks.")
            print("Verified graphics recovery without duplicate clicks.")
        print("Verified the practice board reached Ready.")


def main():
    if sys.argv[1:] == ["--e2e"]:
        import unittest

        suite = unittest.defaultTestLoader.loadTestsFromName("tests.test_smoke_e2e")
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        raise SystemExit(0 if result.wasSuccessful() else 1)

    if sys.platform != "win32" or sys.argv[1:2]!=["--run"] or set(sys.argv[2:])-{"--mirror","--force-recovery"}:
        raise SystemExit(__doc__)
    sys.stdout.reconfigure(encoding="utf-8")
    import tkinter as tk
    api = windows.native()
    closing, ready = Event(), Event()
    root = tk.Tk()
    root.title(TITLE)
    root.geometry("560x320")
    root.resizable(False, False)
    root.protocol("WM_DELETE_WINDOW", closing.set)
    label = tk.Label(root, text="Status: Offline", font=("Segoe UI", -32, "bold"))
    label.place(relx=.5, rely=.23, anchor="center")

    def confirm(status):
        left.destroy()
        right.destroy()
        label.configure(text="Status: " + status, fg="darkgreen")
        if status == "Ready":
            ready.set()

    def request(status):
        print("Proposed board status",status,flush=True)
        label.configure(text="Change status to " + status + "?")
        left.configure(text="Confirm", command=lambda:confirm(status))
        right.configure(text="Cancel", command=choices)
        left.place_configure(rely=.72)
        right.place_configure(rely=.72)

    def choices():
        label.configure(text="Status: Offline")
        left.configure(text="Away", command=lambda:request("Away"))
        right.configure(text="Ready", command=lambda:request("Ready"))
        x = .73 if "--mirror" in sys.argv else .27
        left.place(relx=x, rely=.55, width=220, height=86, anchor="center")
        right.place(relx=1-x, rely=.55, width=220, height=86, anchor="center")

    left = tk.Button(root, font=("Segoe UI", -26))
    right = tk.Button(root, font=("Segoe UI", -26))
    choices()
    root.update()
    handle = api._root_handle(root.winfo_id())
    board = windows.target(api.window_snapshot(handle))
    if not board or board.pid != os.getpid() or board.title != TITLE:
        root.destroy()
        raise RuntimeError("Could not identify this process's practice board.")
    with ThreadPoolExecutor(max_workers=1) as pool:
        trial = pool.submit(run_trial, board, closing, ready)

        def poll():
            if trial.done():
                root.quit()
            else:
                root.after(100, poll)

        try:
            poll()
            root.mainloop()
            trial.result()
        finally:
            closing.set()
            root.destroy()


if __name__ == "__main__":
    main()
