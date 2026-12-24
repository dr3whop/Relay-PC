# First Windows build

[Checkpoint](STATUS.md#implementation-checkpoint) · [Original plan](FIRST_BUILD.md) · [Recovery](RELEASES.md#back-up-and-recover) · [Live checks](MEASURE.md) · [Offline setup](OFFLINE.md)

## Try the owner workflow

1. Before upgrading, stop work and back up the app folder and the entire stopped `%LOCALAPPDATA%\RelayPC` directory. Keep the old runtime, model files and their matching vision projectors.
2. Run `Start.cmd`. In Settings choose a Chat model. **Same as chat** lets Agent use that model. **Vision → Automatic** prefers the current model when it can read images. Save the selection.
3. In a new Chat, Agent or Excel conversation on the PC, attach only [print-log.xlsx](samples/print-log.xlsx) or [print-log.csv](samples/print-log.csv). Choose **Calculate print log differences**. Check the prompt and send it. Remove the request to open the copy if you only want the file.
4. Find the result in Relay Files. The three values in `Extra_g` should be 12, 66 and 12, with a total of 90. The original should stay unchanged. If you requested an open, Windows uses the default spreadsheet application. An accepted launch alone cannot confirm what is visible in that application.
5. In a separate request with the same attachment ask “What share of the total extra grams came from the parts tray?” Check 66 g divided by 90 g. Then ask “By what percentage did the tray exceed its own plan?” with the attachment. Check 66 g divided by 240 g.

**Settings → Verified workbook copies** controls this narrow automatic operation on the signed-in PC. It starts enabled. Turning it off invalidates existing grants for this operation. Desktop control, other file actions and paired access still have their own controls. A linked chat, file or model response cannot request this automatic save.

## Implementation and failure handling

| Order | Entry points | Behavior |
| --- | --- | --- |
| 1. Check the build | [Check.cmd](../Check.cmd), [patch_report.py](../tools/patch_report.py), [required_tests.json](../tools/required_tests.json) | Discover Python and Node cases and account for IDs, skips, duplicate results and dependencies. A missing suite or incomplete report fails the check. Review new IDs before adding them. |
| 2. Select the runtime | [bootstrap.startup_preset and preload_ora](../bootstrap.py), [Start with Qwen.cmd](../Start%20with%20Qwen.cmd) | The shortcut checks the running profile and starts the local LM Studio server. New loads use one slot. The exact Chat IDs `qwen4-35b-a3b-ora` and `qwen3.5-9b` select 8,192 tokens and maximum GPU offload. The exact ID `qwen4-35b-a3b-uncensored-heretic-v3` or no saved choice selects 32,768 tokens and `--gpu 0.28`. Any other saved value or an unreadable preference skips preload. Load custom models in LM Studio. The [offline launcher](OFFLINE.md) verifies the kit before setup. |
| 3. Prepare user data | [Relay.__init__](../relay.py), [projects.migrate](../projects.py) | Schema version 1 adds a PC-only legacy workspace, artifact ownership, operation receipts and a revocable workbook grant. The migration runs in a transaction. Unknown future schema versions stop startup. Old queued work gains no automatic write authority. |
| 4. Check the requester | [Relay.dispatch, submit, process_one and make_app](../relay.py), [ProjectDesk](../projects.py) | The server derives workspace scope from the authenticated connection. A paired browser sees its own jobs and uploads. Re-pairing starts a new workspace. File checks run again at read time. The PC can still access its earlier local records. A PC greeting is optional under Settings. |
| 5. Calculate | [workbook.py](../workbook.py), [run_job](../model.py) | Accept up to 10,000 data rows in a CSV or a single visible XLSX sheet named `Report`. Require `Part, Planned_g, Used_g` in order, literal nonnegative gram values and no blanks or formulas. Cross-check row differences against column totals. A separate read-only path handles recognized share and over-plan questions in Chat and Agent. It cites the cells, handles zero denominators and asks about ambiguous rows. Other questions use normal model handling. |
| 6. Save and reopen | [operations.execute](../operations.py), [web/app.js](../web/app.js) | Match the complete user request and recheck the source revision, grant and session. Stage, reopen, verify each row, publish without replacement and check the saved bytes. Retain the request ID for an unacknowledged send. A retry uses the same receipt. If the launch result is uncertain, check the saved copy in Files before opening it manually. Stop cannot undo a completed save. |
| 7. Compare and restore | [evaluate.py](../tools/evaluate.py), [model_results.py](../model_results.py), [model_choices.py](../model_choices.py) | Read aggregate results from eligible local reports for recognized models. Settings shows the sample score, warm medians and observed peak device memory. Save one previous choice per role. Restore validates availability before changing that role and keeps queued job selections. Offline choices have separate keys. |

**When Ora is selected**, the shortcut checks [installed models](https://lmstudio.ai/docs/cli/local-models/ls) and [loaded instances](https://lmstudio.ai/docs/cli/local-models/ps). It reuses a single local Ora or 9B under its original ID. With no models loaded, it tries Ora first. If Ora is missing or its load fails, the shortcut tries the installed 9B once, provided LM Studio still reports no loaded models. Ora stays selected. To return to Ora, wait for active work to finish, unload 9B in LM Studio and run the shortcut again.

The Ora shortcut stops if another model is loaded, the inventory is unclear or a load times out. Check LM Studio before retrying. Use `Start.cmd` to open Relay without preloading a model. [Fallback rules and tests](BUILD.md#ora-startup-and-fallback)

**Reasoning → Automatic** can borrow a larger model for a complex Personal request. A larger file for another Qwen4 35B variant alone does not trigger a switch. Choose a specific Reasoning model to request that variant. If no suitable model is available, Relay continues with the queued model. [Selection rules and tests](BUILD.md#planning-requests-across-turns)

Qwen3.5 Quick mode limits reasoning where supported. Worksheet previews include their real cell coordinates. Image instructions flag unreadable characters. A generated answer can still be wrong. Compare the cited data to the original.

## Reproduce and recover

- Use the [Windows requirements](RESOURCES.md) and existing [Python dependencies](../requirements.txt). Run `.\Check.cmd --no-pause` with Node.js available. For specific failures use `.\.venv\Scripts\python.exe -E -s -B -m unittest discover -v` and `node --test`. The suites use synthetic files and simulated model services.
- With no other work active, run the [live comparisons](MEASURE.md). For the desktop test use a disposable practice window. For workbook recovery, use only the supplied sample. Cancel before save, then send a fresh request and restart with no jobs active. The [operation tests](../tests/test_operations.py) simulate interrupted publication and uncertain launches. [Owner tests](../tests/test_owner_workflow.py) check retries, access changes and source changes.
- Check offline assets with `.\Start.cmd --check-offline`. Restore mismatched files locally. Keep the kit, lock, reports and private working data outside Git. For the source of model files and runtime prerequisites see [resources](RESOURCES.md) and [model selection](MODEL_UPGRADES.md).
- To reverse a model change, use **Settings → Restore** for that role. This selects the previous model for future requests. It does not unload another model or change a running request. For a full downgrade, stop Relay, preserve a separate snapshot of new work, and restore the matched previous app and private profile from backup. An old app must never open the migrated shared profile because it cannot enforce project isolation.

Remaining work includes a disconnected system-level audit, selectable owner projects, continuity for unsent drafts across upgrades, deeper spreadsheet editing and verified operations across more apps. See the [roadmap](PLAN.md).
