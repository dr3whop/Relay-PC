"""No audio, active window or local server is needed to exercise model arbitration."""
import json
from threading import RLock
from types import SimpleNamespace
from unittest import TestCase, mock

import desktop_talk as talk
from model import Studio


class ReplyTests(TestCase):
    def setUp(self):
        self.core = SimpleNamespace(lock=RLock(),studio=Studio())
        self.task = SimpleNamespace(guide=False,automatic=True)
        self.job = dict(prompt="Open Firefox",context={},events=["Step 1 · Started a browser"])
        self.live = SimpleNamespace(stage="Reading the selected window")
        self.channel = talk.Conversation(self.core,self.task,self.job,self.live,lambda:None,mock.Mock())
        self.enterContext(self.channel.attach())
        self.enterContext(self.channel.share_model())
        self.channel.selected = "qwen3.5-local"
        self.payloads = []
        self.loaded = [{"id":"resident"}]
        self.reply = dict(finish_reason="stop",message=dict(content="Use Ctrl+D."))
        self.http = self.enterContext(mock.patch.object(Studio,"http",side_effect=self.respond))

    def respond(self,path,payload=None,**kwargs):
        if payload is None:
            self.assertEqual(path,"/api/v1/models")
            body = dict(models=[dict(key=self.channel.selected,type="llm",loaded_instances=self.loaded)])
        else:
            self.assertEqual(path,"/v1/chat/completions")
            self.payloads.append(payload)
            body = dict(choices=[self.reply])
        response = mock.Mock()
        response.read.return_value = json.dumps(body).encode()
        return mock.Mock(),response

    def answer(self):
        return talk._answer(self.channel,"What is the shortcut?",lambda:False)

    def test_turn_uses_only_the_resident_model_and_three_recent_pairs(self):
        for i in range(4):
            self.channel.history.append((f"Question {i}",f"Reply {i}"))
        self.assertEqual(self.answer(),"Use Ctrl+D.")
        data, = self.payloads
        self.assertEqual(data["model"],"resident")
        self.assertEqual(data["reasoning_effort"],"none")
        self.assertLessEqual(data["max_tokens"],128)
        self.assertNotIn("tools",data)
        self.assertNotIn("Question 0",str(data))
        self.assertIn("Question 1",str(data))
        self.assertIn("Reply 3",str(data))
        self.assertIn("Open Firefox",str(data))
        self.assertEqual(self.job["prompt"],"Open Firefox")
        self.assertIsNone(self.core.studio.active)

    def test_long_spoken_reply_ends_at_a_sentence_or_word_boundary(self):
        first="Trees stop making chlorophyll. The green color fades."
        self.reply["message"]["content"]=first+" More detail "*36
        self.assertEqual(self.answer(),first)
        self.reply["message"]["content"]="orange "*48
        shortened=self.answer()
        self.assertLessEqual(len(shortened),300)
        self.assertTrue(shortened.endswith("orange…"))
        self.reply["message"]["content"]="a"*299+"."
        self.assertEqual(self.answer(),self.reply["message"]["content"])
        self.reply["message"]["content"]=first+" More detail "*36+"<unsafe>"
        self.assertIn("selected window",self.answer())

    def test_automatic_voice_previews_long_answers_without_changing_display_text(self):
        stopped=lambda: False
        first="Water evaporates when the sun heats it."
        clause="Sunlight provides the energy for the water cycle"
        with mock.patch.object(talk.voice_settings,"audio",return_value=b"wave") as voice:
            for message,prefix in ((first+" More details"*24,first),
                                   (clause+": "+"vapor rises, "*25,clause),
                                   ("evaporation "*24,"evaporation"),(first,first)):
                result=talk.speak(self.core,dict(message=message),stopped)
                self.assertEqual(result["message"],message)
                self.assertIn("audio",result)
                played=voice.call_args.args[1]
                self.assertIs(voice.call_args.args[2],stopped)
                self.assertTrue(played.startswith(prefix))
                self.assertLessEqual(len(played),220)
                if message==first:
                    self.assertEqual(played,message)
                else:
                    self.assertIn("on screen",played)

    def test_no_reservation_or_no_loaded_instance_never_starts_another_model(self):
        self.channel.reserved = False
        self.assertIn("selected window",self.answer())
        self.http.assert_not_called()
        self.channel.reserved = True
        self.loaded.clear()
        self.assertIn("selected window",self.answer())
        self.assertEqual(self.payloads,[])

    def test_busy_model_returns_progress_and_does_not_interrupt_operator(self):
        gate=mock.Mock()
        gate.acquire.return_value=False
        with mock.patch.object(self.core.studio,"desktop_turn",gate):
            self.assertIn("selected window",self.answer())
            gate.acquire.assert_called_once_with(timeout=2.5)
            gate.release.assert_not_called()
        self.http.assert_not_called()

    def test_cancelled_or_timed_out_response_releases_turn(self):
        talk._answer(self.channel,"What time is it?",lambda:True)
        self.http.assert_not_called()
        self.http.side_effect=TimeoutError
        self.assertIn("selected window",self.answer())
        self.assertFalse(self.core.studio.desktop_turn.locked())

    def test_commands_are_whole_phrases_and_never_parsed_from_a_model_answer(self):
        for text in ("never stop","how do I pause?","move right then click","stop and submit","do not resume"):
            self.assertIsNone(talk._command(text))
        for phrase,intent in (("Relay, pause the task.","pause"),("Please resume.","resume"),
                              ("Stop!","stop"),("What's next?","next"),("Move right","right")):
            self.assertEqual(talk._command(phrase),intent)
        self.reply["message"]["content"]="Stop."
        self.assertEqual(self.answer(),"Stop.")
        self.channel.stop.assert_not_called()
        self.assertFalse(self.channel.paused)

    def test_rejects_tools_markup_and_incomplete_answers(self):
        for message in ({"tool_calls":[1],"content":"cancelled"},
                        {"function_call":{"name":"cancel"},"content":"done"},
                        {"content":"<speak>Hello</speak>"},{"content":"<think>hidden"}):
            self.reply["message"]=message
            self.assertIn("selected window",self.answer())
        self.reply.update(message={"content":"Partial"},finish_reason="length")
        self.assertIn("selected window",self.answer())
        self.reply.update(message={"content":"<think>private</think>Short."},finish_reason="stop")
        self.assertEqual(self.answer(),"Short.")

    def test_private_stages_and_sensitive_request_stay_out_of_context(self):
        self.live.stage="Switch to private-title · 7s left"
        self.job["prompt"]="Write the password secret-string"
        self.job["events"]=["Step 3 · typed private-text"]
        spoken=self.channel._status("status")
        self.assertIn("3 steps",spoken)
        self.answer()
        for word in ("private-title","secret-string","private-text"):
            self.assertNotIn(word,spoken+str(self.payloads))
