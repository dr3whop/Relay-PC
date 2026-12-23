# Relay patch report

Copy this template to a private location. Publish only a reviewed summary.

| Release information | Entry |
| --- | --- |
| Date and version | |
| Previous working revision | |
| Issue or change | |
| User-visible result | |
| Settings, dependencies or data changes | |
| Privacy or permission impact | |
| Known limitations | |

## Checks

| Check | Before | After |
| --- | --- | --- |
| Offline passed / total | | |
| Role changed, exact model revision and quantization | | |
| Runtime, projector, context and GPU settings | | |
| Test pack revision and pending cases | | |
| Median warm seconds to first text | | |
| Switch time and total workflow time | | |
| Model restore and offline restart | | |
| Draft, source, theme and project isolation | | |
| Correct results / total | | |
| Seconds to finish from cold | | |
| Median seconds of three warm runs | | |
| Peak dedicated GPU memory in GB | | |
| Approval and cancellation | | |
| Phone or ComfyUI if affected | | |

Mark untested checks pending. Record the last working configuration ID and the scope of any shared runtime change. Keep machine-specific paths private.

## Learning check

Use only comparable tasks and show both counts and totals. Keep synthetic tests separate from observed work. Use **Pending** where no follow-up exists.

| Measure | Before | After |
| --- | --- | --- |
| Task type, period and rule revision | | |
| Correct first attempts / checked attempts | | |
| Repeat errors / comparable first attempts | | |
| Correct after repair / checked attempts | | |
| Unknown, skipped or unnecessary refusals | | |
| Owner corrections and extra wait | | |
| Fresh variants and unseen controls passed / total | | |
| Reversion, deletion and project isolation checks | | |

Describe the independent check, what changed and any unresolved failure. Record a rollback reference and the reason to keep or retire the rule. See [learning plan](LEARNING.md).

## Decision

- [ ] Ship
- [ ] Hold for investigation
- [ ] Revert

Record the reason, backup status, rollback steps and how to verify recovery. Exclude credentials, private images and user content.
