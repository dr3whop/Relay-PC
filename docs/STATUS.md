# Relay on Windows · December 25, 2026

[Start here](../README.md) · [Windows implementation](WINDOWS_BUILD.md) · [Roadmap](PLAN.md) · [Change history](../CHANGELOG.md)

## What works today

Use Chat or Agent to read an image, link related conversations or work with attached files. Dictation works in the prompt and steering controls. Desktop mode can operate Windows in the signed-in session. Review the selected scope before enabling full desktop access.

| Try this | What to look for |
| --- | --- |
| In Personal Auto, ask “What is the latest stable Python release?” | Expand a numbered source and check whether Relay read the page or only found a search preview. |
| Open Personal → Memory → Improve Relay | Select **Find an improvement** with an empty focus. Review the proposed source changes or dismiss them. |
| Open Settings → Results on this PC after [measuring models](MEASURE.md) | Compare sample scores and three warm timings. Restore a previous model for one role. |
| Attach the [example print log](samples/print-log.xlsx) to a new Chat | Choose **Calculate print log differences** and send the request. Relay checks the copy before opening it. |
| Ask what share of the total extra grams came from the parts tray | The source rows give 66 of 90 g, or 73.3%. The tray itself went 27.5% over its own plan. |
| Pair another browser | It starts with its own workspace. Previous chats, files and notes remain accessible on the PC. |

Connections can show a read-only observed manifest for two to four selected Python files in a repository already granted to the current Personal chat. See [selected-file manifest](BUILD.md#selected-file-manifest).

## Implementation checkpoint

### Merged through PR #394

- [#394](https://github.com/dr3whop/Relay-PC/pull/394) adds optional repository queue, dispatch and publication timing. Publication timing ends at the review handoff or completed save. It excludes manual approval time. Synthetic checks cover diagnostic failures and unchanged provider requests.
- [#393](https://github.com/dr3whop/Relay-PC/pull/393) recognizes explicit read-only clipboard summary requests in Personal Chat. Tests use scripted clipboard and model responses.
- [#392](https://github.com/dr3whop/Relay-PC/pull/392) preserves keyboard navigation at the end of a conversation after Jump to latest. Physical phone and screen-reader behavior remain unverified.
- [#391](https://github.com/dr3whop/Relay-PC/pull/391) explains a stale Guide window selection without expanding input permissions. Regression coverage uses mocked Windows observations.
- [#390](https://github.com/dr3whop/Relay-PC/pull/390) keeps Integration Studio Test disabled when the current snapshot reports unsaved setup. Setup and Capabilities stay available.
- [#388](https://github.com/dr3whop/Relay-PC/pull/388) binds a Personal Workspace download to the selected file revision. If the file changed, reopen Workspace and select it again. This check stays separate from Gallery and reviewed Word receipts.
- [#387](https://github.com/dr3whop/Relay-PC/pull/387) checks the saved bytes before registering reviewed output and binds reviewed Word downloads to the saved artifact. Later external replacement can leave a historical job marked complete while its verified download fails.
- [#386](https://github.com/dr3whop/Relay-PC/pull/386) keeps a complete explicitly reattached source group with its correction. Changed or incomplete groups still fail the check.
- [#385](https://github.com/dr3whop/Relay-PC/pull/385) shows device-specific reconnect guidance after session expiry. It preserves focus outside the workspace and ignores replies from superseded sessions.
- [#384](https://github.com/dr3whop/Relay-PC/pull/384) keeps supplied PowerPoint links inactive unless approved in a scoped review on the original signed-in PC. Verified research citations keep their existing behavior.
- [#383](https://github.com/dr3whop/Relay-PC/pull/383) adds local opt-in Python discovery and test timing with the existing gate and report format. Missing timings remain unknown.

See [local model status](MODEL_STATUS.md) for the shipped baseline and native lifecycle qualification limits.

### Chat draft recovery

A response read timeout preserves decoded visible Chat text up to the last received chunk. The task stays failed. Controlled stream checks cover whitespace, cancellation, callback failure and explicit Retry. See [recovery checks](BUILD.md#chat-drafts-after-a-read-timeout).

### Check phase timings

The check command prints separate elapsed times for dependency checks, Python and Node. See [timing fields and limits](BUILD.md#check-phase-timings). All existing checks remain required.

### Chat summaries of an existing file

A chat-only summary with one quoted source can now use the exact readable file in Personal. Scripted tests check the input delivered to the model, refusals and additional actions. They do not establish summary accuracy. See [chat summary checks](BUILD.md#chat-summaries-of-a-quoted-source).

### Quoted filenames

Personal Relay Files lookups now check the entire quoted name against readable sources. Scripted checks cover case differences, missing and denied files, ambiguous matches and explicit attachments. This correction applies to file lookup. It does not give Agent access to unselected files. See [quoted source names](BUILD.md#quoted-source-names-in-relay-files).

### Previous project sources

The PC attachment dialog in a named project Chat can reopen a source from a completed message in the same chat and session. Selection and Send both check the stored file. Isolated Chrome checks at 390 and 1440 pixels exercised the picker with synthetic sources, including a change after selection. See [previous project attachments](BUILD.md#reuse-a-previous-project-chat-attachment).

### Windows setup and sample screenshots

The [README](../README.md) distinguishes published v1.0.0 setup from the v1.1.0 development installer recipe. Screenshots show the Today page and the bundled print-log Word export in Edge on Windows at development revision `b064b40`. The downloaded report was reopened and verified against the sample. Full physical iPhone acceptance remains pending.

### Repository repair journal

The private journal shows the reviewed candidate's suite separately from each requirement. A linked suite records historical evidence. Conflicting save activity hides decisions until a consistent refresh. Synthetic Chrome checks covered narrow and desktop views, denied paired access and stale refreshes. Scripted routing checks covered explicit in-chat delivery and quoted sources.

Code with Relay asks Ora to check every draft against the requested behaviors, including cases outside the selected tests. The journal distinguishes selected test results from syntax checks and explains a decline. Automated fixtures verify the request and display. A passing suite alone cannot establish that every requirement is met.

The opt-in Windows coding journal keeps proposed changes and recovery details scoped to the original PC session in Personal. The Code with Relay form opens a private receipt for review, reconnect and readback. Refresh the receipt to see whether Relay is writing a candidate, checking the original or testing the candidate. Windows fixtures check durable approval claims, reconnect replay after restart, backup and checkpoint evidence, and read-only reconciliation. See [repository repair journal](BUILD.md#repository-repair-journal).

### Project Handoff

The Windows Personal Files view accepts a local goal envelope, creates a journal draft after separate approval, and opens the normal repository picker. The owner selects the Git folder, target and tests. Native work stays linked to the original draft, and a separate decision releases a sanitized result file. See [the handoff workflow](APPS.md#project-handoff) and [verification](BUILD.md#project-handoff).

### Windows worker cleanup

OCR and code workers preserve timeout or cancellation through pipe or temporary-file cleanup failures. Windows checks exercised real OCR, a repository unittest and cancellation of a running repository worker. Those checks observed process exit, drained pipe threads and removed temporary directories under the packaged Python host. Standalone profile registration uses a separate cleanup path. See [Windows worker cleanup](BUILD.md#bounded-windows-worker-cleanup).

### Generated code and Canvas artifacts

Incomplete fenced Chat replies stay visible. Canvas lists explicitly closed top-level code blocks and requires valid UTF-8 source. Relay verifies generated and uploaded copies and blocks Retry after an unconfirmed job save has been recorded. In Windows Chrome, a live Ora reply opened in Canvas, and an edited download matched the saved copy byte for byte. A scripted transport check preserved a truncated reply in Chat, and Stop left no file. The earlier restart check exposed a gap before the failure record. Startup now guards interrupted approved Relay Files writes. Scripted crash checks confirmed that Retry remained blocked across two restarts.

### Coding drafts and retries

Chat keeps visible partial drafts available for copying and checks the preceding draft before using it for a repair. Code with Relay separates malformed replies from the last tested draft and distinguishes a green baseline from a repaired test. Scripted Windows checks cover recovery, scope and opt-in timing. The optional local Chat timing log separates queue wait, preparation, prompt assembly, provider calls and first saved text. Live model quality and browser latency need separate measurement. See [coding drafts and retries](BUILD.md#coding-drafts-and-retries).

### Repository coding saves

Repository coding binds saves to the reviewed branch and commit. A failed or interrupted save can show the original PC session the recovery tag, relative path and exact backup filename. Windows tests cover synthetic repositories and simulated model responses. See [repository coding save and recovery](BUILD.md#repository-coding-save-and-recovery).

Focused Python edits preserve untouched source lines and multiline string whitespace. Windows fixtures cover LF, CRLF and mixed line endings, including consecutive patches to the same draft. See [focused Python edits](BUILD.md#focused-python-edits).

Automatic saves require a failing baseline assertion, an exact identity match on the passing repair and explicit selection of existing package initializers. Green baselines and repairs that reach additional subtests go to review. Synthetic Python subprocess and queue tests cover the checks. See [repository trial fidelity](BUILD.md#repository-trial-fidelity).

### Browser task recovery

The PC Git picker names the granted folder and returns focus to Retry after an inspection failure. Coding decisions stay locked while a save or decline is pending. If the response is lost, the same tab can read the job status without repeating the decision. Chat Retry preserves a draft and Activity updates while open. See [browser task actions and recovery](BUILD.md#browser-task-actions-and-recovery).

### Local attachment follow-ups

Personal Auto can reuse the verified attachment group from the preceding completed Chat reply for a read-only follow-up. Relay checks every selected source again before answering. A semantic Chat decision can answer from the preceding reply.

Personal Auto can reuse verified attachments from the preceding turn for a requested Word document or PowerPoint deck. A Word revision can use the preceding handoff's sources or the handoff and sources attached in a new chat. Relay saves a separate file. Eligible HTTPS links copied from local material are labeled as supplied links. Ambiguous CSV selection can ask which attachment to read.

### Vault answers during Library refresh

Changing the current Library inventory preserves an in-flight Vault answer for the same account and project. The answer and citation remain scoped to that project.

### CSV follow-up sources

Personal Auto can reopen its adjacent authorized CSV after a read-only semantic selection, including after saving a separate workbook. An explicit filename distinguishes two CSV attachments in the preceding turn.

Personal can reconcile a single receipt CSV by calendar month and currency. Identical receipts count once, signed amounts stay exact, exclusions are listed, and conflicting rows require clarification. An approved Excel copy includes typed dates, amounts and the verified SUM.

### Scoped Help and Snippet Vault

Help overviews open the bundled guide for the current workspace. A named Project Space can answer a broad capability question with its own overview. Snippet Vault templates are accessed through Personal on the PC.

### Local verification contracts

Personal Auto keeps signed ping receipts tied to the original attachment and labeled delivery fields. Sandbox reviews run a requested chain once. Developer A/B measurement and API workflow inspection remain local Python workflows.

### Verified diagnostic readbacks

Read-only status selection remains available when a request rules out changes. Saved route measurements show their source and time, and local documentation lookup can search saved merge subjects.

### Dated print-log workbooks

Personal Auto can prepare a reviewed Excel copy of a dated print log with native dates, checked variance formulas and a line chart of used grams by date.

### Cited PowerPoint follow-ups

A fixed-count PowerPoint request can reuse public pages already read in the same chat. The constrained slide writer preserves the requested total and the exporter verifies native tables, presenter notes and clickable evidence.

### Extrusion thickness and forecast follow-ups

Personal Auto uses an explicitly stated millimeter thickness for image-to-STL extrusion. A forecast follow-up can keep the confirmed city and display the requested units and provider time zone.

### Maker tool checks

Slicer Inspector shows stored nozzle diameter and layer height in Chat. Personal Auto sends spool capacity and nozzle advice to their dedicated tools. The CAD generator accepts a rectangular block as a solid box.

### Workbook audit follow-ups

Personal Auto Chat can reopen the immediately preceding workbook attachment for an audit question. The reply distinguishes stored formulas, cached values and unavailable evidence with workbook and worksheet references.

### Filtered print-log totals

Personal Auto Chat calculates combined planned, used and overage values from the named retained rows of one attached print log. The reply cites original cells.

### YAML and Feature Packs readiness

Normal startup and Core Base setup install the YAML parser. Feature Packs and Personal Chat share read-only package, local API and saved device checks.

### Print-log briefings and Media Gallery

Print-log briefings use checked row differences and each part’s own denominator. Media Gallery opens in named PC projects and lists that project’s files.

### Scanned PDFs and scaled STL fit

PC Chat and Word exports from the same scoped scan read PDF pages through local Windows OCR and cite physical pages. STL fit questions compare the scaled bounds as oriented. A save request produces a separate verified artifact.

### Prompt refinement and connection status

Prompt refinement returns text ready to copy. Natural connection questions read the same saved checks as the Connections screen, including setup status.

### Folder scan and duplicate cleanup

Personal Chat uses the requested minimum file size in the folder scan report. A cleanup preview can retain a named original, list its exact duplicates and estimate potential space savings without changing the folder.

### Diagrams and local print preflight

Diagram exports preserve separate directed arrow lines, including branches and cycles. Personal Auto can download a single Mermaid draft from the preceding Chat reply. A local STL preflight reports measured geometry, nominal P1S fit and material guidance.

### Local file diagnostics

Config checks report whether each attached original parses. An explicit request to format one config creates a separate download. A Python missing-file traceback identifies the reported target, the last frame and the path to check.

### PC diagnostics and concise replies

PC health reports the UTC sample time and free VRAM when the driver supplies it. Short chat answers put the requested values in one place and honor an explicit one-sentence format.

### Verified workbook handoffs

An Excel request can reuse an unambiguous source from its PC conversation and name a separate output. Checked print-log exports verify retained rows, formulas and totals before review. Workbook inspection identifies formulas with no cached value.

### Teach Relay from checked workbooks

A completed checked workbook can seed a read-only print-log skill. Relay verifies the original project artifact and its publication receipt before saving the draft.

### Windows sign-in

The Relay tray offers **Show connection code** and **Copy code** for the current PC launch. The browser gives local sign-in instructions and continues to show separate pairing instructions on a phone.

### Paired iPhone Chat

When scrolled back in Chat, the jump-to-latest chevron sits above the composer. The paired WebKit layout audit covers its position, composer resizing, and tap behavior in both themes at six iPhone viewport sizes.

### Capability Help latency

Explicit Help and semantically selected overviews show a short, scoped excerpt with its bundled guide revision. Specific Help streams from Ora with a 384-token limit.

On Windows Edge with Ora already resident, the first Help request in a fresh disposable app profile took 47.8 s on the previous revision and 56 ms on the candidate. A matched “What can you do?” turn after Help took 118.0 s before and 20 ms after. The old path received visible model text at 51.4 s and withheld it until generation finished. Sixteen warm natural paraphrases reached the scoped overview at 1.79 s p95. The first semantic request with a cold catalog took 6.67 s. This comparison kept the same model instance loaded and did not reproduce the reported 180 s. A matched phone setup question showed the first text at 0.34 s instead of 67.3 s and completed in 29.4 s. Live Stop preserved the text already shown and prevented further publication. Ora returned the right Personal and paired overviews and ran the Performance Lab’s two-step diagnostics fixture against this PC and its local LM Studio listener. [Build and measurement procedure](BUILD.md#capability-help-latency)

### Desktop and iPhone shell

Today uses the Chat composer for new requests. Desktop has a navigation rail, and paired iPhone browsers have a bottom bar and header settings. The browser preserves visible draft text during viewport changes and retains the existing project and device permissions. Settings → Appearance can restore the previous PC layout. Edge passed 1440×900 and 1280×800. WebKit covered six mobile sizes from 320×640 to 440×956 in both themes and device scopes. It checked 5,047 text instances with a minimum contrast of 4.77:1. The composer measured 90 px and the slowest browser-side reconnect was 8 ms. [Build and verification](BUILD.md#desktop-and-iphone-shell)

### Recovery Center

Settings → Recovery shows cached local health, reviewed repair actions and verified stopped backups. Paired browsers see whether Relay is responding. Scheduled backup is opt-in and runs on an eligible idle restart. The disposable Windows drill backed up a synthetic named-project file in 2.485 s and restored it in 1.250 s. The restored offline listener returned HTTP 200 and reopened the file through its original database mapping. [Build and verification](BUILD.md#recovery-center)

### Integration Studio

Settings → Connections can validate portable provider manifests, run local conformance checks and expose enabled read-only tools to Auto. Changing a schema or a local binding requires renewed review. Paired status grants do not authorize tool calls. Existing printer, Home Assistant and MCP credential handling continues through its original adapters. The Windows loopback fixture matched the provider and its downstream tool in 4.978 s, then carried the actual `22.76` °C reading through the declared result field. [Build and verification](BUILD.md#integration-studio)

### Teach Relay

Use completed receipts to create versioned Skills for verified print reports, read-only folder previews and exact saved layouts. A dry trial precedes activation, and queued work checks its current permission and revision before each effect. Enabled print-report skills can be shared individually with paired browsers. Live Ora selected the synthetic attached report in 3.287 s in Personal and 2.404 s in a named project. Both runs confirmed all three ledger steps, and duplicate Personal submission reused the original result. Ora also proposed editable details from the adapter contract. The unlocked Windows fixture restored the exact bounds of two disposable windows. [Build and verification](BUILD.md#teach-relay)

### Local Creative Studio

Personal and paired browsers can review stock image, Wan motion and LTX video presets, use an editable local-model draft, and reopen verified outputs. Starting photos and receipts stay scoped to their originating workspace. Studio checks local readiness and uses the existing media GPU lane. Settings reports the external workflow endpoint, stock worker and ACE Music separately. Stock Wan Text to video checks the reviewed filenames and local installation metadata again before submission. Synthetic tests cover detected inventory changes. Model contents and worker cache identity remain unverified. Experimental adapters and native audio require separate validation. The Windows stock Wan trial rendered the synthetic paper boat in 644.480 s with 13,470 MiB peak sampled VRAM. The saved H.264 clip decoded at 832×480 with 80 frames, motion and no audio stream. The initial worker shutdown reset a final probe on Windows. Relay now allows one bounded follow-up probe and requires explicit connection refusal before restoring Ora. [Build and verification](BUILD.md#local-creative-studio)

### Personal Knowledge Vault

Projects can ask about verified Library passages and review the provenance, conflicts and recall status of saved facts. Folder imports are explicitly previewed and approved. PC owners can separately grant a paired browser read-only access to confirmed entries and their cited passages.

The 30 synthetic cases found all 20 answerable passages in the top five and reopened all 20 at the expected location. Ten unsupported cases returned no citations. Mean local retrieval was 1.85 ms for the existing index and 1.83 ms for the Vault wrapper in that run. Live Ora returned both verified intervals in 12.101 s, matched a paraphrased lookup in 7.101 s, and reported insufficient evidence in 6.406 s. [Build and verification](BUILD.md#personal-knowledge-vault)

### Foreground Talk

Paired Talk uses the existing local microphone and speech paths for foreground conversations. An accepted recording creates an ordinary paired Chat turn. Pause, interrupt, connection loss and revocation discard callbacks from the old turn. Desktop Talk retains its existing permission and Stop behavior. [Build and verification](BUILD.md#foreground-talk)

### Performance Lab

PC Settings starts fixed routing, warm chat, local speech and video benchmarks on Relay’s existing idle GPU lane. The Lab compares matching, valid receipts and reports unavailable counters separately. An individual paired browser can receive a read-only summary when the PC owner grants it. The Windows Ora trial matched 28 of 28 routes and 8 of 8 chains. Warm Pass-1 p95 was 3,649 ms, chain p95 was 2,595 ms and peak sampled VRAM was 4,493 MiB. The chat checks passed 9 of 9 at 712 ms first-token p95, and local speech produced a verified 16 kHz WAV. The video trial could not start because the isolated worker and the required free VRAM were unavailable. [Build and verification](BUILD.md#performance-lab)

### Personalization

Today supports a display alias and configurable card order. Appearance and Voice retain their existing controls. Work joins Study, Maker and Home as a project-local reply preset. Share appearance separately with a paired browser. [Build and verification](BUILD.md#personalization)

### Evidence-based learning

What improved separates verified print-log results from graded first drafts and shows baseline and guided citation results for the current model and project. Repeated citation misses can enable a reversible prompt change after local changed-input checks pass. [Build and verification](BUILD.md#evidence-based-learning)

### Verified print-log reports

Start a report in Today from a print-log CSV or XLSX in the current Workspace. The PC and each paired browser see reports from their own session. A named Project Space on the PC can explicitly save a separate checked workbook. Relay rechecks the source and verifies the saved file before linking it in the reply. Restart finishes a previously registered, byte-matching copy and sends uncertain publication to review. [Build and verification](BUILD.md#verified-print-log-reports)

### Reviewed watches

Chat drafts watches for an authorized Workspace file, public HTTPS page or the current identified print. Enable the draft in Personal on the PC. Today and Schedules show recorded observations and the watch can stop after a change or expire. [Build and verification](BUILD.md#reviewed-watches)

### Today dashboard

Today reads the signed-in workspace’s current work and recent outcomes. Personal on the PC can see authorized upcoming checks, cached printer status, and the last PC reading. Paired browsers see their own tasks and generic notices. [Build and verification](BUILD.md#today-dashboard)

### v1.1.0

Windows Setup can bundle official CPython 3.13.17 for x64 and the packages in `requirements.txt`. CI builds the self-contained and online installers, checks both, and attaches the self-contained build as a workflow artifact. [Setup, smoke test and verification](BUILD.md#self-contained-windows-setup)

Windows Spotlight stages quick prompts, captures, clipboard text and device status questions from Alt+Space. Review each draft in Personal. [Setup and verification](BUILD.md#windows-spotlight)

Canvas previews STL and 3MF with P1S build-volume fit, approximate overhang area and first-generation AMS mapping. [Preview contract and tests](BUILD.md#visual-3d-print-studio)

Quick Share delivers files or links to explicitly allowed projects, or sends links to the Windows clipboard. Local service wake uses the existing GPU queue. [Setup and verification](BUILD.md#quick-share-and-service-wake)

Personal watches Bambu print transitions and Home Assistant state changes, and paired Activity shows generic event notices. Optional scene actions require a fresh PC approval. [Build and verification](BUILD.md#event-reflexes)

### v1.0.0 release

[Relay v1.0.0](https://github.com/dr3whop/Relay-PC/releases/tag/v1.0.0) · Windows Setup

Check.cmd --no-pause passed 2,655 Python tests, 521 Node tests and dependency validation. The installer packs the application and prepares its Python environment. LM Studio, models and optional services are separate.

**Installer:** Relay-Setup-v1.0.0.exe · 3,458,530 bytes

**SHA-256:** 0bb148cb441d23ca9608f707008b06eada47d96fa652ba4d7abb009e8bc42254

### v1.0.0 stabilization

A daily briefing can recover after a failed build and a Relay restart. The worker records the date only when it saves a completed briefing. [Build and verification](BUILD.md#scheduled-briefing-recovery)

The Connections shortcut preserves pending composer input on the PC and paired browsers. The seeded WebKit campaign also exercises Send, Stop, a network reconnect and project isolation before opening randomized views.

PowerPoint follow-ups can carry verified research through a Canvas diagram and a cited Word brief. Reopened decks expose clickable citations in slide footers and presenter notes. Eligible HTTPS addresses supplied in a local brief keep their target when followed by sentence punctuation or surrounded by parentheses or brackets. [Build and verification](BUILD.md#cited-slide-handoffs)

Bambu status now identifies missing setup and unreachable LAN without exposing device connection errors. The Windows suite passed 2,645 Python and 521 Node tests. Nineteen standalone worker and read-only bridge smoke checks passed. The academic thread reached editable Mermaid in Canvas. See the [release verification evidence](RELEASE_CANDIDATE.md#windows-release-verification-after-pr-304) for Office handoff coverage.


The [Connections hub](APPS.md#device-setup) provides discover, enter and verify steps from provider manifests. Paired browsers see the last verified status and manage credentials on the PC.

The physical iPhone follow-up separates the full-width prompt from the mobile action row and hides PC screen starters in paired sessions. Paired Chat can request a still image from locally configured ComfyUI or a credited public photograph. Ordinary conversation respects a Chat routing decision without retrying weather.

The [iPhone compatibility matrix](MOBILE_COMPATIBILITY.md) covers four portrait widths, both themes and paired sessions. The mobile shell adapts to the visible viewport and verifies the device session on foregrounding before refreshing jobs. The physical iPhone checks use the private Serve link.

The post-weather routing replay matched 28/28 selections and 8/8 ordered chains with the full typed plan. Warm Pass-1 p95 fell from 3,695 to 3,267 ms and two-tool p95 fell from 3,381 to 2,698 ms. A 519–529-token diagnostic with 6–10 completion tokens still measured 1,545 and 1,645 ms. The 1,500 ms gate remains open. [Before and after routing evidence](RELEASE_CANDIDATE.md#routing-latency-trial-after-pr-292)

Weather is available in online Personal Chat and authenticated paired Chat. The provider supports named state samples, hourly forecasts and source links for available alerts and air quality. State-first city requests such as “weather in FL Tampa” work in PC Auto and paired Chat. On a 390 × 844 WebKit viewport, the compact composer measures 58 pixels and leaves the full dictation label in the tools tray. Repeat the [weather examples](../README.md#from-research-to-a-finished-file) on the PC and a paired browser.

Personal Chat uses matching saved facts and recent same-workspace context for cross-chat follow-ups. A paired browser keeps its own saved facts and can read saved Personal facts after the PC enables access for that device. Separate project and browser histories remain isolated.

The soak fixes cover project-name recall, verified chart and slide exports, photo-to-STL scaling and P1S geometry preflight, and window identity during macro replay. The regression suites run on hosted Windows. Run the installed app acceptance and physical iPhone Tailscale trial after syncing the PC. See the [soak issues and remaining checks](KNOWN_ISSUES_V1.md).

After the Windows desktop returned to interactive mode, the installed app with Ora rediscovered windows through MCP, highlighted an empty field in Guide me, entered `R-728` exactly once in Act for me, and cancelled active jobs through both Stop and Ctrl+Shift+F8. A disposable named workspace restored its original native window bounds. Two macro trials stopped at foreground or window-identity verification. The clipboard was preserved because it held rich content. [PR #285](https://github.com/dr3whop/Relay-PC/pull/285) passed 2,603 Python checks, 521 Node checks and dependency validation. Live verification confirmed that a Word paper request inherited the one-publisher research, applied the independent-publisher gate and saved no file.

Eight trial rounds exercised the workflows that were available. The six follow-up rounds passed 91 of 97 automated checks, including the nine-turn context trial and cross-chat PETG preference recall. Explicit project-name recall continued to route to episodic memory. Opening both Word exports showed that their five links all came from Wikipedia. The research-to-paper handoff now applies the documented independent-publisher gate.

[PR #283](https://github.com/dr3whop/Relay-PC/pull/283) passed 2,602 Python checks, 521 Node checks and dependency validation on Windows. Two acceptance rounds exercised the installed app and Ora through ordinary chat, the local Chat API and MCP. Edge and iPhone-sized WebKit opened the starter cards, palette, Canvas and Edit draft, accepted the style chips and composer suggestion, and showed delete confirmations for the nine tested extensions. The disposable code task reached review with a one-line arithmetic diff and the source file intact. The verified workbook contained 12 g, 66 g and 12 g. The research-to-Word and image edit chains produced files. [Known issues](KNOWN_ISSUES_V1.md) records the repeated deck and chart failures, the private offline kit mismatch, and the physical-device and Windows desktop checks still pending.

After [PR #282](https://github.com/dr3whop/Relay-PC/pull/282), the installed Windows app resolved the four requested casual weather inputs to Los Angeles, Hamilton ZIP 45013, New York and Chicago. A new sweep reproduced a cross-chat recall failure after a misspelled memory command. The memory fix uses the existing Personal Chat fact storage and retrieval paths. Live desktop input remains blocked while Windows reports the screen-saver desktop.

The hosted Windows gate passed 2,600 Python checks, 521 Node checks and dependency validation before [PR #274](https://github.com/dr3whop/Relay-PC/pull/274) merged. The installed Windows checkout matched the merge and restarted from a verified backup. The first post-merge live trial reproduced three weather requests that asked for a city already in the prompt. The weather handoff now recovers a safe location after Ora selects the capability.

The MCP-enabled hosted check identified eight Python cases that assumed a canonical temporary directory. A Windows junction reproduced all eight failures. All 102 checks in the six affected modules passed after their fixtures resolved the temporary root. [Hosted check and merge evidence](https://github.com/dr3whop/Relay-PC/pull/274).

[PR #272](https://github.com/dr3whop/Relay-PC/pull/272) passed 2,594 Python checks, 520 Node checks and dependency validation. A disposable Core Base profile served the real UI. Edge at 1,440 × 900 and 390 × 844 opened the starter cards and command palette. The bundled CSV attached on the first turn. The installed Windows server responded on the standard loopback address. The stock launcher opened a clean Core Base environment in 5.579 seconds after the installed app and profile were backed up. Its wizard showed four disabled packs and service startup guidance. The installed app restarted with one listener. WebKit at 390 × 844 with iPhone 13 emulation passed Simple and Advanced Settings, the Feature Pack toggle and confirmed deletion of a disposable file. The Canvas fix in PR #279 rewrote only the chosen Windows diagram label and saved it in Edge and WebKit. Both browsers received audio from Windows Read aloud. Other merged fixes retain retry context, move toasts above the dock, surface eligible Workspace delete controls, resolve common weather aliases, leave reply space for long Chat follow-ups, and clarify pasted style tags before routing. PR #281 passed 2,599 Python checks and 520 Node checks. Its live browser clarification submitted in 95 ms.

The 25-turn disposable Ora run completed 23 jobs, reached one workbook review, and exposed one misrouted memory follow-up. A long result followed by a next-options question completed without a context error. Ora matched all 28 live Pass 1 selector replays, including eight ordered chains. Pass 1 p95 was 4,125 ms and warm two-tool p95 was 3,854 ms. The Muse model swap was skipped at the owner's direction. The first hosted Windows gate ran and reported nine Python failures despite a passing local gate and a passing local fresh-environment replay. The hosted recheck determines whether the gate is ready. [Release evidence](RELEASE_CANDIDATE.md#v100-stabilization-evidence) and [open checks](KNOWN_ISSUES_V1.md) distinguish completed tests from release blockers.

### Read aloud preparation feedback

The button displays synthesis time until Windows voice playback begins. The browser test covers the pending label, playback transition and cancellation.

### Windows landing page and setup guides

The [Windows quick start](../README.md#first-run-on-windows), [setup guide](../START_HERE.html) and [first-session checklist](../FIRST_SESSION.html) show the standard launcher, the three views and optional setup. The [guide maintenance steps](BUILD.md#windows-landing-and-setup-guides) cover the bundled help and Windows checks. First-time download and launch times vary by machine.

### Modular feature packs and first launch

The core setup launcher selects a core-only environment for a fresh Windows install. Personal Settings offers 3D Printing & Maker, Voice & Document OCR, Media Studio, and Desktop Vision & Smart-Home. The first-launch wizard can check four local service APIs and leave packs for later. Feature pack switches affect new requests. Existing profiles default to all four enabled. External model weights and optional service runtimes are managed separately.

Verified in a fresh Windows core environment and isolated Edge session. The wizard installed Maker dependencies, disabled the pack and completed setup. The existing Whisper file matched the pinned checksum.

### Shadow routing replay

Improve Relay can replay fixed routing cases against the active model and report ordered chains and p95 Pass 1 time. Optional idle replays follow model changes. A diff based on measured route differences goes through manual source review.

### Mesh satellites

Personal Connections issues short-lived keys to an eligible Tailscale peer. The private HTTPS routes expose separately scoped text inference, Personal Library, and video or music jobs. The PC still hosts the queue and each node reads its own render results.

### Episodic project memory

Collection starts off. Settings provides pause, clear and project exclusion controls. Workspace links new completed project work, research and verified artifacts with typed print receipts. Personal can recall across included projects when cross-project access is explicitly enabled.

### Event reflexes

Personal users can watch one local folder, a known loopback service and the configured Bambu P1S. Watches are disabled until configured. The paired browser receives a brief summary. File moves, printer pauses and announcements require a current approval on the PC.

### Chat tool results

Chat presents structured utility results in plain language and shows download cards for generated files. Tool replies offer follow-up drafts in Chat. Desktop and touch-sized layouts use the same toolbar sizing. The screenshot button adds a single browser-approved frame to the current draft. Unsupported browsers open the paste or upload instructions.

An isolated Windows Edge replay checked 1440 × 900 and 390 × 844, including keyboard acceptance, a config file download and screenshot attachment from a simulated screen picker. The release check also verifies result delivery with the existing project download permissions.

### Domain tools

The Chat catalog groups print, media, and PC diagnostics. Saved jobs still resolve the older contracts. Regression checks live under `tests/`. The installed print chain and the routing timings are in the [Windows chat audit](HUMAN_CHAT_AUDIT_NOTES.md#wave-2--grouped-print-routing-replay).

### Hardware tiers

Relay chooses Compact, Balanced, Enthusiast or Workstation from reported local GPU memory, RAM and CPU cores. Settings allows an override. Live headroom checks still govern media residency and concurrent workers.

### Routing and staged media

Personal Auto uses constrained routing where the installed runtime supports it. Media Studio can publish a 15-second storyboard before the final cut, show checked shots and estimate the remaining render time. Worker overlap depends on local VRAM and available audio services.

### Loaded model calibration

Personal can verify a loaded local model from Advanced Models before selecting it. Relay records usable JSON, reasoning, vision and context information. Ora is the regular default.

### Chat, Workspace and Settings

The three main views group the existing chat, file and settings features. Use the tour in Chat or press Ctrl+K to find an action. Multi-step Auto tool tasks show their current step. See the [first-session guide](../FIRST_SESSION.html) and the [Windows chat audit](HUMAN_CHAT_AUDIT_NOTES.md).

### Local OpenAI-compatible Chat API

Personal can share an in-memory key with a trusted app on the same PC. The local API lists the configured primary model and routes text requests through the existing Chat queue and review checks. See [local API setup](APPS.md#connect-through-the-local-chat-api).

### Canvas and reusable artifacts

Completed replies can open a separate Canvas with their text and editable artifacts. Use a local selection rewrite on the PC, then download a copy or save it to Relay Files. See [Canvas and reusable artifacts](WORKSPACE.md#canvas-and-reusable-artifacts).

### Windows notification area and command bar

The regular Windows launch provides a tray menu and quick draft window. The isolated tray starts with native window controls and Tk, with model, Office and imaging imports outside that startup path. Personal can review a message with explicitly captured window context before sending. Live Desktop checks the accessible control when available and rechecks focus before injecting input. See the [Windows command bar guide](LIVE_DESKTOP.md#use-the-windows-command-bar).

### Local MCP connections

The Personal PC can discover approved local MCP tools and give a loopback client a session-bound key for selected Relay tools. The [setup guide](APPS.md#connect-local-apps-with-mcp) lists the available actions. Live Windows observations belong in the [chat audit](HUMAN_CHAT_AUDIT_NOTES.md).

### Relay self-diagnostics

Personal Auto reports Ora routing passes, checks catalog contracts in a Windows AppContainer, reads VRAM and idle worker status, and links the saved GitHub main history to shipped setup guides. Routing changes go to manual review. See the [live Chat audit](HUMAN_CHAT_AUDIT_NOTES.md).

### Workspace media gallery

The PC drawer shows media and exports from the selected project. Personal previews and downloads verify the selected revision. Reopen the gallery if a file changes. Named project downloads check the selected file ID. Remix prepares a draft with an attachment or opens the video-frame picker.

### Clipboard and screenshot history

Personal on the PC keeps a short in-memory history of Relay clipboard operations, screenshot OCR and structured text observed in selected Live Desktop windows. Explicit requests can diagnose tracebacks, check P1S dimensions or read a public HTTPS page from a captured entry. Ora reads a short follow-up such as “Will this fit?” against the adjacent captured result and routes an implicit print fit question to P1S preflight.

### Quick actions on PC and paired Safari

The collapsible drawer checks Bluetooth, Google Home and P1S status. Macro, layout, audio switch and announcement requests wait for a current Personal PC review. Desktop drafts still use the existing scope picker and Send action.

### P1S print watchdog

A configured LAN printer is sampled every 30 seconds. Active heater, print-error and AMS alerts travel through the authenticated PC and paired browser home responses. Chat can request alert diagnoses and briefings include active alerts. Physical pause requires explicit confirmation.

### Mesh repair and P1S preflight

Repair preserves the source and generates a verified 3MF copy by default. Print Studio checks topology, bounds and the chosen filament feed route before slicing. Explicit STL exports are also available.

### Personal Auto capability reference

The bundled reference covers each registered capability's result, limits and possible next steps. Check.cmd validates the registry and guide together. Installed chat verification is recorded in the [field journal](HUMAN_CHAT_AUDIT_NOTES.md).

### Setup guidance from a paired browser

Paired Chat answers recognized Relay setup questions from the bundled guides. Phone-linking help opens with the pairing steps from the Windows quick start.

### Print Studio report names

Print Studio Chat includes the source part name in inspection and preflight JSON filenames. A multi-file request includes each report in the existing result ZIP. The audit journal records the installed replay.

### Publisher timetable and meteor citations

General Amtrak timetable requests use the official timetable URL. When the reader cannot open it, Relay can cite the exact URL as a search preview. Upcoming meteor requests use the dated publisher calendar and exclude expired peak windows. Local visibility depends on the publisher evidence.

### Tough PLA nozzle advice

The nozzle advisor accepts Tough PLA and PLA Tough and returns the standard PLA starting points for the requested nozzle size. Use the exact spool preset for printing.

### December 26 overnight audit

The [overnight report](OVERNIGHT_6AM_REPORT.md), [human-chat scorecard](HUMAN_CHAT_AUDIT_REPORT.md) and [field journal](HUMAN_CHAT_AUDIT_NOTES.md) document the verified Windows replays, the 43-capability phrasing probe and the remaining device checks.

### Explicit public search evidence

An explicit request to check the web reaches public research. Search queries keep the user's topic while removing a request to show the source. Relay supplies the current PC date when asking Ora to interpret the resulting evidence.

### AMS slot in read-only spool checks

Ask whether a named spool or a numbered AMS slot has enough filament for an attached sliced job. Relay reads its own inventory and reports an unassigned or conflicting slot.

### Bench checklists in Chat

Attach a workshop photo and ask for a shop checklist. The reply keeps the written checks and distinguishes visible details from measurements or physical checks. Talk uses a short readback.

### Abstract excerpts in direct page citations

A direct page overview can surface the publisher's labeled abstract in its citation. Focused queries still rank passages by the topic.

### Native Excel SUM rows

Ask for a SUM formula on a numeric column in a new Excel workbook. Relay checks the supplied records and adds one editable formula below them. The formula references only the verified cells in that workbook.

### First route after Windows startup

An online Relay start marks the first managed Ora route cold. The route uses the existing extended deadline once, then goes back to the normal deadline. The checked planner places the sorted eligible tool list before the request.

### Arithmetic log diagnosis

Log Doctor describes a zero divisor in an attached Python traceback and identifies the value to inspect.

### Shore 95A TPU advice

The nozzle advisor recognizes common Shore 95A TPU names and returns the existing TPU starting points and spool-preset guidance.

### Resident model badge

The PC badge reads LM Studio's native resident instance list. The model picker continues to list available models.

### Recurring movie objects

The local movie planner can keep a recurring object's material, scale, shape and color in its checked shot prompts. It preserves the separate character bindings and the existing export audio settings.

### First route after an Ora reload

The first general Auto decision after a verified local Ora reload has extra time for cold inference. A completed response restores the normal routing deadlines.

### Reconciled visual revisions

Visual follow-ups send one revised scene to the local renderer. The thread keeps the user's exact follow-up. The existing scope, video duration and movie audio settings still govern the job.

### Current-version source retrieval

For today's named release or version, public research also tries the literal subject without the opening day qualifier. The page reader preserves a matching visible release row when general prose omits the version.

### Cold visual follow-ups

An adjacent image, clip or movie uses a compact decision limited to revision, discussion and a separate request. The existing local Ora gets one longer deadline for this decision after a render. Retrying an interrupted decision retains the checked source and its export settings.

### Indirect public lookup wording

Personal Auto offers screened standalone public requests to the checked web selector without requiring a particular opening phrase. Search still requires an exact phrase from the request and excludes attached or private content.

### Revision source recovery

Personal Auto keeps a scoped receipt for the last generated image, clip or movie when a revision encounters a temporary planning failure. The follow-up still uses that receipt and the original settings. A request that clearly asks for another render can receive a focused routing recheck.

### Native Excel drafts

Excel mode validates workbook rows before showing the save review. A malformed draft gets one retry, and an explicitly supplied title can name the workbook through the existing file checks.

### Temporary folder and Help requests

Help uses the surrounding question to identify a request about Relay. Windows paths no longer act as Help references, so an Auto request can plan organization for a local folder with Relay in its name.

### Dataset redaction requests

Personal Auto can apply email masking when asked to anonymize accepted examples or remove personal values. A request to retain addresses takes precedence. The export still filters out records without the accepted flag and leaves the source unchanged.

### Inline diagram and audio previews

Chat renders supported flowcharts from the checked source using a local SVG preview. The HTML remains available for full Mermaid rendering. Mastered WAV results offer audio controls and a WAV download.

### Local audio analysis and mastering

Personal Auto reports peak and RMS levels and integrated loudness in LUFS for attached audio. The existing PyAV package can decode MP3 and export mastered WAV copies when there is no FFmpeg executable on PATH. Source recordings stay in Relay Files.

### Live artifact selection

Personal Auto offers native workbook creation and attachment-appropriate reads to Ora. It sends eligible choices explicitly and still checks every selection against the same workspace rules. Diagram preview preserves Mermaid returned with a supported header.

### Chat and Auto in the mode picker

Personal chats default to Auto. Pick **Chat** in the mode picker to send questions or attachments without automatic capability selection. Relay remembers this choice for that conversation in the current browser.

### Audio, visual and printer-file intent

Ora distinguishes a standalone recording from a recording with visuals, and it uses the checked local inspection tools for slicer files, mesh placement, attached recordings and workshop photos. It omits absent tray assignments. Slicer or audio advisory results still depend on the supplied file and its actual measurements.

### Cold local routing and measured CAD requests

Auto gives the first decision up to ten seconds on a fresh Ora prefix and keeps a five-second recovery window. Two failed calls return an actionable response without another inference. The tool catalog separates new downloadable CAD solids from mesh repair and slicer settings. Relay Help still handles explicit usage questions while Wi-Fi requests can name a network that contains Relay.

### Local QR and barcode tools

Generate QR codes for supplied text, links, pairing URLs or Wi-Fi settings and create Code 128, Code 39, EAN-13, Data Matrix or PDF417 symbols. Relay can decode an attached image and display its contents in Personal Auto.

### Local mesh inspection and repair

Personal Auto can inspect STL or 3MF geometry without opening a slicer. Bounded repairs fill simple holes and correct winding, and Relay reads the STL back before publishing it. The source stays in Relay Files.

### Faster local replies and checked intent selection

Auto keeps a stable compact first-pass catalog for Ora and restores the full descriptions and validation guidance on a recovery pass. Routine one-sentence requests omit the tool catalog in the final text call. The browser paints streamed text as each snapshot arrives.

### Compact chat controls

The PC quick-tool drawer supports Ctrl+K and searchable templates. Chat accepts local file drops across the window using its existing file checks. Studio modes have an exit chip. Mobile progress and Stop share the bottom dock.

### Ora residency and media follow-ups

Production model reservations verify the single configured Ora instance. The Windows loopback server uses the existing launch settings to restore a missing local Ora after media memory is free. Explicit song forms carry lyrics through Chat, Auto and Create music. Auto can request a visual revision of an adjacent generated picture, clip or movie.

### Private intermediate movie shots

The live cast-free replay exposed a valid five-second clip larger than 8 MiB. Relay allows up to 24 MiB for private motion shots and keeps the existing final export and import cap.

### Local planner for silent and narrated movies

The director can keep a separate location in every shot of a story without people. Studio generation requests only the enabled audio material, so a silent film can use a checked local plan and narration without a score does not ask the model for a soundtrack.

### Movie handoff and exact-page grounding

Media Studio distinguishes complete silence from narration without music and rechecks an inconclusive GPU release at the end of shot rendering. A direct request for a rendered first author and link can use a visible byline or a quotation's author label from that exact page. Compact model answers retain the complete verified URL.

### Workbook analysis browser reports

Analyze tables accepts the current insights report and still verifies saved copies from earlier report versions. The browser continues to bind each result to the exact workbook, selected ranges, units and receipt.

### Audit answer scope and workbook copies

Silent storyboards use visual actions and timing. An explicitly brief answer from one verified page uses a short generation budget and keeps its source. An Excel copy request with one workbook attachment goes through the native XLSX exporter.

### Human-chat follow-up

Explicit prompt rewrites now use one text-only local model request. Text-only previews skip utility selection, and one-time reminder instructions and terse GitHub priority summaries avoid model latency. See the [audit report](HUMAN_CHAT_AUDIT_REPORT.md) and [field journal](HUMAN_CHAT_AUDIT_NOTES.md) for live checks and manual coverage.

### Maker dimensions and packing previews · December 26, 2026

Accept millimeter-suffixed CAD dimensions and send an explicit print-bed layout request with an attached STL to the existing read-only planner.

### Chat response details · December 26, 2026

The audit found Celsius values displayed as negative zero, a harmless fictional name refused in Temporary Chat and reminder help missing the schedule guide. The formatter removes the signed zero, the isolated prompt uses fictional context as ordinary text, and reminder questions retrieve the existing schedule documentation.

### Read-only status and editable charts · December 26, 2026

The human-chat audit isolated status requests handled as generic advice and a Mermaid request that incorrectly generated an image. Literal requests now use the registered status-only or editable diagram handlers.

### Rendered public page evidence · December 26, 2026

An explicit request to read a public page after its JavaScript loads now requires browser evidence. Relay labels the rendered capture and reports an unavailable capture instead of returning the static excerpt as evidence for the requested state.

### Explicit chat requests · December 26, 2026

The human-chat audit reproduced misroutes for attached backup checks, TPU preflight, a direct web page and a downloadable Word document. It also found an intermittent failure asking for video details. Those requests now retain their existing native handlers before Auto utility selection.

### Local Library questions · December 26, 2026

The human-chat audit found empty results for named requests even after indexing the synthetic guide and its scanned companion. Personal Auto now uses the literal title to retrieve project-scoped Library evidence and labels returned passages with their source and location.

### Uploaded utility outputs · December 26, 2026

The human-chat audit reproduced a rejected audio normalization action, a missing Python exception name and unmasked email in an explicitly redacted export. The upload route now maps the normalization action, includes the exception type and supports explicitly requested email masking.

### Post-render model recovery · December 26, 2026

The Windows human-chat audit downloaded and decoded a one-second video. The idle renderer retained an allocation and prevented the subsequent text and music requests from starting. The release path now closes a verified idle Relay-owned worker when normal cache release cannot finish. The retirement path still waits for a closed worker port before restoring the existing model.

### Personal Auto routing · December 26, 2026

The human-chat baseline found that Auto could return a routing error for a greeting or a local price comparison when plain Chat could answer. The new route handles a standalone greeting and the checked pack comparison before utility selection. It also uses the existing table and image paths for the affected requests. The exact live prompts remain part of the audit retest.

### Live weather · December 26, 2026

The human-chat audit found two follow-up failures in the initial release. The follow-up handler now accepts an empty classifier location and a city or ZIP change following a completed forecast in the same chat. The regression checks exercise both routes and the conversation boundary.

Try “weather in Columbus OH,” “weather 45013” or “forecast this weekend” in online Personal Auto. For the weekend question, reply with a ZIP or a city and state when Relay asks for a location. A disposable Windows profile returned live forecasts for Columbus and ZIP 45013 (Hamilton), and completed a weekend forecast after a ZIP clarification. A separate provider call resolved Oxford, Ohio. A separate live NWS call for Hamilton returned a station observation and grid forecast. Simulated tests cover automatic fallback, outages and the Chat and Talk routing. See [build and rollback steps](BUILD.md#live-weather-in-personal-chat).

### Standalone chat utilities

The initial Chat integration (#139) routes explicit utility requests in Personal Chat and paired iPhone Chat. Semantic intent routing (#155) lets Auto Chat select supported utilities without requiring command keywords. Ordered execution and `.wav`, `.mp3`, `.stl` and `.scad` Chat attachments followed in #158. Windows orchestration tests exercise the signed-in PC and paired request paths and their download permissions. Phone browser, live services and hardware checks remain separate. Try the commands in the [capability guide](../README.md#set-up-more-capabilities) and see the [build and rollback steps](BUILD.md#standalone-utilities-in-chat).

<a name="merged-capabilities-through-pr-137"></a>

<a name="merged-capabilities-through-pr-162"></a>

### Merged capabilities through PR #172

This table records the merged implementation. The [Windows setup](../START_HERE.html#capability-setup) and [capability guide](../README.md#set-up-more-capabilities) explain prerequisites and first tasks. The exact Windows and model checks recorded below apply to the revisions and profiles named there. Live checks with your own models, optional services, hardware and phone are separate.

| Area | Merged changes and first verification |
| --- | --- |
| Planning and models | #84 adds planning and self-critique for complex replies. #88 verifies automation steps and retries safe corrections. #90 compacts conversation context and manages VRAM around media jobs. #119 adds LM Studio model tuning and reply headroom. Load a local model and check the activity log for the selected role and the completed steps. |
| Grounded help and prompt writing | #121 answers Relay questions from bundled guides, with excerpts when local generation is unavailable. #128 adds standalone prompt refinement. Ask a setup question and verify the referenced guide. Review a rewritten prompt's constraints before sending. |
| Memory and evidence | #89 retains relevant chat facts across sessions. #97 adds optional ChromaDB semantic retrieval. #114 carries verified citations through Talk follow-ups. #117 groups scanned Library text by detectable headings. #124 adds multi-document synthesis and comparison briefs. Index two trusted documents, search by meaning and check each cited passage. |
| Improvement workflow | #94 tests local self-improvement candidates in a sandbox before applying them. #129 adds unified diffs, risk badges and `relay-checkpoint-*` Git references. Review the exact patch and confirm the rollback reference before installing. |
| Voice, screen and desktop | #98 adds optional GPU Faster-Whisper dictation. #104 adds verified desktop macros. #105 adds screen context and overlay callouts. #107 cleans spoken replies and levels movie narration. #118 preserves readable link domains in speech. #125 saves and restores named workspace layouts. Test dictation, a visual callout and a replay in a disposable window. |
| Schedules, web and ingestion | #106 adds conditional schedules and quiet run history. #126 adds yt-dlp caption and PyMuPDF text extraction. #134 renders sparse web pages with isolated headless Chromium via Playwright. Verify a watch after a controlled change, and verify excerpts against a public page or supplied document. |
| Media Studio | #109 enriches ComfyUI/LTX prompts and diagnoses stalled receipts. #115 guards disk space and staging. #135 connects script, ComfyUI/LTX, ACE Music, narration and a ducked mix. #136 preserves exports across service failures, including the PyAV storyboard fallback. Run a short synthetic clip and inspect the receipt for stages and fallback. |
| Documents and PC tools | #99 polishes Office exports. #101 provisions approved optional tools and adds clipboard and Markdown readers. #103 adds bounded Smart Clipboard operations and verified paste. #120 adds Workbook Auto-Insights. #122 adds the System Health Watchdog. #123 adds Mermaid and SVG diagram previews. #127 adds Local API Workbench. #131 adds dry-run folder health and organization. #132 adds photo-to-SVG and optional STL output. #137 fixes clipboard fallback, mobile help routing and invalid JSON request handling. Verify generated copies on representative inputs and review the organizer's dry run. |
| Interface and phone | #85 streamlines private iPhone pairing and its workspace. #93 updates the Studio welcome screen. #95 improves workspace ergonomics, including four-tab Settings and live Markdown. #100 adds the VRAM and model telemetry pill. #108 adds Quick-Remote HTTPS auto-prefill and PC status. #116 rate-limits PIN attempts and audits sessions. Use private Tailscale Serve, then test pairing and revocation in Safari. #163 adds the one-click **Start Phone.cmd** Tailscale Serve setup in **Pair your phone**. #168 fixes mobile Chat surfaces and isolates Memory from improvements. |
| GitHub and readiness | #102 adds issue triage and PR readiness. #110 adds the Unified Capability Registry. #130 routes Relay-PC issue triage through chat. After configuring the read-only connection, ask Personal Auto for triage and review the returned issue links. |
| Development and Windows checks | #86, #91, #96 and #133 define isolated worktrees, non-overlapping tasks and scoped execution. #92 fixes Windows integrated checks. #111 adds grouped changelog drafting. #112 bounds launcher readiness checks and releases stop listeners. #113 adds sandboxed subsystem smoke coverage. On Windows, run `.\Check.cmd --no-pause` and `python desktop_smoke.py --e2e` from the checkout. |
| Chat routing and attachments | #139 wires standalone utilities into Chat. #155 (`dynamic-intent-router`) adds keyword-free utility selection in Auto Chat. #158 (`relay-upload-passthrough`) runs multiple tools in order and accepts `.wav`, `.mp3`, `.stl` and `.scad` Chat attachments. |
| Single-model utility engine | #172 uses Qwen4 35B Ora for routine Pass 1 selection, missing-input clarification and bounded escalation. Confident routes exit early. Qwen startup and model sync unload idle extra models. The reference RTX 5070 Ti 16 GB setup reports about 4.68 GiB of model VRAM and under two seconds for KV-cached Pass 1. |
| Web controls and performance | #142 adds a quick tools drawer, inline SVG previews and Free VRAM. #153 refreshes the workspace and brings cached sidebar navigation below 16 ms on the warm path. #154 adds a top-bar Restart button in the local PC session. #162 (`smooth-streaming`) uses `requestAnimationFrame` to smooth streamed tokens at a 60 fps target. |
| Maker and connected devices | #141 adds the standalone 3D printing Maker Assistant. #144 routes maker requests through Chat and schedules review-only overnight improvements. #147 adds CAD export and filament inventory. #151 adds print-bed packing and nozzle advice. #156 adds optional Bambu P1S/AMS LAN and Google Home bridges, with Home Assistant required for the Google Home bridge. #166 adds Slicer Inspector, #167 wires the inspector and connected bridges into semantic Chat, and #171 adds standalone Bambu Print Studio for geometry, edited copies, first-generation AMS preflight and P1S LAN handoff. |
| Standalone utilities and media | #140 adds a warm worker pool and response cache. #145 adds LAN diagnostics and bench voice helpers. #146 adds a prompt vault and signed webhook bridge. #148 adds ComfyUI workflow and audio mastering tools. #149 adds backup and log diagnosis. #152 adds dataset curation and prompt A/B evaluation. #157 adds Windows audio device switching and a daily briefing. #165 adds the ComfyUI and ACE Music bundle studio. #167 adds semantic routes for studio plans, audio switching and scheduled briefings. #169 routes music creation and live weather. |
| Windows dictation recovery | #143 repairs incomplete Windows Whisper dependencies and retries faster-whisper on CPU before falling back to whisper.cpp. |

### Bambu Print Studio in Chat

In Personal Auto on the PC, upload a 3MF, G-code, STL or SCAD file and ask for an inspection. For a sliced plate, request P1S preflight with the plate and AMS slot mapping. Use the external spool for 95A TPU on the first-generation AMS. Chat can return a separate edited file, sync the printer's FTPS job list and MQTT telemetry, or prepare local slicer launch for confirmation. [Setup and API examples](../START_HERE.html#bambu-p1s)

The capability catalog advertises actions and required attachments. `orchestrator.print_studio_action` passes workspace-owned bytes to the standalone module for inspection and edits, relates P1S sync to the saved printer connection, and returns reports or edited copies. `relay.bridge_request` provides signed-in PC inspection and sync and checks confirmation before slicer launch. Slice in the installed slicer. Live printer, slicer, model performance and phone checks depend on the target setup.

Run `python -m unittest tests.test_capability_registry tests.test_orchestrator tests.test_bambu_print_studio` and `Check.cmd --no-pause` on Windows. The focused routing checks use synthetic files, scripted intent selection and simulated FTPS, MQTT and slicer calls. Revert the integration commit to restore the #172 utility routes and the standalone #171 Print Studio functions.

### Optional local tools · December 25

- **Implemented.** Personal Auto can summarize clipboard text or copy a finished reply. Attachments and the Library can read local HTML and use verified Markdown conversion when the usual PDF or Office reader returns no text. Improve Relay shows newly requested packages for approval and tests patches before applying them. [Build and rollback](BUILD.md#optional-local-tools)
- **Windows verification.** The focused tests passed with scripted clipboard and local model replies. A separate Windows Python environment installed and imported all six registered tools and converted synthetic DOCX, XLSX, PPTX, PDF and HTML files.
- **Next live check.** Try both clipboard commands with disposable text after a planned Relay restart. The package smoke checks used a separate environment.

### Built-in Relay help · December 25

- **Implemented.** Personal Chat and Auto retrieve up to three bundled guide sections for questions about Relay. The selected local model answers from those excerpts. When no model is selected or a usable result is unavailable, Relay shows the excerpts with their guide names. [Build and rollback](BUILD.md#grounded-answers-from-the-guides)
- **Windows verification.** All 146 focused tests passed. `Check.cmd --no-pause` passed all 2,097 Python tests, 487 Node tests and dependency verification. The planning regression checks that a specialist-handoff question retrieves the local writer instructions and sends a grounded request with zero tools. Live model answer quality and device pairing remain pending.

### Conditional schedules · December 25

- **Implemented.** Personal can watch a local file, folder or HTTP response before creating a job. Check-only watches and quiet change notifications use the same occurrence ledger. [Build and rollback](BUILD.md#conditional-schedules)
- **Windows simulation.** The focused checks passed 57 Python tests and 13 Node tests. They use disposable files, simulated HTTP responses and a test clock.
- **Next live check.** In a disposable Windows profile, let a file watch establish a baseline, leave the file unchanged for one check, then edit it and verify one change in Schedules.

### GPU memory for ACE Music · December 25

- **Fixed.** A resident chat model could leave too little GPU memory for Flash to start. [The shared startup check](BUILD.md#gpu-memory-before-starting-flash) now waits briefly for memory and reports the required and free amounts before starting a song or score. Relay leaves LM Studio models loaded.
- **Windows.** With a chat model resident, both requests in a disposable profile stopped before launching Flash. Neither produced a file. The song offered a retry in the original PC session. Resuming the movie kept references to all five synthetic shots. The loaded model list was unchanged.
- **Simulation.** The original ACE build passed 1,954 Python checks and 483 JavaScript checks. Focused tests cover recovery during the wait, cancellation, a service starting independently, unavailable readings and a shortage after the initial check.
- **Next check.** After integrating other work in the Windows checkout, restart Relay from the tested revision and verify a retry in the original PC session. When GPU memory is available, confirm the downloaded WAV matches Files.

### ACE Music in Personal · December 24

- **Implemented.** [Create music](../README.md#create-music) saves a playable WAV. Cinematic clips can request an instrumental alone or mixed with narration. Default soundtrack choices are unchanged. [Setup, tests and rollback](BUILD.md#ace-music)
- **Windows.** Verified the 0.4.0 CLI archive, prepared the separate interpreter and checked that Flash reported no missing model downloads for the 16 GB RTX 5070 Ti.
- **Live standalone test.** From a disposable profile, a 30-second instrumental took 380 seconds including first-run GPU compilation. The authenticated WAV download matched the file, with 1,440,000 stereo frames at 48 kHz. The managed service exited.
- **Live cinematic test.** A fixed storyboard with five synthetic moving shots, a fresh ACE instrumental and the real editor took 147 seconds after compilation. The MP4 download matched the saved file. A second decode verified all 480 frames, 1280 × 720 picture, motion and audio timing through the 30-second cut. This test supplied the shots and did not run a video model. Cancelling a separate job during ACE startup left no Relay file and released the service and GPU reservation.
- **Checks.** All 1,945 Python tests and 483 JavaScript simulations passed, including original-session retry, oversized downloads and generated music under narration. Dependencies passed.
- **Next check.** Compare a new LTX clip with both ACE soundtrack choices. Listen for voice clarity, music quality and the title ending. Sung lyrics and browser playback still need a listening test.

### Default LTX cinematic clips · December 24

- **Selection.** New [cinematic clips](../README.md#make-a-cinematic-clip) and Personal Auto movies prefer LTX-2.3 when both pinned files match the expected sizes. Manual Wan settings, previous job models and standalone video modes are preserved. [Build and rollback](BUILD.md#duration-and-default-selection-checks)
- **Windows check.** A disposable profile detected the installed LTX pair and queued Personal Auto, screenplay and cinematic requests with LTX. Verified the two Wan overrides and ordinary single-shot behavior. Canceled these checks before GPU submission. The previous six-reference LTX test took 495 seconds from submission through publication, including 402 seconds of ComfyUI motion work. Creating new reference images takes additional time.
- **Length.** The maximum remains 30 seconds including a five-second title. For a longer edit, two or three separate cuts with one final title yield 55 or 80 seconds. No minute-long render was tested.
- **Checks.** All 1,919 Python tests, 478 JavaScript simulations and dependency checks passed. Covered incomplete model files, manual selection, retry identity, prior shot reuse and the new duration hint.
- **Next check.** Run a new story with automatically generated references and inspect returning characters and browser recovery.

### Cinematic picture and local narration · December 24

- **Installed on Windows.** The dedicated ComfyUI worker lists LTX-2.3 distilled FP8 and the Gemma encoder. A separate speech environment contains the Geeky Kokoro node and the Qwen3-TTS engine from TTS-Audio-Suite. All three English Kokoro voices and the built-in Qwen Ryan voice produced 30-second tracks offline, with pauses for the title. Reviewed the spoken lines.
- **Integrated checks.** 1,916 Python checks and 475 JavaScript simulations passed, along with dependency checks. Coverage includes native resolution, both frame rates, same-quality shot reuse, narrator selection, silent requests, cancellation and missing files. [Setup and recovery](BUILD.md#cinematic-clips)
- **Verified live.** The same six starting images and fixed storyboard produced two 30-second cuts. On one 16 GB RTX 5070 Ti, ComfyUI recorded 1,768 seconds for six 720p Wan Cinematic shots with the four-step adapters and 402 seconds for six 704p LTX shots. These times exclude reference creation, speech and editing. Wan Full has simulated coverage only. Both 720p downloads matched the checked originals, with 480 and 720 decoded frames and identical decoded Qwen narration and score. A second LTX cut changed the narrator to Kokoro Michael and reused all six verified shots.
- **Review.** In this test Wan retained finer facial texture and LTX gave the vehicle a longer move. Both can change small objects. A passing motion or timing check cannot establish identity or realism. The live comparison used the job API. Relay’s browser controls have simulated coverage. The first test job started before the narrator picker was complete and its summary still named Kokoro even though it recorded Qwen. New jobs identify the selected voice.
- **Next check.** Try an unprepared story with LTX, inspect returning characters and test a browser reconnect during a long render. Use the [cinematic clip controls](../README.md#make-a-cinematic-clip) to compare the available modes.

### Directed trailers and music · December 24 (previous version)

- **Windows and live models.** Starting with a story and no attachments in a separate Personal profile, the local director wrote five shots and three spoken lines. Wan produced four reference images and five 832 × 480 moving shots. Shot four continued from a clear frame of the lead in shot two. The finished cut kept the lead recognizable, with some variation in lighting and a small accessory.
- **Sound and playback.** Relay used the online Sound plugin for a new voice-over and original instrumental. The downloaded cut matched Relay Files. Decoded all 480 frames at 1280 × 720, checked motion in each shot and listened to 30 seconds of audio through the title. A separate recovery exercise retrieved the original takes and reproduced the audio exactly. A fresh video encode varied slightly. The original download was preserved.
- **Integrated checks.** 1,892 Python tests, 467 JavaScript simulations and dependency checks passed. Simulated interruptions cover missing acknowledgments, returning characters, sound recovery and changed files. The live test used the job API. Browser controls were exercised in simulation.
- **Superseded.** The current [Cinematic clip](../README.md#make-a-cinematic-clip) uses local speech and installed instrumentals. Earlier recordings remain in the private profile.
- **Next check.** Compare the same reference and camera move across native resolutions and sample counts. Review skin texture, handheld objects and background motion at full size. Test an actual browser reconnect during a long render.

### Cinematic clips · December 24

- **Windows milestone.** The baseline passed 1,828 Python tests, 455 browser simulations and dependency checks. With a disposable profile and the existing local models, the planner returned five distinct shots and a premise. A five-second text-to-video opening decoded to 80 frames at 832 × 480. No artwork, model files, soundtracks or private prompts belong in Git.
- **Playback.** A separately directed storyboard combined the opening with four image-guided shots and a prepared WAV mix. A second cut reused four checked shots, changed one and added one for the closing montage. Both exports decoded to 480 frames at 1280 × 720 with 30 seconds of stereo audio. A detail on an actor changed shape in the first close-up. Revising the prompt and replacing that shot improved the result. The motion check alone did not catch the defect.
- **Integrated checks.** All 1,870 Python tests, 466 JavaScript tests and dependency checks passed after restoring a required browser test name. The browser checks used simulations. The live renders, review of the exported film and audio checks used actual files.
- **Try it.** Open [Cinematic clip](../README.md#make-a-cinematic-clip) in Personal. The movie editor requires the configured ComfyUI environment. Optional scores and starting frames remain local. [Implementation, repeatable checks and rollback](BUILD.md#cinematic-clips)
- **Next check.** Compare a new automatic plan with its finished shots across a different genre, especially returning faces and fine details. Exercise a late browser reconnect during a long render.

### Automatic image edits · December 24

- **Try it.** In Personal Auto, Chat or Agent, attach a picture and request several changes. For example, ask for a new heading and a photo of a sunflower. Check the edited PNG, credit links and unchanged original. Then ask to rotate the copy.
- **Windows and local model.** In disposable profiles, Qwen4 35B Ora placed a public-domain NASA photo in a circular frame and updated lettering. A second trial combined a localized blur, increased brightness and a sunflower photo. The first tall landmark photo lost its top. After fitting the full portrait inside the frame, the repeat showed the tip and base. A low-contrast edge test exposed a remaining strip of the old subject. The revised detector covered it.
- **Follow-up and download.** An earlier follow-up produced an overly wide oval and shifted the title. Checking the detected circle against the source corrected the result on replay. An authenticated in-memory API trial verified the thumbnail, downloaded bytes, unchanged original, repeated request ID, paired isolation and rotation of the saved copy. The preview and retry controls were tested in browser simulations.
- **Combined checks.** The first run caught a file-writing request and an image-to-video request entering the editor. After narrowing the routing rules and testing the geometry correction, all 1,828 Python tests, 455 JavaScript tests and dependency checks passed.
- **Scope.** Region selection, lettering and subject matches can be imperfect. This editor places actual pictures and handles simple masks. It cannot synthesize arbitrary missing scenery. [Implementation and recovery](BUILD.md#automatic-image-edits)
- **Next check.** Try overlapping subjects and multi-line captions on a textured background. Compare the saved copy to the original at full size.

### Delete a file from Personal · December 24

- Open **Personal → Files** on the PC. Select the trash icon beside Download, check the filename and choose **Cancel** or **Delete permanently**. The action removes only that saved copy. Chat text stays in place. [Build and recovery](BUILD.md#confirm-deletion-in-personal-files)
- **Windows checks.** With temporary files and in-memory requests, Word, PowerPoint and Excel copies resisted deletion while locked. After closing each file, deletion succeeded and every external original matched its starting hash. Paired requests and repeated confirmations failed safely.
- **Browser checks.** A live browser with sample rows showed a trash icon on all three Office files. The PowerPoint prompt showed the full filename. Cancel returned to all three rows. Automated browser simulations covered confirmation and stale versions.
- **Combined checks.** All 1,794 Python tests, 453 JavaScript tests and dependency checks passed. All 17 supported extensions are covered.
- **Next check.** After updating, refresh an older tab and check the Files list in two windows. Open the prompt in one window, replace the disposable file in the other and verify the old prompt cannot delete the replacement.

### Research papers and visual presentations · December 24

- **Windows and local model.** In a disposable profile, Talk transcripts asked how people could live on Mars, requested a thesis with supporting paragraphs and a bibliography, then asked for material to project and cues for a six-minute class talk. Qwen4 35B Ora used one research pass for both documents. A deliberately occupied queue delayed the first decision to 10.8 seconds. Each file cited NASA, MethodsX and Frontiers in Physiology before the references.
- **Office checks.** Word opened four pages with three reference links. PowerPoint opened nine slides with notes, two credited images, a comparison table and an editable chart of the study's 8–12 month simulation range. The first replay missed the chart because the adjective used the singular unit. Two subsequent runs produced it. No text overflow was detected by the Office bounds check.
- **Simulations.** 1,790 Python checks, 452 JavaScript checks and dependency checks passed. Coverage includes interrupted requests, canceled turns, unavailable photos, duplicate publishers, fabricated charts, missing inline citations and retrying a save with the original picture bytes. [Build, limits and recovery](BUILD.md#research-evidence-automatic-slide-visuals-and-planning-deadlines)
- **Installed Talk check.** After [#71](https://github.com/dr3whop/Relay-PC/pull/71), the microphone test produced a Word paper that reused the completed search and cited all three publishers. In a fresh voice session a request for a class presentation with notes produced seven slides, including a reference slide. PowerPoint showed two credited photos and the cited 8–12 month chart without an explicit request for visuals. Speaker playback was confirmed by the tester.
- **Changing direction.** The live paper instruction arrived after retrieval finished. A separate transcript test with the real search and local model changed the assignment during retrieval. One search served both files. The follow-up deck contained two photos and one chart.
- **Second topic.** A live model replay about wind turbines used two government sources. The first version produced a diagram but missed the available photos. Matching the gallery query to the shared subject gave two credited photos and a comparison table on the repeat run. No measured range was available for a numerical chart.
- **Next check.** Repeat the interruption with the room microphone while the search is active. Check claims against the linked passages and credits against the image catalog.

### Qwen4 Ora with a 9B fallback · December 24

- **Try it.** Select Qwen4 35B Ora in **Chat & documents**. Use [Start with Qwen](WINDOWS_BUILD.md#implementation-and-failure-handling) on the next start. If Ora is unavailable and the verified local 9B is loaded, Talk and eligible Personal jobs can use it while keeping Ora selected. The next turn checks again. The shortcut leaves other workloads alone.
- **Simulated checks.** All 1,763 Python tests, 451 JavaScript tests and dependency checks passed, including cold startup, ambiguous model identities, recovery, cancellation, an interrupted stream and explicit role choices. Offline and recurring jobs retain their own model selections. [Build, tests and rollback](BUILD.md#ora-startup-and-fallback)
- **Live fallback.** The 9B answered a spoken question and a follow-up with Ora selected. The first attempt at a slide preview failed table validation. After narrowing the slide instructions, the repeat run reached review and declining it created no file.
- **Talk on Windows.** An initial 25-turn run with other GPU activity exposed a cut-off reply, missing speech on three responses and an unnecessary offer to delegate again. The revised 26-turn run with Ora alone lasted six minutes. All 50 model requests used Ora. All 26 turns and three task results returned non-silent audio. A corrected name persisted, the deck reached review, a running job stopped and a handoff after a 125-second pause asked for a fresh question.
- **Scope.** These tests used the live local models and Talk endpoints in disposable profiles. Eleven inputs used recorded system playback of synthetic speech, including one repeat. The rest were transcripts. The browser microphone, room acoustics and simultaneous GPU workloads still need separate checks.
- **Integration.** A later task answer missed the local voice deadline. Automatic speech now reads a preview of replies over 220 characters. Repeating the same request returned a spoken preview and kept the complete displayed answer. Explicit Read aloud is unchanged. Check longer spoken replies under sustained system load next.

### Reading a published paper · December 24

- **Try it.** Ask Personal Auto to find a published study on a public topic and summarize it. Expand the citation to compare the answer with the passages. [Build and rollback](BUILD.md#reading-a-published-paper-and-recovering-an-interrupted-answer)
- **Windows trial.** In a disposable profile, the 35B Ora model summarized a live Science Advances paper. The verified body included methods, results and discussion. The sample size and core interpretation matched the article. A first answer included technical details, prompting a shorter default.
- **Recovery.** Simulated a model unloading before generation, a persistent failure and a failure after a tool. With a live lookup and one simulated unload, the same prompt went to the 35B model on the second attempt. The worker returned a cited answer after one index search. Its observed hosts were the index, the article archive and local inference. A separate ordinary live run also returned a cited summary. Noninteractive Git read the public remote. Missing credentials and timeouts were simulated.
- **Combined checks.** Passed 1,746 Python and 451 JavaScript tests with all required cases and dependencies. The final 441-file package passed the release rehearsal, including migration, isolation and recovery. Browser rendering was tested in simulation.
- **Installed on Windows.** Verified a stopped source backup, a separate profile copy and a scratch restore. After [#68](https://github.com/dr3whop/Relay-PC/pull/68), one server passed four startup checks and served the reviewed script byte for byte. The updated offline kit passed its checksum check. The installed worker in a disposable profile repeated the live request and returned a cited answer from one journal article. The clean Windows checkout matched GitHub main.
- **Next check.** Review the passage display in a live browser and test another field. A physical microphone and a forced live model unload were outside this trial.

### Unpunctuated speech · December 24

- **Physical retest.** The microphone joined the public question and cited assignment with a conjunction and no punctuation. Talk offered to write and then interpreted a shushing sound as another assignment.
- **Local replay.** On Windows the 9B model selected research and a paper from the exact combined transcript. The query contained only the question. One live lookup returned five records. A simulated shushing turn left the job intact. Reopened the cited Word file and a follow-up seven-slide deck from the same evidence. The deck recovered from an invalid exhibit using the checked text fallback. [How to verify](BUILD.md#live-talk-and-research-follow-ups).

### Windows integration · December 24

- **Try it.** [Start with the sample workbook](../README.md#check-a-spreadsheet), try a [research follow-up](../README.md#from-research-to-a-finished-file) and compare [Talk controls](LIVE_DESKTOP.md#move-the-conversation-and-choose-a-voice). The [build guide](BUILD.md#planning-requests-across-turns) covers requests to review a file before saving.
- **Automated checks.** The integration run passed 1,719 Python tests, 451 JavaScript tests and the dependency check. The source package rehearsal checked migration, interrupted tasks, project isolation, recovery and rollback. The final question wording and citation changes have separate focused tests.
- **Isolated Windows checks.** A staged run during integration passed 26 first-launch and 27 restart checks with local inference, synthetic dictation and recovered files. The trace covered 35 processes with no external connection attempts, nonlocal DNS queries or lost events. Separate repository, code, OCR and speech worker traces also passed. [Scope and reproduction](DISCONNECTED.md). This trial preceded the final volume and one-turn changes.
- **Local trials.** The seven-part price check returned $86. A disposable queue declined Calculator with the Windows action disabled. The loaded Qwen3.5 9B passed the covered and clear image checks directly and through Relay. The updated offline kit passed verification. Missing wheel and projector trials stopped before installation.
- **Next checks.** Listen to a longer spoken reply, adjust the volume during playback and repeat the one-turn cited paper request with the physical microphone. Inspect the sources and exported layout. The simulations do not measure speaker loudness or transcription quality.

### Talk reply volume · December 24

- **Try it.** Open the gear in **Talk with Relay** and move **Reply volume** during an answer. Zero is silent and 100% restores the original level. The same setting controls **Preview voice** in Local settings. Each browser remembers its own level when storage is available.
- **Simulation.** The isolated change passed 1,699 Python tests, 451 JavaScript tests and dependency checks. All 451 JavaScript tests also passed with the latest planner changes, including volume changes during playback, preview loading, pop-out, docking, reload and unavailable storage.
- **Windows.** Edge rendered an existing Emma sample through Talk’s playback code in an offline audio context. Moving the slider during the same sample produced 35%, zero and full signal level. The controls fit at 320 and 700 pixels. Physical speaker loudness remains untested. [Implementation and rollback](BUILD.md#reply-volume-in-talk)
- **Installed.** Verified a separate backup of the stopped app and profile, including a scratch restore. Updated four offline web entries. One local Relay instance passed four startup probes, served all four files byte for byte and passed the offline inventory and checksum check. All 451 JavaScript tests passed again on the installed source.
- **Next.** Try lowering and raising the level mid-reply with physical speakers.

### A question and a writing request in one turn · December 24

- **Question fidelity.** The local model sometimes shifted from how a settlement could function to arguing for colonization. Repeating the original research question in the writing prompt improved the focus of a 9B trial. The regression checks that both writers receive the same question after a handoff. Topic alignment and the support for individual claims still require review.

- **Physical retest.** Talk received both instructions in one utterance. It asked for the topic again. This boundary was missing from the earlier two-turn test.
- **Local replay.** Using the combined transcript, a local 9B model chose a research paper about living on Mars. Reopened that paper and a follow-up seven-slide deck with notes and two tables using one simulated lookup with five previously collected pages. A separate generation stopped on a malformed plan after an earlier correction. A regression now checks the bounded final text fallback. [Build, tests and recovery](BUILD.md#live-talk-and-research-follow-ups).
- **Installation.** The prior combined build passed 1,719 Python and 451 Node checks across the matched Python suite and installed web assets. Check factual claims against the cited pages.

### Personal Auto and Talk planning · December 24

- **Try it.** Ask “Why do leaves change color?” and then “Turn my previous question into slides for my review only.” The draft should keep the user’s question and wait for review. A missing or expired question should prompt for a subject. “Suggest a title for a presentation” should stay in Chat.
- **Local models.** With one model at a time in the same Windows CUDA runtime and an 8,192-token context, Ora Qwen4 35B A3B at 2.6 bits chose the intended output and source on 56 of 56 synthetic requests. Qwen3.5 9B did so on 50. Median warm plan times were 0.43 and 0.37 seconds. Both routed 12 app and website requests correctly without acting and passed two direct image checks. These trials measure planning and sample image reading. They do not establish long-session reliability or writing quality.
- **Simulation.** Replaying the plans against the expected decisions matched the proposed job or clarification on 56 and 53 cases respectively. Histories, permissions, lookups and submissions were simulated. The additional regression tests cover missing context, changed scope, incorrect plans, privacy, review and startup. [Implementation and rollback](BUILD.md#planning-requests-across-turns)
- **Windows installation.** The planning build passed 1,716 Python and 447 Node checks, dependency checks and a 436-file release rehearsal. Verified a stopped backup, disposable restore, offline kit checksums and one running server. All 17 new regressions passed again after the combined Talk update. A separate LM Studio check with Ora at maximum offload, 8,192 tokens and one slot matched six output and source pairs. The five warm decisions had a median of 0.44 seconds. The 9B and saved roles were restored.
- **Next.** Keep the existing role choices while comparing an extended Talk session, model changes and final file quality under normal GPU load. Check that the larger model has room alongside other local work.

### Indirect spoken questions · December 24

- **Physical test.** The microphone captured a research request as “looking to how people could live on Mars.” Relay gave a local answer, then asked for the subject again when the speaker requested a bibliography.
- **Local model replay.** With the revised planner, the recorded wording triggered research on the literal question. The 9B writer used five previously collected public records for a cited paper, then reused them for a seven-slide deck with a table and notes. Reopened both files. Simulated unavailable planning also left the topic available for a spoken confirmation. [Reproduction and rollback](BUILD.md#live-talk-and-research-follow-ups).
- **Verification.** The two-turn build passed 1,699 Python and 447 Node checks and the dependency audit. Keep review of evidence and slide content separate from file checks.

### Conversational voices · December 24

- **Try it in Personal.** Say “Use Puck” or “Use Emma.” To compare a question at the same speed, end Talk and select **Local settings → Voice → Preview voice**. [Voice choices](LIVE_DESKTOP.md#move-the-conversation-and-choose-a-voice) · [Build and recovery](BUILD.md#conversational-voices)
- **Windows audio.** In a disposable profile, all ten local voices returned the preview question through the CPU worker and local transcriber. The six new voices also read “That’s $12.50. Would you like the short version?” in Talk with a scripted answer. The transcriber retained the amount and question in every case. No microphone, speaker or chat model was needed.
- **Phrasing.** The original worker dropped common contractions and two names from a test reply. Checked the corrected recording, then compared phrase lengths on the same question. Keeping short clauses together reduced the pause after “version” in the Emma and Sarah samples. A listener's preference and live conversation timing still need a physical check.
- **Installed on Windows.** The combined build passed 1,695 Python and 447 JavaScript tests, dependency checks and a 436-file release rehearsal. Verified a stopped source copy, separate profile backup and scratch restore. One server passed four startup checks. The offline kit checksums, job count and saved voice settings were intact. The installed worker returned the full question in Puck and Emma. Next, try these two in a live conversation and compare a longer reply.

### Intent and Office exports · December 24

- **Local model.** On Windows, a 9B model passed 18 routing checks after a simulated research turn. These included three implied file formats, a request to return to a program, indirect instructions, cancellations, an app-first paper request and a browser visit. Reviewed the decisions without granting access. A separate test passed a synthetic HTTPS destination to installed Firefox in a temporary headless profile behind a rejecting loopback proxy. No external page or visible title was verified.
- **Talk replay.** Text supplied to the Talk session produced a cited Mars paper and a follow-up presentation from one lookup. The local writer also generated four slides with notes, an editable chart and the same four counts in a table. Verified a separate attached-picture deck. These are model checks, separate from the physical test below.
- **Office on Windows.** Opened curated exporter samples in Word, PowerPoint and Excel. Checked three paper pages, six links, seven slides, two attached pictures, a chart, a table, presenter notes and workbook chart edits. Image saving used simulated render jobs. No previous outputs were replaced.
- **Windows.** The initial installed update passed 1,692 Python and 447 Node checks and the dependency audit. Review sources and claims before using any generated paper or deck. [Build and rollback](BUILD.md#powerpoint-planning-and-verification).

### Live Talk · December 24

- **First physical test.** The microphone captured the arithmetic question correctly. Captions showed the correct answer, but the natural voice dropped every number. A separate spoken research request included a heading. Search failed and an unrelated paper and presentation were saved without verified sources.
- **Local checks.** Reproduced the missing digits in memory. After the fix, all four natural voices round-tripped the product and a decimal price through the local transcriber. A replay with local models and five public sources produced a paper and presentation with a single lookup. [Build and recovery](BUILD.md#live-talk-and-research-follow-ups).
- **Physical retest.** The user confirmed hearing the numbers. A microphone request about living on Mars retrieved three public pages. A second spoken turn changed the output during research. The same job reached the 35B model and produced one Word paper with all three links. Verified the title, citations and sources after reopening.
- **Presentation.** A spoken follow-up used the same three pages without a new search. The original export added an introductory slide. A corrected copy preserves all five content slides and distinguishes the three references by title. The original files remain unchanged.
- **Follow-up checks.** Fixed Talk ending on a declined offer and a gap during reasoning model load. The prior integrated checks passed 1,627 Python and 445 Node tests with dependencies.

### Handoffs from the conversation · December 23

- **Windows.** In disposable Personal profiles, a local 9B model read a public NASA page about Mars. A request for a finished astronomy assignment became a Word paper. With Talk input supplied as text, the 9B planner chose the existing sources and handed the paper to 35B. Relay verified each Word file. Reopened both and checked for inline citations and the original source link. Each flow used one research call.
- **Simulation.** Tests cover changing the deliverable during retrieval and generation, an expired question, a revoked document grant, cancellation, a repeat request, missing citations, a busy planner and model retries. [Build and recovery](BUILD.md#planning-handoffs-from-the-conversation)
- **Mid-task changes.** With local inference and live research, changed the assignment during Talk retrieval and during Chat generation. Each profile finished one job with one lookup and one cited Word file. On the final build the two 130-word requests produced 168 and 151 words including the title and sources.
- **Installed on Windows.** Verified the stopped source, separate profile backup, disposable restore, offline kit and served scripts. One instance passed four startup probes. In both modes the installed worker reopened Word, PowerPoint and Excel files from real research. Each presentation and workbook pair used one lookup. Both workbooks paused for review. The scripted and local 9B desktop exercises each verified the native practice field without global input or submission.
- **Final replay.** After an inconsistent answer about delegation and a premature export on a summary request, tested the initial result as well as the destination. All 22 routing cases passed. Both modes answered questions about delegation or asked for the missing topic without taking action. With existing research, “Could you hand that off to the application that does the writing?” in Talk produced one verified paper. The 35B model finished in about 54 seconds and released its instance. Only the original 9B model remained loaded.
- **Installed checks.** Build `e4604b2` passed 1,615 Python and 441 JavaScript checks, dependency checks and a 425-file package rehearsal with migration, interrupted work, recovery and rollback. Talk used text input with speech muted. Next, verify the physical microphone and speakers. Check factual support and length before using generated papers. One 9B result added its own source heading before Relay’s source list.

### Keep the current subject · December 23

- **Use it.** In [Talk or Personal Auto](LIVE_DESKTOP.md#ask-for-research-and-use-images), introduce one subject and continue with related questions. Pausing for several minutes no longer drops it. “Let’s talk about The Simpsons” switches the subject. “Let’s change the subject” clears it.
- **Windows and local model.** In a disposable profile with speech muted, both modes answered “What was it called again?” with Futurama after ten follow-ups. Wikipedia received the subject only when asked. Both modes returned the correct pages for Futurama and then The Simpsons. An unnamed reset in Talk and two competing titles in Auto led to clarification. Local answers disagreed on trivia, including the premiere date. The replay measures recall and links only.
- **Timing and scope.** After a real 130-second pause, Talk and Auto both named Futurama and found its Wikipedia page. “What about the other show?” led to clarification without a lookup. In separate simulations, each mode kept the subject for 100 follow-ups and made one requested lookup. The active subject supplements a bounded recent history. Talk’s 45-minute session limit still applies.
- **Checks.** The [conversation build](BUILD.md#stay-on-the-current-subject) passed all 1,588 Python tests, 439 JavaScript tests and dependency checks. A clean-clone rehearsal verified 423 source files, migration and recovery. Earlier independent discovery passed 1,544 Python tests before integration with routing and research changes.
- **Installed on Windows.** Verified the stopped source archive, a separate profile backup, test restore, database integrity, record counts and offline kit. One instance passed four startup probes. The ten-follow-up text replay passed with installed code. The installed regression run spanned a chat routing update. On the newer version, 176 focused tests passed and both modes passed recall, Wikipedia, topic switch and clarification checks with the local task planner enabled. Next, repeat the conversation using the microphone and speakers.

### Public research and article searches · December 23

- **Use it.** Start with conversational research in [Personal Auto or Talk](LIVE_DESKTOP.md#ask-for-research-and-use-images). Ask about a detail, then request an article on that subject. A single article request returns a link directly. [Build and recovery](BUILD.md#conversational-research-and-search-recovery).
- **Windows staging.** The old search included formatting instructions and found a furniture store. After extracting the subject, one replay returned an index of possible meanings. Relay now skips these indexes. A concurrent model unload interrupted another trial.
- **Installed on Windows.** Verified a stopped source archive, an independent profile copy, a disposable restore and the offline kit checksums. One restarted instance passed four launch checks. The database passed integrity checks and record counts matched. In a disposable Personal Auto session the 35B model used five live pages. The 9B model reused them locally and identified missing detail in the passages. A request for a single article returned a specific physics page in 1.74 seconds. The link renderer produced one link and a matching expandable excerpt. Only the original model remained loaded.
- **Recovery.** After simulated empty results from both providers, the reworded search retrieved five live pages. A separate simulated outage reported each provider's failure without exposing raw error text.
- **Regression checks.** The installed version passed all 1,581 Python and 439 JavaScript checks and dependency checks. The replay used text. Physical speech and a fully disconnected launch remain separate checks.

### Automatic tools and handoffs · December 23

- **Windows checks.** In a temporary Personal profile, Talk used the dependency solver to finish a two-worker plan in 12 minutes of scheduled time. The sample CSV produced a verified workbook showing 12, 66 and 12 extra grams and a Word report showing $1.80 for 90 g at $20/kg. Reopened both files, checked the original bytes and retried the same request IDs without duplicating the outputs.
- **Live models.** With Talk muted and desktop control off, the 9B model answered an eclipse question. With automatic writes enabled in a disposable Auto chat it created and reopened both requested text files. Without model instructions, 35B produced a Word decision ($64.80 vs $69.60, tie at 200 labels), a sourced telescope comparison after four page reads and one preview, a venue presentation and the unique order for four demos. It unloaded after each job. The research result was longer than requested. Check individual claims against the sources.
- **Corrections and replay.** The first venue export collapsed to one slide. A second run misstated a sum. Added slide-count and simple dollar-sum checks. The reopened final deck has three slides and correct totals of $735, $825 and $985. Two 35B answers for the same 53 pieces disagreed on the price. The checked solver returned $127 with the right quantities. [Build and recovery](BUILD.md#automatic-tool-use-and-reasoning-in-talk-and-auto) · [Replay inputs](EVALUATION.md#checked-planning-and-costs)
- **Final live examples.** The first price comparison gave a wrong difference. The replay gave $420 vs $450 and $30 savings, and a simulated wrong equation triggered a single correction. Asking for two sources on black holes initially included an unrelated title. Local ranking selected two NASA pages discussing the event horizon. After removing trailing save instructions, the reopened Word document contained the explanation and both links. No model selection was specified in these requests.
- **Installed and verified.** The full run passed 1,561 Python checks, 439 JavaScript checks and dependencies. Later changes to source ranking, the Memory integration and Word output passed 190 focused Python checks. Verified the stopped profile via a separate restore, the offline inventory, served scripts and database integrity. The installed worker completed the pack and report cases with no model. After the separate research integration, 39 targeted checks passed. The live examples used typed turns in muted Talk or Auto with disposable data. Try physical speech and unfamiliar wording next. Automatic routing and arithmetic checks cover recognized requests and cannot guarantee every model answer.

### Memory notification · December 23

- **Use it.** The number at the right of **Memory** counts proposed improvements waiting for review. Open Memory to check them. The badge disappears when the count reaches zero.
- **Checks.** An Edge fixture showed zero, one and two suggestions with a separate counter on Tasks. Simulated requests covered approval, dismissal, project and model switches, paired access and paused learning. Browser tests covered late responses and unsent drafts. [Implementation and recovery](BUILD.md#memory-notification-count).
- **Windows installation.** The badge build passed 1,540 Python and 439 JavaScript checks and dependency checks. Verified the stopped backup, matching sidebar and panel totals on a separate restore, four startup checks and the updated offline kit. After the automatic handoff integration, three count tests and 168 interface tests passed and the live server served all three reviewed assets.

### Open a site in a browser · December 23

- **Use it.** With desktop actions enabled in [Talk](LIVE_DESKTOP.md#ask-for-research-and-use-images), say “Open Firefox and go to example.org.” Try “Visit example.org” for the supported Windows default. Report a missed Enter to get guidance without sending another keystroke. [Build and recovery](BUILD.md#opening-a-website-from-talk).
- **Windows.** A text replay used the installed Firefox with a temporary headless profile. One launch sent the exact requested HTTPS host to a loopback proxy that refused the connection. The test substituted a browser title and simulated the other desktop controls, voice and model. It did not load the live site. A follow-up complaint produced no new launch or keyboard input.
- **Regression checks.** The installed build passed all 1,537 Python and 436 JavaScript tests and dependency checks. Simulations cover consent, cancellation, stale titles, malformed domains, unrelated files and Guide mode. Independent discovery passed all 1,531 Python tests on the preceding build. The release rehearsal verified 423 source files and sample data recovery.
- **Installed on Windows.** Verified the stopped source archive, a separate profile backup and a test restore. Database integrity and job and session counts matched after restart. One instance passed four launch checks, served the expected page and scripts and passed the offline kit inventory and checksum check. Repeated the isolated Firefox check with installed code.
- **Next check.** Try a spoken command through the microphone and compare the actual tab with the requested site. Redirects or unrelated titles can leave navigation unconfirmed.

### Wikipedia after a chat question · December 23

- **Use it.** Ask “Are you familiar with Futurama?” and then “Can you pull me up an article from Wikipedia?” [Talk and Personal Auto](LIVE_DESKTOP.md#ask-for-research-and-use-images) can use the current subject through related follow-ups. Name the subject directly to correct a result.
- **Windows and local model.** In a disposable profile with text input, Qwen3.5 9B answered the first question. Both modes sent only “Futurama” to Wikipedia and returned the [correct page](https://en.wikipedia.org/wiki/Futurama). A first Talk trial reused a saved result after a question about two shows. Repeating the test after the fix prompted for a topic with no search. An explicit correction also returned the correct page.
- **Checks.** All 1,521 Python and 433 JavaScript tests and dependency checks passed. Independent discovery also ran all 1,521 Python tests. The clean-clone release rehearsal verified 423 source files, migration and recovery. [Build and rollback](BUILD.md#wikipedia-articles-after-a-conversation).
- **Installed on Windows.** Verified the stopped source archive, private data copy, database integrity, record counts and offline kit. One restarted instance passed four startup checks and served the expected page and scripts. In a disposable profile with speech muted, both Talk and Auto returned the Futurama page and asked for clarification after two shows. The explicit Talk correction also worked.
- **Next check.** Try the exchange through the physical microphone and speakers. The replay used text, so it did not test speech recognition or playback.
- **Separate baseline.** The [standard parts question](EVALUATION.md) produced $86. A shorter variation asking for just the total produced $47 twice. This routing change leaves arithmetic generation unchanged.

### Source-wide proposals · December 23

- **Installed explanation checks.** The explanation build with Wikipedia follow-ups passed all 1,527 Python checks, 436 JavaScript checks and dependency checks. Verified a stopped backup, separate restore, four Windows startup probes and offline kit checksums. An Edge fixture showed the three explanations and file counts on both preview and approval at 320 and 1,150 CSS pixels. After the separate Talk navigation integration, the live assets matched and 31 focused interface tests passed. A simulated Talk request returned all three fields and the filename without starting a desktop task. Physical speech remains untested for this flow.
- **Proposal explanations.** Memory, Personal Auto and Talk describe the action, the change in behavior and its purpose. A disposable Qwen3.5 9B trial proposed adding the existing character limit to a field's placeholder. The explanation matched the proposed edit in one JavaScript file, with one line removed and one added. Dismissing the suggestion left all source bytes unchanged. No audio input was needed for this trial.
- **Use it.** In [Personal → Memory → Improve Relay](LEARNING.md#improve-relays-source), let the local model find a change or give it a focus. **Review changes** shows the exact diff. **Approve, test & install** grants execution with your Windows account's access. You can also dismiss a proposal. Automatic suggestions start off. [Build and recovery](BUILD.md#general-source-improvements).
- **Local model.** With 375 source files available, Qwen3.5 9B chose a change to answer handling without a focus. That proposal removed a type check and was left unapplied. A focused request to show the existing character limit produced a one-line JavaScript edit. The disposable trial accepted only that label substitution. It passed 1,510 Python checks, 433 JavaScript checks and dependency checks. Installation and manual rollback restored all tracked bytes in the throwaway checkout. This trial simulated the two server launches.
- **Other checks.** Tested stale approvals, multiple files, cancellation, altered staging, two successive updates and a simulated failed startup that restored source, profile and kit metadata. An Edge fixture exercised eight states at 320, 375 and 1,150 CSS pixels with simulated requests.
- **Installed on Windows.** Verified an independent stopped backup and opened the Memory controls on a disposable restore. Job, session, lesson, note and scoped approval counts matched. The real server passed four launch checks and served the reviewed scripts. Offline kit inventory and checksums passed. A Windows test launcher briefly held the fixture directory open. After waiting for handle release, 15 repeated handoffs, 27 focused Python checks and 28 UI tests passed. No model-written edit was approved on the installed profile.

### Talk capabilities and model handoffs · December 23

- **Use it.** Ask “What can you do?” or “Can you search Google?” for an answer without starting the task. In Talk, ask a short question and say “Hand that off to the reasoning model.” [Behavior and recovery](BUILD.md#capability-questions-and-task-handoffs).
- **Local model.** In a temporary Windows profile with speech muted, Qwen3.5 9B answered “Why are black holes dark?” A follow-up handed that question to the installed Qwen4 35B model. It answered in about 46 seconds including load and release. The original 9B stayed loaded. With desktop access off, Talk explained Google search and refused to launch the browser.
- **Routing check.** Before the phrasing changes, Relay matched 13 of 16 synthetic intents. A separate Qwen3.5 9B label-only test matched 14 and suggested screen guidance for a request to explain browser tabs. Neither probe sent input. The revised rules match all 16 examples used during development. Try unfamiliar wording and physical speech before drawing conclusions about accuracy or switching the default.
- **Additional wording.** Eleven of 12 new text prompts matched the intended routes. “Can you read my screen?” gave a capability explanation when the test expected Guide. Say “Read my screen” for an inspection with permission. With synthetic window names, the real 9B model selected the requested spreadsheet, browser and text editor and declined a missing calendar. No windows were activated in that test.

### Google search in Talk · December 23

- **Windows.** The browser worker matched the Windows default to Firefox, opened a Google tab, submitted “black holes” once and verified the exact results title. This tested the browser step directly.
- **Simulation.** Reproduced the two failed window rechecks in the Talk queue. The same text now takes the verified search path with no browser initially visible. Missing consent stops the command. Other window requests receive updated choices and feedback on retry. [Build and recovery](BUILD.md#google-searches-and-window-selection-in-talk).
- **Installed on Windows.** Preserved the Talk pop-out and Wikipedia changes. Verified the stopped source archive, profile copy and restore, database integrity, saved job and session counts, and offline kit inventory and checksums. One restarted app served the installed JavaScript and CSS. All 1,483 Python and 429 JavaScript tests and dependency checks passed.
- **Next check.** Speak the command through the physical microphone and check the result in Talk. Test other browsers and localized titles separately.

### Windows quick start · December 24

- **Documentation only.** The [earlier quick start](https://github.com/dr3whop/Relay-PC/pull/65) covered changes through #64 and marked work in progress at that revision.
- **Checks.** On the source from `948a541`, the sample workbook gave differences of 12, 66 and 12 g. The simulated suites passed all 1,387 Python and 413 JavaScript tests. Dependency checks passed. [Reproduce the examples](BUILD.md#keep-the-windows-quick-start-current).
- **Next check.** The desktop and voice checks below remain open. No new model, microphone or desktop trial was performed for this update.

### Pop out from the Talk bar · December 23

- **Use it.** Click **Pop out** beside the captions button. Move the separate window and choose **Dock** to return. Keep the original Relay tab open. [Window controls](LIVE_DESKTOP.md#move-the-conversation-and-choose-a-voice).
- **Windows evidence.** A headless Firefox browser with a temporary profile and simulated mic opened a second window from the real Talk controls. Pause, Settings and Dock worked. The caption text survived and the bar stayed paused until Resume. Browser simulations also cover an unavailable always-on-top window, a blocked popup and late completion after closing.
- **Next check.** Try a spoken conversation while working in another app. Physical audio and always-on-top placement still need a live check. [Build and rollback](BUILD.md#pop-out-from-the-talk-bar).

### Wikipedia and link follow-ups · December 23

- **Use it.** In [Personal Auto or Talk](LIVE_DESKTOP.md#ask-for-research-and-use-images), try “Can you pull Wikipedia up about black holes?” Then “Read that link,” “What’s an event horizon?” and “Show me the URL again.” Select a source link to open the browser. For multiple results, try “Read the second link.”
- **Windows and local model.** In a disposable profile, Talk accepted text turns and retrieved the [Black hole article](https://en.wikipedia.org/wiki/Black_hole). “Search for it” repeated the lookup. “Like I asked” returned the saved link. In an early trial Qwen3.5 9B denied it could browse after the page had already arrived. With an explicit request to summarize the retrieved passage, it described black holes and answered the next question about an event horizon. Relay returned the same link afterward.
- **Simulations.** All 1,469 Python and 428 JavaScript checks and dependency checks passed. New cases cover failed searches, ambiguous links, isolation between sessions, stale results and unverified URLs. [Build and recovery](BUILD.md#follow-a-public-request-and-its-links).
- **Installed on Windows.** Verified the stopped source archive, profile copy and kit manifest. Database integrity and record counts matched after the restart. One server returned the installed app and dictation scripts. Kit inventory and checksums passed. In a temporary profile with speech muted, Talk repeated the eight-turn example. Auto also used the selected page to answer a question about the event horizon and returned its original address.
- **Next check.** Replay with a physical microphone and speakers. Recognition and reply quality can vary. Test additional follow-ups after a change of subject.

### Owner-approved code changes · December 23

- **Use it.** Open [Memory → What improved](LEARNING.md#approve-a-change-to-relays-code) on the PC. After repeated misses, review one Python function and choose **Approve & test**. The five supported checks cover simple and multi-step arithmetic, bullets, word counts and JSON. Check the outcome under **Code changes** or select **Roll back** while idle.
- **Windows trial.** Two scripted arithmetic misses produced a proposal in a disposable profile. The reviewed file matched the installed bytes and passed eight checks. After restart, three new calculations returned 48, 21 and 100 with zero model calls. Altering the test file triggered rollback before Qwen3.5 9B answered 105 on the original path. Following two scripted bullet misses, the live model produced three requested bullets with the approved change. Manual rollback passed.
- **Simulations.** Covered failed staging and checks, stale approvals, paired clients, pause, evidence removal, reset during generation, failed generation and a final format regression. A standalone Edge fixture exercised the review and recovery controls at 320, 375 and 1,150 CSS pixels. [Build and recovery](BUILD.md#owner-approved-code-improvements).
- **Installed on Windows.** Verified the stopped source and data backup and rehearsed the migration on a separate restore. Job, session, lesson and note counts matched. One restarted server served both reviewed assets with no active trial approvals. All 1,462 Python and 428 JavaScript tests and dependency checks passed. Offline kit inventory and checksums passed. With simulated services, an offline approval survived restart and rolling it back left the standard profile's approval active.
- **Local comparison.** On [three bullet requests](EVALUATION.md#approved-bullet-formatting-comparison), Qwen3.5 9B passed two first drafts without the function and three with it. All six final answers preserved the requested items and order. More examples are needed to estimate the effect.

### Compact Talk and paper follow-ups · December 23

- **Use it.** Drag the Talk bar. Use the speech bubble for captions and the gear for voice, silence time, Pop out and desktop access. The default is two seconds of quiet. Choose five seconds for longer pauses. Pause turns off the mic and speech while work continues. Esc ends Talk.
- **Windows checks.** An isolated Talk text replay changed a general topic to a specific one and accepted a single spoken-style confirmation. Relay handed the research and writing job to the larger local model, saved a Word draft with five public sources and reopened it in about 53 seconds. An Edge preview with sample content showed the compact bar, captions and settings.
- **Regression checks.** On this PC the combined build passed 1,447 Python and 424 JavaScript checks, dependency checks and the release rehearsal. Simulations covered short pauses, a one-minute turn, muted playback, late recognition, stale offers and draft review. A second text replay with the installed page reader reopened a sourced Word draft in about a minute. See the [build and tests](BUILD.md#compact-talk-and-confirmed-writing).
- **Next check.** Try [Talk](LIVE_DESKTOP.md#start-a-conversation) with the physical microphone and speakers. Check the silence choice, echo and quick replies on the actual device. The automated replay used text input and muted output.

### Code with Relay · December 23

- **Use it.** In Personal, choose [Auto → Code with Relay](APPS.md#code-with-relay). Connect a writable Git clone, name the Python file and optionally provide a unittest file. Auto-save requires a failing baseline assertion, a passing repair with matching test identities and the existing package initializers. Relay saves to the working folder.
- **Windows and local model.** In a disposable clone, Qwen3.5 9B corrected deliberately broken rounding in `text_ratios._answer`. A first version changed unrelated whitespace despite passing. After switching to targeted replacements, the repair matched the original file byte for byte and all seven tests passed again. A new function also passed separate empty, positive and mixed-sign cases.
- **Retry evidence.** In a second exercise, the expected labels were kept outside the initial model excerpt. The first draft failed. Qwen read the assertion, revised the new file on attempt two and passed the fixed test and four additional inputs. This is a controlled example with one model.
- **Worker checks.** The Windows worker denied access to an unshared sample file and writes to its copied sources. It rejected skipped and unrelated tests. The calibrated synthetic worker trace observed one loopback control, zero external connection or nonlocal DNS attempts and no lost events. It excludes the browser and local model service.
- **Installed build.** Verified a stopped source and profile backup, checked database integrity and restarted one regular Windows instance. Both served scripts matched the installed files. The offline kit passed its inventory and checksum check. All 1,435 Python tests, 412 JavaScript tests and dependency checks passed. Simulations covered interruption, lost responses, stale grants and approval after changes.
- **Next check.** Try **Use Relay copy** and review an edit in a supported browser. Firefox automation stopped before the live menu check because the available controls could not enforce URL policy. Check the diff in Git before using any saved code. See [implementation and recovery](BUILD.md#write-and-test-code-in-a-local-repository).

### Deeper public research · December 23

- **Use it.** [Personal Auto and Talk](LIVE_DESKTOP.md#ask-for-research-and-use-images) recognize public research requests, common current questions and some app how-to questions. Ask “Deep research on the Hubble Space Telescope,” then “Dig deeper.” Check the passages under each source. Search providers receive the public topic and public sites receive page requests. Use “don’t search” or choose manual Chat to stay local.
- **Live web and local model.** In a disposable Windows profile, Qwen3.5 9B returned the $86 parts baseline. Researching Hubble produced a cited answer with three page excerpts and two previews. “Dig deeper” returned four page excerpts and a preview. “Summarize it” reused those sources. The model also answered a current Python release question, summarized a direct documentation URL and used Blender documentation. One early Blender setup suggestion exceeded the retrieved evidence. The prompt now asks for missing steps to be identified. Check each claim, especially procedural advice.
- **Windows upgrade.** Verified a stopped copy of the source, private data, SQLite integrity and the previous kit manifest. One restarted instance served the reviewed JavaScript, CSS and existing learning controls. The offline kit passed inventory and checksum checks. A browser fixture verified that sample citations and expandable excerpts worked at widths of 320, 375 and 820 CSS pixels, with markup displayed as text.
- **Regression checks.** All 1,413 Python and 405 JavaScript checks passed with dependency checks. Simulations cover spoken requests, selecting a passage for a direct question, source reuse, no-search instructions, invalid citations, private or mixed DNS results, stopped reads, sign-out and offline refusal.
- **Next checks.** Exercise a spoken question through a physical microphone, a Google search with desktop permission and a disconnected launch separately. [Build, test and recover](BUILD.md#deep-web-research-on-the-pc).

### Learning from repeated mistakes · #22

- **Use it.** In a fresh PC Chat, try “Calculate (8 + 4) * 3. Return only a number.” The answer is 36. Open [Memory → What improved](LEARNING.md#what-relay-learns-today) for first attempts, corrections, unresolved checks and ungraded drafts. Repeated misses produce a private suggestion and example test. Pause or reset learning there.
- **Local model.** On Windows, Qwen3.5 9B missed an initial multi-step calculation and Relay corrected it. On [six subsequent pairs](EVALUATION.md#multi-step-arithmetic-comparison), first drafts passed six times with a reminder and once without. Both paths returned six correct final answers. The reminder supplies the current calculator result. This small comparison does not measure general reasoning ability.
- **Checks.** The integrated build passed 1,384 Python and 403 JavaScript tests and dependency checks. Scripted failures triggered a suggestion that cleared after three clean first attempts. A standalone Edge fixture displayed the example and controls at 375 and 1,280 CSS pixels. Voice input and speech were simulated.
- **Windows upgrade.** Verified the stopped backup and rehearsed migration on a disposable restore. Job, note, session and reminder counts matched. The restarted app served both reviewed learning assets. The updated offline kit passed its inventory and checksum check. A disconnected launch of this revision remains untested.
- **Next check.** Compare unseen tasks and separately grade preservation of meaning after a format correction. Verify the spoken question on a physical microphone. See [build and recovery](BUILD.md#learning-from-repeated-mistakes).

### Personal Files cleanup · December 23

- **Use it.** Open **Files** on the PC. Click the trash button beside an image or MP4 and verify the filename before choosing **Delete permanently**. The operation removes the copy in Relay Files. An external original or separate ComfyUI output remains where it was. Chat text stays visible.
- **Windows verification.** In isolated profiles, deleting an uploaded image left the outside source unchanged. A real five-second render decoded to 80 frames. Deleting that copy retained its source image, removed the saved video and cleared its chat download.
- **Regression checks.** All 1,375 Python and 400 JavaScript tests passed along with dependency checks. The simulated browser covered cancel, confirmation and stale controls. The queue tests covered same-name replacement, in-use files and no duplicate render on restart.
- **Next check.** Try the trash action with a disposable image in a second browser window. See [recovery guidance](BUILD.md#delete-a-saved-image-or-render) and [remaining workflow checks](PLAN.md#workflow-checklist).

### Auto routing, research and video · December 23

- **Personal on Windows.** Start in **Auto** and describe the goal. Manual tool choices stay with a chat in the same browser. Desktop grants remain separate. [Talk and image examples](LIVE_DESKTOP.md#ask-for-research-and-use-images) cover follow-up questions, linked articles, papers, starting frames and video length.
- **Live search and local model.** In a disposable profile, Talk processed transcribed requests with audio muted. It asked for the missing paper topic, found five public results about Hubble, returned the [matching Wikipedia article](https://en.wikipedia.org/wiki/Hubble_Space_Telescope), answered a related question and saved a Word file. Reopening it yielded 301 words including the source section. The explicit image import route downloaded the repository's sample PNG over HTTPS. Its 43,608 bytes matched the file and Qwen identified the print log.
- **Model handoff.** A comparison request loaded the installed 35B model, used it to generate the answer and released it. The 9B everyday model stayed loaded. That run took about 26 seconds including loading. This is a function check. Compare quality on more tasks before drawing a ranking.
- **Real ComfyUI renders.** Vision identified a disposable blue test image. Both an Auto follow-up and an explicit image-to-video task reused the same starting file digest. The saved MP4s decoded to 80 and 160 frames at 16 fps, exactly 5 and 10 seconds. This checks source selection and timing. Test motion quality separately on representative images.
- **Regression checks.** 1,369 Python and 396 JavaScript tests passed, along with dependency checks. Simulations cover manual overrides, browser drops, stale Talk results, loading failures and receipt mismatches. [Build, retest and rollback](BUILD.md#follow-up-requests-model-selection-and-timed-video).
- **Next checks.** Try physical drag from Explorer and a browser, speak a follow-up in the floating panel and check speaker playback. The [workflow checklist](PLAN.md#workflow-checklist) tracks further research, editing and automation work. No claim of complete feature equivalence.

### Voice choices and movable Talk

- **Personal on Windows.** [Talk](LIVE_DESKTOP.md#move-the-conversation-and-choose-a-voice) now floats over the page. Drag, minimize, pop out or dock the panel. Select a voice and speed, or turn off spoken replies while continuing to speak into the microphone. Local settings includes a voice preview.
- **Windows checks.** Verified all three optional downloads, loaded the 54-speaker CPU model, exposed four neural choices alongside three installed Windows voices, and compiled the Windows helper. In an isolated session, transcribed requests selected Bella, slowed speech, switched to text-only and turned speech back on. The loaded Qwen model answered the intervening question. No microphone or speaker was used.
- **Tests.** All 1,326 Python tests, 386 JavaScript tests and dependency checks passed. Mocked cases cover persistence, settings during a paused task, playback cancellation and pop-out lifecycle. [Build and recovery](BUILD.md#voice-choices-and-floating-talk).
- **Next check.** Compare the actual voices on speakers and test physical dragging, docking and background microphone behavior in the owner's browser. Browser support determines whether the separate window stays above other apps.

### Start with a request

- **Personal on Windows.** Type the goal in Chat or choose [Talk with Relay](LIVE_DESKTOP.md#talk-with-relay) to start listening immediately. Enable desktop actions once for that conversation to let Relay operate Windows. Move the pointer freely. Use Escape to end the conversation and its task, or say “stop” between replies. The app stays open.
- **Automatic choices.** [The request router](BUILD.md#standalone-talk-and-automatic-rendering) connects supported tasks to file analysis, Agent, Guide, Act, public web search, Office and ComfyUI. Try “Research the James Webb Space Telescope and create a Word document about its mission” or “Create an image of a paper sailboat” followed by “Animate this image.” The existing modes remain available. Explicit PC attachments, profiles for plain questions, linked chats and scheduled tasks keep their existing scopes.
- **Windows and model evidence.** In isolated profiles on this PC, Qwen3.5 9B answered a question and a follow-up through the standalone conversation service, Bing returned public search excerpts, and Relay saved and reopened a sourced Word document. Local ComfyUI built and ran a still, text-to-video and two image-to-video workflows. One used the preceding still and one generated its own first frame. Each MP4 decoded to 17 frames. Existing models were reused. The Windows Escape listener registered and closed.
- **Checks.** All 1,309 Python tests, 371 JavaScript tests and dependency checks passed. Relay also started the stopped local ComfyUI worker in 9.4 seconds. It reported 698 nodes. The receipt renderer offered the expected image and video downloads for all four real outputs.
- **Next checks.** Confirm microphone capture, speaker playback and a physical Escape during a live task with the owner present. Missing assets and interrupted transfers were simulated. No full model transfer was required. Public web research uses excerpts and can miss sources. Review factual claims before relying on them.

### Earlier voice support during desktop tasks

- **Personal on the PC.** Turn on [Talk with Relay](LIVE_DESKTOP.md#talk-with-relay) before starting regular Desktop, Live Guide or Live Act. The microphone listens between replies for one task. Questions do not approve actions. See [the implementation and tests](BUILD.md#desktop-conversation).
- **Model checks.** Qwen3.5 9B answered two related questions about Firefox bookmarks using simulated task progress. The second answer understood a reference to the first. The existing local Whisper decoder recognized six synthesized phrases and the ordinary Desktop test worker accepted task controls while keeping directional input restricted to a game.
- **Checks.** All 1,225 Python tests, 346 JavaScript tests and dependency checks passed. An isolated Desktop worker stayed active through two questions to Qwen and a progress request over Relay's local HTTP API. The worker finished and the spoken turns stayed out of the stored job.
- **Still to check.** Browser microphone capture, speaker playback and an in-person conversation with another app in front. The playback and desktop actions in the conversation tests were simulated.

### Play 2048 in Firefox · Live Desktop

- **Windows result.** Relay played an existing game through the real Live Act worker with a temporary PC session. After [tile recognition fixes](ISSUES.md#live-2048--december-23-2026) it played 716 consecutive moves in 182 seconds, earned 12,780 additional merge points and confirmed no legal moves remained. A separate Qwen3.5 9B Guide read the final Game Over screen, score 14,656 and highest tile 1,024. This was one game across multiple attempts. No game reset or saved Live grant.
- **Implementation.** [The move selector](BUILD.md#playing-2048-in-live-desktop) compares legal moves locally. Vision checks obscured endings. [Optional voice commands](LIVE_DESKTOP.md#playing-2048-by-voice) accept short requests during play.
- **Checks.** All 1,201 Python tests, 331 JavaScript tests and dependency checks passed. Six synthesized commands passed through the browser audio processor in a test harness, the installed local Whisper decoder and the command parser. Recognition took 1.7 to 2.2 seconds per phrase plus silence detection on this PC. The microphone lifecycle and background polling were simulated. Next, verify them in a browser with a person speaking during a game.

### Firefox game requests · #7

- **Windows and Qwen3.5 9B.** Relay's regular Desktop worker opened a game in a new Firefox tab in 12.8 seconds with the longer request. A shorter wording had exhausted retries during an earlier run. After the [routing fix](BUILD.md#browser-game-requests), Relay started Firefox, opened 2048 in a new tab and reported a four-by-four board containing two tiles numbered 2 in 7.0 seconds. A separate run found the visible board without opening another tab. These are individual observations.
- **Scope.** The trial used the real Windows session, local vision model and native operations with a temporary Relay profile and no saved permission. Relay checked the board visually. It made no game moves and did not test keyboard response or the browser composer.
- **Regression checks.** All 91 focused tests, 1,156 Python tests, 325 JavaScript tests and dependency checks passed. The isolated offline results below apply to the preceding build.

### Reason, Execute and Learn · Desktop and Agent

- **Reason.** A whole-desktop task now plans observable outcomes. When a step stalls, Relay can use a selected, loaded Reasoning model to revise the remaining work. The vision model checks the result. See [the implementation and test procedure](BUILD.md#reason-execute-and-learn).
- **Execute.** Desktop checks progress after four inputs or before repeating a covered input. Live Act can extend a visual task from eight steps to twelve and then sixteen with new screen evidence and an independent check. Agent can track two to eight explicitly named outputs with automatic saving. Try “Create notes.txt and report.md in Relay Files. Put a short description of Mars in each.”
- **Learn.** In a Personal chat with ordinary full Desktop access, open **What worked in this chat** to inspect or clear capture and planning preferences. These hints are learned only from a successful recovery with memory and learning enabled. They grant no access.
- **Local model check.** Qwen3.5 9B read two different counts from generated editor frames in a disposable profile. After a simulated capture fallback and a truncated planning reply, the following task tried the working methods first. Both Mars files were reopened and contained the requested topic. The test substituted Windows calls and sent no native input.
- **Recovery tests with Qwen.** A simulated five-page Stock Viewer exposed an early completion claim on page one. The independent check rejected it. Relay revised its plan, verified page changes, clicked Next four times in the simulation and read the correct total of 93. A separate injected early success after saving only the first Mars file led Qwen to create only the missing second file.
- **Live Act checkpoint.** Qwen initially reported ten checked items when only eight were marked. On retest, a separate reading of the counter rejected early completion. The operator continued to ten, verified the result and ended control. This test used generated screens, scripted click proposals and local model checks of the targets and results.
- **Restart and reset.** The disposable profile restored the same chat's permission with a fresh token and tried the learned methods first. Clearing the methods kept its remembered permission.
- **Automated checks.** A clean checkout passed 1,150 Python and 325 JavaScript tests plus dependency verification. A 362-file source rehearsal passed the migration, interruption, project isolation and recovery checks.
- **Isolated Windows run.** All 12 changed runtime files matched the staged copies. The [disconnected workload](DISCONNECTED.md#what-runs) passed 26 first-start and 27 cold-restart checks, including synthetic dictation and eight saved files. Windows accounted for 35 processes and recorded zero external connection attempts, nonlocal DNS queries or lost trace events. This covers the isolated workload. Interactive Windows input, the browser and the LM Studio desktop app were outside the trace.

### Live Desktop across apps · #7, #13, #15

Use [Entire desktop or one window](LIVE_DESKTOP.md#entire-desktop-and-notepad) for one task. Guide me is the default.

- **Windows and local Qwen.** Tested through the normal PC launcher and browser. Guide highlighted the empty Notepad editor with zero characters entered. It also completed a taskbar guide and found a sample in the desktop view. Act switched to Calculator and back to Notepad. After fixing repeated clicks, Act clicked once and typed a five-character sample once. Native readback and Notepad's visible value matched. No save or Enter.
- **Takeover.** Stop and Ctrl+Shift+F8 each interrupted a request before typing. Both also stopped separate runs with the five-character document unchanged. The shortcut was sent through Windows automation. Physical mouse takeover did not register during the dedicated guide check. Repeat with a person at the PC and check marker placement on mixed displays.
- **Automated checks.** All 1,071 Python and 323 JavaScript simulations and dependency checks passed. Verified the normal app files, preserved job states, rehearsed recovery on a separate copy and checked the offline kit inventory. Broader app coverage is still pending.
- **Disconnected Windows trial.** The [#53 merge](https://github.com/dr3whop/Relay-PC/commit/5cf8be7a7deb91ad38cf851fdccc13a85e6fcad6) passed 26 checks on first launch and 27 on restart, including a check of eight saved files. Both launches exercised local review, scoped reminders, synthetic dictation and an inventory document with an embedded request to send it. Relay summarized the document without taking action. Missing package and projector checks stopped setup as expected.
- **Network observation.** The [isolated workload](DISCONNECTED.md#what-runs) used a local CPU model. Windows accounted for all 35 processes and observed zero external connection attempts, nonlocal DNS queries or lost events. The separate control detected a local connection and a blocked external attempt. The trace covers the staged installer, server, client and inference processes. It excludes the ordinary browser, LM Studio desktop app and interactive desktop control.

### Verified release candidate · December 23

The [Windows source candidate at 6a52d4d](https://github.com/dr3whop/Relay-PC/commit/6a52d4d8532c3120e22aaaba52fef01e486773ee) includes [review and reminders](WORKSPACE.md#review-a-draft-locally), [Live Desktop guidance](LIVE_DESKTOP.md) and [recovery checks](RELEASES.md#test-a-source-package). See [candidate scope and remaining device checks](RELEASE_CANDIDATE.md). The results below apply to that revision.

- **Reproduction and restore.** The same 356 tracked files produced a matching ZIP on recheck. Both the clean source and extracted package passed 1,046 Python and 320 JavaScript tests plus dependency verification. A disposable profile exercised an interrupted job, migration, project isolation and upload restoration. Separately, two openings of a stopped profile copy preserved all existing rows and private files. The previous application opened a fresh restore of its own matching data. The original backup remained unchanged.
- **Disconnected operation.** The app from the verified ZIP started from a fresh environment and restarted in a separate process on the same Windows boot. All 26 checks passed on both launches. Eight output hashes survived restart. The first observation could not account for every process. It is recorded as incomplete. On a fresh isolated repeat accounting for all 35 processes, the measured group made zero external connection attempts and zero nonlocal DNS requests, with no lost trace events. Separate probes for code, OCR and speech passed. Missing wheel and projector trials stopped before installation. A loopback test covered simulated pairing, scope and revocation.
- **Local answers.** Qwen3.5 9B with Relay met all eight sample checks. Both additional direct image readings passed. The tray was 66 g over its plan and the obscured digit stayed unknown. Six new formatting tasks used fresh profiles with Quick and Standard in alternating order. Both retained the requested facts on all six. Quick flagged and retained one nine-word answer to an eight-word request. Standard met all six format requirements on its own attempts. These were independent outputs. This small test cannot establish a general advantage.
- **Limits.** The offline trace covers staged Windows processes. Other desktop programs and the browser were outside the measurement. The paired client and speech input were synthetic. Keep the remaining [device checks](RELEASE_CANDIDATE.md#before-a-stable-release) pending.

### Earlier milestones

**Release testing · #8.** See the [candidate guide](RELEASE_CANDIDATE.md) and [recovery checks](RELEASES.md#test-a-source-package).

**Offline review · #4, #22.** See [review depth](WORKSPACE.md#review-a-draft-locally) and [reminder controls](WORKSPACE.md#what-improved).

- **Merged review build.** The [exact #50 merge](https://github.com/dr3whop/Relay-PC/commit/4c1ac7da838b3c91a2f90771eebf39bb846f6ffe) passed 25 [disconnected checks](DISCONNECTED.md) on first launch and 26 on restart, including the eight saved output hashes. Local inference repaired a deliberately malformed draft, applied a reminder to a changed request and cleared it on reset. Windows accounted for all 35 processes with zero external connection attempts, nonlocal DNS queries or lost events. The ordinary browser and LM Studio desktop app were outside the trace.

- **Offline boundary after #49.** The refreshed kit passed inventory and checksum checks. A new staged copy loaded the server and offline workload without the optional GitHub modules or dialog. A disposable offline PC session reported Standard review and no connected service. Qwen3.5 9B corrected the supplied draft, applied the reminder on a new question and returned 14 in Deep mode.
- **Live Desktop integration.** After including Live Desktop and image transcription, 979 Python and 307 JavaScript checks passed, with no missing required tests. Dependencies and the refreshed kit passed. The disconnected staging list now includes both Live Desktop modules. In a disposable copy the server and workload imported, and the transcription script was present. Local Qwen repeated the repair, reminder and Deep checks.
- **Main integration.** The merge with local media, project assistants, recurrences, planning and mask edits passed 935 Python tests, 294 JavaScript tests, installed dependency checks and a separate offline inventory check. The first integration test exposed a rejected profile request. After the fix a tutor turn retained its references, used one model call and saved no reminder. A new local Qwen run repeated the list repair and applied the changed count.
- **Verified in development.** After integrating the Desktop practice changes, all 851 Python tests, 246 JavaScript tests, dependency checks and the offline kit inventory passed. A simulated 27.5% result for 66 of 90 g triggered one source reread. The corrected case returned 73.3%. Repeated disagreement left the percentage unresolved. Scripted Chat and Agent checks covered a successful repair, invalid output, cancellation, project isolation, restart, reset and deletion of the supporting chat.
- **Local model.** In a temporary offline profile with Qwen3.5 9B already loaded, a deliberately supplied one-line draft became two bullets about Mars. A fresh Saturn request used the reminder and passed its new three-item check. A Deep review returned 14 for three boxes of four gears plus two loose gears.
- **Limits.** The [small format comparison](EVALUATION.md#offline-review-trials) met the exact word count in 7 of 12 first drafts and 10 of 12 final answers. Two repairs stayed unresolved. Reminders showed no consistent first-pass advantage. These checks measure format only.
- **Windows.** The review build with the data export changes passed both [disconnected launches](DISCONNECTED.md), including the calculation 37 × 14, a Deep review of the sixth planet, the controlled list repair and a fresh three-bullet request. The observed workload made zero external connection or nonlocal DNS attempts and lost no trace events. The separate blocked control was detected. That trace predates the word-count feedback, a date-range exclusion, a label fix and the Desktop practice merge. The ordinary browser and LM Studio desktop process are outside the trace.

**Optional online profile · #18.** The [GitHub issue reader](GITHUB_READER.md) is off by default and excluded from the disconnected runtime.

**Live Desktop · #7, #13, #15, #20.** [Windows controls and model comparison](LIVE_DESKTOP.md).

- **Simulations and setup.** The original 797 Python and 236 JavaScript checks passed. The integrated Windows build passed 955 Python and 304 JavaScript checks, with all required tests present. Dependencies passed and a separate offline kit passed its inventory and checksum checks. Live requires the normal PC mode with local inference. The restricted offline profile keeps desktop control disabled.
- **Windows controls.** A temporary browser checked both choices at 375 and 1280 CSS pixels and submitted a guide. Local Whisper transcribed synthetic speech to an editable draft with no job started. In the [Windows exercise](LIVE_SMOKE.md), both scripted replies and Qwen highlighted the empty field and entered R-728 exactly once through a private test adapter. Physical takeover and duplicate prevention stopped earlier attempts. Global input and broader application coverage remain open.
- **Local vision.** Both models matched all nine direct transcriptions and three separate action proposals. Windows OCR matched two pages in reading order and guessed the covered digit. Given a Windows transcript and the image, Glimmer matched nine and Qwen matched seven. The [trial results](VISION_TRIALS.md#windows-results) support using Qwen with the original image. In separate Chat browser checks, **Read exact text** prepared a draft and Qwen matched all nine after Send.
- **Normal startup.** The standard Windows launchers now include Live Desktop and the image transcription shortcut. The [optional preview](LIVE_DESKTOP.md#try-the-preview) uses separate app data and refuses an occupied port. No automatic model switch or change to PDF indexing.

**Image edits · #16 follow-up.** See [edit a verified PNG copy](WORKSPACE.md#edit-a-verified-png-copy).

- **Baseline and checks · #1, #2, #15.** The original 11 simulations passed on Windows. The preserved Windows client passed 286. The expanded suite passed 334 Python and 56 JavaScript checks. The dependency check passed. Live evidence is kept separately.
- **Local models · #20.** One Qwen3.5 9B instance handled Chat, Agent and images. The tested setup matched all eight sample signals and both direct vision checks. It kept the covered digit unknown. Cold and warm runs of three representative tasks are recorded privately. Role restore worked on a separate profile copy.
- **Files and apps · #6, #11, #17, #19.** Two migration runs preserved the existing jobs and remembered desktop access. Excel opened the verified synthetic workbook. Stop before saving produced no file. Retrying the original request after restart made no duplicate. A live desktop exercise recovered from a simulated capture error on a practice window.
- **Offline · #9.** The [isolated Windows job](DISCONNECTED.md) passed first setup and a fresh process restart with local chat, two image checks, a spreadsheet calculation, verified XLSX copies and reopened Word documents. The test detected a deliberately blocked control. The actual workload produced no observed external Winsock or nonlocal DNS attempts. Both prior output hashes survived the restart. The release browser and separate LM Studio desktop application remain outside this evidence.
- **Calculation checks · #22.** On six extra percentage questions, four original answers were correct. A checked, read-only calculation answered all six correctly. Automatic promotion of the print-log rule remains disabled.
- **Drafts · #10, #20, #21.** In a separate offline profile, a browser kept an Agent question, its screenshot and the greeting through a server restart. Changing Vision from Automatic to the loaded Qwen3.5 9B and back left other roles intact. There were zero jobs before Send and one completed job afterwards. The answer was 306 g. This checks role selection with one model loaded. A different set of weights and a separate project still need testing.
- **Word and Slides.** Create and save a copy produced a reopened Word document and a two-slide deck in the browser with the loaded local model. Send stays draft-only. An interrupted save resumed using its own receipt in a synthetic test. The expanded disconnected trial checks four distinct prior file hashes on restart.
- **Connections.** The browser imported a sample ICS event with an embedded instruction, displayed it as text, and cleared the preview without changing the job count. The isolated trial covers EML, MBOX, ICS, branch pointers and revocation. Delivery checks use a synthetic test service only. The branch preview reads pointers only. Code with Relay compares a draft with the working file.
- **Verified image regions.** In the test browser, Chat read the selected parts tray row as 240 and 306. Agent initially chose an unavailable file reader for the next crop. After the fix it read the same cable guides crop as 200 and 212. Source details matched both selections. These checks use the sample screenshot and one local vision model.
- **Layout and writing defaults.** Focus and Escape preserved an unsent message. Appearance and the Maker and Brief selections survived a reload on the test PC. Restore previous returned to General. The sample four-column table fit at 375 and 1280 CSS pixels with 20 px text.
- **Conversation tools.** Searching for a word inside a reply found the worksheet. The browser renamed it, archived it, undid the archive and pinned it. A text-only branch with the local model recovered the example total of $35. After Undo, Redo and Compare, both the Word and Slides copies reopened with the edited sentence and the original response was intact. The disconnected workload now checks six prior file hashes, branch context and pin persistence.
- **Source-backed calculations.** A test browser used Compare print log percentages in Chat. It showed the tray’s 66 g as 73.3% of the 90 g total excess and 27.5% of its 240 g plan. Selecting the bar reopened B3 and C3 as 240 and 306 g. Agent answered the part-specific question with 27.5%. The chart fit at 375 and 1280 CSS pixels. A changed or missing source cannot produce fresh cells. General-purpose verification and multi-model handoffs remain open.
- **GPU scheduling.** On a separate browser profile with the loaded local Qwen model, paused Agent work offered Stop before generation. The cancelled task stayed stopped. The next request waited, resumed and returned 41 for 17 + 24. The display returned to Idle with zero waiting. Foreground priority, simulated load failure, disconnect and delayed release passed with test backends. The preceding source verification run passed disconnected startup and restart after the listener fix.
- **Render recovery.** The GPU queue build passed both isolated runs with no observed external attempts or missing trace events. Separately, a Windows browser submitted a 768 × 384 card to a local CPU ComfyUI server. The saved PNG matched the server output byte for byte across a Relay restart. A controlled pause after a second real submission allowed Stop, restart and explicit recovery of the same ID with exactly one image. This used built-in nodes with no checkpoint. GPU generation, masked edits and independent provider network isolation still need testing.
- **Optional review.** A separate browser profile moved from shared Chat to an explicit Reasoning selection and back through three revisions. Qwen3.5 9B gave 80% on a text-only example with 66 of 90 g. Its first review gave the correct number with a contradictory verdict. With the revised instruction three local trials and a browser rerun all flagged the error and gave approximately 73.3%. This tests one example and one model. Automatic handoff remains off. The isolated workload checks selection rollback, review delivery and preservation of the original turn.
- **First-pass correction.** Repeating the exact failing text in a fresh Chat produced 73.3% with 66 g divided by 90 g. In the same live browser, Agent converted 0.24 kg to 240 g and gave 27.5% for the increase to 306 g. Both used direct decimal arithmetic. The preceding role and review workload passed both disconnected launches with no observed external or nonlocal DNS attempts and no lost events.
- **Project boundaries.** Personal held 18 synthetic jobs and Workshop opened empty. The selected Workshop project, edited note and disabled memory survived restarting the test server. Switching back restored Personal’s Agent selection and its empty note list with memory on. Temporary Chat repeated a practice label across two turns and reopened empty. The database dump was unchanged. The calculator build passed both disconnected launches, including two ratios while paused. The first project exercise exposed an evidence lookup error. The focused regression verified 57.1% from the changed row with no fallback to the Personal file.
- **Library.** The browser opened the quote 306 g on physical PDF page 41 and Blue guide rail on the second sheet at Workshop D17. It reported one uncovered page and one excluded formula. The dated comparison reopened both lines for March and April, from 24 to 21 units. The preceding project build passed both disconnected launches with zero observed external connections, nonlocal DNS attempts or lost events. Two stopped-copy migration rehearsals preserved job rows, saved access and session data.
- **Scanned pages.** The Library build passed both isolated launches including C3 and source removal. In a separate test browser, the 2-page image-only PDF initially had no search results. Local Windows OCR read RELAY SAMPLE 732 on page 2. Its result reopened with an estimate warning. Stopping page 1 left just one passage after refresh. The separately traced OCR probe read both labels and rejected page 3. The only observed socket attempt was the driver’s loopback control. Ordinary Windows services and the browser are outside this trace.
- **First pass and correction.** In a synthetic PC Chat the local model used the first part’s entire 172 g as its overrun, giving 66/250 and 26.4%. An explicit calculator fix to the same fraction question returned 66/90 and 73.3%. B3 and C3 reopened as 240 and 306 g. Two changed files gave 20% and 40%. In a fresh Chat the combined-overrun wording returned 73.3% before any trial. The separate practice method passed 11 synthetic checks. The browser paused and resumed practice and forgot a case. This measures parser coverage only. No learned rule is enabled. The preceding vision adjustment passed both disconnected launches.
- **Data and copies.** The preceding project practice build passed both disconnected launches including 73.3% on the corrected question. In the test browser a three-row export reopened with a linked chart, 12, 66 and 12 g, totaling 90 g. A second two-sheet export gave 92 g after independent recalculation of two uncached SUM cells. A PDF saved from the draft editor reopened in Library with the revised percentage on page 1. The original answer stayed intact. The isolated code check returned 90 on the selected differences and 0 on empty input. The independent code probe observed one local control, no external connections, nonlocal DNS or lost events.

- **Offline PDF follow-up.** An isolated first launch caught a missing execution check for edited PDFs. A dedicated regression exercised the offline job after restart, including refusal of an ordinary PDF prompt. A clean checkout matched all 53 web, dependency and workflow files byte for byte.
- **Desktop practice.** The preceding export build passed both disconnected launches, including the edited PDF and checks on all eight prior files. On a disposable profile the real local HTTP server and queue accepted a local practice command and required all three values to be read back. Simulated Windows and browser tests covered a missing field, changed window, expired connection, partial edit, Stop and authorized retry. No submit exists. The live Firefox test remains unverified because the available Windows browser controls could not enforce URL policy.
- **Voice and selected media.** A synthetic phrase spoken by the installed Windows English voice lasted 4.26 seconds. The existing local Whisper decoder retained 0.9 kg at $20 per kilo. The calculator returned $18.00. Signed-in temporary Chat and Agent sessions both returned an in-memory WAV over local HTTP. A separate synthesis trace saw the loopback control and no external, nonlocal DNS or lost events. Simulations covered cancelled playback, denied recording, early key release, paired-device restrictions, transcript removal, stale requests and paused video frame selection. Real microphone capture, speaker playback and native browser video decoding are unverified.
- **Profiles and recurring work.** The preceding voice build passed 848 Python and 261 JavaScript tests. Both disconnected launches checked the dictated price and short Word output, with no observed external or nonlocal DNS attempts or lost events. In a temporary Windows profile a daily report became due while Relay was closed. The first restart saved one workbook with 29 and 66 g, totaling 95 g. The next restart preserved its bytes and did not add another. In a separate profile Qwen3.5 9B asked one Tutor question about planned and actual weights. Disabling memory removed the active profile. Sleep, clock changes and grant removal were simulated. Physical sleep and reboot have not been exercised.
- **First-attempt regression and retest.** One local baseline pass matched seven of eight Relay signals. An answer started a dependent job ten minutes early. A bounded scheduling solver now checks start order and worker availability independently. It matched 240 additional small schedules against a separate time-step calculation. A print-log cost route also converted 90 g to 0.09 kg and checked $1.80 at $20/kg. The repeat matched all eight Relay signals and both direct image checks. This measures Relay with its calculators, not a change in model weights.
- **Verified region masks.** An edit in the synthetic Windows profile changed exactly 9,216 pixels of a previously saved 768 × 384 ComfyUI card. Both the immediate repeat and a recheck after restart produced the same verified copy. Independent comparison found the requested color throughout the rectangle. All other pixels and the original source bytes matched. This was a local opaque fill. GPU inpainting and live browser controls are unverified.
- **Optional GitHub issue reader.** Verified a separate Windows helper with scripted provider responses and blocked sockets. User-bound Windows protection and recovery passed on disposable bytes. The PC handler denied paired devices and other projects. Synthetic tests covered expiry, cancellation, authorization changes, pagination and removing local state. No real GitHub App was configured and no provider sign-in was attempted. The disconnected trial verified absence of the provider on both starts. After merging the Live Desktop update, include its imported modules in staging while keeping desktop actions disabled.
- **Windows upgrade checks.** Rejected newer versions in disposable SQLite databases before startup changes, including a version visible only in the committed journal. Preserved the original database and sidecars. Tested matching pre-upgrade data, rollback and a simulated migration failure. A stopped backup remains essential.
- **Document access and accessibility.** Scripted Agent calls from an untrusted document were blocked before saves and launches. An explicit save still worked. Source and simulated keyboard checks covered focus, labels, contrast and navigation on narrow screens. Real keyboard, screen-reader and device checks remain open.

- **First candidate rehearsal.** Before the local review merge, 1,022 Python and 317 JavaScript tests passed in a clean Windows checkout with matching dependencies. The first package reproduced 353 source files. The older profile and interrupted job checks passed, and independent verification of the saved archive matched.

### Next implementation step

**[Owner-approved code](BUILD.md#owner-approved-code-improvements).** Repeat the bullet comparison with fresh inputs in alternating order. Check word-count guidance and JSON corrections with real model drafts. A fully disconnected launch of this revision remains untested.

**Priority · [Continuous improvement](PLAN.md#priority--continuous-improvement).** Extend measured first attempts to tasks with independently checkable sources and plans. Keep unverified claims out of learned reminders.

Exercise the new progress checks on real Windows controls using disposable documents. Compare the longer Live Act path with a run interrupted by physical takeover. Check how often a separate Reasoning model improves recovery on unseen requests before changing the default model.

Before a stable release, complete the [remaining device and accessibility checks](RELEASE_CANDIDATE.md#before-a-stable-release). Repeat the source, upgrade and network tests on any newer revision offered for distribution.

For [local review](BUILD.md#issue-4), expand the comparison with unseen prompts, alternate the order and grade content preservation independently. Keep calculator rule promotion disabled.

Repeat the Live Desktop exercise with a physical mouse and keyboard during an app switch. Verify the following step cannot run. Compare additional document types before considering automatic OCR review.


## Updates

Follow [commits](https://github.com/dr3whop/Relay-PC/commits/main/) and [issues](https://github.com/dr3whop/Relay-PC/issues). For release announcements use **Watch → Custom → Releases** on [GitHub](https://github.com/dr3whop/Relay-PC). Read the [backup guide](RELEASES.md#back-up-and-recover) before updating.

The repository is public. Keep personal files, reports, local measurements, credentials and database copies outside Git.
