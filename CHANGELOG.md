# Relay change history

## Windows quick start · December 24, 2026

- Documentation only. The [README](README.md) now walks through setup, a sample spreadsheet and a public search that becomes a Word draft. It explains Talk and desktop permissions, which actions use the network and which features still require the development build.

## Talk in a separate window · December 23, 2026

- Use **Pop out** directly on the Talk bar. Choose **Dock** to move back into Relay with the same conversation, microphone, pause state and caption visibility. If always-on-top fails, click **Pop out** again for an ordinary browser window.

## Compact Talk and paper follow-ups · December 23, 2026

- Move a small Talk bar, show or hide floating captions and open the gear for voice, timing and access controls. Pause turns off listening and playback while tasks continue.
- Talk waits two seconds after speech by default. Choose 1, 2, 3 or 5 seconds. A single turn can now last up to a minute.
- Confirm a paper offer with “Yes, please” to start a Word job. A request for research uses the named public topic. Relay checks the draft for command suggestions and retries once before reporting failure.

## Delete images and videos in Files · December 23, 2026

- In Personal on the PC, use the trash button beside an image or MP4. Check the filename and choose **Delete permanently**. This removes the selected Relay Files copy, including its preview and chat download controls. Other copies and chat text stay in place.

## Auto routing, research and image follow-ups · December 23, 2026

- Start a Personal chat in Auto. Choose a manual tool only when needed and keep that choice for the chat. See the model used for a complex text request in the activity log.
- Follow a public search with a Wikipedia article or a Word paper. Get clickable sources and open saved work from Talk. Keep speaking when the last task finishes between polls.
- Drop images into the prompt. Personal can import direct public HTTPS images when a browser supplies an address. Select a starting frame, reuse a chat image, or generate a new one. Request a 5- or 10-second clip by voice, text or the picker.
- Added a [workflow checklist](docs/PLAN.md#workflow-checklist), [build notes](docs/BUILD.md#follow-up-requests-model-selection-and-timed-video) and [retest evidence](docs/STATUS.md#implementation-checkpoint).

## Voice choices and movable Talk · December 23, 2026

- Drag, minimize or pop out Talk while using other parts of Relay. Switch to text-only replies without turning off the microphone.
- Choose and preview a local voice. The optional pack adds Heart, Michael, Bella and Adam alongside available Windows voices.
- Change voice, speaking speed, spoken replies and reply length through Talk or Personal Chat. Preferences persist after restart.

## Start with a goal · December 23, 2026

- Start **Talk with Relay** from Personal without typing first. Allow desktop actions for the conversation if needed. Moving the mouse is fine. Escape ends Talk and stops its active Relay task.
- Ask Chat or Talk for work directly. Relay can choose file analysis, Office creation, desktop controls, search or automatic rendering. A public lookup can feed a sourced document in one request. Private file data and earlier messages stay out of the search query.
- Request a still, short video or animation without uploading a workflow. Relay uses local ComfyUI, can generate a starting frame and can fetch missing supported Wan model files. Render receipts include video preview and download.

## Talk with Relay · December 23, 2026

- **Talk with Relay** adds optional spoken questions and answers during Desktop and Live Desktop tasks. Ask about progress, follow up, pause, resume or stop. Regular Desktop also has a resume button if the mic disconnects.
- Kept 2048 direction commands in the game. Fixed a pause that could get stuck while its first board became ready.

## Live Desktop 2048 · December 23, 2026

- Relay can play an open Firefox 2048 board, explain a move and stop at a win or game over. Corrected the tile colors that interrupted play during Windows testing.
- Added optional voice controls for one game. Pause, resume, stop, ask for status or a reason, or request a direction. Replies appear on screen. The microphone stays off unless enabled for that task.

## Firefox game requests · December 23, 2026

- Desktop recognizes a browser launch followed by a request to play or pick a game. A vague plan now uses a built-in choice. Relay rechecks an unclear board before considering more input.

## Reason, Execute and Learn · December 23, 2026

- Desktop rechecks work in progress, revises stalled plans and can finish as soon as the requested result is visible. Live Act can continue in four-step increments with confirmed progress.
- Agent verifies simple lists of named Relay Files under automatic saving, reports the actual copies and identifies unfinished work. Fixed a progress count error for requests with an image.
- Personal Desktop chats can remember a planning or screen capture method that recovered a successful task. Inspect or clear those preferences from the Desktop access menu.

## Windows offline verification · December 23, 2026

- The [review and Live Desktop merges](docs/STATUS.md#implementation-checkpoint) each passed a fresh offline launch and restart. Windows recorded no external connection attempts, nonlocal DNS queries or lost trace events in either isolated workload. The restart guide now reflects the eight saved files checked by Relay.

## Live Desktop across apps · December 23, 2026

- Choose **Entire desktop** for one Live task or choose one window. Each request starts in **Guide me**. **Act for me** can switch between eligible applications. Stop or Ctrl+Shift+F8 ends control.
- Added native focus and text checks for Rich Edit fields, including Notepad. A verified first line can become the tab title. Unrecognized title changes and duplicate actions still stop the task.
- Tested the normal Windows app with local Qwen. Guide pointed without editing. Act entered the requested sample once and switched between Calculator and Notepad. Stop and Ctrl+Shift+F8 interrupted control. Physical mouse takeover still needs confirmation.

## Windows candidate verification · December 23, 2026

- Documentation only. Recorded the [exact tested revision, source ZIP checksum and recovery instructions](docs/RELEASE_CANDIDATE.md#reproduce-this-build). The disconnected repeat passed with complete process accounting. The earlier incomplete measurement and remaining hardware checks stay visible in the [status record](docs/STATUS.md#implementation-checkpoint).

## Unreleased · Windows release rehearsal · December 23, 2026

- Check the profile before startup writes and rehearse packaging, migration and recovery in disposable folders. Improve labels, contrast and sidebar keyboard controls. Limit actions on attached documents to the current request. See [release checks and remaining gaps](docs/RELEASE_CANDIDATE.md).

## Unreleased · Offline review and project reminders · December 23, 2026

- Choose Quick, Standard or Deep under Settings → Review depth. Standard checks simple arithmetic and explicit answer formats and allows one local repair. Deep can also review plain text. Check the activity log for unresolved drafts and unverified model judgments.
- Memory → What improved shows arithmetic and format reminders from checked corrections. Pause or reset them locally. Temporary chats, memory-off work and tool actions cannot teach reminders.
- Print-log answers now check the requested percentage against the original row values independently. Persistent disagreement stops the calculation after one reread.

## Unreleased · Opt-in issue reader · December 23, 2026

- Added an optional PC-only GitHub issue reader for a single repository. It requires a dedicated GitHub App, explicit sign-in and manual refresh. The feature stays disabled by default.

## Unreleased · Live Desktop and image transcription · December 23, 2026

- Start Relay normally and pick **Live Desktop** in Personal to point at a control or act in one selected window. Start each task explicitly. Move the mouse, press a key or use Stop to take over. The selected window expires with the task. Use **Stop & dictate** to prepare another instruction.
- Choose **Read exact text** with one image in Chat to prepare a local transcription request. Check the editable prompt before sending. Scanned PDF indexing still uses Windows OCR.
- Added a [local model comparison](docs/VISION_TRIALS.md) and a [practice form](docs/LIVE_SMOKE.md). Screen observations and microphone commands are discrete. This version does not stream live audio or retain a screen recording.
- Reject Live requests on a busy or paused queue. Recheck the selected native field immediately before typing. A changed focus, unexpected value or unverified outcome stops control.
- Added **Start Live Preview.cmd** for a separate local profile. The Qwen practice run verified a single field entry through the test adapter. Both models read nine synthetic images correctly. Glimmer recovered two table layouts that Qwen missed when correcting Windows OCR. No automatic handoff is enabled.

## Unreleased · Verified region masks · December 23, 2026

- Mask a rectangle of an eligible verified ComfyUI PNG with a solid color. Keep the original and recheck previous copies. The editor does not start a generation job.

## Unreleased · Dependency and material checks · December 23, 2026

- Fixed a dependency-order error on the local planning evaluation. Added checked costs for extra filament, with mass conversion, source cells and final-cent rounding.

## Unreleased · Project assistants and recurring work · December 23, 2026

- Personal and named projects can opt into Tutor, Analyst, Writer or Builder guidance for plain Chat. Personal can repeat standalone Chat prompts or verified print-log reports on a daily, weekday or weekly schedule. Choose whether to skip missed work or catch up once.

## Unreleased · Voice and selected media · December 23, 2026

- Added on-demand local playback for eligible signed-in PC replies, dictation removal in messages and steering, a mass-price calculation and a timestamped video frame picker. Kept tap-to-dictate on signed-in paired clients. Hold Ctrl+Shift+Space to talk in either PC input. Playback and video selection stay on the local PC page. Short Word notes now request a single paragraph by default.

## Unreleased · Desktop practice and verification · December 23, 2026

- Added a signed-in Personal practice window with no submit action. Relay needs an automatic Desktop grant and a matching foreground target before editing its three fields. Windows and page simulations cover partial progress and safe retry. Live browser verification is pending.

## Unreleased · Checked tables, PDF copies and isolated code · December 23, 2026

- Open Analyze tables in Personal to reconcile selected sheet ranges, inspect source cells, review unsupported formulas and save a separate workbook with a linked chart. Recheck the saved copy against its source.
- Check an integer sum and an empty input with a limited Python interpreter in a disposable Windows worker. The table calculator stays available when the worker cannot run.
- Choose PDF in Edit draft for a separate verified plain-text PDF. Unsupported glyphs are rejected before saving.

## Unreleased · Project practice and a checked percentage fix · December 23, 2026

- Open Memory → What improved to see project practice, pause it, forget a case or reset the project’s practice records. Temporary chats and memory-off work are excluded. Live rule adoption is disabled.
- The spreadsheet calculator now handles a fraction of total extra grams expressed as a percentage. It shows the part’s excess and the full job’s overrun.

## Unreleased · Local OCR for scanned PDF pages · December 23, 2026

- In Library, pick an uncovered PDF page and try **Read page with OCR**. Search the result as an estimate. Stop a scan or keep using the text index when English Windows OCR is unavailable.
- Image inputs request zero sampling temperature for more consistent readings. Text-only settings are unchanged.

## Unreleased · Project source library · December 23, 2026

- Open Library on the PC and add selected project files. Search for a word or filename, then open a result to recheck its source passage. Review coverage, missing text and formula exclusions.
- Compare two explicit dated values in matching units and reopen both source lines. Forget removes the index and keeps the file.

## Unreleased · Projects, memory and Temporary Chat · December 23, 2026

- Create named Chat projects with their own uploads, drafts, conversations, reply style and editable notes. Turn memory off without losing the list. Personal keeps the existing files and PC tools.
- Try Temporary chat with the loaded model. Closing clears its turns in Relay. The model host may maintain its own logs.

## Unreleased · Calculate explicit text percentages · December 23, 2026

- Chat and Agent now calculate supported explicit percentages without waiting for the model. The answer shows the division. Mixed kilograms and grams are converted before calculation. Other prompts continue through the regular workflow.

## Unreleased · Saved model roles and optional reviews · December 23, 2026

- Inspect saved role revisions in Settings. Reasoning shares Chat by default. Restore its previous choice without changing other roles.
- Request one read-only second opinion on a finished text exchange. Stop or dismiss it without changing your conversation.

## Unreleased · Verified local renders · December 23, 2026

- ComfyUI now waits for one verified image, shows a preview and preserves the prompt ID and available seed. Recheck an interrupted result without submitting the workflow twice.
- Try the built-in label card with local ComfyUI in the regular PC profile. Offline mode keeps the separate service disabled.

## Unreleased · GPU scheduling and pause · December 23, 2026

- Open Settings to see GPU work and pause new inference. Current foreground work can finish. Resume or restart to continue.
- Dictation no longer requests an extra helper model. Keep using the original transcript for steering while the model is busy.

## Unreleased · Verified calculations and source cells · December 23, 2026

- Attach one supported print log in Chat or Agent. Compare percentages, inspect the chart or table and click a row to recheck its cells. This calculation can run without a model.
- Relay now stops a queued task if it loses a linked source. A failed save of the calculation and its supporting cells rolls back both.

## Unreleased · Search, branches and editable answers · December 23, 2026

- Search messages and titles, rename or pin a chat, archive and restore it, or start a separate text-only branch. Edit in new chat opens an unsent prompt.
- Open Edit draft to revise an answer, compare versions, undo and redo. Save a verified Word or Slides copy on the PC. Unchanged messages keep their place while a later reply updates.

## Unreleased · Appearance and replies · December 23, 2026

- Change theme, accent, text size, density, background and motion in Settings. Focus hides distractions until you press Escape. Replies can show headings, lists, code and tables.
- PC owners can choose a reply style, skip it for one request and restore the previous style. Maker, Study and Home are writing presets. Project separation comes later.

## Unreleased · Image selections and Agent reading · December 23, 2026

- Choose **Crop** next to an attached image. Drag, use arrow keys or enter exact pixels. **Use crop** attaches a new PNG. Inspect its source from the message after sending. The original stays in Relay Files.
- Fixed an Agent failure caused by asking a file reader for an image. A mistaken image read can get one direct visual retry. The app now keeps its web assets together until the next server restart.

## Unreleased · PC connections · December 23, 2026

- **Settings → Connections** shows chat folder permissions, local Git branch pointers, Office capabilities and workflow availability. Import read-only mail or calendar snapshots on the PC. Disconnect clears the active preview while preserving the original export.
- Added [offline adapter checks](docs/DISCONNECTED.md) and an isolated fake service for duplicate delivery, ambiguous destinations and timeout recovery. No live accounts are connected.

## Unreleased · Verified Word and Slides copies · December 23, 2026

- In Word or Slides, **Create and save a copy** creates a separate document in Relay Files and verifies the text. **Send** leaves a draft for review. Disable copies in Settings at any time. Folder targets, scheduled work and linked chats keep the review path.
- A resumed copy checks the saved receipt, the original session, grant and input files. Re-enabling auto-save cannot restore an earlier job’s permission. Retrying a generic failure cannot opt that job into a new automatic workbook operation.

## Unreleased · Resume a draft · December 23, 2026

- Open **Drafts** on the signed-in PC to resume a question with its text selection, attachments and linked chats. Relay checks file names, sizes and modification times. Review the sources before sending. A draft does not grant access, schedule a task or send anything.
- Up to eight drafts are stored locally in that browser. Relay drops entries older than 14 days when it next reads the list. Sign out to clear the active session’s drafts. Use the browser’s site-data controls to remove all older sessions. Avoid entering secrets.
- Added a [dry run and explicit file additions](docs/OFFLINE.md) for offline interface updates.

## Unreleased · Disconnected Windows verification · December 23, 2026

- Added a [disposable Windows test](docs/DISCONNECTED.md) for the offline installer, Relay server, HTTP client and native model engine. The calibration observed a deliberately blocked connection. No external Winsock or nonlocal DNS attempts appeared during setup, inference or restart.
- Verified a clean install from local wheels, restart, model choices, clear and covered screenshots, calculations, Word and Excel exports and recovery without duplicate files. The trial uses a private native CPU model server. A separate desktop provider and browser need their own coverage.
- Recorded environment, folder and listener fixes in the [build issue log](docs/ISSUES.md). The ordinary launcher and working profile remain separate from the test.

## Unreleased · Offline diagnostics · December 23, 2026

- Found that the phone helper accepted the offline app and the Qwen shortcut could start LM Studio before checking the active profile. Both launchers now check the profile first. Unknown running versions require a restart. Offline Settings explains how to restore the local model.
- Added disposable missing-wheel and missing-projector rehearsals. Both failures stopped before installation, explained the missing item and preserved the original offline kit.

## Unreleased · First Windows implementation · December 23, 2026

- Preserved the working Windows client with voice, linked chats, vision, file permissions and desktop control in [PR 23](https://github.com/dr3whop/Relay-PC/pull/23).
- Added required Python and JavaScript checks, a [live evaluation runner](docs/MEASURE.md), local model comparisons, one-step role restore and a Qwen3.5 startup preset.
- Added a separate [offline installer](docs/OFFLINE.md) and runtime limits. System-wide disconnected testing is still open.
- Migrated existing jobs and files to a PC-only workspace. Paired sessions have separate chats, files and queue limits. The optional PC greeting now stays in local preferences.
- Added [verified print-log copies](docs/WINDOWS_BUILD.md), restart receipts and source-based percentage calculations. Tested an actual Excel launch and cancellation. Back up the stopped profile before updating. Earlier clients do not understand the workspace boundaries.

## Unreleased · Start and resume instructions · December 23, 2026

- Added a [development checkpoint](docs/STATUS.md#implementation-checkpoint) and project instructions for starting from the latest verified result. No login trigger, background process or runtime change.

## Unreleased · Full PC control · December 23, 2026

- Made full PC control a core goal in the project overview and roadmap. Added a [desktop control plan](docs/APPS.md#full-pc-control) with Windows input, screen reading, browser actions, Stop, verification and rollback.
- Documentation only. The 1.0 review step and existing Windows permissions remain unchanged.

## Unreleased · Project guides and example files · December 23, 2026

- Added [current status](docs/STATUS.md), [a guide index](docs/README.md), setup resources, a [build plan for 22 issues](docs/BUILD.md) and the [first engineering steps](docs/FIRST_BUILD.md).
- Added four synthetic inputs, two offline design previews and a checklist for future changes. Separated app setup from offline certification and documented job ownership before automatic actions.
- Rechecked the original 11 simulated cases on Linux. Both example table formats returned 600 g planned and 690 g used. Windows and live model results remain pending.
- Documentation, examples and contributor templates only. Application behavior, dependencies, data format and access settings are unchanged. No new software release.

## Learning from mistakes · December 23, 2026

- Planned independent verification, limited automatic corrections, idle regression tests and reversible project preferences in #22.
- Added an example with two different percentage questions, follow-up cases, local progress measures and a model upgrade check.
- Planning only. Relay 1.0 behavior, data collection and scheduled work are unchanged.

## Personal workspace and model upgrades · December 23, 2026

- Planned a personal home screen, focus view and independent project preferences. Added a continuity check for drafts and evidence.
- Documented role assignments, how to compare a new model and how to restore a working configuration. Added preflight and recovery checks to the patch template and test guide.
- Tracked in #20 and #21. No runtime, installation, model selection, background checks or profile data changed.

## Roadmap revision · December 23, 2026

- Prioritized offline operation, single-model measurements and a source viewer before expanding to several models.
- Added model trials, an app permission plan, a workspace design and 20 synthetic acceptance cases. These are proposed features and tests.
- Separated live accounts and phone access from the offline release. Tracked the additional work in issues #9 through #19, including a no-prompt Full Access design for the owner.
- Documentation and planning only. Application behavior, dependencies and data format remain unchanged.

## Unreleased project setup · December 23, 2026

- Preserved all 18 files in the Relay 1.0 Windows distribution, byte for byte.
- Added the first-session checklist, a guide for cloning the project and Git rules to keep private data out of source control.
- Defined eight milestones with test criteria, issue and pull request templates, and a recovery plan.
- Added optional local checks with a timestamped Markdown report. The original launcher and application logic remain unchanged.
- No database migration or changes to the application dependencies.
- Eleven simulated tests passed in the preparation environment using Linux and Python 3.12. Real Windows startup, GPU performance, phone access and image recognition remain unverified.
- To undo the project setup, stop the app and return to the previous working source folder. Preserve private data and run only one copy.

## Relay 1.0 · Existing baseline

Local chat and tools, notes, document workflows, an approval queue, scheduled work, optional phone access and ComfyUI queue submission. Image recognition inside Relay and automatic model switching remain on the [development plan](docs/PLAN.md).
