# Downloads, code references and open checks

[Home](../README.md) · [Build guide](BUILD.md) · [First changes](FIRST_BUILD.md) · [Model alternatives](LOCAL_STACK.md)

**Reviewed December 23, 2026.** The repo contains source, plans, samples and previews. Installers, weights, runtime packages and private reports stay on the PC. Official documentation establishes an integration path. Each component still needs to pass its own Windows check.

## First session

| Get or reuse | Why and how to verify |
| --- | --- |
| [GitHub Desktop](https://github.com/apps/desktop) · [Clone instructions](https://docs.github.com/en/desktop/adding-and-cloning-repositories/cloning-and-forking-repositories-from-github-desktop) | Clone Relay-PC or update an existing clean clone. Open the HTML checklist locally. |
| [Windows x64 Python](https://www.python.org/downloads/windows/) | The launcher requires 3.11 or newer. Pick one standard 64-bit interpreter. Record the actual version selected by the launcher. Verify every wheel on Windows. |
| [LM Studio for Windows](https://lmstudio.ai/download?os=windows) · [Server settings](https://lmstudio.ai/docs/cli/serve/server-start) | Start the local server on 127.0.0.1 port 1234. Equivalent CLI if available is `lms server start --bind 127.0.0.1 --port 1234`. Leave network sharing off. |
| [Current local model guidance](MODEL_STATUS.md) | Start with Qwen4 35B Ora for the documented Windows workflow. Check the setup guide for the published release or current source. |
| [NVIDIA measurements](https://docs.nvidia.com/deploy/nvidia-smi/index.html) | Record driver, highest observed dedicated memory and load time. Use Windows Task Manager as a manual cross-check. The current status snapshot cannot measure an entire run. |

### Historical Qwen3.5 9B file checksums

These files are retained for reproduction of the December 23 trials. Qwen3.5 9B is outside the current workflow. **Historical size · approximately 6.55 GB on disk.** Use LM Studio Discover first, avoid duplicate downloads. The SHA-256 values below are the publisher's file digests observed on the review date. A different revision requires a fresh comparison. In PowerShell use [Get-FileHash](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.utility/get-filehash) with `-Algorithm SHA256` on each local file.

| File | Size | Published SHA-256 |
| --- | --- | --- |
| [Qwen3.5-9B-Q4_K_M.gguf](https://huggingface.co/lmstudio-community/Qwen3.5-9B-GGUF/blob/main/Qwen3.5-9B-Q4_K_M.gguf) | 5.63 GB | `cd76ec205963b3b33350093e6904d9de16c4e666fd104e1f632d25c7f15f2a13` |
| [mmproj-Qwen3.5-9B-BF16.gguf](https://huggingface.co/lmstudio-community/Qwen3.5-9B-GGUF/blob/main/mmproj-Qwen3.5-9B-BF16.gguf) | 922 MB | `330d17547bfdbcd0e7a0cb3f4b06b4ceeac0aaa1e449122d9d66ef957aeb74b3` |

Keep both files outside Git. Begin with 8,192 context tokens, one model active. File size does not predict peak VRAM. Use [memory estimation](https://lmstudio.ai/docs/cli/local-models/load) before larger tests. Avoid new hardware or an additional model until a specific measured miss justifies it.

## Offline bundle

**Build instructions for #9. The bundle has not been produced.** First launch currently uses PyPI. Record the exact Windows interpreter, architecture, driver, runtime, package versions and wheel hashes in a private manifest. Stage the installer, runtime, weights, projector, browser assets and any selected speech or recognition files outside source control. Check redistribution terms before packaging anything for others.

On a connected Windows staging machine, use a fresh [build environment](https://docs.python.org/3/library/venv.html) matching the target interpreter. Install a reviewed [pip-tools](https://pip-tools.pypa.io/en/latest/) version there. In an empty staging folder outside the repository containing a copy of [requirements.txt](../requirements.txt), resolve dependencies for that exact target.

```powershell
pip-compile --generate-hashes --output-file requirements-win.lock requirements.txt
python -m pip download --only-binary=:all: --require-hashes -r requirements-win.lock -d wheelhouse
```

After checking both commands succeeded, copy the lock and wheels into a clean disconnected test environment with a matching interpreter. Activate a fresh virtual environment and use the staged folder as the current directory.

```powershell
python -m pip install --disable-pip-version-check --no-index --find-links wheelhouse --only-binary=:all: --require-hashes -r requirements-win.lock
python -m pip check
```

Test a missing wheel separately. Do not fake the bootstrap marker. Integrate the offline path in [patch 2](FIRST_BUILD.md) before treating this as a deployable installer. See [pip downloads](https://pip.pypa.io/en/stable/cli/pip_download/) and [hash checks](https://pip.pypa.io/en/stable/topics/secure-installs/).

**Two offline results** · Record whether Relay functions with outbound access blocked and whether its process group attempts any external request. [LM Studio documents an update check on Windows startup](https://lmstudio.ai/docs/app/offline). For the stricter test include the browser, runtime, updater and plugins in [connection auditing](https://learn.microsoft.com/en-us/windows/win32/fwp/auditing-and-logging). Missing monitoring is pending. An observed attempt fails the stricter test even if blocked. Test [headless hosting](https://lmstudio.ai/docs/developer/core/headless) or [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) separately if necessary. Do not assume either passes without evidence.

## Research by feature

| Issues | Starting point | Check before adopting |
| --- | --- | --- |
| #2, #15, #8 | [unittest discovery](https://docs.python.org/3/library/unittest.html#test-discovery), [SQLite backup](https://www.sqlite.org/backup.html), [release management](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository) | Test a missing test ID, interrupted migration and actual restore. |
| #3, #4, #20 | [Model inventory](https://lmstudio.ai/docs/developer/rest/list), [native chat](https://lmstudio.ai/docs/developer/rest/chat), [tool calls](https://lmstudio.ai/docs/developer/openai-compat/tools), [Pillow](https://pillow.readthedocs.io/en/stable/reference/Image.html) | Use native image input with a data URL and `store: false` for an initial stateless trial. Its response needs its own parser. Keep verified custom tools on the compatible endpoint. Add an explicit image dependency if adopted. |
| #5, #16 | [Model lifetimes](https://lmstudio.ai/docs/developer/core/ttl-and-auto-evict), [ComfyUI routes](https://docs.comfy.org/development/comfyui-server/comms_routes) and [events](https://docs.comfy.org/development/comfyui-server/comms_messages) | Test owned model release and recover final output from history after disconnect. |
| #6, #12, #22 | [SQLite FTS5](https://www.sqlite.org/fts5.html), [pypdf extraction](https://pypdf.readthedocs.io/en/stable/user/extract-text.html), [Docling offline assets](https://docling-project.github.io/docling/usage/advanced_options/), [learning research](LEARNING.md#why-this-approach) | Verify FTS5 in the packaged interpreter. Stage OCR separately for scans. Test project deletion and rule rollback. |
| #7, #11, #19 | [openpyxl](https://openpyxl.readthedocs.io/en/stable/tutorial.html), [Windows UI Automation](https://learn.microsoft.com/en-us/windows/win32/winauto/entry-uiauto-win32), [Playwright browsers](https://playwright.dev/python/docs/browsers), [Sandbox configuration](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-configure-using-wsb-file) | Test the workbook without Office first. Stage a matching browser. Explicitly disable networking and sharing for the isolated worker. Keep code execution off unless isolation is verified. |
| #10, #21 | [Workspace tools and interaction design](WORKSPACE.md), [Playwright tests](https://playwright.dev/python/docs/intro) | Bundle selected assets locally. Test draft persistence, keyboard focus and narrow screens. |
| #13 | [Microphone policy](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Permissions-Policy/microphone), [capture](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia), [whisper.cpp](https://github.com/ggml-org/whisper.cpp), [English model](https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-base.en.bin), [Piper](https://pypi.org/project/piper-tts/), [voice example](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/lessac/medium) | Try CPU speech first. Stage the voice ONNX file, JSON and model card. Check voice and engine licences independently. Verify Stop and permission denial. |
| #14 | [Time zones](https://docs.python.org/3/library/zoneinfo.html) and [Windows scheduling](https://learn.microsoft.com/en-us/windows/win32/taskschd/task-scheduler-start-page) | Test availability of timezone data on Windows. Stage tzdata if needed. Use the existing worker first. |
| #17, #18 | [Local Git](https://git-scm.com/docs/git-diff), [email parser](https://docs.python.org/3/library/email.parser.html), [iCalendar](https://icalendar.readthedocs.io/en/latest/), [GitHub](https://docs.github.com/en/rest/repos/repos), [Google](https://developers.google.com/identity/protocols/oauth2/native-app), [Microsoft](https://learn.microsoft.com/en-us/graph/auth-v2-user) | Begin with imported data. Live accounts require their own grants. Test disconnect, expiry and ambiguous outcomes with fakes first. |

**Version evidence** · The audited Linux simulation used Python 3.12.16, uvicorn 0.52.1, starlette 1.6.0, openpyxl 3.1.5, python-docx 1.2.0, python-pptx 1.0.2, pypdf 6.21.4, reportlab 4.4.10 and lxml 6.1.1. Resolve the Windows lock separately. Record the exact selected versions and evidence as each integration is tested.
