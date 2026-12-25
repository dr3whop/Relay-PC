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

## Documentation standards

For every goal or fix, record **how to build it** in the [build guide](docs/BUILD.md) or a linked issue using the [contribution checklist](CONTRIBUTING.md#plan-every-change). Identify existing code by file and symbol. Separate proposed code and specify its inputs, outputs, callers and failure behavior. Record dependencies, official sources, the order of changes, reproducible tests, rollback and unresolved decisions. Keep the explanation synchronized when the approach changes.

Use [status](docs/STATUS.md) for the reader-facing summary and [change history](CHANGELOG.md) for dated outcomes. Separate proposed work, simulations, Windows checks and real model results. In a planning session, update plans, design examples and test materials only. Keep private data outside Git. Check the path allowlist and inspect the diff before publishing.

## Token-Lean Execution Rules

Apply these rules on every task. They take precedence when other project rules call for broader file access or testing.

- **Scope strictly.** Read and edit only files explicitly named in the owner's prompt and their matching test files in `tests/`. Inspect another module only when a direct import requires it.
- **Targeted reads.** Read only the target functions or classes first. Read an entire large file only when necessary.
- **Surgical edits.** Make minimal, focused edits that match existing codebase conventions.
- **Targeted testing.** Run only the specific unittest file for the modified module, for example `python -m unittest tests/test_xyz.py`. Run the full suite only when the owner asks for it.
- **Concise responses.** Keep final summaries under five bullet points and omit filler.
