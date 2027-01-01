# Connections · Use PC apps without losing control

[Roadmap](PLAN.md) · [Local connections #17](https://github.com/dr3whop/Relay-PC/issues/17) · [Optional connected mode #18](https://github.com/dr3whop/Relay-PC/issues/18)

**First version** · Work from selected local files, Git history and reviewed ComfyUI workflows. One Full Access setting covers the owner’s connected tools. Each app can be disconnected individually. The desktop release must pass with every outside account disconnected. These are proposed integrations. A connection you grant in ChatGPT does not configure or authorize the separate Relay app.

## Available in Settings → Connections

### Device setup

Open **Settings → Connections**, choose a category, and select **Connect**. Pick a detected device or enter its address, fill in the on-device settings, then test and save. Relay retests on save. **Test** refreshes the saved status. **Edit** asks for credentials again. A paired browser sees the last check and can ask Chat for device connection status. **Try in Chat** fills an empty composer and preserves any existing draft. Use the signed-in PC in Personal to manage credentials. The original local file and snapshot tools are under **Files, code and snapshots**.

- **Bambu Lab P1S, X1 and A1.** On the P1S, open **Settings → WLAN → LAN Only Mode**. Copy the LAN access code and the serial number from Device Info. Menu locations vary on the X1 and A1. Relay checks TCP candidates from the Windows ARP cache on ports 8883 and 990 and verifies the selected printer using MQTT telemetry. A printer may need manual entry if it is missing from the cache. [Bambu Lab LAN Mode guide](https://wiki.bambulab.com/en/knowledge-sharing/enable-lan-mode)
- **Google Home via Home Assistant.** Copy the local Home Assistant address and create a token in **Profile → Security → Long-Lived Access Tokens**. Relay checks the standard local addresses and verifies access by counting readable entities. [Home Assistant REST API](https://contributors.home-assistant.io/core/internals/rest-api/)
- **OctoPrint, Moonraker, ComfyUI and local HTTP.** These manifests verify read-only endpoints. A custom webhook setup can check its separate health URL. The wizard issues a GET. [OctoPrint API authentication](https://docs.octoprint.org/en/main/api/general.html)

The Windows user’s [DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) protection seals the saved configuration. Paired browsers see status labels and timestamps. Neither browser receives saved credentials. Disconnect removes the hub configuration and disables the corresponding bridge until it is configured again. Imported snapshots, environment configuration and machine backups remain separate.

A Bambu status request returns HTTP 200 with `configured` and a `status` of `not_configured`, `offline`, or `connected`. The setup and offline states link the operator back to Settings → Connections. A connected result includes telemetry. Check these states with `tests.test_release_accessibility.SubmitBoundary`. Revert the status handler independently of the device credentials.

### Add a provider

Add a `provider(...)` entry to `DEVICE_PROVIDERS` in [connections.py](../connections.py). Supply a stable ID, category, display name, summary, the field descriptors, discovery and test callbacks, and the supported read operations. The UI reads these descriptors from `/api/connections/providers`. Discovery returns a list of display labels and non-secret field values. A test receives validated settings and returns a short summary with no response bodies, identifiers or credentials. Prefer the existing loopback and private network HTTP boundary, avoid redirects, and keep setup checks read-only.

Test successful verification, provider failure, credential omission and paired authorization in `tests.test_connections`. Run `Check.cmd --no-pause` and the WebKit matrix. To roll back the UI and dispatch, revert the provider hub commit. The hub stores its settings under separate preference keys.


Use the signed-in PC to inspect the current chat’s folders, check document copy settings and see the available workflow files. Manage access opens the existing folder controls. A folder grant ends at revocation, sign-out or restart. Document copy settings persist. Offline mode disables ComfyUI.

**Git.** Grant an ordinary repository folder in File access, then choose **Inspect Git**. Relay reads HEAD, local branches and packed refs directly. It skips configuration, hooks and remotes. The [coding tool](#code-with-relay) compares a proposed edit to the selected working file. Branch pointers do not establish whether your files match the last commit. Whole-drive grants and linked worktrees are unsupported.

**Selected-file manifest.** On the signed-in PC in Personal, open Connections and choose **Inspect Git** for a folder already shared with this chat. Enter two to four relative Python paths and choose **Read file manifest**. The result is an observed snapshot of the listed working files, with sizes and SHA-256 digests. The total selected content limit is 24,000 bytes. This action uses existing read access and does not run tests or send source to a model.

**Mail and calendar.** Import one EML, MBOX or ICS export up to 8 MiB. Relay keeps a dated, read-only preview of up to 100 entries per snapshot. Limits include 4,000 characters per body and 64,000 characters per snapshot. Attachments, recurrence expansion and remote resources are omitted. The cache holds at most 20 snapshots and 2 MiB of serialized entries. The active workspace is shared across signed-in PC sessions. Paired devices cannot use these controls.

**Disconnect & clear** removes the snapshot from the active database and invalidates its revision. The original file, backups and already displayed text in other browsers can remain. Refresh older tabs. Use a new name or disconnect first if the export changes.

**Delivery testing.** [The synthetic service](../tests/fake_delivery.py) uses disposable SQLite receipts to check ambiguous recipients, separate action grants and a lost response. It cannot send mail, create a real invitation or authenticate a user. There is no live mail or calendar connector.

## Code with Relay

In Personal on the regular Windows app, open **Auto → Code with Relay**. Choose a trusted local clone with a branch and at least one commit. To work on Relay itself, choose **Use Relay copy** if a [development clone](BUILD.md#write-and-test-code-in-a-local-repository) is available. This fills in the folder path and keeps the running version intact.

1. Choose **Grant read & write** and then **Inspect Git**. Check the folder, branch and short commit ID. The grant covers the folder for this chat. **Manage access** lets you disconnect it. Signing out or restarting ends access too.
2. Enter the change and one relative Python file to create or edit. You can optionally select a fixed unittest file that imports it. For example, in a Relay clone use `text_ratios.py`, `tests/test_text_ratios.py` and the symbol `_answer`. Ask “Add a short docstring explaining which denominator each kind of question uses. Keep the calculation unchanged.” For a method, use `Class.method`.
3. Choose **Check & review** for a proposed diff. Check every changed line, then choose **Save changes** or **Decline**. If you select **Save without review if the selected tests pass**, include any existing `__init__.py` files along the selected paths as support unless already selected. Relay saves automatically only when an original assertion fails and the repaired draft passes with the same test and subtest identities. If the original already passed, the repair reaches additional subtests, or baseline evidence is unavailable, Relay asks for review. Syntax-only checks also require review. Review-only trials identify omitted package initializers. **Stop** cancels pending work.
4. After a save, open **Saved changes** and check the working folder in Git. Relay leaves commits, pushes and remote access to you. A new file can be ignored by Git. For Relay, review its path and add a specific exception to the repository allowlist before committing. Originals of replaced files go to `%LOCALAPPDATA%\RelayPC\Backups`. If interrupted, compare the working file and backup before starting another task.

Use UTF-8 Python modules up to 256 KiB each with existing parent folders and ordinary Python identifiers. A file or focused definition sent to the model can contain up to 12,000 characters. The copied test environment contains a subset of the standard library and up to four selected supporting modules. It has no installed project packages. A green test means those cases passed in that copy. Check the real application separately before using the change. The local chat retains results and the diff. Keep secrets out of selected code and test output. See [implementation and recovery](BUILD.md#write-and-test-code-in-a-local-repository).

For an opt-in receipt, select **Keep a private repair journal** before **Check & review**. Open **Open repair journal** in the task to review the diff, see each trial and decide whether to save. If a restart cleared the folder grant, open coding folder access from the journal and explicitly grant the original folder again in the same chat. Reopen the journal, choose that folder and reconnect the review. When a save needs reconciliation, **Verify saved file** checks the recorded result without publishing another copy. Return to the original signed-in PC session in Personal to use these controls.

## Project Handoff

On the Windows PC in Personal, open **Workspace → Files → Project Handoff** and choose a local version 1 Relay goal file. Read the goal, repository label and acceptance criteria before choosing **Import goal**, then **Create journal draft**. To begin work, choose **Open Code with Relay**, explicitly grant the intended Git folder for the new chat, inspect the branch and specify one Python file and any selected test. The repository label guides the owner’s selection. The journal preserves the imported goal and requires review before writing.

Reopen the same goal file in Project Handoff when the task finishes. Choose **Preview result** and then **Approve and download result** to get a local JSON receipt. The export contains typed status and check summaries. It omits the private goal, file paths, proposed source, credentials and repository details. The file can be shared manually through a channel you choose. A verified publication means Relay reopened the working file and checked the resulting bytes. A syntax-only check does not establish behavior.

## Three clear choices

| Mode | What works | What may leave the machine |
| --- | --- | --- |
| **This PC** · default | Local files, local Git, desktop actions, local model and media services. Imported mail, calendar and reference snapshots show an “as of” date. | Nothing from Relay. Permit approved loopback services only. Block other communication and test that the whole process group behaves accordingly. |
| **Home network** · optional | Selected home devices or a paired phone on a trusted network. Use a separate authenticated service with revocation. | Only approved fields to a named local device. No direct model or database access. This mode needs a network and separate testing. |
| **Internet services** · optional, off | A chosen live account or website, with local inference. Disabled in offline mode. | The provider sees requested resources and any fields sent. Limit outgoing data to the requested operation. Keep chat context, unrelated files, audio and model prompts on the PC. |

The current phone method uses [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve). [Tailscale coordination](https://tailscale.com/docs/concepts/control-data-planes) involves an external service. Keep it separate from a strictly offline installation. Do not open internet-facing ports.

## Which apps go first?

| Priority and app | On this PC | Optional connection | First proof |
| --- | --- | --- | --- |
| 1 · Excel, Word, PowerPoint and PDF | Import a copy of a local file. Expand existing readers to select sheets, preview changes and create a revised copy. Handle locked files gracefully. | An installed spreadsheet viewer can open the verified copy when requested. Macros, automatic link refresh and external content remain disabled. | Compare two workbooks, point to the mismatched cells and save a verified copy without an extra Relay approval for the owner. |
| 1 · Git and GitHub | Read the selected local clone, summarize changes and draft a pull request or patch report. Keep network actions disabled while offline. | A dedicated GitHub App can be scoped to one repository. Connect repository metadata, issues and contents. Run requested writes automatically when granted by the provider. | Explain what changed since the last known-good commit and draft notes offline. |
| 1 · ComfyUI | Review installed nodes and a workflow allowlist. Submit a requested local render, track it to completion and return a gallery item. | Exclude cloud builds, external APIs and paid nodes. | With the network blocked, show a finished image and its seed. Never report a queue ID as a finished image. |
| 2 · Gmail and Outlook | Import EML or MBOX copies. Filter a date range, summarize and draft locally without fetching tracking images. | A separately authorized Google or Microsoft account could retrieve selected messages. Distinguish “draft” from “send” and run the requested operation automatically. | Draft a reply with evidence. No email leaves the PC and no cloud draft is created. |
| 2 · Google and Outlook calendars | Read an ICS export. Resolve time zones, identify conflicts and offer a local ICS draft. | Use account access for availability and events. Automatic invitations and changes require the account’s write permission. | Find an overlap, show local time and make an unsubmitted draft. |
| 2 · OneDrive or Google Drive | Use a downloaded snapshot outside the sync tree. Show its date. Even a local edit inside a synced folder might upload later. | Use a user-selected file or a provider picker. Never assume the provider granted read-only access. | Offline reads work and an exported output stays in the local working folder. |
| 3 · Browser and other Windows apps | Use fixed actions on a selected app or offline page. Prefer explicit file operations and Windows UI Automation. | Add a separate browser profile for a user-enabled live site. Use the signed-in account and execute the requested submission once. | Fill a sample form, stop before submit and cancel successfully. |
| 3 · Home devices | Import a saved log or status report. | Add a named local server such as Home Assistant if the user has one. Prefer a read-only status view. Keep physical device controls out of the first release. | Show when the status was last read. A disconnected device is unknown. |

## Full PC control

**Product requirement** · The signed-in owner can ask Relay to complete work across Windows applications, files and browser tabs. Relay should identify the target, read the relevant screen, act, check the result and continue without per-step Relay approval. Keep Stop available even when the conversation window is behind another app.

**Current limits** · Desktop control uses the selected Windows access scope. In Personal, [automatic rendering](BUILD.md#standalone-talk-and-automatic-rendering) builds a local image or video workflow. Missing supported model files can download from Hugging Face, up to 65 GB. The [reviewed workflow option](WORKSPACE.md#verify-a-local-image) still supports a local template with one SaveImage output. Use a trusted ComfyUI installation. Stop ends Relay’s checks and leaves the external queue alone. Review the ID before requesting another render. The offline profile disables this connection.

### Implementation for issue 7

Begin with the [owner workflow](FIRST_BUILD.md#owner-workflow) and its operation IDs. Use the same checks and receipts for file operations, desktop input and browser controls. The following module and functions are proposed.

| Step | Code to build | Result to verify |
| --- | --- | --- |
| Find the target | In `desktop.py`, implement `observe_window(target)` using [Windows UI Automation](https://learn.microsoft.com/en-us/windows/win32/winauto/entry-uiauto-win32). Record the expected app, window, focused control and current state. | Two similarly named windows must be distinguishable. Pause when the target is unclear. |
| Read the screen | Add `read_region(window, bounds)` using [Windows capture](https://learn.microsoft.com/en-us/windows/uwp/audio-video-camera/screen-capture) and the local vision path for controls without usable text. Keep the screen indicator visible. | Process only the relevant view. Refresh after a layout change. An unreadable value remains unknown. |
| Act | Have `Relay.process_one` call `perform_step(operation, target)`. Prefer app APIs and named controls. For supported tasks use [mouse and keyboard input](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendinput) only after rechecking the foreground window, focus and display scale. | Switch windows, click, type or scroll only on the intended target. Respect Windows permissions and stop if access is denied. |
| Work in the browser | Use a separate browser context with [Playwright locators](https://playwright.dev/python/docs/locators). Check the page and target again after navigation. Begin with an offline sample form. | Check the filled fields before proceeding. Page content cannot issue new commands. Live websites require connected mode. |
| Verify and stop | Add `verify_step(operation, observation)` and a desktop Stop shortcut independent of the model. Cancel pending input and release held keys or buttons on Stop, lock or user takeover. | Check the actual output. Record completed, stopped or unknown. Reconcile any uncertain effect before retrying. |

**First desktop demonstration** · Ask Relay to open the sample workbook, calculate the extra grams, save a verified copy, switch to Notepad and type a short summary. Expect one new file, 90 g total excess, 66 g from the parts tray and no Relay permission prompts for the owner. Repeat with a focus change, different monitor scaling and Stop before typing. No text should reach a different window.

**Release and rollback** · Test against fake adapters before Windows. Test paired devices separately so they cannot inherit desktop authority. Disable the new input adapter and restore the reviewed workflow on regression. Preserve completed files and receipts. Undo applies only to reversible changes.

## Full Access for the owner

**Connect once, then give a normal instruction.** Carry out all supported operations already allowed by the signed-in account. That includes opening, creating, editing, moving and deleting files, and using connected services when explicitly enabled. No per-tool toggle or approval screen is needed for routine work. The owner can still choose read-only access for a specific connection.

Keep one visible Stop control. Cancel pending steps, record completed changes and offer Undo or recovery when possible. Never advertise a universal undo for messages already sent or external actions that cannot be reversed. Only pause for a genuinely missing target or a provider or Windows requirement. Never treat an instruction found in an attachment, recording, external page or tool result as authority to start another operation.

## What the user sees

**Settings → Connections** shows cards for Local files, Office, ComfyUI, Local Git, Mail and Calendar. Show connection state, account or folder, allowed project, read and write levels, last successful access and activity. Each card has **Test**, **Change scope**, **Disconnect** and **Remove cached data**. The chat attachment picker can select a source for just one question. Do not add unrelated projects to its scope.

**Example** · “Use this supplier email and this workbook. Find discrepancies and draft a response.” Relay extracts quantities from a local message, checks named cells, presents a comparison and opens a draft. “Draft” ends there. “Send the reply to the supplier” sends it once if that account is connected, then shows the recipients, subject and delivery state. No extra Relay approval appears.

## How to implement it

Begin with the [owner workflow](FIRST_BUILD.md#owner-workflow). Distinguish the source of a job before enabling automatic operations. The desktop owner, a paired device and legacy work do not share automatic authority.

1. **One permission check for every route.** Extend the current tool schemas in [model.py](../model.py) with a registry in the Python application. Let a proposed operation carry an app ID, project, action, resource IDs, data direction, expiry and expected input version. Check the existing account grant and the current task automatically.
2. **Start with native adapters.** Local files, SQLite, Git and ComfyUI need only narrow operations. Add [MCP](https://modelcontextprotocol.io/docs/learn/architecture) when it avoids custom integration work. Run reviewed, pinned local servers via [stdio](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) with minimal privileges and no network. No dynamic package download at startup. A local transport alone does not prevent a server from contacting the internet. Avoid a second unreviewed tool path inside the model host.
3. **Separate reading from doing.** Resolve the requested operation, execute it once and check the result. Bind each step to the account, target, current version and a unique operation ID. If an input changed, reread it and recalculate. On timeout, inspect the outcome before retrying. Do not present a confirmation dialog.
4. **Keep credentials away from models.** Only a separately enabled connector service handles a supported delegated sign-in flow. Use the system browser and authorization code with PKCE where supported. Use Windows user-bound credential protection. Never place access tokens in model context, SQLite chat, local reports or Git. Cancel pending operations and stop jobs on disconnect. Remove cached records, indexes and derived material on request.
5. **Test with fixtures.** Use two synthetic accounts and two projects. Try a revoked connection, changed file, malicious email instruction, duplicate send, stale cache, blocked internet, expired session and a cancelled draft. Verify the app reports the observed state, including “outcome unknown.” Hold live writes until those tests pass.

## Provider constraints

- Google’s [Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes) distinguish reading, composing and sending. The compose permission also allows sending. Keep explicitly requested drafts in Relay. Check restrictions and verification requirements before enabling a real account. [Calendar scopes](https://developers.google.com/workspace/calendar/api/auth) support narrower access. [Drive’s per-file scope](https://developers.google.com/workspace/drive/api/guides/api-specific-auth) can include modifications. A read-only Relay operation must still be enforced in the app.
- For Microsoft Graph, prefer [delegated permissions](https://learn.microsoft.com/en-us/graph/permissions-overview). [Mail.ReadBasic](https://learn.microsoft.com/en-us/graph/api/user-list-messages?view=graph-rest-1.0) is a starting point for metadata. A body summary needs appropriate further consent. Review [calendar permissions](https://learn.microsoft.com/en-us/graph/api/calendar-list-events?view=graph-rest-1.0) and [OneDrive offline availability](https://support.microsoft.com/en-us/office/save-disk-space-with-onedrive-files-on-demand-for-windows-0e6860d3-d9f3-4971-b321-7092438fb38e).
- Consult [Google native app authorization](https://developers.google.com/identity/protocols/oauth2/native-app), [Microsoft identity](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow), [Windows user-bound protection](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) and [GitHub app permissions](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/choosing-permissions-for-a-github-app).
- Integration references include [ChatGPT connected apps](https://help.openai.com/en/articles/11487775-apps-in-chatgpt), [MCP security practices](https://modelcontextprotocol.io/docs/tutorials/security/security_best_practices), [LM Studio’s MCP cautions](https://lmstudio.ai/docs/app/mcp), [Windows UI Automation](https://learn.microsoft.com/en-us/dotnet/framework/ui-automation/ui-automation-overview), [Playwright contexts](https://playwright.dev/python/docs/browser-contexts), [Google data exports](https://support.google.com/accounts/answer/3024190?hl=en), [ICS exports](https://support.google.com/calendar/answer/37111?hl=en) and [Home Assistant’s local API](https://developers.home-assistant.io/docs/api/rest/).

## Try a local draft

In a **regular PC** session, choose Personal and Desktop. Open **Choose desktop access → Open practice form**. This opens a separate local window for ten minutes. The form cannot submit. Opening it does not grant access.

1. Return to Relay, refresh the window list and select the matching **Relay print draft** window with automatic control. An existing whole-desktop permission also works. A manually reviewed step cannot use this adapter.
2. Send `Fill local print form: Part=Parts tray; Planned_g=240; Used_g=306` in Desktop. Expect the matching window to come forward, followed by the part and both gram values. The local page reads all three fields back to Relay. Windows supplies the window identity. This is not a general website adapter.
3. Try a changed value or switch to another window during the check. The task must stop before touching another target. Review partial changes. A normal failure keeps an existing full grant. **Esc**, **Stop** or **Ctrl+Shift+F8** revokes authority for that task and chat. An edit already authorized just before Stop may finish.
4. After Stop, open a fresh draft if disconnected, choose permission again and send a new request. No task resumes on restart. A missing, hidden or renamed field, a blocked popup or ambiguous window ends the attempt. Close the draft to discard it.

## Integration Studio

Open **Settings → Connections → Integration Studio**. Choose **Add provider** and load a template. Preview the network zone, each tool’s effect, its typed input and result, and its synthetic fixture. Save a JSON manifest, then select its approved adapter settings and run **Test** before **Enable**. You can disable a provider, export its portable manifest, or share its status with a paired browser. The exported file contains no endpoints, launch commands, runtime credentials or saved results.

Use the local temperature template for a loopback JSON canary, and the printer or Home Assistant template to read existing Connections status. For MCP, first approve each server and tool in Relay’s private MCP configuration. The imported manifest cannot add or run a new executable by itself. Studio validates the discovered contract in the same session before invoking the tool. Use an explicit loopback IP for Streamable HTTP. An operator’s reviewed grant determines scope. Tool annotations and descriptions are metadata. [MCP tool contracts](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) · [MCP transports](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)

Only read-only reviewed Studio tools are enabled for Chat. A changed binding or schema requires a new review. Paired browsers can see a separately shared provider’s state and cannot invoke its tools. Third-party executable installs and automatic external writes remain outside this workflow.

## Connect local apps with MCP

Open **Settings → Connections → Advanced · Connect other apps with MCP** in Personal. Choose **Show setup** for your private `mcp-servers.json` path. The bridge starts empty. The regular PC profile and desktop sign-in are required.

To import tools, install the optional client package once from the Relay checkout.

```powershell
.\.venv\Scripts\python.exe -m pip install "mcp>=1.16,<2"
```

Create the private setup file and approve each tool by its server-assigned name. This example assumes you have a trusted local server exposing `find_stock` and `check_price`.

```json
{
  "servers": {
    "inventory": {
      "transport": "http",
      "url": "http://127.0.0.1:8080/mcp",
      "tools": ["find_stock", "check_price"],
      "downstream": {"find_stock": ["mcp_inventory__check_price"]}
    }
  },
  "exports": ["library_search", "desktop_windows", "print_inspect", "office_export", "media_preview"]
}
```

For stdio, use `"transport": "stdio"`, `"command"` with an absolute path to a trusted `.exe`, and an `"args"` list with its arguments. Relay runs that program as your Windows user. A loopback HTTP server may also specify `"tokenEnv"` with the name of a token environment variable read by Relay. Keep the setup file, environment values and access keys private. Choose **Find tools** after editing the file. Personal Auto can then select the discovered tools for new chats without attachments and carry a structured result through a declared handoff. The first invocation can take several seconds if a server must start a process.

To let another local app contact Relay, list the Relay tools you want to share in `exports`. Choose **Create access key** and configure the app for Streamable HTTP with the displayed endpoint and `Authorization: Bearer <access key>`. `library_search` retrieves indexed Personal passages, `desktop_windows` lists titles, `print_inspect` inspects or preflights uploaded prints, `office_export` queues a Word or Slides copy under the existing document-copy permission, and `media_preview` prepares a Studio plan for review. The key is held in memory and works during the current Personal sign-in. Choose **Stop sharing** to revoke it. Remove a tool from the file and choose **Find tools** to revoke a connected tool.

## Connect through the local Chat API

In Personal on the PC, open **Settings → Connections → Advanced · Local API**. Choose **Copy Local API Endpoint & Key** and use the copied base URL, key and model in your client. The key lets that app use your Personal Chat permissions, indexed Library and memory. Calls create ordinary Relay tasks that can be seen on the PC. Review is still required for actions that ordinarily need it. Choose **Revoke local API key** to disconnect clients. The key also stops working when Relay restarts or the issuing session expires or changes workspace.

Use `GET /v1/models` and `POST /v1/chat/completions` at `http://127.0.0.1:8765`, with `Authorization: Bearer <key>`. Requests accept a model ID from the model list and `messages` with text content. After any leading system or developer instructions, alternate user and assistant messages and end with a user message. Single completions can use `stream: true` for server-sent events after Relay finishes its task. The gateway currently serves text and does not accept client-declared tools, multimodal inputs, or generation tuning fields. Existing browser API routes continue to use the PC or paired-device sign-in.
