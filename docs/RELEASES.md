# Git setup and release checklist

## Start from the repository

1. In [GitHub Desktop](https://github.com/apps/desktop) select **File → Clone Repository → URL**. Enter `https://github.com/dr3whop/Relay-PC`, choose an empty local folder and click **Clone**.
2. Keep your original app folder intact. If you have used Relay, exit it and back up both that folder and `%LOCALAPPDATA%\RelayPC`. Compare any local code changes before switching. All copies use the same private Windows data.
3. Install 64-bit Python 3.11 or newer. In the cloned folder open `FIRST_SESSION.html`, then run `Start Relay.cmd` as a regular user. A fresh online setup uses PyPI. On current `main`, choose **Show connection code** in the Relay tray menu or Spotlight. Run `Check.cmd` with Node.js available for the JavaScript tests. Keep the report private. Use one copy at a time. See [Windows build notes](WINDOWS_BUILD.md) for upgrades and [offline setup](OFFLINE.md) for a staged kit.
4. In GitHub Desktop check that normal use left the **Changes** list free of personal files. Before future updates, close Relay, back up data and review local changes. Use **Fetch origin** and then **Pull origin** if updates are available. Repeat the checks.

If you are working from an archive, extract it in a fresh directory and start at step 2. Use a clone when you are ready to follow updates in GitHub Desktop.

## What belongs where

| Location | Contents |
| --- | --- |
| Public repository | Code, tests, dependency ranges, approved plans, issue forms and sanitized changes |
| `%LOCALAPPDATA%\RelayPC` | Private database, paired sessions, files, notes and workflow data |
| LM Studio model storage | GGUF files and matching vision files |
| `local-reports` in the working folder | Test results for your use. Ignored by the supplied Git rules. |
| Separate protected backup | A stopped copy of the app and data, including any database sidecar files |

The ignore list allows only reviewed file paths. Add a specific exception in `.gitignore` for new source files. Git ignores do not remove tracked content or scrub text typed into a tracked file. Never force-add private data. Keep credentials, phone pairing details, chat text, files, screenshots, real prompts, absolute user paths and model weights out of commits and issues.

## On each change

1. Record a known working revision and save an offline data backup. Change one thing on a short branch, such as `feature/image-input`. Keep the current working version on `main`.
2. Run `Check.cmd` before and after. Inspect the report in `local-reports` with a text editor. If a check fails, read the details locally using `.\.venv\Scripts\python.exe -m unittest discover -v` and `node --test` in PowerShell from the project folder.
3. Repeat the same live test. A code check cannot measure the GPU. Record model filenames, context size, time to final answer, GPU memory, correctness and side effects.
4. Put the reviewed summary in [CHANGELOG.md](../CHANGELOG.md). Use the [patch template](PATCH_TEMPLATE.md) for important releases. Keep private measurements local.
5. Review the diff, merge passing changes and label a known-good release with a version tag such as `v1.0.0`. For a small fix use `v1.0.1`. For a new compatible feature use `v1.1.0`. The 2.0 plan remains a target until it is verified.
6. GitHub can draft release notes from merged pull requests. Add test outcomes and recovery steps yourself. If working with direct commits, use the changelog.

## Back up and recover

In **Settings → Recovery** on the PC, choose **Create backup** and confirm the idle restart. Relay keeps the exact app and stopped profile under the local owner’s RelayBackups folder. **Verify backup** compares stored hashes and reopens a disposable database copy. A schedule runs only on an eligible restart. If the quota fills, choose a larger quota or manage old archives explicitly. Keep the protected full copy local because it contains private data. Use **Export diagnostic summary** for a report you can share.

**Restore review** shows the matching revision and counts recent jobs that could be excluded. Follow the stopped procedure below and preserve the failed profile in a separate location before replacing anything.

Include **ProjectFiles** and **Files** with the same stopped database. Project uploads have opaque on-disk names. The database maps them to their names in Relay. Verify that a restored upload opens in the correct project before removing the backup. Browser drafts stay in the original browser profile.

1. Finish or cancel jobs, stop Relay and copy the entire `%LOCALAPPDATA%\RelayPC` folder to a dated, protected location outside the project. Also preserve the working code, model names and settings. Confirm the backup is readable. Do this before switching app versions.
2. If a change fails, stop Relay again. Save the current state separately. In GitHub Desktop, open **History** and use **Revert Changes in Commit** for the faulty change. Revert dependent changes newest first. Alternatively, extract the known working archive into a fresh folder. Leave the failed copy intact for comparison.
3. For a downgrade, restore the matching stopped pre-upgrade profile in a fresh folder, including Files, ProjectFiles, the database and every SQLite sidecar. With the failed profile preserved separately, put that restored copy at the configured data path before starting the matching code. Never open a migrated profile with older code. Equal SQLite version numbers alone cannot establish compatibility. Review recent work and paired sessions before reconnecting.
4. Start one copy only. Run the offline checks, confirm chat and decline a proposed launch. Recheck phone access only after local checks pass.

## Build and verify the Windows installer

Both installers require x64-compatible Windows build 19041 or newer and use the current Windows account. The default app folder is `%LOCALAPPDATA%\Programs\Relay-PC`. Setup refuses a source or Git checkout as its destination. Use Start menu shortcuts after Setup. The desktop shortcuts are optional.

To reproduce the published v1.0.0 installer, check out the `v1.0.0` tag in a separate Windows checkout. Use Python 3.12 and [Inno Setup](https://jrsoftware.org/inno-setup). Run `python scripts/build_windows_installer.py --iscc C:/path/to/ISCC.exe`. The builder reads regular, allowlisted files from the selected Git revision. Its payload manifest omits the two release evidence pages so their published checksum can describe the executable without changing its bytes.

Run `python -m tests.test_windows_installer` and `python -m tests.test_windows_installer --smoke dist/Relay-Setup-v1.0.0.exe`. The smoke test installs in a disposable folder, checks the six Windows shortcuts, probes an isolated Relay listener, and uninstalls. Setup needs supported 64-bit Python and PyPI access. LM Studio, models, Tailscale and optional media services are separate. Standard uninstall removes app files and shortcuts. It preserves private data under `%LOCALAPPDATA%\RelayPC` and the generated app virtual environment.

On current `main`, use the [self-contained v1.1.0 candidate recipe](BUILD.md#self-contained-windows-setup). Preparing the build cache fetches Python and wheels. The resulting installer uses the bundled cache to set up Relay without system Python or PyPI access on the destination PC.

The [v1.0.0 release manifest](../scripts/windows-release-v1.json) records the expected installer size and SHA-256. Use the accompanying checksum file to verify the download. The v1.0.0 installer is unsigned. For a v1.1.0 candidate, use the checksum from the exact workflow artifact or build you obtained. The source-only `Check.cmd` and release evidence pages belong to the repository checkout.

Before an upgrade or uninstall, complete the [stopped backup](#back-up-and-recover). v1.0.0 leaves its generated Python environment on uninstall. The v1.1.0 uninstaller removes the app's Setup-owned `.venv` and any bundled runtime and wheel directories. Both keep the separate Relay profile. If v1.1.0 Setup reports an existing `.relay-previous-venv`, preserve the folder and follow the stopped recovery procedure before retrying. Restore the old app and matching stopped profile together before restarting after a rollback.

Build and smoke-test an asset before tagging. Upload its exact checksum alongside the installer on the [v1.0.0 release](https://github.com/dr3whop/Relay-PC/releases/tag/v1.0.0). To roll back on a PC, stop Relay, restore the protected app and profile backup, and recheck the local listener.

## Test a source package

Run from a clean Git checkout with the existing Windows virtual environment. Commit reviewed changes first. Open the [candidate notes](RELEASE_CANDIDATE.md) and keep the offline kit and original backup separate.

```powershell
$revision = git rev-parse HEAD
if ($LASTEXITCODE) { throw "Commit unavailable" }
$python = '.\.venv\Scripts\python.exe'
& $python -I -B tools\release_rehearsal.py --commit $revision --keep
if ($LASTEXITCODE) { throw "Rehearsal failed" }
& $python -I -B tools\release_rehearsal.py --commit $revision --verify
```

The first run writes one new source ZIP under local-reports. Repeat only the verify command for an existing ZIP. The check compares every file to the exact reviewed commit, installs to an empty directory, exercises a synthetic old profile, restores its uploads and checks a separate legacy copy. The pending list names checks outside this utility. Run the [disconnected test](DISCONNECTED.md), separate device tests and the full suite independently.

Before writing a profile, Relay checks the SQLite version. If the database has a nonempty journal it needs temporary space within the private profile for a database and journal copy. Close competing instances and check free space before retrying. Keep all sidecars intact.

## Publish an update

1. Update [status](STATUS.md) with the date, verified outcome, limitation and next test. Add a dated entry under the appropriate heading in [the changelog](../CHANGELOG.md). Link the affected issue and implementation note. Label documentation-only updates clearly.
2. Use a pull request for reviewable changes. Share a short summary of evidence and recovery steps. Keep raw logs, machine identifiers, private files, credentials, model weights and local installation folders out of the diff.
3. For a tested build, choose the exact commit, version and compatibility notes. Draft a [GitHub Release](https://github.com/dr3whop/Relay-PC/releases) with the user-visible changes, setup requirements, checks, remaining gaps and rollback. Inspect files and distribution rights before publishing. Use a pre-release for a test build.
4. Readers with access can watch releases or subscribe to individual issues. A documentation commit alone will not notify release subscribers. See [follow updates](STATUS.md#updates).

## Pull request checks

[Windows checks](../.github/workflows/check.yml) installs the release test dependencies on a hosted Windows runner and runs `Check.cmd --no-pause` for pull requests to main. It uses the simulated services and leaves the release's live model, browser and hardware checks to the local acceptance run. To reproduce the gate, use Python 3.12 and Node 24 in a clean checkout and install `requirements.txt` into `.venv`. Revert the workflow to remove the hosted gate.

## Background GitHub sync

For unattended work use the GitHub connection or [tools/relay_sync.py](../tools/relay_sync.py). Run the helper from the intended checkout with `$python = '.\.venv\Scripts\python.exe'` or the path to an existing Relay interpreter. It disables [Git credential prompts](https://git-scm.com/docs/git-config), [terminal prompts](https://git-scm.com/docs/git) and [Git Credential Manager interaction](https://github.com/git-ecosystem/git-credential-manager/blob/main/docs/environment.md#gcm_interactive). Saved credentials can still work. These settings last only for the Git process and its children.

1. Run `& $python -I -B tools\relay_sync.py heads` to list branches. Use `fetch` to refresh main or `fetch feature/example` to refresh a specific remote branch. Both check the Relay HTTPS origin.
2. After reviewing the files and testing a commit, use `& $python -I -B tools\relay_sync.py push feature/example $revision` with its full hash. This checks the push destination, rejects main and checks that HEAD still matches the reviewed commit. Verify the result with `heads feature/example` before opening the pull request.
3. If authentication fails or the result is uncertain, check the remote branch through the connected GitHub tools. Finish there if possible. Keep the tested local branch and report any remaining difference if access is unavailable. Never retry interactively in the background.

Run `& $python -E -s -B -m unittest tests.test_relay_sync` for the simulated success, failure and changed-destination cases. No live account is required. To roll back the helper, revert it with its tests and instructions and use the existing GitHub connection. If a separate `git config --local credential.interactive false` safeguard was set for the clone, restore its earlier local value or use `git config --local --unset credential.interactive` if previously absent. That safeguard also affects manual Git commands in linked worktrees.

## Verify the Windows copy against GitHub

Finish each tested change by checking the active PC folder against the merged public branch. Recheck setup, examples and links in the README whenever behavior changes. If another session is developing a separate feature, coordinate the merge and leave its unfinished files intact.

Run these read-only comparisons in PowerShell from the active project folder. Fetch refreshes the GitHub reference without changing working files.

```powershell
$ErrorActionPreference = 'Stop'
if ((git remote get-url origin) -ne 'https://github.com/dr3whop/Relay-PC.git') { throw 'Verify the Relay remote' }
& .\.venv\Scripts\python.exe -I -B tools\relay_sync.py fetch
if ($LASTEXITCODE) { throw 'GitHub main could not be refreshed' }
$pending = git status --porcelain --untracked-files=all
if ($LASTEXITCODE -or $pending) { throw 'Review local changes' }
git diff --exit-code --stat origin/main HEAD
if ($LASTEXITCODE) { throw 'Compare the two revisions before updating' }
git rev-list --left-right --count origin/main...HEAD
if ($LASTEXITCODE) { throw 'Could not compare history' }
```

Expect no file differences. Two zero counts mean identical history as well. A squash merge may leave the files identical with different commit IDs. Check the files first. If the folder is clean and only behind, use a fast-forward after following [the backup procedure](#back-up-and-recover) for an installed app. Keep an older branch available when switching to the verified public revision. Recheck after switching. Never reset over uncommitted work.

A modified tracked file must stop the check, even if the two commits are identical. An ignored private report must leave the check unchanged. If validation fails, compare the affected paths, repair the change on a branch and repeat the tests. Roll back a published problem through a reviewed revert and [recover the matching stopped app and profile](#back-up-and-recover).

## References

- [Clone a repository](https://docs.github.com/en/desktop/adding-and-cloning-repositories/cloning-and-forking-repositories-from-github-desktop)
- [Publish a project](https://docs.github.com/en/desktop/adding-and-cloning-repositories/adding-an-existing-project-to-github-using-github-desktop)
- [Ignore rules](https://git-scm.com/docs/gitignore)
- [Release notes](https://docs.github.com/en/repositories/releasing-projects-on-github/automatically-generated-release-notes)
- [Revert a commit](https://docs.github.com/en/desktop/managing-commits/reverting-a-commit-in-github-desktop)
