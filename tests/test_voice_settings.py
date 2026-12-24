"""Settings, worker selection, device ownership and generated-reply boundaries."""
import base64
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import local_speech
import neural_voice
from relay import Relay
from test_access import ScriptedStudio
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
        self.enterContext(mock.patch("voice_settings._windows",return_value=["David","Zira","Mark"]))

    def test_menu_and_conversation_share_settings_and_mute_before_synthesis(self):
        original=self.pc("home")["voiceSettings"]
        self.assertEqual(len(original["voices"]),7)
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
