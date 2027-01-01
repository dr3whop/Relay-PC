# Local models and engineering plan

[Roadmap](PLAN.md) · [Upgrading models](MODEL_UPGRADES.md) · [App connections](APPS.md) · [Tests](EVALUATION.md) · Research checked December 23, 2026

## Current starting point

Start with [current model status](MODEL_STATUS.md) and the [Windows quick start](../README.md#first-run-on-windows). The intended integrated options are Qwen4 35B Ora as primary and Muse Glimmer 1.5 30B IQ3_XXS as secondary. Load and use one model at a time, then unload it before switching. Live native switching remains unverified.

## Historical model comparison plan

The December 23 recommendations and file pairs below are retained for reproducing earlier work. They include the previous Qwen3.5 9B starting point and a different Muse vision variant.

Keep Relay as the Windows interface and coordinator, LM Studio as the local inference server, SQLite for state and ComfyUI for local graphics. Make **one reliable tool-using model** the first goal. A larger model, image specialist or extra pass is a candidate for a specific failure. Neither a brand name nor an advertised context window predicts the result on this PC.

| Trial order | Exact files and approximate download | Role and decision |
| --- | --- | --- |
| 0 · Existing model | If already installed, keep [Qwen4 Heretic v3](https://huggingface.co/OS-Software/Qwen4-35B-A3B-Uncensored-Heretic-v3-GGUF) as a comparison. The publisher reports its vision path was unevaluated. | Measure text behavior. Use synthetic data and no write tools for model selection. No need to download it again. |
| 1 · Qwen3.5 9B | [Q4_K_M, 5.63 GB](https://huggingface.co/lmstudio-community/Qwen3.5-9B-GGUF/blob/main/Qwen3.5-9B-Q4_K_M.gguf) and [BF16 vision file, 922 MB](https://huggingface.co/lmstudio-community/Qwen3.5-9B-GGUF/blob/main/mmproj-Qwen3.5-9B-BF16.gguf). **6.55 GB** combined. | [LM Studio lists vision and tools](https://lmstudio.ai/models/qwen/qwen3.5-9b). Try chat, screenshot, review and basic tools before adding a second model. |
| 2A · GPT-OSS 20B | [MXFP4 GGUF, 12.1 GB](https://huggingface.co/lmstudio-community/gpt-oss-20b-GGUF/blob/main/gpt-oss-20b-MXFP4.gguf). **18.65 GB** on disk with the Qwen pair. | Preferred text reasoning challenger for planning, checking evidence and code. [OpenAI](https://openai.com/index/introducing-gpt-oss/) and [LM Studio](https://lmstudio.ai/models/openai/gpt-oss-20b) describe operation within 16 GB under suitable conditions. Check [Harmony support](https://huggingface.co/openai/gpt-oss-20b), final answers and tool calls. Give it text and evidence, never the raw image. |
| 2B · Gemma 4 12B IT | [Q4_K_M, 7.38 GB](https://huggingface.co/lmstudio-community/gemma-4-12B-it-GGUF/blob/main/gemma-4-12B-it-Q4_K_M.gguf) and [BF16 vision file, 175 MB](https://huggingface.co/lmstudio-community/gemma-4-12B-it-GGUF/blob/main/mmproj-gemma-4-12B-it-BF16.gguf). **7.56 GB** combined, rounded. | If image reading is weak, test this [multimodal model](https://huggingface.co/google/gemma-4-12B-it) directly on the original. Compare the [runtime](https://lmstudio.ai/models/google/gemma-4-12b) on tool use, exact labels and tables before choosing. |
| 3 · Muse Glimmer 1.5 30B | [Meta INT4-Q4_K, 15.69 GB and INT4 vision projector, 1.66 GB](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-GGUF/tree/main). | Both models read all nine synthetic images directly in the [Windows trials](VISION_TRIALS.md#windows-results). Keep Qwen for interactive use. Revisit Glimmer for a document type where it fixes a repeatable miss. |

**Memory on this PC** · Windows, model buffers, image tokens, context cache and other apps share the [16 GB card](https://www.nvidia.com/en-us/geforce/graphics-cards/50-series/rtx-5070-family/). File size alone does not predict GPU use. The Glimmer trial used partial CPU offload with 64 GB of system RAM. Timings apply to the tested configurations.

Use [LM Studio for Windows](https://lmstudio.ai/download?os=windows) with up-to-date local runtimes. Check for matching files before re-downloading and use the [import guide](https://lmstudio.ai/docs/app/advanced/import-model) if needed. Try 8,192 tokens first, then 16,384 only if required and measured. Tune context and offload one setting at a time. Add an image at the target resolution to the load test. Model terms and voice licenses apply individually.

## Host decision

| Option | Decision |
| --- | --- |
| [LM Studio](https://lmstudio.ai/docs/app/offline) + existing Relay | First choice. Reuse the loopback API, local tasks, history and UI. Verify all local runtimes are downloaded for offline use. |
| [llama.cpp server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) | Controlled comparison if a runtime, model switch or performance bottleneck remains. Reuse the same GGUF, image, settings and outputs. |
| [Ollama](https://docs.ollama.com/faq) | Another local server if Windows background operation becomes the deciding factor. Verify model names, unload behavior, vision and tools before switching. |
| [Open WebUI](https://docs.openwebui.com/tutorials/maintenance/offline-mode/) | Useful interface reference or separate comparison. A parallel front end adds its own records, file indexing and permissions. Retain one system of record and one execution policy. |

## How the system should work

```mermaid
flowchart TD
  A["Chat or selected file"] --> B["Check project and permissions"]
  B --> C{"What is needed?"}
  C -->|Image| D["Read original and cite regions"]
  C -->|Files| E["Find dated passages or cells"]
  C -->|Quick chat| F["Local model"]
  D --> F
  E --> F
  F --> G{"Evidence sufficient?"}
  G -->|One recheck| H["Crop or run a bounded tool"]
  H --> I["Verify results"]
  G -->|Yes| I
  I --> J{"Action requested?"}
  J -->|No| K["Answer or explain gaps"]
  J -->|Yes| L["Use existing owner access"]
  L --> M["Run once and verify"]
  M --> K
```

**Example** · A handwritten order looks like 24 items and the spreadsheet says 21. Vision reports the label, crop and uncertainty. A workbook reader locates the relevant row. A calculator checks the difference. If the last digit is unclear, reread just that crop once. If it stays unclear, ask for a better image. Otherwise show both sources and the three-item difference. If the owner asked for a correction, save it automatically, reopen the workbook and report the changed cells.

## Changes by module

| Current behavior | Proposed implementation |
| --- | --- |
| [model.py](../model.py) sends text to `/v1/chat/completions`, limits responses to 4,096 output tokens and runs up to six rounds. | Add a capability adapter using [model metadata](https://lmstudio.ai/docs/developer/rest/list). Keep the compatible endpoint for tested [tool calls](https://lmstudio.ai/docs/developer/openai-compat/tools). For vision use [native image inputs](https://lmstudio.ai/docs/developer/rest/chat), pass `store: false` for [native chats](https://lmstudio.ai/docs/developer/rest/stateful-chats) and verify retention separately. Keep role and model choices distinct. |
| [relay.py](../relay.py) selects one model per submitted job and reuses the last eight completed exchanges with clipping. Notes are shared. | Store parent job, stage, target, deadline, attempt, trace and artifact IDs. Build a token budget per request for pinned facts, a source-backed summary, recent turns and retrieved evidence. Bind every lookup to one user and project. Temporary chats must bypass persistent storage and retrieval. |
| The job loop has progress and stop behavior. Generation may end at a token limit. | Add Quick, Review and Research policies. Quick answers directly. Review proposes a testable result, uses tools, verifies and stops. Research breaks a question into a few retrieval tasks, checks conflicting sources and summarizes. Limit time, tool rounds and one targeted recheck. A partial answer states what is missing. |
| File excerpts share 18,000 characters. [desk.py](../desk.py) caps extracted text, reads up to 40 PDF pages and summarizes up to 10,000 rows and 50 columns of the first sheet using cached XLSX values. | Keep limits visible. Build an incremental importer with file hash, version, permissions, page, paragraph, slide, cell range, OCR confidence and dates. Display indexed and skipped counts. Retrieve relevant chunks and open the original. Detect missing formula caches. Give the user a path to recalculate or replace the source. |
| [web/app.js](../web/app.js) renders text and a separate review state. | Add [validated output blocks](https://lmstudio.ai/docs/developer/openai-compat/structured-output) and a source viewer. Check every reference against actual engine results. A failed schema renders as safe text. Keep execution in the application, outside generated markup. See [interface design](WORKSPACE.md). |
| A ComfyUI queue ID currently acknowledges submission. | Use a single GPU queue. Release only owned models, confirm free capacity, submit once, follow [history and image routes](https://docs.comfy.org/development/comfyui-server/comms_routes) and [job events](https://docs.comfy.org/development/comfyui-server/comms_messages). Verify the actual output and release working memory. Avoid [partner nodes](https://docs.comfy.org/tutorials/partner-nodes/overview) and unreviewed custom code. |

### One GPU, several roles

Keep one large model in VRAM initially. Batch all image questions before switching to the reasoner. [Auto-Evict](https://lmstudio.ai/docs/developer/core/ttl-and-auto-evict) handles just-in-time model switches. Manually loaded models can remain pinned. Check loaded instances and [release only resources the app owns](https://lmstudio.ai/docs/developer/rest/unload). Return to the original vision model only if a missing detail changes the answer. When another request is waiting, show its queue position and let the user cancel.

The handoff carries a source ID, exact observation, region or locator, unit, uncertainty and any missing detail. Keep model-produced claims separate from verified tool outputs. Never treat a confidence percentage or two agreeing models as proof. Prefer a recalculation, a reopened source, a passing test or an explicit limitation. Display concise reasons, evidence and tool results. Keep hidden reasoning out of the transcript and logs.

### Components to add only when the corresponding test needs them

- **Retrieval** · Start with [SQLite FTS5](https://sqlite.org/fts5.html) and exact names. Use [Docling](https://github.com/docling-project/docling) with locally staged assets for difficult layout and OCR. Test [local sentence embeddings](https://www.sbert.net/examples/sentence_transformer/applications/semantic-search/README.html) for paraphrases only after a retrieval miss. Support optional dated [Kiwix](https://get.kiwix.org/) reference files. Link every claim to a source location and support deletion or reindexing.
- **Analysis and code** · Use Decimal and fixed calculations first. For larger tables, consider [DuckDB](https://www.duckdb.org/docs/current/operations_manual/securing_duckdb/overview) with fixed queries. Treat generated SQL and Python as untrusted programs. Prototype a disposable worker via [Windows Sandbox](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-overview) on Pro if virtualization works. Explicitly [disable networking, clipboard and other unnecessary sharing](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-configure-using-wsb-file). Use a copied input set, hard time and memory limits and a narrow result channel. Validate outputs before import. No host shell or writable personal folders. If isolation fails, keep only the fixed tools.
- **Voice** · Start with [whisper.cpp](https://github.com/ggml-org/whisper.cpp) on CPU and [Piper](https://github.com/OHF-Voice/piper1-gpl) as a local voice candidate. Review each model license. Measure under GPU load and avoid cloud browser speech defaults. Add voice interruption and selected frames only after reliable push-to-talk.
- **Agent orchestration** · Start with the existing SQLite worker and explicit state transitions. Consider [LangGraph](https://docs.langchain.com/oss/python/langgraph/overview) only if pause, resume and retries become hard to maintain. Give integrations one permission layer. See [app connections](APPS.md).

## Prove offline behavior before calling it local-only

The [current bootstrap](../bootstrap.py) can install packages from PyPI. First stage the interpreter, pinned versions, a Windows wheelhouse, model assets, speech voices, OCR data, UI assets and reviewed workflows. Save licenses and checksums. Then add an offline installer with indexed downloads disabled and a readiness report. Keep binaries outside the source repository.

Bind only to loopback, keep [network serving](https://lmstudio.ai/docs/developer/core/server/serve-on-network) disabled, allow only explicitly approved local services and test outbound denial with [Windows Firewall](https://learn.microsoft.com/en-us/windows/security/operating-system-security/network-security/windows-firewall/). Check the browser, worker processes, runtime, plugins, caches and update checks. A localhost URL alone is insufficient. Verify no outbound attempts in offline mode and repeat after updates. Follow [OWASP’s guidance](https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html) for untrusted inputs. Keep the owner’s Stop and disconnect controls independent of the model.

The roadmap does not install these tools, certify a sandbox or guarantee offline operation. Those are release tests on the actual PC.
