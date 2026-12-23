# Learning from mistakes

[Roadmap](PLAN.md) · [Issue #22](https://github.com/dr3whop/Relay-PC/issues/22) · [Test pack](EVALUATION.md) · [Model upgrades](MODEL_UPGRADES.md) · [Patch report](PATCH_TEMPLATE.md)

**Available now.** [Local review reminders](WORKSPACE.md#what-improved) use past checked corrections to reinforce simple arithmetic and explicit answer formats. A separate print-log practice trial uses invented rows. The broader procedure learning described below remains a design. Keep model weights and application code unchanged during learning.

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

Automatic learning cannot rewrite program files, run generated patches, modify model weights, install software, widen app permissions, disable required checks, change network access or silently replace a model. If the fix requires engineering, prepare a private reproduction and a proposed patch report. Keep it out of GitHub until intentionally shared.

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
