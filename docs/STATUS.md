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

**Local research · #12.** See [Search a project library](WORKSPACE.md#search-a-project-library).

- **Baseline and checks · #1, #2, #15.** The original 11 simulations passed on Windows. The preserved Windows client passed 286. The expanded suite passed 334 Python and 56 JavaScript checks. The dependency check passed. Live evidence is kept separately.
- **Local models · #20.** One Qwen3.5 9B instance handled Chat, Agent and images. The tested setup matched all eight sample signals and both direct vision checks. It kept the covered digit unknown. Cold and warm runs of three representative tasks are recorded privately. Role restore worked on a separate profile copy.
- **Files and apps · #6, #11, #17, #19.** Two migration runs preserved the existing jobs and remembered desktop access. Excel opened the verified synthetic workbook. Stop before saving produced no file. Retrying the original request after restart made no duplicate. A live desktop exercise recovered from a simulated capture error on a practice window.
- **Offline · #9.** The [isolated Windows job](DISCONNECTED.md) passed first setup and a fresh process restart with local chat, two image checks, a spreadsheet calculation, verified XLSX copies and reopened Word documents. The test detected a deliberately blocked control. The actual workload produced no observed external Winsock or nonlocal DNS attempts. Both prior output hashes survived the restart. The release browser and separate LM Studio desktop application remain outside this evidence.
- **Calculation checks · #22.** On six extra percentage questions, four original answers were correct. A checked, read-only calculation answered all six correctly. Automatic learning remains planned.
- **Drafts · #10, #20, #21.** In a separate offline profile, a browser kept an Agent question, its screenshot and the greeting through a server restart. Changing Vision from Automatic to the loaded Qwen3.5 9B and back left other roles intact. There were zero jobs before Send and one completed job afterwards. The answer was 306 g. This checks role selection with one model loaded. A different set of weights and a separate project still need testing.
- **Word and Slides.** Create and save a copy produced a reopened Word document and a two-slide deck in the browser with the loaded local model. Send stays draft-only. An interrupted save resumed using its own receipt in a synthetic test. The expanded disconnected trial checks four distinct prior file hashes on restart.
- **Connections.** The browser imported a sample ICS event with an embedded instruction, displayed it as text, and cleared the preview without changing the job count. The isolated trial covers EML, MBOX, ICS, branch pointers and revocation. Delivery checks use a synthetic test service only. Git diffs and verified objects remain outside this implementation.
- **Verified image regions.** In the test browser, Chat read the selected parts tray row as 240 and 306. Agent initially chose an unavailable file reader for the next crop. After the fix it read the same cable guides crop as 200 and 212. Source details matched both selections. These checks use the sample screenshot and one local vision model.
- **Layout and writing defaults.** Focus and Escape preserved an unsent message. Appearance and the Maker and Brief selections survived a reload on the test PC. Restore previous returned to General. The sample four-column table fit at 375 and 1280 CSS pixels with 20 px text.
- **Conversation tools.** Searching for a word inside a reply found the worksheet. The browser renamed it, archived it, undid the archive and pinned it. A text-only branch with the local model recovered the example total of $35. After Undo, Redo and Compare, both the Word and Slides copies reopened with the edited sentence and the original response was intact. The disconnected workload now checks six prior file hashes, branch context and pin persistence.
- **Source-backed calculations.** A test browser used Compare print log percentages in Chat. It showed the tray’s 66 g as 73.3% of the 90 g total excess and 27.5% of its 240 g plan. Selecting the bar reopened B3 and C3 as 240 and 306 g. Agent answered the part-specific question with 27.5%. The chart fit at 375 and 1280 CSS pixels. A changed or missing source cannot produce fresh cells. General-purpose verification and multi-model handoffs remain open.
- **GPU scheduling.** On a separate browser profile with the loaded local Qwen model, paused Agent work offered Stop before generation. The cancelled task stayed stopped. The next request waited, resumed and returned 41 for 17 + 24. The display returned to Idle with zero waiting. Foreground priority, simulated load failure, disconnect and delayed release passed with test backends. The preceding source verification run passed disconnected startup and restart after the listener fix.
- **Render recovery.** The GPU queue build passed both isolated runs with no observed external attempts or missing trace events. Separately, a Windows browser submitted a 768 × 384 card to a local CPU ComfyUI server. The saved PNG matched the server output byte for byte across a Relay restart. A controlled pause after a second real submission allowed Stop, restart and explicit recovery of the same ID with exactly one image. This used built-in nodes with no checkpoint. GPU generation, masked edits and independent provider network isolation still need testing.
- **Optional review.** A separate browser profile moved from shared Chat to an explicit Reasoning selection and back through three revisions. Qwen3.5 9B gave 80% on a text-only example with 66 of 90 g. Its first review gave the correct number with a contradictory verdict. With the revised instruction three local trials and a browser rerun all flagged the error and gave approximately 73.3%. This tests one example and one model. Automatic handoff remains off. The isolated workload checks selection rollback, review delivery and preservation of the original turn.
- **First-pass correction.** Repeating the exact failing text in a fresh Chat produced 73.3% with 66 g divided by 90 g. In the same live browser, Agent converted 0.24 kg to 240 g and gave 27.5% for the increase to 306 g. Both used direct decimal arithmetic. The preceding role and review workload passed both disconnected launches with no observed external or nonlocal DNS attempts and no lost events.
- **Project boundaries.** Personal held 18 synthetic jobs and Workshop opened empty. The selected Workshop project, edited note and disabled memory survived restarting the test server. Switching back restored Personal’s Agent selection and its empty note list with memory on. Temporary Chat repeated a practice label across two turns and reopened empty. The database dump was unchanged. The calculator build passed both disconnected launches, including two ratios while paused. The first project exercise exposed an evidence lookup error. The focused regression verified 57.1% from the changed row with no fallback to the Personal file.
- **Library.** The browser opened the quote 306 g on physical PDF page 41 and Blue guide rail on the second sheet at Workshop D17. It reported one uncovered page and one excluded formula. The dated comparison reopened both lines for March and April, from 24 to 21 units. The preceding project build passed both disconnected launches with zero observed external connections, nonlocal DNS attempts or lost events. Two stopped-copy migration rehearsals preserved job rows, saved access and session data.

### Next implementation step

Add isolated OCR to the [Library](BUILD.md#issue-12) where available, with page-specific uncertainty and text-only fallback. Prove it on an image-only page. Follow with [project learning](BUILD.md#issue-22).

## Updates

Follow [commits](https://github.com/dr3whop/Relay-PC/commits/main/) and [issues](https://github.com/dr3whop/Relay-PC/issues). For release announcements use **Watch → Custom → Releases** on [GitHub](https://github.com/dr3whop/Relay-PC). Read the [backup guide](RELEASES.md#back-up-and-recover) before updating.

The repository is public. Keep personal files, reports, local measurements, credentials and database copies outside Git.
