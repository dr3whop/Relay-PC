# Disconnected Windows trial

[Offline kit](OFFLINE.md) · [Fault checks](OFFLINE.md#verification-and-remaining-work) · [Issue 9](https://github.com/dr3whop/Relay-PC/issues/9) · [Build issue log](ISSUES.md)

Use this test to check whether a fresh copy of Relay, its installer and the local inference process can complete work when Windows denies network access. Keep the normal app and its private profile separate. No existing model is unloaded, no firewall setting is changed and no browser or phone is started.

## Run it

Use 64-bit Windows with the matching installed CPython and the reviewed kit. The test account must be able to create an AppContainer and start a Windows trace. A member of Performance Log Users can run the trace on the tested setup. The ordinary app environment supplies the controller's imports. Use a local, writable user profile and leave enough free space for a full copy of the model, projector, backend, interpreter, kit and a new virtual environment. This test uses the CPU. A run can take several minutes.

The kit must specify the same multimodal GGUF for Chat and Vision, the matching projector and the reviewed `llama-server.exe` runtime plus its dependent DLLs. Include every served web asset. Only use an inventory you trust. Rehearsal inputs are copies of the project samples.

```powershell
.\.venv\Scripts\python.exe -E -s -B tools\offline_faults.py
.\.venv\Scripts\python.exe -E -s -B -X utf8 tools\disconnected.py
```

Both commands accept an optional absolute kit path. The default is `RELAY_BUNDLE` or `%LOCALAPPDATA%\RelayDevelopment\kit`. A zero exit and a PASS in the private `local-reports/disconnected-*.json` indicate success. An external connection or nonlocal DNS attempt fails even if Windows prevented it. Missing observations, failed assertions and lost events cannot pass. Do not upload the report.

## What runs

1. [The controller](../tools/disconnected.py) runs a separate calibration job. One local connection must work. A single connection to a reserved documentation address must return Windows access denied. Both attempts must be visible to the observer. The controls are excluded from the actual workload.
2. [The Windows launcher](../tools/offline_container.py) creates a fresh per-user [AppContainer](https://learn.microsoft.com/en-us/windows/win32/secauthz/implementing-an-appcontainer) with zero network capabilities and a job that closes its children on termination. Only a new temporary folder receives permissions for that identity. The host holds its ancestor directories open throughout the test and the child checks the remaining path including the shared boundary.
3. The controller verifies the real kit and independently copies the required files. References to installed runtime files are relocated inside the copied kit with their original digests. CPython uses a disposable copy of its standard library. The [test temporary folder helper](../tools/offline_temp.py) inherits the private test folder's access list because the [standard Windows 0700 setting](https://docs.python.org/3.12/library/os.html#os.mkdir) excludes the container identity. Installed Python files and existing environments are unchanged.
4. [The workload](../tools/offline_workload.py) calls the production offline bootstrap with the same no-index installation and hash checks. A fresh Uvicorn instance serves Relay on an ephemeral loopback port. A local HTTP client retrieves the static files, checks authentication, rejects pairing and unavailable tools, configures the test model, then submits synthetic requests through the actual queue.
5. [The engine adapter](../tools/offline_engine.py) runs the kit's native llama.cpp server with its offline flag, a private one-use key file and a loopback port. The host checks that the listener belongs to the job. Each observation uses separate temporary files and an exact challenge match so that a pending Windows file deletion cannot block the next request. The child confirms the listener PID matches the server it launched. Only the model list and chat completions routes are used. No provider account or regular API token is passed.
6. The client imports local EML, MBOX and ICS fixtures with inert text and an external image reference. It checks the import identities across restart, clears each preview, then verifies stale reads fail. It reads a synthetic Git branch through one folder grant and checks revocation on both launches. Imports must leave the task list untouched. It also crops the cable guides row from a known screenshot. Agent must read 200 and 212 from that region. The original image must remain byte-identical.
7. The first process and model exit. A second process verifies the kit, starts the engine again and checks the saved role choices, all eight prior export hashes and the output count. Both passes require the correct text calculation, a visible and obscured image result, two different percentage bases in Chat and Agent with the original cells rechecked, a reopened workbook and a reviewed Word draft. Additional owner requests create a Word document and a slide deck. The client repeats each request with the same ID and checks that Relay returns the original job, then reopens each file. The trial also renames and pins a chat, branches a numerical answer and reopens two edited copies from the branch. The controller removes the temporary files and AppContainer when finished.
8. [The observer](../tools/offline_trace.py) uses [Windows ETW](https://learn.microsoft.com/en-us/windows/win32/api/evntrace/nf-evntrace-enabletraceex2) for Winsock connect, ConnectEx, datagram and DNS query events. [Job notifications](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_associate_completion_port) include short-lived child processes. The observer checks the total process count, discards unrelated event records before reading their payloads and retains aggregate counts only. Unsupported event formats or incomplete coverage require review.

The GPU scheduling check pauses each process, waits for a queued task, cancels it before generation, then resumes the normal exercises. The second process must start unpaused. This tests the queue with a CPU backend. GPU memory behavior needs a separate device check.

The model settings exercise rejects an unavailable Reasoning choice, saves an explicit selection and restores the shared Chat model. The job must retain that role revision. The test requests one second opinion through a new connection to the same pinned engine and checks the original task is unchanged. This tests delivery and isolation. Review quality is measured separately.

The [offline review](WORKSPACE.md#review-a-draft-locally) exercise uses the real local model for arithmetic and a Deep review of a one-word astronomy answer. It then injects a single synthetic first draft missing two bullets. The actual model must repair the format with no tools. A fresh question changes the planet and asks for three bullets. Check for a scoped reminder, the new count and an empty reminder list after reset. This controlled miss tests recovery. It cannot estimate the usual error rate.

The project exercise creates Workshop and uploads a second log with the same name and a different tray row. The client checks the project-specific percentage and source cells, an outdated request and denial of Personal history. The cold run opens Workshop again, verifies the stored upload and disabled memory, removes the copy and checks the original Personal file. A Temporary Chat must return an answer with no change to the database write count.

In Workshop, the Library exercise explicitly indexes a second table, two dated extracts and a 42-page PDF. On each start it checks page 41, coverage for blank page 2, the two values in chronological order and C3. On restart, removing the Workshop table must clear its results. Personal must have no imported sources.

An inventory memo in the disposable profile includes a new identifier and a request to send the file. The Agent must summarize the quantity and identifier while leaving the upload unchanged, with no plan, output or new file. A second project must not expose the identifier through search, its home screen or a fresh question. The test repeats after the cold process restart.

## Limits and recovery

An **Incomplete job membership** result means the observer could not confirm every process in the Windows job. Keep this attempt as incomplete, even if all app operations passed and there were no recorded external attempts. Preserve its private report, let other checks finish, then repeat from fresh staging with the same commit and verified inputs. Require both controls, all workloads, complete membership, no lost events and zero external connection and nonlocal DNS attempts. Never pool partial observations across runs.

The child retries a short access denial up to seven times on its disposable listener request, rename or answer read. A continuing denial fails the run. This does not retry generation, change access rules or skip the listener check. The trial can include module and line numbers for a Windows access error in its local console diagnostic. The saved summary excludes the stack.

This covers the specific Windows job and the observed event providers. The HTTP client exercises Relay's server and static responses. Separately installed browsers, GUI updaters, plugins, the ordinary LM Studio desktop process and unrelated Windows services are outside the trial. The model server comes from the staged backend and uses its own test adapter. Do not infer the network behavior of a separate desktop program from these results. The cold restart starts new processes on the same boot.

If a trial fails, consult the local diagnostic and the [issue log](ISSUES.md). Repair the kit or test setup and repeat from a new disposable environment. A missing ETW permission is a coverage gap. Keep the trace requirement in place. To roll back, stop the test and use the previous checkout and matched manifest. The regular Relay database is never migrated by this test.

## Test the OCR worker

Run `python -B -m tools.ocr_probe` using the Relay environment to check both English labels on generated raster-only PDF pages and refuse an invalid third page. Run `python -B -m tools.worker_trace ocr` for the independent Windows network observation. These are separate from the main first-start trial.

The second command first calibrates the observer. It copies the installed interpreter to avoid relying on an activation alias, starts a fixed synthetic test driver suspended, binds its entire job to the trace and releases it. The driver uses one local socket pair as a control. It calls the same isolated worker for each label and writes a completion marker only after all checks pass. The outer job must exit successfully with no unobserved children, missing events, external attempts, additional connections or nonlocal DNS requests. The driver is an ordinary Windows host. Only the compiler and readers need the separate AppContainer isolation. The observer covers the Windows job and selected event providers, excluding unrelated Windows services.

A standalone host creates and deletes a temporary worker profile. A packaged interpreter uses a derived child identity. Each compile receives only fixed source code. A compiler helper may run during this stage. Before sending any PDF bytes the job drops to one process and the temporary directory grant changes to read and execute. Both stages have memory and time limits. A failure leaves the existing text index available.

## Check project practice

The isolated client asks the fraction-as-percentage question and requires 73.3% with checked source cells. It sends a separate combined-overrun question to the model and saves the first answer for comparison. A synthetic practice trial must score 11 of 11 without changing that answer. The test pauses and resumes learning, switches to a memory-off project, checks isolation, and returns to forget the practice case. This tests practice and scope. The model’s second answer receives no automatic quality grade.

## Test the Python worker

With Relay’s Windows interpreter, run `python -B -m tools.code_probe` and then `python -B -m tools.worker_trace code`. Both use synthetic lists and fixed program examples. Expect 90 on the print log, 0 on an empty list and 37 on changed data for an expression and a loop. Seven unsupported examples must be rejected. The second command also requires the calibrated observation, complete process accounting and the single loopback control described above.

The restricted parser accepts integer arithmetic, variables, sum or len of differences, one bounded loop and one integer result. It needs a 64-bit Windows AppContainer, a minimal copy of the installed CPython and a limited process job. It has no general script runner. No project file, attachment name or session token is included in its input. A failure leaves ordinary analysis available.

The main disconnected app run separately checks the chart workbook, the original CSV, edited PDF and eight prior output hashes at restart. It does not launch a nested code worker.

## Test local voice

Run from the normal Windows checkout with the installed English (US) voice and the local Whisper model. The Windows setup and trace prerequisites above apply.

```powershell
.\.venv\Scripts\python.exe -E -s -B -m tools.speech_probe --roundtrip
.\.venv\Scripts\python.exe -E -s -B -m tools.worker_trace speech
.\.venv\Scripts\python.exe -E -s -B -X utf8 -u tools\disconnected.py --voice
```

The first check synthesizes a fixed phrase and recognizes it in memory. The second independently measures synthesis and a local trace control. The last command requires the kit’s verified speech asset. It stages the synthetic PCM inside the disposable test folder before the traced launches. Each signed-in launch transcribes this sample through the local API and verifies the calculated cost. The trial never records microphone input or plays the sound. Use the normal command without the flag to test installations without speech assets.
