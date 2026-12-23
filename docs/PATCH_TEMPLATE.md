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

## Decision

- [ ] Ship
- [ ] Hold for investigation
- [ ] Revert

Record the reason, backup status, rollback steps and how to verify recovery. Exclude credentials, private images and user content.
