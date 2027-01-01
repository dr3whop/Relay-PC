# Live Desktop for Windows

## Start normally

Use `Start.cmd` or the configured `Start with Qwen.cmd`. After an update, stop
the previous instance and restart once. Open the PC page and reload it to
pick up the new controls. **Personal → Live Desktop** is in the mode menu.
The **Read exact text** shortcut appears with one image in a fresh Chat.
The separate preview is optional.

## Talk with Relay

New chats on the regular Personal PC page start in **Auto**. Type the goal directly. Click **Auto** to start Talk or expand **Choose a tool for this chat**. A manual choice stays with the chat in this browser. Return through **Use Auto**. Live Desktop stays a one-task choice. A tool choice never grants desktop access. Scheduled work, linked chats, branches and explicit PC file targets keep their own controls.

### Ask for research and use images

In Personal Auto or Talk with Relay, start with “Research the polar ice on Mars.” Then describe what you need to hand in, such as “My astronomy class needs a finished piece with a thesis, supporting paragraphs and a conclusion.” Relay can use the same sources to write a paper without another lookup. While research is running, use **Steer** or say the new direction in Talk. For a different subject, start a new request. Check the citations and length before submitting the paper.

Ask “Can you hand research to another model?” for an explanation. Choose a manual mode to keep control of the destination. If the local planner is unavailable, use an explicit request such as “Turn those findings into a Word document.”

Ask “What can you do?” or “Can you search Google?” for a description of the tools and current desktop permission. To start a search, include the topic. “Can you read my screen?” explains access. “Read my screen” asks for a read-only inspection.

Describe the task and what you want back. For example, “Research Hubble vs Webb, compare their observing wavelengths, then save a Word document with citations.” Relay looks up the public topic, supplies the results to the local model and prepares the document. With verified copies enabled, check the file in Relay Files. Otherwise open the preview to review it. To use the same sources again, try “Turn that research into slides.”

For decisions with constraints and research summaries in Office files, Relay can borrow the configured reasoning model. Check the task steps for the model actually used. If the larger model is unavailable, the current model can answer. “Stick with the current model” skips a handoff. Supported exact calculations use a calculator. Try “I need exactly 53 pieces. Packs of 8 cost $19, packs of 5 cost $13, and singles cost $4. Which mix minimizes the price? Show the quantities and total.”

For a longer answer to a short question, try “Why are black holes dark?” followed by “Hand that off to the reasoning model.” Use the next turn within two minutes. Relay sends the question to a new saved Chat task. If the question is unavailable, repeat it with “Think deeply about…”

In **Personal → Auto** or **Talk**, Relay recognizes common questions about current facts, releases, prices, news and app instructions. The choice uses wording and can miss a request. Say “Deep research on…” to request it explicitly. Use a public topic without private details.

You can also say “I'd like to do some deep research on Mars.” When a reply discusses moons, ask for an explanation and then “Find an article online about moons.” Relay can search with the earlier public topic to narrow the results. Your explanation stays local. A simple article request returns one link. Expand the source to check whether Relay read a passage or only found a preview. If the search fails, check which provider timed out, returned no results or had no suitable links.

| Try this | What happens |
| --- | --- |
| “What is the latest stable Python release?” | Relay searches for public references before asking the local model. |
| “Deep research on Hubble vs James Webb telescope” | Relay looks for information on the comparison and each telescope. Expand **Page excerpt** or **Search preview** to check the text and date. The date is when Relay retrieved it. |
| “Dig deeper” | Relay repeats the last successful public topic in this conversation and gives new links priority. Results can overlap. |
| “Can you pull Wikipedia up about black holes?” | Relay looks up the article and returns its link. “Search for it” repeats that lookup. |
| “Are you familiar with Futurama?” then “Can you pull me up an article from Wikipedia?” | Relay looks up **Futurama**. If the previous question named two shows, it asks which topic to use. You can always say “Find the Wikipedia article about Futurama.” |
| “Show me that URL again” | Relay displays the saved link. Select it to open your browser. A URL from ordinary model text can be repeated as unverified text. Paste it yourself to request a public page read. |
| “Read that link” or “What does the second link say about gravity?” | Relay fetches the selected public page and uses a passage to answer. If several links match, specify the number. |
| “What’s an event horizon?” followed by “Show me the Wikipedia link again” | Related follow-ups can keep the source available. Name the topic again after switching subjects or ending Talk. |
| “Research the Hubble Space Telescope site:nasa.gov” | Only results at that domain or its subdomains qualify. The search provider still receives the query. |
| “Read https://docs.python.org/3/library/html.parser.html and summarize it” | Relay requests that page directly without submitting the address to search. |
| “Search Google for black holes” | With desktop access, Relay opens a tab in your supported Windows default browser, submits the topic and checks the results title. To choose a browser, say “Open Firefox and search Google for black holes.” Firefox, Chrome, Edge and Brave are supported when available in Relay. |
| “Open Firefox and go to example.org” | With whole-desktop access, Relay gives the browser the HTTPS home page directly. “Visit example.org” uses the supported Windows default. Use a single domain without a path, query or login details. |

**Check the tab.** Relay checks for a changed browser title that matches the site name. Titles can be misleading and redirects can change the address. If Relay cannot confirm it, check the tab before trying again. Saying that Relay missed Enter gives guidance without sending a key to the focused window.

**What leaves the PC.** Regular research sends short queries to Bing or Wikipedia and requests pages from the selected sites. For published studies, Relay sends the topic to Europe PMC and retrieves public article data from PubMed Central. Public sites can see the request and your IP address. The background reader has no signed-in browser session. For an interactive page, ask for a desktop task explicitly. Browser activity uses the chosen browser’s own cookies and history. The local model and saved chat retain their usual scope. A source link lets you check a claim, which can still be wrong. Relay does not train its model on web pages.

**Staying on a subject.** Talk and Personal Auto keep the current subject through pauses, related questions and replies such as “Thanks.” Try “Are you familiar with Futurama?”, ask about the characters and then say “Pull up an article from Wikipedia.” Only the subject goes to the search provider. The local model gets recent messages and a short subject reminder when needed.

Say “Let’s talk about The Simpsons” to switch. “Let’s change the subject” drops the reference. If the topic is unclear, name it in the request. A new chat, a different PC session or ending Talk starts fresh. Talk’s microphone and session limits still apply.

**Stay local.** Include “don’t search” in your question or switch from Auto to manual Chat. The offline launcher disables live research. Saved passages are dated copies. Research filters cannot identify every private detail.

In Personal, start **Talk with Relay** or type in Chat. Try “Look up the Hubble telescope and summarize it.” Then ask “Can you pull up a wiki article of it?” Open the article link in the reply. Say “Write the paper” to use the research in a Word draft. If Relay asks for a subject, name it. A completed search can supply the same public topic to Wikipedia. After a topic change, repeat the subject. Search excerpts and source links stay with the saved task.

Drag an image onto the prompt and wait for the attachment thumbnail. Local images, pasted screenshots and compatible browser images provide pixels for analysis. When a browser gives only an address, Personal can download a direct public HTTPS image up to 8 MB. A protected page, redirect or unsupported format needs an actual image file or copied bitmap.

Try “What's in this picture?” followed by “Animate it for five seconds.” Talk can start with the image in the composer or a recent image in the open chat. Open **Talk settings → Video** or choose **Comfy → Image to video** to check **First frame** and **Video length**. Specify 5 or 10 seconds, or select a one-second preview. The default is 5 seconds. For a multi-shot teaser, use [Cinematic clip](../README.md#make-a-cinematic-clip). Choose **Generate from my prompt** to skip the earlier image. Text to video also supports both durations.

For a paper, try “Research Saturn and write me a paper.” When Talk offers to write about a topic you just named, say “Yes, please” within two minutes. Relay uses its Word tool and shows the result in the captions. A simple writing offer uses local generation. A research offer also searches for the named public topic. Say “No” to drop the offer.

### Move the conversation and choose a voice

Choose **Pop out** on the Talk bar, between the speech bubble and the gear. Drag the separate window by its title bar. You can minimize the original Relay window. Keep its tab open while Talk runs. Choose **Dock** to move Talk back into the page. Closing the separate window ends Talk.

Browsers with Document Picture-in-Picture can keep Talk above other apps. Firefox uses an ordinary movable window. If the browser blocks it, allow pop-ups for Relay and click **Pop out** again.

Inside Relay, drag the bar or focus its heading and use the arrow keys. Hold Shift to move farther. The microphone lights up as you speak. The speech bubble hides or shows captions. Use the gear for voice, reply volume, silence time, video and desktop access.

Move **Reply volume** in the gear menu while Relay is speaking. You can also focus the slider and use the arrow keys. The range goes from silent at 0% to the original level at 100%. The same slider in **Local settings** adjusts the voice preview. This browser remembers the percentage when storage is available. Microphone sensitivity, Read aloud and Windows volume stay the same.

**Pause** turns off microphone input and playback. It drops unfinished speech. Already submitted tasks continue and results appear as text. Click **Resume** to listen again. To stop the work, press **Esc** even when paused.

Uncheck **Voice on** to stop playback and get text replies while the microphone keeps listening. Say “Turn your voice back on” to hear Relay again. You can also use the selector and speed control, or say “List voices,” “Use Bella,” “Talk slower” or “Keep your answers short.” To compare voices, end Talk and use **Local settings → Preview voice**. The preview plays only when clicked, even with text-only replies selected.

The [optional local voice pack](BUILD.md#voice-choices-and-floating-talk) starts with Heart and remembers your choice after restart. For a conversational voice try “Use Sarah” or “Use Puck.” Nicole has a soft, whispery delivery. Other US choices are Michael, Bella, Adam and Fenrir. For British English, try Emma or George. Installed Windows voices remain available. Say “Sound less robotic” to select Sarah when available. Only a direct settings request can change your voice.

### Start a conversation

1. On the Windows PC, open [Relay](http://127.0.0.1:8765/) in **Personal**. Select **Talk with Relay** in the sidebar or mode menu. It starts immediately, even with an empty prompt. Your draft stays put.
2. Allow microphone access if asked. At **Listening**, speak for up to 60 seconds in English. Talk waits for two seconds of silence before transcribing. Choose 1, 2, 3 or 5 seconds under **Wait for silence**. The choice applies immediately and stays in this browser. For longer thinking pauses choose 5 seconds. Wait for **Listening** after each spoken reply.
3. To let Relay see the screen, open programs, switch windows, click and type, close any sensitive windows. While Relay is listening, check **Allow desktop actions for this conversation**. This lets it use the **entire desktop** without asking before each step. Try “Open Firefox” or “What’s on my screen?” Start a longer command with “On my desktop…” Wait for the result before giving another task. Relay keeps listening between tasks.
4. Uncheck **Allow desktop actions for this conversation** to stop desktop work and keep talking. This permission always starts off, even if you have saved full access in a Desktop chat. To restrict control to a single window, use [voice for one task](#talk-during-one-desktop-task).

**Press Esc to end the conversation and stop its work**, even when another app is in front. You can also choose **×** or say **“stop”** while Relay is listening. It ignores the mic during playback, and speech recognition can take a few seconds or miss words. Esc can also reach the foreground app. Check the screen before starting again because Windows may have already accepted an action.

Keep the Relay page open. The microphone can stay on in the background. Others nearby can give commands and hear replies. Speech recognition and playback run on the PC. The conversation panel is temporary. Task requests and results can be saved in chat. [Web research](#ask-for-research-and-use-images) can send public queries to Bing, Wikipedia or Europe PMC and visit sites. Avoid saying private details. Closing the panel, losing contact with Relay or reaching the 45-minute limit ends the session. Check the browser’s microphone indicator after closing it.

If the button is missing, check that you are using the normal PC launcher in **Personal**, with local speech recognition installed. Talk is unavailable in the restricted offline profile, named projects and paired phones. For general questions, load a model in LM Studio and select it under **Chat & documents**. If you prefer to review a draft, use the dictation microphone instead.

### Talk during one Desktop task

Choose **Desktop** or **Live Desktop**, select a window or the entire desktop and type or dictate a request first. For Live Desktop choose **Guide me** or **Act for me**. Switch **Talk with Relay · Off** to **On** before sending. The microphone now follows only that task. In regular Desktop, **End conversation** turns off the mic and lets the job continue. In Live Desktop, clicking any button can also stop the job.

During either kind of conversation, try these phrases while a Desktop task is running.

| Say | What happens |
| --- | --- |
| “What are you doing?” or “What's next?” | Relay describes progress or the next check. |
| “Why?” | Relay explains the current step. For other questions the local model may answer or give a progress update when busy. |
| “Pause” and “Resume” | Hold work at a checkpoint and continue after rechecking permission. An input already sent cannot be undone. If the mic disconnects during a regular Desktop pause, use **Resume task**. |
| “Stop” | Cancel the task and close voice. For immediate interruption of automatic control, use **Esc**. |

Voice cannot approve a pending action or grant permission. A running task does not accept an unrelated new command. The single-task mic turns off when the job finishes, waits for approval, loses its connection, reaches the time limit or you leave the chat. A quick task may finish before a reply is ready.

### Taking control

You can move the mouse. During **Live Desktop**, a physical click, wheel scroll or keypress stops the current task. If you started a standalone conversation, the mic and its desktop permission can remain on after the task stops. Use **Esc** to end both. **Ctrl+Shift+F8** is a backup shortcut for automatic tasks. In regular **Desktop**, stopping an automatic run also revokes the chat’s automatic access. A changed window or focus can still make Relay stop to avoid sending input to the wrong app.

## Playing 2048 by voice

1. Open [2048](https://play2048.co/) in its own Firefox window. Keep the entire grid visible and leave the game tab selected. Open Relay in a different window.
2. In **Personal → Live Desktop**, choose the Firefox window and **Act for me**. Type or dictate **Play 2048 in Firefox until game over**. If you want to speak during play, turn on **Talk with Relay** before **Start control**. Allow microphone access when prompted. Leave the Relay page open.
3. Watch the badge for the next arrow, moves and highest tile. Say **pause**, **resume**, **stop**, **status** or **why**. Try **move left**, **right**, **up** or **down** to request one legal move. When paused, say **resume** to apply a direction. The latest direction replaces any waiting one. Points from merges count only the moves played during this request.
4. Press **Esc** to stop play. Moving the mouse alone leaves the game running. The game ends at a winning 2048 tile or when no moves remain. Relay leaves the result visible. A change of focus, an unclear board or the 45-minute limit can stop play earlier. Check the screen before making a fresh request.

Game directions require a confirmed board. Progress, including some move explanations, stays in the chat. For different desktop work, stop the game and start a new task.

## Try the preview

Stop the running copy with Ctrl+C after its jobs finish. Open **Start Live Preview.cmd**
in the prepared checkout. It uses the existing Python environment and the same
loopback port as Relay. If the port is busy, it stops. The preview keeps its own
database and files in `%LOCALAPPDATA%\RelayDevelopment\LivePreview\RelayPC`.
It does not import existing chats, pairing codes, scheduled work or permissions.
The browser origin is shared. Save unsent drafts and use a separate browser
profile if you want separate browser storage.

Keep the LM Studio server local with a model whose vision support is verified
for this setup. See [current model status](MODEL_STATUS.md) before selecting it. In **Personal → Live Desktop**, select one uncovered
window and check **Guide me** first. In **Chat**, attach one screenshot and
select **Read exact text** to prepare a transcription. Stop the preview before
using the usual launcher again.

The [preview launcher](../Start%20Live%20Preview.cmd) passes only
`--live-preview` to [relay.startup_home](../relay.py). Resolve a fixed folder
under the Windows user profile. Refuse extra arguments or a missing absolute
profile path. Preserve the standard startup path for ordinary launchers.
Verify the two paths using the preview regression and try starting while the
regular port is occupied. No second service or package download should start.
To roll back, close the preview and keep its files separate.

## Entire desktop and Notepad

Choose **Entire desktop** in Live Desktop for one task across apps. Guide me
can mark a visible item without clicking or changing focus. Act for me can
bring a named app forward and switch between eligible windows. After eight
visual steps, it checks the result. If work remains and the screen shows
progress, it can take four more steps at a time, up to sixteen. A command
that only opens or switches apps has an eight-action limit.
Keep private material off screen. Use **Esc**, **Stop** or **Ctrl+Shift+F8**
to end the task. Clicking, scrolling or pressing a key also signals takeover.
Check the last step before starting again. A stop cannot undo an input
already sent to Windows.

1. In [Desktop.offer and start](../desktop.py), issue and consume a separate
   one-use desktop token for the signed-in Personal PC. [Relay.submit and
   desktop_step](../relay.py) check scope, owner and epoch before dispatch
   and input. The ordinary Desktop grants remain separate. Guide has no
   input route. Old, missing and reused grants fail.
2. In [live_desktop.run](../live_desktop.py) reuse the existing enumerated
   Windows targets, [Navigator](../desktop_navigation.py), per-window target
   checks and local GGUF model. A named window is inspected directly when
   unambiguous. A desktop overview uses [Pillow ImageGrab](https://pillow.readthedocs.io/en/stable/reference/ImageGrab.html)
   across monitors. A global point can only guide. Act switches to a verified
   window and rechecks a new local frame before sending any input. One
   [listener](LIVE_OVERLAY.md) spans every switch. Never replay an old click.
   For a primary-screen or default taskbar request, crop the primary screen and
   map its result back into virtual desktop coordinates. Reject changed layouts.
   Guide retries a malformed model reply at most once on the same frame.
3. For Windows Notepad, check focus, exact click target and emptiness on
   [Rich Edit controls](https://learn.microsoft.com/en-us/windows/win32/controls/about-rich-edit-controls)
   before entry and verify the value afterwards. Only accept an automatic
   first-line title when the original identity and the edit readback agree.
   For a focused Notepad entry, [desktop_model.propose](../desktop_model.py)
   accepts only literal text or a stop. After a verified entry in a single
   target, check the outcome on a fresh frame. An off-screen point stops
   the task. Maximize the editor and check its contents before retrying.
4. In [desktop_apps.matches](../desktop_apps.py), identify Calculator in a shared
   Windows frame through [child windows](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-enumchildwindows)
   and the [process application ID](https://learn.microsoft.com/en-us/windows/win32/api/appmodel/nf-appmodel-getapplicationusermodelid).
   Reject mixed or changing owners. Ignore quoted literals when resolving app names.
   For a blocked [foreground request](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setforegroundwindow),
   [window_control.activate](../window_control.py) can request
   [UI Automation focus](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomationelement-setfocus)
   on the same verified window once. Recheck cancellation and identity. Stop
   if Windows does not confirm the target. Do not send a shortcut to force focus.
5. Run the Live Desktop simulations, `tests.test_hosted_apps` and Check.cmd. On an empty Notepad tab
   try Guide, Esc, Stop, Ctrl+Shift+F8 and one explicit short text entry. Verify
   the document after each run. Repeat a switch across two disposable apps.
   No new package or schema. For rollback stop Relay, restore the previous
   matched backend, web files and manifest, and restart with the saved data.

## Single window design

Ask “Show me the Ready button” or “Click Ready” on a local practice window.
Guide highlights a point without clicking. Act is a separate explicit request.
A click, scroll, keypress, Stop or Ctrl+Shift+F8 must prevent further inputs.
Moving the pointer alone must leave the task running.
Relay looks at fresh window captures for each step. It uses short microphone
recordings only for requested dictation or [optional desktop conversation](#talk-with-relay). Check the dictation draft before sending.
Never save frames, device events or an automatic Live permission. Ordinary job
text, model ID and action summaries stay in the PC chat.

1. Reuse [Relay.submit and desktop_step](../relay.py), [Desktop.start](../desktop.py),
   the per-session window token, project boundaries and the GPU queue. Add
   desktopAuto=live, desktopLive, desktopGuide and a matching desktopEpoch.
   Validate all flags before any permission change. Consume the chosen window once.
   Never widen a single-window task, remember Live access or resume after restart.
   Store mode flags in job context. Check that the stored flags agree with
   the active task at every input. Reject a busy queue, a paused GPU or a
   start delayed more than five seconds. Select the window again after
   a rejected request. No table migration.
2. Before collecting pixels, require a loaded local GGUF vision instance through
   [LM Studio's local catalog](https://lmstudio.ai/docs/developer/rest/list).
   Keep normal Desktop permissions and the separate restricted offline profile.
   [Studio.http](../model.py) uses loopback. Use the existing local speech services.
   A disconnected PC can run with installed assets. This does not isolate unrelated
   applications or verify network behavior of the entire Windows session.
3. Add [a bounded runner](../live_desktop.py) under the independent
   [emergency shortcut](../desktop_stop.py) and the [overlay](LIVE_OVERLAY.md).
   Use [desktop_model.propose](../desktop_model.py) and
   [desktop_plan.check_target and check_result](../desktop_plan.py) with
   [window_control.capture and apply_step](../window_control.py).
   Refuse Enter, Space and repeated identical actions. Use `_Progress` in
   [live_desktop.py](../live_desktop.py) to track coarse screen changes for
   the current task. At steps 8 and 12, require a separate result check
   identifying unfinished work and a new view on the latest step and at
   least one other of the last four. Stop at 16 even if work remains.
   Retry a rejected proposal or a known pre-input pointer change from a
   fresh observation, at most twice consecutively and five times overall.
   Stop on takeover, ambiguous input delivery or an unsafe target.
   Type only a literal from the request immediately after a click. For standard
   Win32 Edit fields, compare the last click with Windows focus in
   `live_desktop._focused_edit`. On a match, tell the next proposal that
   the click already focused the field and omit the numbered click prompt.
   Do not infer its contents or authorize typing from that hint. Before
   typing, require the clicked child and focus to match again, check for
   an empty value, then compare the literal with a bounded
   [WM_GETTEXT](https://learn.microsoft.com/en-us/windows/win32/winmsg/wm-gettext)
   readback. Custom surfaces use the visual check. A bad proposal, changed window or target, lost focus, stale evidence, revoked
   session, ambiguous result or repeated input ends the run. Start a fresh request
   after checking the actual window. Never replay an uncertain change.
4. Connect the [PC controls](LIVE_UI.md) and the [OCR shortcut](OCR_READING.md).
   Test Windows OCR and local models
   separately on [fixed samples](VISION_TRIALS.md) before changing model roles.
   Use [Meta's Glimmer GGUF](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-GGUF/tree/main)
   and the [Qwen vision pair](LOCAL_STACK.md). Keep the private reports outside Git.

## Proof and rollback

**Desktop macro window verification.** [The app matcher](../desktop_apps.py) recognizes a hosted window using the registered identity of its verified child process. [Activation](../window_control.py) follows changes to the title of the same window, and [macro replay](../desktop_navigation.py) checks the foreground target between steps. An unexpected foreground change stops the sequence before another app launch or input. Run `python -m unittest tests.test_desktop_apps tests.test_desktop_navigation tests.test_desktop_learning tests.test_live_desktop`. On the unlocked PC, repeat the Calculator and Clock sequence, save it as a disposable macro, and verify replay and takeover. Revert the matcher and guard changes together to restore the former behavior.

Run `.\.venv\Scripts\python.exe -E -s -B -m unittest tests.test_live_desktop -v`
and `Check.cmd --no-pause`. Check Guide with a hostile proposed input, expired
tokens, cancellation before commit, an incorrect field and a contradictory readback.
On an unlocked PC use the [disposable practice form](LIVE_SMOKE.md). Verify no submit, stop on
takeover and retry from the observed state. Test voice separately. Keep broad
application coverage, continuous streaming and full network isolation pending
until measured. No dependency upgrade. To roll back stop the job and return
to ordinary Desktop or restore the prior stopped source and web assets together.
Preserve newer data and follow [recovery](RELEASES.md#back-up-and-recover).

## Use the Windows command bar

Start the regular Windows profile with **Start.cmd** or **Start with Qwen.cmd**. Find the Relay logo in the notification area. Right-click it for **Show connection code**, or click it or press **Alt+Space** to open Spotlight and find the same button. The tray menu uses native Windows mouse and keyboard notifications. To choose **Ctrl+/** or **Ctrl+Alt+Space**, start Relay with the corresponding value below. If the shortcut is in use, open the bar from the tray icon.

```powershell
$env:RELAY_TRAY_HOTKEY = 'Ctrl+/'
.\Start.cmd
```

Type a message and choose **Open in Relay** or press Enter. Use **Capture window** for one image of the original active window or **Read selection** for its selected text. Use **Summarize clipboard** or **Paste** for plain text. Bambu and Google Home buttons stage status questions. The browser opens Personal with the draft and any captured image for review. Press Escape to discard the bar draft. Restart and quit wait for active Relay work to finish.
