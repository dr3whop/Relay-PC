# Live Desktop for Windows

## Start normally

Use `Start.cmd` or the configured `Start with Qwen.cmd`. After an update, stop
the previous instance and restart once. Open the PC page and reload it to
pick up the new controls. **Personal → Live Desktop** is in the mode menu.
The **Read exact text** shortcut appears with one image in a fresh Chat.
The separate preview is optional.

## Talk with Relay

On the PC in **Personal**, choose **Desktop** or **Live Desktop** and select a window or the entire desktop. In Live Desktop choose **Guide me** or **Act for me**. Turn on **Talk with Relay** before you send the task, then allow microphone access if the browser asks. This choice lasts for one task, even if you have saved desktop access for the chat.

Keep the Relay page open. It can listen while another app is in front. Speak in short English phrases, one at a time, then leave a brief silence. The progress panel shows what Relay heard and its reply. Wait until it finishes speaking before you ask another question. Speech takes a few seconds to recognize and play. Sometimes a quick task finishes before a reply is ready.

| Say | What happens |
| --- | --- |
| “What are you doing?” or “What's next?” | Relay describes progress or the next check. |
| “How do bookmarks work?” then “What's the shortcut to make one?” | The loaded local model can answer short questions using recent conversation and task context. If it is busy you may hear a progress update. |
| “Pause” and “Resume” | Hold work at a checkpoint and continue after rechecking permission. An input already sent cannot be undone. If the mic disconnects during a regular Desktop pause, use **Resume task**. |
| “Stop” | Cancel the task using its existing stop behavior. For immediate interruption use **Stop** or the applicable takeover shortcut. |

Conversation cannot approve a pending action, change permissions or give the model new desktop instructions. Use **End conversation** to stop voice without cancelling work. In Live Desktop, moving the mouse or typing ends the task. Use voice to pause and resume there. Ctrl+Shift+F8 stops automatic Desktop or Live Desktop control.

Speech stays on the PC. Nearby people can give commands and hear replies. Relay ignores microphone audio during playback to avoid hearing itself. The microphone turns off when the job ends, waits for approval, loses its connection, reaches the 45-minute voice limit or you leave the chat. Relay does not save voice turns to the chat. Dictation remains separate and still lets you review a draft. When testing, check the browser mic indicator, try a follow-up question while another app is in front, and confirm that a finished task stops playback and listening.

## Playing 2048 by voice

1. Open [2048](https://play2048.co/) in its own Firefox window. Keep the entire grid visible and leave the game tab selected. Open Relay in a different window.
2. In **Personal → Live Desktop**, choose the Firefox window and **Act for me**. Type or dictate **Play 2048 in Firefox until game over**. If you want to speak during play, turn on **Talk with Relay** before **Start control**. Allow microphone access when prompted. Leave the Relay page open.
3. Watch the badge for the next arrow, moves and highest tile. Say **pause**, **resume**, **stop**, **status** or **why**. Try **move left**, **right**, **up** or **down** to request one legal move. When paused, say **resume** to apply a direction. The latest direction replaces any waiting one. Points from merges count only the moves played during this request.
4. For immediate takeover move the mouse, press a key or use **Ctrl+Shift+F8**. Speech recognition takes time and can miss words. The game ends at a winning 2048 tile or when no moves remain. Relay leaves the result visible. A change of focus, an unclear board or the 45-minute limit can stop play earlier. Check the screen before making a fresh request.

Game directions require a confirmed board. Progress, including some move explanations, stays in the chat. For different desktop work, stop the game and start a new task.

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

## Entire desktop and Notepad

Choose **Entire desktop** in Live Desktop for one task across apps. Guide me
can mark a visible item without clicking or changing focus. Act for me can
bring a named app forward and switch between eligible windows. After eight
visual steps, it checks the result. If work remains and the screen shows
progress, it can take four more steps at a time, up to sixteen. A command
that only opens or switches apps has an eight-action limit.
Keep private material off screen. Use **Stop** or **Ctrl+Shift+F8**
to end the task. Moving the mouse or pressing a key also signals takeover.
Check the last step before starting again. A stop cannot undo an input
already sent to Windows.

1. In [Desktop.offer and start](../desktop.py), issue and consume a separate
   one-use desktop token for the signed-in Personal PC. [Relay.submit and
   desktop_step](../relay.py) check scope, owner and epoch before dispatch
   and input. The ordinary Desktop grants remain separate. Guide has no
   input route. Old, missing and reused grants fail.
2. In [live_desktop.run](../live_desktop.py) reuse the existing enumerated
   Windows targets, [Navigator](../desktop_navigation.py), per-window target
   checks and local GGUF model. A named window is inspected directly when
   unambiguous. A desktop overview uses [Pillow ImageGrab](https://pillow.readthedocs.io/en/stable/reference/ImageGrab.html)
   across monitors. A global point can only guide. Act switches to a verified
   window and rechecks a new local frame before sending any input. One
   [listener](LIVE_OVERLAY.md) spans every switch. Never replay an old click.
   For a primary-screen or default taskbar request, crop the primary screen and
   map its result back into virtual desktop coordinates. Reject changed layouts.
   Guide retries a malformed model reply at most once on the same frame.
3. For Windows Notepad, check focus, exact click target and emptiness on
   [Rich Edit controls](https://learn.microsoft.com/en-us/windows/win32/controls/about-rich-edit-controls)
   before entry and verify the value afterwards. Only accept an automatic
   first-line title when the original identity and the edit readback agree.
   For a focused Notepad entry, [desktop_model.propose](../desktop_model.py)
   accepts only literal text or a stop. After a verified entry in a single
   target, check the outcome on a fresh frame. An off-screen point stops
   the task. Maximize the editor and check its contents before retrying.
4. In [desktop_apps.matches](../desktop_apps.py), identify Calculator in a shared
   Windows frame through [child windows](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-enumchildwindows)
   and the [process application ID](https://learn.microsoft.com/en-us/windows/win32/api/appmodel/nf-appmodel-getapplicationusermodelid).
   Reject mixed or changing owners. Ignore quoted literals when resolving app names.
   For a blocked [foreground request](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setforegroundwindow),
   [window_control.activate](../window_control.py) can request
   [UI Automation focus](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomationelement-setfocus)
   on the same verified window once. Recheck cancellation and identity. Stop
   if Windows does not confirm the target. Do not send a shortcut to force focus.
5. Run the Live Desktop simulations, `tests.test_hosted_apps` and Check.cmd. On an empty Notepad tab
   try Guide, Stop, Ctrl+Shift+F8 and one explicit short text entry. Verify
   the document after each run. Repeat a switch across two disposable apps.
   No new package or schema. For rollback stop Relay, restore the previous
   matched backend, web files and manifest, and restart with the saved data.

## Single window design

Ask “Show me the Ready button” or “Click Ready” on a local practice window.
Guide highlights a point without clicking. Act is a separate explicit request.
Moving the mouse, pressing a key, Stop or Ctrl+Shift+F8 must prevent further inputs.
Relay looks at fresh window captures for each step. It uses short microphone
recordings only for requested dictation or [optional desktop conversation](#talk-with-relay). Check the dictation draft before sending.
Never save frames, device events or an automatic Live permission. Ordinary job
text, model ID and action summaries stay in the PC chat.

1. Reuse [Relay.submit and desktop_step](../relay.py), [Desktop.start](../desktop.py),
   the per-session window token, project boundaries and the GPU queue. Add
   desktopAuto=live, desktopLive, desktopGuide and a matching desktopEpoch.
   Validate all flags before any permission change. Consume the chosen window once.
   Never widen a single-window task, remember Live access or resume after restart.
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
   Refuse Enter, Space and repeated identical actions. Use `_Progress` in
   [live_desktop.py](../live_desktop.py) to track coarse screen changes for
   the current task. At steps 8 and 12, require a separate result check
   identifying unfinished work and a new view on the latest step and at
   least one other of the last four. Stop at 16 even if work remains.
   Retry a rejected proposal or a known pre-input pointer change from a
   fresh observation, at most twice consecutively and five times overall.
   Stop on takeover, ambiguous input delivery or an unsafe target.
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
