# Local Guide and Act exercise

**Historical live harness.** The model-bound command below targets the earlier Qwen3.5 9B configuration. Use the scripted variant for a deterministic rehearsal. Current live coverage requires a model and receipt from the [current setup](MODEL_STATUS.md).

[Live Desktop](LIVE_DESKTOP.md) · [Desktop control](BUILD.md#issue-7)

## Plan

1. Reuse `test_relay.HTTPTests` with only `Base.setUp` and a disposable profile. Call `Relay.login`, `auth` and `dispatch` directly. The full HTTP fixture would start another server. The proposed [tools/live_smoke.py](../tools/live_smoke.py) creates one synthetic form in the test process and offers only that verified target to the window picker. Never read or move the owner's data.
2. On an unlocked Windows desktop, use the existing [Tkinter](https://docs.python.org/3/library/tkinter.html) installation and a [native EDIT control](https://learn.microsoft.com/en-us/windows/win32/controls/about-edit-controls). Use the real overlay, native client capture, independent stop key, focus checks and [Win32 readback](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getwindowtextw). An inactive desktop cannot exercise the interactive foreground checks. Keep the cursor still and avoid global input by replacing the last `WindowsInput.submit_batch` boundary with focus and character messages bound to the tool's own control. Recheck process, target, client rectangle, field hit, focus and exact literal before any effect. There is no submission control.
3. First Guide must highlight inside the empty field and leave it unchanged. A fresh Act grant must focus the field, enter exactly `R-728` once and verify the result. Include a deterministic rehearsal with fixed model replies. Real inference requires Qwen3.5 9B with vision already loaded locally on port 1234. No model change, token or external service is needed. Both runs close the test form, clear the temporary profile and leave the model loaded.
4. From the code root run `python -E -s -B -m tools.live_smoke --run --scripted`, then `python -E -s -B -m tools.live_smoke --run`. Allow the test window to stay visible. Esc, Stop, close, Ctrl+Shift+F8 or physical takeover should prevent further steps. Mouse movement alone should let the task continue. A missing field, wrong target, duplicate, unexpected input, timeout or failed readback must stop the test. Inspect the result before starting a fresh run. Revert this tool and its allowlist entry to roll back. No installed change or database migration.

## Evidence boundary

This exercise verifies window selection, local step handling and readback. It does not test global SendInput delivery, a hardware interrupt, complete network isolation or an arbitrary third-party application. Report scripted and model results separately.

## Windows results

On December 23, 2026 the scripted test passed. One Qwen run stopped on user activity. In a later run the model tried to click the same field twice. The duplicate guard stopped the second click. A synthetic replay completed successfully, which narrowed the problem to the information available after the native click.

The next build checks Windows focus against the clicked child and omits numbered click suggestions once focus is confirmed. In a fresh Qwen3.5 9B exercise, Guide pointed inside the empty field. Act focused it, entered `R-728` once and verified it by reading back the text. No other field received input. The test kept the private field adapter for both runs.
