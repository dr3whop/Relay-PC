# Relay PC

<img src="web/ridge.svg" alt="Relay mountain landscape" width="100%">

**Relay is a local AI assistant for Windows.** Chat in your browser, dictate a request, paste a screenshot or ask Agent to work with files. Desktop mode can read the screen, switch windows, click and type in your signed-in Windows session. Use **Stop** to interrupt a task.

**Windows build · December 23, 2026** | [What changed](docs/WINDOWS_BUILD.md) · [Measure a local model](docs/MEASURE.md) · [Prepare an offline kit](docs/OFFLINE.md)

[Latest update](docs/STATUS.md) · [What’s planned](docs/PLAN.md) · [Follow development](https://github.com/dr3whop/Relay-PC/issues) · [Change history](CHANGELOG.md)

## Start here

| I want to… | Where to go |
| --- | --- |
| Understand Relay in two minutes | [What works and what comes next](docs/STATUS.md) |
| See the proposed interface | [Two interactive examples](docs/WORKSPACE.md#try-the-designs) with sample data, no model required |
| Start or resume development | Open the updated local project and say **“Get to work on Relay.”** See [the current checkpoint](docs/STATUS.md#implementation-checkpoint) and [project instructions](AGENTS.md#start-or-resume-implementation). |
| Try it on Windows | [Setup and recovery](docs/RELEASES.md) · [Downloads and requirements](docs/RESOURCES.md) · [Example files](docs/samples/README.md) |
| See how each feature will work | [Build guide for all 22 issues](docs/BUILD.md) · [First changes in detail](docs/FIRST_BUILD.md) |
| Report a problem or propose a change | [Open an issue](https://github.com/dr3whop/Relay-PC/issues/new/choose) · [How to contribute](CONTRIBUTING.md) |

## What can I try?

Choose **Settings → Review depth**. Standard checks supported Chat and Agent answers automatically. Try “Give exactly 3 bullet points about layer height.” Deep adds one local review for plain text. [See how checks and project reminders work](docs/WORKSPACE.md#review-a-draft-locally).

On your Windows PC, open **Personal → Talk with Relay** and allow the microphone. When you see **Listening**, ask a question out loud. You can start without typing or choosing a window. For hands-free tasks, turn on **Allow desktop actions for this conversation** and say “Open Firefox.” This lets Relay see and control the entire desktop until you turn it off or end the conversation. Say **“stop”**, press **Esc** or choose **End** to close the conversation and stop its work. [See voice controls and privacy](docs/LIVE_DESKTOP.md#talk-with-relay).

With a local vision model loaded, choose **Personal → Live Desktop** and select **Entire desktop** or a single window. Try **Guide me** with “Show me the middle of Notepad’s editing area.” For a task with input, choose the scope again and review **Act for me**. You can move the mouse. A click, scroll or keypress stops the Live Desktop task. Use **Esc**, **Stop** or **Ctrl+Shift+F8** to interrupt automatic control. Read the [Windows controls and limits](docs/LIVE_UI.md) or [try a separate preview](docs/LIVE_DESKTOP.md#try-the-preview).

To copy a label or table, start a fresh Chat on the PC. Attach one image and choose **Read exact text**. Review the prompt and send it. Check important numbers against the original. See [Qwen and Muse Glimmer on this PC](docs/VISION_TRIALS.md#windows-results).

Attach the [sample spreadsheet](docs/samples/print-log.xlsx) and ask **“Which part used the most extra filament?”** The answer should point to the parts tray, 306 grams used against a 240 gram plan. Check the answer against the source. The [example guide](docs/samples/README.md) also has an image with a hidden digit to test uncertainty.

For a verified copy on the PC, start a fresh Chat, attach that workbook alone and select **Calculate print log differences**. Review the request, then send it. Relay saves a separate workbook in Relay Files and checks the result. The original stays unchanged. Use **Settings → Verified workbook copies** to turn this off.

See the [Windows release candidate](docs/RELEASE_CANDIDATE.md) for test coverage, setup, recovery and remaining checks.

| Available in source | Scope |
| --- | --- |
| Projects, linked conversations, dictation, profiles and model comparisons | Separate project sources and preferences. Keep or restore earlier models. |
| Chat and Agent image input, selected video frames, evidence links, charts and editable results | Check saved copies against the original. Supported print-log layouts have additional arithmetic checks. |
| Per-chat permissions, Live Desktop guidance and scheduling | Desktop requires the normal Windows session. Supported recurring reports can catch up when Relay reopens. |
| Optional local ComfyUI, phone pairing and a GitHub issue reader | A separate account configuration is required for online issue reads. These connections stay disabled in disconnected mode. |

## First run on Windows

1. Stop any old copy and [back up your app and data](docs/RELEASES.md#back-up-and-recover). All copies use the same Windows data folder.
2. Clone this repository in [GitHub Desktop](https://github.com/apps/desktop). Open [FIRST_SESSION.html](FIRST_SESSION.html) **from the cloned folder**. See [START_HERE.html](START_HERE.html) for the feature guide.
3. Have 64-bit Python 3.11+ and [LM Studio](https://lmstudio.ai/download?os=windows) ready. Start with [one model](docs/RESOURCES.md#first-session). Start its local server at `127.0.0.1:1234` with network sharing off.
4. Run `Start.cmd` as a regular user. Keep its window open. First setup downloads packages from PyPI. Unlock [Relay on this PC](http://127.0.0.1:8765/) using the displayed code. In Settings refresh, choose the model explicitly and save.
5. For everyday use with Qwen3.5 9B, save it under **Chat & documents** before using `Start with Qwen.cmd`. The launcher otherwise targets the older Qwen4 35B setup. Use `Start.cmd` for other models.
6. Run `Check.cmd` with Node.js available for the browser code tests. Read the private report in `local-reports`. Test chat, decline a Calculator launch and try the two images in separate conversations. [Record the result](docs/MEASURE.md).

Normal setup downloads missing packages and models require separate installation. For a prepared kit use `Start.cmd --check-offline`, then `Start.cmd --offline`. Full network isolation still needs independent testing. **This repository is public.** Keep private data, raw reports, credentials and weights outside Git. [Privacy and recovery](docs/RELEASES.md#what-belongs-where).

## Follow updates

Use **Watch → Custom → Releases** for published builds. Add **Issues** and **Pull requests** for work in progress. [Check the latest status](docs/STATUS.md), [see merged changes](https://github.com/dr3whop/Relay-PC/commits/main/) or [view releases](https://github.com/dr3whop/Relay-PC/releases). Published releases have their own notes and validation results.

[All guides](docs/README.md) · [Development standards](CONTRIBUTING.md) · [GitHub notification settings](https://docs.github.com/en/subscriptions-and-notifications/get-started/configuring-notifications)
