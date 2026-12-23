# The Relay workspace

[Roadmap](PLAN.md) · [Workspace issue](https://github.com/dr3whop/Relay-PC/issues/10) · [App permissions](APPS.md) · [Example data](EVALUATION.md)

**Design objective** · Let the user move from a question to a verifiable answer, editable work and an automatically executed action without losing the conversation. Keep Relay’s mountain mark, deep green, warm paper background and amber accents. Make a dark theme available. Show Full Access and a single Stop control. Use existing account permissions automatically.

## The first complete screen

| Project rail | Conversation | Work panel |
| --- | --- | --- |
| New chat, history search, pinned projects and local app shortcuts | Question, attachments, concise result and evidence links | Chart, source cells or editable output for the selected result |
| Tasks and recent actions | Short progress events, retry, branch, stop and copy | Change history, original/current comparison, undo and direct export |
| Connection status and settings | Composer with file drop, paste, dictation, route picker and send | Connection details, last read and permission controls on demand |

On a desktop, start with a collapsible navigation rail around 220 px and open the work panel only for a useful result. Keep text lines readable. Let the panel expand to half the window or full width. On a narrow display, present one pane at a time. A **Back to chat** control restores the selected message, draft and keyboard focus. Keep the composer above the on-screen keyboard.

### Example from the test pack

The user attaches a print log and asks why filament use rose. Show the answer first. The three jobs used **690 g**, or **90 g over plan**. The parts tray accounts for **66 g** of the overrun. Present grouped bars and an accessible data table. Clicking the tray result selects **B3 and C3**. At $20/kg, show **$1.80** in additional cost. A draft can be edited locally and previewed or saved directly on request.

## One request across apps

The default screen has one composer and an Auto route. The owner can say “Open the print log, check my totals, save the corrected workbook and open it.” Relay chooses the tools, completes each step without a confirmation prompt and shows a short result with the output path. Stop cancels unfinished steps. Display exactly what was completed. Offer Undo for actions with an available rollback. Show provider sign-in only when the provider requires it.

## Interaction rules

- **Chat** · Default to Auto. Quick calls the selected local model once for simple questions. Review verifies with tools or a second pass. Research searches permitted local sources. Show the selected model, active tool and elapsed time on demand. Do not expose raw internal reasoning.
- **Files** · Preview PDFs, slides, spreadsheets, audio and images. A reference opens the exact page, cell range or crop. Highlight missing or skipped content. Don’t mark a statement verified unless the supporting operation succeeded.
- **Editing** · Keep the original immutable. Show the current draft, comparison, revision list, undo, copy and save. For code, show a diff and test results. For images, show before/after, selected region, generation settings and an export action.
- **Connections** · A compact chip shows This PC, Home network or Internet services. Display each connection’s allowed data, last access, project and revocation. Do not show a green connection indicator based solely on installed software.
- **Activity** · Use explicit states such as queued, reading, loading model, calculating, verifying, acting, stopped and failed. Show a plain-language failure with retry or an alternative. Preserve drafts on failure and avoid submitting twice.
- **Privacy and accessibility** · Temporary chat, per-project memory off, clear local activity, large targets, screen-reader labels, keyboard navigation, visible focus, 200% zoom, restrained motion, high contrast, chart descriptions and data tables. A microphone or screen capture requires a visible indicator and immediate stop.

## Build on the existing web client

1. Keep [the web client](../web/app.js) and its loopback service. Separate conversation state from rendering. Update just the changing message so streaming does not reset selections, edits, scrolling or focus.
2. Use a small typed set of views such as paragraph, code, source, table, chart, draft, media, progress and action proposal. Validate sizes, source IDs, local file IDs, units and series against actual tool results. An invalid block falls back to escaped text. Only the application can construct action controls.
3. Package UI assets locally. Consider [markdown-it](https://github.com/markdown-it/markdown-it) with HTML disabled, [DOMPurify](https://github.com/cure53/DOMPurify) as a second layer, [KaTeX](https://github.com/KaTeX/KaTeX) for formulas, [Apache ECharts](https://github.com/apache/echarts) for charts and [PDF.js](https://github.com/mozilla/pdf.js) for page previews. Keep the existing [content security policy](https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/CSP) restrictive. Reject generated scripts, network resources and executable chart formatters.
4. Test real keyboard use, mobile width, enlarged text and long documents against [accessibility guidance](https://www.w3.org/WAI/WCAG22/quickref/). Verify table and chart agreement, cancellation during model loading, draft persistence and the activity history.

## Product references

Use familiar patterns from [interactive responses](https://help.openai.com/en/articles/20001598-intelligent-ui-in-chatgpt), [projects](https://help.openai.com/en/articles/10169521), [study mode](https://help.openai.com/en/articles/11780217-using-study-mode-in-chatgpt) and [multi-source research](https://help.openai.com/en/articles/10500283-deep-research-in-chatgpt). Adapt each to Relay’s single-PC permissions and local evidence. The interface described here is a target for implementation.
