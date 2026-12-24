# Contributing to Relay

[Project status](docs/STATUS.md) · [Build guide](docs/BUILD.md) · [Open an issue](https://github.com/dr3whop/Relay-PC/issues/new/choose)

## Plan every change

Every roadmap goal needs implementation notes before coding starts. Keep one version in [the build guide](docs/BUILD.md) or a linked design document. Link it from the issue and pull request. The original 22 issues are indexed by number. For a small fix, a short issue using the same fields is enough.

| Required entry | What to write |
| --- | --- |
| Outcome and scope | An example request, observable success and what stays out of scope |
| Current code | Actual file paths and functions, what they do now and what can be reused |
| New work | Proposed files, functions, inputs, outputs, callers, storage changes, state transitions and errors. Mark anything that does not exist yet. |
| Dependencies | What must land first, library or API choice, official source, tested version or pending experiment, licensing, hardware and offline needs |
| Implementation order | Small changes in order. Include data migration, permissions, cancellation, retries, recovery and UI where relevant. |
| Proof | Reproducible input, command, expected answer and at least one failure test. Separate simulated, Windows, model and user-interface checks. |
| Rollback and unknowns | Which setting, revision or backup restores the previous behavior. State what remains uncertain and how to resolve it. |

If something is unclear, name the smallest experiment that could settle it. Keep the issue in planning until the dependency has a decision. Mark fields that do not apply with a short reason. Update the notes when the design changes.

## Work in small changes

1. Pick an [issue](https://github.com/dr3whop/Relay-PC/issues). Confirm its current behavior in the source. Start a branch from current main, for example `feature/3-image-input`. Keep the working setup and stopped data backed up.
2. Reproduce the failure or write the expected result first. Add explicit paths to the [.gitignore allowlist](.gitignore) for any reviewed new source, documentation or synthetic input. Inspect the staged file list before committing.
3. Make the smallest end-to-end change. Use synthetic examples and fake services for writes. Never test on another person's account or over the original files.
4. Run `Check.cmd` after Windows setup. Also run `python -m unittest discover -v` in the same environment while the report runner targets only one module. Report uncollected, skipped and untested cases separately. Follow [the first build checks](docs/FIRST_BUILD.md).
5. Refresh the matching implementation note and [status](docs/STATUS.md). Add a plain-language [changelog](CHANGELOG.md) entry, including limitations. Link the issue and attach only a sanitized summary. Open a pull request using the template.
6. After merging, [verify the Windows copy against GitHub](docs/RELEASES.md#verify-the-windows-copy-against-github). Close the issue only when the specified result has been observed. Keep a later test pending if its device or account was unavailable. Follow [release instructions](docs/RELEASES.md#publish-an-update) for a tested build.

## Privacy

Share minimal synthetic examples. Keep chat history, raw reports, private paths, tokens, pairing codes, models, real screenshots, email and database files out of commits and issues. Anyone with repository access can view its history. If sensitive material appears, stop further sharing and tell the owner privately.
