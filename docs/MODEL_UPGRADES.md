# Upgrade one model at a time

**Model status.** This guide covers existing Windows role settings and their development plan. See [current model status](MODEL_STATUS.md) for Ora, Muse and the intended explicit load, use and unload workflow.

[Roadmap](PLAN.md) · [Initial downloads](LOCAL_STACK.md) · [Tests](EVALUATION.md) · [Model manager #20](https://github.com/dr3whop/Relay-PC/issues/20) · [Personalization #21](https://github.com/dr3whop/Relay-PC/issues/21)

**Available on Windows.** In Settings, choose **Chat & documents**, **Agent** and **Vision**. After a change, use **Restore** for that role while the previous choice is still available. Queued jobs retain their selections. The [offline profile](OFFLINE.md) keeps separate choices. Run [the local comparison](MEASURE.md) to populate **Results on this PC** from complete reports. **Top pick** estimates model suitability from metadata. See [Windows build notes](WINDOWS_BUILD.md) for details.

## Saved roles and second opinions

**Settings → Saved model roles** shows the current profile, revision and previous choices. Each PC request keeps its role revision. An ID here identifies a selection and any configuration fields reported by the local server. A changed context limit can create a new revision. File hashes and quality checks require separate measurements.

Treat Automatic settings and model capability estimates as configuration. Verify which model is active and what the installed runtime supports before measuring a result. Compare accepted outcomes and load time in [Results on this PC](MEASURE.md). See the [current model guidance](MODEL_STATUS.md) before planning a switch.

On a completed text-only Chat answer, choose **Second opinion**. Relay sends the original question and answer together once, without tools, notes or chat history. This manual check requires a loaded model. If you saved a different Reasoning choice, select the corresponding button to use it. Stop cancels the check. Dismiss, leaving the chat or reloading removes the review.

The review is a model judgment. Check important calculations against the underlying numbers. The source message stays unchanged. Use the original signed-in PC session. Attachments, branches and linked chats do not support this action. If the model list has changed, refresh Settings and restore the earlier choice for the affected role.

## Planned model manager

Keep **Auto** next to the composer. A small activity entry explains a choice in ordinary language, for example “Read the screenshot with Vision, then checked the total with the calculator.” Put maintenance under **Settings → Models**. Only show a different model name when the owner expands the details.

1. **Add** a local installation or import a previously downloaded package. Show source, file size, free space needed alongside the current model, licence, runtime support and any missing companion files.
2. **Compare** for a specific job. Display the same questions and sources side by side, a clear pass count, missed tasks, typical wait and peak GPU memory. Run them sequentially. State what improved and what got worse.
3. **Use for Vision**, for example, changes only that role at the next safe task boundary. Keep other choices in place. **Restore previous** returns that role to its saved configuration. If the current setup wins, show **Keep current** as the primary action.
4. **History** explains each change and links to a private patch report. A failed trial should leave the last working choice active. Never describe a model as verified from metadata alone.

## How much work is a change?

| Change | Expected effort once the manager exists | What to check |
| --- | --- | --- |
| Installed, compatible chat or reasoning model | Low, a settings change plus tests | Chat template, length limits, stop, streaming, answer quality and speed |
| New quantization of a supported model | Low to moderate | Recheck output quality, memory and GPU offload at the same context. Keep both file versions. |
| Vision model | Moderate | Image support, matching projector if required, resize and crop rules, clear and partly covered text, citations and peak memory |
| Tool-using model | Moderate | Argument schema, streaming tool calls, strict validation, interruption and duplicate prevention against fake tools |
| New architecture or host | Potential engineering work | Check installed runtime support. Try an isolated runtime update, then a new adapter if necessary. Recheck every affected role. |
| Different embedding model for document search | Separate migration if semantic search is enabled | Build an index alongside the old one from the original permitted text. Compare identical queries and citations before switching. |
| Voice, image generation or OCR component | Separate pipeline test | Keep the speech engine, image workflow and reader independently versioned. Test their own inputs, dependencies, outputs and GPU use. |

A normal chat upgrade should never require retraining or rebuilding document search. A model can follow the same preferences differently. Include a style and continuity test with every candidate. These effort levels describe expected integration work. Download, indexing and test times depend on local measurements.

## Start with a small change

- **During the first desktop session**, record the exact existing selections, runtime, file revisions, context and GPU settings privately. Capture a baseline using the [first eight examples](EVALUATION.md). Start with one model, even if it covers several roles. Do not spend the first session collecting downloads.
- **Before adding a second model**, give each role a local configuration ID. Migrate the existing `model` value to Chat and `agent_model` to Tools, preserving the current fallback to Chat for an empty Agent setting. Treat Vision as unverified until an image test passes. Reasoning may share Chat. Editing a role must never change another role that happens to use the same configuration.
- **As routing arrives**, resolve the role once per stage and pin the versioned role map for the job. Auto, Quick, Review and Research are ways to handle a request. They do not name particular models. Put all runtime-specific loading, image encoding, formatting and response parsing in a small adapter behind [the current client](../model.py). Keep existing loopback restrictions. Continue using [Relay](../relay.py) for the job record, tool permissions and results.
- **Keep personal data independent.** Save original messages, pinned facts, editable projects, citations, tool results, preferences, app grants and drafts in Relay. Reconstruct a bounded context for each engine. Never rely on a vendor conversation ID, model cache or hidden state for continuity. Retain provenance for compressed summaries. Invalidate incompatible runtime caches when switching. Keep credentials and private records outside Git and model packages.

## What to record locally

| Record | Minimum data |
| --- | --- |
| Model installation | Stable ID, provider, model key, publisher, source revision, exact files and checksums, quantization, projector, licence, compatible runtime |
| Tested configuration | Immutable ID, installation, runtime version, context and output limits, image handling, template, sampling, GPU settings, measured resource use, supported and tested capabilities |
| Role assignment | Role, active configuration ID, previous working ID, revision and effective time. Keep roles separate from project response styles. |
| Trial and task history | Test set version, scope, engine, configuration ID, pass/fail/pending counts, timing, memory, result and rollback reason. Use references to private evidence. |
| Optional semantic index | Project, embedding model and revision, dimensions, preprocessing, chunking and source versions. Query with the matching encoder. |

## Comparing on this 16 GB GPU

1. Keep the same inputs and tools. Start at 8,192 tokens, with other GPU work paused. Use [LM Studio's estimate](https://lmstudio.ai/docs/cli/local-models/load) on the local candidate, then measure real peak dedicated VRAM, shared memory, time to first text and total time, including any model change. Report missing readings as unknown. A model file's size is a disk figure.
2. Check free disk space for the candidate, its extra files and temporary downloads while retaining the rollback copy. Only unload an instance Relay owns. Test one large model at a time. If another app occupies the GPU, offer to wait or stop. Keep the old configuration if a load fails.
3. Match the [test protocol](EVALUATION.md). Compare the same role on the same cases, one cold run and three warm runs for representative cases, plus the affected end-to-end workflow. Vision must read a clear image and admit when a digit is hidden. Tools must pass a dry run with validated arguments and no duplicate action. Test text-only reasoning on the same observations. Check the complete route separately.
4. Fix the priority before comparing. Prefer more correct answers with no new critical miss, no lost required capability and acceptable total wait. Break a tie with lower median total time. If close, repeat. Keep the current choice when the difference is inconclusive. A failed mandatory test, incomplete coverage of required cases, permission leak, invented source or unexpected network call blocks promotion. Preserve [release criteria](EVALUATION.md) separately.
5. **Example decision** · A candidate reads the obscured digit as 6. It loses the Vision comparison even if faster. A text candidate that corrects the schedule twice can take Reasoning alone if it passes the other checks. Neither example is a measured score.

## Check previously learned fixes

Keep [confirmed failure cases](LEARNING.md) independent of the model. Run affected cases against the new configuration with and without optional workarounds. Keep required checks enabled. A candidate may pass without an old workaround. Retire it for the new configuration only after the controls pass. Restore the prior configuration’s compatible rule versions on rollback, excluding anything since forgotten or disabled. Preserve explicit preferences throughout.

## Recovery drill

- Stage the candidate separately. Never overwrite the working files. Verify the old model, companion files, runtime and settings are still available locally. Prevent cleanup of active, queued or rollback dependencies.
- Wait for the GPU queue to reach a safe boundary. Health-check the candidate and switch the active role pointer in one local transaction. Record the last good revision. An interrupted restart sees either the complete old or complete new map.
- On a bad load, missing projector or failed startup check, return to the known working map and test a harmless prompt. If a shared runtime changed, restore the affected group together. If recovery assets are missing, explain which file is needed. Keep the draft and completed actions. Do not retry writes or send data to a substitute service.
- Reopen a saved draft with the original evidence selected. Verify the profile, theme, project boundary and connectors. Roll back offline and repeat. Record results in the [patch report](PATCH_TEMPLATE.md). Model rollback changes future work. It cannot undo an external action.

## Tracking new releases

**Offline by default.** Allow an imported release list or local files with the source revision and checksums. Show the last check date and coverage. An offline installation cannot discover new releases on its own.

**Optional connected maintenance later.** Offer a monthly check while the PC is awake, plus **Check now** for a specific need. Check selected publisher and runtime releases using fixed public identifiers. Send no prompts, project data, hardware report or private model inventory. Display source, licence, download size, compatibility, expected benefit to a particular role and any migration. Defer missed checks until connected. Label an untested release as a candidate. No silent replacement or deletion. Full Access handles a requested comparison without repeated Relay prompts. Keep the offline switch authoritative.

## Verified building blocks

- [Model metadata](https://lmstudio.ai/docs/developer/rest/list) includes loaded instances and reported vision and tool capabilities. [Native API](https://lmstudio.ai/docs/developer/rest) handles model management. Keep [custom tool definitions](https://lmstudio.ai/docs/developer/openai-compat/tools) on a tested compatible endpoint.
- [Runtime selection](https://lmstudio.ai/docs/cli/runtime/runtime) can change the active installed runtime. Test a runtime change separately because it can affect several models.
- [llama.cpp multimodal guide](https://github.com/ggml-org/llama.cpp/blob/master/docs/multimodal.md) documents separate projector files. [Parallel embedding migration](https://docs.weaviate.io/weaviate/recipes/swap-embedding-model-named-vectors) illustrates how to compare two search indexes. Keep SQLite for the current plan.
