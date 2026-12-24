# How we will build Relay

[Status](STATUS.md) · [Roadmap](PLAN.md) · [First build](FIRST_BUILD.md) · [Tools and downloads](RESOURCES.md) · [Contributing](../CONTRIBUTING.md)

**Windows implementation · December 23, 2026.** See the [Windows build notes](WINDOWS_BUILD.md) for code paths, recovery and evidence from the first working changes. The original design below uses [a412bf4](https://github.com/dr3whop/Relay-PC/commit/a412bf44704b36ee1d4fd2aae307b272b7f4c9b9) as its reference point. Use the [checkpoint](STATUS.md#implementation-checkpoint) for current progress.

## Keep the Windows quick start current

1. Compare the [README](../README.md) with the latest merged changes to [Windows startup](RELEASES.md#start-from-the-repository) and [Talk](LIVE_DESKTOP.md#talk-with-relay). Check `bootstrap.main` and `prefers_compact` in [bootstrap.py](../bootstrap.py), then match model and voice controls to `modelPicker` and `mountTalk` in [web/app.js](../web/app.js). Keep development-only features separate until they merge.
2. Check the [sample workbook](samples/README.md) against [workbook.py](../workbook.py) functions `compute_differences` and `verify_copy`. Trace the Mars follow-up through [orchestrator.submit](../orchestrator.py) and [Session.handle](../talk_session.py). On this revision, [public search](../web_lookup.py) returns snippets and links. Avoid promising a full page read.
3. Run `python -m unittest tests.test_workbook tests.test_orchestrator tests.test_talk_session` and `node --test test_modes.js test_talk_session.js`. Expect 66 of 90 g, the source link in the Word draft and no source reuse after a failed search. Check links and heading targets in the rendered README. Keep live speech and device checks in [status](STATUS.md#implementation-checkpoint).
4. This update changes documentation only. Revert the documentation commit if a step points to an unavailable feature. No installation, dependency or data migration is involved.

## Pop out from the Talk bar

1. [mountTalk](../web/app.js) places the Pop out button beside captions in [the compact header](../web/desktop.css). A click opens [Document Picture-in-Picture](https://developer.chrome.com/docs/web-platform/document-picture-in-picture/) where supported or a same-origin [browser window](https://developer.mozilla.org/en-US/docs/Web/API/Window/open). If the first API rejects, use the next user click to open a normal window. A blocked popup leaves the original panel active and explains how to retry.
2. Move the existing panel. Keep the session, microphone, permissions, caption visibility and pause state on the original page. Dock returns the panel before closing its temporary window. Closing either window ends Talk. No new dependency, model or server route is required.
3. Run `node --test test_modes.js test_talk_session.js`. In Firefox and a browser with picture-in-picture, start Talk, hide captions, press Pause and Pop out. Show captions, open Settings and Dock. Confirm one mic session and a paused bar. Check Close and Escape separately. Roll back the matching web assets and kit manifest using [the recovery guide](RELEASES.md#back-up-and-recover).

## Compact Talk and confirmed writing

1. [setupGameTalk and the recorder](../web/dictation.js) use the existing [AudioWorkletProcessor](https://developer.mozilla.org/en-US/docs/Web/API/AudioWorkletProcessor) and local transcription. Standalone Talk counts quiet frames for 1, 2 (default), 3 or 5 seconds. Keep internal pauses and trim extra trailing silence before sending PCM. Reject speech over 60 seconds as a whole. Keep the shorter limits for voice attached to one task. [talk_session._run](../talk_session.py) accepts at most 2,000 characters per standalone turn.
2. [mountTalk and startTalk](../web/app.js) keep one microphone while moving, folding captions or opening [Talk settings](LIVE_DESKTOP.md#move-the-conversation-and-choose-a-voice). Store just the silence choice for this browser. `setPaused` disables input, clears the capture buffer, invalidates clips crossing the message port, cancels recognition and silences playback. Keep polling for task results. Preserve Escape and access revocation during Pause.
3. [Session.handle](../talk_session.py) passes user speech to [Dialog.before and after](../paper_dialog.py) around ordinary chat. Resolve a supported writing offer once using the user's subject and a two-minute expiry. Clear on rejection, unrelated turns or end. Only a user request can add research. [research_paper and _submit](../orchestrator.py) separate a public topic from the writing request and submit one Word job. Keep the existing draft and saving permissions. Never execute suggested commands. [run_job](../model.py) rejects obvious placeholder replies before saving, retries once and reports failure if the model still returns instructions.
4. Run `node --test test_modes.js test_talk_session.js`, `python -m unittest tests.test_talk_session tests.test_orchestrator` and `python tools/patch_report.py` in the development environment. In Personal, pause for 1.5 seconds within a question and expect one turn. Start a paper, clarify its topic, confirm and check the saved document or review draft. Pause mid-sentence, resume and verify that only fresh speech is accepted. Check pop-out, Dock and Esc. No new packages or schema changes. To roll back, end Talk and follow the [stopped build recovery steps](RELEASES.md#back-up-and-recover) with matching web assets.

## Delete a saved image or render

1. [media_files.mark](../media_files.py) adds an opaque version to eligible Personal files returned by [Relay.home](../relay.py). It binds the exact name, file identity, digest and revision to the signed-in PC session. [fileRows and deleteMedia](../web/app.js) offer the trash button in Files, check the displayed version again after confirmation and send only `name` and `version`. Clear previews, selected frames and matching downloads after success. A second tab updates on refresh.
2. [Relay.dispatch](../relay.py) routes `delete_media` to [media_files.remove](../media_files.py) only in Personal. This operation has no model or network dependency and works on the offline PC profile too. Keep named project removal separate. Pin the Relay Files directory via [workspace_files._folder](../workspace_files.py), reject links, recheck the open file's identity and bytes, and reject active references. On Windows use [SetFileInformationByHandle](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-setfileinformationbyhandle) and [FILE_DISPOSITION_INFO](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_disposition_info) to delete the selected leaf on handle close.
3. In the same database transaction, clear the file's index, learning and assistant references and retire job links. Keep chat text and the original ComfyUI submission receipt. [recent_frame](../orchestrator.py) must never substitute another upload under the old name. A denied or changed file leaves the metadata untouched. A file deletion is permanent. A disk or process failure after unlink and before the database commit may require restoring the stopped profile.

Run `.\.venv\Scripts\python.exe -E -s -B -m unittest tests.test_media_files tests.test_comfy_runtime` and `node --test test_modes.js`. In a disposable profile delete a confirmed video, check the source still opens, reload its chat and verify no stale download or new render. Try cancel, stale confirmation and same-name replacement. To recover an earlier copy follow [backup and recovery](RELEASES.md#back-up-and-recover). Rolling back the program alone cannot recover a deleted file.

## Follow-up requests, model selection and timed video

Use the existing Python environment, Node test runner, installed LM Studio models and Relay's dedicated ComfyUI worker. No package changes or database migration. The public search and public image import paths need internet access. Local models receive all inference requests. Start with the [workflow checklist](PLAN.md#workflow-checklist).

1. [canRoute and restoreOverride](../web/app.js) start new Personal chats on Auto. Keep a manual tool choice in this browser by chat ID. Never restore a Live ticket. Check new chat, send twice, switch chats and reload. [orchestrator.route and submit](../orchestrator.py) normalize leading spoken fillers and recognize requests for articles, papers, image questions and clips. Keep the original prompt and request ID. Resolve an implicit public topic under the queue lock only against the latest successful Personal lookup from this PC session in this chat. [Session.handle and result](../talk_session.py) also require the current Talk anchor. Clear it after an unrelated turn or failure. A missing paper subject asks a question. A new explicit task takes priority. A bare acknowledgment cannot approve work. If a result beats the browser poll, the next reply includes the previous result once.
2. [Relay.process_one](../relay.py) calls [web_lookup.wikipedia](../web_lookup.py) for article requests. Use MediaWiki [Search](https://www.mediawiki.org/wiki/API:Search), [Info](https://www.mediawiki.org/wiki/API:Info) and [TextExtracts](https://www.mediawiki.org/wiki/Extension:TextExtracts). Require a relevant main article with matching title and canonical HTTPS path. Try site-restricted Bing results if necessary. On no match show the failure. A simple article lookup returns its lead and link directly. Keep bounded excerpts with the private task so [model.run_job](../model.py) can draft from them without another network request. Preserve document review and copy settings. Return title and URL pairs to [webResult](../web/app.js) for clickable links. Never use model-authored URLs as source metadata.
3. [model_handoff.reason and borrow](../model_handoff.py) identify explicit requests for deeper analysis, programming, multiple steps and longer documents. Queue complex Talk turns on the normal worker. For eligible online Personal text jobs, read the saved role snapshot under the existing GPU reservation and consult [LM Studio's catalog](https://lmstudio.ai/docs/developer/rest/list). Prefer an explicitly selected local GGUF or estimate a larger reasoning candidate from reported size and capabilities. Agent requires tool training. Vision, desktop control, offline jobs and rendering keep their existing routes. Reuse a loaded instance or [load one](https://lmstudio.ai/docs/developer/rest/load) with at most 16,384 tokens of context. Under memory pressure [release_idle](../comfy_runtime.py) can request cache eviction only from the idle dedicated ComfyUI worker after confirming arguments and queue state on one connection. Record the actual generation model and fallback in task events. [Release](https://lmstudio.ai/docs/developer/rest/unload) only the new instance on exit. A lost load acknowledgment can leave an unconfirmed instance in LM Studio. Check it there. Never replay a generation or an action on load failure.
4. [The composer](../web/app.js) prefers dropped files and embedded image bytes. When a browser supplies just a URL, PC Personal calls `drop_image`. [image_drop.fetch](../image_drop.py) validates a direct public HTTPS URL, checks every [resolved address](https://docs.python.org/3/library/ipaddress.html), pins the TCP connection, verifies the original [TLS hostname](https://docs.python.org/3/library/ssl.html), and accepts a decoded raster up to 8 MiB without cookies or redirects. Recheck the project before storage. Failure leaves the prompt alone. Talk holds the visible chat ID only for image selection. It can also receive a specific filename, a generate-new choice and duration without changing its own conversation or desktop grant.
5. [recent_frame and video_seconds](../orchestrator.py) resolve the chosen image, otherwise the latest eligible image in the same chat, and the picker or spoken length. Pause for selection on ambiguity or a missing prior image. [Relay.submit](../relay.py) binds the file digest and length before the worker starts. [comfy_auto.build](../comfy_auto.py) builds 81 or 161 Wan frames, uses [tiled decode](https://docs.comfy.org/built-in-nodes/VAEDecodeTiled) and [ImageFromBatch](https://docs.comfy.org/built-in-nodes/ImageFromBatch) for 80 or 160 frames at 16 fps. The default remains a 17-frame preview. [comfy_jobs](../comfy_jobs.py) checks both fields before submission. [validate_video](../comfy_receipts.py) checks the MP4 timing and sample count on import and recovery. Reject a mismatched result. A stopped submitted render can be rechecked by its existing ID.

Run `.\.venv\Scripts\python.exe -E -s -B -m unittest tests.test_orchestrator tests.test_talk_session tests.test_web_lookup tests.test_image_drop tests.test_model_handoff tests.test_comfy_auto tests.test_comfy_runtime tests.test_comfy_jobs tests.test_comfy_receipts`, `node --test test_modes.js test_talk_session.js test_model_roles.js` and `.\.venv\Scripts\python.exe -E -s -B tools\patch_report.py`. In an empty profile replay the [Talk and image examples](LIVE_DESKTOP.md#ask-for-research-and-use-images), reopen the Word copy and decode each MP4. Try a comparison followed by a short question and inspect the loaded models. Check browser drag and physical speech separately. To roll back, finish or stop active work, follow [recovery](RELEASES.md#back-up-and-recover) and restore the previous source, profile and web manifest together. Check for pending ComfyUI receipts before retrying.

## Voice choices and floating Talk

1. Start from [local_speech.synthesize](../local_speech.py) and [desktop_talk.speak](../desktop_talk.py). The existing Windows worker accepts only a listed voice and a supported speed alongside the bounded text. It still runs in the temporary Windows AppContainer. The additional [Kokoro worker](../neural_voice.py) runs on the CPU in a separate ordinary Python process, outside that container. It reads one checked text request from a pipe, returns mono PCM in memory, and exits. Stop can terminate the worker. A missing pack leaves the installed Windows choices. Failed synthesis leaves the text visible.
2. For optional setup, check existing assets and free space first. In regular Windows x64 Python 3.12 with Relay's NumPy dependency, run `.\.venv\Scripts\python.exe -I -B tools\voice_pack.py --install` only once. [The installer](../tools/voice_pack.py) verifies the published SHA-256 values of [sherpa-onnx](https://pypi.org/project/sherpa-onnx/2.0.4/), [its runtime](https://pypi.org/project/sherpa-onnx-core/2.0.4/) and [Kokoro v1.0 int8](https://k2-fsa.github.io/sherpa/onnx/tts/pretrained_models/kokoro.html). It downloads about 154 MB. It installs to `%LOCALAPPDATA%\RelayDevelopment\Voices\kokoro-1`, leaving the application environment and offline kit separate. Check without speaking with `.\.venv\Scripts\python.exe -I -B neural_voice.py --check "$env:LOCALAPPDATA\RelayDevelopment\Voices\kokoro-1"`. An existing destination is never overwritten.
3. [voice_settings.change and command](../voice_settings.py) validate the PC owner, project and selected voice, spoken output and speed before saving. [relay_commands.parse](../relay_commands.py) accepts direct personal requests from [Chat](../orchestrator.py), [standalone Talk](../talk_session.py) and the running desktop conversation. A setting change never grants desktop access or runs model-generated instructions. Reply length uses [preferences.dispatch](../preferences.py). Only explicit preview and Read aloud requests can play in text-only mode. Offline and named projects keep their existing speech paths.
4. [The web client](../web/app.js) moves one panel between the page, [Document Picture-in-Picture](https://developer.chrome.com/docs/web-platform/document-picture-in-picture/) when available, and a regular pop-up otherwise. Closing the separate window ends Talk. Dock transfers the same controls back. [Dictation](../web/dictation.js) stops the active audio and rejects late playback after muting. [Preview](../web/voice-preview.js) accepts a fixed server-selected sentence when the mic is off. Include `--include-web voice-preview.js` when refreshing the offline web manifest.

Run `.\.venv\Scripts\python.exe -E -s -B -m unittest tests.test_relay_commands tests.test_voice_settings tests.test_local_speech tests.test_talk_session tests.test_desktop_talk tests.test_speech_service` and `node --test test_modes.js test_talk_session.js test_voice_preview.js test_read_aloud.js`. Run the full patch report before deployment. Verify [the physical controls](LIVE_DESKTOP.md#move-the-conversation-and-choose-a-voice) separately with an active microphone and speakers. Roll back by selecting an installed Windows voice, or stop Relay and restore the saved source, profile and web manifest per [recovery](RELEASES.md#back-up-and-recover). The optional pack has no startup service.

## Standalone Talk and automatic rendering

In **Personal** on Windows, start with the goal in Chat or [Talk with Relay](LIVE_DESKTOP.md#talk-with-relay). Explicit modes remain available. A request such as “Research the James Webb Space Telescope and create a Word document about its mission” should find public evidence, prepare the text, save a new copy when permitted and verify the file. A request such as “Animate this image” should reuse the image just made in the same chat.

1. Extend [the PC composer](../web/app.js) and [microphone manager](../web/dictation.js) with a single-click conversation. Bind [talk_session](../talk_session.py) to one PC sign-in, Personal project revision and heartbeat. Accept speech without a task or draft. Use the resident local model, existing speech worker and a small in-memory conversation. A separate desktop opt-in allows literal spoken desktop requests through [Relay.submit](../relay.py) with a one-use Live Desktop ticket. Revoke the voice grant on exit. Do not derive actions from model output.
2. Extend [desktop_stop](../desktop_stop.py) to handle physical Escape during voice and automatic work. [The Live watcher](../live_overlay.py) keeps click, wheel and typing takeover but permits pointer motion. Verify pauses, release of the microphone, Escape during an action, stale ownership and no double dispatch. Restore the previous stopped source and web assets using [the recovery guide](RELEASES.md#back-up-and-recover) if needed.
3. In [orchestrator.route and submit](../orchestrator.py), classify the user's words, select the input and output steps, and pass the original request fingerprint to the queue. The rules handle supported combinations. The local model interprets the work within the selected tool. [Live Desktop](../live_desktop.py) can use a literal first application step or [verified browser search](../desktop_browser.py) before visual work. Separate read-only Guide input checks from Act. Keep schedules, named projects, linked chats, branches, explicit PC targets, offline requests and paired clients on their existing paths. Never derive a desktop permission from the prompt. Ask for a missing or ambiguous source.
4. For a public information request, [Relay.process_one](../relay.py) calls [web_lookup.search](../web_lookup.py) before reserving the GPU. A short subject can leave the PC via Bing web or news RSS and the [Wikipedia search API](https://www.mediawiki.org/wiki/API:Search). Do not add chat history, saved notes, file contents or model suggestions to the query. Search filters common private patterns but cannot infer every private detail. Check relevance, cap time and sizes, and return a clear failure on no evidence. The feeds can change. [model.run_job](../model.py) supplies excerpts as untrusted data without tools. It appends source references. For the supported research and creation sequence, route directly to Office generation, applying [document_operations.validate and execute](../document_operations.py) when the document copy permission is enabled. Respect drafts and review requirements. No background link following.
5. For automatic ComfyUI, set `RELAY_COMFY_ROOT` or store the local path containing `main.py`, `models` and `venv` or `.venv` in `%LOCALAPPDATA%\RelayDevelopment\comfy-root.txt`. [comfy_runtime.ready](../comfy_runtime.py) checks the loopback worker on port 8197 and launches the existing environment when the port refuses a connection. Require loopback-only listening, offline nodes, custom nodes off and metadata off. Other servers and existing reviewed workflows keep their own configuration. [comfy_auto.build](../comfy_auto.py) checks `/object_info`, uses matching installed checkpoints or [Wan 2.2](https://docs.comfy.org/tutorials/video/wan/wan2_2), and builds one connected graph. Image-to-video can use a selected or previous image or generate the first frame. Video defaults to 17 silent H.264 frames at 416 × 240 and 16 fps.
6. If stock models are missing, [comfy_assets.ensure](../comfy_assets.py) checks free space, downloads only required weights from [the pinned Comfy-Org catalog](https://huggingface.co/Comfy-Org/Wan-2.2/tree/5df3a4a3ed0628002308022198249dbbbd045d09/split_files), verifies lengths and SHA-256 and rescans. Allow up to 65 GB for the full set. Reject unknown dependencies, ambiguous matches or missing built-in nodes. No automatic extension or Python package installation. [comfy_jobs.execute](../comfy_jobs.py) records the graph digest and seed before one submission. [comfy_receipts.poll](../comfy_receipts.py) retries temporary read failures for long jobs against the same ID and checks the returned image or MP4. Reopen the saved copy in Relay Files. Stop cancels Relay's work, including its wait for ComfyUI. An already submitted render can continue in ComfyUI. Use its original ID to recheck before submitting again.

Run `.\.venv\Scripts\python.exe -E -s -B -m unittest tests.test_orchestrator tests.test_web_lookup tests.test_talk_session tests.test_live_desktop tests.test_comfy_auto tests.test_comfy_assets tests.test_comfy_runtime tests.test_comfy_receipts`, then `node --test test_modes.js test_talk_session.js` and `.\.venv\Scripts\python.exe -E -s -B tools\patch_report.py`. Use a temporary empty Relay profile for live tests. Reopen the Word copy, check each public source, generate a still, animate that still, then test both video paths without an attachment. Verify playback separately from the server receipt. Check physical audio and Escape separately. To roll back, let active renders finish, stop Relay, restore the stopped profile, code and web manifest together and restore the previous local ComfyUI configuration. Keep existing model files and user workflows.

## Desktop conversation

In Personal, enable [Talk with Relay](LIVE_DESKTOP.md#talk-with-relay) for a Desktop or Live Desktop request, ask what Relay is doing and hear a short reply while the job continues. Retain required approvals. Keep the microphone off by default.

1. Bind [desktop_talk.Conversation](../desktop_talk.py) to [Relay.desktop_step](../relay.py), the original PC owner, task and active project. Advertise availability and pause state in progress and thread responses. An authenticated `desktop_talk` request takes a job ID and one short utterance. Answer immediate questions from progress and map explicit pause, resume and stop commands to the worker. A pause waits on the same lock as input dispatch. Recheck eligibility on resume and discard an input interrupted at dispatch. Keep game directions inside [the existing controller](../live_game_control.py). The `desktop_resume` button accepts only the ID of an already paused regular task.
2. For other questions, give a loaded local model a short read-only turn within the desktop reservation, serialized with [desktop_plan.generate](../desktop_plan.py). [Studio](../model.py) checks the [LM Studio catalog](https://lmstudio.ai/docs/developer/rest/list) before using the instance. Use only the task description, progress and up to three recent pairs of questions and answers. No screenshots, tools or input. Bound the wait and fall back to progress on contention. Use the existing [local speech worker](../local_speech.py) for short replies. Return text if the voice is unavailable.
3. Extend [the composer](../web/app.js) and [dictation](../web/dictation.js) to ask once per job, capture phrases through [AudioWorklet](https://developer.mozilla.org/en-US/docs/Web/API/AudioWorklet) and play local replies. The audio thread must confirm that it has paused recognition before a reply plays. Discard the echo until 300 ms of quiet. On stop, review, navigation, expired access, lost heartbeat or disconnection release audio. No new package, database or persisted grant.

Run `.\.venv\Scripts\python.exe -E -s -B -m unittest tests.test_desktop_talk tests.test_talk_model tests.test_live_game_control` and `node --test test_desktop_talk.js test_modes.js test_live_desktop.js`. Check real microphone and speaker operation separately using [the Windows exercise](LIVE_DESKTOP.md#talk-with-relay). Restore the matching source and web manifest following [the recovery guide](RELEASES.md#back-up-and-recover) to roll back.

## Playing 2048 in Live Desktop

The [Live Desktop instructions](LIVE_DESKTOP.md#playing-2048-by-voice) cover the existing Firefox window, a one-task grant and optional microphone. Ordinary Desktop can [open a game](#browser-game-requests) first. The dedicated player starts with an already visible board.

1. [Relay.desktop_step](../relay.py) acquires the existing Live grant, takeover watcher and stop shortcut. [live_desktop.run](../live_desktop.py) checks the loaded local vision model. Route a standalone `Play 2048` request under Act for me to [live_game.run](../live_game.py). Narrow the target to one matching Firefox window. Fail on a different title or ambiguous selection. Guide stays read-only. Limit this separate arrow-only task to 45 minutes including pauses. The general operator keeps its earlier limits.
2. [tile_capture.stream](../tile_capture.py) reuses a hidden Windows client capture helper for one target. Read on demand with a four-second timeout and the existing capture fallback. [tile_reader.read](../tile_reader.py) takes a JPEG and optional grid geometry. Require one square grid, matching intersections, recognized tile colors and compatible numeral contrast. Use the median across the top and bottom of each tile. Keep captures in memory.
3. [tile_advisor.choose](../tile_advisor.py) takes sixteen values and returns a legal direction and a short explanation. Compare two moves ahead, or three with at most three empty cells. Weight possible 2 and 4 spawns at 90% and 10%. Reward room, order, merges and large corner tiles. [window_control.apply_step](../window_control.py) checks a second board, foreground window, keyboard focus, cancellation and the one-task grant before an arrow. Require exactly one new 2 or 4 after the predicted slide. Retry observation only. Stop on uncertainty, takeover, a verified win or no legal moves. If the end screen hides the board, require a compatible predicted move and local visual confirmation. Never dismiss it.
4. [setupGameTalk](../web/dictation.js) starts on explicit opt-in from [the PC composer](../web/app.js). Use the browser's [AudioWorklet](https://developer.mozilla.org/en-US/docs/Web/API/AudioWorklet) and existing [local Whisper decoder](../speech.py) for short phrases while the owner gets active game progress. Keep one additional complete clip for up to three seconds. Send only a matched command and job ID to [live_game_control.dispatch](../live_game_control.py). Check the owner, workspace, active game and input lock. Show answers in the [overlay](../live_overlay.py) and PC page. Discard command state on exit. No new permissions persist. No schema, package, model or license changes.

Run `.\.venv\Scripts\python.exe -E -s -B -m unittest tests.test_tile_advisor tests.test_tile_reader tests.test_live_game tests.test_live_game_control` and `node --test test_modes.js test_live_desktop.js`. Use the [Windows test](LIVE_DESKTOP.md#playing-2048-by-voice) separately. A temporary profile can exercise `Relay.dispatch` and `process_one` as in [the game launch check](#browser-game-requests). Verify the score independently of the per-task merge count. For rollback stop Relay and restore the matching source, web files, offline manifest and stopped profile using [the recovery guide](RELEASES.md#back-up-and-recover).

## Browser game requests

1. [desktop_sequences.split_commands](../desktop_sequences.py) recognizes a literal browser launch or switch followed by a complete generic game request. `is_game_request` shares the exact phrase check with [desktop_browser.game_options](../desktop_browser.py). Keep conditional text, quoted phrases, queries, specific sites and named games outside this shortcut.
2. [desktop_navigation._operate](../desktop_navigation.py) asks the local model for a plan after the browser is selected. With a delegated game choice, `desktop_browser.game_plan` keeps a recognized catalog choice or defaults to the first board, currently 2048. The destination always comes from the local catalog. `open_game` checks the browser and title before reuse or a new tab. A failed tab confirmation stops the attempt.
3. [desktop_plan.check_result](../desktop_plan.py) must see a playable board. If the first result is malformed or incomplete, capture again once before allowing the existing visual operator to continue. Stop and blocked decisions remain effective. A board reading verifies visible readiness. It does not test gameplay.

No new packages, permission types or sites are required. The catalog uses [2048](https://play2048.co/) and the author's [Solo](https://www.chiark.greenend.org.uk/~sgtatham/puzzles/js/solo.html) and [Mines](https://www.chiark.greenend.org.uk/~sgtatham/puzzles/js/mines.html) pages.

Run `.\.venv\Scripts\python.exe -E -s -B -m unittest test_desktop_sequences test_desktop_browser test_desktop_navigation` for simulated checks. For a live test, use an idle PC with a loaded local vision model, Firefox and the normal Desktop mode. Submit “Launch Firefox, then pick a quick puzzle” with approved whole-desktop access. Expect separate confirmed parts, a known board opened or found, then visible board evidence. Ctrl+Shift+F8 interrupts the run. To isolate the test from chat history, use the temporary profile and PC session pattern in [tools/evaluate.py](../tools/evaluate.py) and call `Relay.dispatch` followed by `Relay.process_one` with native services enabled. To roll back, stop Relay and restore the preceding source following [the recovery guide](RELEASES.md#back-up-and-recover). The profile schema is unchanged.

## Reason, Execute and Learn

This change uses the existing Windows launcher, local models, Pillow, SQLite and the existing Desktop and Agent permissions. Follow [the local setup](FIRST_BUILD.md) and [the Live Desktop checks](LIVE_DESKTOP.md). The storage change uses [SQLite foreign keys](https://www.sqlite.org/foreignkeys.html). No additional installation, model download or remote service is required.

1. **Reason.** [desktop_plan.plan](../desktop_plan.py) takes the literal request, current part and earlier results. It accepts up to eight distinct visible outcomes. Try the other planning budget once if the reply is unusable. The plan is advisory. Only the user's literal parts can select a native shortcut. In [desktop_navigation.Navigator.revise](../desktop_navigation.py), check the Reasoning role bound when the job was queued. Use it only on a revision if it is explicitly selected and [already loaded](../second_opinion.py). Otherwise retain the planner. The operator and result checker still use the vision model.
2. **Execute.** In `_operate`, count inputs per part. After four, or before repeating a covered click, text entry or submission, read a new frame and call `desktop_plan.check_result` without tools. Return the visible answer on completion. Pass missing work back to the operator and recapture before input. The running task shows the last check. Stop on a blocker, three identical incomplete checks or the retry limit. Allow up to three plan revisions at distinct input counts and at most 64 decisions per part. The one-task [Live Desktop loop](LIVE_DESKTOP.md#entire-desktop-and-notepad) uses its own limits and fresh checks.
3. **Finish explicit file lists.** In [model.run_job](../model.py), `_requested_outputs` recognizes simple creation requests naming two to eight supported files with automatic saving enabled. When PC folders are available, require an explicit Relay Files destination. Keep the remaining filenames in the tool schema, verify text bytes or reopen Office content, then check earlier copies against their saved hashes. If a model declares completion early, prompt once for the missing work. Stop with a partial result if it still falls short. A new instruction cancels the old checklist. Reopening a file does not establish the quality of its contents.
4. **Learn.** [learning.migrate](../learning.py) creates `desktop_methods`. [Relay.submit and desktop_step](../relay.py) bind the personal PC session, chat, grant and settings revision. [desktop_learning](../desktop_learning.py) records a successful fallback only after the whole ordinary Desktop task finishes. With memory and learning enabled, it can change the order of two capture methods per app category or two planning budgets. It stores method codes with scope, source and expiry metadata. It never stores actions, screen pixels or text in this table. Keep at most 64 entries per sign-in, valid for 90 days. Live, offline, temporary and single-window work are excluded.
5. **Inspect and reset.** Under [Desktop access](../web/app.js), choose **What worked in this chat** and **Clear saved methods**. The PC-only learning endpoint reads or clears this chat. Clearing invalidates in-flight lessons and leaves the permission alone. Revoking the grant clears its preferences. Project reset clears all Personal methods.

For a literal app switch followed by “then use Next”, [split_commands](../desktop_sequences.py) separates the switch from the visual objective. Pass the selected executable name as evidence to the target check. If the repeat guard would stop an identical Next click, `Progress.pagination` requires the same window and focus, changed images, an explicit Next request and a verified target. `desktop_plan.page_advance` asks the vision model to compare the previous and current frames. Require consecutive page numbers, an unchanged total on subsequent comparisons and another page remaining. Reject a missing count, a form or a submission. This exception is for ordinary whole-desktop navigation.

When `desktop_plan.check_result` would accept a counted instruction such as “Check all 10 items”, `_unfinished_count` asks for a separate reading of a visible counter. This pass receives the screen without the request, prior answer or action history. A matching task counter below the requested total changes the result to incomplete. Missing or unrelated counters leave the original verdict intact. A blocked verdict stays blocked. The check applies to ordinary Desktop and Live Act. It cannot guarantee that the model reads a counter correctly.

Run the following from the repository root with the existing environment. All Windows inputs and model replies in these tests are simulated.

```powershell
.\.venv\Scripts\python.exe -E -s -B -m unittest test_desktop_sequences tests.test_desktop_progress tests.test_live_recovery tests.test_agent_completion tests.test_desktop_learning
node --test test_modes.js
```

Repeat the full [release checks](RELEASES.md) in a fresh checkout. For a local model smoke test, use a disposable profile and substitute two generated editor frames with different counts for all native window calls. Force the first planning reply to truncate and report a capture fallback. Verify each answer against its frame, confirm the second task tries the successful methods first, then clear the codes. In the same disposable profile enable automatic saves for a new Agent chat and ask for `notes.txt` and `report.md` in Relay Files. Inspect both copies.

To roll back, stop Relay, preserve the profile using [the recovery guide](RELEASES.md#back-up-and-recover), and restore the preceding source with its matching web manifest. The earlier app ignores the additional table. To discard preferences, clear them before switching versions. Keep the pinned offline candidate separate.

## Code map

| Existing entry point | Responsibility |
| --- | --- |
| [Start.cmd](../Start.cmd) → [bootstrap.py](../bootstrap.py) | Select Python, create the local environment, install [dependencies](../requirements.txt), launch the server |
| [relay.py](../relay.py) | Local HTTP service, SQLite jobs, sessions, queue, progress and decisions |
| [model.py](../model.py) | LM Studio client, chat stream, tools and request loop |
| [desk.py](../desk.py) · [status.py](../status.py) | Files, formats, calculations, PC actions, ComfyUI and hardware snapshot |
| [HTML](../web/index.html) · [JavaScript](../web/app.js) · [CSS](../web/style.css) | Conversation, settings, attachments, reviews and layout |
| [Check.cmd](../Check.cmd) → [reporter](../tools/patch_report.py) → [tests](../test_relay.py) | Local simulated checks and private reports |

## Dependency order

For the implemented [Windows offline trial](DISCONNECTED.md), see the [issue log](ISSUES.md) and [current checkpoint](STATUS.md#implementation-checkpoint).

**Draft recovery · #10, #20, #21.** [The composer](../web/app.js) calls [draft storage](../web/drafts.js) after input, attachment and link edits. The server supplies an opaque PC session and project scope. Reopening checks the current inventory. The server's existing request ledger handles an unchanged, grant-free retry. Sign out to clear the active scope before rolling back the web assets and kit manifest together. No new database or model dependency is required. See [the browser exercise](STATUS.md#implementation-checkpoint).

1. **Prove 1.0.** Run the baseline. Improve reporting and comparisons, then reproduce setup without network access. See [the first build](FIRST_BUILD.md).
2. **Prove one full task.** Bring the owner and project identity portion of #6 forward. Deliver a narrow workbook operation from #11 with #17 and #19. Full search and advanced spreadsheet work come later.
3. **Add sight and verification.** Start the model registry, image input and workspace together. Prove one-model answers before adding model handoffs. Bring the queue from #5 forward before live switching.
4. **Extend by evidence.** Add one selected capability per patch. Build learning around tests and project boundaries. Keep the core offline release independent of phone and cloud work.

**Verified Word and Slides · #19, #11.** An explicit copy request in [the composer](../web/app.js) uses the authenticated job identity, project and request ledger. [Document operations](../document_operations.py) records the draft, checks grant revisions and uses the existing Office libraries to compare staged and published text. The recovery tests cover a changed source, a lost result and cancellation on both sides of publication. Disable document copies in Settings to revoke. Before downgrading stop the server and restore the matching pre-upgrade profile, source and manifest. Preserve any newer files separately.

**Local adapters · #17, #19.** Settings calls [Connections](../web/connections.js) through authenticated routes in relay.py. [Snapshot storage](../connections.py) parses bounded exports with the Python standard library. [Git](../git_connection.py) reads branch pointers through the existing grant. Revocation removes the preview or folder access. [Adapter tests](../tests/test_connections.py) and the [disconnected run](DISCONNECTED.md) cover restart and stale access. Disconnect previews before rollback and restore an earlier stopped profile and matching code if required. The fake delivery service belongs only to tests.

**Source-bound crops · #3.** [The editor](../web/crop.js) sends original pixel coordinates and the digest of the displayed file. [The server](../crop_sources.py) uses the existing Pillow dependency to crop the oriented first frame from the verified original, save a fresh PNG and record its source. Lookup checks both files on demand. [Model routing](../model.py) keeps image references separate from text tools. Verify a selected row in both modes, an obscured number and a changed input. Closing before save discards the selection. If a save has already reached the server, check Relay Files before trying again. Preserve new PNGs before rolling back to the previous stopped profile and matching assets.

**Workspace controls · #10, #21.** [Appearance](../web/appearance.js) validates browser settings under the PC draft scope. [Reply style](../preferences.py) stores a versioned field set with a previous revision. The Relay worker uses only predefined instructions captured for each eligible request. [Formatting](../web/formatted.js) escapes input, limits parsing and keeps code and tables scrollable. No new libraries. Try Focus and Escape while drafting, reload Settings and restore a saved style. Reset appearance and restore the matching app and stopped profile to roll back.

**Conversation tools · #10.** [Conversation metadata](../conversations.py) uses a cascading key, project checks, revision numbers and one previous version. The [browser](../web/conversations.js) returns a pointer to the composer. Submit and execution validate it against the authorized original turn. [Message updates](../web/message-list.js) reuse unchanged blocks. [Edited exports](../edited_exports.py) bind a PC source digest, content, format and request ID to the existing document receipt. Try search, archive, Undo, branch, edit and copy in the [workspace](WORKSPACE.md#in-the-app). No added packages. Preserve exported files and unsaved text before reverting to the matching stopped profile, assets and kit.

**Calculation evidence · #4, #10, #22.** [Question routing](../evidence.py) recognizes a narrow set of single-log questions. It checks the attachment version, resolves part names, computes decimal amounts and chooses the denominator explicitly. Conflicting typed claims allow one source recheck. [Evidence storage](../evidence_store.py) reopens and validates before committing the answer. [The card](../web/evidence.js) checks values and units before drawing [a local chart](../web/verified-chart.js). No new dependencies. Run the [denominator drills](EVALUATION.md#learning-drills) and the missing-link, cancellation and rollback checks in [the job tests](../tests/test_evidence_jobs.py). If reverting, restore the matching stopped profile with its code and kit. The typed claim conflict test uses synthetic inputs. General model output is never labeled checked.

**GPU work · #5.** [The process queue](../gpu_queue.py) orders foreground requests, asks background leases to yield and exposes aggregate status. [The worker](../relay.py) reserves before vision selection and model execution. [Dictation](../voice_service.py) holds the same reservation in the editing thread. [Settings](../web/gpu.js) polls only while open. No new packages. Try [pause and Stop](WORKSPACE.md#pause-gpu-work), then test cancellation while the backend is slow to release. Resume or restart to clear pause. The queue cannot control other processes. No general model unload policy is enabled.

**Local rendering · #16.** [The worker](../comfy_jobs.py) consumes an approved template revision, claims one submission under the GPU queue and records the returned ID. [The receipt reader](../comfy_receipts.py) checks bounded history and view responses, expected output node, image and optional seed. The worker stages one new file, reopens it and compares identity and bytes. [The receipt](../web/render-receipt.js) offers recheck for a known ID. Try the [card and recovery exercise](WORKSPACE.md#verify-a-local-image) with an existing [ComfyUI server](https://docs.comfy.org/development/comfyui-server/comms_routes). No new Python dependencies. Before rollback reconcile queued work in ComfyUI, preserve new images and restore the matching stopped profile, application and kit manifest.

**Role choices and optional review · #4, #20.** [Catalog observation](../vision_models.py) supplies the current local rows to [role history](../role_registry.py). Capture the role revision in the job transaction. [Model choices](../model_choices.py) restores one previous preference. [Second opinion](../second_opinion.py) accepts only a matching source digest from the same PC session, preflights a loaded instance and uses one bounded request under the GPU queue. The browser removes the transient result on navigation. Try [the role drill](MODEL_UPGRADES.md#saved-roles-and-second-opinions) and [the isolated workload](DISCONNECTED.md). No additional packages. Restore one role in Settings or roll back to the preceding stopped profile and matching code and kit. External software can unload a model after the preflight. Reported metadata alone cannot prove binary identity or quality.

**Explicit text ratios · #4.** [The calculator](../text_ratios.py) accepts full, bounded questions about a share, a percentage of an amount, an increase or a decrease. [Submission](../relay.py) excludes attachments, linked context and branches. The worker rechecks the text and handles zero explicitly, using decimal arithmetic before rounding percentages to one decimal place. There is no inference or GPU reservation. Test both bases while paused with [the queue tests](../tests/test_ratio_routes.py) and [the text variations](../tests/test_text_ratios.py). No new dependency. Drain the queue before rollback and retain the original profile and matching manifest.

**Projects and temporary turns · #6, #21.** [Session selection](../project_spaces.py) checks project and version from the displayed workspace. [Named uploads](../space_files.py) store bounded bytes under opaque IDs and recheck the displayed version and content. The worker reads only submitted attachments and eligible notes. [Drafts](../web/drafts.js) group project scopes by PC sign-in. [Temporary Chat](../temporary_chat.py) consumes bounded browser history using the loaded model and has no job or note writes. Use the [project exercise](WORKSPACE.md#keep-projects-separate) and repeat [the disconnected trial](DISCONNECTED.md). No new packages. Keep Personal for action modes. Preserve the complete stopped profile including ProjectFiles before changing versions and restore matching web assets and kit on rollback.

**Library and dated references · #12.** The [Library view](../web/library.js) sends a PC project request for a specific file. [Extraction](../source_passages.py) produces bounded passages and coverage from checked bytes using the installed Office and PDF readers. [Library storage](../library_index.py) uses a separate SQLite FTS5 table per project, verifies the original and re-extracts quotations on demand. [Dated comparisons](../dated_comparison.py) require two explicit, matching dated records from distinct sources. No new packages. Run [the citation exercise](WORKSPACE.md#search-a-project-library) and [route tests](../tests/test_library_routes.py). Forget removes an index. For rollback preserve the original files and restore the earlier stopped database, app and web manifest.

**Scanned pages · #12.** [Library OCR](../library_ocr.py) accepts an uncovered page of a current indexed PDF, watches for disconnect and verifies the project, file hash and limits before recording a separate estimate. [The isolated reader](../ocr_worker.py) runs a fixed compiler and English Windows OCR under a fresh AppContainer identity with no network grant and a bounded job. See the [Windows probe](DISCONNECTED.md#test-the-ocr-worker). Refuse if any required local component or isolation is unavailable. No new packages. [Model requests](../model.py) use zero temperature when the user provides pixels. Verify with the unchanged clear, covered and crop fixtures. Forget the index to remove stored estimates and restore matching database, application and manifest to downgrade.

**Project learning · #22.** [Submission and the worker](../relay.py) tag eligible single-file PC Chat questions. [Practice](../learning.py) rechecks the file, grant-free job, project, memory and model revision, then records a routing gap. At idle a low-priority queue reservation tests one fixed parser variant on synthetic examples with a two-second budget. [Memory](../web/learning.js) shows the outcome. A model answer is never scored from a parser miss. The independent promotion gate has no live producer and user input cannot enable a rule. The separate [calculator fix](../evidence.py) handles a complete fraction question with the existing cell verifier. Run [the drills](EVALUATION.md#learning-drills), [job tests](../tests/test_learning_jobs.py) and [offline workload](DISCONNECTED.md). No new packages. Pause, forget or reset practice in Memory. Restore the earlier stopped profile, app and kit for a full rollback.

**Data and code · #11.** [Analyze tables](../web/analysis.js) sends a source digest and explicit ranges to [the service](../table_service.py). [Range checks](../table_analysis.py) verify selected values and generate a new literal workbook and linked chart. [The ledger](../analysis_exports.py) guards publication with the workbook grant, request ID, source, operation state and file identity. [Python checks](../code_worker.py) parse a small integer subset inside a disposable Windows worker. They receive only the program and recalculated integer differences. The existing edited-copy operation calls a separate [PDF writer](../pdf_copy.py) with the installed ReportLab Vera font, Pillow and pypdf. No new packages. Try [the data exercise](WORKSPACE.md#analyze-tables) and [cases 12–13](EVALUATION.md). Resolve interrupted copies using the same request. Preserve new files before reverting the stopped profile, application and kit manifest together.

**Local draft · #7.** In regular PC Personal mode, `Relay.desktop_step` routes a matching command under the existing Stop hook to `local_form.execute`. The signed-in `/local-form` client uses a one-time claim and short-lived page ID. `window_control.activate` identifies the window. `form_control.advance` verifies local values against a per-job SQLite receipt. A failed guard ends the attempt. Run `python -m unittest tests.test_form_control tests.test_local_form` and `node --test test_local_form.js`, then [repeat the window test](APPS.md#try-a-local-draft) on a supported browser. To roll back, review partial drafts, close the window, stop Relay and restore the matching backup and kit.

**Local voice and media · #13.** The PC-only `speak` route passes a stored answer ID to `speech_service.respond`. `local_speech.synthesize` uses the [installed Windows voice](https://learn.microsoft.com/en-us/uwp/api/windows.media.speechsynthesis.speechsynthesizer) in a bounded worker. `setupReadAloud` cancels and releases in-memory audio. `setupDictation` handles PC hold-to-talk and restores the selected text on removal. Paired devices keep their existing tap-to-dictate route. `setupVideoFrame` decodes a chosen local clip and attaches one reviewed PNG. Run `python -m unittest tests.test_media_routes tests.test_speech_service tests.test_local_speech`, `node --test test_modes.js test_read_aloud.js test_video_frame.js` and the [local voice checks](DISCONNECTED.md#test-local-voice). Fall back to typing and screenshots. Restore the matching app, kit and backup to roll back.

**Project assistants and recurring work · #14.** `assistant_profiles.prepare` checks the displayed settings revision. `context` reopens up to two sources for a PC text Chat and checks them again before completion. `recurrences.tick` uses Windows time-zone rules and a unique local day claim. `validate` rechecks the saved model or original workbook grant after waiting. Simulate transitions and revocation with `python -m unittest tests.test_assistant_profiles tests.test_recurrences` and `node --test test_assistant_profiles.js test_recurrences.js`. Repeat the [real deadline check](WORKSPACE.md#project-profiles-and-schedules) in a separate profile. Disable profiles and cancel schedules before restoring a matching stopped backup, app and kit. Check previously saved copies before starting a new schedule.

**Planning and cost checks · #4 and #15.** `Relay.submit` and `process_one` use `checked_planning.calculate` for explicit identical-worker questions. `evidence.verify_print_log` accepts an explicit price per kilogram. `evidence_store` reopens the log and `web/evidence.js` checks the arithmetic. Run `python -m unittest tests.test_checked_planning tests.test_evidence_price`, `node --test test_evidence.js` and the [local evaluation](EVALUATION.md#checked-planning-and-costs). Restore the matching app and offline assets if a calculator is unavailable. Old viewers cannot verify newer cost cards.

**Masked copies · #16.** `setupImageMask` previews one bounded rectangle of the original render. The PC `image_mask` route calls `image_mask.dispatch` to validate the receipt and original, fill an exact RGB or RGBA region, and publish one separate verified PNG. `python -m unittest tests.test_image_mask` and `node --test test_image_mask.js` cover failure and replay. Repeat the [Windows check](WORKSPACE.md#edit-a-verified-png-copy) with a saved sample. Review Files after a late Stop and restore matching stopped files and app for rollback.

**Optional provider · #18.** [Separate online setup and rollback](GITHUB_READER.md). An explicit process opt-in enables `GitHubService` for signed-in Personal. The worker uses `GitHubReader` for device sign-in and bounded one-repository issue summaries. No scheduled work, model tools, paired clients or offline service. Run the three Python suites and the dialog simulation listed in the guide. Provider consent and live repository access remain unverified.

**Windows release · #8.** Run [the source rehearsal](RELEASES.md#test-a-source-package) after the clean suite. `tools/release_rehearsal.py` packages reviewed Git bytes, validates the saved ZIP and probes a disposable legacy database. `profile_preflight.read_profile` supports both `bootstrap.prefers_compact` and `Relay.__init__` using Python SQLite. Changed journals and future versions block startup changes. `model.source_tools` restricts actions on supplied reference data, including after steering. Run `python -m unittest tests.test_release_version tests.test_release_accessibility tests.test_release_rehearsal tests.test_startup test_access` and `node --test test_modes.js`. Repeat the [isolated trials](DISCONNECTED.md) before distribution. Restore the matching stopped app and profile together.

**Candidate evidence · #8.** Build [the pinned source revision](RELEASE_CANDIDATE.md#reproduce-this-build), run the clean suite and repeat it from the extracted ZIP. Stage the verified kit separately for the [Windows trace](DISCONNECTED.md#run-it). Treat incomplete observation as a failed release check until an independent full attempt succeeds. Restore the stopped app and profile together. This follow-up changes documentation only.

## Find an issue

[1 · Windows baseline](#issue-1)  ·  [2 · Checks and reports](#issue-2)  ·  [15 · Repeatable comparison](#issue-15)  ·  [9 · Offline startup](#issue-9)  ·  [19 · Owner execution](#issue-19)  ·  [17 · Local app connections](#issue-17)  ·  [20 · Replaceable models](#issue-20)  ·  [3 · Image input](#issue-3)  ·  [10 · Workspace](#issue-10)  ·  [21 · Personal defaults](#issue-21)  ·  [4 · Verified reasoning](#issue-4)  ·  [5 · One GPU queue](#issue-5)  ·  [16 · Local image studio](#issue-16)  ·  [6 · Projects and memory](#issue-6)  ·  [12 · Local research and OCR](#issue-12)  ·  [22 · Learning from mistakes](#issue-22)  ·  [11 · Data, exports and code](#issue-11)  ·  [7 · Windows and browser control](#issue-7)  ·  [13 · Voice and selected media](#issue-13)  ·  [14 · Profiles and recurring work](#issue-14)  ·  [18 · Optional online accounts](#issue-18)  ·  [8 · Release and recovery](#issue-8)

Each entry identifies the existing code, what to create and the acceptance check. New files and interfaces proposed below do not yet exist. The [resource register](RESOURCES.md) supplies the libraries and official references. Use a small branch and the [patch template](PATCH_TEMPLATE.md) for each change.

### Issue 1

**[#1](https://github.com/dr3whop/Relay-PC/issues/1) Windows baseline** · First session

- **Reuse** Start.cmd, Check.cmd, bootstrap.py and Studio.models
- **Build** Keep a stopped backup, verify the selected Qwen pair, start the loopback server, run the original suite and try the [four inputs](samples/README.md). Record real and simulated outcomes separately. No runtime edit.
- **Prove and recover** 11 tests accounted for, chat response, declined launch, clear 66 g and covered digit unknown. On failure use [baseline recovery](FIRST_BUILD.md#baseline).

### Issue 2

**[#2](https://github.com/dr3whop/Relay-PC/issues/2) Checks and reports** · After the initial run

- **Reuse** tools/patch_report.py · Checks, main, version
- **Build** Discover all test modules. Add a required-ID list, a dependency check and a renderer for the fields in [the patch report](PATCH_TEMPLATE.md). Write only local reports.
- **Prove and recover** Remove a required test in a disposable copy. A green run must become incomplete. Restore the prior runner if it miscounts.

### Issue 15

**[#15](https://github.com/dr3whop/Relay-PC/issues/15) Repeatable comparison** · Begin alongside #2

- **Reuse** test_relay.py and docs/samples/
- **Build** Add tests/ with discoverable packages. Split deterministic scoring from the optional live run. Store input ID, config revision, first and final result, timing and sampled memory. Keep expected values out of prompts.
- **Prove and recover** Check [cases 01–08](EVALUATION.md) plus cold and warm repeats. Unavailable cases stay pending. Keep the old test set version for comparison.

### Issue 9

**[#9](https://github.com/dr3whop/Relay-PC/issues/9) Offline startup** · After #1, before offline claims

- **Reuse** Start.cmd, bootstrap.py and requirements.txt
- **Build** Build the [Windows bundle](RESOURCES.md#offline-bundle) outside Git. Add offline selection and a local manifest reader before package installation. Validate assets, then launch with no online fallback.
- **Prove and recover** Fresh offline environment starts. A missing wheel fails locally. Record blocked traffic separately from zero attempts. Keep the previous complete installation.

For a merged build, record the exact Git revision and run [the Windows trial](DISCONNECTED.md#run-it) from a clean checkout with its matching verified kit. Use the [voice option](DISCONNECTED.md#test-local-voice) when the speech model is included. In `tools/disconnected.py`, `run` calibrates the observer, stages the app and calls `_validated` for each launch. Require a successful exit and a complete `NetworkTrace.report` from `tools/offline_trace.py` for the same run. Compare the two check lists separately because restart adds `prior_outputs`. Follow [limits and recovery](DISCONNECTED.md#limits-and-recovery) for incomplete observations. Keep raw reports local.

### Issue 19

**[#19](https://github.com/dr3whop/Relay-PC/issues/19) Owner execution** · After #2, #15 and the project boundary in the first build

- **Reuse** relay.py · Relay.submit, process_one, dispatch, make_app
- **Build** Persist authenticated origin and project. Add a durable operation record. Connect the worker to typed actions after checking current grants. Keep old and phone jobs out of the desktop automatic path. See [first build](FIRST_BUILD.md#owner-workflow).
- **Prove and recover** Desktop completes once with zero Relay dialogs. Stop, revocation, timeout and restart cannot duplicate the write. Disable new execution and reconcile in-flight work if needed.

### Issue 17

**[#17](https://github.com/dr3whop/Relay-PC/issues/17) Local app connections** · Build the first adapter with #19

- **Reuse** desk.py · Desk.read, store, proposal, perform
- **Build** Create a registry of local connections. Begin with one named workbook input and a verified output ID. Add local Git diff, mail and calendar importers independently. Show project, last access and disconnect in the UI.
- **Prove and recover** Reopen the output and compare 12, 66, 12 and 90. Test locked files, duplicate names and disconnect. Disable only the affected adapter. [App matrix](APPS.md).

### Issue 20

**[#20](https://github.com/dr3whop/Relay-PC/issues/20) Replaceable models** · Record baseline at #1, add runtime switching after #5

- **Reuse** model.py · Studio.models and generate, web/app.js · loadModels
- **Build** Add a local model registry. Discover capabilities separately from text chat. Keep saved selections, remove the name-based Heretic preference and bind each role to a tested revision. Map existing Chat and Agent settings before adding Vision and Reasoning.
- **Prove and recover** A failed candidate leaves previous settings usable. Test an offline role change, rollback and draft recovery with [the upgrade drill](MODEL_UPGRADES.md).

### Issue 3

**[#3](https://github.com/dr3whop/Relay-PC/issues/3) Image input** · After #1 and the capability check in #20

- **Reuse** web/index.html · pick, web/app.js · attach, relay.py · respond, desk.py · TYPES, model.py · run_job
- **Build** Support PNG first. Check bytes, decoded size and format, strip metadata and normalize orientation. Keep the upload limit. Branch before text extraction. Add a local image request and normalized result with source ID. Add preview, paste, removal and Stop.
- **Prove and recover** Run the clear and covered PNGs separately. Reject oversized or invalid files. Cancel during loading. No image text can start an action. Keep text working if vision is disabled.

### Issue 10

**[#10](https://github.com/dr3whop/Relay-PC/issues/10) Workspace** · Alongside #3, after the project boundary

- **Reuse** web/app.js · renderChat, navigate, updateChat, web/style.css, relay.py · STATIC
- **Build** Render keyed message blocks instead of replacing the whole chat. Add a source and draft panel. Validate chart points against tool output. Register local assets explicitly. Start from [the previews](WORKSPACE.md#try-the-designs).
- **Prove and recover** Select tray cells, stream a reply, resize and return. Preserve text selection, scroll, keyboard focus and draft. Check 200% zoom. Fall back to escaped text.

### Issue 21

**[#21](https://github.com/dr3whop/Relay-PC/issues/21) Personal defaults** · Appearance with #10, memory after #6

- **Reuse** web/app.js · settings, relay.py · pref and persist
- **Build** Add versioned per-owner display settings and per-project reply defaults. Show a live preview. Store draft selection by project and topic. Keep credentials and capabilities out of preferences.
- **Prove and recover** Reset appearance, restart offline and swap Vision. Preserve draft and source. A different project cannot read Maker defaults. Restore the preceding preference revision.

### Issue 4

**[#4](https://github.com/dr3whop/Relay-PC/issues/4) Verified reasoning** · One model after #3, two-model tests after #5 and #20

#### Offline review loop · #4 and #22

Keep `live_desktop`, `live_overlay` and `review` in `tools/disconnected.py` → `_stage`. The server imports them even when desktop actions are disabled. Include `ocr-reading.js` in the reviewed web manifest when updating an older kit. Verify the kit and load the server from a staged copy before running the full disconnected exercise.

**Integration with project assistants.** Keep `assistant_profiles.prepare` and its strict metadata check intact. In `Relay.submit`, skip ordinary review whenever a profile marker is bound. Exclude profile and recurring jobs again in `learning._review_source`. The existing profile worker test must still receive only its original reference data and one completion, even in Deep mode. Keep the checked schedule and cost routes. Test with `python -B -m unittest tests.test_assistant_profiles tests.test_recurrences tests.test_checked_planning tests.test_evidence_price` before running the full suite. Reverting this feature needs the preceding web manifest with its corresponding code.

**Implementation.** Understand the current request, select checks, draft, verify and correct once. Try “Explain layer height. Use exactly 3 bullet points.” Catch an extra item before completing the answer. Check a print-log share independently from source rows. No new provider, model download, retraining or grants.

1. Extend [evidence.py](../evidence.py) `_observe` to check the selected base and tenths independently. Use the existing single reread on conflict and check Stop before accessing the source again. A second disagreement stays unresolved.
2. Add a pure [review.py](../review.py) planner for explicit JSON, bullet count and word limits. Check simple integer arithmetic independently with the existing [calculator](../desk.py) and require a complete supported question. In [model.py](../model.py) `run_job` check the visible final draft. Give eligible plain Chat and Agent answers at most one local tool-free repair or Deep review. Preserve the first draft on an inconclusive result. Skip model replays after tools, partial output, steering or any action. Quick skips the extra pass. Existing source and permission checks always apply.
3. Snapshot review depth in [relay.py](../relay.py) `Relay.submit`, revalidate project controls at execution and record only confirmed repairs after completion. [learning.py](../learning.py) stores fixed check codes in existing `learning_outcomes` tied to the supporting job, project, memory, profile and model settings. Only a wrong standalone integer or a failed format check followed by a passing check can teach a reminder. Use the current count or a fresh calculation on later matching requests. Exclude temporary chats, attachments, access grants and scheduled work. Pause, reset or delete the source to stop reuse. No rule promotion or schema migration.
4. Extend Settings and What improved in [app.js](../web/app.js) and [learning.js](../web/learning.js). Keep model speed independent. Use the existing loopback client and Python standard library [JSON](https://docs.python.org/3/library/json.html). Verify with `python -B -m unittest tests.test_evidence tests.test_review tests.test_review_learning`, `node --test test_modes.js test_learning.js`, then [disconnected launches](DISCONNECTED.md). Inject a wrong ratio, a malformed repair, a tool proposal and cancellation. Check one repair at most, no execution, and isolation after changing project, pause or reset. Compare model accuracy and timing separately. Select Quick and pause learning to disable extra passes and reminders. Restore the preceding stopped build and matched kit for a full rollback.

The existing loopback connection supplies the second generation under the original GPU reservation. `review.review_messages` limits quoted inputs to 12,000 characters. A failed word count supplies the observed count and required change using the same counter as final validation. `Studio.generate` caps review output at 1,536 tokens with a 45-second socket inactivity timeout. Invalid responses, format violations and timeouts preserve the first draft. No action is replayed. Keep the existing calculator promotion gate closed. To assess longer answers or other models, run the [paired trials](EVALUATION.md#proposed-promotion-rule) and record first-pass and final content quality separately.

- **Reuse** model.py · run_job, schemas, Studio.generate and desk.py · calculate
- **Build** Split observation, calculation and answer into bounded stages. Pass source IDs, exact values, units, regions and unknowns. Check numbers with tools and allow one focused reread. Load a different reasoner only for a measured miss.
- **Prove and recover** Use [the denominator drill](EVALUATION.md#learning-drills). Count load and retry time. If there is no repeatable gain, retain the direct route.

### Issue 5

**[#5](https://github.com/dr3whop/Relay-PC/issues/5) One GPU queue** · Before automated model changes or concurrent media work

- **Reuse** relay.py · worker, process_one, status.py · snapshot, model.py · Studio
- **Build** Add a single GPU reservation between load and verified completion. Track requester, owned instances, cancellation, timeout and sampled memory. Provide a gaming pause that yields idle work and unloads only Relay-owned instances.
- **Prove and recover** Queue two tasks, start ComfyUI, cancel one and verify remaining work. Test pinned external models, low memory and restart. Fall back to manual single-model operation.

### Issue 16

**[#16](https://github.com/dr3whop/Relay-PC/issues/16) Local image studio** · After #5 and #17

- **Reuse** desk.py · flow_data, perform, web/app.js · comfy
- **Build** Add a local ComfyUI adapter. Save the prompt ID once. Read history or events, validate output names, import the actual artifact and retain seed, source and workflow versions. Add masks using a separately tested local workflow.
- **Prove and recover** Simulate a delayed acknowledgment and restart. One render produces one verified image. Show an unresolved state on timeout. Preserve originals and disable an incompatible workflow.

### Issue 6

**[#6](https://github.com/dr3whop/Relay-PC/issues/6) Projects and memory** · Foundation before #19, indexing after #10

- **Reuse** relay.py · notes, home, thread_data, process_one, desk.py · Desk.listing
- **Build** Extend the project boundary with versioned notes, owner-scoped queries and an optional SQLite FTS5 index. Apply scope inside each retrieval query. Add temporary sessions that skip persistent jobs, history and learning.
- **Prove and recover** Search for a marker in two projects. Check deletion, empty results, identical filenames and temporary sessions. Rebuild the index from permitted originals if necessary.

### Issue 12

**[#12](https://github.com/dr3whop/Relay-PC/issues/12) Local research and OCR** · After #6

- **Reuse** desk.py · extract, rows_of and model.py · run_job
- **Build** Replace flattened excerpts with versioned chunks carrying sheet, page, slide or cell locators. Add a coverage report. Start with text and FTS. Use an isolated pre-staged OCR worker on image-only pages. Add dated offline reference imports.
- **Prove and recover** Check page 41, conflicting versions and a deleted source. Open the cited position. When OCR is absent, show missing coverage and retain text-only search.

### Issue 22

**[#22](https://github.com/dr3whop/Relay-PC/issues/22) Learning from mistakes** · Collect simulated outcomes with #15, use real scoped rules only after #4, #5 and #6

- **Reuse** relay.py · process_one, tools/patch_report.py and the test fixtures
- **Build** Add an outcome store, versioned rule candidates and a low-priority evaluator. Test one bounded method against changed inputs and unseen controls. Keep preferences separate. Exclude temporary and memory-off work.
- **Prove and recover** Run [learning drills](EVALUATION.md#learning-drills). Verify new first-pass wins, no extra refusals and rollback after regression. Pause or forget a rule without changing code or weights.

### Issue 11

**[#11](https://github.com/dr3whop/Relay-PC/issues/11) Data, exports and code** · One workbook with #17, general tools after #6 and #12

- **Reuse** desk.py · rows_of, table_summary, make_file, OUT_TYPES
- **Build** Add explicit sheet and range selection, formula-cache checks and source-backed chart data. Implement a separate PDF writer. For generated code use a disposable offline worker with copied inputs, restricted output and time limits.
- **Prove and recover** Run [cases 12–13](EVALUATION.md) plus a blank formula cache, two sheets and an export reopen. Disable arbitrary code when isolation is unavailable. Fixed calculations remain available.

### Issue 7

**Live Desktop for Windows · #7, #13, #15, #20**

For the choice between one window and the whole desktop, follow the
[one-task scope and Notepad plan](LIVE_DESKTOP.md#entire-desktop-and-notepad).

See [the local control plan and checks](LIVE_DESKTOP.md), [the overlay](LIVE_OVERLAY.md),
[the controls](LIVE_UI.md) and [the vision comparison](VISION_TRIALS.md).

**[#7](https://github.com/dr3whop/Relay-PC/issues/7) Full PC control** · Start with the owner workflow in #19 and #17. Add general desktop actions after the first verified launch.

- **Reuse** desk.py · Desk.proposal and Desk.perform
- **Build** Implement the [desktop controller](APPS.md#full-pc-control) for screen observations, app and window selection, targeted mouse and keyboard input, browser actions and visible outcome checks. Use the owner operation record and independent Stop control for the entire sequence.
- **Prove and recover** Fill a local form, switch window, cancel and retry. No unintended submit. A missing control stops the adapter. Retain ordinary file operations.

### Issue 13

**[#13](https://github.com/dr3whop/Relay-PC/issues/13) Voice and selected media** · After #3, #5 and #10

- **Reuse** relay.py · make_app.safe_response, web/app.js · renderComposer
- **Build** Add push-to-talk for the local desktop only. Scope microphone and media policies, retain camera restrictions, convert audio locally for speech recognition and synthesize playback. Use a selected screen region or timestamped frames for vision.
- **Prove and recover** Stop, lock, deny microphone permission and remove a transcript. Run offline with a known phrase. Restore restrictive headers and typed input if unavailable.

### Issue 14

**[#14](https://github.com/dr3whop/Relay-PC/issues/14) Profiles and recurring work** · After #6, #19 and #21

- **Reuse** web/app.js · schedule, relay.py · submit, worker
- **Build** Add profile presets with scoped references and a schedule record with timezone, recurrence and missed-run policy. Store a unique schedule and occurrence pair. Recheck access on wake and use the operation ledger.
- **Prove and recover** Test sleep, reboot, daylight-saving transitions and grant removal. Produce at most one artifact per due occurrence. Pause the schedule and preserve existing jobs.

### Issue 18

**[#18](https://github.com/dr3whop/Relay-PC/issues/18) Optional online accounts** · Separate track after #17 and #19

- **Reuse** Connection registry from #17 and desktop Settings
- **Build** Start with one read-only provider such as GitHub on one repository. Implement provider sign-in, a protected token reference, capability checks, pagination, expiry, disconnect and removal. Test mail and calendar with fake accounts before live operations.
- **Prove and recover** Offline mode cannot contact a provider. Revocation and duplicate submission tests pass. Disconnect the service and clear derived data. [Provider guidance](APPS.md#provider-constraints).

### Issue 8

**[#8](https://github.com/dr3whop/Relay-PC/issues/8) Release and recovery** · After all features claimed in the release have evidence

- **Reuse** Check.cmd, FIRST_SESSION.html, docs/RELEASES.md and CHANGELOG.md
- **Build** Build a clean package from a tested commit. Rehearse install, migration, offline startup and restoration with disposable data. Run the accessibility and privacy checks. Test optional phone pairing separately.
- **Prove and recover** Report results, omissions and rollback. Label untested paths as pending. Keep a tested prior package. Follow [publication steps](RELEASES.md#publish-an-update).

## Ideas that still need a prototype

These are experiments, outside the first release commitments. Record the result before adding a dependency.

| Idea | First experiment and decision |
| --- | --- |
| Desktop shortcut, widgets and multiple monitors | Try a small optional Windows helper using [RegisterHotKey](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-registerhotkey) to focus the existing local page. Use the same job API for a compact window. Test shortcut conflicts, display removal, DPI changes and lock. Fall back to opening the browser normally. |
| Performance panel | Extend [status.py](../status.py) with bounded samples and show a collapsed view in the existing client. Check idle cost and missing NVIDIA metrics. Disable sampling if it slows interaction. |
| Dedicated inference host | Replay the same GGUF and image through a separate adapter only if the current runtime fails a measured requirement. Keep pinned results and the original host available. |
| Fine-tuning | Defer until reproducible errors survive retrieval, checks and routing. First compare a small independent held-out set against the current baseline. Decide on licensing, data rights and GPU feasibility before designing a separate training job. Never train automatically from conversations. |
