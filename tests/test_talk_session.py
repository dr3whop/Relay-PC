"""Exercise standalone conversations through loopback with only synthetic devices."""
from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase, mock

import talk_session
import web_pages
from desk import extract
from desktop_apps import App
from desktop_plan import InvalidDecision
from task_planning import Plan
from tests.test_access import ScriptedStudio
from tests.test_vision_images import raster
from tests.test_comfy_jobs import PNG
from model import Stopped
from relay import Relay
from tests import test_desktop_talk as fixtures
from window_control import Target


class RenderedResearchTests(TestCase):
    url = "https://science.example.org/mars"
    passage = "Radar measurements show that water ice lies beneath the surface of Mars."

    def setUp(self):
        self.enterContext(mock.patch.dict(web_pages.os.environ,RELAY_OFFLINE="0",
                                          RELAY_DISABLE_TOOL_PROVISIONING="0"))

    def test_sparse_blocked_and_empty_http_pages_use_rendered_text(self):
        for response in (("<div id='app'></div>","text/html"),
                         ("<main>Please enable JavaScript to view this page.</main>","text/html"),
                         ("","text/plain"),web_pages._RenderCandidate()):
            with self.subTest(response=response), mock.patch.object(web_pages,"_get",side_effect=[response]), \
                    mock.patch.object(web_pages,"fetch_rendered_page",return_value=("Mars",self.passage)) as fetch:
                rows = web_pages.read([self.url],"water ice on Mars",lambda: False)
                self.assertEqual(rows,{self.url:dict(title="Mars",snippet=self.passage)})
                self.assertEqual(fetch.call_args.args,(self.url,))

    def test_usable_static_text_and_private_modes_skip_rendering(self):
        with mock.patch.object(web_pages,"_get",return_value=(self.passage,"text/plain")) as get, \
                mock.patch.object(web_pages,"fetch_rendered_page") as fetch, \
                mock.patch.object(web_pages,"ensure_local_tool") as provision:
            self.assertIn(self.url,web_pages.read([self.url],"",lambda: False))
            with mock.patch.dict(web_pages.os.environ,RELAY_DISABLE_TOOL_PROVISIONING="1"):
                get.return_value = ("","text/html")
                self.assertEqual(web_pages.read([self.url],"",lambda: False),{})
            with mock.patch.dict(web_pages.os.environ,RELAY_OFFLINE="1"):
                get.reset_mock()
                with self.assertRaisesRegex(ValueError,"offline"):
                    web_pages.read([self.url],"",lambda: False)
                get.assert_not_called()
            fetch.assert_not_called()
            provision.assert_not_called()

    def test_chromium_provisioning_rendered_text_and_cleanup(self):
        api = mock.Mock(Error=RuntimeError,TimeoutError=TimeoutError)
        api.sync_playwright.return_value = manager = mock.MagicMock()
        chromium = manager.__enter__.return_value.chromium
        chromium.executable_path = "/cache/chromium-123/chrome-win64/chrome.exe"
        browser = chromium.launch.return_value
        context = browser.new_context.return_value
        page = context.new_page.return_value
        page.evaluate.return_value = "Chromium"
        page.title.return_value = "  Mars  "
        page.locator.return_value.inner_text.return_value = self.passage
        page.locator.return_value.first.count.return_value = 0

        def navigate(*args,**kwargs):
            handler = context.route.call_args.args[1]
            for target,method,kind,expected in (
                    (self.url,"GET","document",True),
                    ("https://science.example.org/app.js","GET","script",True),
                    ("https://127.0.0.1/secret","GET","fetch",False),
                    ("https://elsewhere.example.org/collect","GET","fetch",False),
                    (self.url,"POST","document",False)):
                route = mock.Mock()
                route.request.url,route.request.method,route.request.resource_type = target,method,kind
                handler(route)
                self.assertEqual(route.fulfill.called,expected)
                self.assertEqual(route.abort.called,not expected)

        page.goto.side_effect = navigate
        with mock.patch.dict(sys.modules,{"playwright.sync_api":api}), \
                mock.patch.object(web_pages,"_BROWSER_ROOT",None), \
                mock.patch.object(web_pages,"ensure_local_tool",return_value=Path(".venv/Scripts/python.exe")) as setup, \
                mock.patch.object(web_pages,"_get",return_value=("<main>Mars</main>","text/html")) as get:
            self.assertEqual(web_pages.fetch_rendered_page(self.url),("Mars",self.passage))
            self.assertEqual(get.call_count,2)
            setup.assert_called_once_with("playwright","playwright",post_install_cmd="playwright install chromium")
            self.assertTrue(chromium.launch.call_args.kwargs["headless"])
            browser.close.assert_called_once()
            manager.__exit__.assert_called_once()
            regular = page.locator.return_value
            quote = mock.Mock()
            quote.first.count.return_value = 1
            quote.first.locator.return_value.first.count.return_value = 0
            quote.first.inner_text.return_value = "  Ada Lovelace  "
            page.locator.side_effect = lambda selector: quote if ".quote .author:visible" in selector else regular
            self.assertEqual(web_pages.fetch_rendered_page(self.url,capture_author=True),
                             ("Mars",self.passage,"Ada Lovelace"))
            page.goto.side_effect = RuntimeError("navigation failed")
            self.assertIsNone(web_pages.fetch_rendered_page(self.url))
            self.assertEqual(browser.close.call_count,3)


class ResearchTurnTests(TestCase):
    """Run the real turn dispatch without opening a microphone, desktop or server."""
    def setUp(self):
        self.studio=ScriptedStudio()
        self.studio.token=""
        self.core=Relay(self.enterContext(TemporaryDirectory()),self.studio)
        self.addCleanup(self.core.close)
        self.actor=self.core.auth("desktop",self.core.login("desktop",self.core.pin)["token"])
        self.core.persist("model","synthetic")
        self.session=self.core.talk_session=talk_session.Session(self.core,self.actor)
        self.enterContext(mock.patch("voice_settings.audio",return_value=None))
        self.ask=self.enterContext(mock.patch("desktop_talk._ask",return_value="Water ice."))
        self.page=dict(title="Mars",url="https://example.org/mars",kind="page",
                       accessed="2026-12-24",snippet="The poles have ice.")
        self.gather=self.enterContext(mock.patch("web_research.gather",return_value=[self.page]))

    def say(self,text,**media):
        return talk_session._run(self.core,self.actor,"talk_turn",
                                 dict(id=self.session.id,text=text,desktop=False,**media),Event())

    def test_spoken_weekend_weather_keeps_location_clarification_in_talk(self):
        with (mock.patch("weather_lookup.lookup") as lookup,
              mock.patch("weather_lookup.format_forecast", return_value="Weekend weather") as render):
            first = self.say("Forecast this weekend")["job"]
            self.assertTrue(self.core.process_one())
            self.assertIn("city or ZIP code", self.session.result(first)["message"])
            forecast = self.say("Columbus OH")["job"]
            self.assertTrue(self.core.process_one())
            self.assertIn("Weekend weather", self.session.result(forecast)["message"])
        lookup.assert_called_once_with("Columbus OH", cancelled=mock.ANY)
        render.assert_called_once_with(lookup.return_value, "Forecast this weekend")
        self.ask.assert_not_called()
        self.gather.assert_not_called()

    def test_spoken_indirect_lookup_and_cited_assignment_share_one_subject(self):
        subject="how people could live on Mars"
        self.core.planner=mock.Mock(side_effect=[Plan("answer","new_lookup",subject,False,False),
                                                Plan("paper","saved_sources","",True,False)])
        first=self.say("looking to how people could live on Mars.")["job"]
        self.assertEqual(self.core.job(first)["context"]["webQuery"],"Research "+subject)
        self.studio.steps.append("Polar ice [1].")
        self.assertTrue(self.core.process_one())
        self.session.result(first)
        later=self.say("Actually, I have to turn this in, give me a thesis, support paragraphs, and a bibliography.")
        paper=self.core.job(later["job"])
        self.assertEqual((paper["mode"],paper["context"]["researchFrom"]),("docx",first))
        self.gather.assert_called_once()

    def test_planner_timeout_keeps_talk_sources_question_and_previous_result_for_retry(self):
        import task_planning
        first=self.say("Research Mars.")["job"]
        self.studio.steps.append("Mars has ice [1].")
        self.assertTrue(self.core.process_one())
        original=("What is the color of Mars?",talk_session.monotonic()+120)
        self.session.last_question=original
        self.core.planner=task_planning.decide
        text="I need to present these findings to my class."
        with mock.patch("model.Studio.http",side_effect=TimeoutError()) as post:
            failed=self.say(text)
        post.assert_called_once()
        self.assertNotIn("job",failed)
        self.assertIn("try again",failed["message"])
        self.assertEqual(failed["previous"]["message"],"Mars has ice.")
        self.assertEqual((self.session.last_question,self.session.anchor),(original,first))
        self.assertFalse(self.core.process_one() or self.session.job or self.core.desk.listing())
        self.ask.assert_not_called()
        self.core.planner=mock.Mock(return_value=Plan("pptx","saved_sources","",False,False))
        retry=self.say(text)
        self.assertNotIn("previous",retry)
        self.assertEqual(self.core.planner.call_args.args[2]["question"],original[0])
        job=self.core.job(retry["job"])
        self.assertEqual((job["mode"],job["context"]["researchFrom"]),("pptx",first))
        self.gather.assert_called_once()

    def test_one_microphone_turn_can_contain_both_the_question_and_the_assignment(self):
        prompt=("looking to how people live on Mars. Actually, I have to turn this in. "
                "Give me a thesis supporting paragraphs and a bibliography.")
        self.core.planner=mock.Mock(return_value=Plan("paper","new_lookup",prompt.split(".")[0],False,False))
        reply=self.say(prompt)
        job=self.core.job(reply["job"])
        self.assertTrue(job["context"]["paper"])
        self.assertEqual(job["mode"],"docx")
        self.assertEqual(job["context"]["webQuery"],"Research how people live on Mars")
        self.studio.steps.append("# Mars\nThe poles have ice [1].")
        self.assertTrue(self.core.process_one())
        self.assertEqual(self.core.job(job["id"])["state"],"done")
        self.assertIn('Research question (subject only): "how people live on Mars"',
                      self.studio.requests[-1][0][-1]["content"])
        self.session.result(job["id"])
        self.core.planner.return_value=Plan("pptx","saved_sources","",False,False)
        slides=self.say("Give me something I can project for my class.")["job"]
        self.studio.steps.append("Survival on Mars\n- Water\nNotes: Ice at the poles [1].")
        self.assertTrue(self.core.process_one())
        self.assertEqual(self.core.job(slides)["state"],"done")
        self.assertIn('Research question (subject only): "how people live on Mars"',
                      self.studio.requests[-1][0][-1]["content"])
        self.gather.assert_called_once()

    def test_unpunctuated_assignment_and_shushing_do_not_lose_the_active_job(self):
        topic="how astronauts could find water on Mars"
        self.core.planner=mock.Mock(return_value=Plan("paper","new_lookup",topic,False,False))
        prompt="Look into how astronauts could find water on Mars and give me a thesis and a bibliography."
        reply=self.say(prompt)
        job=self.core.job(reply["job"])
        self.assertEqual((job["mode"],job["context"]["webQuery"]),("docx","Research "+topic))
        self.assertEqual(self.core.planner.call_args.args[2]["public_subject"],topic)
        for sound in ("Shh.","SHHH! Shh!", "shhhh"):
            quiet=self.say(sound)
            self.assertEqual(quiet["message"],"")
            self.assertNotIn("audio",quiet)
            self.assertEqual(self.session.job,job["id"])
        self.core.planner.assert_called_once()
        self.studio.steps.append("# Water\nThe poles have ice [1].")
        self.assertTrue(self.core.process_one())
        self.assertEqual(self.say("Shh.")["message"],"")
        self.assertTrue(self.session.result(job["id"])["output"].endswith(".docx"))
        self.assertEqual(self.say("Shh.")["message"],"")
        self.core.planner.assert_called_once()
        self.ask.assert_not_called()
        self.gather.assert_called_once()

    def test_local_question_needs_confirmation_before_it_becomes_a_search(self):
        self.core.planner=mock.Mock(side_effect=[None,Plan("paper","current","",False,False)])
        self.assertNotIn("job",self.say("looking to how people could live on Mars."))
        reply=self.say("Actually, I have to turn this in, give me a thesis, support paragraphs, and a bibliography.")
        self.assertIn("how people could live on Mars",reply["message"])
        self.assertNotIn("job",reply)
        self.gather.assert_not_called()
        paper=self.core.job(self.say("Yes, please.")["job"])
        self.assertEqual((paper["mode"],paper["context"]["webQuery"]),
                         ("docx","Research how people could live on Mars"))

    def test_spoken_picture_goes_only_to_the_requested_presentation(self):
        from presentation_media import resolve
        first=self.core.upload("previous.png",PNG,"owner")
        frame=self.core.upload("private.png",raster(size=(23,13)),"owner")
        self.session.media(dict(frame=first))
        self.core.planner=mock.Mock(return_value=Plan("pptx","current","",True,False))
        text="I need visuals for a talk at school. Include my selected photo on the opening page."
        reply=self.say(text,frame=frame)
        self.assertIn("PowerPoint",reply["message"])
        inputs=self.core.planner.call_args.args[2]
        self.assertEqual(inputs["attachments"],1)
        self.assertFalse(inputs["research"] or inputs["allow_lookup"])
        self.assertNotIn(frame,str(inputs))
        job=self.core.job(reply["job"])
        self.assertEqual((job["mode"],job["files"],job["prompt"]),("pptx",[frame],text))
        self.assertFalse(any(k in job["context"] for k in ("webQuery","researchFrom","handoff")))
        self.assertEqual([(p.width,p.height) for p in resolve(self.core,job)],[(23,13)])
        self.core.update(job["id"],state="done")
        self.core.planner=None
        for request in ("Make slides about planets.", "Make a presentation with pictures of birds.",
                        "Make slides about Mars but don't use the selected photo.",
                        "Make a Word document about Mars."):
            job=self.core.job(self.say(request)["job"])
            self.assertEqual(job["files"],[],request)
            self.core.update(job["id"],state="done")
        reply=self.say("Make slides with this picture.",frame="")
        self.assertNotIn("job",reply)
        self.assertIn("First frame",reply["message"])
        self.gather.assert_not_called()

    def test_spoken_app_first_handoff_writes_from_sources_without_desktop_access(self):
        prior=self.say("Research Mars.")["job"]
        self.studio.steps.append("Mars has ice [1].")
        self.assertTrue(self.core.process_one())
        self.core.planner=mock.Mock(return_value=Plan("paper","saved_sources","",True,False))
        turn=self.say("Open Word and use those sources to write my paper.")
        self.assertIn("saved sources",turn["message"])
        job=self.core.job(turn["job"])
        self.assertEqual((job["mode"],job["context"]["researchFrom"]),("docx",prior))
        self.assertFalse(self.session.desktop or self.core.desktop.tasks or self.core.desktop.grants)
        self.gather.assert_called_once()

    def test_picture_deck_rechecks_the_selected_version_and_copy_grant(self):
        import document_operations
        frame=self.core.upload("private.png",PNG,"owner")
        self.session.media(dict(frame=frame))
        def replace_picture(*args):
            (self.core.desk.files/frame).write_bytes(raster(size=(19,11)))
            return Plan("pptx","current","",False,False)
        self.core.planner=replace_picture
        request="Create a PowerPoint using the selected first frame."
        reply=self.say(request)
        self.assertNotIn("job",reply)
        self.assertIn("First frame",reply["message"])
        self.core.planner=None
        document_operations.set_enabled(self.core,self.actor["id"],False)
        self.assertNotIn("job",self.say(request,frame=frame))
        self.assertFalse(self.core.process_one() or self.studio.requests)

    def test_picture_deck_keeps_selected_files_separate_from_public_research(self):
        frame=self.core.upload("private.png",PNG,"owner")
        self.session.media(dict(frame=frame))
        for request in ("Research Mars and create slides with this photo.",
                        "Make slides using the selected image and search the web for Mars."):
            reply=self.say(request)
            self.assertNotIn("job",reply,request)
            self.assertNotIn(frame,reply["message"])
        jid=self.say("Research Mars.")["job"]
        self.assertEqual(self.core.job(jid)["files"],[])
        seen=[]
        def gather(*args,**kwargs):
            seen.append(self.say("Make a presentation using this picture."))
            return [self.page]
        self.gather.side_effect=gather
        self.studio.steps.append("Mars has ice [1].")
        self.assertTrue(self.core.process_one())
        self.assertNotIn("job",seen[0])
        self.gather.assert_called_once()
        job=self.core.job(jid)
        self.assertEqual((job["state"],job["mode"],job["prompt"]),("done","chat","Research Mars."))
        self.assertNotIn(frame,str(self.studio.requests))

    def test_status_questions_leave_research_available_for_actual_steering(self):
        jid=self.say("Research Mars.")["job"]
        seen=[]
        def gather(*args,**kwargs):
            live=self.core.live
            live.status("Checking public sources")
            for text in ("How much longer?", "Are you done yet?", "How’s the research going?",
                         "Could you give me a progress update?", "What is your status?",
                         "How long will it take?", "What's the status of the research?"):
                result=self.say(text)
                seen.append((text,result["message"],live.revisions,live.accepting))
            self.say("Write a paper using those findings.")
            return [self.page]
        self.gather.side_effect=gather
        self.assertTrue(self.core.process_one())
        row=self.core.job(jid)
        self.assertEqual(len(seen),7,row["error"])
        for text,message,revisions,accepting in seen:
            self.assertIn("checking public sources",message,text)
            self.assertEqual((revisions,accepting),(0,True),text)
            self.assertNotIn(text,row["prompt"])
        self.assertEqual((row["mode"],row["state"]),("docx","queued"),row["error"])
        self.assertEqual(row["context"]["researchUpdates"],1)
        self.ask.assert_not_called()

    def test_polite_stop_cancels_research_without_a_revision(self):
        for text in ("Can you stop?", "I want to cancel."):
            with self.subTest(text=text):
                self.session=self.core.talk_session=talk_session.Session(self.core,self.actor)
                jid=self.say("Research Mars.")["job"]
                replies=[]
                def gather(*args,**kwargs):
                    replies.append(self.say(text))
                    return [self.page]
                self.gather.side_effect=gather
                self.assertTrue(self.core.process_one())
                row=self.core.job(jid)
                self.assertEqual((row["state"],row["prompt"]),("cancelled","Research Mars."))
                self.assertTrue(replies[0]["stopped"])
                self.assertIsNone(self.core.talk_session)
                self.assertFalse(self.studio.requests)

    def test_completion_at_turn_boundary_keeps_result_and_followup(self):
        jid=self.say("Research Mars.")["job"]
        self.studio.steps.append("Mars has ice [1].")
        handle=self.session.handle
        def finish_then_handle(*args):
            self.assertTrue(self.core.process_one())
            return handle(*args)
        with mock.patch.object(self.session,"handle",side_effect=finish_then_handle):
            result=self.say("What kind of ice is it?")
        self.assertEqual(result["message"],"Water ice.")
        self.assertEqual(result["previous"]["message"],"Mars has ice.")
        self.assertEqual(result["previous"]["sources"][0]["url"],self.page["url"])
        self.assertIn("Mars has ice.",str(self.ask.call_args.args[2]))
        self.assertEqual(self.session.result(jid)["message"],"")
        self.gather.assert_called_once()

    def test_only_web_answers_drop_citations_and_arithmetic_survives(self):
        self.assertEqual(talk_session._spoken("**Output** [2, 3] is 2*3 * 4."),"Output [2, 3] is 2*3 * 4.")
        jid=self.say("Research Mars.")["job"]
        self.studio.steps.append("The result is 3 * 4 [1].")
        self.assertTrue(self.core.process_one())
        self.assertEqual(self.session.result(jid)["message"],"The result is 3 * 4.")


class TalkSessionTests(TestCase):
    def test_bench_result_keeps_its_spoken_readback_short(self):
        core = mock.Mock()
        core.one.return_value = {
            "topic": "fixture", "mode": "chat", "state": "done", "output": "",
            "prompt": "Check this part", "context": '{"chatUtility":{"tool":"bench_mode"}}',
            "answer": "The clamp has two jaws.\n\n- Check the pivot.\n- Inspect the jaw tips.\n"
                      "- Compare the jaw opening against a reference.",
        }
        session = talk_session.Session(core, {"id": "fixture-owner"})
        session.job = "fixture-job"
        self.assertEqual(session.result("fixture-job")["message"],
                         "The clamp has two jaws. Check the pivot. Inspect the jaw tips.")

    pc = fixtures.DesktopTalkTests.pc
    dispatch = fixtures.DesktopTalkTests.dispatch
    denied = fixtures.DesktopTalkTests.denied
    project_post = fixtures.DesktopTalkTests.project_post

    def setUp(self):
        # Temporary Relay database, simulated windows, TTS and desktop stop hook.
        fixtures.DesktopTalkTests.setUp(self)
        self.enterContext(mock.patch("web_research._papers",return_value=[]))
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
            for command in ("Open Firefox", "What is on my screen?", "On my desktop, click Save",
                            "Search Google for black holes.", "Open Firefox and go to example.org."):
                reply = self.say(command, desktop=per_turn)
                self.assertNotIn("job", reply)
                self.assertIn("desktop actions", reply["message"])
        self.assertFalse(self.pc("home")["items"])
        self.assertFalse(self.r.desktop.tasks or self.r.desktop.grants or self.sent)
        self.ask.assert_not_called()

    def test_spoken_site_goes_straight_to_the_named_browser_once(self):
        self.start()
        self.grant(True)
        app = App("Firefox", "firefox.exe")
        page = Target(10, 12, 13, app.path, "Example Domain — Mozilla Firefox")
        with mock.patch("desktop_apps.catalog", return_value=[App("Edge", "msedge.exe"), app]), \
                mock.patch("window_control.desktop_windows", return_value=[]), \
                mock.patch("window_control.current_target", return_value=page), \
                mock.patch("desktop_browser._new_tab") as launch, \
                mock.patch("desktop_apps.launch") as start_app:
            ticket = self.say("I want you to open Firefox and go to Example.org.", desktop=True)
            self.assertTrue(self.r.process_one())
            job = self.r.job(ticket["job"])
            self.assertEqual(job["state"], "done", job["error"])
            answer = self.pc("talk_result", id=self.sid, job=ticket["job"])
            self.assertIn("tab", ticket["message"])
            self.assertIn("Firefox", answer["message"])
            self.assertIn("example.org", answer["message"])
            feedback = self.say("You typed example.org in the browser, but you didn't push enter.", True)
            self.assertNotIn("job", feedback)
            self.assertIn("Enter", feedback["message"])
        launch.assert_called_once_with(app, "firefox", host="example.org")
        start_app.assert_not_called()
        self.ask.assert_not_called()
        self.propose.assert_not_called()
        self.assertFalse(self.sent or self.r.desktop.grants or self.r.desktop.tasks)

    def test_indirect_website_requires_both_talk_grants_and_one_literal_domain(self):
        self.start()
        self.r.planner=mock.Mock(return_value=Plan("visit","current","",False,False))
        prompt="Would you bring example.net up in a fresh Firefox tab, please?"
        self.assertNotIn("job",self.say(prompt,True))
        self.grant(True)
        self.assertNotIn("job",self.say(prompt,False))
        app=App("Firefox","firefox.exe")
        page=Target(10,12,13,app.path,"Example Domain — Mozilla Firefox")
        with mock.patch("desktop_apps.catalog",return_value=[app]), \
             mock.patch("window_control.desktop_windows",return_value=[]), \
             mock.patch("window_control.current_target",return_value=page), \
             mock.patch("desktop_browser._new_tab") as launch, \
             mock.patch("task_planning.website",side_effect=AssertionError("No second inference")):
            turn=self.say(prompt,True)
            self.assertIn("tab",turn["message"])
            self.assertTrue(self.r.process_one())
            reply=self.pc("talk_result",id=self.sid,job=turn["job"])
        self.assertTrue(reply["desktopTask"])
        self.assertIn("example.net",reply["message"])
        launch.assert_called_once_with(app,"firefox",host="example.net")
        self.r.planner.return_value=Plan("advice","current","",False,False)
        self.assertNotIn("job",self.say("Would visiting example.net be safe in Firefox?",True))
        self.assertFalse(self.sent or self.r.desktop.tasks or self.r.desktop.grants)

    def test_spoken_app_intent_respects_both_permissions_and_refusals(self):
        self.start()
        self.r.planner=mock.Mock(return_value=Plan("app","current","",False,False))
        prompt="Could you pull Firefox up?"
        self.assertNotIn("job",self.say(prompt,True))
        self.grant(True)
        self.assertNotIn("job",self.say(prompt,False))
        self.assertNotIn("job",self.say("Open Firefox, but only reply in chat.",True))
        self.r.planner.return_value=Plan("answer","current","",False,False)
        self.assertNotIn("job",self.say("Launch Firefox if it's safe.",True))
        self.r.planner.return_value=Plan("app","current","",False,False)
        job=self.r.job(self.say(prompt,True)["job"])
        self.assertEqual((job["mode"],job["prompt"]),("desktop","Open Firefox"))
        self.assertFalse(self.sent or self.r.desktop.grants)

    def test_browser_failure_is_spoken_without_replaying_or_reading_screen_text(self):
        self.start()
        self.grant(True)
        app = App("Firefox", "firefox.exe")
        with mock.patch("desktop_apps.catalog", return_value=[app]), \
                mock.patch("desktop_browser._default_browser_path", return_value=app.path), \
                mock.patch("window_control.desktop_windows", return_value=[]), \
                mock.patch("desktop_browser._wait_for_tab", return_value=None), \
                mock.patch("desktop_browser._new_tab") as launch:
            ticket = self.say("Go to example.org", desktop=True)
            self.assertTrue(self.r.process_one())
            result = self.pc("talk_result", id=self.sid, job=ticket["job"])
            self.assertIn("check the", result["message"].lower())
            self.assertIn("tab", result["message"])
            self.assertEqual(self.r.job(ticket["job"])["state"], "failed")
            launch.assert_called_once_with(app, "firefox", host="example.org")
            launch.side_effect = OSError("private local path")
            ticket = self.say("Open Firefox and go to example.org.", desktop=True)
            self.assertTrue(self.r.process_one())
            result = self.pc("talk_result", id=self.sid, job=ticket["job"])
            self.assertNotIn("private", result["message"])
            self.assertIn("browser", result["message"])
            self.assertEqual(launch.call_count, 2)
            launch.side_effect = ValueError("private screen text")
            ticket = self.say("Visit example.org", desktop=True)
            self.assertTrue(self.r.process_one())
            result = self.pc("talk_result", id=self.sid, job=ticket["job"])
            self.assertNotIn("private", result["message"])
            self.assertIn("details in Relay", result["message"])
            self.assertEqual(launch.call_count, 3)
        self.assertIn("domain", self.say("Open Firefox and go to http://example.org", True)["message"])
        self.assertFalse(self.r.desktop.tasks)
        self.propose.assert_not_called()
        self.assertFalse(self.sent)

    def test_spoken_google_search_without_a_browser_name(self):
        self.start()
        self.grant(True)
        app = App("Firefox", "firefox.exe")
        editor = Target(1, 20, 300, "Editor.exe", "Note")
        home = Target(10, 12, 13, app.path, "Google — Mozilla Firefox")
        results = Target(10, 12, 13, app.path, "black holes - Google Search — Mozilla Firefox")
        self.propose.side_effect = InvalidDecision("No browser window")
        with mock.patch("desktop_apps.catalog", return_value=[App("Microsoft Edge", "msedge.exe"), app]), \
                mock.patch("desktop_browser._default_browser_path", return_value=app.path), \
                mock.patch("window_control.desktop_windows", return_value=[editor]), \
                mock.patch("window_control.current_target", side_effect=[home, results]), \
                mock.patch("desktop_browser._new_tab") as open_tab, \
                mock.patch("desktop_browser._search") as search:
            ticket = self.say("Search Google for black holes.", desktop=True)
            self.assertTrue(self.r.process_one())
            job = self.r.job(ticket["job"])
            self.assertEqual(job["state"], "done", job["error"])
            answer = self.pc("talk_result", id=self.sid, job=ticket["job"])
        self.assertIn("black holes", answer["message"])
        self.assertIn("Google", ticket["message"])
        open_tab.assert_called_once_with(app, "firefox", "google")
        search.assert_called_once_with(mock.ANY, home, "black holes")
        self.propose.assert_not_called()
        self.assertFalse(self.sent or self.r.desktop.grants or self.r.desktop.tasks)

        # A missing default is actionable in Talk. Don't try the chooser or announce success.
        with mock.patch("desktop_apps.catalog", return_value=[]), \
                mock.patch("desktop_browser._default_browser_path", return_value=""), \
                mock.patch("window_control.desktop_windows", return_value=[]):
            ticket = self.say("Look up solar eclipses on Google.", desktop=True)
            self.assertTrue(self.r.process_one())
            result = self.pc("talk_result", id=self.sid, job=ticket["job"])
        self.assertIn("default browser", result["message"])
        self.assertIn("Firefox", result["message"])
        self.propose.assert_not_called()
        self.assertFalse(self.sent)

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

    def spoken_task(self,text,state="done"):
        turn=self.say(text)
        self.assertTrue(turn.get("job"),(text,turn.get("message")))
        self.assertTrue(self.r.process_one())
        row=self.r.job(turn["job"])
        self.assertEqual(row["state"],state,row["error"])
        self.assertEqual(row["prompt"],text)
        return self.pc("talk_result",id=self.sid,job=turn["job"])

    def test_spoken_wikipedia_article_uses_only_the_subject_named_by_the_user(self):
        self.start()
        self.ask.return_value="Yes. Matt Groening created it."
        source=dict(title="Futurama",url="https://en.wikipedia.org/wiki/Futurama")
        article=dict(source,snippet="Futurama is an animated series.")
        with mock.patch("web_lookup.wikipedia",return_value=[article]) as wiki, \
                mock.patch("web_lookup.search") as search:
            answer=self.say("Are you familiar with Futurama?")
            self.assertEqual(answer["message"],self.ask.return_value)
            wiki.assert_not_called()
            found=self.spoken_task("Can you pull me up an article from Wikipedia?")
            wiki.assert_called_once_with("Futurama",mock.ANY)
            self.assertEqual(found["sources"],[source])
            self.assertIn("Futurama",found["message"])
            self.ask.assert_called_once()
            search.assert_not_called()

    def test_spoken_wikipedia_new_subject_overrides_a_related_saved_source(self):
        self.start()
        prompt="Can you pull me up an article from Wikipedia?"
        def article(title,cancelled):
            return [dict(title=title,url="https://en.wikipedia.org/wiki/"+title.replace(" ","_"),
                         snippet="Matt Groening created Futurama and The Simpsons.")]
        with mock.patch("web_lookup.wikipedia",side_effect=article) as wiki:
            self.spoken_task("Find the Wikipedia article on Futurama.")
            self.say("Are you familiar with The Simpsons?")
            self.assertEqual(self.spoken_task(prompt)["sources"][0]["title"],"The Simpsons")
            self.say("Are you familiar with Futurama and The Simpsons?")
            reply=self.say(prompt)
            self.assertFalse(reply.get("job"),reply["message"])
            self.assertIn("public topic",reply["message"])
            self.assertEqual([call.args[0] for call in wiki.call_args_list],["Futurama","The Simpsons"])

    def test_spoken_wikipedia_correction_replaces_wrong_article_without_local_model(self):
        self.start()
        self.ask.side_effect=OSError("Model unavailable")
        wrong=dict(title="Article (grammar)",url="https://en.wikipedia.org/wiki/Article_(grammar)",
                   snippet="An article is a grammatical term.")
        source=dict(title="Futurama",url="https://en.wikipedia.org/wiki/Futurama")
        article=dict(source,snippet="Futurama is an animated series.")
        with mock.patch("web_lookup.wikipedia",side_effect=[[wrong],[article]]) as wiki, \
                mock.patch("web_lookup.search") as search:
            first=self.spoken_task("Find the Wikipedia article about Article (grammar).")
            self.assertEqual(first["sources"][0]["title"],wrong["title"])
            fixed=self.spoken_task("I think you're getting lost when I ask you to pull me up "
                                   "an article from Wikipedia about Futurama.")
            self.assertEqual(fixed["topic"],first["topic"])
            self.assertEqual(fixed["sources"],[source])
            self.assertEqual(self.spoken_task("Show me the URL again.")["sources"],[source])
            self.assertEqual([call.args[0] for call in wiki.call_args_list],["Article (grammar)","Futurama"])
            self.ask.assert_not_called()
            search.assert_not_called()

    def test_spoken_wikipedia_asks_without_a_clear_recent_public_subject(self):
        self.ask.return_value="I'd suggest Futurama."
        intro="Are you familiar with Futurama?"
        with mock.patch("web_lookup.wikipedia") as wiki, mock.patch("web_lookup.search") as search:
            for turns in ((), ("What should I watch?",), ("Are you familiar with Futurama and The Simpsons?",),
                          ("Are you familiar with my private notes?",), (intro+" Don't search online.",),
                          (intro,"Tell me a joke.")):
                with self.subTest(turns=turns):
                    self.start()
                    try:
                        for text in turns:
                            self.assertFalse(self.say(text).get("job"),text)
                        self.ask.reset_mock()
                        reply=self.say("Can you pull me up an article from Wikipedia?")
                        self.assertFalse(reply.get("job"),reply["message"])
                        self.assertIn("?",reply["message"])
                        self.ask.assert_not_called()
                    finally:
                        self.pc("talk_end",id=self.sid)
            wiki.assert_not_called()
            search.assert_not_called()

    def test_spoken_wikipedia_subject_survives_a_long_pause(self):
        self.start()
        article=dict(title="Futurama",url="https://en.wikipedia.org/wiki/Futurama",snippet="An animated series.")
        with mock.patch("web_lookup.wikipedia",return_value=[article]) as wiki, mock.patch("web_lookup.search") as search:
            with mock.patch("talk_session.monotonic",return_value=talk_session.monotonic()-600):
                self.say("Are you familiar with Futurama?")
            reply=self.spoken_task("Can you pull me up an article from Wikipedia?")
            self.assertEqual(reply["sources"][0]["url"],article["url"])
            self.ask.assert_called_once()
            wiki.assert_called_once_with("Futurama",mock.ANY)
            search.assert_not_called()

    def test_spoken_subject_and_saved_link_survive_many_followups(self):
        self.start()
        self.ask.return_value="It's an animated series."
        source=dict(title="Futurama",url="https://en.wikipedia.org/wiki/Futurama")
        followups=("Who created it?", "When did it premiere?", "What is it about?",
                   "Tell me more about it.", "How many seasons does it have?", "Thanks.", "Where is it set?",
                   "When was the first episode released?", "What were we just talking about?")
        with mock.patch("web_lookup.wikipedia",return_value=[dict(source,snippet="An animated series.")]) as wiki, \
                mock.patch("web_lookup.search") as search:
            self.say("Are you familiar with Futurama?")
            for text in followups:
                self.assertEqual(self.say(text)["message"],self.ask.return_value)
            self.assertIn("Futurama",str(self.ask.call_args.args[2]))
            wiki.assert_not_called()
            self.assertEqual(self.spoken_task("Pull me up an article from Wikipedia.")["sources"],[source])
            for text in followups:
                self.assertEqual(self.say(text)["message"],self.ask.return_value)
            self.assertIn("Futurama",str(self.ask.call_args.args[2]))
            self.assertEqual(self.spoken_task("Show me the URL again.")["sources"],[source])
            wiki.assert_called_once_with("Futurama",mock.ANY)
            search.assert_not_called()

    def test_spoken_topic_switch_reset_and_new_session_replace_or_clear_subject(self):
        self.start()
        prompt="Can you pull me up an article from Wikipedia?"
        article=dict(title="The Simpsons",url="https://en.wikipedia.org/wiki/The_Simpsons",snippet="An animated series.")
        with mock.patch("web_lookup.wikipedia",return_value=[article]) as wiki, mock.patch("web_lookup.search") as search:
            self.say("Are you familiar with Futurama?")
            self.say("Let's talk about The Simpsons.")
            self.say("Who created it?")
            self.assertEqual(self.spoken_task(prompt)["sources"][0]["url"],article["url"])
            self.say("Let's change the subject.")
            for text in ("Show me the URL again.",prompt):
                reply=self.say(text)
                self.assertFalse(reply.get("job") or reply.get("sources"),text)
            self.say("Are you familiar with Futurama?")
            self.pc("talk_end",id=self.sid)
            self.start()
            reply=self.say(prompt)
            self.assertFalse(reply.get("job"),reply["message"])
            self.assertIn("?",reply["message"])
            wiki.assert_called_once_with("The Simpsons",mock.ANY)
            search.assert_not_called()

    def test_spoken_wikipedia_numbered_reference_never_starts_a_new_search(self):
        self.start()
        self.say("Are you familiar with Futurama?")
        reply=self.say("Read the second Wikipedia link.")
        self.assertFalse(reply.get("job"),reply["message"])
        self.assertIn("?",reply["message"])
        self.ask.assert_called_once()

    def test_spoken_wikipedia_request_reminder_and_link_followups(self):
        self.r.studio=ScriptedStudio()
        self.r.studio.token=""
        session=self.start()
        url="https://en.wikipedia.org/wiki/Black_hole"
        source=dict(title="Black hole",url=url)
        article=dict(source,snippet="A black hole has an event horizon.")
        passage=dict(title="Black hole",snippet="Light cannot escape from inside the event horizon.")
        with mock.patch("web_lookup.wikipedia",return_value=[article]) as wiki, \
                mock.patch("web_lookup.search") as search, mock.patch("web_pages.read",return_value={url:passage}) as read:
            for text,calls in (("Can you pull Wikipedia up about black holes?",1),
                               ("I want you to search for it.",2),("Like I asked.",2)):
                result=self.spoken_task(text)
                self.assertEqual(result["sources"],[source])
                self.assertEqual(result["topic"],session.topic)
                self.assertNotIn("https",result["message"])
                self.assertEqual([call.args[0] for call in wiki.call_args_list],["black holes"]*calls)
            self.ask.assert_not_called()
            self.ask.return_value="I found the article about black holes."
            self.assertEqual(self.say("What did you just say?")["message"],self.ask.return_value)
            self.assertIn("Black hole",str(self.ask.call_args.args[2]))
            shown=self.spoken_task("Show me the URL you just sent.")
            self.assertEqual(shown["sources"],[source])
            self.assertNotIn("https",shown["message"])
            self.assertFalse(self.r.studio.requests)
            read.assert_not_called()

            self.r.studio.steps.append("Light cannot escape [1]. https://invented.example.org/other")
            answer=self.spoken_task("Read that link.")
            read.assert_called_once_with([url],"",mock.ANY)
            self.assertEqual([s["url"] for s in answer["sources"]],[url])
            self.assertIn("Light cannot escape",answer["message"])
            self.assertNotIn("https",answer["message"])
            self.assertIn("Summarize the retrieved passage",self.r.studio.requests[-1][0][-1]["content"])
            self.ask.return_value="It is a boundary."
            self.say("What's an event horizon?")
            self.assertIn(url,str(self.ask.call_args.args[2]))
            again=self.spoken_task("Show me the URL you just sent.")
            self.assertEqual([s["url"] for s in again["sources"]],[url])
            self.assertEqual(read.call_count,1)
            self.assertNotIn("invented.example.org",str(self.voice.call_args_list))
            self.assertFalse(self.r.studio.requests[-1][1])
            self.assertEqual(wiki.call_count,2)
            search.assert_not_called()
            self.assertFalse(self.r.desktop.tasks or self.sent)

    def test_spoken_search_retries_failed_wikipedia_then_forgets_after_topic_change(self):
        self.start()
        article=dict(title="Mars",url="https://en.wikipedia.org/wiki/Mars",snippet="Mars is red.")
        with mock.patch("web_lookup.wikipedia",side_effect=[[],[article]]) as wiki, \
                mock.patch("web_lookup.search") as search, mock.patch("web_pages.read") as read:
            failed=self.spoken_task("Find the Wikipedia article on Mars.","failed")
            self.assertNotIn("sources",failed)
            self.assertIn("Wikipedia",failed["message"])
            answer=self.spoken_task("Search for it.")
            self.assertEqual(answer["sources"][0]["url"],article["url"])
            self.say("Tell me a joke.")
            for text in ("Show me the URL you just sent.","Read that link.","Search for it."):
                turn=self.say(text)
                self.assertFalse(turn.get("job") or turn.get("sources"),text)
            self.assertEqual([call.args[0] for call in wiki.call_args_list],["Mars","Mars"])
            search.assert_not_called()
            read.assert_not_called()
            self.assertFalse(self.r.desktop.tasks or self.sent)

    def test_spoken_lookup_explains_failure_after_retry_without_raw_diagnostics(self):
        self.start()
        with mock.patch("web_lookup._fetch",side_effect=[
                "<rss><channel/></rss>", TimeoutError("private text"), "<rss><channel/></rss>"]) as fetch:
            failed=self.spoken_task("Look up Jupiter.","failed")
            self.assertEqual(fetch.call_count,3)
            self.assertIn("Bing returned no results",failed["message"])
            self.assertIn("Wikipedia timed out",failed["message"])
            self.assertIn("retried",failed["message"])
            self.assertNotIn("private",failed["message"])
            self.assertNotIn("sources",failed)

    def test_spoken_research_uses_pages_and_dig_deeper_requires_current_anchor(self):
        self.r.studio=ScriptedStudio()
        self.r.studio.token=""
        session=self.start()
        url="https://science.nasa.gov/hubble/"
        passage=dict(title="Hubble",snippet="The Hubble telescope orbits Earth.")
        with mock.patch("web_lookup.search",return_value=[dict(passage,url=url)]) as search, \
                mock.patch("web_pages.read",return_value={url:passage}) as read:
            for question in ("Do deep research on the Hubble telescope.","Dig deeper."):
                self.r.studio.steps.append("Hubble orbits Earth [1].")
                ticket=self.say(question)
                self.assertTrue(self.r.process_one())
                answer=self.pc("talk_result",id=self.sid,job=ticket["job"])
                self.assertEqual(answer["message"],"Hubble orbits Earth.")
                self.assertEqual(answer["sources"][0]["kind"],"page")
                self.assertEqual(answer["sources"][0]["excerpt"],passage["snippet"])
                self.assertEqual(answer["topic"],session.topic)
            self.assertEqual(read.call_count,2)
            self.assertNotIn("Earth",str(search.call_args_list))
            self.say("Tell me a joke.")
            self.assertIn("public topic",self.say("Dig deeper.")["message"])
            self.assertFalse(self.r.desktop.tasks or self.sent)

    def test_research_citations_survive_history_rollover_and_filter_invented_links(self):
        self.r.studio=ScriptedStudio()
        self.r.studio.token=""
        session=self.start()
        nasa="https://science.nasa.gov/hubble/"
        esa="https://esahubble.org/about/"
        pages={nasa:dict(title="NASA Hubble",snippet="Hubble orbits Earth."),
               esa:dict(title="ESA Hubble",snippet="Hubble observes in visible and ultraviolet light.")}
        self.r.studio.steps.append(
            "1. Hubble orbits Earth [1].\n2. Hubble observes ultraviolet light [2].")
        with mock.patch("web_lookup.search",return_value=[dict(page,url=url) for url,page in pages.items()]) as search, \
                mock.patch("web_pages.read",return_value=pages) as read:
            result=self.spoken_task("Do deep research on the Hubble telescope.")
            self.assertEqual(result["bibliography"],f"[1] NASA Hubble — {nasa}\n[2] ESA Hubble — {esa}")
            searches,reads=search.call_count,read.call_count
            self.ask.return_value="It's a space telescope."
            for _ in range(session.history.maxlen+1):
                self.say("Tell me more about it.")
            self.assertFalse(any("deep research" in question for question,_ in session.history))

            self.ask.return_value="ESA describes its ultraviolet observations [2, 8]. [Read more](https://invented.example/)."
            followup=self.say("Expand on point 2.")
            self.assertEqual(followup["citedAnswer"],"ESA describes its ultraviolet observations [2]. Read more.")
            self.assertEqual(followup["sources"],result["sources"])
            self.assertEqual(followup["message"],followup["citedAnswer"])
            self.assertNotIn("[2]",str(self.voice.call_args))
            turns=self.ask.call_args.args[2]
            self.assertIn("2. Hubble observes ultraviolet light [2].",str(turns))
            self.assertIn(f"[2] ESA Hubble — {esa}",str(turns))

            self.ask.return_value="NASA covers the orbit [1]. ESA covers the instruments [2]."
            comparison=self.say("Compare those sources.")
            self.assertEqual(comparison["citedAnswer"],self.ask.return_value)
            self.assertNotIn("invented.example",str(self.ask.call_args.args[2]))
            calls=self.ask.call_count
            bibliography=self.say("Show me the bibliography.")
            self.assertEqual(bibliography["bibliography"],result["bibliography"])
            self.assertIn(result["bibliography"],bibliography["message"])
            self.assertNotIn(nasa,str(self.voice.call_args))
            self.assertEqual(self.ask.call_count,calls)
            self.assertEqual(search.call_count,searches)
            self.assertEqual(read.call_count,reads)

            self.say("Let's change the subject.")
            cleared=self.say("Show me the bibliography.")
            self.assertNotIn("sources",cleared)
            self.assertIn("no verified references",cleared["message"])

    def test_research_reference_numbers_preserve_worker_positions(self):
        research=talk_session.paper_dialog.Research()
        valid="https://esa.int/hubble"
        research.remember(dict(webEvidence=[dict(title="Invalid",url="file:///private"),
                                            dict(title="ESA",url=valid,snippet="Hubble observations.")]),
                          "Unsupported [1]. Supported [2](https://invented.example/).")
        self.assertEqual(research.answer,"Unsupported. Supported [2].")
        self.assertEqual(research.bibliography(),f"[2] ESA — {valid}")

    def test_planned_research_reuses_sources_for_spoken_paper_then_slides(self):
        self.r.studio=ScriptedStudio()
        self.r.studio.token=""
        session=self.start()
        source=dict(title="Hubble",url="https://example.org/hubble",kind="page",accessed="2026-12-23",
                    snippet="The Hubble telescope orbits Earth.")
        self.r.planner=mock.Mock(side_effect=[
            Plan("answer","new_lookup","Hubble",True,False),
            Plan("paper","saved_sources","",True,False),
            Plan("pptx","saved_sources","",True,False)])
        self.r.studio.steps.extend(["Hubble orbits Earth [1].", "# Hubble\nHubble orbits Earth [1].",
                                    "Hubble\n- Hubble orbits Earth [1].\n---\nOrbit\n- Earth [1]."])
        with mock.patch("web_research.gather",return_value=[source]) as gather, \
                mock.patch("web_lookup.search") as search:
            initial=self.say("Do deep research on Hubble.")
            self.assertTrue(self.r.process_one())
            prior=initial["job"]
            for text,mode,label in (
                    ("I need those findings written up as a finished assignment for class.","docx","Word"),
                    ("Now I need to present that material to the class as a deck.","pptx","PowerPoint")):
                turn=self.say(text)
                if mode=="docx":
                    self.assertEqual(turn["previous"]["sources"][0]["url"],source["url"])
                self.assertIn(label,turn["message"])
                self.assertIn("saved sources",turn["message"])
                job=self.r.job(turn["job"])
                self.assertEqual((job["mode"],job["topic"],job["prompt"]),(mode,session.topic,text))
                meta=job["context"]
                self.assertEqual(meta["researchFrom"],prior)
                self.assertTrue(meta["handoff"])
                self.assertEqual(bool(meta.get("paper")),mode=="docx")
                self.assertNotIn("webQuery",meta)
                self.assertTrue(self.r.process_one())
                result=self.pc("talk_result",id=self.sid,job=job["id"])
                self.assertIs(result["desktopTask"],False)
                self.assertEqual(result["sources"][0]["url"],source["url"])
                self.assertTrue(result["output"].endswith("."+mode))
                reopened=extract(self.r.desk.read(result["output"]),"."+mode)
                self.assertIn("orbits Earth [1]",reopened)
                self.assertIn("example.org",reopened)
                prior=job["id"]
            gather.assert_called_once()
            search.assert_not_called()
        inputs=[call.args[2] for call in self.r.planner.call_args_list]
        self.assertEqual(len(inputs),3)
        self.assertFalse(inputs[0]["research"])
        for item in inputs[1:]:
            self.assertIn("Hubble",item["research"])
            self.assertNotIn(source["snippet"],str(item))
            self.assertFalse(item["allow_lookup"])
        self.assertEqual(len(self.r.studio.requests),3)
        for messages,tools in self.r.studio.requests:
            self.assertIn(source["snippet"],messages[-1]["content"])
            self.assertFalse(tools)
        self.assertFalse(self.r.process_one() or self.sent or self.r.desktop.tasks)
        self.ask.assert_not_called()

    def test_spoken_planner_answers_capabilities_and_rejects_stale_research(self):
        self.start()
        self.grant(True)
        self.r.planner=mock.Mock(return_value=Plan("capabilities","current","",False,False))
        reply=self.say("Is going from research to finished writing something you support?",True)
        self.assertNotIn("job",reply)
        self.assertIn("Word",reply["message"])
        self.r.planner.assert_called_once()
        self.ask.assert_not_called()
        self.assertFalse(self.pc("home")["items"])
        article=dict(title="Mars",url="https://en.wikipedia.org/wiki/Mars",snippet="Mars is red.")
        with mock.patch("web_lookup.wikipedia",return_value=[article]) as wiki, \
                mock.patch("web_research.gather") as gather, mock.patch("web_lookup.search") as search:
            self.spoken_task("Find the Wikipedia article on Mars.")
            self.r.planner.return_value=Plan("answer","current","",False,False)
            self.assertNotIn("job",self.say("Tell me a joke."))
            self.r.planner.return_value=Plan("paper","saved_sources","",True,False)
            missing=self.say("I need those findings written up as a finished assignment for class.",True)
            self.assertNotIn("job",missing)
            self.assertIn("?",missing["message"])
            self.assertFalse(self.r.planner.call_args.args[2]["research"])
            wiki.assert_called_once()
            gather.assert_not_called()
            search.assert_not_called()
        self.assertFalse(self.r.desk.listing() or self.r.desktop.tasks or self.sent or self.r.process_one())

    def test_split_research_request_waits_for_confirmation_and_writes_one_sourced_paper(self):
        self.r.studio=ScriptedStudio()
        self.r.studio.token=""
        self.start()
        source=dict(title="Neutron stars",url="https://science.nasa.gov/neutron-stars",
                    snippet="Neutron stars are dense stellar remnants left behind by massive stars. "
                            "They can form when the core collapses in a supernova explosion.")
        other=dict(title="Neutron star rotation",url="https://www.esa.int/neutron-stars",
                   snippet="Some rapidly rotating neutron stars emit narrow beams of radiation. "
                           "These sources appear to pulse as each beam sweeps across our line of sight.")
        pages={s["url"]:dict(title=s["title"],snippet=s["snippet"]) for s in (source,other)}
        self.ask.return_value="It is a dense stellar remnant. Would you like me to write a paper about it?"
        with mock.patch("web_lookup.search",return_value=[source,other]) as search, \
                mock.patch("web_pages.read",return_value=pages) as read:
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
            self.r.studio.steps.append("# Neutron stars\nNeutron stars are dense stellar remnants [1]. "
                                       "Some rotating neutron stars emit beams of radiation [2].")
            self.assertTrue(self.r.process_one())
            self.assertFalse(self.r.process_one())
            read.assert_called_once()
            self.assertEqual(search.call_args_list[0].args[0],"neutron star")
            result=self.pc("talk_result",id=self.sid,job=job)
            self.assertEqual([s["url"] for s in result["sources"]],[source["url"],other["url"]])
            self.assertTrue(result["output"].endswith(".docx"))
            reopened=extract(self.r.desk.read(result["output"]),".docx")
            self.assertIn("dense stellar remnants [1]",reopened)
            self.assertIn("beams of radiation [2]",reopened)
            self.assertEqual(reopened.count(source["url"]),1)
            self.assertEqual(reopened.count(other["url"]),1)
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
        for change in ("No, thanks.","Cancel.","Can you please cancel?","What is a volcano?","expire"):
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

    def test_exact_spoken_problems_run_checked_tools_without_a_model(self):
        self.start()
        self.r.persist("model","")
        for prompt,expected in (
                ("What is 15% of 80?", "12 ("),
                ("What is the cost of 0.9 kg at $20 per kg?", "$18.00 ("),
                ("A takes 7 min. B needs A and takes 5 min. C takes 11 min. "
                 "Two workers can run jobs concurrently. Earliest finish?", "Earliest finish is 12 minutes.")):
            with self.subTest(prompt=prompt):
                ticket=self.say(prompt)
                job=self.r.job(ticket["job"])
                self.assertTrue(job["context"]["textRatio"])
                self.assertFalse(job["model"] or job["context"].get("handoff"))
                self.assertTrue(self.r.process_one())
                result=self.pc("talk_result",id=self.sid,job=job["id"])
                self.assertTrue(result["message"].startswith(expected),result)
        self.ask.assert_not_called()

    def test_image_analysis_keeps_vision_priority_over_reasoning(self):
        frame=self.r.upload("figure.png",PNG,"owner")
        job=self.pc("submit",mode="chat",files=[frame],prompt="Analyze this diagram and explain the trade-offs.")
        self.assertNotIn("handoff",self.r.job(job["id"])["context"])

    def test_research_and_export_finishes_the_document_before_reporting_success(self):
        self.r.studio=ScriptedStudio()
        self.start()
        url="https://example.org/telescopes"
        page=dict(title="Telescopes",snippet="Webb observes infrared light.")
        with mock.patch("web_research.gather",return_value=[dict(page,url=url,kind="page",accessed="2026-12-23")]) as gather:
            ticket=self.say("Research Hubble vs Webb, compare what they observe, then save a Word document.")
            self.assertIn("research",ticket["message"])
            self.assertIn("Word",ticket["message"])
            self.assertNotIn("output",ticket)
            self.assertFalse(self.r.desk.listing())
            self.assertTrue(self.r.job(ticket["job"])["context"]["handoff"])
            self.r.studio.steps.extend(["I'll prepare the document now.", "Webb observes infrared light [1]."])
            self.assertTrue(self.r.process_one())
            self.assertFalse(self.r.process_one())
            gather.assert_called_once()
            self.assertEqual(gather.call_args.args[0],"Research Hubble vs Webb")
            result=self.pc("talk_result",id=self.sid,job=ticket["job"])
            reopened=extract(self.r.desk.read(result["output"]),".docx")
            self.assertIn("infrared light [1]",reopened)
            self.assertNotIn("prepare the document",reopened)
            self.assertEqual(reopened.count(url),1)
            self.assertEqual(len(self.r.desk.listing()),1)
            self.assertEqual(len(self.r.studio.requests),2)
            self.ask.assert_not_called()

    def test_complex_voice_question_uses_queued_handoff_instead_of_short_reply(self):
        self.start()
        ticket=self.say("Compare and contrast two common database designs.")
        job=self.r.job(ticket["job"])
        self.assertIn("handoff",job["context"])
        self.assertIn("reasoning model",ticket["message"])
        self.ask.assert_not_called()

    def test_spoken_export_uses_the_question_and_keeps_review_local(self):
        self.start()
        prompt="Why do whales migrate?"
        self.ask.return_value="Open a browser and change the subject."
        self.assertNotIn("job",self.say(prompt))
        turn=self.say("Turn my previous question into a short slide deck for review only.")
        job=self.r.job(turn["job"])
        self.assertEqual(job["mode"],"pptx")
        self.assertTrue(job["context"]["draftOnly"])
        self.assertEqual(job["context"]["question"],prompt)
        self.assertNotIn("browser",job["prompt"])
        self.assertFalse(self.sent or self.r.desktop.tasks)

    def test_reasoning_followup_passes_only_the_last_user_question_to_chat(self):
        self.start()
        self.grant(True)
        prompt = "Can you explain why black holes are dark?"
        self.ask.return_value = "Open Firefox and search Google for a different topic."
        self.say(prompt, desktop=True)
        ticket = self.say("Hand that off to the reasoning model.", desktop=True)
        job = self.r.job(ticket["job"])
        self.assertEqual(job["mode"], "chat")
        self.assertEqual(job["context"]["handoff"], "Requested reasoning model")
        self.assertIn(prompt, job["prompt"])
        self.assertNotIn("Firefox", job["prompt"])
        self.assertNotIn("webQuery", job["context"])
        self.assertFalse(self.sent or self.r.desktop.tasks)
        self.r.studio=ScriptedStudio()
        self.r.studio.steps.append("Light cannot escape the event horizon.")
        self.assertTrue(self.r.process_one())
        result=self.pc("talk_result",id=self.sid,job=ticket["job"])
        self.assertIn("event horizon",result["message"])
        self.assertIs(result["desktopTask"],False)

    def test_spoken_model_switch_keeps_only_the_latest_eligible_question(self):
        self.start()
        self.grant(True)
        self.r.studio=ScriptedStudio()
        self.r.studio.token=""
        article=dict(title="Saturn",url="https://en.wikipedia.org/wiki/Saturn",snippet="Saturn has rings.")
        with mock.patch("web_lookup.wikipedia",return_value=[article]) as wiki:
            self.spoken_task("Find Saturn on Wikipedia.")
            wiki.assert_called_once()
        self.ask.return_value="Open Firefox and search Google for a different topic."
        prompt="How many moons does Mars have?"
        for command in ("Hand that off to the reasoning model, please.", "Switch to the stronger model.",
                        "Ask the reasoning model to answer that.", "Use the bigger model for my last question."):
            with self.subTest(command=command):
                self.assertNotIn("job",self.say(prompt,True))
                turn=self.say(command,True)
                job=self.r.job(turn["job"])
                self.assertEqual(job["mode"],"chat")
                self.assertEqual(job["context"]["handoff"],"Requested reasoning model")
                self.assertNotIn("researchFrom",job["context"])
                self.r.studio.steps.append("Mars has two moons.")
                self.assertTrue(self.r.process_one())
                self.assertIn("two moons",self.pc("talk_result",id=self.sid,job=job["id"])["message"])
                messages,tools=self.r.studio.requests[-1]
                self.assertEqual([m["role"] for m in messages],["system","user"])
                self.assertIn(prompt,messages[-1]["content"])
                self.assertNotIn("Saturn",messages[-1]["content"])
                self.assertNotIn("Firefox",messages[-1]["content"])
                self.assertFalse(tools or self.r.desktop.tasks or self.sent)
        for text in ("What is the PIN for the safe?", "How far away is it?", "What do they mean?"):
            with self.subTest(text=text):
                self.assertNotIn("job",self.say(text,True))
                reply=self.say("Hand that off to the reasoning model, please.",True)
                self.assertNotIn("job",reply)
                self.assertIn("question",reply["message"])
        self.assertFalse(self.r.process_one() or self.r.desktop.tasks or self.sent)

    def test_reasoning_followup_asks_if_missing_expired_or_interrupted(self):
        self.start()
        for text in ("Don't pass that to a bigger model.", "Do not hand this off to a larger model.",
                     "Compare and contrast the two, but don’t switch models."):
            with self.subTest(text=text):
                self.assertNotIn("job", self.say(text))
        for case in ("missing", "expired", "interrupted", "sensitive"):
            with self.subTest(case=case):
                if case == "expired":
                    with mock.patch("talk_session.monotonic", return_value=0):
                        self.say("Why do stars shine?")
                if case == "interrupted":
                    self.say("Why are stars hot?")
                    self.say("Can you open apps?")
                if case == "sensitive":
                    self.say("What is my password?")
                answer = self.say("Hand it off to a larger model.")
                self.assertNotIn("job",answer)
                self.assertIn("question",answer["message"])
        self.assertFalse(self.pc("home")["items"])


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
        self.assertIs(result["desktopTask"],True)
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
        self.assertEqual(self.app.post("talk_start", {"desktop":True}, phone, origin, user)[0], 400)
        other = self.pc("login", code=self.r.pin)["token"]
        self.start()
        ready, paired_talk = self.app.post("talk_start", {"desktop":False}, phone, origin, user)
        self.assertEqual(ready, 200)
        self.assertNotEqual(paired_talk["id"], self.sid)
        self.assertEqual(self.app.post("talk_access", {"id":paired_talk["id"], "desktop":True},
                                       phone, origin, user)[0], 400)
        self.assertEqual(self.app.post("talk_status", {"id":self.sid}, phone, origin, user),
                         (200, {"active":False}))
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
