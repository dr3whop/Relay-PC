# iPhone Safari compatibility

[Windows setup](../README.md) · [Pair an iPhone](../START_HERE.html#pair-an-iphone) · [Current status](STATUS.md)

| CSS viewport | Coverage |
| --- | --- |
| 320 × 640 | Narrow viewport regression case |
| 375 × 667 | Short iPhone viewport |
| 375 × 812 | Compact iPhone viewport |
| 390 × 844 | Standard iPhone viewport |
| 402 × 874 | iPhone 17 Pro 6.3-inch viewport |
| 440 × 956 | Pro Max viewport |

The shell opts into edge-to-edge layout with `viewport-fit=cover`. `web/mobile.css` contains the shared safe-area variables, mobile focus targets and field sizing. The shell and drawers fit the dynamic viewport. `web/mobile-viewport.js` augments `100dvh` with the visible height and top offset when the keyboard resizes or pans the page, and yields to browser zoom. Text inputs use at least 16px on mobile. The composer gives the textarea a full-width row. It grows from one line to five, with the tools and microphone in a separate action row. Collapsing keeps the draft. [WebKit safe areas](https://webkit.org/blog/7929/designing-websites-for-iphone-x/) · [WebKit dynamic viewport units](https://webkit.org/blog/12445/new-webkit-features-in-safari-15-4/)

The paired browser follows the device's system theme. Secondary controls, disclosures and status cards share the same panel and text colors. The composer tools include an explicit camera picker and the ordinary file picker. Read aloud unlocks an audio context during the tap and then plays the synthesized reply through that context. If browser policy blocks automatic playback, tap **Tap to play audio** to play the prepared reply. The server accepts only an eligible saved answer owned by the current session.

`web/connection.js` checks `/api/status` on foregrounding, back-forward cache restore, focus and network recovery. An authenticated server-sent event stream carries a ready event and heartbeats. Both endpoints use the existing device session. The browser aborts the stream in the background and retries with a delay when it closes. A successful check pulls current job state through the existing polling path. Reconnection leaves accepted jobs and drafts in their existing storage.

| Paired browser | Scope |
| --- | --- |
| Chat, weather and public web research | A separate chat workspace. Research uses the current public query and reports source links. |
| Memory | Device-owned facts. A PC owner can separately grant read access to saved Personal facts. |
| Files and audio | Upload, view and download the device's files. Play eligible replies from that device. |
| Still images | Generate a new image with configured local ComfyUI and the Media pack, or find a credited public Wikimedia photo. Both results stay in the paired Workspace. |
| PC status | The paired connection receipt. Detailed hardware telemetry, Live Desktop, Library and Schedules are available on the PC. |

## Verify and roll back

Run `Check.cmd --no-pause` for Python and Node regressions. Install Playwright in the development environment and run `python -m playwright install webkit` followed by `python tests/mobile_webkit_audit.py`. Windows CI runs the same matrix against an isolated Relay profile and a loopback proxy that simulates Tailscale Serve headers. Each viewport runs with touch, 3× device scale, both color schemes and both session scopes. The audit checks visible text against computed background colors, shell overflow, touch spacing, injected keyboard and safe-area geometry, and authenticated reconnection. The paired workflow also covers the camera file chooser, upload/download round trips, WAV response validation and the explicit playback control when automatic playback is blocked. [Playwright device emulation](https://playwright.dev/python/docs/emulation)

Run the installed matrix using `--installed` and the already configured private Serve origin. Enter the code from **Show connection code** at the hidden prompt. On a physical iPhone, test locking and unlocking, Safari toolbar expansion, keyboard dismissal, camera and photo-library selection, and playback with sound enabled. Those checks exercise iOS and the real network outside the emulated matrix.

Revert the change as a unit to restore the previous frontend, stream endpoints and paired capability behavior. The change uses the existing session and workspace tables.
