# The first working changes

[Build guide](BUILD.md) · [Resource register](RESOURCES.md) · [Example files](samples/README.md) · [Test pack](EVALUATION.md)

This is the original engineering plan. Compare it with the [implemented Windows changes](WINDOWS_BUILD.md) and [current checkpoint](STATUS.md#implementation-checkpoint). Keep the current copy runnable. Start each change on a short branch and bring its tests along with it.

## Baseline

1. Follow [setup and backup](RELEASES.md). Open [the checklist](../FIRST_SESSION.html) locally. Use a normal Windows account. Record the commit, Windows build, Python, driver, LM Studio runtime, model files and settings privately. Leave unrelated GPU work paused for the first reading.
2. Start one local model, context 8,192, then `Start.cmd` and `Check.cmd`. Review the report in `local-reports`. The initial target is 11 simulated passes. In Relay choose the saved model explicitly. Ask for the cost of seven parts at $13 each or four for $47. One pack and three singles should cost $86. Decline the Calculator launch in 1.0.
3. Use the [four sample files](samples/README.md) separately. Record the first answer before giving hints. Run image trials directly in LM Studio. Never count a successful manual trial as an integrated Relay feature.
4. Repeat representative trials once unloaded and three times warm. Measure time to first visible answer and completion, the median warm result, highest observed dedicated GPU memory and any shared-memory use. Mark missing readings unknown. Repeat failures with fresh context.
5. Decide what to tackle next. If startup fails, resolve installation before changing the model. If the suite fails, isolate the test and preserve the failure. If direct vision fails, check the matched files and runtime first. If vision succeeds and Relay cannot attach the image, build the attachment path. If correctly read inputs lead to bad arithmetic, test a deterministic calculation.

From PowerShell in the cloned project, after first launch, these commands use the actual app environment. Keep the console output private.

```powershell
.\.venv\Scripts\python.exe -V
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -E -s -B -m unittest discover -v
.\.venv\Scripts\python.exe -E -s -B tools\patch_report.py
```

| Symptom | Check and recovery |
| --- | --- |
| No unlock page | Check the launcher error, Python version and whether the original instance already uses port 8765. Run one copy. Avoid deleting the private data folder. |
| Model list empty or authentication error | Confirm local LM Studio port 1234, loaded model and token requirements. Refresh Settings. Never include the token in a report. |
| Wrong model chosen | Confirm the exact local Ora model and server in the [Windows quick start](../README.md#first-run-on-windows). Use [model status](MODEL_STATUS.md) to distinguish current setup from historical configurations. |
| Slow load or memory failure | Release unrelated GPU work, reduce context or image size one setting at a time, retry and record the change. Retain the old configuration. |
| A check fails on Windows only | Compare package versions and failing test names to the baseline. Reproduce in an isolated folder. Defer model changes until the cause is understood. |

## Patch 1 · Test reporting

**Files** · [reporter](../tools/patch_report.py), [original suite](../test_relay.py), [report template](PATCH_TEMPLATE.md), proposed `tests/__init__.py`, `tests/test_reporting.py` and `tools/required_tests.json`.

- Keep the current temporary data directories and simulated services. Replace the single-module loader in `main` with `unittest.TestLoader.discover` from the repo root. Capture the full test IDs before the suite consumes them. Seed the required list from the 11 original tests and add new required IDs intentionally. Handle import errors, duplicate IDs, skipped requirements, unexpected successes and zero discovery. Do not rely on a minimum count alone.
- Extract `summarize(required_ids, discovered_ids, outcomes)` and `render_report(summary, environment, template)`. Never copy exception bodies, paths or inputs into a shareable summary. Load the template relative to the project root. Compile mandatory report headings into a test. Keep local filenames unique.
- **Proof** · Simulate an absent required test replaced by a passing test, a missing dependency, a skipped case and an unwritable folder. All must yield a visible failure or incomplete result. A genuine pass returns zero. New learning and rollback fields appear in the Markdown. Keep `Check.cmd` forwarding the return code.
- **Rollback** · Revert the runner and manifest together. Retain all private reports. The manual discovery command above remains a cross-check.

## Patch 2 · Offline readiness

**Files** · [launcher](../Start.cmd), [bootstrap](../bootstrap.py), proposed `tools/offline_assets.py`, `tests/test_offline_assets.py`. Use the [bundle recipe](RESOURCES.md#offline-bundle) to produce reviewed local inputs.

Select the matching interpreter before creating the virtual environment. Implement `check_bundle(root, platform_tag, required_roles)` returning known asset IDs, version mismatches and missing or invalid files. Distinguish first online setup from offline launch before any install can run. A changed marker currently triggers a PyPI install. In offline mode use the locked installer exclusively. Derive readiness from the lock, interpreter, platform and installed state. Confirm model runtime, model IDs and companion assets by role.

**Proof** · Test a fresh environment with blocked network, then remove one fixture wheel and one projector separately. Missing components produce a local explanation and no online fallback. Capture outbound attempts separately. **Rollback** · Return to the prior tested installation in its own folder, keeping setup data separated. Never change the real profile to simulate a missing dependency.

## Owner workflow

**Patches 3–5** · One complete task before broad automation. “Read the sample print log, add the difference for each part, save a new workbook and open it.” Version 1.0 currently returns a single proposal at the first write. Simply bypassing that screen would lose both authority and continuation.

### 3. Bind each job to a user and project

- In [relay.py](../relay.py) introduce versioned migrations around `Relay.__init__`. Test on a copy. Add an owner project, artifact IDs and versioned grants. Put existing local records into a private legacy project. Preserve existing queued and review jobs in their old review mode. Unknown origins never inherit automatic access.
- Pass server-derived session scope into `dispatch → submit → process_one`. Scope `home`, `thread_data`, `notes`, retry, actions and `Desk.listing`. Enforce the same check inside the separate upload and download branches of `make_app.respond`. A client-supplied owner flag carries no authority.
- Support real project data only after tests for owner, second project, paired phone, expired session and revoked connection pass. Migrate twice and compare row counts. A failed migration rolls back its transaction. Rehearse a stopped backup restore before using live data.

### 4. Build one exact spreadsheet operation

Proposed `workbook.py` uses [desk.py](../desk.py) readers, Decimal and openpyxl. The first version accepts the sample's literal numeric columns only. Check input bounds, headers and cell types. Reject a missing value, clipped rows, stale source revision or ambiguous formula cache. Keep the original file unchanged.

| New function | Inputs and output |
| --- | --- |
| `inspect_log(source)` | Scoped artifact ID and expected version → normalized rows with original cell locations |
| `compute_differences(rows)` | Planned and used grams → per-row difference and total checked independently |
| `write_copy(rows, operation_id)` | Verified rows → one separately named XLSX with numeric cells in a staging area |
| `verify_copy(artifact_id, expected)` | Reopen the copy, compare all input rows and new totals, publish a verified artifact ID only on success |
| `open_verified_output(artifact_id)` | Resolve that exact local output using the project and operation record, request the Windows file association and report only what Windows confirms |

**Proof** · Name the new column `Extra_g`. D2 through D4 must be 12, 66 and 12. D5 must be 90. A locked target, an unexpected revision and an absent spreadsheet viewer should leave the source unchanged. If opening fails, preserve the verified copy and offer its location. Ordinary `open_app` currently accepts only Calculator, Notepad and Files folder.

### 5. Execute once and resume safely

Proposed `operations.py` carries a stable request ID and unique step ID, owner, project, scope, connection revision, input and output IDs, expected source version, state and receipt. Use an atomic database claim for each step. Store no provider tokens. A retried request keeps its original operation identity. A second intentional request gets a new one.

1. In [model.py](../model.py), keep the tool schema narrow. Translate this supported owner request into validated read, calculate, write, verify and open steps. Expose the result of each step to the worker. Refuse unsupported action types. Only the owner request specifies what to do.
2. In `Relay.process_one`, recheck scope, revocation, source revision and cancellation before every effect. Record intent before dispatch. Write to a temporary file, reopen and verify it, then publish to an exclusively reserved destination. Link the final file to its receipt before opening it. Check what an interrupted write actually left behind.
3. On timeout, reconcile by operation ID and destination. Reuse a verified receipt. Where a launch or send cannot be reconciled, mark the outcome unknown and stop. Never blindly repeat a write. After a restart, recover unresolved steps before accepting a retry.
4. In [web/app.js](../web/app.js), show current activity, Stop, completed effects and recovery options. Keep the existing review UI for legacy jobs. An owner job executes the requested supported sequence without a Relay approval prompt. Windows and provider requirements still apply.

**Proof** · Proposed `tests/test_owner_workflow.py` runs success, cancellation before write, cancellation after save, double submission, restart after publish before receipt, an unresolved launch, phone origin, stale input and revoked access. Assert one verified copy at most, zero unauthorized operations and no second launch. Use fake launchers first. On Windows verify that the exact new output opens. **Rollback** · Stop the worker, reconcile pending effects, disable automatic routing and restore the compatible revision. Preserve later work before any data restore.

## After these patches

Use the [build guide](BUILD.md) for subsequent issues. The next image path must work with the same files in [the sample pack](samples/README.md). Extend the role map, image validation and UI together. Keep writes in the existing application authority layer even when the model host supports its own integrations.
