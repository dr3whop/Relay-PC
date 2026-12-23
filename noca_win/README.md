# NVIDIA NOCA Windows primitives

Relay uses selected Python sources from [NVIDIA NOCA v0.0.1](https://github.com/NVIDIA/NOCA/tree/9f8e5467dd15b950cb00017c225e88d0e4275787/controllers/computer_controller), commit `9f8e5467dd15b950cb00017c225e88d0e4275787`. NVIDIA's copyright and Apache 2.0 terms are in [NOTICE](NOTICE) and [LICENSE](LICENSE). The [upstream notices](THIRD_PARTY_NOTICES.md) refer to the full controller distribution and its original directory layout.

- `native.py` contains `platforms/windows/native.py` with the `RootKind` enum from `contracts/scalars.py` inlined.
- `inputs.py` contains the Win32 record types, constants, key mapping, record builders and batch submission from `services/input_controller.py`. Relay renamed the backend to `WindowsInput` and inlined the `MouseButton` enum from `contracts/scalars.py`.

These modules use Python, Pillow and Windows system libraries. They start no server and contain no model, credentials, browser service or shell. Relay is responsible for user permission, focus and freshness checks, input restrictions, and handling partial dispatch. A physical input batch can take effect even if Windows accepts only some records. Never replay a partially accepted batch.

## Original files

These SHA-256 values identify the upstream files with their original LF line endings before adaptation.

| Source under `controllers/computer_controller` | SHA-256 |
| --- | --- |
| `platforms/windows/native.py` | `6d23d631e2ed07c18c4673e7ffafff255ea85627188b366983c249f8e0060992` |
| `services/input_controller.py` | `8f276860b223a20d0132ef51e21b7b44badf31b8e7ca18c0c8463bfd9236a90f` |
| `contracts/scalars.py` | `b48c57ef5b7cfb0860496642dc8c649b6bf2482879d632a715259d96285af50c` |
