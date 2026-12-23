# Relay 2.0 · A local Windows assistant

**Planning update · December 23, 2026**
[Current app](../README.md) · [Model downloads and engineering notes](LOCAL_STACK.md) · [Model upgrades](MODEL_UPGRADES.md) · [Learning](LEARNING.md) · [Interface design](WORKSPACE.md) · [App connections](APPS.md) · [Test pack](EVALUATION.md) · [Live issues](https://github.com/dr3whop/Relay-PC/issues)

## From roadmap to working code

[Current status](STATUS.md) · [Build notes for each issue](BUILD.md) · [First patches](FIRST_BUILD.md) · [Resource register](RESOURCES.md) · [Samples](samples/README.md)

For every new goal, document existing files and functions, proposed interfaces and dependencies, the sequence of changes, tests, remaining questions and recovery. Follow [the same checklist](../CONTRIBUTING.md#plan-every-change) when the approach changes. Milestones describe product outcomes. Use the build guide for dependency order.

## First desktop session · December 23

**Planning now. Build on the PC later today.** Start with this list. Keep the longer feature plan below as a backlog. The current app is still version 1.0.

- [ ] Stop any earlier copy of Relay. Preserve the app and private data as described in [the backup guide](RELEASES.md). Clone the private repository to a fresh folder and open `FIRST_SESSION.html`.
- [ ] Close other GPU-heavy work. Start with the [Qwen3.5 9B pair](LOCAL_STACK.md) and one model at a time. Reuse the files if already installed.
- [ ] Run `Start.cmd` and then `Check.cmd`. Record offline test results separately from live Windows and model results.
- [ ] Test one text question in Relay and both [sample images](samples/README.md) in separate LM Studio chats. Capture accuracy, wait time and peak dedicated GPU memory under [issue #1](https://github.com/dr3whop/Relay-PC/issues/1). Keep raw reports private.
- [ ] Record the current Chat and Agent model IDs, exact files, runtime and settings in the private [patch report](PATCH_TEMPLATE.md). Choose one sample draft to reopen after future upgrades. This needs no second download.
- [ ] Use the [print-log questions](EVALUATION.md#learning-drills) to record the first answer and the checked answer separately. Try a fresh example. This is a baseline only. Automatic learning is still planned.
- [ ] Pick the first small build from the evidence. Prioritize [Full Access](https://github.com/dr3whop/Relay-PC/issues/19) and [local apps](https://github.com/dr3whop/Relay-PC/issues/17). Prove one end-to-end example with a disposable workbook, automatic save, a Stop control and no Relay approval popups.
- [ ] After each session, record the observed outcome, what changed, what is still untested and the next action in the relevant issue. Update this plan whenever the order changes. Keep version numbers provisional until checks pass.

## The target experience

Start with a question you can check. Give Relay a screenshot and a worksheet, ask it to explain the discrepancy, then click the answer to see the exact cells and the calculation. Ask for an editable report. Relay should create the copy automatically and show you the result. That single workflow drives the first milestones.

**What stays local** · The end goal is an assistant that works on one Windows 11 Pro desktop with a Ryzen 7 7800X3D, 64 GB of RAM and an RTX 5070 Ti with 16 GB of VRAM. Run models, search, voice, generation, calculations and storage there. GitHub is for source history. Make a separate offline installation kit and prohibit runtime cloud fallback. No new hardware or paid API is required to start.

**What success means** · Match the useful workflows in [ChatGPT’s capabilities overview](https://help.openai.com/en/articles/9260256-chatgpt-capabilities-overview) with measurable local equivalents. Open models can differ sharply from a hosted model on difficult problems. No plan can guarantee matching reasoning. Live web search, hosted apps, remote alerts and new facts from the internet require a connection. In this design, offer local snapshots with dates or say what is unavailable.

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

[Desktop control #7](https://github.com/dr3whop/Relay-PC/issues/7) covers what Relay can operate. [Full Access #19](https://github.com/dr3whop/Relay-PC/issues/19) covers how the owner delegates it. Both are core requirements. Start with a verified file and app launch in the first owner workflow, then extend to screen reading, window switching, mouse, keyboard and browser controls. [Implementation and Windows tests](APPS.md#full-pc-control).

## Full Access · one request, no approval queue

Make **[Full Access](https://github.com/dr3whop/Relay-PC/issues/19)** the default for the signed-in owner. Handle a complete task across connected apps without repeated confirmations. Choose models and tools automatically. Show progress, a persistent Stop button and a concise activity record with Undo wherever the operation can be reversed. A request to draft stays a draft. A request to send uses the connected account. If a recipient or file is genuinely ambiguous, ask only for that missing detail.

This is the next implementation target. The existing 1.0 release still has a review step. Record its behavior for comparison before replacing that step for the owner. Respect Windows permissions, provider sign-in and revocation. Keep internet access independent of Full Access. A file, website or model response cannot create a new user request.

## Where to begin

1. Follow [the clone and backup guide](RELEASES.md). Preserve the stopped data directory. Open `FIRST_SESSION.html` from the cloned folder.
2. Try Qwen3.5 9B with its matching vision file in LM Studio. Begin at 8,192 context tokens. Keep only one model active and pause ComfyUI. Run `Start.cmd` and `Check.cmd`. The latter simulates app behavior and does not test the GPU.
3. Ask the image question **in LM Studio** first. Ask the calculation and try declining an action **in the original 1.0 release**. Record scores, failures, cold and warm wait times, and peak dedicated GPU memory. Use [the trial sheet](EVALUATION.md).
4. Build the offline startup check and one end-to-end image answer in Relay. Postpone the second model until the single-model result is reproducible.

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

## What to build and what to reuse

| Area | Relay today | Proposed experience |
| --- | --- | --- |
| Conversation and writing | Streams escaped text, supports notes and recent history | Search, rename, pin, edit and branch, retry, stop, translation, formatted math, code, tables and a side-by-side writing editor with revision history |
| Thinking and agents | One selected model per job and a bounded Agent loop | Quick, Review and Research routes. Route by task, use tools for facts and arithmetic, show evidence and execute the requested changes and verify the result. |
| Vision, camera and screens | File previews exclude photos | Attach an image, paste a screenshot or select a frame. Point to evidence, zoom, reread one crop and preserve uncertainty. |
| Projects and custom assistants | Shared notes and local files | Per-project permissions and memory. Tutor, Analyst, Writer and Builder profiles share the same local engine. Each has allowed tools, reference folders and instructions. |
| Deep research | Bounded previews and selected file tools | Search a dated local library, reconcile conflicting passages, cite page and section, disclose coverage and answer “unknown” when evidence runs out. |
| Data, coding and deliverables | Numeric summaries, calculator, basic Office drafts | Multi-sheet tables, safe charts, tested Python, code diff and restore, editable report, slides, spreadsheet and PDF export with reopen checks |
| Voice and creative work | Approved ComfyUI submission | Push-to-talk, interruptible speech, transcript review, image generation, masked edits, comparison and local gallery. Short video generation is a later hardware experiment. |
| Tasks and integrations | Scheduled jobs, approved launches, optional phone pairing | Recurring local jobs, activity history, selected local folders and local app adapters. Imported calendar or email exports substitute for online connectors. |
| Collaboration and current facts | The app runs when the PC is awake | Local files, versioned exports and imported snapshots. Cloud sync, shared hosted workspaces, automatic live citations and execution while the PC is off are outside the offline target. |

## What to defer

- Downloading many large models, buying hardware or fine-tuning before knowing whether a failure came from missing evidence, bad extraction, a wrong tool, a reasoning error or a memory limit.
- Extra approval screens. The owner should see one request, live progress and a verified result.
- A permanent group of agents exchanging messages. One model can play several roles. Test the added quality of each extra pass against the total wait.
- Replacing the app. Keep Relay’s current Python server, browser UI, SQLite and job queue until measurements identify a concrete reason to change one.

## Review after each patch

Run the offline app suite and the relevant [acceptance tasks](EVALUATION.md), compare with the last known good version and record a short summary in [the changelog](../CHANGELOG.md). Keep original media, logs and reports on the desktop. Change the default model only after it wins on the same inputs. Advance the issue status only when the result has been observed.
