# Relay 2.0 release candidate for Windows

## v1.0.0 stabilization evidence

The four v1.0.0 fixes passed hosted Windows CI and the live workflows below on the installed Windows app at `8e3ac51` with Qwen4 35B Ora. The slide export passed with explicit sources and an outline. The original broad research prompt still stopped at the independent-source gate. Physical iPhone verification over Tailscale remains pending.

| Soak item | Verification |
| --- | --- |
| Project-name recall | On Windows, Ora recalled the exact project name on a follow-up and in a second chat. A separate project returned its own name. Hosted tests also cover Temporary Chat isolation and Personal Chat saved-fact recall. |
| Chart and slide exports | Native Excel reopened one chart and the verified 12 g, 66 g and 12 g differences. Native PowerPoint reopened five slides with five notes pages, and the download contained both verified source hyperlinks. |
| Photo-to-STL | The live extrusion and 20% scaled copy both reopened as closed STL geometry. The scaled width was 96 mm. Relay ran the P1S geometry preflight on both downloads. |
| Desktop macro replay | On the unlocked Windows desktop, Calculator → Clock and Notepad → Calculator both saved and replayed as macros. Hosted tests cover stopping on unexpected foreground changes. |

The older source package described below is an archived rehearsal. Track the current release gate in [known issues](KNOWN_ISSUES_V1.md) and the [implementation checkpoint](STATUS.md#implementation-checkpoint).

| Runtime | Windows evidence |
| --- | --- |
| Qwen4 35B Ora | Sole resident model with an 8,192-token context at baseline. Four warm selector replays matched 28 of 28 expected routes and 8 of 8 ordered two-tool chains. Pass 1 p95 was 4,125 ms and two-tool p95 was 3,854 ms. These replays use the production selector without executing its tools. A separate 25-turn run returned 23 completed jobs, one workbook review that was declined, and one misrouted memory follow-up. The long prior-result follow-up completed at 8,192 context. Dedicated GPU use was 4,264 MiB before and 4,236 MiB after the run. The live local Chat API retained an earlier numeric fact in 4.118 seconds and returned HTTP 401 after key revocation. |
| Muse Glimmer 1.5 30B | Model-swap testing was skipped at the owner's direction after the throttled IQ3_XXS download. No calibration or live routing metrics are recorded for Muse. Ora remained the sole resident model. |

**Test build · December 23, 2026.** Read the [status and evidence](STATUS.md#implementation-checkpoint) before upgrading. This is a source distribution. Use the full Git commit in the package name to identify its code and tests. Keep the matching tested archive, checksum and recovery copy private.

## Reproduce this build

Use [6a52d4d8532c3120e22aaaba52fef01e486773ee](https://github.com/dr3whop/Relay-PC/commit/6a52d4d8532c3120e22aaaba52fef01e486773ee) in a separate checkout with the instructions for [building the source package](RELEASES.md#test-a-source-package). Look for 356 tracked files and a ZIP of 3,750,730 bytes.

The SHA-256 of the ZIP built by Relay’s rehearsal tool is `1f9904bdd28efa3a85f47c0b7a786e7902559940530e61ee157d75ae1473414b`. GitHub generates its own download archives with different metadata. This digest applies only to the output of the tool at this exact commit.

Read the [verification record](STATUS.md#implementation-checkpoint) for the measured scope. Newer changes on main have their own test history.

## Try it

1. Stop any older Relay, preserve its app directory and follow [Back up and recover](RELEASES.md#back-up-and-recover). Keep a matched pre-upgrade copy of the private Windows profile.
2. Choose a fresh folder. For standard use, start with [FIRST_SESSION.html](../FIRST_SESSION.html), 64-bit Python, local LM Studio and a model. First setup can fetch packages. For disconnected use, prepare the [offline kit](OFFLINE.md) separately. The source package contains no model weights, credentials, user profiles, native inference runtime, Python interpreter or wheel cache.
3. Open Chat with the [sample print log](samples/README.md). Ask what share of the extra material came from the tray. Check 66 of 90 g. Compare 66 of 240 g when measuring against its own plan. Ask for a separate workbook. Check that the source is unchanged.
4. Try a new project and search its library. In a PC chat, hold Ctrl+Shift+Space to dictate into the prompt or a steering update. Inspect the transcription before sending. For ordinary offline replies, try [Standard or Deep review](WORKSPACE.md#review-a-draft-locally). Check corrections against the original sources. Use the playback stop button to end speech. The voice controls need the [local components](DISCONNECTED.md).
5. Choose the scope before enabling automatic saves or full desktop control. Use Stop to cancel pending work. A completed save or Windows action can persist after Stop. Leave the optional [GitHub reader](GITHUB_READER.md) disabled for offline use.

## What the checks cover

The numbers refer to the [20 evaluation cases](EVALUATION.md). Each row describes a different kind of evidence. A fixture check cannot establish reliability on every file or PC.

| Cases | Evidence and scope |
| --- | --- |
| 01–08 | [Local evaluation](MEASURE.md) covers the sample questions. Relay checks supported time, cost, spreadsheet and percentage calculations in code. Direct image readings and answer signals still require inspection. |
| 09–11 | A disposable project exercises isolation. Sample documents test physical page 41 and the change from 24 to 21 units with dates and source locations. OCR coverage depends on available Windows languages. |
| 12–13 | A reopened workbook and a chart agree on the sample differences. A separate restricted worker checks a bounded Python calculation on sample, changed and empty inputs. |
| 14–16 | The Excel exercise covers the supported print-log workflow and stopping a pending save. The document summary test treats embedded instructions as data. Calendar exports are local snapshots with removal and duplicate checks. |
| 17–19 | Synthetic speech and a local decoder test voice amounts. A CPU ComfyUI sample and delayed response simulations cover a single render. A closed-app schedule and two restarts test one workbook. |
| 20 | [Disconnected trial](DISCONNECTED.md) tests staged Windows processes, a new environment, local inference, document and image work, dictation with the optional fixture and a cold process restart. Its network trace excludes the browser and other desktop applications. |

## Verified Office exports after the v1.0.0 soak

The Excel retest used the bundled print log and verified a 90 g total. The PowerPoint retest used two public pages from NASA and the University of Arizona and five explicit slide titles. Live retrieval reached both pages. The independent-source gate stopped the broad search when it could verify only one publisher. The shorter request with two sources reached the exporter, which withheld the file when Ora drafted the wrong number of slides.

## Before a stable release

- Repeat a keyboard-only session at 200% zoom, in the narrow layout and with a screen reader on Windows. Check focus in the sidebar, settings, steering and Stop. Automated contrast and markup tests do not establish end-to-end accessibility.
- Verify the physical microphone and playback device. Test an actual paired phone separately if distributing phone support. Keep it off in disconnected mode. Test browser traffic separately.
- Live account sign-in, arbitrary cross-app workflows, GPU rendering, generative inpainting and automatic model promotion have no release claim here. The optional integration has simulated provider tests only. An opaque mask edits a copy locally.
- Review the [issue log](ISSUES.md) and the results for the exact revision. If the upgrade fails, keep both states and [restore the matched pair](RELEASES.md#back-up-and-recover). Never point a downgraded app at a migrated profile.
