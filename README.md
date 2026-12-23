# Relay PC

A personal Windows assistant that uses local AI models to answer questions, review documents and prepare PC actions for approval.

**Relay 1.0** · Windows · Local inference with LM Studio

[Roadmap](docs/PLAN.md) · [Model downloads](docs/LOCAL_STACK.md) · [Model upgrades](docs/MODEL_UPGRADES.md) · [Learning plan](docs/LEARNING.md) · [App connections](docs/APPS.md) · [Interface](docs/WORKSPACE.md) · [Tests](docs/EVALUATION.md) · [Recovery](docs/RELEASES.md)

Start by cloning this repository in [GitHub Desktop](https://github.com/apps/desktop). Open `FIRST_SESSION.html` from the local project folder to use the interactive checklist. The original guide in `START_HERE.html` covers optional phone access.

**[Start with issue #1](https://github.com/dr3whop/Relay-PC/issues/1)** · Verify the existing app and test one screenshot directly in LM Studio. [Image input in Relay](https://github.com/dr3whop/Relay-PC/issues/3) is planned for 1.1.

## The 2.0 goal

Aim for one private workspace for conversations, images, checked calculations, cited local research, voice and editable deliverables. Run inference and storage on the desktop. Build offline checks first. The proposed [Full Access mode](https://github.com/dr3whop/Relay-PC/issues/19) runs requested operations without repeated approval prompts for the owner. The current 1.0 app retains its original review behavior. Access to a live online account would be a separate, optional connection. The [development plan](docs/PLAN.md) distinguishes these targets from the current version.

## What works today

| Feature | Status |
| --- | --- |
| Chat and Agent mode | Each can have a different local model. One model handles each job. |
| Documents | Read text, CSV, PDF and Office content. Draft documents and spreadsheets for review. |
| PC actions | Inspect status, calculate, propose approved file writes and launch a few selected apps. |
| Tasks and memory | Local history, notes and scheduled work. The PC and Relay need to be running to process jobs. |
| Phone | Optional private access to Relay over Tailscale Serve with pairing. |
| Image generation | Submit an approved workflow to a local ComfyUI queue. Check completion in ComfyUI. |
| Image recognition | Test directly in LM Studio today. Image uploads in Relay are planned. |
| Automatic multi-model review | Planned after the image test. |

## First run

1. If Relay has been used, stop it and privately back up both the current app folder and `%LOCALAPPDATA%\RelayPC`. The new folder uses the same Windows data. Compare any local edits before choosing the working copy.
2. Use [64-bit Python 3.11 or newer](https://www.python.org/downloads/windows/) and [LM Studio for Windows](https://lmstudio.ai/download?os=windows). Start the local model server on `127.0.0.1:1234`. Leave network sharing off.
3. Run `Start.cmd` under a normal Windows account. It installs missing packages from PyPI in `.venv` on first use. Keep the window open. Unlock [Relay](http://127.0.0.1:8765/) with the code shown in that window.
4. In Settings, refresh the model list, select the model and save. Test chat. Try **Run a PC task → Calculator** and decline the proposal. The calculator should stay closed.
5. Run `Check.cmd` in the same folder for a private report in `local-reports`. Open the newest Markdown file in Notepad. The checks use temporary files and simulated model calls. Run these after any change, even if the real model is unavailable.

## How it fits together

The browser talks to Relay on port 8765. Relay sends one selected model a request through LM Studio on port 1234. Relay keeps its working data in SQLite and local folders. ComfyUI on port 8188 is optional. GitHub tracks the source history. Your PC runs the app and model.

| File | Responsibility |
| --- | --- |
| `relay.py` | Local server, jobs, sessions, approval and history |
| `model.py` | LM Studio requests, streamed responses and tool calls |
| `desk.py` and `status.py` | Local documents, supported actions and machine status |
| `web/` | Browser interface |
| `test_relay.py` | Offline tests using simulated services |
| `tools/patch_report.py` | Optional local test report |

## Project management

- [Live issue tracker](https://github.com/dr3whop/Relay-PC/issues) · Open each task to record progress and review the checks.
- [Development plan and model downloads](docs/PLAN.md)
- [Cloning, backups and recovery](docs/RELEASES.md)
- [Change history](CHANGELOG.md) and [patch report template](docs/PATCH_TEMPLATE.md)

Keep personal data, models and tokens outside Git. The included `.gitignore` lists the files intended for version control. Review every change before publishing. The original [Lucide attribution](Lucide-LICENSE.txt) covers the icons.
