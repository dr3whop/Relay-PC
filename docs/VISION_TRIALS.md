# Compare local OCR and desktop proposals

**Historical comparison.** The model and projector variants below are specific to this trial. See [current model status](MODEL_STATUS.md) for the intended integrated options, with Qwen4 35B Ora primary and Muse Glimmer 1.5 30B IQ3_XXS secondary. Load and use one model at a time and unload it before switching. Live native switching remains unverified.

For [#7](https://github.com/dr3whop/Relay-PC/issues/7), [#15](https://github.com/dr3whop/Relay-PC/issues/15) and [#20](https://github.com/dr3whop/Relay-PC/issues/20).

## Windows results

The December 23, 2026 trial supports **Qwen3.5 9B on the original image** for interactive OCR on this PC. In [Chat](OCR_READING.md), attach an image and choose **Read exact text**. For scanned PDF search, keep the existing Windows index. Verify any important values against the page.

| Input and method | Clear pages | Harder pages | Exact pages |
| --- | ---: | ---: | ---: |
| Qwen3.5 9B with image | 5/5 | 4/4 | 9/9 |
| Muse Glimmer 1.5 30B with image | 5/5 | 4/4 | 9/9 |
| Windows OCR on image-only PDF | 2/5 | 0/4 | 2/9 |
| Windows transcript and image with Qwen | 4/5 | 3/4 | 7/9 |
| Windows transcript and image with Glimmer | 5/5 | 4/4 | 9/9 |

Both models matched all 125 whitespace-delimited fields in reading order when given only the image. Both wrote `LOT 85?4` where the covered digit was unknowable. Windows gave `LOT 8504`. Windows indexed some tables by column. Qwen kept that order on both tables when given the transcript. The values were visible, but the user would need to reconstruct the rows. The errors recurred in a separate LM Studio pass.

Glimmer reconstructed both tables from the image despite the incorrect transcripts. That makes it a candidate for reviewing existing OCR with the original page available. Qwen already matched those same pages when given just the image, with much shorter waits. No automatic second pass or change of model was enabled.

Each model separately proposed three correct actions from static images. Qwen responded faster on this setup. This tested a click inside the correct field, an exact text entry and stopping when a requested field was absent. See [the native exercise](LIVE_SMOKE.md) for the distinction between a proposal and Windows input.

### Reproduce the comparison

- Record the available VRAM and RAM before loading either model. The tested backend was the Windows CUDA 12 llama.cpp runtime bundled with LM Studio, version 2.90.0. Start one loopback-only server at a time with the matching vision projector, `--offline`, 8,192 context, one slot, five CPU threads, flash attention on, warmup disabled and no web UI. Keep the API key in a temporary file. Time requests after the health check succeeds.
- Use [Qwen3.5 9B Q4_K_M with BF16 projector](https://huggingface.co/lmstudio-community/Qwen3.5-9B-GGUF) with full GPU offload and `--reasoning none` on the trial client. Use [Meta Glimmer INT4-Q4_K with INT4 projector](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-GGUF/tree/916bf4e6737f6e99751310a7d4c569f21da516aa) with 34 GPU layers, the rest in system memory, low reasoning in the chat template and `--reasoning low` on the client. Both servers used automatic reasoning support. Use the four trial commands below with the corresponding ID, port, client reasoning and unique local paths.
- Compare one completed run per set. The 12 input hashes and nine Windows transcripts matched across models. Compare the Windows worker calls separately. The correction times include the Windows worker. Direct transcription times include the whole model response and exclude loading. Background CPU activity varied. Keep detailed timings and device measurements in local reports. The CLI uses a fixed short instruction. Chat has separate context and may resize large images.
- Keep interrupted runs separate. A second application loaded Qwen during an earlier Glimmer test, so the interrupted subset was rerun. This is a small synthetic test with one scored pass per image. It does not cover handwriting, multilingual documents, full-size photographs or long scans. Repeat with three warm passes and new representative samples before changing an automatic route.

## Plan and scope

Should a vision model transcribe print records, read masked values as unknown, or select the next Windows control? Compare independent proposals on fixed synthetic images. Keep real input, personal files, application settings, model promotion and database writes outside the trial.

1. Generate raster labels, decimals, small type, a table, a masked value and practice window states in [tools/vision_trials.py](../tools/vision_trials.py). Reuse Pillow and ReportLab. Hash the exact PNGs. Feed each original raster to both models. Embed it losslessly in a one-page image-only PDF for [ocr_worker.recognize_page](../ocr_worker.py). Its normal isolated [Windows OCR](https://learn.microsoft.com/en-us/uwp/api/windows.media.ocr.ocrengine) path renders that page again, so DPI and scaling can differ. Time the whole worker call including compilation.
2. Send each image once per pass with a fresh conversation through [model.Studio](../model.py) to a trusted local [llama.cpp server](https://github.com/ggml-org/llama.cpp/tree/master/tools/server) on IPv4 loopback. Use [desktop_model.propose](../desktop_model.py) with its existing action parser for the practice window. No dispatch. Count clicks in the correct field, the exact typed string, and stopping without input when the requested field is missing.
3. Score case-sensitive text after collapsing whitespace. Record exact transcription, character edit distance divided by reference length and exact token matches after token alignment. Preserve order and numeric punctuation. Require a question mark in place of a covered digit. A raw Windows omission can be safe but still fail this explicit abstention convention. Inspect the private output for invented digits.
4. Run one model at a time using matching settings. Keep outputs private. Record load time and configuration separately. Missing Windows OCR, an unsupported model or a timeout must remain a visible failure. No fallback. Repeats use the same examples and can benefit from caching. This small set does not establish general accuracy or live application reliability.
5. For a separate correction pass, use `--review-windows`. Each of the same five model requests includes the original synthetic raster and a fresh raw Windows transcript in a quoted data field. The review skips desktop proposals and independent model transcription. If Windows fails, skip that model request and count the missing pair. A positive change in edit count saved means the model fixed more characters than it damaged. Check individual guesses and regressions before proposing a product change.
6. If the clear pages offer little separation, predefine a separate four-page OCR set using `--stress`. Compare a tilted receipt, a faint service label, compact tabular numbers and a dark control display. Use fixed text, sizes, angles and compression. Keep this score separate from the original five. The harder set omits desktop proposals and supports either independent Windows OCR or the correction pass.

## Proof and rollback

Run the tests before using local weights. Use a fresh output name for each run, a verified loopback server, and its exact loaded ID. The comparison reads synthetic inputs only.

```powershell
.\.venv\Scripts\python.exe -E -s -B -m unittest tests.test_vision_trials
.\.venv\Scripts\python.exe -E -s -B tools\vision_trials.py --url http://127.0.0.1:8080/v1 --model local-id --windows-ocr --repeats 1 --output local-reports\vision-first.json
.\.venv\Scripts\python.exe -E -s -B tools\vision_trials.py --url http://127.0.0.1:8080/v1 --model local-id --review-windows --output local-reports\vision-review.json
.\.venv\Scripts\python.exe -E -s -B tools\vision_trials.py --url http://127.0.0.1:8080/v1 --model local-id --stress --windows-ocr --output local-reports\vision-stress.json
.\.venv\Scripts\python.exe -E -s -B tools\vision_trials.py --url http://127.0.0.1:8080/v1 --model local-id --stress --review-windows --output local-reports\vision-stress-review.json
```

Use the same reasoning option in each pass. Default `--reasoning server` leaves reasoning to the runtime. `--reasoning low` or `--reasoning none` asks the server for that effort level. If a private test server requires authentication, place its key only in `RELAY_TRIAL_TOKEN`. Standard LM Studio credentials are ignored. Each output is created exclusively. The script exits nonzero on failed transport, malformed proposals and worker errors. Check the score inside the JSON even on a clean exit.

The field count uses the longest common subsequence of whitespace-delimited words, with extra output counted separately. Character errors accumulate across all successful calls and divide by the combined reference length. Failures remain in the pass denominator. Timings exclude server startup. The review records both the model call and the summed Windows and model seconds. Peak GPU memory covers the device during the trial. Read shared memory as unknown. Use three or more passes to inspect repeatability and compare input hashes and Windows transcripts before attributing any difference to the model.

Expect a correct sample to have zero character errors. A guessed masked digit, a wrong field or a non-loopback URL must fail. Stop the CLI with Ctrl+C. Preserve any partial results separately. To roll back, remove the trial tool and its tests together, stop any separate trial server and return to the original model. No migration or runtime installation is necessary for the test code. Confirm the [Glimmer](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-GGUF) and [Qwen](https://huggingface.co/lmstudio-community/Qwen3.5-9B-GGUF) projector support on the target runtime.
