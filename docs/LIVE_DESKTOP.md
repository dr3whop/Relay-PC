# Live Desktop for Windows

## Start normally

Use `Start.cmd` or the configured `Start with Qwen.cmd`. After an update, stop
the previous instance and restart once. Open the PC page and reload it to
pick up the new controls. **Personal → Live Desktop** is in the mode menu.
The **Read exact text** shortcut appears with one image in a fresh Chat.
The separate preview is optional.

## Try the preview

Stop the running copy with Ctrl+C after its jobs finish. Open **Start Live Preview.cmd**
in the prepared checkout. It uses the existing Python environment and the same
loopback port as Relay. If the port is busy, it stops. The preview keeps its own
database and files in `%LOCALAPPDATA%\RelayDevelopment\LivePreview\RelayPC`.
It does not import existing chats, pairing codes, scheduled work or permissions.
The browser origin is shared. Save unsent drafts and use a separate browser
profile if you want separate browser storage.

Keep the LM Studio server local with a vision model loaded. Select Qwen3.5 9B in
Settings if prompted. In **Personal → Live Desktop**, select one uncovered
window and check **Guide me** first. In **Chat**, attach one screenshot and
select **Read exact text** to prepare a transcription. Stop the preview before
using the usual launcher again.

The [preview launcher](../Start%20Live%20Preview.cmd) passes only
`--live-preview` to [relay.startup_home](../relay.py). Resolve a fixed folder
under the Windows user profile. Refuse extra arguments or a missing absolute
profile path. Preserve the standard startup path for ordinary launchers.
Verify the two paths using the preview regression and try starting while the
regular port is occupied. No second service or package download should start.
To roll back, close the preview and keep its files separate.

## Scope and design

Ask “Show me the Ready button” or “Click Ready” on a local practice window.
Guide highlights a point without clicking. Act is a separate explicit request.
Moving the mouse, pressing a key, Stop or Ctrl+Shift+F8 must prevent further inputs.
Relay looks at fresh window captures for each step. It uses short microphone
recordings only when you request dictation. Check the draft before sending.
Never save frames, device events or an automatic Live permission. Ordinary job
text, model ID and action summaries stay in the PC chat.

1. Reuse [Relay.submit and desktop_step](../relay.py), [Desktop.start](../desktop.py),
   the per-session window token, project boundaries and the GPU queue. Add
   desktopAuto=live, desktopLive, desktopGuide and a matching desktopEpoch.
   Validate all flags before any permission change. Consume the chosen window once.
   Never widen a task to the whole desktop, remember access or resume after restart.
   Store mode flags in job context. Check that the stored flags agree with
   the active task at every input. Reject a busy queue, a paused GPU or a
   start delayed more than five seconds. Select the window again after
   a rejected request. No table migration.
2. Before collecting pixels, require a loaded local GGUF vision instance through
   [LM Studio's local catalog](https://lmstudio.ai/docs/developer/rest/list).
   Keep normal Desktop permissions and the separate restricted offline profile.
   [Studio.http](../model.py) uses loopback. Use the existing local speech services.
   A disconnected PC can run with installed assets. This does not isolate unrelated
   applications or verify network behavior of the entire Windows session.
3. Add [a bounded runner](../live_desktop.py) under the independent
   [emergency shortcut](../desktop_stop.py) and the [overlay](LIVE_OVERLAY.md).
   Use [desktop_model.propose](../desktop_model.py) and
   [desktop_plan.check_target and check_result](../desktop_plan.py) with
   [window_control.capture and apply_step](../window_control.py).
   Limit Act to eight inputs. Refuse Enter, Space and repeated identical actions.
   Type only a literal from the request immediately after a click. For standard
   Win32 Edit fields, compare the last click with Windows focus in
   `live_desktop._focused_edit`. On a match, tell the next proposal that
   the click already focused the field and omit the numbered click prompt.
   Do not infer its contents or authorize typing from that hint. Before
   typing, require the clicked child and focus to match again, check for
   an empty value, then compare the literal with a bounded
   [WM_GETTEXT](https://learn.microsoft.com/en-us/windows/win32/winmsg/wm-gettext)
   readback. Custom surfaces use the visual check. A bad proposal, changed window or target, lost focus, stale evidence, revoked
   session, ambiguous result or repeated input ends the run. Start a fresh request
   after checking the actual window. Never replay an uncertain change.
4. Connect the [PC controls](LIVE_UI.md) and the [OCR shortcut](OCR_READING.md).
   Test Windows OCR and local models
   separately on [fixed samples](VISION_TRIALS.md) before changing model roles.
   Use [Meta's Glimmer GGUF](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-GGUF/tree/main)
   and the [Qwen vision pair](LOCAL_STACK.md). Keep the private reports outside Git.

## Proof and rollback

Run `.\.venv\Scripts\python.exe -E -s -B -m unittest tests.test_live_desktop -v`
and `Check.cmd --no-pause`. Check Guide with a hostile proposed input, expired
tokens, cancellation before commit, an incorrect field and a contradictory readback.
On an unlocked PC use the [disposable practice form](LIVE_SMOKE.md). Verify no submit, stop on
takeover and retry from the observed state. Test voice separately. Keep broad
application coverage, continuous streaming and full network isolation pending
until measured. No dependency upgrade. To roll back stop the job and return
to ordinary Desktop or restore the prior stopped source and web assets together.
Preserve newer data and follow [recovery](RELEASES.md#back-up-and-recover).
