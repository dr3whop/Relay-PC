# Live Desktop on this PC

[Desktop control](BUILD.md#issue-7) · [Voice](BUILD.md#issue-13) · [Checkpoint](STATUS.md#implementation-checkpoint)

## Design and scope

From **Run a PC task** or the mode menu, choose **Live Desktop** on the PC. Select one practice window. Type “Show me the quantity field” or select the microphone, speak and choose **Stop** to transcribe. Review the text and choose **Start guide** to see where to click. Pressing Enter in the prompt focuses the start button. **Act for me** and **Start control** permit input in the selected window for one task. Keep passwords and sensitive information out of view.

Leave the mouse and keyboard still while Relay works. Move the mouse, type, press **Ctrl+Shift+F8** or choose **Stop** to interrupt. Check whether the last action already reached the app before continuing. **Stop & dictate** ends the task before opening the microphone. If moving the mouse stopped the job first, use **Dictate next**. Edit the new instruction, choose the window again and check the action before starting. A new window selection always starts in **Guide me**.

The existing [composer](../web/app.js) uses `chooseMode`, `pickDesktop`, `renderComposer` and `submit`. [Local dictation](../web/dictation.js) uses `setupDictation`, [MediaRecorder](https://developer.mozilla.org/en-US/docs/Web/API/MediaRecorder) and the authenticated local transcription endpoint. Reuse its visible recording timer, Stop, Cancel and editable text. No new package, permission store or microphone service.

1. Add a transient Live choice to the PC mode menu. `liveAvailable` checks the server capability, Personal workspace and loopback PC session. Keep the restricted offline profile separate. Omit entire-desktop and persistent grants. Invalidate pending targets on restart and navigation. Default every fresh selection to guidance in `liveComposer`.
2. Use the existing desktop job with a dedicated `desktopAuto` value of `live`, the current `desktopEpoch`, a window token and `desktopLive: true`. Send `desktopGuide: true` for guidance only. Bind the start control to the visible choice. Never restore Live control from drafts, retry, a chat grant or browser storage.
3. Show the task kind, target, current stage, latest event, elapsed time, Stop and **Ctrl+Shift+F8** through `runningResponse` and `showProgress`. The native overlay and physical takeover guard run on Windows. `dictateNextLive` verifies that the current task ended and the chat is still open before calling `voice.start`. A changed chat, a hidden page, an existing request or uncertain cancellation blocks recording. Never replay an earlier action.
4. Run `node --test test_live_desktop.js test_modes.js` for simulated selection, request scope, stale state, dictation and cancellation. On Windows use a disposable form, try guidance, then enter a sample quantity and interrupt before another step. Confirm the field's actual value. Test with no microphone and a changed target. Tests of the browser logic alone cannot verify native input, audio or inference.

Close Live Desktop by changing modes. Stop the active task first. To roll back, restore the previous matched server and web assets while Relay is stopped, then reload the browser. No Live mode preference or browser database migration is needed. This workflow uses discrete local dictation and one fresh request per change of direction. Always-listening speech and in-place voice steering remain open.
