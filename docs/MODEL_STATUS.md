# Local model status

[Windows setup](../README.md#first-run-on-windows) · [Model settings](MODEL_UPGRADES.md) · [Implementation checkpoint](STATUS.md#implementation-checkpoint)

## Published release and current main

- [Relay v1.0.0](https://github.com/dr3whop/Relay-PC/releases/tag/v1.0.0) is the published Windows installer. Its release notes list LM Studio and Qwen4 35B Ora as separate setup components. Follow the guide for that tag.
- At [PR #394](https://github.com/dr3whop/Relay-PC/pull/394), online semantic routing uses the exact local **Qwen4 35B Ora** identity. The Windows Ora launcher checks local inventory before loading or reusing Ora. It has no automatic Qwen3.5 9B fallback. See [startup checks](../tests/test_startup.py) and [resident model checks](../qwen_runtime.py). Qwen3.5 9B appears in historical trials and older fixtures. It is outside the current workflow.
- Current Models settings can select and calibrate a loaded model. Per-role selection, calibration and restore have their own scope. They do not establish general routing parity for a replacement model or native lifecycle support.

## Native lifecycle under evaluation

The intended integrated options are **Qwen4 35B Ora as primary** and **Muse Glimmer 1.5 30B IQ3_XXS as secondary**. Explicitly load one model, use it, and unload it before loading the other. Live native switching remains unverified.

The [model manager direction in issue #20](https://github.com/dr3whop/Relay-PC/issues/20) also calls for an easier way to add newer local language models and for Relay to work across supported PCs. These are design goals. Onboarding should identify the model and runtime requirements, check the target PC's resources, and qualify the intended capabilities before selection. Compatibility depends on the hardware, runtime and model on that PC.

Standalone Windows trials ran the exact Ora and Muse weights individually in raw text completion. Those smoke runs and offline adapter and interface tests cover separate parts of the experience. The retained Ora trial returned two exact requested labels in one session and the worker exited successfully. Qualification stayed on hold because device-wide free memory did not return to its baseline within the recovery window. That observation alone cannot establish a worker leak.

Native integration, live switching, confirmed recovery and Muse parity as an integrated model remain unverified. Standalone text results do not establish native Chat, vision, tools, reasoning controls or production readiness. Earlier [vision trials](VISION_TRIALS.md) used different model variants.

## Verify a proposed switch

Use matched inputs and model settings within each comparison. Record load, first visible output, final acceptance, unload and physical memory recovery separately. Confirm the previous owner exited and released the shared slot before loading the next model. Keep the last working setup available. See [the evaluation guide](EVALUATION.md).
