# Offline setup for Relay

[Build plan](FIRST_BUILD.md#patch-2--offline-readiness) · [Kit preparation](RESOURCES.md#offline-bundle) · [Issue 9](https://github.com/dr3whop/Relay-PC/issues/9)

## What this checks

The offline launcher verifies a private kit before creating an environment. It has no online package fallback. The app's ordinary `Start.cmd` and `.venv` remain available. A verified inventory means the staged files match a local manifest. It cannot establish that the provider installed them, loaded the requested model or made zero external requests.

## Prepare a private kit

Use a local folder outside the repository on a trusted Windows machine. Include the exact Windows Python interpreter version, local runtime, model files, matching projector, licenses, browser assets and any optional speech or OCR assets. Check the source of every file and compare publisher hashes before recording the local SHA-256 values. Keep the manifest and its verified reference copy protected. A person who can replace both the files and manifest can change the checksums.

Use a separate staging environment matching the target CPython and architecture. Copy the current `requirements.txt` byte for byte. Follow the [staging instructions](RESOURCES.md#offline-bundle). With reviewed pip-tools installed, produce a target-specific lock and an empty wheelhouse populated with one wheel per package.

```powershell
pip-compile --generate-hashes --no-emit-index-url --no-emit-trusted-host --output-file requirements-win.lock requirements.txt
python -m pip download --only-binary=:all: --require-hashes -r requirements-win.lock -d wheelhouse
python -c "import platform,sysconfig; print(platform.python_version(),sysconfig.get_platform().replace('-', '_'))"
(Get-FileHash -LiteralPath .\requirements-win.lock -Algorithm SHA256).Hash.ToLowerInvariant()
```

Stop if any staging command fails. Use the same hash command for each file, including `requirements.txt`. The launcher accepts exact package pins with SHA-256 hashes and comments. It rejects includes, installer options, URLs and unpinned requirements. Keep packages without wheels out of the kit until a compatible build is available. Record the Windows build, GPU driver and runtime versions privately.

### Manifest format

Place `manifest.json`, `requirements-win.lock` and `wheelhouse\` in the kit root. This example shows a shared chat and vision model. Replace each placeholder with the reviewed local value. Hash strings use 64 lowercase hexadecimal characters. Use relative paths with forward slashes and avoid junctions or network shares.

```json
{
  "schema": 1,
  "python": "3.12.10",
  "platform": "win_amd64",
  "requirements_sha256": "<requirements digest>",
  "lock_sha256": "<lock digest>",
  "runtime_version": "<reviewed runtime version>",
  "models": {
    "chat": {"id": "local-model", "weights": "base"},
    "vision": {"id": "local-model", "weights": "base", "projector": "vision-file"}
  },
  "assets": {
    "runtime": {"path": "runtime/engine.zip", "sha256": "<runtime digest>"},
    "license": {"path": "licenses.zip", "sha256": "<licenses digest>"},
    "base": {"path": "models/base.gguf", "kind": "weights", "model_id": "local-model", "sha256": "<model digest>"},
    "vision-file": {"path": "models/mmproj.gguf", "kind": "projector", "model_id": "local-model", "sha256": "<projector digest>"},
    "voice": {"path": "speech/ggml-small.en-q5_1.bin", "sha256": "<voice digest>"}
  }
}
```

Use the actual local model ID on each associated weight and projector record. For separate chat and vision models add a second weight record. Each referenced file has a unique path. Add further records for the Python installer, browser and any remaining assets. All listed assets must be present. The runtime and license records are mandatory. Install or import the runtime and models manually before the live trial. For dictation, use the verified speech model in Relay’s `AI Model` folder.

## Check and start

First verify the kit with the target interpreter. With the default private kit in `%LOCALAPPDATA%\RelayDevelopment\kit` and a working Relay installation, run `.\Start.cmd --check-offline` directly. To use a different kit location or interpreter, specify the paths in the current PowerShell session.

```powershell
$env:RELAY_BUNDLE = 'D:\RelayKit'
$env:RELAY_PYTHON = 'C:\Python312\python.exe'
.\Start.cmd --check-offline
```

Read the result and check `$LASTEXITCODE`. A nonzero result stops before installation. Restore the named components from a reviewed source and repeat the check. Once it passes, close any existing Relay instance after active tasks finish. Start the local model service on `127.0.0.1:1234` with sharing disabled, then run `.\Start.cmd --offline`. The bootstrap leaves browser launch to you. Open [Relay](http://127.0.0.1:8765/) locally and choose **Show connection code** from the Relay tray menu. The offline tray provides sign-in and browser access without enabling Spotlight or phone pairing.

Each launch rechecks the kit. The bootstrap uses a separate `.venv-offline` folder keyed by Python, platform and the lock. It checks installed versions and runs `pip check`. If installation is necessary, only reviewed binary wheels from the kit are eligible. The launcher passes `RELAY_OFFLINE=1` to the app. For rollback, stop the offline instance and use the prior working launcher with `RELAY_OFFLINE` unset. Both launch modes use the same private app data. Follow the [backup procedure](RELEASES.md#back-up-and-recover) before an upgrade.

## Runtime limits

The review loop uses the same local model as the original question. **Settings → Review depth** is saved separately for offline use. Changes to `web/app.js` and `web/learning.js` require the matching kit manifest. See [review and reminder behavior](WORKSPACE.md#review-a-draft-locally). No additional model, provider account or package is required.

Load the verified GGUF model in LM Studio first. Choose that model in Relay’s settings on the first offline start. The offline profile saves its own model and speed preferences. It uses only the kit’s model IDs and checks for a loaded instance on the local LM Studio server before generation. Chat, image analysis, document export and local file operations remain available. Phone pairing and access, launching applications, desktop automation, external workflows and automatic helper model loading are unavailable. Queued jobs and review actions stay with their original profile. Return to that profile to continue, or cancel the job.

## Reuse assets on this PC

For a machine-specific kit, an asset can include a `location` key. Omit it for a self-contained file under the kit root. The other values let the launcher hash existing files in place. Moving these files or changing the model revision requires an updated manifest.

| Location | Root for the relative path |
| --- | --- |
| `models` | The current Windows user’s `.lmstudio/models` folder |
| `backends` | The current Windows user’s `.lmstudio/extensions/backends` folder |
| `speech` | Relay’s `AI Model` folder |
| `web` | Relay’s `web` folder |

After reviewing changes to the web interface, update the declared web hashes with the command below. Each web record must use the asset ID `web-` followed by its filename. Other assets must pass their original checks. The launcher never refreshes hashes automatically.

```powershell
.\.venv\Scripts\python.exe -E -s -B tools\offline_assets.py --refresh-web "$env:RELAY_BUNDLE" --include-web drafts.js --include-web connections.js --include-web crop.js --include-web ocr-reading.js --include-web crop.css --include-web appearance.js --include-web appearance.css --include-web formatted.js --include-web formatted.css --include-web reply-style.js --include-web conversations.js --include-web conversations.css --include-web workpanel.js --include-web workpanel.css --include-web message-list.js --include-web verified-chart.js --include-web verified-chart.css --include-web evidence.js --include-web evidence.css --include-web gpu.js --include-web gpu.css --include-web render-receipt.js --include-web render-receipt.css --include-web model-roles.js --include-web model-roles.css --include-web second-opinion.js --include-web second-opinion.css --include-web project-spaces.js --include-web project-spaces.css --include-web temporary-chat.js --include-web temporary-chat.css --include-web library.js --include-web library.css --include-web learning.js --include-web learning.css --include-web analysis.js --include-web analysis.css --include-web code-check.js --include-web local-form.js --include-web local-form.css --include-web read-aloud.js --include-web video-frame.js --include-web video-frame.css --include-web assistant-profiles.js --include-web assistant-profiles.css --include-web recurrences.js --include-web recurrences.css --include-web image-mask.js --include-web image-mask.css --dry-run
.\.venv\Scripts\python.exe -E -s -B tools\offline_assets.py --refresh-web "$env:RELAY_BUNDLE" --include-web drafts.js --include-web connections.js --include-web crop.js --include-web ocr-reading.js --include-web crop.css --include-web appearance.js --include-web appearance.css --include-web formatted.js --include-web formatted.css --include-web reply-style.js --include-web conversations.js --include-web conversations.css --include-web workpanel.js --include-web workpanel.css --include-web message-list.js --include-web verified-chart.js --include-web verified-chart.css --include-web evidence.js --include-web evidence.css --include-web gpu.js --include-web gpu.css --include-web render-receipt.js --include-web render-receipt.css --include-web model-roles.js --include-web model-roles.css --include-web second-opinion.js --include-web second-opinion.css --include-web project-spaces.js --include-web project-spaces.css --include-web temporary-chat.js --include-web temporary-chat.css --include-web library.js --include-web library.css --include-web learning.js --include-web learning.css --include-web analysis.js --include-web analysis.css --include-web code-check.js --include-web local-form.js --include-web local-form.css --include-web read-aloud.js --include-web video-frame.js --include-web video-frame.css --include-web assistant-profiles.js --include-web assistant-profiles.css --include-web recurrences.js --include-web recurrences.css --include-web image-mask.js --include-web image-mask.css
.\Start.cmd --check-offline
```

Keep a copy of the old manifest with the matching source for rollback. Repeat `--include-web` for each reviewed new JS or CSS file. The first command checks the candidate without changing the manifest. The second rechecks the bundle and applies the changes. A failed check leaves the old manifest in place.

## Verification and remaining work

After upgrading, restart any older Relay instance once. The local root page reports its active profile to [phone_check.py](../phone_check.py) via the `X-Relay-Mode` header. The Qwen shortcut checks this before starting LM Studio. `Phone.cmd` requires a normal online Relay session. Neither helper starts for an unknown running profile. Independently running services remain under their own controls.

To test two incomplete setups, run `.\.venv\Scripts\python.exe -E -s -B tools\offline_faults.py` from the app folder. Supply an absolute kit directory as the last argument for a custom kit. The [rehearsal](../tools/offline_faults.py) verifies the source, creates a disposable launcher and kit, omits a wheel and separately points the shadow projector record at an absent file. It checks the diagnostics, return codes and absence of environment or profile writes. A Python audit hook blocks unexpected network and process activity during preflight. The source inventory must still pass at the end. Keep the kit unchanged and repair missing components manually.

Run `.\.venv\Scripts\python.exe -E -s -B -m unittest tests.test_offline_assets` for isolated checks. On Windows the inventory-only launcher exercises both a missing kit and a complete synthetic inventory. Setup and restart tests simulate the installer. The synthetic wheels contain no executable package.

Run `tests.test_offline_runtime` with the same test command for the runtime boundaries, cross-profile queue, model allowlist and document export. A Windows trial also exercised real wheel installation and reuse in a disposable app environment. The local HTTP smoke test used simulated model responses.

The [disconnected Windows trial](DISCONNECTED.md) passed a fresh environment setup and cold process restart with a real local model and no external connection or DNS attempts observed in the test job. The separate blocked control was detected. This uses the native model server directly. To evaluate a different runtime, browser, updater, plugin or optional adapter, include that program in a separate disconnected test. Record blocking and zero attempted external connections separately. Keep raw reports private.
