# Relay PC

<img src="web/ridge.svg" alt="Relay mountain landscape" width="100%">

**Relay is a local AI assistant for Windows. Full PC control is a core goal.** The plan is for Relay to read the screen, operate apps and browser tabs, use the mouse and keyboard, and manage files across a complete task. The signed-in owner gives one instruction and can stop the task at any time.

**What works in 1.0** · Relay can read supported files, check PC status and prepare file writes or launches of Notepad, Calculator and the Relay Files folder. Writes and launches still require review. [Full desktop control](docs/APPS.md#full-pc-control) and [automatic owner actions](https://github.com/dr3whop/Relay-PC/issues/19) are planned. Relay runs through a browser with LM Studio on the PC.

**Project status · December 23, 2026** | 1.0 source available | 11 simulated checks passed | Windows and GPU checks pending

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

Attach the [sample spreadsheet](docs/samples/print-log.xlsx) and ask **“Which part used the most extra filament?”** The answer should point to the parts tray, 306 grams used against a 240 gram plan. Check the answer against the source. The [example guide](docs/samples/README.md) also has an image with a hidden digit to test uncertainty.

| In the 1.0 code | Planned and still under development |
| --- | --- |
| Local chat, model selection, notes and history | Personal projects, searchable memory and automatic model comparison |
| Document previews, table summaries, calculations and draft exports | Image input in Relay, evidence links, charts and editable results |
| Review before supported writes and launches, one-time scheduling | Owner Full Access, multi-step tasks, recurring jobs and recovery |
| Queue a local ComfyUI workflow and optionally pair a phone | Confirm generated outputs, voice, more app connections and learning from verified results |

## First run on Windows

1. Stop any old copy and [back up your app and data](docs/RELEASES.md#back-up-and-recover). All copies use the same Windows data folder.
2. Clone this private repository in [GitHub Desktop](https://github.com/apps/desktop). Open [FIRST_SESSION.html](FIRST_SESSION.html) **from the cloned folder**. GitHub displays HTML as source.
3. Have 64-bit Python 3.11+ and [LM Studio](https://lmstudio.ai/download?os=windows) ready. Start with [one model](docs/RESOURCES.md#first-session). Start its local server at `127.0.0.1:1234` with network sharing off.
4. Run `Start.cmd` as a regular user. Keep its window open. First setup downloads packages from PyPI. Unlock [Relay on this PC](http://127.0.0.1:8765/) using the displayed code. In Settings refresh, choose the model explicitly and save.
5. Run `Check.cmd` and read the private report in `local-reports`. Test chat, decline a Calculator launch and test the two images in **LM Studio**. [Record the result](docs/FIRST_BUILD.md#baseline).

Local inference is the design goal. Initial package and model downloads use the internet. Strict offline operation requires separate testing. Keep private data, raw reports, credentials and weights outside Git. [Privacy and recovery](docs/RELEASES.md#what-belongs-where).

## Follow updates

With repository access, use **Watch → Custom → Releases** for published builds. Add **Issues** and **Pull requests** for work in progress. [Check the latest status](docs/STATUS.md), [see merged changes](https://github.com/dr3whop/Relay-PC/commits/main/) or [view releases](https://github.com/dr3whop/Relay-PC/releases). The version in this README describes the source. Published releases have their own notes and validation results.

[All guides](docs/README.md) · [Development standards](CONTRIBUTING.md) · [GitHub notification settings](https://docs.github.com/en/subscriptions-and-notifications/get-started/configuring-notifications)
