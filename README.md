# Relay PC

<img src="web/ridge.svg" alt="Relay mountain landscape" width="100%">

**Relay is a Windows assistant that runs AI models on your PC through LM Studio.** Type or speak in a browser. Ask Relay to check a spreadsheet, turn research into a Word draft or show you where to click in a Windows app.

[Windows setup](#first-run-on-windows) · [Try a sample](#check-a-spreadsheet) · [Talk and desktop controls](#talk-with-relay) · [In development](#development-build-only) · [Change history](CHANGELOG.md)

**Latest on GitHub · December 24, 2026**

Personal chats now start in Auto. Pop Talk into a separate window, choose a voice or turn search results into a paper. You can also animate a chat image and remove saved media from Files. See the [Windows test results and remaining checks](docs/STATUS.md#implementation-checkpoint).

## First run on Windows

**Upgrading?** Finish any jobs, stop Relay and [back up the app and private data](docs/RELEASES.md#back-up-and-recover) first. Copies share the same Windows profile.

1. **Get the source.** [Clone Relay with GitHub Desktop](docs/RELEASES.md#start-from-the-repository) and open [FIRST_SESSION.html](FIRST_SESSION.html) from the cloned folder.
2. **Start a model.** Install or reuse 64-bit Python 3.11+ and [LM Studio](https://lmstudio.ai/download?os=windows). Load [one model](docs/RESOURCES.md#first-session), start the local server at `127.0.0.1:1234` and leave network sharing off. Model weights are separate downloads.
3. **Open Relay.** Run `Start.cmd` as a regular user. First setup downloads Python packages from PyPI. Keep the window open and enter the displayed code at [Relay on this PC](http://127.0.0.1:8765/).
4. **Choose the model.** In **Settings**, click **Refresh**, select the loaded model under **Chat & documents** and click **Save model selection**. If the list is empty, [check the server and port](docs/FIRST_BUILD.md#baseline).

Use `Start.cmd` for most setups. The optional `Start with Qwen.cmd` shortcut targets Qwen4 35B unless the saved model ID is `qwen3.5-9b`.

## Check a spreadsheet

Start a fresh **Chat** in **Personal** and attach only the [sample print log](docs/samples/print-log.xlsx). Ask **“Which part used the most extra filament? Show the cells and the math.”**

The **parts tray** used 306 g against a 240 g plan. On the **Report** sheet, subtract `B3` from `C3` to get **66 g**. That accounts for 73.3% of the 90 g overrun across all three parts.

To save a checked copy, enable **Settings → Verified workbook copies**. In a fresh Chat, attach the workbook alone, select **Calculate print log differences**, review the request and send it. Open the new workbook in **Files**. Check for 12, 66 and 12 g. The original stays unchanged. [More samples and answer keys](docs/samples/README.md)

## From a question to a Word draft

Start a new **Personal → Auto** chat without attachments. Describe the result you want. Relay chooses a tool and can use a larger local model for complex requests. Check the activity log to see which model ran. To pick a tool yourself, open **Auto → Choose a tool for this chat**.

Try these requests in the same conversation, waiting for each answer.

| Ask | What to check |
| --- | --- |
| “Look up the planet Mars and summarize it.” | Read the summary and open a source link. The summary uses search snippets. Check the full article yourself. |
| “Can you pull up a wiki article of it?” | Check that the link points to Mars. If the topic is unclear, name it again. |
| “Write the paper.” | If Talk asks for confirmation, say “Yes, please” within two minutes. Open the Word draft and check the claims against its source. |

**Public search sends the query to Bing or Wikipedia.** Keep private details out of searches. For private material, choose manual Chat and attach local files. [Research and writing controls](docs/LIVE_DESKTOP.md#ask-for-research-and-use-images)

## Talk with Relay

For English speech recognition, put [ggml-small.en-q5_1.bin](https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-small.en-q5_1.bin) in the cloned folder’s `AI Model` directory. Refresh Relay on the PC. Open **Personal → Talk with Relay**, allow the microphone and wait for **Listening**. You can ask questions with desktop access off.

- **Pop out** moves Talk to a separate window. Keep the original tab open. **Dock** brings the conversation back.
- Use the gear to choose a voice or change how long Relay waits during a pause. Try “Talk slower.” Uncheck **Voice on** for text replies while the microphone keeps listening.
- **Pause** silences the microphone and playback. Submitted tasks continue. **Esc** ends Talk and stops its work. [Voice controls and privacy](docs/LIVE_DESKTOP.md#start-a-conversation)

## Guide or control the desktop

For one task, choose **Personal → Live Desktop** with a local vision model loaded. Select a single window, choose **Guide me** and ask “Show me the middle of Notepad’s editing area.” Relay points without typing. **Act for me** allows clicks and typing in the selected scope. **Entire desktop** also allows switching apps.

In standalone Talk, **Allow desktop actions for this conversation** gives access to the entire desktop until revoked or the conversation ends. Close sensitive windows first. During Live Desktop, a click, scroll or keypress stops the task. Use **Stop** or **Ctrl+Shift+F8** to interrupt automatic control. Press **Esc** to end Talk too. Check what the app already received before retrying. [Stop controls and limits](docs/LIVE_UI.md)

## More to try

| Goal | Start here |
| --- | --- |
| Work with local files | In Personal, use **Agent → File access** to grant a folder for the chat. Enable edits only if you want Relay to change files. Open [START_HERE.html](START_HERE.html) locally for file and phone setup. |
| Work on a project | [Keep files, notes and chats separate](docs/WORKSPACE.md#keep-projects-separate). Search selected files in the [Library](docs/WORKSPACE.md#search-a-project-library) and reopen the source passage. |
| Review an answer | Use [Settings → Review depth](docs/WORKSPACE.md#review-a-draft-locally). **Edit draft** lets you compare revisions and save eligible answers as Word or PowerPoint copies. |
| Read a screenshot | Attach one image in a fresh Chat and choose **Read exact text**. Check numbers against the original. [Vision examples](docs/VISION_TRIALS.md#windows-results) |
| Create or remove media | With local ComfyUI, [animate a chat image](docs/LIVE_DESKTOP.md#ask-for-research-and-use-images) for 5 or 10 seconds. In Personal **Files**, **Delete permanently** removes the selected image or MP4 copy from Relay. |
| Repeat a report | [Schedule a Chat or print-log workbook](docs/WORKSPACE.md#project-profiles-and-schedules). The PC must be awake and Relay running. **Catch up once** handles the latest missed run. |
| Connect local data | [Inspect a Git branch or import a read-only mail or calendar snapshot](docs/APPS.md#available-in-settings--connections). The optional [GitHub issue reader](docs/GITHUB_READER.md) needs separate setup. Live sign-in remains untested. |

## Development build only

**These features are being tested in a separate Windows checkout. They are unavailable on GitHub’s `main` branch as of December 24, 2026.**

- **Research and follow-ups.** Relay can read public pages, label page excerpts separately from search previews, remember a subject through pauses and reuse sources for a paper, slides or spreadsheet. You can change the requested output while research runs.
- **Talk.** Updates address numbers skipped in spoken replies, opening a named website and keeping Talk open when you decline a writing offer.
- **Code with Relay.** Give a chat access to a trusted local Git folder, try Python changes against selected tests in a copy and review the diff before saving. You handle commits and pushes.
- **Improve Relay.** A count beside **Memory** shows pending suggestions. Review the proposed source changes and explanation before authorizing tests and installation. Approved code runs with your Windows account’s access.

## Offline use and verification

Normal setup, public searches, online images and optional downloads can use the network. For the restricted profile, [prepare a private kit](docs/OFFLINE.md), run `.\Start.cmd --check-offline` and proceed with `.\Start.cmd --offline` only after it passes. Standalone Talk and online services are unavailable there. The [disconnected Windows trial](docs/DISCONNECTED.md) recorded no external connection attempts from the isolated processes. Its scope excluded the browser and interactive desktop.

Run `Check.cmd` after setup with Node.js available. Keep `local-reports`, private files, credentials and weights out of this public repository. [Measure a real model](docs/MEASURE.md) separately. The [release candidate](docs/RELEASE_CANDIDATE.md) identifies the exact revision tested.

## Follow updates

To resume development, start with the [project instructions](AGENTS.md#start-or-resume-implementation) and [current checkpoint](docs/STATUS.md#implementation-checkpoint). For a walkthrough with sample data, explore the [interface prototypes](docs/WORKSPACE.md#try-the-designs).

[All guides](docs/README.md) · [Roadmap](docs/PLAN.md) · [Build guide](docs/BUILD.md) · [Contributing](CONTRIBUTING.md) · [Report an issue](https://github.com/dr3whop/Relay-PC/issues/new/choose)

Choose **Watch → Custom → Releases** for [published builds](https://github.com/dr3whop/Relay-PC/releases). Follow [merged changes](https://github.com/dr3whop/Relay-PC/commits/main/) for work between releases.
