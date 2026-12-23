# Relay update · December 23, 2026

[Start here](../README.md) · [Roadmap](PLAN.md) · [Build guide](BUILD.md) · [Changelog](../CHANGELOG.md)

Relay is a Windows assistant that uses a model on the computer. Full PC control is a core goal. The owner should be able to give one instruction across windows, apps and files, see progress and stop at any point. For example, check a spreadsheet, explain a discrepancy, save a separate copy and open the verified result.

## Where things stand

| State | Evidence |
| --- | --- |
| Available in source | The 1.0 client, local server, LM Studio client, document tools, task queue, review step, Windows launchers and simulated checks. |
| Checked in a development environment | On the [audited revision](https://github.com/dr3whop/Relay-PC/commit/a412bf44704b36ee1d4fd2aae307b272b7f4c9b9), the existing 11 tests passed on Linux with Python 3.12.16. These use simulated services. The CSV and XLSX samples returned identical totals in the existing reader. |
| Ready to try | [First-session checklist](../FIRST_SESSION.html), [two design previews](WORKSPACE.md#try-the-designs) and [four example inputs](samples/README.md). Open HTML files from a local clone. |
| Waiting for the PC | First Windows boot, real chat and vision quality, dedicated GPU usage, installed runtime, driver, account permissions and operation with networking blocked. |
| Design only | [Full PC control](APPS.md#full-pc-control) including mouse, keyboard, screen and browser interaction, automatic action sequences, image input inside Relay, personal profiles, verified learning, app connections beyond the current tools, model swaps and rollback. |

## Implementation checkpoint

**Ready for the first Windows session.** Start with [issue #1](https://github.com/dr3whop/Relay-PC/issues/1). No Windows installation or live hardware test is recorded here yet.

- **Next action** · Check the existing working copy, preserve local changes, identify running jobs and verify the [backup](RELEASES.md#back-up-and-recover) before starting Relay. Then check installed tools and model files.
- **First proof** · Follow [the baseline](FIRST_BUILD.md#baseline). Run the original simulations in the Windows app environment, test real chat in Relay, then try the covered and clear [images](samples/README.md) separately in LM Studio. Record first answers, timing and peak observed GPU memory privately.
- **Next code change** · Start [patch 1](FIRST_BUILD.md#patch-1--test-reporting) for #2 and #15. This work can proceed in a development checkout if Windows testing is pending. Continue with offline readiness, then the [owner workflow](FIRST_BUILD.md#owner-workflow) for #19 and #17.
- **First complete owner task** · Check a spreadsheet, create and reopen one verified copy, then open it without repeated Relay prompts. Test Stop and a restart without duplicate effects. Expand into [full PC control](APPS.md#full-pc-control).

Replace this checkpoint as work advances. Record the date, branch and tested revision, issue, verified outcome, pending checks, any unfinished action and the exact next step. Keep [the changelog](../CHANGELOG.md) for history.

## Next three results to look for

1. **A measured baseline** · [#1](https://github.com/dr3whop/Relay-PC/issues/1). Answer a text question and two image questions. Record accuracy, delay and observed GPU memory. A hidden digit must remain unknown.
2. **A dependable test report** · [#2](https://github.com/dr3whop/Relay-PC/issues/2) and [#15](https://github.com/dr3whop/Relay-PC/issues/15). Catch missing tests. Separate simulations from real hardware measurements. Prepare the offline installation test in parallel.
3. **A complete owner task** · [#19](https://github.com/dr3whop/Relay-PC/issues/19) and [#17](https://github.com/dr3whop/Relay-PC/issues/17). Preserve the original, verify the result and avoid duplicate work on retry. First separate desktop and phone authority.

## Get updates

- **Occasional updates** · Open [Relay-PC](https://github.com/dr3whop/Relay-PC), choose **Watch → Custom → Releases** and save. A release notification requires a published release.
- **Follow development** · Also select Issues and Pull requests, or subscribe on a specific issue. See [commits](https://github.com/dr3whop/Relay-PC/commits/main/) for individual edits. Editing this page alone does not send a release notification.
- **Update your copy** · Read the [change history](../CHANGELOG.md) and [backup instructions](RELEASES.md), then fetch and pull in GitHub Desktop. Preserve local edits. An update never requires posting your private report.

## Sharing

The [repository link](https://github.com/dr3whop/Relay-PC) requires access. This private repository belongs to a personal account. [GitHub gives collaborators write access](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/repository-access-and-collaboration/permission-levels-for-a-personal-account-repository). For a reader who only wants an overview, share a dated, reviewed copy of the summary. Keep the data directory, reports and credentials private.

For maintainers, refresh this page after a material change. Date it, name the proof, carry forward anything untested and identify the next decision. Archive previous outcomes in the changelog.
