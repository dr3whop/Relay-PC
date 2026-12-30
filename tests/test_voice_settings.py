"""Settings, worker selection, device ownership and generated-reply boundaries."""
import base64
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import local_speech
import neural_voice
import relay_commands
from relay import Relay
from tests.test_access import ScriptedStudio
from tests import test_talk_session as talk
from tests import test_desktop_talk as desktop
from tests.test_local_speech import _wav
import voice_settings


class VoiceSettingsTests(TestCase):
    pc=talk.TalkSessionTests.pc
    denied=talk.TalkSessionTests.denied
    dispatch=talk.TalkSessionTests.dispatch
    say=talk.TalkSessionTests.say
    start=talk.TalkSessionTests.start
    status=talk.TalkSessionTests.status
    grant=talk.TalkSessionTests.grant
    working=talk.TalkSessionTests.working
    project_post=talk.TalkSessionTests.project_post

    def setUp(self):
        talk.TalkSessionTests.setUp(self)
        self.natural=self.enterContext(mock.patch("neural_voice.available",return_value=True))
        self.british=self.enterContext(mock.patch("neural_voice.british_available",return_value=True))
        self.enterContext(mock.patch("voice_settings._windows",return_value=["David","Zira","Mark"]))

    def test_menu_and_conversation_share_settings_and_mute_before_synthesis(self):
        original=self.pc("home")["voiceSettings"]
        self.assertCountEqual([v["id"] for v in original["voices"]],
                              ["heart","michael","bella","adam","nicole","sarah","fenrir","puck",
                               "emma","george","david","zira","mark"])
        self.assertEqual(original["voice"],"heart")
        self.pc("voice_settings",voice="michael",speed=.85)
        self.start()
        self.say("What is the Moon?")
        self.assertEqual(self.voice.call_args.kwargs["voice"],"michael")
        self.assertEqual(self.voice.call_args.kwargs["speed"],.85)
        muted=self.say("Just give me text.")
        self.assertNotIn("audio",muted)
        self.assertFalse(muted["voiceSettings"]["spoken"])
        self.assertNotIn("audio",self.say("What is its orbit?"))
        self.assertEqual(self.voice.call_count,1)
        self.assertTrue(self.status()["active"])
        self.assertEqual(self.say("Switch to Bella")["voiceSettings"]["voice"],"bella")
        self.assertEqual(self.say("Talk faster")["voiceSettings"]["speed"],1)
        self.assertIn("audio",self.say("Turn on your voice"))
        self.assertEqual(self.voice.call_args.kwargs["voice"],"bella")
        self.assertEqual(self.pc("home")["voiceSettings"]["speed"],1)
        self.assertFalse(self.pc("home")["items"])
        self.assertEqual(self.ask.call_count,2)
        self.assertTrue(self.say("Stop")["stopped"])

    def test_conversational_voices_share_talk_selection_and_muted_preview(self):
        settings=self.pc("home")["voiceSettings"]
        choices={v["id"]:v for v in settings["voices"]}
        self.pc("voice_settings",spoken=False,speed=1.15)
        self.start()
        for region,names in (("US",("Nicole","Sarah","Fenrir","Puck")),("UK",("Emma","George"))):
            for name in names:
                with self.subTest(name=name):
                    key=name.lower()
                    self.assertIn(key,choices)
                    self.assertEqual(choices[key]["name"],name)
                    self.assertTrue(choices[key]["description"].endswith(region+" English"))
                    reply=self.say("Switch to "+name)
                    self.assertEqual(reply["voiceSettings"]["voice"],key)
                    self.assertNotIn("audio",reply)
                    self.assertEqual(self.pc("home")["voiceSettings"]["voice"],key)
        self.assertTrue(self.say("Stop")["stopped"])
        self.voice.assert_not_called()
        self.assertEqual(base64.b64decode(self.pc("voice_preview")["audio"]),self.audio)
        self.assertEqual(self.voice.call_args.kwargs["voice"],"george")
        self.assertEqual(self.voice.call_args.kwargs["speed"],1.15)
        self.assertFalse(self.pc("home")["voiceSettings"]["spoken"])
        self.british.return_value=False
        us_only=self.pc("home")["voiceSettings"]
        self.assertEqual(us_only["voice"],"heart")
        self.assertFalse({"emma","george"}.intersection(v["id"] for v in us_only["voices"]))
        self.denied("voice_settings",{"voice":"george"})
        self.british.return_value=True
        self.natural.return_value=False
        self.assertEqual(self.pc("home")["voiceSettings"]["voice"],"david")
        self.denied("voice_settings",{"voice":"george"})
        self.natural.return_value=True
        self.assertEqual(self.pc("home")["voiceSettings"]["voice"],"george")

    def test_setting_during_desktop_work_keeps_task_and_permission(self):
        self.start()
        with self.working():
            self.assertTrue(self.say("Pause",True)["paused"])
            reply=self.say("Change your voice to Michael",True)
            self.assertTrue(reply["paused"])
            self.assertEqual(reply["voiceSettings"]["voice"],"michael")
            self.assertEqual(self.status()["job"],self.jid)
            self.assertTrue(self.status()["desktop"])
            self.assertFalse(self.say("Resume",True)["paused"])
        self.assertEqual(self.r.job(self.jid)["state"],"done")
        self.assertFalse(self.sent)

    def test_direct_desktop_talk_also_supports_spoken_preferences(self):
        self.submit=desktop.DesktopTalkTests.submit.__get__(self)
        with desktop.DesktopTalkTests.working(self):
            result=self.pc("desktop_talk",id=self.jid,text="Mute your voice.")
            self.assertFalse(result["voiceSettings"]["spoken"])
            self.assertNotIn("audio",result)
            self.voice.assert_not_called()
            self.assertTrue(self.pc("desktop_talk",id=self.jid,text="Unmute")["audio"])

    def test_unambiguous_typed_request_saves_once_without_desktop_or_model(self):
        self.r.persist("model","")
        data=dict(prompt="Change your voice.",autoRoute=True,mode="chat",requestId="7"*32)
        first=self.pc("submit",**data)
        self.assertTrue(self.r.process_one())
        row=self.r.job(first["id"])
        self.assertEqual(row["state"],"done",row["error"])
        self.assertIn("Michael",row["answer"])
        self.assertEqual(first,self.pc("submit",**data))
        self.assertFalse(self.r.process_one())
        self.assertEqual(self.pc("home")["voiceSettings"]["voice"],"michael")
        self.assertFalse(self.r.desktop.tasks)
        self.voice.assert_not_called()

    def test_style_change_and_help_stay_separate_from_input_actions(self):
        self.start()
        self.say("Keep your answers short")
        self.assertEqual(self.pc("home")["replyStyle"]["length"],"brief")
        self.say("How big is Earth?")
        self.assertIn("keep it short",self.ask.call_args.args[2][0]["content"])
        self.assertIn("Relay update",self.say("Modify your own code to open Firefox")["message"])
        self.assertEqual(self.ask.call_count,1)
        self.assertFalse(self.pc("home")["items"])

    def test_auto_and_talk_read_project_improvements_without_changing_preferences(self):
        before=self.pc("home")
        session=self.start()
        message="Try a calculator check on a different pair of numbers."
        with mock.patch("learning.improvement_reply",return_value=message) as summary:
            self.assertEqual(self.say("What have you learned?")["message"],message)
            self.assertFalse(session.history or session.job or self.pc("home")["items"])
            self.r.persist("model","")
            receipt=self.pc("submit",prompt="How can you improve yourself?",autoRoute=True,mode="chat")
            self.assertTrue(self.r.process_one())
            row=self.r.job(receipt["id"])
            self.assertEqual(row["state"],"done",row["error"])
            self.assertEqual(row["answer"],message)
            self.assertEqual(summary.call_count,2)
            for call in summary.call_args_list:
                core,actor,project,version=call.args
                self.assertIs(core,self.r)
                self.assertEqual((actor["id"],project,version),(session.owner,"owner",0))
        after=self.pc("home")
        self.assertEqual(after["voiceSettings"],before["voiceSettings"])
        self.assertEqual(after["replyStyle"],before["replyStyle"])
        self.assertFalse(self.r.desktop.tasks or self.r.desktop.grants or self.sent)
        self.ask.assert_not_called()

    def test_talk_capability_questions_are_read_only(self):
        before = self.pc("home")
        session = self.start()
        self.grant(True)
        for text, expected in (
            ("Hey Relay, what can you do?", "research"),
            ("What tools do you have?", "desktop"),
            ("Can you search the web?", "public"),
            ("Are you able to do deep research?", "sources"),
            ("Do you have internet access?", "public"),
            ("Can you open apps?", "open apps"),
            ("Can you open websites?", "Open Firefox and go to"),
            ("Could you visit a website in my web browser?", "new tab"),
            ("Okay, can you click buttons on my screen?", "click buttons"),
            ("Can you open apps, please?", "open apps"),
            ("Can you search the web please?", "sources"),
            ("Can you Google something for me?", "search Google"),
            ("Are you able to click buttons on my screen?", "click buttons"),
            ("Do you know how to search Google for something?", "search Google"),
            ("Can you create a Word document?", "Word"),
            ("Can you create a Word doc?", "Word"),
            ("Can you make a PowerPoint?", "PowerPoint"),
            ("Could you generate a slide deck?", "PowerPoint"),
            ("Can you make spreadsheets?", "Excel"),
            ("Can you analyze files?", "files"),
            ("Can you generate images?", "ComfyUI"),
            ("Can you make videos?", "video"),
            ("Can you make images and videos?", "ComfyUI"),
            ("Could you generate a photo?", "ComfyUI"),
            ("Can you research a topic and then write a paper?", "research"),
            ("Can you hand off research to writing?", "Word"),
            ("Can you hand tasks off to other models?", "reasoning model"),
            ("Can you hand off a task to another AI model?", "reasoning model"),
            ("Can you use a stronger model?", "current model"),
            ("Can you use a larger model?", "current model"),
            ("Can you use a stronger local model?", "current model"),
        ):
            with self.subTest(text=text):
                reply = self.say(text, desktop=True)
                self.assertNotIn("job", reply)
                self.assertIn(expected, reply["message"])
                self.assertLessEqual(len(reply["message"]), 300)
        after = self.pc("home")
        self.assertEqual(after["voiceSettings"], before["voiceSettings"])
        self.assertEqual(after["replyStyle"], before["replyStyle"])
        self.assertFalse(session.history or session.job or after["items"])
        self.assertFalse(self.r.desktop.tasks or self.r.desktop.grants or self.sent)
        self.ask.assert_not_called()

    def test_desktop_capability_reflects_both_grants_without_running_the_example(self):
        self.start()
        for enabled, per_turn in ((False, True), (True, False), (True, True), (False, False)):
            self.grant(enabled)
            for question in ("Can you search Google?", "Can you see my screen?", "Can you open websites?"):
                reply = self.say(question, desktop=per_turn)
                self.assertNotIn("job", reply)
                self.assertIn("enabled" if enabled and per_turn else "off", reply["message"])
        self.assertFalse(self.pc("home")["items"] or self.sent)
        self.ask.assert_not_called()
        request = "Can you search Google for black holes?"
        self.assertIn("desktop actions", self.say(request, desktop=True)["message"])
        with self.working(request):
            self.assertIn("black holes", self.r.job(self.jid)["prompt"])
        for concrete in ("Can you search the web for black holes?", "Can you open Firefox?",
                         "I want you to open Firefox and go to example.org", "Can you open example.org?",
                         "Open example.org in Firefox", "Press Enter", "You didn't press Enter in my spreadsheet.",
                         "Can you create a Word document about Jupiter?", "Can you animate this image?",
                         "Can you make a PowerPoint about Jupiter?", "Can you generate a photo of a tree?",
                         "Can you research Saturn and write a paper?", "Can you turn that research into slides?",
                         "Can you analyze samples.csv?", "Can you use a reasoning model to compare two plans?",
                         "Say ‘Can you search Google?’", "What can you do to improve yourself?"):
            self.assertIsNone(relay_commands.capability(concrete), concrete)

    def test_missed_browser_actions_explain_a_fresh_request_without_replaying_input(self):
        session = self.start()
        for enabled, per_turn in ((False, True), (True, False), (True, True), (False, False)):
            self.grant(enabled)
            for text, expected in (
                ("You never open Example.org on my web browser.", "new tab"),
                ("You typed example.org in the browser, but you didn't push enter.", "Enter"),
                ("You typed the address but didn’t press Enter.", "Enter"),
            ):
                with self.subTest(text=text, enabled=enabled, per_turn=per_turn):
                    reply = self.say(text, desktop=per_turn)
                    self.assertNotIn("job", reply)
                    self.assertIn(expected, reply["message"])
                    self.assertIn("Open Firefox and go to", reply["message"])
                    self.assertIn("enabled" if enabled and per_turn else "off", reply["message"])
                    self.assertNotIn("example.org", reply["message"].lower())
        self.assertFalse(session.history or session.job or self.pc("home")["items"])
        self.assertFalse(self.r.desktop.tasks or self.r.desktop.grants or self.sent)
        self.ask.assert_not_called()

    def test_auto_capabilities_answer_locally_without_a_model_or_permission_claim(self):
        self.r.persist("model", "")
        with mock.patch("web_lookup.search") as lookup:
            for question, expected in (("What are your capabilities?", "research"),
                                       ("Can you search Google?", "permission"),
                                       ("Can you open websites?", "permission"),
                                       ("You never opened example.org in Firefox.", "permission"),
                                       ("You typed example.org but didn't hit Enter.", "permission"),
                                       ("Can you search the web?", "sources"),
                                       ("Can you create a Word doc?", "Word"),
                                       ("Can you make a PowerPoint?", "PowerPoint"),
                                       ("Can you create pictures or videos?", "ComfyUI"),
                                       ("Can you do research and write a paper?", "reasoning model"),
                                       ("Can you hand research off to another model?", "Word"),
                                       ("Can you delegate tasks to other models?", "reasoning model")):
                receipt = self.pc("submit", prompt=question, autoRoute=True, mode="chat")
                row = self.r.job(receipt["id"])
                if question == "What are your capabilities?":
                    self.assertEqual(row["context"].get("capabilityOverview"), "personal")
                    self.assertFalse(self.r.process_one())
                else:
                    self.assertEqual(row["state"], "queued")
                    self.assertTrue(self.r.process_one())
                    row = self.r.job(receipt["id"])
                self.assertEqual(row["state"], "done", row["error"])
                self.assertIn(expected, row["answer"])
                self.assertNotIn("enabled", row["answer"])
                self.assertNotIn("handoff", row["context"])
                self.assertNotIn("webQuery", row["context"])
            lookup.assert_not_called()
        self.assertFalse(self.r.desktop.tasks or self.r.desktop.grants or self.sent)
        self.voice.assert_not_called()

    def test_queued_improvement_request_rechecks_project_before_reading(self):
        receipt=self.pc("submit",prompt="Suggest an improvement",autoRoute=True,mode="chat")
        self.assertIn("relaySetting",self.r.job(receipt["id"])["context"])
        self.pc("spaces",op="create",name="Workshop",version=0)
        with mock.patch("learning.improvement_reply") as summary:
            self.assertTrue(self.r.process_one())
            self.assertEqual(self.r.job(receipt["id"])["state"],"failed")
            summary.assert_not_called()

    def test_preview_is_fixed_and_only_by_request(self):
        self.pc("voice_settings",voice="adam",spoken=False)
        self.voice.assert_not_called()
        self.denied("voice_preview",dict(text="Do this instead."))
        self.assertEqual(base64.b64decode(self.pc("voice_preview")["audio"]),self.audio)
        self.assertEqual(self.voice.call_args.args,(voice_settings._PREVIEW,))
        self.assertEqual(self.voice.call_args.kwargs["voice"],"adam")
        self.assertFalse(self.pc("home")["voiceSettings"]["spoken"])

    def test_invalid_missing_and_stale_pc_requests(self):
        for bad in ({},{"voice":"unknown"},{"voice":[]},{"speed":True},{"speed":.1},{"spoken":1},
                    {"path":"example"},{"desktop":True},{"voice":"heart","text":"anything"}):
            self.denied("voice_settings",bad)
        self.natural.return_value=False
        self.denied("voice_settings",{"voice":"heart"})
        self.assertEqual(self.pc("home")["voiceSettings"]["voice"],"david")
        with self.assertRaises(ValueError):
            self.r.dispatch("voice_settings",{"spoken":False},"paired",{"id":"other"})
        self.r.offline=True
        self.denied("voice_settings",{"spoken":False})
        self.denied("voice_preview",{})
        self.voice.assert_not_called()


class VoiceWorkerTests(TestCase):
    def test_prepare_text_keeps_prose_and_removes_markdown_urls_and_citations(self):
        examples = [
            ("## **Results**\n* Read the [full report](https://example.org/a_(b)) [1, 3–5].",
             "Results Read the full report."),
            ("Try `Relay`.\n```python\nprint('skip')\n```\nThen continue [^note].\n[^note]: Source",
             "Try Relay. Then continue."),
            ("Start at <https://example.org>. Next, see (www.example.org/path) 【source】.",
             "Start at example.org. Next, see (example.org)."),
            ("**7 * 8** equals 56. [Report][ref]\n[ref]: https://example.org",
             "7*8 equals 56. Report"),
            ("https://example.org\n~~~text\nno speech", "example.org"),
        ]
        for raw, spoken in examples:
            with self.subTest(raw=raw):
                self.assertEqual(neural_voice.prepare_text_for_speech(raw), spoken)

    def test_prepare_text_keeps_domains_labels_and_sentence_punctuation(self):
        examples = [
            ("### **Release notes** ###\r\n\r\n"
             "See **https://www.Example.org:443/docs_(draft)?mode=full*#start**, then "
             "[read the guide](https://docs.example.org/start) [2—4].",
             "Release notes See example.org, then read the guide."),
            ('Try "https://example.org/first", or `https://example.net/next`?',
             'Try "example.org", or example.net?'),
            ("Check <https://example.org/path?>, then check www.example.net!",
             "Check example.org, then check example.net!"),
        ]
        for raw, spoken in examples:
            with self.subTest(raw=raw):
                self.assertEqual(neural_voice.prepare_text_for_speech(raw), spoken)

    def test_regional_voice_models_keep_their_own_accent(self):
        import sys
        engine=mock.Mock(__version__="2.0.4")
        engine.OfflineTts.return_value.num_speakers=54
        engine.OfflineTts.return_value.sample_rate=24000
        with mock.patch.dict(sys.modules,{"sherpa_onnx":engine}), mock.patch.object(sys,"path",sys.path.copy()):
            for name,sid,region in (("nicole",6,"us"),("sarah",9,"us"),("fenrir",14,"us"),
                                    ("puck",18,"us"),("emma",21,"gb"),("george",26,"gb")):
                with self.subTest(name=name):
                    self.assertEqual(neural_voice.SPEAKERS[name],sid)
                    neural_voice._load(Path("voices"),name)
                    lexicons=engine.OfflineTtsKokoroModelConfig.call_args.kwargs["lexicon"].split(",")
                    self.assertEqual(Path(lexicons[-1]).name,f"lexicon-{region}-en.txt")
                    self.assertEqual(Path(lexicons[0]).resolve(),neural_voice.EXTRA_WORDS.resolve())

    def test_spoken_contractions_and_voice_names_reach_the_lexicon(self):
        spoken=neural_voice.spoken_numbers("I’m here. That’s $12.50. What’s next?")
        self.assertEqual(spoken,"I'm here. That's twelve dollars and fifty cents. What's next?")
        words={line.split()[0] for line in neural_voice.EXTRA_WORDS.read_text(encoding="utf8").splitlines()}
        self.assertTrue({"nicole","fenrir","zira","that's","what's","here's"} <= words)

    def test_spoken_numbers_use_english_words_for_the_natural_voice(self):
        for caption,spoken in [
                ("7 times 8 is 56.","seven times eight is fifty six."),
                ("7 × 8 = 56.","seven times eight equals fifty six."),
                ("7*8=56","seven times eight equals fifty six"),
                ("4 ÷ 2 = 2.","four divided by two equals two."),
                ("0.9 kilograms at $20.","zero point nine kilograms at twenty dollars."),
                ("$1.01 and $5.90","one dollar and one cent and five dollars and ninety cents"),
                ("-12.50%","negative twelve point five zero percent"),
                ("1,254,390","one million two hundred fifty four thousand three hundred ninety"),
                ("007","zero zero seven"),("Ready.","Ready.")]:
            self.assertEqual(neural_voice.spoken_numbers(caption),spoken)
        self.assertEqual(neural_voice.spoken_numbers("9"*80).split(),["nine"]*80)

    def test_only_the_spoken_copy_is_expanded_inside_the_worker(self):
        import io, json
        reader=mock.Mock()
        reader.generate.return_value.sample_rate=24000
        stdin=mock.Mock(buffer=io.BytesIO(json.dumps(dict(
            voice="heart",speed=1,text="**7 times 8** is 56 [1]. See https://example.org/math.\n"
            "```text\nSkipped\n```")).encode()))
        with mock.patch.object(neural_voice,"available",return_value=True), \
             mock.patch.dict(neural_voice.sys.modules,{"sherpa_onnx":mock.Mock()}), \
             mock.patch.object(neural_voice,"_load",return_value=reader) as load, \
             mock.patch.object(neural_voice,"_convert",return_value=b"test"), \
             mock.patch.object(neural_voice.sys,"argv",["worker"]), \
             mock.patch.object(neural_voice.sys,"stdin",stdin),mock.patch.object(neural_voice.sys,"stdout"):
            neural_voice._main()
        load.assert_called_once_with(neural_voice.folder(),"heart")
        config=reader.generate.call_args.kwargs["config"]
        reader.generate.assert_called_once_with("seven times eight is fifty six. See example.org.",config=config)
        self.assertEqual((config.sid,config.speed,config.silence_scale),(3,1.0,.45))
        self.assertEqual(config.extra,{"min_words_in_sentence":"12","max_words_in_sentence":"32"})

    def test_preferences_survive_restart_and_absent_pack(self):
        with TemporaryDirectory() as path,mock.patch("neural_voice.available",return_value=True) as present:
            r=Relay(Path(path),ScriptedStudio())
            try:
                user=r.auth("desktop",r.login("desktop",r.pin)["token"])
                r.dispatch("voice_settings",dict(voice="bella",speed=1.15,spoken=False),"desktop",user)
            finally:
                r.close()
            r=Relay(Path(path),ScriptedStudio())
            try:
                current=voice_settings.settings(r)
                self.assertEqual((current["voice"],current["speed"],current["spoken"]),("bella",1.15,False))
                present.return_value=False
                self.assertNotIn(voice_settings.settings(r)["voice"],neural_voice.SPEAKERS)
                self.assertFalse(voice_settings.settings(r)["spoken"])
                present.return_value=True
                self.assertEqual(voice_settings.settings(r)["voice"],"bella")
            finally:
                r.close()

    def test_workers_receive_only_the_selected_voice_and_checked_text(self):
        with mock.patch("local_speech._isolated",return_value=(0,_wav())) as windows, \
             mock.patch("neural_voice.run",return_value=_wav()) as natural:
            self.assertEqual(local_speech.synthesize("Sample",voice="mark",speed=1.15),_wav())
            self.assertTrue(windows.call_args.args[0].startswith(b"@mark:115:"))
            self.assertEqual(local_speech.synthesize("Sample",voice="bella",speed=.85),_wav())
            natural.assert_called_once_with("Sample","bella",.85,None)
            for kw in (dict(voice="unknown"),dict(speed=True),dict(speed=4)):
                with self.assertRaises(ValueError):
                    local_speech.synthesize("Sample",**kw)
            natural.return_value=b"truncated"
            with self.assertRaises(ValueError):
                local_speech.synthesize("Sample",voice="heart")
            self.assertEqual(windows.call_count,1)
