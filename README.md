# Relay PC

![Relay PC mountain mark over a forest-green ridgeline](docs/previews/relay-readme-hero.svg)

**Chat with a model on your Windows PC, check the evidence in your files, and turn the results into editable Word, Excel, or PowerPoint files.** Relay uses LM Studio for local inference and keeps work organized in browser-based workspaces.

[**Download Windows installer (v1.0.0)**](https://github.com/dr3whop/Relay-PC/releases/tag/v1.0.0) · [Windows quick start](#first-run-on-windows) · [Try the sample](#check-a-spreadsheet) · [All guides](docs/README.md) · [Changelog](CHANGELOG.md)

> **Release status** · v1.0.0 is the published installer. This README also documents v1.1.0 development on `main`. See the [current checkpoint](docs/STATUS.md#implementation-checkpoint) for merged changes and their verification.

<a id="first-run-on-windows"></a>

## First run on Windows · Setup

- **Published v1.0.0.** On 64-bit Windows 10 or 11, install 64-bit Python 3.11 or newer. Download `Relay-Setup-v1.0.0.exe` from the [release page](https://github.com/dr3whop/Relay-PC/releases/tag/v1.0.0), verify it against the supplied SHA-256 file, and run Setup as a regular user. Setup uses PyPI. The installer is unsigned.
- **Development (`main`).** Follow the [source checkout guide](docs/RELEASES.md#start-from-the-repository) and use 64-bit Python 3.11 or newer. The [v1.1.0 installer build recipe](docs/BUILD.md#self-contained-windows-setup) bundles Python and the wheel cache for fresh installs.

1. **Load a local model.** Install [LM Studio](https://lmstudio.ai/download?os=windows), load [a model that fits your PC](docs/RESOURCES.md#first-session), and start its local server at `127.0.0.1:1234` with network sharing off. Model weights are a separate download.
2. **Launch and unlock.** Open the **Relay** shortcut or double-click **Start Relay.cmd**. On `main`, use **Show connection code** from the Relay system tray or Spotlight and paste the code into the browser. On v1.0.0, follow the launcher’s connection-code prompt. If the browser does not open, visit [Relay on this PC](http://127.0.0.1:8765/).
3. **Try Chat.** Keep **Auto** on and send a question. For a fresh Core Base checkout, run [Setup Relay.cmd](tools/installer/Setup%20Relay.cmd) and choose **Start setup** after unlocking. If Qwen4 35B Ora is already downloaded, **Start with Qwen.cmd** can start LM Studio’s local server and load it.

To switch models on `main`, open **Settings → Advanced → Models & Reasoning**, pick a loaded model, and choose **Calibrate & Verify Model**.

Before upgrading, finish any jobs, stop Relay, and [back up the app and private data](docs/RELEASES.md#back-up-and-recover). Multiple copies use the same Windows profile. [First-session checklist (FIRST_SESSION.html)](FIRST_SESSION.html) · [Setup and troubleshooting](START_HERE.html)

![Relay Today with the desktop navigation, prompt composer, and activity cards](docs/previews/relay-dev-today.png)

*The Today page in Edge on Windows, captured from development build `b064b40` in a clean test profile.*

## Capabilities at a glance

| Workflow on `main` | What you can do and what it needs |
| --- | --- |
| **Chat and Library** | Ask a loaded LM Studio model about an attachment or search indexed passages. Semantic Library search needs optional local dependencies. |
| **Research and Office** | Review source excerpts and export cited Word briefs, PowerPoint decks, and checked Excel workbooks. Public lookups need network access. Review sources and approve saves where requested. |
| **Windows desktop and code** | Review a desktop task or propose an edit to a Python file in a local Git project. Use Personal on the PC, grant access, and review actions and diffs. [Desktop guide](docs/LIVE_DESKTOP.md) |
| **Phone Quick-Remote** | Pair a browser with its own chats and files. Keep Relay running on the PC and configure private Tailscale. The Safari matrix covers emulated devices. Full physical iPhone acceptance remains pending. [Pair an iPhone](START_HERE.html#pair-an-iphone) · [Compatibility](docs/MOBILE_COMPATIBILITY.md) |
| **Maker, voice, and media** | Inspect 3D files, use local speech or OCR, or create stills, clips, and original audio. Enable the relevant [Feature Pack](#core-base-and-feature-packs) and install the required runtimes and models. The live ComfyUI and ACE Music retest requires compatible services. [Known issues](docs/KNOWN_ISSUES_V1.md) |

Model inference runs on the PC. Public research, updates, and optional setup can use the network. A [restricted offline profile](docs/OFFLINE.md) uses a separately staged and checked kit. [Permissions and integrations](docs/APPS.md)

## Check a spreadsheet

![Workflow diagram showing the sample workbook attached in Personal Auto Chat, Report cells B3 and C3 compared, and the 66 gram result](docs/previews/relay-print-log-workflow.svg)

*Workflow diagram using the bundled sample data.*

Open a new **Chat** in **Personal**, leave **Auto** on and attach only the [sample print log](docs/samples/print-log.xlsx). Ask **“Which part used the most extra filament? Show the cells and the math.”**

The **parts tray** used 306 g against a 240 g plan. On the **Report** sheet, subtract `B3` from `C3` to get **66 g**. That accounts for 73.3% of the 90 g overrun across all three parts.

![Relay shows the checked print-log calculation in Canvas beside a Word document download](docs/previews/relay-dev-print-log-word.png)

*Relay exported a Word report from the bundled sample in Edge on development build `b064b40`. The report shows 90 g extra at $20/kg, or $1.80.*

For a workbook audit, ask for the formula and stored value separately. Replies cite the inspected sheet and cells, including where values could not be verified. Briefings from a small, complete literal print log use each part’s own planned weight for its percentage. In the same chat, ask follow-up questions about that workbook or an adjacent CSV by name for read-only checks. Ask for the original CSV when checking a saved workbook copy against it. For filtered totals, name the parts to include or exclude. Chat reports the combined planned, used and overage amounts with the retained source rows.

For a dated usage chart, attach one CSV with `Date,Part,Planned_g,Used_g` and ISO dates in Personal Auto. Ask for planned versus used totals, difference formulas, and a line chart of used grams by date. Review the separate workbook before saving.

To save a checked copy, make sure **Verified workbook copies** is enabled under **Settings → Advanced → Privacy & Connections**. In a fresh Chat, attach the workbook alone, select **Calculate print log differences**, review the request and send it. Open the new workbook in **Workspace → Files**. Check for **12 g, 66 g, and 12 g**. The original stays unchanged. [More samples and answer keys](docs/samples/README.md)

## What Relay can do

Send **Help** in Chat for a short overview of the current workspace. Ask about a specific workflow for instructions from the bundled guides. Documented features can require local setup or review.

Use Settings → Connections to set up Bambu LAN telemetry or Google Home through Home Assistant. Paired phones can check connection status. [Device setup](docs/APPS.md#device-setup)

Choose **Inspect 3D** on an STL or 3MF in Workspace to rotate it in Canvas, compare its dimensions with the P1S build volume, review an overhang estimate and plan first-generation AMS assignments. The original file stays available for download.

From **Quick actions → Quick Share**, a paired phone can send a link, photo, STL or 3MF to a Project Space allowed by the owner in PC Settings. Links can also go to the Windows clipboard with separate permission. Chat and media can wake locally configured services.

Open **Today** to see active tasks, recent outcomes and provider notices. Use **New chat** to start a request.

Open **Settings → Performance Lab** on the PC to measure fixed routing, chat, speech or video workloads when the required local service is ready. Lab runs yield to foreground work. Share a read-only result separately from Pair your phone.

Choose **Personalize** in Today to name the assistant and arrange the cards. Choose Work, Study, Maker or Home under **Reply style**. Appearance and Voice keep their own controls in Settings. Share appearance with a paired browser from **Pair your phone**.

Open **Memory → What improved** to see how Relay checked print-log numbers and citations. When local tests pass after repeated citation misses, Relay can guide the writer toward separate publishers. Pause or undo the guidance there.

Choose **Start print-log report** in Today to check planned and used grams from a CSV or XLSX already in this Workspace. Today shows verified steps on the PC or the paired browser that started the report. In a named Project Space on the PC, select **Save a separate checked workbook in this project** to export the source rows, checked totals and available material cost. Open the verified copy from the reply.

In Personal Chat, ask Relay to watch a Workspace file or tell you when the current print finishes. Choose **Review watch** and set its expiration and quiet hours. Find its notices in Today and manage it in Schedules.

Use **Schedules → Event reflexes** to watch Bambu print transitions and Home Assistant state changes. Review optional scenes from Activity on the PC. A paired phone can read the event notices.

In paired Chat, ask “Create a photo of a dog” to render a new image with the PC’s configured ComfyUI and Media pack, or “Find an existing public photo of a dog” for a credited Wikimedia result. Images saved from paired Chat stay in that device’s Workspace.

Start in **Chat**. Leave **Auto** on and describe what you need in your own words. Qwen4 35B Ora can handle semantic routing as Relay’s single resident model and choose a tool or plan several steps in order. Open **Workspace** to find your files, Library and saved work. Open **Settings** to check what is ready, connect a model or add tools.

- Ask Relay to check a spreadsheet or look up public information and show you the sources. Hand off the research to Relay’s local writer for a cited Word brief or a PowerPoint deck with presenter notes.
- Read scanned PDF attachments in Windows PC Chat with page references and save a Word report from the same scan. Review OCR estimates against the original. You can also index local documents in the Library or export a charted Excel workbook.
- **Chat and Talk.** Type a question, dictate it or hear a reply. The spoken preview can be shorter than the full reply on screen. **Read aloud** is still available.
- Work in a folder you grant, use Live Desktop vision to guide or assist an approved Windows task, or review a proposed edit to a local Git project with **Code with Relay**.
- Ask “Summarize my clipboard” or “Copy that to clipboard” in Personal Auto. Attach or index local HTML, or let Relay try Markdown if its usual Office or PDF reader finds no text. Approve any package that Relay needs to add to its own Python environment. [Optional tool setup](docs/BUILD.md#optional-local-tools)
- Add optional tools for 3D printing, voice, scanned documents, media or desktop control. Connect local ComfyUI for images and video and ACE Music for original audio. In Personal Auto, make a downloadable QR or barcode PNG, or read a code from an attached image. A Wi-Fi QR contains the details you supply. Attach an STL or 3MF to check its size and edges or save a verified repair as a separate STL. [Capability setup](#set-up-more-capabilities)
- Pair an iPhone Quick-Remote with the **Pair Phone** shortcut over private Tailscale. Keep Relay open on the PC. Each paired browser has its own chats and files. [Phone setup](START_HERE.html#pair-an-iphone)

Ask a question about Relay in Personal Chat or Auto, such as “Can I use Relay from my iPhone?” Relay looks up its bundled guides and uses your selected LM Studio model to answer. If the model is unavailable, it shows the matching excerpts.

## Capability overviews

Select **Help** in Chat or ask what Relay can do in the current workspace. The overview includes a link to the matching bundled guide section.

### Personal capability overview

- **Chat and Talk.** Ask questions, dictate, or read replies aloud with a configured local model.
- **Library and research.** Work with your files or check a spreadsheet. Public research needs a connection, and the local writer can turn sources into Office drafts.
- **Windows and devices.** Use a granted folder, review a Desktop task, or propose local Git edits in Code with Relay. Device integrations need setup and may require approval.
- **Media.** Use ComfyUI and other configured local services to make images, clips or audio.

Select **Help** in Chat or ask what Relay can do in the current workspace. The overview includes a link to the matching bundled guide section.

### Paired capability overview

- Chat and work with the files in this paired browser’s own Workspace. Foreground Talk requires microphone permission and local voice setup.
- Check public information when connected. Configured image creation and shared device features depend on PC setup and the owner’s grants.

### Project capability overview

- Chat about the files and sources in this Project Space. Use its Library to find saved passages.
- Keep project work and reply preferences together. Switch to Personal on the PC for Snippet Vault and PC controls.

### Offline capability overview

- Use a loaded offline model for Chat and work with files available in the offline profile.
- Check the offline setup guide for supported local workflows and required assets.


## Domain tools in Chat

Use Bambu Print Studio for slicer reports, CAD parts, filament checks, layouts and nozzle settings. ComfyUI and ACE Studio handles workflow review, audio mastering and combined productions. PC health handles telemetry, workbench photos and checks for an explicitly named private LAN device.

## Hardware tier

Relay detects hardware automatically. Open **Settings → Advanced → Models & Reasoning** to see the selected tier or apply an override. GPU headroom is checked before memory-intensive media tasks.

## Preview a Media Studio movie

For a Media Studio movie, choose **Play 15-second storyboard** when it appears. Follow the shot counter while Relay checks the full footage. Use the production receipt to check which audio stages completed and whether the MP4 contains generated music or narration.

## Choose a local model

Open **Settings → Advanced → Models & Reasoning**. To switch from Qwen4 35B Ora, load the candidate in LM Studio, select it under **Loaded model**, and choose **Calibrate & Verify Model**. Use **Start Relay.cmd** for your regular configuration or **Start with Qwen.cmd** for the Ora setup.

## Chat, Workspace and Settings

If a reply stops partway through, choose **Copy draft**. Paste the text into the next message or attach it as a plain-text file. Include the original requirements and ask Relay to continue from the last line. Relay does not attach an interrupted draft automatically.

Start a request directly in **Today** or open **Chat** for a conversation. The desktop rail and the iPhone bottom bar both lead to Today, Chat and Workspace. Open Settings to manage appearance. [Workspace guide](docs/WORKSPACE.md#in-the-app)

Start in **Chat** and choose **What can Relay do?** for a tour. A sample starter adds the bundled print log and a draft for review. **Workspace** shows files and saved output by category. On the PC, **Media gallery** shows the selected project's media and Office files. **Settings** opens in Simple. Use **Advanced** for model and system controls, or **Ctrl+K** to find actions such as Tasks and Library.

### Chat tool results

Select **Attach a screenshot** to choose a screen, window or tab and attach a single frame. Browsers without screen sharing can paste or upload a screenshot. Read measurements in Chat and download generated files from their result cards. Ask for raw JSON or source code in Chat when you need the exact inline result. Click a suggested follow-up or press **Tab** or **Enter** in the empty composer to draft it. Send when ready.

## Set up more capabilities

Start with the tools you need today. Use **Settings → Feature Packs** to enable a pack, install supported extras or see which local model or service is missing. Approve optional setup when Relay offers it. Relay keeps these packages in its own Python environment. The restricted offline profile and paired browsers offer fewer tools. [Windows capability setup](START_HERE.html#capability-setup) · [What has been verified](docs/STATUS.md#implementation-checkpoint)

### Recovery Center

Open **Settings → Recovery** on the PC to check local services, review repairs and verify stopped backups. [Back up and recover](docs/RELEASES.md#back-up-and-recover)

### Integration Studio

Open **Settings → Connections → Integration Studio** on the PC to preview a read-only provider manifest, test its approved connection and enable its tools. Credentials and executable settings stay in the existing private connection configuration. You can share just the provider’s status with one paired browser. [Integration Studio setup](docs/APPS.md#integration-studio)

### Teach Relay

Open a completed verified report and choose **Save as skill**. Give the recipe a name, pass a dry trial, and enable that revision in **Workspace → Skills**. Ask Auto to use the saved print-report skill with a new CSV or XLSX. Folder previews stay read-only, and saved layouts open Desktop for a new permission decision. Share an enabled print-report skill with a paired browser to let it use its own files. [Skills setup](docs/BUILD.md#teach-relay)

### Creative Studio

Open **Workspace → Creative Studio** from Personal or your paired browser. Draft and edit a prompt, select a still or video preset, and review local readiness before queuing. Image-to-video uses one photo from the current workspace. Reopen or download a verified result from **My renders**. The stock video presets produce silent H.264 clips. For Wan Text to video, check the reviewed model pair in the stock worker's diffusion model folder. In Settings, the Media Studio pack lists the external ComfyUI endpoint, Relay's stock worker and the ACE Music worker separately. An API response alone does not verify a render. [Creative Studio setup](docs/BUILD.md#local-creative-studio)

### Reasoning, memory and Library

In Personal on the PC, put the full filename in quotes when asking Relay to find a file in Relay Files. For example, `Find "June rates.txt" in Relay Files and reply in chat only.` Relay checks the whole name without regard to case. If the file is missing or unavailable, check the name or attach the file. Relay won't substitute `rates.txt` for the quoted name.

For a summary in Personal, try `Write a short summary of "June rates.txt" in chat only.` Relay can use that exact readable source without reattaching it. If you attach files yourself, include the named file. If Relay can't find it, check the name or attach the source.

To reuse a file in the same named project Chat on the PC, open **Attach files → Show previous sources from this chat**. Choose the file by message number and check the attachments before sending. Relay checks the original file again. If it changed or was removed, choose the intended version from **Project files**. The picker does not attach files automatically.

Open a Project Space, choose **Library → What Relay knows**, and ask a question about indexed documents. Relay shows exact excerpts with file and passage references. Review facts, decisions and conflicts, or preview a PC folder and approve specific files. If you share confirmed entries with a paired browser, they appear under **Memory → Shared project knowledge**. [Knowledge Vault setup](docs/BUILD.md#personal-knowledge-vault)

- **Multi-step planning and self-critique.** Load a reasoning-capable model in LM Studio, then choose it in Settings or use automatic selection. In Personal Auto, give Relay a goal with constraints and ask for a checked plan. Relay can plan, critique and revise complex replies. Automation checks the result of each step and can retry a safe correction. Review assumptions and completed actions before sending another request.
- **Smart LM Studio auto-tuner.** Refresh the model list after loading a model. Use automatic model selection to let Relay weigh the available model capabilities, context and reply headroom. Choose and save a model explicitly when you need a fixed role. Long conversations can compact older context. Inspect the activity log for the model that actually ran.
- **Single-model utility routing.** Qwen4 35B Ora handles Pass 1 and any escalation. Routine requests exit after the first confident decision. Relay asks for missing inputs in the same conversation and uses bounded later passes to recover or explain blockers.
- **Grounded Self-Reasoning.** Ask “How do I hand a question to the local writer?” in Personal Chat or Auto. Relay retrieves relevant bundled guide sections and asks the local model to answer from them. It can show the excerpts directly if the model cannot supply a usable answer. Ask separately when you want Relay to perform the task.
- **Cross-session memory and semantic Library search.** Use Memory to review what Relay has retained across chats in the same workspace. Use **Link chats** when you want excerpts from specific conversations. Add trusted documents to the Library and index them. With optional ChromaDB ready, search by meaning as well as by words. Heading-aware chunks keep PDF text and OCR results grouped by section where headings can be detected. Select multiple documents and ask for a cited comparison or synthesis. Reopen the passages to check what each source supports.

### Voice, desktop and schedules

- **Faster-Whisper and natural speech.** Set up the optional Faster-Whisper backend and its speech model in Relay's environment. Compatible NVIDIA CUDA libraries are needed for GPU acceleration. Keep the standard local Whisper model ready as a fallback. In Talk, preview a natural voice, then try a reply with a link or Markdown. The TTS speech sanitizer cleans the spoken copy and keeps useful link domains readable.
- **Live screen vision, macros and workspace layouts.** Load a vision-capable model, then open **Personal → Live Desktop** and select a window. Try a visual callout in **Guide me**. Grant desktop actions before recording or replaying a verified macro, and review the target before replay. Save a workspace layout once the apps and windows are arranged, then restore it by name. Use Stop if the active window changes unexpectedly.
- **Conditional schedules.** In Personal, create a schedule or watch a local file, folder or HTTP response. Choose a condition and whether to run a job or quietly record the change. Leave Relay running and Windows awake. Check **Schedules** for the baseline, checks and run history. [Scheduling guide](docs/WORKSPACE.md#project-profiles-and-schedules)

### Research, documents and local utilities

Ask in **Chat** with **Auto** on. Attach the file you want Relay to read, or tell it which public page or local service to check. Open **Workspace** to find a saved result.

| Capability | Setup and first task |
| --- | --- |
| Playwright web research | Use public research in Personal Auto or Talk. For sparse pages, optional Playwright with Chromium can render content in an isolated headless browser. After approving or installing Playwright in Relay's environment, run `.\.venv\Scripts\python.exe -m playwright install chromium` from the checkout. Expand source excerpts to see what Relay actually read. |
| Video transcripts and fast PDF ingest | Enable the optional yt-dlp and PyMuPDF readers in Relay's environment. Ask “Get the transcript for this video URL” or attach a text PDF and ask “Convert this to Markdown.” Paired Chat accepts public YouTube and Vimeo video links. Caption availability depends on the source. Use Library OCR for scanned pages and check the page references. |
| Smart Clipboard and prompt refinement | In Personal Auto, try “Summarize my clipboard” with disposable text or “Copy that to clipboard” after a reply. The bounded Windows clipboard path can fall back to PowerShell. In Chat, ask for a copy-ready rewrite and include your draft. Relay returns the revised prompt for copying. Relay can also ask a clarifying question when a multi-step request has an unspecified target. |
| Office exports and Workbook Auto-Insights | For a cited PowerPoint, ask for the exact slide count, presenter notes and an editable table using the public sources read in the same chat. A deck from a local brief can include eligible HTTPS addresses as supplied links. Enclose an address in angle brackets if its path ends with punctuation. Attach a trusted workbook and ask for key findings and an Excel copy. Check the insights against the source sheet and review the exported charts, filters and headings. Use Word or Slides for structured drafts with citations or presenter notes. |
| Photo-to-3D-Print and Architecture Diagrams | With the Maker pack enabled, attach a high-contrast image and ask for an SVG outline or an extruded STL with a Bambu P1S preflight. State the extrusion thickness in millimeters when you want a specific depth. Ask whether an attached STL would fit at a proposed scale. Ask for a separate scaled copy when you want a file. Check the geometry in a slicer before printing. Try “Draw a flowchart: Browser → Relay → LM Studio.” Give each branch or loop on a separate arrow line. The downloadable HTML preview opens the Mermaid source in a browser and loads Mermaid over the network. |
| Smart File Organizer | In Personal Chat on the PC, try “Find duplicates in "C:\Users\You\Downloads"” or “Organize my Downloads folder.” Set a minimum such as 1 MiB to report large files. In a cleanup dry run, name the original to keep and review its exact duplicate candidates. Chat provides a downloadable report. |
| System Health Watchdog and Local API Workbench | Try “Check PC health,” “Check LM Studio,” or “Validate this YAML:” followed by your configuration. NVIDIA metrics depend on the driver. Paired Chat probes the default LM Studio and ComfyUI endpoints. Personal Chat on the PC also accepts a trusted loopback or private LAN service URL. |

### Maker, audio and standalone utilities

- **Bambu Print Studio and P1S.** In Personal Auto on the PC, attach `.3mf`, `.gcode`, `.stl` or `.scad` for inspection. Ask for an edited copy of slicer settings or OpenSCAD variables, or preflight a sliced plate for a P1S with a first-generation AMS. For unsliced meshes, the preflight reply includes measured bounds, topology and nominal fit. Relay flags 95A TPU routed through that AMS and recommends the external spool. Each JSON report includes the source part name in its filename. A multi-file response bundles the reports in one ZIP. Connect the printer over LAN to sync its SD job list over FTPS and read MQTT telemetry. Install Bambu Studio or OrcaSlicer for local slicing and confirm launch through the PC bridge API. [Print Studio setup and examples](START_HERE.html#bambu-p1s)
- **Media gallery.** From the PC sidebar, browse images, videos, audio, print artifacts and Office exports in your selected project. Preview saved audio in the drawer, download an item, or start a Chat draft with it. For videos, choose a frame as the next input.
- **Clipboard and screenshot history.** In Personal on the PC, inspect recent Relay clipboard operations and structured text read from a selected Live Desktop window. Attach a screenshot to run local OCR. Ask to diagnose a captured traceback, check captured dimensions against the P1S, or read a captured public link. After OCR captures dimensions, ask “Will this fit?” in the same chat for a P1S build-volume check using the captured measurements. History is kept in memory for up to an hour and can be cleared.
- **Quick actions.** Open the collapsible drawer on the PC or in paired Safari. Check Bluetooth, Google Home and P1S status, or request a saved macro, workspace layout, playback switch or announcement. Review device changes on the PC. Macro and layout requests open in the normal Desktop window picker.
- **P1S print watchdog.** With the LAN printer configured and Relay running, open Personal Auto and ask for watchdog alerts or a diagnosis. The watch checks every 30 seconds. Active alert notices appear in Relay on the PC and in signed-in paired Safari while the app is open. The briefing includes current alerts. Approve any physical pause separately.
- **Mesh repair and P1S preflight.** Attach an STL or 3MF in Personal Auto. Inspect watertightness, winding, volume and P1S fit, or ask for repair to export a verified `<part-name>_repaired.3mf`. Include the filament and intended feed route for a material check. Use the external rear spool for 95A TPU with a first-generation AMS. Slice the repaired geometry before printing.
- **More 3D printing tools.** Use Slicer Inspector for a quick report that includes the stored nozzle diameter and layer height when available. Use Maker Assistant for time and material estimates, STL CAD Generator for parametric designs such as a rectangular block, Filament Tracker for spool inventory, Print Bed Packer for multi-part plates and Nozzle Advisor for material and nozzle guidance.
- **Smart home, audio, media and briefings.** Connect Home Assistant for Google Home readings and reviewed commands. Use ComfyUI and ACE Music Studio for local audio, cover art, image or video generation. Use Audio Mastering for WAV or MP3, Bluetooth Audio Switcher for Windows endpoints and Scheduled Briefings for print, inventory and Relay status. [Local service setup](START_HERE.html#smart-home)
- **Standalone PC, research and office tools.** Use LAN diagnostics, bench voice, Snippet Vault, signed webhooks, backup and log diagnosis. Dataset curation and prompt A/B measurement are available through the local developer Python helpers. The research and office table above covers captions, PDF text, diagrams and exports. The capability catalog also describes ComfyUI workflow inspection, prompt refinement, PC health and folder organization.

### Interface and capability readiness

Open **Settings** and switch to **Advanced** for model, voice and connection controls. Chat smooths streamed tokens with a `requestAnimationFrame` loop targeting 60 fps, and cached sidebar views render in under 16 ms on the warm path. Use **↻ Restart** in the top bar of the local PC session to restart Relay. In **Pair your phone**, select **Start Phone.cmd** to set up private Tailscale Serve and fill the pairing address. Sign in to the same tailnet on both devices first. [Phone setup](START_HERE.html#pair-an-iphone) The header VRAM and model telemetry pill shows reported PC status. The Unified Capability Registry reports local tool and service readiness so you can identify missing dependencies.

## Connect through the local Chat API

In Personal, open **Settings → Connections → Advanced · Local API** and choose **Copy Local API Endpoint & Key**. A compatible local client can discover Relay's model and send text requests through Personal Chat, including indexed Library lookups. Treat the key like a password. See [local API setup and supported fields](docs/APPS.md#connect-through-the-local-chat-api).

## Connect local apps with MCP

On the signed-in PC, open **Settings → Connections → Advanced · Connect other apps with MCP**. Personal starts with no connected or shared MCP tools. Use the [MCP setup guide](docs/APPS.md#connect-local-apps-with-mcp) to approve a local server or give an external client an access key. Relay keeps the setup file in the private profile.

## Core Base and Feature Packs

For a fresh Windows checkout, run [the core setup launcher](tools/installer/Setup%20Relay.cmd). Unlock Relay and choose **Start setup**. Core Base includes Chat, Research, Office exports, Library, Memory, Schedules and Self-Tools. Allow about 2–4 GB before model weights. On the PC, open **Settings → Feature Packs** when you want to add something. **3D Printing & Maker** adds print and slicer tools. **Voice & Document OCR** adds speech and scanned-text tools. **Media Studio** adds local image, video and music tools. **Desktop Vision & Smart-Home** adds screen and connected-device tools. An existing checkout starts with all packs enabled and uses its usual launcher. Settings and Personal Chat report detected packages, saved device checks and compatible local APIs. A responding API leaves workflow and model readiness unverified.

Use these GPU memory ranges to decide what to try first. The model, system RAM and free GPU memory affect what will fit. Packs are optional at every tier.

| Dedicated GPU memory | A starting point |
| --- | --- |
| **8–12 GB** | Start with **Core Base** and a smaller chat model. Add **3D Printing & Maker** for file checks and estimates. |
| **16 GB** | Try **Voice & Document OCR** or **Desktop Vision & Smart-Home**. Speech and vision depend on the runtime and models you load. |
| **24–32 GB** | Try **Media Studio** with a supported image or video workflow. Start with one render at a time. |
| **48 GB+** | Try larger local models or heavier **Media Studio** workflows. Relay checks available memory before jobs that need it. |

The wizard checks local LM Studio, Ollama, ComfyUI and ACE Music APIs on their default ports. **Install & Enable** in Voice & Document OCR downloads Relay’s Whisper file and verifies its SHA-256 checksum. ComfyUI and ACE Music models, and optional TTS and Desktop runtimes, have separate setup directions.

## From research to a finished file

Open **Chat** in **Personal** with **Auto** on, or open **Talk with Relay**. Ask for research first, check the sources, then ask for the file in the same conversation. You can leave desktop access off.

| Ask | What to check |
| --- | --- |
| “Research the polar ice on Mars. Give me a short summary with sources.” | The summary stays in chat. Expand a numbered source. **Page excerpt** shows text Relay read on the site. **Search preview** shows what the search provider returned. |
| “Dig deeper.” | Relay looks for more sources on the same topic. Open the links and check the dates. |
| “Turn that research into a Word paper with citations.” | Relay can reuse the pages it found. Check the references, claims and length in the draft. |
| “Make a five-slide presentation from that research, with presenter notes.” | Check the slide count, notes and links. Ask for a preview before saving if you want to review it first. |

**Find an existing study.** Try "Find me a published paper about bird migration and summarize it." Relay looks for one matching open-access research article in Europe PMC and reads its full text from PubMed Central. The model gets selected passages, including the body. Expand the citation to check what it used. If Relay cannot verify a match or read the body, try a shorter subject or paste a public article link. Coverage is limited to indexed, accessible papers.

**Ask in one turn.** Try “How could people live on Mars? Write a paper about it with citations.” You can also join the requests without a pause, as in “Look into how plants grow in space and give me a paper with a bibliography.” If Relay needs the subject or permission to look it up, answer its question before proceeding.

**Check the evidence.** For a broad public research paper or slide deck, Relay looks for substantial passages from different institutions or journal publishers. Saving a new copy requires inline citations to at least two of them. A bibliography alone cannot pass. You can still specify a single page or site. Check that the cited passages support what the writer says.

**Present the findings.** Ask “I have six minutes in front of my class. Give me something to project and cues for what to say.” When saving a broad research deck, Relay can use public topic words to look for up to two reusable Wikimedia photos. Credits appear in the notes. It can turn a cited measurement range into an editable chart, or group related ideas in a diagram when numbers are unavailable. Some topics have no suitable photo or comparison. Say “no pictures” to skip the photo search or “text only” to skip automatic visuals.

**Change direction.** Use **Steer** during a search or speak the new instruction in Talk. Relay can keep the sources and change the output. A related question can refer to the previous subject. Say “Let’s change the subject” to clear it. [Research and follow-ups](docs/LIVE_DESKTOP.md#ask-for-research-and-use-images)

**Choose a model or tool.** Auto can send a complex request to a local reasoning model. Check the activity log to see which model ran. [Compare local model trials](docs/STATUS.md#personal-auto-and-talk-planning--december-24). For a recent question try “Hand that off to the reasoning model.” Choose **Auto → Choose a tool for this chat** to select a tool yourself.

**Edit a picture.** In Personal on the PC, attach a picture in Auto, Chat or Agent and ask “Replace the balloon with a sunflower, change the heading to Spring and brighten the picture.” Relay saves a new PNG in Files and shows it in chat. Follow up with “Flip it horizontally” to edit the new copy. You can also crop, adjust colors, blur a region or remove a plain background. The editor uses the first frame and supports up to 12 operations, 16 megapixels, 8,192 pixels per side and an 8 MB result. Check the placement and lettering. Complex redraws and realistic reconstruction of hidden detail are outside the [editor’s capabilities](docs/BUILD.md#automatic-image-edits).

**Check the weather.** Use online Personal Auto or Talk on the PC, or Chat in a paired phone browser over private Tailscale. Try “weather in Columbus OH,” “weather in FL,” “weather 45013,” “forecast this weekend in Tampa,” “will it rain tomorrow in Chicago,” “hourly forecast for Cincinnati OH,” “weather in Tokyo,” or “forecast London UK.” A state request shows current conditions and an outlook for named cities. Relay includes provider links and shows precipitation chances, UV, official US alerts and air-quality data when available. After a forecast, ask about tomorrow in the same chat and specify Celsius or Fahrenheit if preferred. If Relay asks for a location, reply with a city, state or US ZIP.

**Keep private information local.** For picture edits, Relay uses additional attached pictures as references. With just the original, it can look up short public subject names from your request on Wikipedia and Wikimedia Commons. The picture stays local. Credits appear with the result. Add “local only” to skip lookup. Auto and Talk can also send public research queries to Bing, Wikipedia or Europe PMC and visit public pages. Paper retrieval sends a public article ID to the PubMed Central archive. For private material say “don’t search” or use the [restricted offline profile](#offline-use-and-verification).

**If an answer stops.** If Relay times out while reading a Chat reply, it keeps the visible text received so far, including indentation. The job still shows as failed. Review the incomplete draft before choosing **Retry**, which starts a new request.

When LM Studio unloads a model before an online text answer or tool call starts, Relay tries that step once more with the same model. If the model stays unloaded, load it in LM Studio and retry. Offline, image and review-only requests skip this recovery. A research request never needs GitHub sign-in. Maintainers can use [background sync](docs/RELEASES.md#background-github-sync).

### What can go in the file?

Tell Relay which file type you need and what you want readers to see. Open the saved copy in **Workspace** to check it.

| Format | Supported examples |
| --- | --- |
| Word | Headings, lists, page numbers and linked references |
| PowerPoint | Attached pictures, credited research photos, bullets, editable charts and diagrams, tables, source links and presenter notes |

In Personal Auto, ask a follow-up about all the attachments used in the preceding reply. Relay checks their revisions before reading them again. You can also ask for a Word document or PowerPoint deck from the preceding sources. Ask for a revised Word copy in the same chat or attach a Word handoff with its sources in a new chat. Relay preserves the original download. Ask for clickable links from the supplied material to include eligible literal HTTPS links. PowerPoint labels them **Supplied links**, separate from verified research citations.
| Excel | Dates, filters, frozen headings and single-series charts |

New Office files and generated media get readable names. Duplicate names get a number. Relay can reopen supported copies to check their contents. Check the facts and formatting yourself before sharing. [Office examples and checks](docs/BUILD.md#powerpoint-planning-and-verification)

## Talk with Relay

On a paired phone, open **Activity → Talk with Relay** and allow the microphone for a foreground conversation. Pause or Interrupt reply from the Talk panel. The composer mic still supports dictation.

For English speech recognition, put [ggml-small.en-q5_1.bin](https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-small.en-q5_1.bin) in the cloned folder’s `AI Model` directory. Refresh Relay on the PC. Open **Personal → Talk with Relay**, allow the microphone and wait for **Listening**. You can ask questions with desktop access off.

- **Pop out** moves Talk to a separate window. Keep the original tab open. **Dock** brings it back.
- Use the gear to change the voice, speed or wait for silence. Adjust **Reply volume** while Relay speaks. This also changes the voice preview in this browser and leaves your microphone and Windows volume alone. Uncheck **Voice on** for text replies while the microphone keeps listening. **Pause** stops listening and playback while submitted tasks continue. Press **Esc** to end Talk and stop its work.
- Try “Use Emma” or “Talk slower.” The [optional local voice pack](docs/BUILD.md#voice-choices-and-floating-talk) offers Heart, Michael, Bella, Adam, Nicole, Sarah, Fenrir, Puck, Emma and George. End Talk to compare them in **Local settings → Voice → Preview voice**. [Voice controls and privacy](docs/LIVE_DESKTOP.md#start-a-conversation)

## Canvas and reusable artifacts

Open **Canvas** below a completed reply to edit a code block, Markdown draft, or returned HTML, Mermaid or OpenSCAD file. HTML and diagrams preview beside their source. In Personal Auto, ask to download the Mermaid draft from the preceding reply as an HTML preview. Highlight text and choose **Rewrite selection** to change just that span with the local model. Use **Save as reusable artifact** to put a copy in the current workspace for later attachment. See the [Canvas guide](docs/WORKSPACE.md#canvas-and-reusable-artifacts).

## Use the Windows command bar

On the regular Windows profile, press **Alt+Space** or click the Relay icon in the notification area. Use Spotlight to stage a message, active-window capture, clipboard text, or a Bambu or Google Home status request. Choose **Open in Relay** to review the draft in Personal. Press **Esc** to dismiss Spotlight. Right-click the tray icon for **Status**, **Open Relay**, **Show connection code**, **Restart Relay**, and **Quit**. See the [Windows command bar guide](docs/LIVE_DESKTOP.md#use-the-windows-command-bar) for the alternate shortcut.

## Guide or control the desktop

For one task, choose **Personal → Live Desktop** with a local vision model loaded. Select a single window, choose **Guide me** and ask “Show me the middle of Notepad’s editing area.” Relay points without typing. **Act for me** allows clicks and typing in the selected scope. **Entire desktop** also allows switching apps.

In standalone Talk, **Allow desktop actions for this conversation** gives access to the entire desktop until revoked or the conversation ends. Close sensitive windows first. Try “Open Firefox and go to example.org.” Check that the right page opened.

During Live Desktop, a click, scroll or keypress stops the task. Use **Stop** or **Ctrl+Shift+F8** to interrupt automatic control. Press **Esc** to end Talk too. Check what the app already received before retrying. [Stop controls and limits](docs/LIVE_UI.md)

## Create music

On the PC, enable **Media Studio** in **Settings → Feature Packs** and set up ACE Music. In Personal **Chat**, choose **Create music**. Describe the sound, choose **5–600 seconds** and leave **Lyrics** blank for an instrumental. Add lyrics you have permission to use for a sung version. Try a 30-second cinematic piano track with a gentle build and a clean ending. Choose **Play music** or **Download WAV** when it finishes. The actual length can be a little shorter. Browser drafts keep only the description.

This optional tool uses [ACE Music](https://acemusic.ai) V1 Flash locally. [Set up Flash on Windows](docs/BUILD.md#ace-music) before the first request. Read the [community license](https://huggingface.co/ACE-Music/ACE-Music-V1-Flash/blob/main/LICENSE). ACE also keeps a local song library with prompts, lyrics and audio. Deleting a Relay file leaves that separate copy intact. Tracks over 8 MiB can be played and downloaded from the chat but cannot be attached. The PC's standard launcher supports music. The restricted offline launcher, paired devices and named projects do not.

**If GPU memory is low**, Relay waits briefly before starting Flash. If the warning persists, compare the free memory with the amount ACE needs. An idle model in LM Studio can still hold GPU memory. Relay leaves it loaded. Once enough memory is free, choose **Retry music** or **Resume movie** in the original PC session. You can reuse the saved shots.

## Make a cinematic clip

On the PC, enable **Media Studio** in **Settings → Feature Packs** and set up local ComfyUI. In Personal **Chat**, choose **Comfy → Cinematic clip (30s)**. Paste a synopsis or screenplay. When a supported local voice is installed, Relay selects **Local narration + music** and shows the narrator. Send the story to get a premise and a playable MP4. Allow several minutes per shot. [Install models and check your setup](docs/BUILD.md#cinematic-clips) before a long render.

- **Video quality** defaults to LTX-2.3 Cinematic (1280 × 704 at 24 fps) for new cinematic clips and Personal Auto movies when both pinned models are installed. Otherwise Relay starts with Wan 2.2 Standard (832 × 480). You can choose Wan Standard, Cinematic (1280 × 720) or Full (1280 × 720, 20 steps) at 16 fps. Full skips fast adapters. All options export 1280 × 720.
- **Length** is 30 seconds per cut, including a five-second title. Plan one action per five-second shot. For a longer trailer, aim for about a minute and stay under 90 seconds. Join separate cuts in an external editor and keep only the last title. Two cuts give 55 seconds, three give 80. Budget extra time for new starting images and checking character continuity.
- **Direction** plans five moving shots and a title. Relay creates starting images locally and carries a clear frame of a returning lead into their next shot. Override images in **Shot references**. Faces, hands and props can still drift.
- **Narrator** offers a directed Qwen3-TTS performance or Geeky Kokoro’s Heart, Michael and Adam. Relay records English voice-over on this PC and lowers music under the speech. The default uses an installed score, or voice alone if none is installed.
- **Original score** is optional. Under **Soundtrack** choose **ACE Music · New instrumental** or **ACE Music · New instrumental + local narration**. Remove any attached WAV first. Relay requests the music after checking the shots. A failed score stops the edit. Use **Resume movie** to retry with the saved shots.
- **Soundtrack** also offers music alone, silence or a mixed WAV up to 8 MiB. In Personal Auto, try “Give me the premise and a movie clip about a lighthouse keeper who hears a distress call from her own ship.” Auto uses available local narration unless you ask for silence or an instrumental cut.
- **Revisions** start with **Copy storyboard**. Paste it into Cinematic clip in the same chat. Keep the video quality and supplied references, select **Reuse matching shots** and edit only the shots that need replacing. A numbered storyboard can use its short premise as narration. An optional sixth shot splits the last five seconds of action into two shots. The original stays in Files.
- **Review.** Watch the cut. Relay checks for missing frames, blank or frozen footage and soundtrack timing. It cannot judge whether a shot tells the right story. Use **Resume movie** after an interruption while the original ComfyUI history and outputs are still available.

**One-Prompt Media Studio.** In Personal Auto, ask for a movie with a short script, narration and an original score. Start the local ComfyUI server with its supported LTX workflow and model files, set up ACE Music Flash and make a local narrator available. Relay plans the script and shots, renders video, then mixes narration and music with the score lowered under speech. If video rendering is unavailable or fails, PyAV can assemble a storyboard MP4. Check the receipt to see which stages ran and what audio or video was available. Free enough space on the output and staging volumes before retrying a disk-space warning. Relay checks capacity before rendering and staging. [Media setup](docs/BUILD.md#cinematic-clips)

For a single silent shot, **Text to video** and **Image to video** default to five seconds. Choose ten seconds for a longer shot or select the one-second preview for a quick test.

## More to try

| Goal | Start here |
| --- | --- |
| Work with local files | In Personal, use **Agent → File access** to grant a folder for the chat. Enable edits only if you want Relay to change files. Open [START_HERE.html](START_HERE.html) locally for file and phone setup. |
| Work on a project | [Keep files, notes and chats separate](docs/WORKSPACE.md#keep-projects-separate). Search selected files in the [Library](docs/WORKSPACE.md#search-a-project-library) and reopen the source passage. |
| Review an answer | Use [Settings → Review depth](docs/WORKSPACE.md#review-a-draft-locally). **Edit draft** lets you compare revisions and save eligible answers as Word or PowerPoint copies. |
| Read a screenshot | Attach one image in a fresh Chat and choose **Read exact text**. Check numbers against the original. [Vision examples](docs/VISION_TRIALS.md#windows-results) |
| Delete a saved file | On the PC, open **Workspace → Files** and select the trash icon beside **Download** for any supported file type. Check the filename, then choose **Cancel** or **Delete permanently**. Only the Relay copy is deleted. Chat text and separate copies stay intact. |
| Create a video | With local ComfyUI, [animate a chat image](docs/LIVE_DESKTOP.md#ask-for-research-and-use-images) for 5 or 10 seconds. |
| Repeat a report or watch for changes | [Schedule a Chat, print-log workbook or change check](docs/WORKSPACE.md#project-profiles-and-schedules). Watch a local file, folder or URL. The PC must be awake with Relay running. |
| Connect local data | [Inspect a Git branch or import a read-only mail or calendar snapshot](docs/APPS.md#available-in-settings--connections). The optional [GitHub issue reader](docs/GITHUB_READER.md) needs separate setup. Live sign-in remains untested. |

## Code with Relay

In **Personal → Auto → Code with Relay**, select a trusted local Git folder and grant access for the chat. Choose **Inspect Git** to check the branch before editing. Pick one UTF-8 Python file to create or edit, optionally name a function or method, and describe the change. You can select a separate unittest file and supporting modules to check the proposed change.

Choose **Check & review** to inspect the diff. With a selected unittest file, Relay can try up to three versions in a disposable copy. Without a test file it checks syntax and waits for review. In the repair journal, a pass covers the selected tests. The journal lists which suite ran on the reviewed draft. A linked suite leaves each requirement marked **Not separately tested**. If activity pages disagree about the save, refresh the journal before deciding. Compare the diff with the rest of your requirements before saving. Declining leaves the proposed edit unsaved. Check the saved changes in Git. You control commits and pushes. [Walkthrough, limits and recovery](docs/APPS.md#code-with-relay)

Open **Workspace → Files → Project Handoff** in Personal to review a local goal file and start a linked coding journal. Grant the intended repository before work begins. Download the sanitized result only after reviewing its evidence. [Project Handoff](docs/APPS.md#project-handoff)

## Connect GitHub for issue reading

Relay can read recent issues from a repository you choose. On your signed-in Windows PC, use a separate online session and create a dedicated GitHub App with device sign-in, expiring tokens and read-only Issues and Metadata access. Install it for one repository. Set `RELAY_ENABLE_GITHUB=1`, `RELAY_GITHUB_APP_ID` and `RELAY_GITHUB_CLIENT_ID` before launching Relay. In Personal, open **Settings → Advanced → GitHub issues**, confirm the repository and its numeric ID, then complete device sign-in and select **Read recent issues**.

The reader is off by default and reads recent issues from one repository. After connecting, ask Personal Auto to triage recent Relay-PC issues or check PR readiness. Use a local clone for coding. [Setup and recovery](docs/GITHUB_READER.md)

## Review improvements

Ask “How can you improve yourself?” or open **Memory → What improved** to see first attempts, corrections and repeated errors. The number beside **Memory** counts suggestions waiting for review.

In **Workspace → Memory → Improve Relay**, choose **Find an improvement** or give Relay a focus. Relay can find and test candidate improvements locally in a disposable sandbox. Review the explanation, risk badge and unified diff before applying anything. **Approve, test & install** runs the approved code with your Windows account’s access. Before authorizing a change, read the [testing and rollback guide](docs/LEARNING.md#improve-relays-source). Keep the recorded `relay-checkpoint-*` Git reference so you can restore the previous revision.

## Offline use and verification

Normal setup, public searches, online images and optional downloads can use the network. For the restricted profile, [prepare a private kit](docs/OFFLINE.md), run `.\Start.cmd --check-offline` and proceed with `.\Start.cmd --offline` only after it passes. Standalone Talk and online services are unavailable there. The [disconnected Windows trial](docs/DISCONNECTED.md) recorded no external connection attempts from the isolated processes. Its scope excluded the browser and interactive desktop.

In a source checkout, run `Check.cmd` after setup with Node.js available. Keep `local-reports`, private files, credentials and weights out of this public repository. [Measure a real model](docs/MEASURE.md) separately. The [release candidate](docs/RELEASE_CANDIDATE.md) identifies the exact revision tested. See the [v1.0.0 stabilization log](docs/KNOWN_ISSUES_V1.md) for outstanding Windows, browser and model checks.

## Personal Auto capability reference

Personal Auto chooses capabilities from the task and its inputs. Review any proposed action in Relay before approving it.

### Asking about Relay

| Capability | Result and limits | Possible next steps |
| --- | --- | --- |
| `help_overview` | Concise, revision-backed capability overview for the current scope. Reads the bundled guide only. Uses the current PC workspace or paired session. | — |

### Printing, hardware and workspace

Use these tools to check printers, devices, files and PC status.

| Capability | Result and limits | Possible next steps |
| --- | --- | --- |
| `google_home_bridge` | Entity state or a proposed service or announcement. Uses the configured Home Assistant connection. Device changes require approval. | — |
| `bambu_printer_bridge` | Live print and AMS telemetry, watchdog alerts, diagnoses or a proposed control action. Uses the configured LAN printer. Watchdog reads only. Physical controls require approval. | scheduled_briefing, log_doctor, nozzle_advisor |
| `bluetooth_audio_switcher` | Endpoint and connection status or a proposed endpoint change. Uses paired Windows endpoints. Switching requires approval. | — |
| `scheduled_briefing` | Schedule status, the last recap, or a fresh recap. Reads configured local job and spool sources. | — |
| `comfy_ace_studio` | A proposed audio and visual production bundle. Requires configured local media services. Use original creative material. | — |
| `bambu_print_studio` | Inspection, edited copy, preflight findings, printer sync report or proposed slicer launch. Keeps source files intact. Printer sync requires LAN setup and slicer launches require approval. | nozzle_advisor, filament_tracker |
| `vectorize` | Downloadable SVG outline or extruded STL. Traces a supplied raster image into a separate file. | mesh_repair |
| `folder_scan` | Duplicate, large and stale files. Reads the supplied local folder. | folder_plan |
| `folder_plan` | Dry-run moves or exact duplicate candidates. Reads the named folder. No changes. | — |
| `clipboard_history` | Recent captures, one captured text, or a traceback diagnosis, dimensions check or public page excerpt. Personal PC session only. Local memory expires. Public pages are read only when requested. | log_doctor, bambu_print_studio, web |
| `media_gallery` | Project name and a bounded list of media names, categories and optional Personal download revisions. The signed-in PC's selected project. Open the gallery to preview, download or choose an input for Chat. | audio_mastering, image-question, bambu_print_studio, file |
| `event_reflexes` | Recent event summaries and pending PC approval notices. Read only in Personal on the PC. Configure watches in Settings and approve changes from the event cards. | scheduled_briefing, bambu_printer_bridge, service_probe |
| `quick_action_deck` | Pending quick-action review count and the location of the drawer. Available in Personal on the PC. Chat reads review status; the drawer handles confirmations. | bluetooth_audio_switcher, google_home_bridge, bambu_printer_bridge |
| `pc_health` | PC readings with sample time and free VRAM, or paired connection status. Read-only. Hardware readings and raw JSON stay on the PC. | — |
| `diagram` | Exportable Mermaid diagram or flowchart preview. Produces a diagram from the requested source. | — |
| `video_transcript` | Downloadable Markdown containing available captions. Requires a supported URL with accessible captions. | — |
| `pdf_markdown` | Markdown extracted from the PDF text layer. Image-only pages require OCR outside this tool. | — |
| `validate_config` | File-specific validation findings, or a formatted download for one config when requested. Reads supplied configuration without applying it or changing the original. | — |
| `service_probe` | A plain-English summary of the local service response and its HTTP status when available. Probes an explicitly supplied local service. | — |

### Files, analysis and diagnostics

Use these tools to check or prepare local inputs and review the results.

| Capability | Result and limits | Possible next steps |
| --- | --- | --- |
| `refine_prompt` | An actionable revised prompt. Rewrites the supplied request without executing it. | — |
| `watch_draft` | Reviewable event and target. Creating or enabling a watch always requires PC approval. Chat can draft a watch. Enable it from signed-in Personal on the PC. | — |
| `barcode` | A downloadable code image or decoded text. Uses only supplied data and keeps decoded links unopened. | — |
| `mesh_repair` | Mesh and P1S preflight findings plus a verified copy for a repair or STL scale. Reads an attached mesh or consumes an STL just created by image tracing. Geometry edits preserve the input. | bambu_print_studio |
| `log_doctor` | Likely exception cause and first check, with the missing file and traceback frame when present. Reads the supplied log without executing commands. | — |
| `backup_packager` | A local backup ZIP or an archive verification report. Uses this PC's Relay state or the attached archive. Verification does not restore it. | — |
| `snippet_vault` | Matching saved snippets or a filled template. Reads saved templates and applies supplied variables in Personal on the PC. | — |
| `webhook_bridge` | A receipt for a valid signed Relay ping. Attach the original JSON bytes in Personal Auto and supply the labeled timestamp and signature. | — |

### Chat, research and media

Use these tools with an attachment, a topic or a media request.

| Capability | Result and limits | Possible next steps |
| --- | --- | --- |
| `xlsx` | A new Excel workbook. Checked print and expense reports include native formulas and verified totals. Uses an authorized workspace source or a requested template. Checked workbooks wait for PC approval. | file |
| `docx` | A separate editable Word document based on authorized local sources. Uses current or verified adjacent attachments in Personal. Existing file review applies. | — |
| `pptx` | An editable PowerPoint deck with the requested slides and presenter notes. Reuses verified attachments from the preceding turn in Personal. Existing file review applies. | — |
| `file` | An answer, summary or calculation grounded in the attachment. Reads supplied documents or tables. | xlsx |
| `image-question` | An answer grounded in visible image details. Reads the supplied photo or screenshot. | — |
| `revise_media` | A revised image or video artifact. Applies a visual revision to adjacent completed local media. | — |
| `video` | A generated short video artifact. Requires a configured local video service and an allowed duration. | revise_media |
| `device_connection_status` | Connection state without addresses, credentials or device activity. Read-only Personal or paired Chat status. | — |
| `weather` | Live conditions, dated forecasts and available provider advisories with source links. Read-only public lookup in online Personal or authenticated paired Chat. Requires a public location. | — |
| `web` | Public research findings with source references. Requires online access and uses public sources. | — |
| `music` | A generated audio artifact. Uses the configured ACE Music workflow for original audio. | audio_mastering |
| `library` | Relevant passages from the local index. Searches the user's indexed Library scope. | — |
| `workbook_cell_audit` | Cell citations with separate stored formulas, cached results and literal values. Read-only inspection of one XLSX attachment in Personal PC Chat. | — |
| `print_log_totals` | Retained print-log rows and their checked combined planned, used and overage totals. Read-only calculation from one attached CSV or XLSX in Personal PC Chat. | — |

### Mesh satellites

Check which private satellite keys are active and what each can do.

| Tool | Result and scope | Common next steps |
| --- | --- | --- |
| `mesh_satellite_status` | A read-only count of current mesh keys and each scope. Personal on the PC only. Grant or revoke keys in Connections. | library, video, music |

### Episodic project recall

Look up eligible project work or recorded print outcomes.

| Tool | Result and scope | Common next steps |
| --- | --- | --- |
| `episodic_recall` | Project and chat references, verified file and research receipts, and observed or user-entered print outcomes. Read-only, opted-in local episodic memory on the PC. Cross-project recall requires a separate setting. | library, bambu_print_studio |

### Modular feature packs

Check which optional packs are enabled on the PC.

| Tool | Output and scope | Chains |
| --- | --- | --- |
| `feature_packs_status` | Pack readiness and enabled state. Read only in Personal on the PC. Change packs in Settings → Feature Packs. | pc_health |

### Relay self-diagnostics

Read status even when your prompt rules out changes. Saved Shadow replay and Performance Lab reports show their own timestamps, sample counts, and p95. For local PR history, give a short feature phrase. Relay searches the saved main history without fetching.

In Personal Auto on Windows, ask why Ora used a recent tool, run a sandboxed check of a capability or declared chain, check VRAM and worker status, or ask which Relay PRs are in the saved GitHub checkout. Request a routing proposal explicitly to queue it for manual review under **Memory → Improve Relay**.

| Tool | Result and scope | Common next steps |
| --- | --- | --- |
| `shadow_eval_status` | Measured timestamps, model, matched counts, denominators and p95. Reports the revision when saved. Personal on the PC only. Replays and patch approvals are managed in Improve Relay. | self_routing_audit, self_test_runner |
| `self_routing_audit` | Recent tool IDs, routing passes, outcomes, elapsed times and review status. Current PC session. Stores no prompt text or tool arguments. | self_test_runner, self_doc_sync |
| `self_test_runner` | Synthetic Pass 1 and Pass 2 selector results and required inputs. Windows AppContainer. Reads staged tool contracts. No device or tool handler runs. | self_doc_sync |
| `self_vram_advisor` | GPU counters, Ora context setting, worker state and any cleanup result. Personal on the PC. Preserves Ora and externally started workers. | self_doc_sync |
| `self_doc_sync` | Matching saved PR history, checkout parity and relevant shipped guide sections. Reads the installed Relay checkout. No fetch, source edit or publication. | — |

## Follow updates

To resume development, start with the [project instructions](AGENTS.md#start-or-resume-implementation) and [current checkpoint](docs/STATUS.md#implementation-checkpoint). For a walkthrough with sample data, explore the [interface prototypes](docs/WORKSPACE.md#try-the-designs).

[All guides](docs/README.md) · [Roadmap](docs/PLAN.md) · [Build guide](docs/BUILD.md) · [Contributing](CONTRIBUTING.md) · [Report an issue](https://github.com/dr3whop/Relay-PC/issues/new/choose)

Choose **Watch → Custom → Releases** for [published builds](https://github.com/dr3whop/Relay-PC/releases). Follow [merged changes](https://github.com/dr3whop/Relay-PC/commits/main/) for work between releases.
