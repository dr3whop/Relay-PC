"""Exercise Relay's search path without launching a browser or sending Windows input."""
from dataclasses import replace
from unittest import TestCase, mock

import desktop_browser as browser
from desktop_apps import App
from model import Stopped
from window_control import Target


PROMPT = "Open a new tab in Firefox and go to google.com and look up youtube"
HOME = Target(10, 12, 13, "firefox.exe", "Google — Mozilla Firefox")
RESULTS = replace(HOME, title="youtube - Google Search — Mozilla Firefox")
GAME = replace(HOME, title="2048 • Play the Free Online Game — Mozilla Firefox")


class BrowserTests(TestCase):
    def setUp(self):
        self.nav = mock.Mock()
        self.nav.apps = [App("Firefox", "firefox.exe")]
        self.nav.commit.side_effect = lambda operation: operation()
        self.open = self.enterContext(mock.patch.object(browser, "_new_tab"))
        self.win = self.enterContext(mock.patch.object(browser, "windows"))
        self.win.desktop_windows.return_value = []
        self.win.current_target.side_effect = [HOME, RESULTS]
        self.win.records.side_effect = lambda device, action, point: (action,)
        self.win.focused_control.return_value = 37
        api = self.win.native.return_value
        api.active_root_handle.return_value = api.focus_root_handle.return_value = HOME.handle
        api._user32.GetAsyncKeyState.return_value = 0
        self.device = self.enterContext(mock.patch("noca_win.inputs.WindowsInput")).return_value
        self.device.submit_batch.return_value = 1
        self.clock = self.enterContext(mock.patch.object(browser, "time"))
        self.clock.monotonic.side_effect = iter(range(100))

    def test_new_tab_types_only_query_then_enter(self):
        self.assertIn("youtube", browser.browser_search(self.nav, PROMPT))
        self.open.assert_called_once_with(self.nav.apps[0], "firefox", "google")
        self.assertEqual(self.device.submit_batch.call_args_list, [
            mock.call(({"action":"type", "text":"youtube"},)),
            mock.call(({"action":"key", "key":"enter"},)),
        ])
        self.assertEqual(self.win.verify.call_count, 2)
        self.assertEqual(self.nav.task.choice.target, RESULTS)

    def test_wrong_query_never_reports_success(self):
        for query in ("https://www.google.com/search?q=youtube", "youtube music", "not youtube"):
            wrong = replace(RESULTS, title=RESULTS.title.replace("youtube", query))
            self.win.current_target.side_effect = [HOME] + [wrong] * 21
            with self.subTest(query=query), self.assertRaisesRegex(ValueError, "could not verify"):
                browser.browser_search(self.nav, PROMPT)

    def test_preexisting_page_and_unrelated_google_page_are_not_new_home(self):
        self.win.desktop_windows.return_value = [HOME]
        self.win.current_target.side_effect = [HOME, replace(HOME, title="Google Docs — Mozilla Firefox")] * 10
        with self.assertRaisesRegex(ValueError, "home page"):
            browser.browser_search(self.nav, PROMPT)
        self.device.submit_batch.assert_not_called()

    def test_focus_change_before_enter_stops_submission(self):
        self.win.focused_control.side_effect = [37, 38]
        with self.assertRaisesRegex(ValueError, "lost focus"):
            browser.browser_search(self.nav, PROMPT)
        self.device.submit_batch.assert_called_once_with(({"action":"type", "text":"youtube"},))

    def test_cancel_after_typing_stops_submission(self):
        def interrupt(batch):
            self.nav.guard.side_effect = Stopped()
            return len(batch)
        self.device.submit_batch.side_effect = interrupt
        with self.assertRaises(Stopped):
            browser.browser_search(self.nav, PROMPT)
        self.device.submit_batch.assert_called_once()

    def test_only_explicit_simple_searches(self):
        self.assertEqual(browser.parse_search(
            'Opening a new tab in Firefox and going to google.com and looking up "YouTube".'),
            ("firefox", "google", "YouTube"))
        for other in (PROMPT+" and click a video", PROMPT+" then sign in",
                      PROMPT.replace("google.com", "google.com.example.org"), "Search Google"):
            with self.subTest(prompt=other):
                self.assertIsNone(browser.browser_search(self.nav, other))
        self.open.assert_not_called()

    def test_generic_game_choice_uses_a_catalog_key_and_checks_browser_identity(self):
        self.nav.selected = HOME
        grid = replace(HOME,title="Solo, from Simon Tatham's Portable Puzzle Collection — Mozilla Firefox")
        self.win.desktop_windows.return_value = [HOME]
        self.win.current_target.side_effect = [HOME,replace(grid,app="other.exe"),grid]
        result = browser.open_game(self.nav,"find a game to play",["Choose Solo at https://example.invalid/"])
        self.assertEqual(result,"Solo")
        self.open.assert_called_once_with(self.nav.apps[0],"firefox","Solo")
        self.assertEqual(self.nav.selected,grid)

    def test_plan_keeps_the_catalog_choice_and_discards_model_destinations(self):
        options = browser.game_options(HOME, "play a game")
        for proposal, key in [(["Choose SOLO via https://example.invalid/"],"Solo"),
                              (["Pick Mines"],"Mines"), ([], "2048"),
                              (["Choose a game on https://example.invalid/"],"2048")]:
            with self.subTest(key=key, proposal=proposal):
                goals = browser.game_plan(options, proposal)
                self.assertEqual(goals, ["Open "+key,"Verify the "+options[key]])
        for specific in ("Play a game of chess", "Play a game at example.com"):
            self.assertEqual(browser.game_options(HOME,specific),{})

    def test_new_game_in_background_firefox_is_brought_forward(self):
        other = replace(GAME,handle=33)
        self.nav.selected = HOME
        self.win.desktop_windows.side_effect = [[HOME], [HOME,other]]
        self.win.current_target.side_effect = [None]
        self.win.activate.return_value = other
        self.assertEqual(browser.open_game(self.nav,"pick a game",["2048"]),"2048")
        self.win.activate.assert_called_once_with(other,self.nav.guard,self.nav.commit)
        self.assertEqual(self.nav.selected,other)
        self.assertEqual(self.nav.task.choice.target,other)
        self.open.assert_called_once()

    def test_reactivate_game_already_selected_instead_of_duplicate_tab(self):
        self.nav.selected = GAME
        self.win.desktop_windows.return_value = [HOME,GAME]
        self.win.activate.return_value = GAME
        self.assertEqual(browser.open_game(self.nav,"pick a game",["2048"]),"2048")
        self.win.activate.assert_called_once_with(GAME,self.nav.guard,self.nav.commit)
        self.open.assert_not_called()

    def test_game_search_result_is_not_the_game(self):
        listing = replace(HOME,title="2048 - Google Search — Mozilla Firefox")
        self.nav.selected = listing
        self.win.desktop_windows.return_value = [listing]
        self.win.current_target.side_effect = [listing,GAME]
        self.assertEqual(browser.open_game(self.nav,"pick a game",["2048"]),"2048")
        self.open.assert_called_once()
        self.assertEqual(self.nav.selected,GAME)

    def test_ambiguous_or_preexisting_background_tabs_are_not_activated(self):
        self.nav.selected = HOME
        other = replace(GAME,handle=44)
        self.win.desktop_windows.side_effect = [[HOME,other],[other],[GAME,other,replace(GAME,handle=55)],[GAME]]
        self.win.current_target.side_effect = [None,HOME,GAME]
        self.assertEqual(browser.open_game(self.nav,"pick a game",["2048"]),"2048")
        self.win.activate.assert_not_called()
        self.assertEqual(self.nav.selected,GAME)

    def test_recheck_focused_tab_identity_and_title(self):
        self.nav.selected = HOME
        for switched in (replace(GAME,pid=99),RESULTS):
            self.win.desktop_windows.side_effect = [[HOME],[GAME]]
            self.win.current_target.side_effect = [None]
            self.win.activate.return_value = switched
            with self.subTest(switched=switched), self.assertRaisesRegex(ValueError,"tab changed"):
                browser.open_game(self.nav,"pick a game",["2048"])
            self.assertEqual(self.nav.selected,HOME)

    def test_no_generic_destination_for_specific_game_site_or_unrelated_request(self):
        self.nav.selected = HOME
        for part in ("find a chess game", "find a game to play on example.com", "close a game", "read the news"):
            self.assertIsNone(browser.open_game(self.nav,part,["Choose 2048"]))
        self.assertIsNone(browser.open_game(self.nav,"pick a game",["Visit https://example.invalid/"]))
        self.open.assert_not_called()
