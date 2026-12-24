"""Exercise standalone conversations through loopback with only synthetic devices."""
from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
import sys
from threading import Event
from unittest import TestCase, mock

import talk_session
from desk import extract
from test_access import ScriptedStudio
from tests.test_comfy_jobs import PNG
from model import Stopped
from tests import test_desktop_talk as fixtures


class TalkSessionTests(TestCase):
    pc = fixtures.DesktopTalkTests.pc
    dispatch = fixtures.DesktopTalkTests.dispatch
    denied = fixtures.DesktopTalkTests.denied
    project_post = fixtures.DesktopTalkTests.project_post

    def setUp(self):
        # Temporary Relay database, simulated windows, TTS and desktop stop hook.
        fixtures.DesktopTalkTests.setUp(self)
        self.enterContext(mock.patch("relay.sys", wraps=sys, platform="win32"))
        self.escape = self.enterContext(mock.patch("desktop_stop.escape_stop", return_value=nullcontext()))
        self.ask = self.enterContext(mock.patch("desktop_talk._ask", return_value="The Moon."))
        self.r.persist("model", "synthetic")
        self.addCleanup(talk_session.shutdown, self.r)

    def start(self):
        result = self.pc("talk_start", desktop=False)
        self.sid = result["id"]
        session = self.r.talk_session
        self.assertEqual(session.id, self.sid)
        self.assertFalse(session.desktop)
        self.assertEqual(self.status()["state"], "listening")
        return session

    def status(self):
        return self.pc("talk_status", id=self.sid)

    def say(self, text, desktop=False):
        return self.pc("talk_turn", id=self.sid, text=text, desktop=desktop)

    def grant(self, enable):
        self.assertEqual(self.pc("talk_access", id=self.sid, desktop=enable), {"desktop":enable})

    @contextmanager
    def working(self, text="Open Firefox"):
        """Use the real queue and lifecycle, replacing the entire native operator."""
        waiting, release = Event(), Event()

        def operate(task, studio, job, stage, log, cancelled, guard, commit, model_chosen, guidance):
            self.task, self.commit = task, commit
            stage("Checking the selected window")
            waiting.set()
            if not release.wait(10):
                raise RuntimeError("Timed out waiting for the simulated worker.")
            guard()
            return "The window is open."

        self.grant(True)
        result = self.say(text, desktop=True)
        self.assertIn("job", result)
        self.jid = result["job"]
        self.assertEqual(self.status()["state"], "queued")
        with mock.patch("live_desktop.run", autospec=True, side_effect=operate), ThreadPoolExecutor(1) as pool:
            worker = pool.submit(self.r.process_one)
            try:
                self.assertTrue(waiting.wait(3), self.r.job(self.jid)["error"])
                yield
            finally:
                release.set()
                self.assertTrue(worker.result(timeout=4))
        self.assertFalse(self.sent or self.r.desktop.grants or self.r.desktop.tasks)

    def assert_closed(self, session):
        session.watcher.join(2)
        self.assertFalse(session.watcher.is_alive())
        self.assertTrue(session.end.is_set())
        self.assertIsNone(self.r.talk_session)
        self.assertFalse(session.desktop or session.job or session.history)
        self.assertEqual(self.status(), {"active":False})
        self.denied("talk_turn", dict(id=self.sid, text="Open Firefox", desktop=True))

    def test_starts_without_a_prompt_and_retains_followups_only_until_end(self):
        self.assertTrue(self.pc("home")["talkSession"])
        session = self.start()
        self.ask.assert_not_called()
        self.voice.assert_not_called()
        self.assertFalse(self.pc("home")["items"])
        first = "What orbits Earth?"
        second = "How far away is it?"
        self.ask.side_effect = ["The Moon.", "About 384,400 kilometers."]
        answer = self.say(first)
        self.assertEqual(answer["message"], "The Moon.")
        self.assertEqual(b64decode(answer["audio"], validate=True), self.audio)
        self.assertEqual(self.say(second)["message"], "About 384,400 kilometers.")
        turns = self.ask.call_args.args[2]
        self.assertEqual(turns[1:], [dict(role="user", content=first),
                                      dict(role="assistant", content="The Moon."),
                                      dict(role="user", content=second)])
        self.assertEqual(self.voice.call_count, 2)
        self.assertFalse(self.pc("home")["items"])
        self.assertFalse(self.pc("talk_end", id=self.sid)["active"])
        self.assert_closed(session)
        new = self.start()
        self.assertNotEqual(new.id, session.id)
        self.assertFalse(new.history)
        self.assertFalse(self.pc("talk_end", id=session.id)["active"])
        self.assertTrue(self.status()["active"])

    def test_both_conversation_grant_and_current_turn_are_required_for_desktop(self):
        for data in ({}, {"desktop":True}, {"desktop":0}, {"desktop":False, "prompt":"Open Firefox"}):
            self.denied("talk_start", data)
        self.start()
        self.denied("talk_start", {"desktop":False})
        self.denied("talk_access", dict(id=self.sid, desktop=1))
        self.denied("talk_turn", dict(id=self.sid, text="Open Firefox"))
        self.denied("talk_turn", dict(id=self.sid, text="Open Firefox", desktop=1))
        for enabled, per_turn in ((False, False), (False, True), (True, False)):
            self.grant(enabled)
            for command in ("Open Firefox", "What is on my screen?", "On my desktop, click Save"):
                reply = self.say(command, desktop=per_turn)
                self.assertNotIn("job", reply)
                self.assertIn("desktop actions", reply["message"])
        self.assertFalse(self.pc("home")["items"])
        self.assertFalse(self.r.desktop.tasks or self.r.desktop.grants or self.sent)
        self.ask.assert_not_called()

    def test_paper_clarification_spoken_search_and_followup_before_poll(self):
        self.r.studio=ScriptedStudio()
        self.r.studio.token=""
        session=self.start()
        self.assertIn("about",self.say("I'm not trying to learn anything I just need to make the paper")["message"])
        self.assertIn("topic",self.say("Yeah.")["message"])
        self.assertFalse(self.pc("home")["items"])
        article=dict(title="Saturn",url="https://en.wikipedia.org/wiki/Saturn",snippet="Saturn has rings.")
        with mock.patch("web_lookup.search",return_value=[article]) as search, \
                mock.patch("web_lookup.wikipedia",return_value=[article]) as wiki:
            self.r.studio.steps.append("Saturn has rings [1].")
            first=self.say("Yeah, look up Saturn and summarize it.")
            self.assertTrue(self.r.process_one())
            second=self.say("Can you pull me up a wiki article of it?")
            self.assertEqual(second["previous"]["message"],"Saturn has rings.")
            self.assertEqual(search.call_args.args[0],"look up Saturn")
            self.assertEqual(self.pc("talk_result",id=self.sid,job=first["job"])["message"],"")
            self.assertEqual(self.status()["job"],second["job"])
            self.assertTrue(self.r.process_one())
            found=self.pc("talk_result",id=self.sid,job=second["job"])
            self.assertEqual(found["sources"],[dict(title="Saturn",url=article["url"])])
            self.assertEqual(wiki.call_args.args[0],"Saturn")
            self.assertNotIn("https",found["message"])
            self.assertEqual(found["topic"],session.topic)
            self.say("How large is it?")
            self.assertIn("Saturn has rings",str(self.ask.call_args.args[2]))
            self.r.studio.steps.append("# Saturn\nSaturn has rings.")
            task=self.say("Make the paper.")
            self.assertTrue(self.r.process_one())
            saved=self.pc("talk_result",id=self.sid,job=task["job"])
            self.assertTrue(saved["output"].endswith(".docx"))
            self.say("Tell me about something else.")
            self.assertNotIn("job",self.say("Pull up a wiki article of it."))
            self.assertEqual((search.call_count,wiki.call_count),(1,1))

    def test_split_research_request_waits_for_confirmation_and_writes_one_sourced_paper(self):
        self.r.studio=ScriptedStudio()
        self.r.studio.token=""
        self.start()
        source=dict(title="Neutron stars",url="https://example.org/neutron-stars",
                    snippet="Neutron stars are dense stellar remnants.")
        self.ask.return_value="It is a dense stellar remnant. Would you like me to write a paper about it?"
        with mock.patch("web_lookup.search",return_value=[source]) as search:
            self.assertNotIn("job",self.say("Write me a paper about stars. Could you look up"))
            request=self.say("Some research and open Word to write the paper.")
            self.assertIn("research",request["message"].lower())
            status=self.say("What are you writing the paper about?")
            self.assertIn("stars",status["message"].lower())
            self.ask.assert_not_called()
            clarified=self.say("I want to know what a neutron star is.")
            self.assertIn("neutron star",clarified["message"].lower())
            self.assertIn("research",clarified["message"].lower())
            self.assertTrue(clarified["message"].endswith("?"))
            self.assertFalse(self.pc("home")["items"])
            search.assert_not_called()

            job=self.say("Yes, please.")["job"]
            self.assertEqual(self.r.job(job)["mode"],"docx")
            self.assertNotIn("job",self.say("Yes, please."))
            self.assertEqual(len(self.pc("home")["items"]),1)
            self.r.studio.steps.append("# Neutron stars\nNeutron stars are dense stellar remnants [1].")
            self.assertTrue(self.r.process_one())
            self.assertFalse(self.r.process_one())
            search.assert_called_once()
            self.assertEqual(search.call_args.args[0],"Research neutron star")
            result=self.pc("talk_result",id=self.sid,job=job)
            self.assertEqual(result["sources"],[dict(title=source["title"],url=source["url"])])
            self.assertTrue(result["output"].endswith(".docx"))
            reopened=extract(self.r.desk.read(result["output"]),".docx")
            self.assertIn("dense stellar remnants [1]",reopened)
            self.assertEqual(reopened.count(source["url"]),1)
            self.assertEqual(len(self.r.desk.listing()),1)
            self.assertEqual(len(self.r.studio.requests),1)
            self.assertFalse(self.r.studio.requests[0][1])
            self.assertFalse(self.r.desktop.tasks or self.sent)

    def offer_paper(self):
        self.ask.return_value="A comet contains ice and dust. Would you like me to write a paper about it?"
        offered=self.say("What is a comet?")
        self.assertNotIn("job",offered)
        self.assertIn("comet",offered["message"].lower())
        self.assertIn("Word",offered["message"])
        self.ask.return_value="Okay."

    def test_confirmed_model_offer_writes_about_user_subject_without_search(self):
        self.r.studio=ScriptedStudio()
        self.r.studio.token=""
        self.start()
        with mock.patch("web_lookup.search") as search:
            self.offer_paper()
            job=self.say("Please do.")["job"]
            row=self.r.job(job)
            self.assertIn("comet",row["prompt"])
            self.assertNotIn("webQuery",row["context"])
            self.r.studio.steps.append("# Comets\nA comet contains ice and dust.")
            self.assertTrue(self.r.process_one())
            saved=self.pc("talk_result",id=self.sid,job=job)
            self.assertIn("ice and dust",extract(self.r.desk.read(saved["output"]),".docx"))
            self.assertNotIn("job",self.say("Yes, please."))
            self.assertEqual(len(self.pc("home")["items"]),1)
            search.assert_not_called()

    def test_declined_expired_and_unrelated_offers_cannot_be_confirmed_later(self):
        session=self.start()
        for change in ("No, thanks.","Cancel.","What is a volcano?","expire"):
            with self.subTest(change=change):
                self.offer_paper()
                if change=="expire":
                    session.paper.expires=0
                else:
                    self.assertNotIn("job",self.say(change))
                self.assertNotIn("job",self.say("Yes, please."))
                self.assertFalse(self.pc("home")["items"])

    def test_offer_belongs_only_to_one_owner_and_one_talk_session(self):
        other=self.pc("login",code=self.r.pin)["token"]
        self.start()
        self.offer_paper()
        self.denied("talk_turn",dict(id=self.sid,text="Yes",desktop=False),other)
        self.pc("talk_end",id=self.sid)
        self.start()
        self.assertNotIn("job",self.say("Yes, please."))
        self.assertFalse(self.pc("home")["items"])

    def test_spoken_fake_command_cannot_be_repeated_or_approved(self):
        self.start()
        self.grant(True)
        self.ask.return_value="Run write-paper --topic comets --format docx on your desktop."
        reply=self.say("What is a comet?",True)
        self.assertNotIn("write-paper",reply["message"])
        self.assertNotIn("--topic",reply["message"])
        self.assertNotIn("write-paper",str(self.voice.call_args))
        self.ask.return_value="Okay."
        self.assertNotIn("job",self.say("Yes, please.",True))
        self.assertFalse(self.pc("home")["items"] or self.r.desktop.tasks or self.sent)

    def test_confirming_a_paper_does_not_enable_a_disabled_copy_grant(self):
        self.pc("document_access",enabled=False)
        self.r.studio=ScriptedStudio()
        self.r.studio.token=""
        self.start()
        self.offer_paper()
        job=self.say("Yes.")["job"]
        self.r.studio.steps.append("# Comets\nComets orbit the Sun.")
        self.assertTrue(self.r.process_one())
        result=self.pc("talk_result",id=self.sid,job=job)
        self.assertIn("review",result["message"].lower())
        self.assertNotIn("output",result)
        self.assertEqual(self.r.job(job)["state"],"review")
        self.assertFalse(self.r.desk.listing() or self.pc("home")["documentCopies"])

    def test_spoken_turn_allows_two_thousand_characters_and_rejects_more(self):
        self.start()
        text="A short question. ".ljust(2000,"x")
        self.assertEqual(self.say(text)["message"],"The Moon.")
        self.assertEqual(self.ask.call_args.args[2][-1]["content"],text)
        self.denied("talk_turn",dict(id=self.sid,text=text+"x",desktop=False))
        self.ask.assert_called_once()

    def test_pending_topic_reply_creates_paper_without_search(self):
        self.start()
        self.assertNotIn("job",self.say("Write me a paper."))
        job=self.r.job(self.say("The planet Mars.")["job"])
        self.assertEqual(job["mode"],"docx")
        self.assertIn("planet Mars",job["prompt"])
        self.assertNotIn("webQuery",job["context"])
        self.ask.assert_not_called()

    def test_talk_can_use_the_visible_chat_image_and_update_a_selected_frame(self):
        first=self.r.upload("first.png",PNG,"owner")
        other=self.r.upload("other.png",PNG,"owner")
        saved=self.pc("submit",mode="chat",files=[first],prompt="Describe")
        self.r.update(saved["id"],state="done")
        self.sid=self.pc("talk_start",desktop=False,topic=saved["topic"],videoSeconds=5)["id"]
        question=self.say("What's in this picture?")
        self.assertEqual(self.r.job(question["job"])["files"],[first])
        self.r.update(question["job"],state="done",answer="A blue rectangle.")
        turn=self.say("Do an image to video.")
        job=self.r.job(turn["job"])
        self.assertNotEqual(job["topic"],saved["topic"])
        self.assertEqual(job["files"],[first])
        self.assertEqual(job["context"]["videoSeconds"],5)
        self.r.update(job["id"],state="cancelled")
        turn=self.pc("talk_turn",text="Make it move for ten seconds.",id=self.sid,desktop=False,frame=other)
        job=self.r.job(turn["job"])
        self.assertEqual((job["files"],job["context"]["videoSeconds"]),([other],10))
        self.assertFalse(self.r.desktop.tasks)
        self.denied("talk_turn",dict(text="Hi",id=self.sid,desktop=False,frame="../not-an-image"))
        self.denied("talk_turn",dict(text="Hi",id=self.sid,desktop=False,videoSeconds=True))

    def test_complex_voice_question_uses_queued_handoff_instead_of_short_reply(self):
        self.start()
        job=self.r.job(self.say("Compare and contrast two common database designs.")["job"])
        self.assertIn("handoff",job["context"])
        self.ask.assert_not_called()

    def test_live_status_pause_result_and_another_question_in_one_session(self):
        session = self.start()
        with self.working():
            self.assertIs(self.task.voice_session, session)
            self.assertTrue(self.task.choice.entire and self.task.live and self.task.automatic)
            self.assertFalse(self.task.guide or self.task.choice.remembered)
            status = self.status()
            self.assertEqual(status["job"], self.jid)
            self.assertEqual(status["state"], "running")
            self.assertEqual(status["stage"], "Checking the selected window")
            self.assertTrue(self.say("What are you doing?", True)["audio"])
            self.assertTrue(self.say("Pause", True)["paused"])
            self.assertTrue(self.status()["paused"])
            self.assertFalse(self.say("Resume", True)["paused"])
            self.assertNotIn("job", self.say("Open another tab", True))
            self.assertEqual(len(self.pc("home")["items"]), 1)
            self.assertIn("still working", self.pc("talk_result", id=self.sid, job=self.jid)["message"])
        self.assertEqual(self.r.job(self.jid)["state"], "done")
        self.assertEqual(self.status()["state"], "result")
        self.assertEqual(self.pc("talk_result", id=self.sid, job="stale")["message"], "")
        result = self.pc("talk_result", id=self.sid, job=self.jid)
        self.assertIn("window is open", result["message"])
        self.assertEqual(b64decode(result["audio"], validate=True), self.audio)
        self.assertEqual(self.pc("talk_result", id=self.sid, job=self.jid)["message"], "")
        self.assertEqual(self.status()["state"], "listening")
        self.assertTrue(self.status()["desktop"])
        self.assertEqual(self.say("What orbits Earth?")["message"], "The Moon.")

    def test_revocation_cancels_the_worker_and_keeps_the_conversation_open(self):
        self.start()
        with self.working():
            self.grant(False)
            with self.assertRaises(Stopped):
                self.commit(lambda: self.sent.append("stale input"))
            self.assertEqual(self.status()["state"], "listening")
            self.assertFalse(self.status()["desktop"])
            self.assertNotIn("job", self.say("Open Firefox", desktop=True))
        self.assertEqual(self.r.job(self.jid)["state"], "cancelled")
        self.assertEqual(self.say("What orbits Earth?")["message"], "The Moon.")

    def test_screen_question_uses_guide_only_even_after_enabling_desktop(self):
        self.start()
        with self.working("What is on my screen?"):
            self.assertTrue(self.task.guide)
            with self.assertRaisesRegex(ValueError, "Guide cannot send input"):
                self.commit(lambda: self.sent.append("unexpected input"))
        self.assertEqual(self.r.job(self.jid)["state"], "done")

    def test_stop_button_spoken_stop_and_escape_close_and_cancel_the_bound_worker(self):
        for action in ("button", "spoken", "escape"):
            with self.subTest(action=action):
                session = self.start()
                self.say("What orbits Earth?")
                with self.working():
                    if action=="spoken":
                        reply = self.say("Relay, stop!", True)
                        self.assertTrue(reply["stopped"])
                        self.assertNotIn("audio", reply)
                    elif action=="button":
                        self.assertFalse(self.pc("talk_end", id=self.sid)["active"])
                    else:
                        self.escape.call_args.args[0]()
                    self.assert_closed(session)
                self.assertEqual(self.r.job(self.jid)["state"], "cancelled")

    def test_expired_heartbeat_and_session_deadline_close_and_cancel_queued_work(self):
        for field in ("heartbeat", "expires"):
            with self.subTest(field=field):
                session = self.start()
                self.grant(True)
                job = self.say("Open Firefox", True)["job"]
                with self.r.lock:
                    setattr(session, field, 0)
                self.assert_closed(session)
                self.assertEqual(self.r.job(job)["state"], "cancelled")
                self.assertFalse(self.r.desktop.tasks)

    def test_wrong_owner_stale_project_and_missing_speech_model_cannot_claim_a_session(self):
        with mock.patch.object(self.model, "is_file", return_value=False):
            self.assertFalse(self.pc("home")["talkSession"])
            self.denied("talk_start", {"desktop":False})
        with mock.patch.object(self.r, "offline", True):
            self.denied("talk_start", {"desktop":False})
        origin, user = "https://relay.talk-test.ts.net", "test@example.invalid"
        code = self.pc("pair", origin=origin)["code"]
        phone = self.app.post("login", dict(code=code), origin=origin, user=user)[1]["token"]
        self.assertEqual(self.app.post("talk_start", {"desktop":False}, phone, origin, user)[0], 400)
        other = self.pc("login", code=self.r.pin)["token"]
        self.start()
        self.denied("talk_access", dict(id=self.sid, desktop=True), other)
        self.denied("talk_turn", dict(id=self.sid, text="stop", desktop=False), other)
        for route in ("talk_status", "talk_end"):
            self.assertEqual(self.app.post(route, {"id":self.sid}, other), (200, {"active":False}))
        self.assertEqual(self.project_post("talk_access", dict(id=self.sid, desktop=True),
                                           self.app.pc, version=99)[0], 400)
        self.assertTrue(self.status()["active"])
        self.assertFalse(self.status()["desktop"])
        self.voice.assert_not_called()

    def test_escape_hook_is_required_and_logout_revokes_queued_access(self):
        self.escape.side_effect = OSError("Simulated unavailable Escape key")
        self.denied("talk_start", {"desktop":False})
        self.assertIsNone(self.r.talk_session)
        self.escape.side_effect = None
        session = self.start()
        self.grant(True)
        job = self.say("Open Firefox", True)["job"]
        self.pc("logout")
        session.watcher.join(2)
        self.assertFalse(session.watcher.is_alive())
        self.assertIsNone(self.r.talk_session)
        self.assertFalse(session.desktop or self.r.desktop.tasks)
        self.assertEqual(self.r.job(job)["state"], "cancelled")
        self.assertEqual(self.app.post("talk_status", {"id":self.sid}, self.app.pc)[0], 401)

    def test_spoken_stop_interrupts_an_inflight_answer_without_speaking_or_saving_it(self):
        entered, release = Event(), Event()

        def slow_model(client, model, turns, cancelled):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("Timed out waiting for a simulated model response.")
            self.assertTrue(cancelled())
            return "Obsolete reply."

        session = self.start()
        self.ask.side_effect = slow_model
        with ThreadPoolExecutor(1) as pool:
            request = dict(id=self.sid, text="What orbits Earth?", desktop=False)
            pending = pool.submit(self.app.post, "talk_turn", request, self.app.pc)
            try:
                self.assertTrue(entered.wait(2))
                self.denied("talk_access", dict(id=self.sid, desktop=True))
                self.denied("talk_turn", request)
                self.assertTrue(self.say("End this conversation")["stopped"])
                self.assert_closed(session)
            finally:
                release.set()
            self.assertEqual(pending.result(timeout=3)[0], 400)
        self.assertFalse(session.history)
        self.voice.assert_not_called()
