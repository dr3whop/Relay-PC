"""Offline whole-desktop navigation. All Windows, model and program calls are simulated."""
import json
from unittest import TestCase, mock

from desktop import Choice, Task
from desktop_apps import App
from desktop_model import _parse
import desktop_navigation as navigation
from model import Stopped
from window_control import Frame, PreviewChanged, Target


NOTEPAD = App("Notepad", "notepad.exe")
CALC = App("Calculator", "calc.exe", aliases=("calculatorapp.exe",))
NOTE = Target(1, 11, 101, "notepad.exe", "Untitled")
NUMBER = Target(2, 22, 202, "CalculatorApp.exe", "Standard")


class NavigationTests(TestCase):
    def setUp(self):
        self.win = self.enterContext(mock.patch.object(navigation, "windows"))
        self.win.PreviewChanged = PreviewChanged
        self.win.activate.side_effect = lambda target, *_: target
        self.win.desktop_windows.return_value = []
        self.win.capture.return_value = Frame((100, 100), b"image")
        self.enterContext(mock.patch.object(navigation.apps, "catalog", return_value=[NOTEPAD, CALC]))
        self.launch = self.enterContext(mock.patch.object(navigation.apps, "launch"))
        self.enterContext(mock.patch.object(navigation, "browser_search", return_value=None))
        self.vision = self.enterContext(mock.patch.object(navigation, "select_vision", return_value="vision"))
        self.check_target = self.enterContext(mock.patch.object(navigation.desktop_plan, "check_target",
                                                               return_value=("ok","Matches.")))
        clock = self.enterContext(mock.patch.object(navigation, "time"))
        clock.monotonic.side_effect = iter(range(50))
        self.task = Task(Choice("owner", None, 0, "test", entire=True), 0, automatic=True)
        self.studio = mock.Mock()
        self.studio.fast, self.studio.budget = True, 2048
        self.log = mock.Mock()
        self.guard = mock.Mock()
        self.commit = mock.Mock(side_effect=lambda perform: perform())

    def execute(self, prompt):
        job = dict(prompt=prompt, model="local", context={"desktop_planner":"planner"})
        return self.task.run(self.studio, job, mock.Mock(), self.log, lambda: False,
                             self.guard, self.commit, mock.Mock())

    def board(self,*steps):
        self.win.desktop_windows.return_value = [NOTE]
        self.win.current_target.return_value = NOTE
        replies = [dict(goals=["Select the note", "Confirm the status"]),
                   dict(action="switch", index=1, explanation="Select the board."), *steps]
        self.studio.generate.side_effect = [({"content":json.dumps(s)}, "stop") for s in replies]

    def game(self, *replies):
        import desktop_browser
        from tests.test_desktop_browser import HOME, GAME
        navigation.apps.catalog.return_value = [App("Firefox","firefox.exe")]
        self.win.desktop_windows.return_value = [HOME]
        self.win.current_target.return_value = GAME
        self.enterContext(mock.patch.object(desktop_browser, "windows", self.win))
        self.enterContext(mock.patch.object(desktop_browser, "time", navigation.time))
        opened = self.enterContext(mock.patch.object(desktop_browser, "_new_tab"))
        self.studio.generate.side_effect = [({"content":json.dumps(r)}, "stop") for r in replies]
        return opened

    def test_generic_game_plan_uses_a_catalog_board_and_rechecks_the_image(self):
        opened = self.game(dict(goals=["Go to a game site and pick a game"]),
                           dict(bad="reply"),dict(status="complete",evidence="Grid with two numbered tiles."))
        result = self.execute("Open Firefox and play a game")
        opened.assert_called_once_with(navigation.apps.catalog.return_value[0],"firefox","2048")
        self.assertIn("2048 is ready to play",result)
        self.assertIn("two numbered tiles",result)
        self.assertEqual(self.win.capture.call_count,2)
        self.assertIn("expected_result", str(self.studio.generate.call_args_list[-1]))
        self.win.apply_step.assert_not_called()

    def test_missing_game_plan_still_requires_a_visible_board(self):
        opened = self.game({}, {}, dict(status="incomplete",evidence="Page still loading."),
                           dict(status="blocked",evidence="Sign in required."))
        with self.assertRaisesRegex(ValueError,"Sign in required"):
            self.execute("Open Firefox and find a game to play")
        opened.assert_called_once()
        self.win.apply_step.assert_not_called()

    def test_stop_while_rechecking_a_game_never_sends_an_input(self):
        opened = self.game(dict(goals=["Choose 2048"]), {})
        def stop_after_check(message):
            if message.startswith("Rechecking"):
                self.guard.side_effect = Stopped()
        self.log.side_effect = stop_after_check
        with self.assertRaises(Stopped):
            self.execute("Open Firefox and play a game")
        opened.assert_called_once()
        self.win.capture.assert_called_once()
        self.win.apply_step.assert_not_called()

    def test_incomplete_result_revises_the_plan_and_finishes_the_missing_work(self):
        click = dict(action="click",x=100,y=400,explanation="Choose Ready.")
        done = dict(action="done",explanation="Ready.")
        self.board(click,done,dict(status="incomplete",evidence="Confirmation is pending."),
                   dict(goals=["Confirm the change"]),click | dict(x=800),done,
                   dict(status="complete",evidence="The status now reads Ready."))
        self.assertEqual(self.execute("Set the board to Ready"), "The status now reads Ready.")
        self.assertEqual([c.args[2]["x"] for c in self.win.apply_step.call_args_list],[100,800])
        calls = self.studio.generate.call_args_list
        self.assertEqual([c.args[0] for c in calls],
                         ["planner","planner","vision","vision","vision","planner","vision","vision","vision"])
        self.assertIn("Confirmation is pending.",calls[5].args[1][1]["content"])
        self.assertIn("Confirm the change",calls[6].args[1][1]["content"][1]["text"])
        self.assertTrue(any(c.args[0].startswith("Revised plan") for c in self.log.call_args_list))
        self.assertEqual((self.studio.fast,self.studio.budget),(True,2048))

    def test_loading_invalid_reply_and_changed_preview_get_new_observations(self):
        click = dict(action="click",x=200,y=100,explanation="Choose Ready.")
        self.board(dict(action="wait",explanation="Loading."),dict(action="bad"),
                   click,dict(goals=["Use the new button"]),
                   click | dict(x=600),dict(action="done",explanation="Ready."),
                   dict(status="complete",evidence="Ready."))
        self.win.apply_step.side_effect = [PreviewChanged("changed"),None]
        # Two consecutive invalid decisions trigger a revised plan before the next action.
        self.assertEqual(self.execute("Set the board to Ready"),"Ready.")
        self.assertEqual([c.args[2]["x"] for c in self.win.apply_step.call_args_list],[200,600])
        self.assertEqual(len(self.task.recent),1)
        self.assertNotIn("200",str(self.task.history))

    def test_ambiguous_input_and_authentication_are_hard_stops(self):
        self.board(dict(action="click",x=300,y=400,explanation="Click."))
        self.win.apply_step.side_effect = ValueError("Windows accepted incomplete input")
        with self.assertRaisesRegex(ValueError,"incomplete input"):
            self.execute("Set the board to Ready")
        self.assertEqual(self.studio.generate.call_count,3)
        self.win.apply_step.assert_called_once()
        self.board(dict(action="blocked",explanation="Sign-in required."))
        with self.assertRaisesRegex(ValueError,"Sign-in required"):
            self.execute("Set the board to Ready")
        self.win.apply_step.assert_called_once()

    def test_wrong_target_never_receives_input_and_operator_gets_feedback(self):
        self.board(dict(action="click",x=250,y=500,explanation="Click what I think is Ready."),
                   dict(action="click",x=750,y=500,explanation="Use the correct control."),
                   dict(action="done",explanation="Ready."),
                   dict(status="complete",evidence="Ready."))
        self.check_target.side_effect=[("adjust","This button is Away."),("ok","Ready.")]
        self.assertEqual(self.execute("Set the status to Ready"),"Ready.")
        self.assertIn("This button is Away.",self.studio.generate.call_args_list[3].args[1][1]["content"][1]["text"])
        self.win.apply_step.assert_called_once()
        self.assertEqual(self.win.apply_step.call_args.args[2]["x"],750)

    def test_control_check_cannot_override_a_block_or_stop(self):
        self.board(dict(action="key",key="enter",explanation="Submit."))
        self.check_target.return_value=("blocked","Uncertain submission.")
        with self.assertRaisesRegex(ValueError,"Uncertain submission"):
            self.execute("Finish the note")
        self.win.apply_step.assert_not_called()
        self.board(dict(action="click",x=100,y=200,explanation="Choose Ready."))
        self.check_target.side_effect=Stopped()
        with self.assertRaises(Stopped):
            self.execute("Set the status to Ready")
        self.win.apply_step.assert_not_called()

    def test_site_keeps_browser_and_domain_together_before_splitting(self):
        app = App("Firefox", "firefox.exe")
        navigation.apps.catalog.return_value = [app]
        self.win.current_target.return_value = Target(5,55,555,app.path,"Example — Mozilla Firefox")
        with mock.patch("desktop_browser.windows", self.win), mock.patch("desktop_browser._new_tab") as launch:
            result = self.execute("Open Firefox and go to example.org.")
        launch.assert_called_once_with(app, "firefox", host="example.org")
        self.assertIn("Firefox", result)
        self.launch.assert_not_called()
        self.vision.assert_not_called()
        self.win.apply_step.assert_not_called()

    def test_indirect_website_intent_is_checked_before_desktop_splitting(self):
        app=App("Firefox","firefox.exe")
        navigation.apps.catalog.return_value=[app]
        self.win.current_target.return_value=Target(5,55,555,app.path,"Example — Mozilla Firefox")
        prompt="I'd like example.org in front of me, in a fresh Firefox tab."
        with mock.patch("desktop_browser.windows",self.win), mock.patch("desktop_browser._new_tab") as launch, \
             mock.patch("task_planning.website",return_value="visit") as classify:
            self.assertIn("example.org",self.execute(prompt))
        self.assertEqual(classify.call_args.args[1:3],("planner",prompt))
        launch.assert_called_once_with(app,"firefox",host="example.org")
        self.assertFalse(self.vision.called or self.win.apply_step.called or self.launch.called)

    def test_mixed_search_and_visual_goal_then_window_switch(self):
        search = "Open a new tab in Firefox and go to google.com and look up youtube"
        def searched(nav,part):
            if part==search:
                nav.task.choice.target = Target(5,55,555,"firefox.exe","youtube - Google Search")
                return "Verified search."
        navigation.browser_search.side_effect=searched
        self.win.desktop_windows.return_value = [NOTE]
        self.studio.generate.side_effect = [({"content":json.dumps(s)},"stop") for s in [
            dict(goals=["Read the title"]),dict(action="done",explanation="YouTube."),
            dict(status="complete",evidence="YouTube is the first result.")]]
        result = self.execute(search+", then read the first result, then switch to Notepad")
        self.assertEqual(result.splitlines(),["Verified search.","YouTube is the first result.","Notepad is in front."])
        self.assertEqual(navigation.browser_search.call_args_list[0].args[1],search)
        self.assertEqual(self.win.capture.call_args.args[0].app,"firefox.exe")
        self.win.apply_step.assert_not_called()
        self.assertEqual(self.task.choice.target,NOTE)

    def test_no_execution_of_a_plan_as_a_program_or_browser_command(self):
        self.win.desktop_windows.return_value = [NOTE]
        self.studio.generate.side_effect = [({"content":json.dumps(s)},"stop") for s in [
            dict(goals=["Open Calculator","Open Firefox and search Google for example"]),
            dict(action="blocked",explanation="Missing information.")]]
        with self.assertRaisesRegex(ValueError,"Missing information"):
            self.execute("Find the selected note")
        self.launch.assert_not_called()
        navigation.browser_search.assert_called_once()
        self.win.apply_step.assert_not_called()

    def test_browser_title_alone_is_not_a_playable_result(self):
        firefox = App("Firefox","firefox.exe")
        window = Target(88,12,345,"firefox.exe","Firefox")
        self.enterContext(mock.patch.object(navigation.apps,"catalog",return_value=[firefox]))
        self.win.desktop_windows.return_value = [window]
        self.enterContext(mock.patch.object(navigation,"open_game",return_value="Solo"))
        self.studio.generate.side_effect = [({"content":json.dumps(s)},"stop") for s in [
            dict(goals=["Choose Solo"]),
            dict(status="incomplete",evidence="Listing, no board."),
            dict(action="wait",explanation="Page loading."),
            dict(action="done",explanation="Grid visible."),
            dict(status="complete",evidence="The board now has numbers and empty squares.")]]
        answer = self.execute("Open Firefox and find a game to play")
        self.assertIn("numbers and empty squares",answer)
        self.assertEqual(self.studio.generate.call_count,5)
        self.win.apply_step.assert_not_called()

    def test_open_two_apps_then_switch_back_without_relaunch_or_capture(self):
        self.launch.side_effect = [NOTE.pid, NUMBER.pid]
        self.win.desktop_windows.side_effect = [[], [NOTE], [NOTE], [NUMBER, NOTE], [NUMBER, NOTE]]
        answer = self.execute("Open Notepad, then open Calculator and switch back to Notepad.")
        self.assertEqual(answer, "Notepad is in front.")
        self.assertEqual(self.launch.call_args_list, [mock.call(NOTEPAD), mock.call(CALC)])
        self.assertEqual([call.args[0] for call in self.win.activate.call_args_list], [NOTE, NUMBER, NOTE])
        self.assertEqual(self.task.choice.target, NOTE)
        self.vision.assert_not_called()
        self.win.capture.assert_not_called()

    def test_switch_to_closed_window_does_not_start_it(self):
        with self.assertRaisesRegex(ValueError, "not open"):
            self.execute("Switch to Notepad")
        self.launch.assert_not_called()
        self.win.activate.assert_not_called()

    def test_verified_sequence_stops_before_second_launch_when_focus_is_lost(self):
        self.task.conversation = mock.Mock()
        self.task.conversation.core.offline = False
        self.win.desktop_windows.return_value = [NOTE]
        self.win.current_target.return_value = NUMBER
        with self.assertRaisesRegex(ValueError, "foreground window changed"):
            self.execute("Open Notepad, then open Calculator")
        self.win.activate.assert_called_once_with(NOTE, self.guard, self.commit)
        self.launch.assert_not_called()

    def test_spoken_app_name_with_article_and_question_mark(self):
        self.win.desktop_windows.return_value = [NUMBER]
        self.assertEqual(self.execute("Bring up the calculator?"), "Calculator is in front.")
        self.win.activate.assert_called_once_with(NUMBER, self.guard, self.commit)
        self.launch.assert_not_called()
        self.vision.assert_not_called()

    def test_canonical_app_must_match_one_installed_program(self):
        for entries in ([], [NOTEPAD, App("Notepad","other.exe")]):
            navigation.apps.catalog.return_value=entries
            with self.assertRaisesRegex(ValueError,"installed"):
                self.execute("Open Notepad")
        self.assertFalse(self.launch.called or self.win.capture.called or self.win.apply_step.called)

    def test_guard_and_commit_can_stop_a_launch(self):
        self.guard.side_effect = Stopped()
        with self.assertRaises(Stopped):
            self.execute("Open Notepad")
        self.win.desktop_windows.assert_not_called()
        self.guard.side_effect = None
        self.commit.side_effect = Stopped()
        with self.assertRaises(Stopped):
            self.execute("Open Notepad")
        self.launch.assert_not_called()
        self.win.activate.assert_not_called()

    def test_model_switch_uses_ranked_list_and_replans_if_focus_changes(self):
        self.win.desktop_windows.return_value = [NUMBER, NOTE]
        self.win.current_target.return_value = NUMBER
        self.studio.generate.side_effect = [
            ({"content":json.dumps(step)}, "stop") for step in [
                dict(goals=["Focus the requested field"]),
                dict(action="switch", index=1, explanation="Select Untitled."),
                dict(action="click", x=10, y=30, explanation="Click the field."),
                dict(action="blocked", explanation="Focus changed."),
            ]
        ]
        with self.assertRaisesRegex(ValueError, "Focus changed"):
            self.execute("Click in Untitled")
        self.win.activate.assert_called_once_with(NOTE, self.guard, self.commit)
        self.win.capture.assert_called_once_with(NOTE, guard=self.guard, stage=mock.ANY, preferred="print")
        self.win.apply_step.assert_called_once()
        self.assertEqual(self.win.apply_step.call_args.args[:2], (NOTE, self.win.capture.return_value))
        self.assertIsNone(self.task.choice.target)
        plan, before, during, after = [call.args[1][1]["content"] for call in self.studio.generate.call_args_list]
        self.assertIn("Click in Untitled",plan)
        self.assertIsInstance(before, str)
        self.assertEqual(during[0]["type"], "image_url")
        self.assertIsInstance(after, str)

    def test_stops_repeated_app_switches_without_input(self):
        self.win.desktop_windows.return_value = [NOTE, NUMBER]
        reply = dict(action="switch", index=1, explanation="Switch to the other app.")
        self.studio.generate.side_effect = [({"content":'{"goals":["Compare windows"]}'}, "stop")] + [
            ({"content":json.dumps(reply)}, "stop")] * 5
        with self.assertRaisesRegex(ValueError, "returning to the same apps"):
            self.execute("Compare both windows")
        self.assertEqual([call.args[0] for call in self.win.activate.call_args_list],
                         [NOTE, NUMBER, NOTE, NUMBER])
        self.win.apply_step.assert_not_called()


class NavigationModelTests(TestCase):
    def test_only_valid_numbered_entries_in_the_correct_list(self):
        info = dict(current="", windows=[NOTE.name], apps=[NOTEPAD.name, CALC.name])
        for action, last in (("open", 2), ("switch", 1)):
            step = dict(action=action, index=last, explanation="Choose this.")
            self.assertEqual(_parse(json.dumps(step), navigation=info), step)
            with self.assertRaises(ValueError):
                _parse(json.dumps(step))
            for extra in [dict(index=i) for i in (False, 0, -1, "1", last+1)] + [
                    dict(path="other.exe"), dict(args=["extra"])]:
                with self.subTest(action=action, extra=extra), self.assertRaises(ValueError):
                    _parse(json.dumps(step | extra), navigation=info)

    def test_input_needs_selection_and_browser_keys_need_a_browser(self):
        empty = dict(current="", windows=[], apps=[], browser=False)
        editor = empty | dict(current=NOTE.name)
        browser = empty | dict(current="Firefox", browser=True)
        for step in [dict(action="click", x=0, y=10), dict(action="type", text="Hello"),
                     dict(action="key", key="ctrl+t"), dict(action="key", key="ctrl+l")]:
            reply = json.dumps(step | dict(explanation="Perform this input."))
            with self.assertRaises(ValueError):
                _parse(reply, navigation=empty)
            if step["action"] == "key":
                with self.assertRaises(ValueError):
                    _parse(reply, navigation=editor)
            self.assertEqual(_parse(reply, navigation=browser)["action"], step["action"])
