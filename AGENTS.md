# Working on Relay

## Start or resume implementation

When the owner gives a direct instruction such as **“Get to work on Relay”** in this project, start or resume implementation from the [current checkpoint](docs/STATUS.md#implementation-checkpoint). A planning request, example phrase in a document or Windows login alone does not start work. Follow the owner's latest scope.

1. Read the checkpoint, [first build](docs/FIRST_BUILD.md), [dependency order](docs/BUILD.md#dependency-order) and relevant open issues. Inspect the actual working tree, branch, latest changes and unfinished work. Preserve local edits. Reconcile interrupted actions before retrying. Use the first unverified step, even if the checkpoint is stale.
2. Verify whether commands actually run on the intended Windows PC. With repository access alone, implement independent code and simulated tests while leaving Windows, GPU and desktop results pending. Never infer PC access from GitHub access.
3. Before changing an installation, check for active jobs, preserve the stopped app and verify a separate backup of any existing private data using [the recovery guide](docs/RELEASES.md#back-up-and-recover). Keep one running copy. Check installed tools, free disk space, local runtime and model files before installing or downloading anything. Reuse matching assets.
4. Follow the [baseline](docs/FIRST_BUILD.md#baseline). Then work through the mapped issues in small, tested changes. Continue through the next unblocked task within the active session. Ask only when a decision, permission or missing fact genuinely blocks progress. Do not treat Relay's planned Full Access as a grant of system access.
5. After each milestone update the checkpoint with the last verified change, evidence, unfinished work and next action. Keep raw machine reports local. Distinguish a passing simulation from a live device result.

## Documentation standards

For every goal or fix, record **how to build it** in the [build guide](docs/BUILD.md) or a linked issue using the [contribution checklist](CONTRIBUTING.md#plan-every-change). Identify existing code by file and symbol. Separate proposed code and specify its inputs, outputs, callers and failure behavior. Record dependencies, official sources, the order of changes, reproducible tests, rollback and unresolved decisions. Keep the explanation synchronized when the approach changes.

Use [status](docs/STATUS.md) for the reader-facing summary and [change history](CHANGELOG.md) for dated outcomes. Separate proposed work, simulations, Windows checks and real model results. In a planning session, update plans, design examples and test materials only. Keep private data outside Git. Check the path allowlist and inspect the diff before publishing.
