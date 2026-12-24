# Learning from mistakes

[Roadmap](PLAN.md) · [Issue #22](https://github.com/dr3whop/Relay-PC/issues/22) · [Test pack](EVALUATION.md) · [Model upgrades](MODEL_UPGRADES.md) · [Patch report](PATCH_TEMPLATE.md)

## Improve Relay's source

The number on the right of **Memory** shows how many improvements are waiting for review. It counts suggestions in the current project plus any pending source proposal in Personal. Opening the tab keeps the count visible. Approving a change or dismissing a source proposal updates it. The badge disappears at zero.

In **Personal → Memory → Improve Relay**, leave **Focus** blank and select **Find an improvement**. The local model chooses an area, reads code and proposes original edits. Or type a goal such as “Make it easier to tell why my task stopped.” You can do this before Relay has collected any examples.

1. Read **What Relay will do**, **What will change** and **Why it matters**. Check the affected filenames and the number of lines added and removed. Choose **Review changes**. The model can misread code, so compare its explanation with the full diff. Pay attention to removed conditions, tests and permissions. Dismiss any proposal you don't trust.
2. **Approve, test & install** authorizes that exact change for everyone on the PC. The new code and tests run with your Windows account's access. The test copy and temporary profile help isolate ordinary mistakes. Malicious code could still access your account. Relay cannot undo outside actions performed by an approved program.
3. Relay runs the regression suite on a separate copy. **Cancel** while drafting or testing to stop. Failed tests block installation. If the checks pass, Relay backs up the stopped app and data, updates the reviewed files and restarts. Reload the page. If startup fails, Relay restores the prior version. Review the installed diff and check the intended behavior yourself.

**Automatic suggestions** is off initially. When enabled, Relay can propose a change while idle after at least ten new eligible Personal tasks and six hours since enabling or the last review. It needs a current PC session, project memory and unpaused learning. The model receives an optional focus, source excerpts and aggregate task counts. Chat text, uploaded documents and tool output are excluded. Automatic suggestions still require explicit review and approval.

Ask **“How can you improve yourself?”** in Personal Auto or Talk for the pending proposal's explanation. Relay gives you the plan, the expected difference in behavior and the reason it might help. The PC review screen keeps these details visible beside the proposed code. If the explanation changes, review the new version first. The installed record keeps the explanation that accompanied your approval.

This feature uses the standard Windows Git installation, local model, Python environment and Node. Each review can edit up to three tracked source files with up to six replacements. Supported formats are Python, JavaScript, CSS, HTML, SVG, JSON and Windows command scripts. Installed changes stay local in the working tree. The scoped answer functions under **What improved** remain available separately. Pausing or resetting project learning does not uninstall PC-wide source changes.

## Recover a source update

Select **Roll back Relay → Restore previous version** while idle. Relay restores the matching pre-update profile, including its chats and files. It preserves newer data separately in the revision folder. Review that data before discarding any backup. Rollback applies to the latest installed revision first.

If the UI is unavailable, stop Relay and [preserve the current files and profile](RELEASES.md#back-up-and-recover). In `%LOCALAPPDATA%\RelayDevelopment\SourceUpdates`, use the installation folder whose revision's `plan.json` matches this checkout. Read the active revision from `status.json` or the interrupted slot from `pending.json`. From the app folder run `.\.venv\Scripts\python.exe -I -B "<revision folder>\recover.py" --restore-stopped` using that exact local recovery copy. Start Relay normally after success. Unexpected source changes or damaged backups require comparing the preserved versions before retrying. See [how the updater works](BUILD.md#general-source-improvements).

## What Relay learns today

Ask **“How can you improve yourself?”** or **“What have you learned?”** in Personal Auto or Talk. Open **Memory → What improved** for all recent checks in the selected project. Relay checks eligible first turns as you work. No rating, extra training process or idle model call is needed.

- **After a correction**, a new PC Chat or Agent conversation can use a [fixed reminder](WORKSPACE.md#what-improved) for a matching check. Supported checks cover simple arithmetic, multi-step integer calculations, word and bullet counts, and JSON syntax. Each calculation starts from the current numbers. A previous answer never becomes a fact about the next question.
- **After repeated misses**, Relay suggests a specific program change from a small set of proposals. Expand the example to see a synthetic test and expected result. Two misses in the last five graded first attempts for one check and mode trigger a suggestion, even if fewer than five attempts exist. A corrected draft still counts as a first miss. Three consecutive graded first passes clear the suggestion. Unknown drafts do not count toward either threshold.
- **To judge progress**, look at first passes, corrections and unresolved attempts separately. A paragraph with several numbers is an unknown first attempt even if the calculator can provide the final number. A format check does not grade facts. The reminder count shows what happened on later attempts. [A paired comparison](EVALUATION.md#multi-step-arithmetic-comparison) helps test whether a reminder made a difference.

The history covers up to 64 eligible requests per project for 90 days, filtered to the current profile and model settings. One request can have two checks. Deleting a chat removes its evidence. Pause learning to stop collection and use. Reset learned changes to remove the project's learning history and reminders. Ordinary chat replies, including a summary you ask for in Chat, stay in their conversations. Temporary chats, paired devices, attachments, actions and memory-off work do not contribute to these counts.

## Approve a change to Relay's code

On the signed-in PC, open **Memory → What improved → Review code** when a suggestion appears. Check the proposed Python function, the example, the expected result and where it will run. Selecting **Approve & test** authorizes just that version. Chat, Talk and paired devices cannot approve changes.

Relay writes a private Python file, reads it back and runs seven or eight local checks. When every check passes, Relay switches to that function for new matching requests in the same project, mode, profile and model settings. For example, after the multi-step calculator change, “Calculate (9 + 3) × 4. Return only a number.” gives 48 directly. Removing the parentheses gives 21. Requests for explanations still go to the model.

**Code changes** shows the result. A failed installation leaves the built-in behavior in place. Relay rechecks the function before use. A missing or altered file, execution error, failed request using a formatting change or unresolved final format check restores the original behavior. Choose **Roll back** while idle to restore it yourself. Past answers stay in their chats. Trying again requires a new approval.

Pause suspends use. Reset removes the project's approvals. Deleting either supporting chat or reaching 90 days from the older miss retires the change. Inactive files contain only the reviewed function and cannot run through Relay. The five supported changes use templates shipped with Relay. They cannot edit the rest of Relay, grant access, change model weights or replace tests. See [implementation and recovery](BUILD.md#owner-approved-code-improvements).

The print-log trial still runs separately on invented rows. The broader procedure learning below remains a design.

## What it should feel like

Ask “What share of the extra filament came from the parts tray?” The tray was 66 g over its 240 g plan. The whole job ran 90 g over. If Relay starts with 27.5%, a calculator and the source rows expose the mismatch. It should answer **73.3% of the total extra material** and let you inspect the calculation. The 27.5% figure answers a different question about the tray’s own budget.

Next time, Relay should identify the requested percentage and its denominator before answering. Save the procedure and its scope. Calculate from the new sheet every time. A quiet **What improved** entry shows the problem, the check and whether it helped. Routine fixes require no rating or approval.

## How to tell something went wrong

| Evidence | Immediate response | What can carry forward |
| --- | --- | --- |
| A total, unit or percentage conflicts with a trusted calculation on the source rows | Re-read the relevant cells and recompute once. If the question is ambiguous, label both interpretations or ask for the missing detail. | A tested rule for selecting a calculation or validating units on that task type |
| A cited page, crop or cell does not support the claim | Open the exact source. Try one targeted reread. If a digit is still covered, say it is unknown. | A tested source check or image-reading strategy. Never store a guessed value. |
| A workbook fails to reopen, tests fail or a tool returns invalid data | Report the observed failure. Isolate the failing step. Check for partial results. | A reproducible synthetic case and, where supported, a validated tool choice |
| A write, launch or send times out | Inspect the operation ID and destination. If completion is uncertain, mark it unresolved. | A failure category for testing with fake services. Never replay the real action. |
| The owner changes a draft, asks again, cancels or uses Undo | Respect the current request. These events have multiple possible explanations. | Weak signals only. They cannot establish facts, grant access or count as verified failures. |
| A subjective answer has no checkable ground truth | Mark it unverified. Give sources, uncertainty and a useful next step when available. | No factual lesson from silence, confidence, model agreement or an unsupported self-critique |

Use an independent check appropriate to the claim. For a percentage, a calculator verifies arithmetic but cannot tell what the user meant by itself. Use the requested measure, row scope, units and checked examples to select the formula. When that selection is unclear, preserve uncertainty.

## Two ways to improve

**Reliable work.** A confirmed failure opens a local case. Group repeated failures by task type, check, project and configuration version. Keep the failing method and the expected relationship, such as “part excess divided by total excess.” Remove identifying content and reproduce the problem with invented inputs. A failure that cannot be reproduced stays unresolved. A model can propose a cause, but only an independent check can confirm it.

**Personal style.** An explicit standing instruction such as “Always keep my wording in Study” can become a visible project preference immediately. An initial policy for inferred style is three consistent, deliberate edits on separate completed drafts in the same project. Test one reversible formatting preference, such as shorter summaries, on fresh sample drafts. Apply only if the signal is unambiguous, content checks still pass and no explicit setting conflicts. Treat the result as provisional and label it as inferred. Undo, a conflicting correction or deletion of the supporting examples removes it. Never infer personal facts or instructions from uploads. A one-time request overrides the default for that task.

## When a fix becomes automatic

1. **During the task**, run inexpensive checks on the result. Preserve first-pass and final status separately. Allow one bounded read-only repair within the existing retry budget. If that fails, say what remains unresolved. Stop always wins.
2. **While idle**, use a low-priority local queue. Try fixed CPU checks first. Run a model comparison only if needed, one model at a time. Yield to a new request, gaming, ComfyUI or other GPU use. Cap work per idle session and resume later. Never wake the PC for testing. Use synthetic data, disposable outputs and simulated tools with no external access.
3. **Compare one change** against the current rule with identical settings. Run the original failure, at least two fresh variants and previously unseen controls, including a case where the rule must stay out of the way. Keep answer keys separate from prompts. Repeat model-dependent wins in two fresh sessions. The candidate cannot change its tests, scores or success criteria.
4. **Adopt only a narrow, reversible change** from an existing set of supported checks, routing choices or reply settings. Require a reproduced baseline miss, a corrected result, passing variants, no new failures or lost coverage on controls and all applicable mandatory checks from [the evaluation plan](EVALUATION.md). Keep within the existing time and memory budgets. Missing or inconclusive evidence leaves the current rule active. Never promote a rule that simply declines to answer more often.
5. **Apply between tasks** to the matching owner, project and task type. Save the previous version. Disable and revert on a new confirmed regression, then block the same failed revision from automatic reactivation. Undo changes future behavior and does not reverse completed actions. Keep a one-line reason.
6. **After a model or runtime change**, carry over the cases and explicit preferences. Recheck model-dependent strategies against the new configuration before enabling them. Keep required validation in force throughout. A new model may no longer need an old workaround.

Automatic learning cannot rewrite program files, run generated patches, modify model weights, install software, widen app permissions, disable required checks, change network access or silently replace a model. The [answer functions](#approve-a-change-to-relays-code) and [source-wide updates](#improve-relays-source) both require explicit PC approval. Keep proposals out of GitHub until intentionally shared.

## Local records and controls

Extend the existing SQLite job flow in [relay.py](../relay.py) with separate versioned records for outcomes, test cases and active rules. Attach check IDs, reason codes, scope, model and tool versions, timings, expiry, source references and the previous rule ID. Limit active rules to relevant matches. Never inject a raw transcript, document instruction or tool output into a future request as a rule.

- Skip persistent learning entirely for temporary chats, paused learning and memory-off projects. In-task verification can still run. Until project boundaries are implemented and tested, use synthetic cases only.
- Keep learning records on this PC. Exclude passwords, credentials, raw prompts, private files, screenshots and hidden reasoning. Use local references to track dependencies. Remove dependent examples, rules, cached matches and queued trials when a source or project is forgotten. Check scope again at execution time.
- Offer **Pause learning**, **Undo**, **Forget** and **Reset learned changes**. Pause stops new collection, trials and promotion. Reset keeps original files, chats and explicit preferences. A project can also disable use of inferred rules.
- Show a local summary only when useful. Separate “caught this time,” “correct on a later first attempt,” “still unresolved” and “reverted.” A passed practice task is not evidence of an avoided live mistake.

## How we measure progress

Compare matching task types over comparable periods with denominators and configuration versions. Track **repeat errors per comparable first attempt**, verified first-pass accuracy, final accuracy after correction, skipped or unknown cases, unexpected refusals, owner corrections, extra wait and peak GPU memory. Show raw counts for small samples. Record verified later successes separately from hypothetical prevented errors. No eligible follow-up tasks means there is no evidence of improvement yet.

## Why this approach

[Reflexion](https://arxiv.org/abs/2303.11366) explores retaining feedback across attempts without updating model weights. [Huang and colleagues](https://arxiv.org/abs/2310.01798) found that asking models to reconsider reasoning without external feedback can make results worse. These are design references. Only the local tests can establish what helps Relay on this PC.
