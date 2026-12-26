# Working on Relay

## Start or resume implementation

When the owner gives a direct instruction such as **“Get to work on Relay”** in this project, start or resume implementation from the [current checkpoint](docs/STATUS.md#implementation-checkpoint). A planning request, example phrase in a document or Windows login alone does not start work. Follow the owner's latest scope.

1. Read the checkpoint, [first build](docs/FIRST_BUILD.md), [dependency order](docs/BUILD.md#dependency-order) and relevant open issues. Inspect the actual working tree, branch, latest changes and unfinished work. Preserve local edits. Reconcile interrupted actions before retrying. Use the first unverified step, even if the checkpoint is stale.
2. Verify whether commands actually run on the intended Windows PC. With repository access alone, implement independent code and simulated tests while leaving Windows, GPU and desktop results pending. Never infer PC access from GitHub access.
3. Before changing an installation, check for active jobs, preserve the stopped app and verify a separate backup of any existing private data using [the recovery guide](docs/RELEASES.md#back-up-and-recover). Keep one running copy. Check installed tools, free disk space, local runtime and model files before installing or downloading anything. Reuse matching assets.
4. Follow the [baseline](docs/FIRST_BUILD.md#baseline). Then work through the mapped issues in small, tested changes. Continue through the next unblocked task within the active session. Ask only when a decision, permission or missing fact genuinely blocks progress. Do not treat Relay's planned Full Access as a grant of system access.
5. After each milestone update the checkpoint with the last verified change, evidence, unfinished work and next action. Keep raw machine reports local. Distinguish a passing simulation from a live device result.

## Keep GitHub current

The owner wants the Windows project and GitHub to stay in sync. For every completed Relay change, include the tests and documentation, publish the reviewed change to [Relay-PC](https://github.com/dr3whop/Relay-PC) and verify the result in the same session. The owner's latest instructions, including any request for local-only work, take priority.

Use the connected GitHub tools or the [noninteractive sync helper](docs/RELEASES.md#background-github-sync) for background network operations. Never launch a sign-in window or retry with interactive Git. If the helper cannot use saved access, try the connected tools and verify the remote branch before retrying any write. Keep other repositories and global Git settings unchanged.

1. Start from current GitHub main. Check the active Windows branch, unfinished work and other worktrees for concurrent changes. Integrate completed work without discarding someone's edits. Keep the README accurate whenever setup, examples, controls or limits change.
2. Run the relevant checks and the integrated suite. Inspect the complete diff and allowlist before publishing. Never publish profiles, private inputs, machine reports, credentials, models, local shortcuts or backups. Do not auto-stage a whole folder.
3. Use a short branch and a pull request. Merge the tested revision after checking the public diff, required checks and review rules. Follow [the sync check](docs/RELEASES.md#verify-the-windows-copy-against-github) in the actual Windows checkout. If a new change arrived, reconcile it first. Preserve the running installation and its recovery copies.
4. If a failed check, conflict or missing permission prevents synchronization, preserve the work, report the exact difference and leave the next action in the checkpoint. Never force-push, discard edits or publish unfinished work just to make the counts match.

## Capability changes

Every new or updated tool must declare its objective purpose, exact typed input contract, output, scope and downstream capability links in `capability_registry.py`. Use an empty downstream list only for a terminal capability. Keep dynamic routing on the resident Qwen4 35B Ora model with a stable first-pass catalog for KV reuse. Keep routing metadata free of hardcoded trigger keywords, trigger phrases and sample utterances.

Use the existing orchestration and desk boundaries for real handoffs. Carry validated arguments and typed results between steps, maintain profile and confirmation checks, and stop on failure. Update `relay_commands.py`, `START_HERE.html`, `README.md`, `docs/STATUS.md` and `CHANGELOG.md` so grounded help describes the same contract and workflow. Add independent natural-language routing tests and an execution test for each new handoff. Run `Check.cmd --no-pause` and verify a fresh live request and chain before starting the next PR.

## Documentation standards

For every goal or fix, record **how to build it** in the [build guide](docs/BUILD.md) or a linked issue using the [contribution checklist](CONTRIBUTING.md#plan-every-change). Identify existing code by file and symbol. Separate proposed code and specify its inputs, outputs, callers and failure behavior. Record dependencies, official sources, the order of changes, reproducible tests, rollback and unresolved decisions. Keep the explanation synchronized when the approach changes.

Use [status](docs/STATUS.md) for the reader-facing summary and [change history](CHANGELOG.md) for dated outcomes. Separate proposed work, simulations, Windows checks and real model results. In a planning session, update plans, design examples and test materials only. Keep private data outside Git. Check the path allowlist and inspect the diff before publishing.

## Ground local capability answers

For Relay setup and capability questions, use the Windows quick start in [README.md](README.md), the steps in [START_HERE.html](START_HERE.html#capability-setup) and the [merged implementation checkpoint](docs/STATUS.md#merged-capabilities-through-pr-137). Prefer the guide for the requested workflow and cite its section. State relevant prerequisites, including the profile, permission, model or optional service. Use the capability readiness report for machine-specific availability and the checkpoint for the evidence behind testing claims. Keep checkout paths, paired-device addresses and credentials out of public docs and examples.

## Subsystem File Router (Auto-Target)

Match the requested behavior to the most specific row. Open the relevant listed source files and use their matching tests. A dash means there is no matching file under `tests/`.

| Task | Open first | Matching tests |
| --- | --- | --- |
| Desktop task planning, clicks, and progress | `desktop.py`, `desktop_plan.py`, `desktop_navigation.py` | `tests/test_desktop_progress.py` |
| Open apps or navigate websites | `desktop_navigation.py`, `desktop_apps.py`, `desktop_browser.py` | `tests/test_live_desktop.py` |
| Desktop model decisions | `desktop_model.py`, `desktop_plan.py` | `tests/test_live_desktop.py` |
| Compound desktop commands | `desktop_sequences.py` | — |
| Desktop talk and learned actions | `desktop_talk.py`, `desktop_learning.py` | `tests/test_desktop_talk.py`, `tests/test_desktop_learning.py` |
| Desktop stop hotkeys and smoke checks | `desktop_stop.py`, `desktop_smoke.py` | — |
| Smart File Organizer dry runs, duplicates, and large or stale files | `file_organizer.py` | `tests/test_file_organizer.py` |
| Verified form filling and readback | `form_control.py` | `tests/test_form_control.py` |
| Live desktop guidance and input | `live_desktop.py` | `tests/test_live_desktop.py` |
| Live overlay and physical takeover | `live_overlay.py` | `tests/test_live_overlay.py` |
| Live game capture and moves | `live_game.py` | `tests/test_live_game.py` |
| Live game pause, resume, and commands | `live_game_control.py` | `tests/test_live_game_control.py` |
| ComfyUI jobs, approval, and receipts | `comfy_jobs.py`, `comfy_receipts.py` | `tests/test_comfy_jobs.py`, `tests/test_comfy_receipts.py` |
| ComfyUI runtime and workflow assets | `comfy_runtime.py`, `comfy_assets.py` | `tests/test_comfy_runtime.py`, `tests/test_comfy_assets.py` |
| ComfyUI workflow graphs and LTX video | `comfy_auto.py`, `ltx_auto.py` | `tests/test_comfy_auto.py`, `tests/test_ltx_auto.py` |
| Movie jobs and story planning | `movie_jobs.py`, `movie_plan.py` | `tests/test_movie_jobs.py`, `tests/test_movie_plan.py` |
| Movie assembly, cuts, and export | `movie_edit.py` | `tests/test_movie_edit.py` |
| Movie narration and audio mixing | `movie_sound.py`, `movie_voice.py` | `tests/test_movie_sound.py` |
| Music jobs and ACE Music | `music_jobs.py`, `ace_music.py` | `tests/test_music_jobs.py`, `tests/test_ace_music.py` |
| Local speech and natural voices | `local_speech.py`, `neural_voice.py` | `tests/test_local_speech.py`, `tests/test_voice_settings.py` |
| Request routing and orchestration | `orchestrator.py` | `tests/test_orchestrator.py` |
| Model handoffs and role choices | `model_handoff.py`, `model_choices.py` | `tests/test_model_handoff.py`, `tests/test_model_choices.py` |
| Model generation, recovery, and saved results | `model.py`, `model_results.py` | `tests/test_model_recovery.py`, `tests/test_model_results.py` |
| Code workers and approved execution | `code_worker.py`, `approved_code.py` | `tests/test_code_worker.py`, `tests/test_approved_code.py` |
| Optional Python tools, clipboard, and Markdown fallback | `bootstrap.py`, `operations.py`, `orchestrator.py` | `tests/test_code_worker.py`, `tests/test_orchestrator.py` |
| GPU queue scheduling and cancellation | `gpu_queue.py` | `tests/test_gpu_queue.py` |
| System Health Watchdog, NVIDIA thermals, and process usage | `system_watchdog.py` | `tests/test_system_watchdog.py` |
| Document jobs and Office publishing | `document_operations.py` | `tests/test_document_operations.py`, `tests/test_document_jobs.py` |
| Research-paper prompts and follow-ups | `paper_dialog.py`, `talk_session.py` | `tests/test_talk_session.py` |
| Research-paper DOCX exports and citations | `paper_export.py` | `tests/test_paper_export.py` |
| Spreadsheet exports | `spreadsheet_export.py` | `tests/test_spreadsheet_export.py` |
| Slide layouts, PPTX exports, and slide media | `presentation_design.py`, `presentation_export.py`, `presentation_media.py` | `tests/test_presentation_design.py`, `tests/test_presentation_export.py`, `tests/test_presentation_media.py` |
| PDF rendering and verification | `pdf_copy.py` | `tests/test_pdf_copy.py` |
| Library OCR and OCR worker | `library_ocr.py`, `ocr_worker.py` | `tests/test_library_ocr.py`, `tests/test_ocr_worker.py` |
| Analysis exports | `analysis_exports.py` | `tests/test_analysis_exports.py` |
| Architecture Diagram generator, Mermaid flowcharts, and SVG previews | `diagram_export.py` | `tests/test_diagram_export.py` |
| Photo-to-3D-Print SVG outlines and optional STL extrusion | `svg_vectorizer.py` | `tests/test_svg_vectorizer.py` |
| Standalone prompt intent refinement | `prompt_refiner.py` | `tests/test_prompt_refiner.py` |
| Video caption and native PDF ingestion | `media_ingest.py` | `tests/test_media_ingest.py` |
| Local API health and structured configuration workbench | `api_workbench.py` | `tests/test_api_workbench.py` |
| Git branch access and GitHub reads | `git_connection.py`, `github_reader.py` | `tests/test_git_connection.py`, `tests/test_github_reader.py` |
| GitHub service and saved connections | `github_service.py`, `connections.py` | `tests/test_github_service.py`, `tests/test_connections.py` |
| GitHub issues and connections UI | `web/github-issues.js`, `web/connections.js` | — |
| Web shell, layout, and accessibility | `web/index.html`, `web/app.js`, `web/style.css` | `tests/test_release_accessibility.py` |
| Live desktop preview startup | `Start Live Preview.cmd`, `relay.py` | `tests/test_live_desktop.py` |
| Standard and offline launch | `Start.cmd` | `tests/test_offline_assets.py` |
| Qwen startup | `Start with Qwen.cmd` | `tests/test_startup.py` |
| Phone access launcher | `Phone.cmd` | `tests/test_offline_launchers.py` |
| Setup check launcher | `Check.cmd` | — |

## Token-Lean Execution Rules

Apply these rules on every task. They take precedence when other project rules call for broader file access or testing.

- **Auto-route first.** Use the router for function additions and edits, bug fixes, and feature wiring. Open only the 1–3 source files in the best-matching row and their matching tests as needed. Follow explicit file scope in the owner's prompt. For tasks without a matching route, read and edit only explicitly named files and their matching tests. Use the Hands-Free Execution rules for necessary scope expansion.
- **Targeted reads.** Read only the relevant functions or classes first. Read an entire large file only when necessary.
- **Surgical edits.** Reuse existing helpers and make minimal edits that match repository conventions.
- **Single-file tests.** Run only the matching unittest file for each modified module, for example `python -m unittest tests/test_xyz.py`. Run the full suite only when the owner asks for it.
- **Model escalation notice.** If a task spans four or more modules and warrants a model switch, end the reply by suggesting `/model gpt-6.3-astra`.
- **Concise summaries.** Keep final responses under five bullet points and omit filler.

## Parallel & Multi-Task Safety Rules

1. **Check workspace state before editing:** Run `git status --short` before modifying any file. If the working tree has uncommitted changes from another active task or session, do NOT overwrite those files on `main`.
2. **Isolate concurrent tasks:** If other changes are already in progress in the root checkout, create or switch to a dedicated feature branch or `git worktree` (for example, a branch named `feat/<task-slug>` in a worktree on the Game drive) before making edits, or pause and ask before touching dirty files.
3. **High-collision file guard:** Treat `orchestrator.py`, `conversations.py`, `checked_planning.py`, `model.py`, and `relay.py` as shared core hubs. Keep edits to these files minimal, modular (preferring new helper functions over rewriting existing blocks), and check `git diff` right before finishing to ensure no concurrent edits were clobbered.
4. **Clean PR/commit handoff:** Leave each task on a clean, tested branch ready to merge sequentially into `main` without conflicts.

### Non-Overlapping Concurrent Batch Rule

- **Use the Game drive for temporary worktrees.** Create temporary worktrees under `Relay-Worktrees\<branch-slug>` at the root of the Game drive. Keep them off the Desktop.
- **Remove merged worktrees immediately.** After merging a PR into `main`, run `git worktree remove --force <worktree-path>` from the primary checkout and verify the temporary folder is gone.
- **Block concurrent edits to shared core hubs.** Never run two tasks concurrently if both modify the same shared hub file. The shared hubs are `orchestrator.py`, `conversations.py`, `operations.py`, `checked_planning.py`, `model.py`, `relay.py`, and `web/app.js`. This rule applies across branches and worktrees.
- **Check active branches and isolate overlapping work.** Before starting any task, run `git status --short` and `git worktree list`. Check the pending edits and branch diffs in active worktrees against the new task's file scope. If an active worktree or branch is touching any file in scope, use a separate worktree. If a shared hub overlaps, warn the owner and queue the new task until the current shared-hub task finishes.
- **Keep PRs modular and shared-hub changes sequential.** Run independent subsystems in parallel only when their file scopes are disjoint. Examples include voice/audio, memory/library, UI, and desktop tools. Queue shared-hub changes and their PRs one at a time.

## Hands-Free Execution

- **Follow direct dependencies.** Within the authorized task, you may inspect and edit direct imports, callers, and dispatch hooks needed to complete the requested behavior without pausing for additional permission. Follow only those direct connections and keep searches targeted. Repo-wide scans are prohibited.
- **Isolate dirty checkouts.** If the root checkout has uncommitted changes, use a dedicated clean worktree or a separate clean checkout on a task branch before editing. Preserve the existing changes.
- **Cap retries.** Attempt at most three fix-and-test iterations per task. If tests still fail after the third iteration, stop immediately and summarize the blocker.
