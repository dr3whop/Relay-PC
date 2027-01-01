# Relay 2.0 · A local Windows assistant

**Roadmap update · December 23, 2026**
[Current app](../README.md) · [Model downloads and engineering notes](LOCAL_STACK.md) · [Model upgrades](MODEL_UPGRADES.md) · [Learning](LEARNING.md) · [Interface design](WORKSPACE.md) · [App connections](APPS.md) · [Test pack](EVALUATION.md) · [Live issues](https://github.com/dr3whop/Relay-PC/issues)


Today brings scoped task state, upcoming Personal checks and provider notices together with the existing Chat composer. The desktop and paired mobile layouts share routes and capability boundaries. See the [implementation and rollback](BUILD.md#desktop-and-iphone-shell).

## From roadmap to working code

[Current status](STATUS.md) · [Build notes for each issue](BUILD.md) · [First patches](FIRST_BUILD.md) · [Resource register](RESOURCES.md) · [Samples](samples/README.md)

For every new goal, document existing files and functions, proposed interfaces and dependencies, the sequence of changes, tests, remaining questions and recovery. Follow [the same checklist](../CONTRIBUTING.md#plan-every-change) when the approach changes. Milestones describe product outcomes. Use the build guide for dependency order.

## Priority · Continuous improvement

Make [learning from verified mistakes](LEARNING.md) a standing part of every milestone. For each new reasoning task, define an independent check, record the first attempt separately from the final result, and try fresh examples after a correction. Show repeated failures and a proposed program change in **Memory → What improved**. Keep code changes in the tested update process. See [issue #22](https://github.com/dr3whop/Relay-PC/issues/22) and [build steps](BUILD.md#learning-from-repeated-mistakes).

- [x] Track arithmetic and format checks, reuse verified corrections locally and answer “How can you improve yourself?” in Personal Auto and Talk.
- [x] Let the local model discover [source-wide changes](LEARNING.md#improve-relays-source), submit an original diff for owner review, test the approved version and recover the previous installation.
- [x] Let the PC owner [review a Python change](LEARNING.md#approve-a-change-to-relays-code) for a recurring miss. Have Relay write and test it, activate the passing version and restore built-in behavior automatically or on request.
- [ ] Extend coverage to verified source selection and multi-step plans. Compare first attempts on changed inputs, preserve unknowns and check for regressions before adopting a new method.

## First desktop session · December 23

The [Windows build notes](WINDOWS_BUILD.md) describe the first implementation. See the [current checkpoint](STATUS.md#implementation-checkpoint) for remaining work. The longer feature plan below is a backlog.

- [x] Stop the idle app, verify the [backup](RELEASES.md) and compare local changes with a fresh clone. Preserve separately installed models.
- [x] Test the [Qwen3.5 9B pair](LOCAL_STACK.md) with a single model loaded.
- [x] Check the original tests and the Windows application suite. Keep simulations and live Windows results separate.
- [x] Run text and [image samples](samples/README.md) through Relay and try the images directly in LM Studio. Record first answers, timings and observed GPU memory in [private reports](MEASURE.md).
- [x] Record model IDs, files, runtime and settings privately. Keep the synthetic workbook as a [recovery example](WINDOWS_BUILD.md) for future upgrades.
- [x] Record the original [print-log questions](EVALUATION.md#learning-drills) and checked results separately, including a fresh example. Automatic promotion of the practice rule remains disabled.
- [x] Prove the first [owner](https://github.com/dr3whop/Relay-PC/issues/19) and [local app](https://github.com/dr3whop/Relay-PC/issues/17) workflow. Save a separate print-log workbook, verify it, open it in Excel and test stopping before save and retrying after restart.
- [x] Complete a [disconnected cold process restart](DISCONNECTED.md) and audit attempted connections for the installer, Relay and the native inference server in the Windows test job.
- [ ] Repeat the [offline check](OFFLINE.md) with the target release browser, desktop provider and any enabled adapters.
- [ ] After each session, record the observed outcome, what changed, what is still untested and the next action in the relevant issue. Update this plan whenever the order changes. Keep version numbers provisional until checks pass.

## The target experience

Start with a question you can check. Give Relay a screenshot and a worksheet, ask it to explain the discrepancy, then click the answer to see the exact cells and the calculation. Ask for an editable report. Relay should create the copy automatically and show you the result. That single workflow drives the first milestones.

**What stays local** · The goal is to run models, search, voice, generation, calculations and storage on one Windows PC. GitHub is for source history. Keep the offline installation kit separate and prohibit runtime cloud fallback.

**What success means** · Use [ChatGPT’s capabilities overview](https://help.openai.com/en/articles/9260256-chatgpt-capabilities-overview) to choose [workflows Relay can test](#workflow-checklist). Measure each outcome independently. Live web requests require a connection. Offline, use dated local sources and disclose missing information.

## Keep Relay personal across upgrades

**Personal workspace** · [Personalization #21](https://github.com/dr3whop/Relay-PC/issues/21) starts with the 1.1 interface. Open on a single composer and a short Continue list. Offer a quiet focus view, live theme and text controls and a preferred reply style. Add separate Maker, Study and Home settings with scoped memory in 1.4. See [the workspace plan](WORKSPACE.md).

**Models** · [Upgrades #20](https://github.com/dr3whop/Relay-PC/issues/20) starts with the first baseline. Before adding specialists, map Chat, Vision, Reasoning and Tools to replaceable local configurations. Keep Auto as the default. Test replacements one at a time on the same work. Keep the old model, runtime and settings available. Use [the upgrade plan](MODEL_UPGRADES.md) for effort estimates, release checks, comparisons and recovery.

**Proof** · Switch Vision alone, resume a draft with the correct source and personal settings after an offline restart, then restore the previous model without losing the draft or repeating an action. Include the result in every relevant patch report. No external release checks run in offline mode.

## Learn from mistakes without repeated feedback

[Learning plan](LEARNING.md) · [Issue #22](https://github.com/dr3whop/Relay-PC/issues/22). Start with the print log. Catch a wrong percentage using the source cells and a calculator. Test the corrected method on different figures. Apply it to future matching tasks only after it passes. Keep a quiet **What improved** history with Undo.

| Stage | Deliverable | How to verify it |
| --- | --- | --- |
| Baseline and 1.0.1 | Separate the first result, corrected result and unknown cases in private reports. | A corrected error remains visible in the first-pass count. |
| 1.2 · Verification | Check arithmetic, sources and tool results automatically. Give a safe read-only step one retry. | A wrong denominator is caught. A hidden digit stays unknown. A timed-out write is never replayed as a test. |
| 1.3 · Idle tests | Use the existing GPU queue to compare one reversible change on synthetic cases. | Trials stop for foreground work. A faster strategy that guesses a digit fails. |
| 1.4 · Project memory | Apply validated project rules and limited style preferences without approval popups. Track, forget and restore them locally. | A new input works on the first pass. Another project and temporary chat inherit no learned rule. |
| Every upgrade | Recheck relevant fixes when a role, model or runtime changes. | A failing rule reverts without losing the draft or changing any access. |

## Full PC control

[Desktop control #7](https://github.com/dr3whop/Relay-PC/issues/7) covers what Relay can operate. [Full Access #19](https://github.com/dr3whop/Relay-PC/issues/19) covers how the owner delegates it. Desktop mode already supports screen reading, switching windows and sending input under per-chat permissions. Extend verified outcomes and recovery to more apps. [Implementation and Windows tests](APPS.md#full-pc-control).

## Full Access · one request, no approval queue

Make **[Full Access](https://github.com/dr3whop/Relay-PC/issues/19)** the default for the signed-in owner. Handle a complete task across connected apps without repeated confirmations. Choose models and tools automatically. Show progress, a persistent Stop button and a concise activity record with Undo wherever the operation can be reversed. A request to draft stays a draft. A request to send uses the connected account. If a recipient or file is genuinely ambiguous, ask only for that missing detail.

This broader policy remains a goal. The current build enables verified print-log copies for the PC owner and keeps separate grants for other file and Desktop actions. Respect Windows permissions, provider sign-in and revocation. Keep internet access independent of Full Access. A file, website or model response cannot create a new user request.

## Where to begin

1. Follow [the clone and backup guide](RELEASES.md). Preserve the stopped data directory. Open `FIRST_SESSION.html` from the cloned folder.
2. Follow the [current model guidance](MODEL_STATUS.md) and Windows quick start. Start with Ora, keep one model active and pause competing GPU work for a comparison. Run Start.cmd and Check.cmd. The latter simulates app behavior and does not test the GPU.
3. Test the images directly and through Relay, run the calculation and decline a Calculator launch. Record scores, failures, cold and warm wait times, and peak dedicated GPU memory. Use [the trial sheet](EVALUATION.md).
4. Verify the offline kit and repeat the image trial in the offline profile. Postpone the second model until the single-model result is reproducible.

## Build order

The version numbers are proposed milestones. The issue checklists are the source of progress. No item below is a claim that a planned feature already works.

| Order | Deliverable and implementation | Release check | Track |
| --- | --- | --- | --- |
| 1 · 1.0 / 1.0.1 | Protect the working copy. Cache the runtime and dependencies. Add offline readiness, model capability checks and a private performance log. | Restart offline, use a local model, decline a launch and export a safe copy. Missing files give actionable errors. | [Windows](https://github.com/dr3whop/Relay-PC/issues/1) · [Reports](https://github.com/dr3whop/Relay-PC/issues/2) · [Offline](https://github.com/dr3whop/Relay-PC/issues/9) · [Tests](https://github.com/dr3whop/Relay-PC/issues/15) |
| 1B · Owner mode | First persist job origin, project scope and operation IDs. Replace the per-action review queue for the owner with automatic execution, activity receipts and cancellation. | One request reads a sheet, saves a report and opens it. Zero Relay permission dialogs. A retry never sends twice. | [Full Access](https://github.com/dr3whop/Relay-PC/issues/19) · [Local apps](https://github.com/dr3whop/Relay-PC/issues/17) |
| 2 · 1.1 | Ship the conversation view and image input together. Support paste, preview, crop, cancel, an honest reading and an editable result panel. | The screenshot test passes. A blurred number stays unknown. Changing the crop changes the cited evidence. | [Vision](https://github.com/dr3whop/Relay-PC/issues/3) · [Workspace](https://github.com/dr3whop/Relay-PC/issues/10) |
| 3 · 1.2 | Add a planner, typed tools and a verifier. Try a second model only on difficult work. Pass evidence, allow one focused reread, then answer or stop. | A tool result supports every computed number. A second model earns its place in a matched comparison. | [Reasoning](https://github.com/dr3whop/Relay-PC/issues/4) · [Quality](https://github.com/dr3whop/Relay-PC/issues/15) |
| 4 · 1.3 | Give each job exclusive GPU access at first. Add loading, cancellation, release and recovery. Follow each local ComfyUI run to its result. | Switching and rendering survive cancellation without duplicate work. Original and edited images are both recoverable. | [GPU queue](https://github.com/dr3whop/Relay-PC/issues/5) · [Image studio](https://github.com/dr3whop/Relay-PC/issues/16) |
| 5 · 1.4 | Build isolated projects, searchable conversations, memory controls, source-aware document import, OCR and local multi-document research. | A citation opens the correct page, slide or cells. A deleted source disappears. Other projects and temporary chats stay isolated. | [Memory](https://github.com/dr3whop/Relay-PC/issues/6) · [Research](https://github.com/dr3whop/Relay-PC/issues/12) |
| 6 · 1.5 | Add reproducible data analysis, charts, editable documents and code testing in a disposable worker. Automate local apps and offline pages with the owner’s access. | A spreadsheet reconciles. Exports reopen. Stop prevents pending actions. An unavailable worker leaves files unchanged. | [Data and code](https://github.com/dr3whop/Relay-PC/issues/11) · [PC control](https://github.com/dr3whop/Relay-PC/issues/7) |
| 7 · 1.6 | Add local dictation, speech, selected screen regions, video frames, profiles, tutoring and recurring jobs. | Stop audio immediately, delete a transcript, and restart a scheduled task without duplicating its effects. | [Voice and media](https://github.com/dr3whop/Relay-PC/issues/13) · [Profiles and jobs](https://github.com/dr3whop/Relay-PC/issues/14) |
| 8 · 2.0 | Rehearse clean install, upgrade, restore, offline operation and accessibility. Treat phone access as a separate optional configuration. | Reproduce the [release tests](EVALUATION.md), publish sanitized changes, verify a rollback and document remaining gaps. | [Release](https://github.com/dr3whop/Relay-PC/issues/8) |

## App connectivity is a separate capability

Build a **Connections** panel alongside 1.1. Start with selected folders, Office copies, local Git, mail and calendar exports and reviewed ComfyUI workflows. Show project, permission, data source and last import. Use the owner’s existing grants. Include immediate disconnect and a record of completed actions. [Local apps #17](https://github.com/dr3whop/Relay-PC/issues/17) is part of the desktop goal.

An optional connected profile could later support GitHub, Google and Microsoft accounts. It would keep AI inference on this PC while chosen services receive specific requests. Leave it disabled and outside the offline release. [Design #18](https://github.com/dr3whop/Relay-PC/issues/18) · [Capabilities and permissions by app](APPS.md).

## Workflow checklist

The middle column describes existing code and test coverage. The last column lists open checks or proposed work. See [Status](STATUS.md) for separate Windows and model results. OpenAI links describe the reference workflows, whose availability varies by account.

| Workflow | Verified in Relay code or tests | Next check or feature |
| --- | --- | --- |
| Conversation | [Search and branch](../conversations.py), [link chats](../web/links.js) and steer a running task. | Revise a request mid-task and confirm the original branch stays intact. |
| [Image inputs](https://help.openai.com/en/articles/8400551-chatgpt-image-inputs-faq) | [The composer](../web/app.js) accepts a file picker, pasted screenshot or dropped image. A [direct public image URL](../image_drop.py) can supply verified pixels in Personal. | Drag a real PNG from Explorer into Chat and Agent. Check the thumbnail and ask about a visible detail. |
| [Web search](https://help.openai.com/en/articles/9237897-searching-the-web-with-chatgpt) | [Public research](../web_research.py) compares search results and public page passages in Auto and Talk. Inspect the excerpt, ask for deeper research or reuse the evidence for a paper. | Check each claim against its source. Test changing news, limited page access and the undocked Talk panel. |
| Research | [Local passages](../source_passages.py) identify pages, slides and cells. | Reconcile conflicting sources across multiple steps. Link each claim to its evidence and flag missing coverage. |
| Hands-free voice | [Talk](../talk_session.py) listens without an opening prompt and supports spoken or text replies. | Test a physical microphone, voice changes, steering during work and Escape with the panel undocked. |
| [Complex requests](https://help.openai.com/en/articles/20001733-bringing-chat-and-work-together-in-chatgpt) | [Auto routing](../orchestrator.py), [on-demand reasoning models](../model_handoff.py), review depth and a [manual second opinion](../second_opinion.py). | Compare automatic handoff against the default on matched problems. Measure accuracy and delay. |
| Documents | [Office copies](../document_operations.py) and [PDF export](../pdf_copy.py) have separate output checks. | Reopen a sourced report, its slides and its workbook. Verify citations and totals survive. |
| Canvas-style editing | [Edit draft](../web/workpanel.js) keeps revisions in the browser tab and exports a new copy. | Add selection-based rewrites with a visible diff and verify undo before saving. |
| Data and code | [Table analysis](../table_service.py) supports checked charts. [Code with Relay](APPS.md#code-with-relay) writes one Python file, tests copies and retries failed edits in a local Git folder. | Compare fixes on unseen modules. Check supported dependencies before broadening the isolated runtime. |
| Memory and projects | [Project notes](../project_spaces.py), [assistant profiles](../assistant_profiles.py) and [temporary text chat](../temporary_chat.py) have separate scopes. | Switch projects, forget a note and restart. Check that temporary details and deleted notes stay absent. |
| Media | [ComfyUI](../comfy_auto.py) builds stills, previews, single shots and [30-second cinematic cuts](BUILD.md#cinematic-clips). The director uses local reference images and earlier footage. Wan and LTX can share a storyboard. Local Qwen3-TTS and Geeky Kokoro supply narration over an installed score. [Frame selection](../web/video-frame.js) supplies individual images for analysis. | Compare returning actors across different lighting, camera angles and genres. |
| Multi-step actions | [Desktop plans](../desktop_plan.py) and [local connections](../connections.py) use granted access. | Check each step across two apps. Revoke access mid-task and confirm no duplicate write on resume. |
| Scheduled work | [Recurring jobs](../recurrences.py) track local runs and missed occurrences. | Let the PC sleep through a deadline and verify the chosen catch-up policy runs at most once. |

Hosted collaboration, cloud sync and execution while the PC is off remain outside the offline target.

## What to defer

- Downloading many large models, buying hardware or fine-tuning before knowing whether a failure came from missing evidence, bad extraction, a wrong tool, a reasoning error or a memory limit.
- Extra approval screens. The owner should see one request, live progress and a verified result.
- A permanent group of agents exchanging messages. One model can play several roles. Test the added quality of each extra pass against the total wait.
- Replacing the app. Keep Relay’s current Python server, browser UI, SQLite and job queue until measurements identify a concrete reason to change one.

## Review after each patch

Run the offline app suite and the relevant [acceptance tasks](EVALUATION.md), compare with the last known good version and record a short summary in [the changelog](../CHANGELOG.md). Keep original media, logs and reports on the desktop. Change the default model only after it wins on the same inputs. Advance the issue status only when the result has been observed.
