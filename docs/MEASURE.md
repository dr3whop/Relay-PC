# Compare local models

[Evaluation cases](EVALUATION.md) · [First build](FIRST_BUILD.md) · [Live runner](../tools/evaluate.py) · [Scoring tests](../tests/test_evaluate.py)

## Measure the current setup

This comparison uses the four [synthetic samples](samples/README.md) and fresh temporary Relay profiles. It leaves your chats, saved settings and files alone. Let other jobs finish first. Start the LM Studio server on loopback port 1234, load the intended models and run `lms ps` to find their identifiers. A single vision model can fill both roles.

From PowerShell in the Relay folder, replace the two example IDs with those exact identifiers.

```powershell
.\.venv\Scripts\python.exe -E -s -B tools\evaluate.py --live --text TEXT_ID --vision VISION_ID --warm-repeats 3
```

The runner checks a Calculator decline through the queue with the launch boundary disabled. Then `Studio.generate` sends the covered image and the clear image to the local model in separate conversations. Next, `Relay.dispatch` and `Relay.process_one` run cases 01–08 through Chat, again starting with the covered image. Each request gets a fresh profile. The three repetitions of cases 01, 04 and 07 use the same loaded model instances. Omit `--warm-repeats` for a first pass.

## Include model loading time

For one cold test, start the server with no language model loaded. Select a locally installed key from `lms ls`. Test the covered screenshot before the clear one in the first comparison. Use the exact key in place of `MODEL_KEY`.

```powershell
.\.venv\Scripts\python.exe -E -s -B tools\evaluate.py --live --cold 01 --model MODEL_KEY --context 8192 --warm-repeats 3
```

Use `04` for a vision model or `07` for the cost calculation. Start each cold case with an empty model list in `lms ps`. The runner refuses a cold run when another language model is loaded. It uses `lms load` once and leaves the selected model loaded for the warm repetitions. The evaluator never unloads an instance. The optional `--gpu` takes `max`, `off` or a number from 0 to 1. Keep placement and context the same across comparable runs. For the available local options, see `lms load --help`.

## Interpret the report

Each run saves a private, timestamped JSON Lines file in `local-reports`. Keep it out of Git and issue comments. Compare runs with the same input hashes, runtime, output allowance, context and placement. Temperature and reasoning options follow the app’s quick response settings. A model that uses different defaults may produce a different length of answer.

- **Coverage** counts the initial Relay responses separately from direct model calls and repetitions. Missing cases remain pending. A single cold run covers one of eight cases.
- **First visible text** measures time until the first nonempty visible answer reaches the direct stream or the Relay job record. The clock excludes browser rendering. **Elapsed time** includes file upload into the temporary profile, processing and any automatic retries. For a cold trial the two figures also include the measured command and model readiness time, recorded as `load_s`. Metadata collection is outside those timers.
- **Peak memory** is the highest observed sum of device memory in MiB across the NVIDIA GPUs sampled by `nvidia-smi`. Other programs can affect it and short spikes can be missed. Shared memory and missing readings remain unknown.
- **Scoring** uses simple text checks for the expected calculations and missing evidence. A nonzero exit indicates an incomplete run, error or answer to review. Check the saved first answers for contradictions, guesses and equivalent calculations. Preserve the original file and put corrections in a separate note. A matching score alone cannot authorize a release or model change.

If setup or loading fails, check the running server, selected ID, context and free memory before retrying. The harness does not download a model or change production defaults. After the comparison restore your previous selection in LM Studio. For a regression, keep prior reports and rerun the earlier revision against the same files.

To exercise the score checks, refusal paths and simulated model calls without a live deployment, run the following command.

```powershell
.\.venv\Scripts\python.exe -E -s -B -m unittest tests.test_evaluate
```
