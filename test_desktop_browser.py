"""Exercise Relay's browser shortcuts without launching a browser or sending Windows input."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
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
        self.real_tab = browser._new_tab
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

    def test_site_uses_the_exact_https_home_page_without_keyboard_input(self):
        page = replace(HOME, title="Example: Watch shows online — Mozilla Firefox")
        self.win.current_target.side_effect = [replace(page, app="chrome.exe"), page]
        with TemporaryDirectory() as tmp, mock.patch.object(browser.subprocess, "Popen") as popen:
            exe = Path(tmp).resolve() / "firefox.exe"
            exe.touch()
            self.nav.apps = [App("Firefox", str(exe))]
            self.open.side_effect = self.real_tab
            result = browser.open_website(self.nav, "I want you to open Firefox and go to Example.org.")
            popen.assert_called_once()
            self.assertEqual(popen.call_args.args[0], [str(exe), "-new-tab", "https://example.org/"])
        self.assertIn("example.org", result)
        self.assertIn("Firefox", result)
        self.assertEqual(self.nav.task.choice.target, page)
        self.nav.commit.assert_called_once()
        self.device.submit_batch.assert_not_called()

    def test_site_parses_only_standalone_browser_instructions(self):
        for prompt, expected in (
            ("Open a new tab in Mozilla Firefox and visit https://www.Example.org/", ("firefox","www.example.org")),
            ("Open example.com in Google Chrome", ("chrome","example.com")),
            ("Go to example.org in my web browser.", (None,"example.org")),
            ("Open Firefox and go to example.org in my web browser.", ("firefox","example.org")),
            ("Open Firefox, then visit example.org in Firefox.", ("firefox","example.org")),
            ("Please visit example.net", (None,"example.net")),
            ("Navigate to docs.example.org", (None,"docs.example.org")),
            ("Can you open example.org?", (None,"example.org")),
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(browser.parse_website(prompt), expected)
        for text in ("Open Firefox", "Open notes.txt", "Open Calculator.exe", "Go to page 2",
                     "Open report.csv in Firefox", "Open Firefox and open payroll.pdf", r"Open C:\Files\index.html",
                     "Don't open example.org", "You never open example.org in Firefox.",
                     "What if I open example.org?", "Type 'open example.org'", PROMPT,
                     "Open Firefox and visit example.org and sign in", "Open example.org if it is safe",
                     "Open up Firefox and go to example.org for me and log in.",
                     "Open up Firefox and go to example.org if I say yes.",
                     "Don't open up Firefox and visit example.org for me.",
                     "Open up payroll.pdf in Firefox for me."):
            with self.subTest(text=text):
                self.assertIsNone(browser.open_website(self.nav, text))
        with self.assertRaisesRegex(ValueError, "one browser"):
            browser.open_website(self.nav, "Open Firefox and go to example.org in Edge")
        with self.assertRaisesRegex(ValueError, "one browser"):
            browser.plan_website("Open up Firefox and go to example.org in Edge for me?",lambda text:"visit")
        self.open.assert_not_called()

    def test_website_planner_decides_intent_but_only_the_user_supplies_arguments(self):
        classify=mock.Mock(return_value="visit")
        for prompt,expected in (
            ("Open up Firefox and go to countryroll.com for me?",("firefox","countryroll.com")),
            ("Could you open up Microsoft Edge, then visit Example.org for me, please?", ("edge","example.org")),
            ("Please open up example.net in Chrome for me.", ("chrome","example.net")),
            ("Go to example.net, please.", (None,"example.net")),
            ("Can we get Example.org up on the screen through Google Chrome?",("chrome","example.org")),
            ("I need example.com in front of me. Let's use Edge.",("edge","example.com")),
            ("When you get a moment, take me over to https://example.net/ please.",(None,"example.net")),
            ("I'd like Firefox.com in a new tab if possible.",None),
            ("I'd like Firefox.com in a new tab.",(None,"firefox.com")),
        ):
            with self.subTest(prompt=prompt):
                command=browser.plan_website(prompt,classify)
                classify.assert_called_with(prompt)
                self.assertEqual(browser.parse_website(command) if command else None,expected)
        for intent in ("advice","negated","multiple","other","visit evil.org",None):
            classify.return_value=intent
            self.assertEqual(browser.plan_website("Put example.org in front of me.",classify),"")
            self.assertEqual(browser.plan_website("Open up Firefox and go to countryroll.com for me?",classify),"")
        classify.reset_mock()
        for prompt in ("Open Firefox","Type 1.25","Open notes.txt","Open script.py","Open a.txt and b.txt",
                       "Calculate 1.2 x 4",PROMPT):
            self.assertIsNone(browser.plan_website(prompt,classify),prompt)
        classify.assert_not_called()
        self.open.assert_not_called()
        self.device.submit_batch.assert_not_called()

    def test_false_positive_website_plan_cannot_expand_literal_scope(self):
        for prompt in ("Don't visit example.org yet", "Can you explain how to open example.org?",
                       "Put example.org on screen and click a result.", "Pull up example.org or example.com",
                       "Try 'visit example.org' as a command.", "Bring up example.org in Opera.",
                       "If I ask, go to example.org", "Show example.org then sign in.",
                       "Get example.org on screen using Firefoxx.","See example.net in Chrome and hit enter."):
            self.assertFalse(browser.plan_website(prompt,lambda text:"visit"),prompt)
        for address in ("example.org/page","example.org?key=1","https://example.org:443","name@example.org",
                        "http://example.org","127.0.0.1","example.invalid","example.org\\@other.org"):
            with self.subTest(address=address), self.assertRaisesRegex(ValueError,"domain"):
                browser.plan_website("Bring "+address+" up in a Chrome tab.",lambda text:"visit")
        with self.assertRaisesRegex(ValueError,"one browser"):
            browser.plan_website("Firefox or Edge would be good for example.org.",lambda text:"visit")
        self.open.assert_not_called()

    def test_unsafe_site_does_not_reach_browser_or_input(self):
        for address in ("file:///C:/file", "javascript:alert(1)", "http://example.org", "https://example.org:443",
                        "user@example.org", "example.org/login", "example.org?token=a", "https://example.org/#here",
                        "localhost", "localhost.local", "127.0.0.1", "[::1]", "a.b.internal", "a.invalid",
                        "a..org", "x"*64+".org", "example.org\\@evil.org", "éxample.org", "-private-window"):
            with self.subTest(address=address), self.assertRaisesRegex(ValueError, "domain"):
                browser.open_website(self.nav, "Open Firefox and go to "+address)
            if address!="-private-window":
                with self.subTest(address=address), self.assertRaisesRegex(ValueError, "domain"):
                    browser.plan_website("Open up Firefox and go to "+address+" for me?",lambda text:"visit")
        self.open.assert_not_called()
        self.nav.commit.assert_not_called()
        self.device.submit_batch.assert_not_called()

    def test_site_uses_exact_default_and_never_retries_unconfirmed_tab(self):
        old = replace(HOME, title="Example — Mozilla Firefox")
        self.win.desktop_windows.return_value = [old]
        self.win.current_target.side_effect = [
            old, replace(old, title="example.org - Google Search — Mozilla Firefox"),
            replace(old, title="ExampleShop — Mozilla Firefox"), replace(old, title="Problem loading page")
        ] * 5
        with mock.patch.object(browser, "_default_browser_path", return_value="firefox.exe"):
            with self.assertRaisesRegex(ValueError, "title"):
                browser.open_website(self.nav, "Go to example.org")
        self.open.assert_called_once_with(self.nav.apps[0], "firefox", host="example.org")
        self.device.submit_batch.assert_not_called()

    def test_site_respects_cancellation_and_never_substitutes_another_browser(self):
        with self.assertRaisesRegex(ValueError, "browser"):
            browser.open_website(self.nav, "Open example.org in Chrome.")
        self.nav.guard.side_effect = Stopped()
        with self.assertRaises(Stopped):
            browser.open_website(self.nav, "Open example.org in Firefox")
        self.open.assert_not_called()
        self.nav.guard.side_effect = None
        self.open.side_effect = lambda *a, **k: setattr(self.nav.guard, "side_effect", Stopped())
        with self.assertRaises(Stopped):
            browser.open_website(self.nav, "Open example.org in Firefox")
        self.open.assert_called_once()
        self.device.submit_batch.assert_not_called()

    def test_new_tab_types_only_query_then_enter(self):
        self.assertIn("youtube", browser.browser_search(self.nav, PROMPT))
        self.open.assert_called_once_with(self.nav.apps[0], "firefox", "google")
        self.assertEqual(self.device.submit_batch.call_args_list, [
            mock.call(({"action":"type", "text":"youtube"},)),
            mock.call(({"action":"key", "key":"enter"},)),
        ])
        self.assertEqual(self.win.verify.call_count, 2)
        self.assertEqual(self.nav.task.choice.target, RESULTS)

    def test_default_browser_must_match_catalog_path(self):
        self.nav.apps.insert(0, App("Google Chrome", "chrome.exe"))
        with mock.patch.object(browser, "_default_browser_path", return_value="FIREFOX.EXE"):
            result = browser.browser_search(self.nav, 'Please search on Google for “youtube”.')
        self.assertIn("Firefox", result)
        self.open.assert_called_once_with(self.nav.apps[1], "firefox", "google")
        self.device.submit_batch.assert_any_call(({"action":"type", "text":"youtube"},))

    def test_no_guess_when_default_browser_is_unavailable(self):
        self.nav.apps.append(App("Editor", "editor.exe"))
        for path in ("", "other/firefox.exe", "editor.exe", "brave.exe"):
            with self.subTest(path=path), mock.patch.object(browser, "_default_browser_path", return_value=path):
                with self.assertRaisesRegex(ValueError, "default browser"):
                    browser.browser_search(self.nav, "Search Google for black holes.")
        self.open.assert_not_called()
        self.device.submit_batch.assert_not_called()

    def test_default_search_never_sends_private_or_compound_text(self):
        for subject in ("my notes", "user@example.org", "black holes, don't search online",
                        "stars and click a result", "stars, then open a result", "stars, click a result",
                        "stars, please click on the first link", "stars and please email this to Jill",
                        "https://example.org/", "x"*241, "…"):
            with self.subTest(subject=subject):
                self.assertIsNone(browser.parse_search("Search Google for " + subject))
        for prefix in ("Search Google for ", "Open Firefox and search Google for "):
            with self.subTest(prefix=prefix), self.assertRaisesRegex(ValueError, "public Google search"):
                browser.browser_search(self.nav, prefix + "my private notes")
        self.open.assert_not_called()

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
