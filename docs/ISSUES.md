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
