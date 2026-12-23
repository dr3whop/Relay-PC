# Relay on Windows · December 23, 2026

[Start here](../README.md) · [Windows implementation](WINDOWS_BUILD.md) · [Roadmap](PLAN.md) · [Change history](../CHANGELOG.md)

## What works today

Use Chat or Agent to read an image, link related conversations or work with attached files. Dictation works in the prompt and steering controls. Desktop mode can operate Windows in the signed-in session. Review the selected scope before enabling full desktop access.

| Try this | What to look for |
| --- | --- |
| Open Settings → Results on this PC after [measuring models](MEASURE.md) | Compare sample scores and three warm timings. Restore a previous model for one role. |
| Attach the [example print log](samples/print-log.xlsx) to a new Chat | Choose **Calculate print log differences** and send the request. Relay checks the copy before opening it. |
| Ask what share of the total extra grams came from the parts tray | The source rows give 66 of 90 g, or 73.3%. The tray itself went 27.5% over its own plan. |
| Pair another browser | It starts with its own workspace. Previous chats, files and notes remain accessible on the PC. |

## Implementation checkpoint

**Offline verification branch, based on [22e4a40](https://github.com/dr3whop/Relay-PC/commit/22e4a40f9fd3d9baa87c7614242fa4a5c6eb6b5a).** The first Windows changes are described in the [build notes](WINDOWS_BUILD.md). The remaining roadmap covers multiple releases.

- **Baseline and checks · #1, #2, #15.** The original 11 simulations passed on Windows. The preserved Windows client passed 286. The expanded suite passed 334 Python and 56 JavaScript checks. The dependency check passed. Live evidence is kept separately.
- **Local models · #20.** One Qwen3.5 9B instance handled Chat, Agent and images. The tested setup matched all eight sample signals and both direct vision checks. It kept the covered digit unknown. Cold and warm runs of three representative tasks are recorded privately. Role restore worked on a separate profile copy.
- **Files and apps · #6, #11, #17, #19.** Two migration runs preserved the existing jobs and remembered desktop access. Excel opened the verified synthetic workbook. Stop before saving produced no file. Retrying the original request after restart made no duplicate. A live desktop exercise recovered from a simulated capture error on a practice window.
- **Offline · #9.** The staged kit passed checks. Local chat, vision, calculation and document creation worked using the separate environment. The Relay process made only loopback connections during the observed smoke test. The model service and other processes still need an independent disconnected test.
- **Calculation checks · #22.** On six extra percentage questions, four original answers were correct. A checked, read-only calculation answered all six correctly. Automatic learning remains planned.

### Next implementation step

The launcher checks and both [missing-asset trials](OFFLINE.md#verification-and-remaining-work) passed on Windows. Complete [case 20](EVALUATION.md) in an isolated Windows environment with external traffic blocked. Start from the staged kit and log attempted connections for Relay and the model service. Preserve normal networking on the working PC. Then test switching Vision with a draft open, persistence after a restart and recovery with no repeated action. Continue the source and project work in the [build order](BUILD.md#dependency-order).

## Updates

Follow [commits](https://github.com/dr3whop/Relay-PC/commits/main/) and [issues](https://github.com/dr3whop/Relay-PC/issues). For release announcements use **Watch → Custom → Releases** on [GitHub](https://github.com/dr3whop/Relay-PC). Read the [backup guide](RELEASES.md#back-up-and-recover) before updating.

The repository is public. Keep personal files, reports, local measurements, credentials and database copies outside Git.
