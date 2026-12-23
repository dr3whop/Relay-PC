# Build issue log

[Checkpoint](STATUS.md) · [Build plan](BUILD.md) · [Release checks](EVALUATION.md)

Use a short, reproducible symptom, what changed and a retest result. Keep machine details, source text and raw reports local. Work through the next open item in the checkpoint.

## Offline operation · December 23, 2026

| Symptom | Resolution | Retest |
| --- | --- | --- |
| Phone and model helpers could start during an offline session | Check the local mode header and refuse unverified running versions before starting helpers. | [PR 25](https://github.com/dr3whop/Relay-PC/pull/25) passed launcher tests and a clean Windows checkout. |
| Removing an input from a working kit could damage setup | Exercise a disposable copy and compare the source before and after. | Both expected missing-component diagnostics appeared. No installer started. |
| Store Python redirected a test folder away from Windows ACL tools | Use a new temporary folder under the local Windows user profile. Grant access to that disposable folder only. | Both the local control and the deliberately blocked network control were observed. |
| The container could read the app but could not inspect its ancestors | The host checks and pins the complete path. The worker checks the test root and its descendants. | The kit verified inside the restricted process. |
| CPython repeatedly retried temporary directory creation | The disposable interpreter inherits the test directory's private permissions when creating temporary folders. This leaves the installed interpreter unchanged. | Clean virtual environment creation and package installation passed. |
| The restricted worker could not enumerate Windows listeners | The controller checks the selected port and verifies the owner belongs to this test job. The child verifies its own model process before each call. | A private engine served a text answer, a covered image and a clear image on loopback. |
| The workbook exporter tried to open inaccessible parent folders | Retain the parent's pinned handles for the whole run, and pin the remaining path including the test root inside the worker. | Both isolated launches saved and verified the workbook. The original output survived restart unchanged. |
| A reload dropped the unsent question and source, and a lost response could lead to a second workbook | Keep a session-scoped browser draft and reuse the same request ID for unchanged, grant-free work. Skip files if their size or timestamp changes. | Browser restart testing preserved the source. A simulated lost response produced the same request body on resubmission. A changed file stayed detached. |
| An existing offline kit could only refresh known web files | Check explicit additional filenames and revalidate staged changes before replacing the manifest. | The updated kit passed verification. Synthetic tests reject path escapes, concurrent edits and partial updates. |
| An older job could regain automatic writing after an off/on transition | Check a separate auto-save revision while retaining authorized reads. Skip new automatic routes when retrying a generic legacy job. | Both the off/on and old workbook-prompt regression tests passed. |
| A failed document save could regenerate different text on retry | Record the accepted draft and output identity before publication. Check the grant, input hashes and file on recovery. | A forced save failure recovered across a process restart with one model call. Replaced and missing outputs stayed untouched. |
| A successful submit followed by a failed refresh left a second Send available | Clear the accepted draft before refreshing. Preserve newer edits and block resuming an older copy behind a newer message. | The simulated refresh failure sent one request, and both active and completed newer turns prevented replay. |
| The first Git route fixture lacked the refs/heads directory | Treat incomplete Git metadata as unsupported. Add a valid ordinary repository and a separate rejection assertion. | The route read the expected branch and rejected the revoked grant, wrong draft and paired device. |
| Cached previews could outlive an import permission | Check the session before and after upload and require the current import revision on read and disconnect. | Expiry during upload saved nothing. Stale reads failed after clearing the sample. |
| Agent requested an unattached file when reading a cropped row | Separate pixels from text and table tool inputs. Refuse unavailable tools and allow one tool-free reread for a mistaken image reader. | The exact failed Agent request then returned Cable guides, 200, 212. A synthetic attempted write on an image-only question made no file. |
| A source upgrade could expose newer scripts to an older running backend | Load the static assets together when the HTTP app starts. | A simulated replacement during a request retained the running client until restart. |
| At the largest setting the Quantity header split on a narrow screen | Give table headings their natural width and contain overflow within the table. | The four sample columns fit in 331 px at a 375 px viewport and in 858 px at 1280 px. |
