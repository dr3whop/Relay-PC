# The Relay workspace

[Roadmap](PLAN.md) · [Workspace issue](https://github.com/dr3whop/Relay-PC/issues/10) · [App permissions](APPS.md) · [Example data](EVALUATION.md)

**Design objective** · Let the user move from a question to a verifiable answer, editable work and an automatically executed action without losing the conversation. Keep Relay’s mountain mark, deep green, warm paper background and amber accents. Make a dark theme available. Show Full Access and a single Stop control. Use existing account permissions automatically.

## In the app

**Today** places the Chat composer above scoped work, upcoming checks and recent outcomes. Use the desktop rail or the iPhone bottom bar to reach **Chat** and **Workspace**. Settings stays in the iPhone header. On the PC, open **Appearance → Use previous layout** to switch back to the older navigation. The setting belongs to this browser.

On the PC, open **Settings** and select **Appearance**. Your choices stay in this browser for the current PC session. **Focus** is temporary. Escape returns to the regular layout. **Reply style** saves the choices used for new Chat and Agent requests. Choose **Restore previous** to undo the last change. Maker, Study and Home currently set writing preferences. They have no effect on permissions or model selection.

Open **Search chats** in the sidebar to search titles and messages. Select the menu beside a result or **Manage chat** below a conversation to rename, pin, archive or undo the last change. A query includes archived chats. Empty search shows recent chats. Lists show up to 100 results.

**Branch** includes up to four completed turns through the reply you selected. **Edit in new chat** copies the question and uses earlier turns only. Both open an unsent text-only Chat. Review the draft before sending. Remove the history chip to use files or change mode. Neither operation copies permissions.

Choose **Edit draft** below a completed answer. Use **Compare**, **Undo** and **Redo**. This tab holds eight working drafts with up to 16 revisions each. Save before reloading. For eligible PC answers, **Save a new copy** writes and reopens a Word or Slides file using the PC document permission. Check Tasks if a save is interrupted. Download the result from its receipt in the chat.

## Keep projects separate

Open the sidebar and choose **Project → New project**. The original PC workspace is **Personal**. Returning there restores its existing conversations, files and tools. A named project starts with Chat, project uploads, linked conversations in that project and its own reply style. The PC’s model selection is shared. Use Personal for desktop and folder grants, Agent actions, Office copies and ComfyUI.

- **Memory** lists the notes for the selected project. Add, edit or remove one, or turn off **Use saved notes in this project** to keep the list without supplying it to new responses. Turning it off leaves existing messages unchanged.
- **Temporary chat** uses the loaded model and the last eight exchanges that fit its text limit. Close the dialog to clear it. Relay does not add these messages to drafts, notes, history or the job database. LM Studio may keep separate logs. Anything you copy stays on your clipboard.
- **Files** accepts separate uploads with the same label in different projects. In a named project, removing a file requires confirmation and affects only that project. A replacement gets a new name so earlier links cannot point at its contents. Earlier answers remain in history.

Switching reloads the workspace and keeps the selected project for this PC sign-in. A second tab sharing the sign-in refreshes on its next check. An older request cannot send to a newly selected project. A new PC sign-in starts in Personal. The signed-in owner can switch between all PC projects. This is organizational separation within Relay. It does not provide separate Windows accounts or encryption.

## Check a print log

In Chat or Agent, attach the [sample workbook](samples/print-log.xlsx) or [CSV](samples/print-log.csv) by itself. Choose **Compare print log percentages**, then Send. The sample uses Part, Planned_g and Used_g. Select **Parts tray** in the chart or table to reopen cells B3 and C3. The chart shows up to 12 parts and includes the selected row. Totals use the full log.

The 66 g above plan represents two different percentages. Dividing by the full log’s 90 g excess gives 73.3%. Dividing by this part’s own 240 g plan gives 27.5%. Zero denominators stay undefined. If the source changes, attach the new version before asking again. Old answers remain visible for reference.

## Pause GPU work

Open **Settings → Relay GPU queue** on the PC. **Pause queue** lets an active foreground request finish and holds new inference until you resume or restart. A waiting chat still has a Stop button. Try stopping a paused request, sending a second question and selecting **Resume queue**. The first should stay stopped.

The queue reports requests that have reached the GPU reservation. Other scheduled work can still be waiting in Tasks. Device memory and load include other programs when those readings are available. Pausing does not unload your models. Raw dictation remains available while the model is busy. Text cleanup can use the configured Chat model when free.

## Try the designs

Open the HTML files from a clone or a downloaded copy. They are standalone examples with invented data. No application, account or model is connected.

- [Workspace and connections](previews/workspace.html) · Select the tray bars, check the source cells, edit a sample draft, stop a replay and explore app controls.
- [Personalization and models](previews/personalization.html) · Change the appearance and response style, edit a draft, then compare a simulated model and restore the previous assignment.

The [build guide](BUILD.md) tracks implementation. Example scores and buttons in these designs do not represent working integrations.

## A personal home screen

Start with **Home**. Use the existing [mountain mark](../web/logo.svg) and [ridge illustration](../web/ridge.svg) in a quiet welcome area that disappears during work. Put a single large composer directly below the greeting, then a short **Continue** list. The owner can hide the greeting or recent items. On a shared screen a privacy control replaces titles, thumbnails and names with generic labels until restored.

- **Left rail** · Home, projects, pins and search. Keep personal settings and Models near the bottom. Move development plans and diagnostics out of the working area.
- **Center** · Use a legible system sans for controls, a single serif headline, strong text contrast and tabular figures. Use 8 px spacing increments, a 16 px starting text size, visible focus outlines and generous targets. Reserve amber for an item needing attention. Use icons with words. Show GPU or model details on demand.
- **Continue** · Restore the project, selected conversation, draft, exact source and last useful view. Identify a missing or changed source before showing the old selection. Never rerun a task by reopening it.
- **Focus** · Collapse the rail and hide optional illustration, activity history and secondary panels. Leave the working draft, active project, Stop and capture indicators visible. Escape returns to the prior layout. Disable motion when requested.
- **In progress** · State the current operation, such as “Reading page 3 of 5”. Show measured progress only. At completion show the answer, evidence and useful next action. Show **Retry failed step** only where safe. Recover a draft after a crash.
- **Information design** · For spreadsheets start with the key number and a chart linked to exact cells. For a document show changes with accept, revert and saved versions. For images offer a marked crop and original. For a coding job show a diff and test status. Use a plain answer for an ordinary question.

## Make it yours

**Personalize** opens a live sample. Let the owner set a preferred name, assistant name, initials or local avatar, System/Paper/Midnight theme, accent, text size, spacing, scenery and a preferred starting project. Reset appearance separately from saved facts. A clean install should work immediately with no setup wizard. Keep the display identity separate from account authority.

| Example project | Only this project knows | Useful one-click action |
| --- | --- | --- |
| Maker | Printer and material, units, local price per kilogram | Check material cost and show the calculation |
| Study | Preferred revision style and current rubric | Keep my wording and flag missing criteria |
| Home | Project measurements, preferred units and shopping list | Turn measurements into a cut list and flag gaps |

Offer **Brief**, **Step by step** and **Detailed** answers. Apply the current request first, project defaults second, then personal defaults. Preferences cannot grant tools or provider access. An optional **Used for this answer** disclosure lists the actual saved settings with edit, forget and “ignore this time”. A correction to today's calculation need not change tomorrow's default.

**Privacy and recovery** · Store appearance and response defaults separately from project memory and the model registry. A temporary chat may keep the theme but reads no saved personal or project facts, adds no history and never appears in Continue. Let the owner view, export, reset or delete selected settings locally. Preview what an import changes and keep a recoverable copy. Exclude credentials, app grants, raw chats and model files from a style export. Respect project boundaries on search, resume and backup restore.

**Build order** · Start with appearance, names, answer length and a resumable draft alongside [the workspace](https://github.com/dr3whop/Relay-PC/issues/10). Follow with scoped project preferences and editable memory under [personalization #21](https://github.com/dr3whop/Relay-PC/issues/21) and [memory #6](https://github.com/dr3whop/Relay-PC/issues/6). Keep the [model manager](MODEL_UPGRADES.md) in Settings. Chat defaults to Auto. The operator can compare, change and restore one role without reconfiguring any project.

**Continuity check** · Pin a sample Maker draft, select the tray cells and change the theme. Visit Study and confirm it cannot retrieve Maker details. Switch just the vision model between tasks, restart offline and resume Maker. Confirm the evidence, draft, theme and applicable defaults. Restore the previous model and repeat. Reset just the accent and verify the work is untouched.

## Review a draft locally

In **Settings → Review depth**, choose a level and save the model selection. This choice applies to new requests in the current runtime profile. Response speed is a separate model setting.

| Depth | What happens before the answer appears |
| --- | --- |
| Quick | Keep calculator, source and format checks. Remove a single Markdown wrapper around valid JSON when JSON alone was requested. Skip extra model calls. |
| Standard (default) | If a supported format check fails, ask the same local model for one repair. Check the replacement against the entire detected format. |
| Deep | Also review eligible plain replies for missing requirements and mistakes. The model can keep the draft or propose a replacement. The activity log labels model judgment as unverified. |

Try “Give exactly 3 bullet points about layer height.” Or ask “Describe the moon in at most 10 words.” For JSON, end with “Return only JSON.” Relay checks simple English instructions, one bullet per line and whitespace-separated word counts. A passing check establishes the requested shape only. A conflicting request such as “two bullets per material” can need human review.

On a signed-in PC, Chat and Agent can check a plain answer before publishing it. For “What is 37 * 14?” the local calculator supplies **518** even if the draft is wrong. This check recognizes two signed integers with addition, subtraction or multiplication. Existing percentage and print-log calculators continue to handle their own questions. The print-log checker independently verifies the denominator and rounding, then rereads the original once on disagreement.

The optional review pass has no tools. It uses the same local model and a bounded copy of the request, draft and recent conversation. After any tool use, steering, continuation, retry, attachment, link or file grant, Relay skips that pass. Project assistant profiles and recurring tasks keep their own instructions and do not teach reminders. Exports and desktop actions keep their own safeguards. Stop cancels the check. When a repair fails, Relay keeps the original draft with an activity note. Use **Second opinion** separately for a manual review.

## What improved

**Code changes.** On the PC, open **Memory → What improved** after two first attempts miss the same check in the last five graded tries. Select **Review code** and check the example, scope and Python function. **Approve & test** lets Relay write the function and activate it only after all checks pass. Look under **Code changes** for the result and **Roll back**. [See supported changes and automatic recovery](LEARNING.md#approve-a-change-to-relays-code).

**Review reminders.** A fresh PC Chat or Agent task can teach a reminder after a wrong standalone integer or a failed format check receives a checked correction. Relay saves a fixed check name, such as bullet count, the supporting job reference and scope metadata. A later matching request uses the new count or a fresh calculation. The lesson contains no copied draft, prompt, number or model-written instructions. Normal chat history still includes the conversation. Deep review by itself cannot teach an assertion.

Try “Calculate (8 + 4) * 3. Return only a number.” Expect 36. Start a new Chat and try “What is 2 + 3 * 4? Reply with only a number.” Expect 14. Relay records first and final results separately. A correct first answer needs no new reminder. Ask “What have you learned?” in Personal Auto or Talk. [Recent checks and suggestions](LEARNING.md#what-relay-learns-today) explain what changed and what still needs work.

Open **Memory → What improved** to see reminders for this project and model settings. Pause learning to stop use and collection. Reset learned changes or delete the supporting chat to remove a reminder. It expires after 90 days. A reminder applies only to matching fresh turns with the same effective model, profile and configuration. Changing models, turning off memory or starting a temporary chat prevents reuse. No model weights change.

Under **Settings → Learning**, show a short local history of [learned changes](LEARNING.md). No rating prompt after each task. Show a small **Checked** link on an answer when a source or tool supports it. Keep unresolved checks visible.

**Example entry** · “Maker · Checked which total a percentage refers to. The earlier answer used the tray budget. Both new examples passed. No follow-up work yet.” Expand to see the scope, check, evidence, affected version and the last time this method ran. Separate practice results from real follow-ups. Offer **Undo** to revert the change, **Forget** to remove its supporting case and **Pause learning** to stop new collection and testing. Make inferred style choices editable alongside explicit preferences.

## The working screen

| Project rail | Conversation | Work panel |
| --- | --- | --- |
| New chat, history search, pinned projects and local app shortcuts | Question, attachments, concise result and evidence links | Chart, source cells or editable output for the selected result |
| Tasks and recent actions | Short progress events, retry, branch, stop and copy | Change history, original/current comparison, undo and direct export |
| Connection status and settings | Composer with file drop, paste, dictation, route picker and send | Connection details, last read and permission controls on demand |

On a desktop, start with a collapsible navigation rail around 220 px and open the work panel only for a useful result. Keep text lines readable. Let the panel expand to half the window or full width. On a narrow display, present one pane at a time. A **Back to chat** control restores the selected message, draft and keyboard focus. Keep the composer above the on-screen keyboard.

### Example from the test pack

The user attaches a print log and asks why filament use rose. Show the answer first. The three jobs used **690 g**, or **90 g over plan**. The parts tray accounts for **66 g** of the overrun. Present grouped bars and an accessible data table. Clicking the tray result selects **B3 and C3**. At $20/kg, show **$1.80** in additional cost. A draft can be edited locally and previewed or saved directly on request.

## One request across apps

The default screen has one composer and an Auto route. The owner can say “Open the print log, check my totals, save the corrected workbook and open it.” Relay chooses the tools, completes each step without a confirmation prompt and shows a short result with the output path. Stop cancels unfinished steps. Display exactly what was completed. Offer Undo for actions with an available rollback. Show provider sign-in only when the provider requires it.

## Interaction rules

- **Chat** · Default to Auto. Quick calls the selected local model once for simple questions. Review verifies with tools or a second pass. Research searches permitted local sources. Show the selected model, active tool and elapsed time on demand. Do not expose raw internal reasoning.
- **Files** · Preview PDFs, slides, spreadsheets, audio and images. A reference opens the exact page, cell range or crop. Highlight missing or skipped content. Don’t mark a statement verified unless the supporting operation succeeded.
- **Editing** · Keep the original immutable. Show the current draft, comparison, revision list, undo, copy and save. For code, show a diff and test results. For images, show before/after, selected region, generation settings and an export action.
- **Connections** · A compact chip shows This PC, Home network or Internet services. Display each connection’s allowed data, last access, project and revocation. Do not show a green connection indicator based solely on installed software.
- **Activity** · Use explicit states such as queued, reading, loading model, calculating, verifying, acting, stopped and failed. Show a plain-language failure with retry or an alternative. Preserve drafts on failure and avoid submitting twice.
- **Privacy and accessibility** · Temporary chat, per-project memory off, clear local activity, large targets, screen-reader labels, keyboard navigation, visible focus, 200% zoom, restrained motion, high contrast, chart descriptions and data tables. A microphone or screen capture requires a visible indicator and immediate stop.

## Verify a local image

Use the regular PC profile and a trusted local ComfyUI server on `127.0.0.1:8188`. A different local port can be set with `RELAY_COMFY_PORT` before starting Relay. The separate service stays disabled in the offline profile.

1. Copy [label-card.json](samples/label-card.json) into `%LOCALAPPDATA%\RelayPC\Workflows`. This example uses built-in image, mask and text overlay nodes and needs no model checkpoint.
2. Choose **Use ComfyUI**, select the card and choose **Use this workflow**. Type a short label. This template uses the message literally. Detach any files and linked chats.
3. Check the label and choose **Approve & queue**. The receipt shows the prompt ID while Relay waits. **Image file verified** means the saved file was reopened and matched the returned image. Look for a dark green card with a white label and amber stripe. A seed appears only when supplied by a supported sampler.
4. **Stop** ends Relay’s checks. A job already accepted by ComfyUI may finish there. If a confirmed ID is available, use **Recheck render** in the same signed-in session after restarting Relay. If the ID is unknown, inspect the ComfyUI queue before making a new request.

## Build on the existing web client

1. Keep [the web client](../web/app.js) and its loopback service. Separate conversation state from rendering. Update just the changing message so streaming does not reset selections, edits, scrolling or focus.
2. Use a small typed set of views such as paragraph, code, source, table, chart, draft, media, progress and action proposal. Validate sizes, source IDs, local file IDs, units and series against actual tool results. An invalid block falls back to escaped text. Only the application can construct action controls.
3. Package UI assets locally. Consider [markdown-it](https://github.com/markdown-it/markdown-it) with HTML disabled, [DOMPurify](https://github.com/cure53/DOMPurify) as a second layer, [KaTeX](https://github.com/KaTeX/KaTeX) for formulas, [Apache ECharts](https://github.com/apache/echarts) for charts and [PDF.js](https://github.com/mozilla/pdf.js) for page previews. Keep the existing [content security policy](https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/CSP) restrictive. Reject generated scripts, network resources and executable chart formatters.
4. Test real keyboard use, mobile width, enlarged text and long documents against [accessibility guidance](https://www.w3.org/WAI/WCAG22/quickref/). Verify table and chart agreement, cancellation during model loading, draft persistence and the activity history.

## Product references

Use familiar patterns from [interactive responses](https://help.openai.com/en/articles/20001598-intelligent-ui-in-chatgpt), [projects](https://help.openai.com/en/articles/10169521), [study mode](https://help.openai.com/en/articles/11780217-using-study-mode-in-chatgpt) and [multi-source research](https://help.openai.com/en/articles/10500283-deep-research-in-chatgpt). Adapt each to Relay’s single-PC permissions and local evidence. The interface described here is a target for implementation.

## Search a project library

1. On the PC, add a file in the current project. Open **Library**, choose the file and select **Add file**. Only the selected files enter the local search index. Review **Coverage details** for missing pages, truncation and excluded formulas.
2. Search for one to ten words in a passage or filename. Try a phrase unique to physical page 41 in a longer PDF, then try a label on the second worksheet. Select a result to reopen the text from that location. Slide numbers follow presentation order. Word locations refer to body paragraphs. Plain text locations count blank lines. Results open a text excerpt in Relay.
3. Put `2026-03-01 | Fixture target: 24 units` and `2026-04-01 | Fixture target: 21 units` in separate text files. Add both files. Search for **Fixture target**. Open each citation in the comparison and confirm both values. A disagreement on the same date shows a conflict. Comparison uses explicit dates and a limited set of units. File timestamps do not establish which version is correct.
4. Select **Forget** to remove one index. The original stays in Files. Removing a named project upload removes its index too. If an original changes on disk, refresh and reindex the file. Old citations cannot silently switch versions.

Search is local to the active project on the PC. It quotes text without sending it to a model or following instructions inside it. The local database contains indexed text. Forget is a logical removal and does not erase prior backups. Each project can index up to 24 files, 32 MiB of inputs, two million text characters and 12,000 passages in total. A search shows up to six matches. Missing coverage can hide other answers.

## Read a scanned page

Add an image-only PDF to Library on the PC. Select a page without text and **Read page with OCR**. Search for a word in the picture. Open the result and check the page number and text against the PDF. The label **OCR estimate** stays visible because recognition can misread letters or digits. Estimates do not enter dated comparisons.

The English (US) reader needs 64-bit Windows, the installed OCR language, .NET Framework compiler and Windows Runtime contracts. Each attempt handles one page in a PDF of up to 160 pages and 8 MiB, with up to 8,192 recognized characters. It has a 15-second deadline. **Stop OCR** cancels unfinished work. Refresh after stopping to see whether a page was already saved. Searchable estimates stay in this project until the index is forgotten or its source replaced. No recognition runs just because you open or search the Library.

## What improved

On the PC, use a fresh Chat with the example print log. Ask “What fraction of the total extra grams came from the parts tray, as a percentage?” The built-in calculator checks the rows and reports 66 of 90 g. Open the tray’s cells and confirm that 306 g was used against a 240 g plan.

For a separate practice example, ask “What fraction of the combined overrun came from the parts tray, as a percentage?” with the same attachment in a new Chat. The model answers normally. Open **Memory → What improved**. Refresh after the queue becomes idle. The practice score compares a narrow calculator wording change against synthetic logs and controls. A model can already have answered correctly. The trial leaves that original answer intact and cannot promote itself.

**Pause learning** stops collection and trials. **Forget case** removes the current practice record. **Reset learned changes** removes this project’s records across model settings. A regression block survives a reset. Undo is reserved for an enabled rule. Project memory off, Temporary Chat, paired clients and action jobs do not contribute. New results depend on the source and project still being available. Outcomes store references, hashes, settings revisions and counts, with a 90-day eligibility limit and up to 64 cases per project. A status check or newer collection clears stale cases. The original conversation and attachment retain their normal lifecycle.

## Analyze tables

1. In Personal on the PC, upload the example [print log](samples/print-log.csv). Open **Analyze tables**, select the CSV and choose **Read file**. Check the header, range A1:C4 and item, planned and used columns A, B and C.
2. Select **Analyze**. The differences should read 12, 66 and 12 g. The total is 690 g used minus 600 g planned, or 90 g. **Save verified copy** creates a separate editable workbook with a linked chart. Use **Recheck saved copy** to compare the exact saved version and original. Editing or resaving the workbook can invalidate its receipt.
3. For an Excel workbook select a visible sheet and choose **Add range** for another table. Up to eight non-overlapping ranges and 2,000 data rows can use one common unit. Recognized headers include Planned_g and Used_g. If both omit units, choose one explicitly. Relay does not convert between units here.
4. Include a trailing Total row only when its checkbox is selected. In each quantity column a literal total or SUM over precisely the selected detail cells is checked against those cells. Missing formula caches are flagged. A conflicting cache or unsupported formula stops that analysis. Use literal values in a separate copy if needed.
5. For whole-number differences select **Check differences with code**. Review `print(sum(differences))`, then **Run checks**. The sample should return 90 and the empty list should return 0. A passing pair says nothing about inputs outside these two examples.

**Stop** before publication prevents saving. If you stopped late or lost a response, check Files and use **Retry same export** where available. It uses the previous request ID. Starting a separate request and saving can create another workbook. The browser keeps limited request fingerprints and IDs in tab storage. A later tab may lack that recovery information.

## Save a PDF

Open a completed PC reply in Personal and select **Edit draft**. Review your text, choose **PDF** under **New copy format** and select **Save a new copy**. The verified file appears in Relay Files. Add the PDF to Library to search it. The original answer stays in the chat.

This is a plain-text US Letter export, including literal Markdown symbols. Tabs expand to four-column stops and line endings are normalized. The limit is 50,000 characters and 40 pages. The bundled font supports a limited character set. Use Word for unsupported characters. The PDF writer is available only for explicit edits. Model file tools cannot select it.

## Media gallery files

On the signed-in PC, open **Media gallery** for the selected project. In Personal, previews and downloads check the version shown on the card. If Relay says the file changed or is unavailable, reopen the gallery and select the version you want. Named project downloads use the selected file ID. Switching projects dismisses the old selection. Check your browser's downloads to confirm a transfer finished.

## Voice and selected media

- On the PC, hold **Ctrl+Shift+Space** in the prompt or steering field and release to transcribe. You can also choose **Dictate** by the prompt or **Dictate guidance** in Steer. Stop to transcribe or Cancel to discard. **Remove dictation** restores any text you replaced. If you edited the result, remove the words manually to preserve later edits. The draft can be saved as text. Relay does not keep the recording. Once sent, text follows the normal conversation retention rules.
- Try “Use 0.9 kilograms at $20 a kilo.” The checked result is **$18.00**. If a rewrite changes the amount, choose **Use original** before sending.
- Select **Read aloud** on a finished plain Chat or Agent answer from this PC sign-in in the current project. The limit is 720 characters. In regular Personal, Relay uses the [selected local voice and speed](LIVE_DESKTOP.md#move-the-conversation-and-choose-a-voice). Offline and named projects keep the Microsoft David worker. **Stop reading**, hiding the tab, changing chats, signing out or beginning dictation ends playback. A missing voice or blocked microphone leaves typed input available.
- In Chat or Agent, open **Attach files → Choose a video frame**. Pick a seekable MP4 or WebM up to 256 MB and six hours. Select the time, review the preview and confirm the still. The browser decodes the video locally. Only the PNG enters Relay Files or the selected project. Check the actual frame, as browser seek precision varies. Remove the saved image separately if needed.
- Paired clients keep tap-to-dictate through the authenticated private connection. Hold-to-talk, playback and video selection are PC only. The local media controls do not request camera access.

## Project profiles and schedules

Open **Memory** on the PC and choose **Tutor**, **Analyst**, **Writer** or **Builder**. Add up to two project TXT or Markdown files of up to 2,000 characters each. The name and reference count appear in the composer for an immediate text Chat without attached files, linked chats, branching or tool permissions. These are model instructions. Review the answer. Guidance does not grant access or guarantee a particular reply.

Relay checks the identity and contents of each reference before using it. The model sees the text as untrusted data. Replies can quote the reference and remain in chat history. Removing the file or disabling memory interrupts affected work. After turning memory back on, explicitly reactivate the profile.

For recurring work, open **Schedules** in Personal on the PC. Select a separate text Chat or an authorized print-log workbook copy. Recurring Chat uses no prior turns, notes or tools. A report needs the original unchanged Personal file and workbook grant. It never opens Excel. Choose daily, weekdays or one weekday per week using Windows local time.

- Under **Run when**, choose every scheduled time, a local file or folder change, or an HTTP or HTTPS response change. Use **Check only** to watch a target without creating a Chat or workbook job. For a GitHub branch, use its public commit API URL. For a local system check, use a status file or HTTP endpoint that reports the state you care about.
- The first successful check records a baseline. Later checks skip the task when the target is unchanged or unavailable. Files and folders use metadata, including modification time and size. URL checks compare response bodies up to 2 MiB in the Standard profile. Use a direct URL that works without sign-in, credentials or redirects. Relay keeps the comparison fingerprint and runs the original task on a change.
- **Notify only on change** is selected by default for watches. Schedules shows status updates while the view is open and keeps the 12 most recent outcomes with a timestamp and summary. Unchanged checks stay in history without a notification.
- **Skip** gives a due run one minute to start. **Catch up once** considers only the latest missed occurrence. A missing local hour is skipped and a repeated hour uses the earlier instant. An existing job or a full queue can prevent a run.
- The PC must be awake with Relay running. For Chat the selected model must be available. The schedule cannot wake Windows. Check Schedules after a time-zone, access, project or model change. A stale schedule can pause. Signing out ends the session’s schedules.
- **Pause** stops pending work. Resume schedules a future run. **Cancel schedule** leaves prior chats and saved files intact. Inspect Files after a late Stop. A copy already saved may still exist.

For a restart check, use a disposable profile with a sample log. Schedule a copy two minutes ahead with Catch up once. Close Relay before the deadline, restart after it passes and reopen the result. Restart again and verify the output count, original bytes and saved hash. Repeat with the workbook grant removed. No additional file should appear.

## Edit a verified PNG copy

In Personal, open a finished local render from this PC sign-in. Under **Image file verified**, choose **Mask a region**. Set the left and top coordinates, width, height and an opaque hex color. Compare with the original before saving. Recheck a previous copy from the same dialog.

The tool supports still RGB or RGBA PNG renders up to 2,048 pixels per side. The selected rectangle becomes a solid color. Relay checks the original file identity and hash, compares every pixel outside the rectangle and reopens a new PNG. The same request reuses its copy. A mismatched source or changed result stops verification. Review Files after closing during a save.

The operation runs locally without submitting another ComfyUI job. Generative inpainting and GPU model editing remain separate. A saved original may include information hidden in a copy. Review what you share.

## Canvas and reusable artifacts

Choose **Open in Canvas** below a completed reply. On a wider display, a reply with code or a supported file can open Canvas beside Chat. On a narrow display, use **Back to chat** to close the pane. The artifact picker switches between code blocks, a returned text file and the full response. HTML, Markdown and supported local Mermaid flowcharts have previews. HTML previews show document structure and simple inline styling with scripts, external resources and form submissions disabled. OpenSCAD opens as editable source.
Replies interrupted inside a fence remain in Chat. Canvas lists closed top-level blocks and opens valid UTF-8 text. If Relay reports an unconfirmed save, check Relay Files before sending another request.

To change one passage on the PC, select it in the editor, describe the change and choose **Rewrite selection**. Use **Undo** to go back. **Save as reusable artifact** saves a separate file in the current workspace. Attach that copy to a future chat from Relay Files. Some code formats are stored as text for attachment and use their usual extension when downloaded directly from Canvas. **Edit draft** still provides Word, Slides and PDF copy controls on eligible replies.
