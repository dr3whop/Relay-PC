"""Offline parsing tests. No windows are opened."""
from unittest import TestCase

from desktop_sequences import split_commands


class SequenceTests(TestCase):
    def test_browser_and_delegated_game_use_separate_parts(self):
        for first, join, second in [
            ("Open firefox", " and ", "play a game"),
            ("Please launch Mozilla Firefox", ", then ", "pick a puzzle!"),
            ("Switch to Firefox", " and then ", "play a quick game"),
            ("Open Chrome", ". Next, ", "play a browser game."),
            ("open firefox", " and ", "find a game to play"),
        ]:
            with self.subTest(first=first, second=second):
                self.assertEqual(split_commands(first+join+second), [first, second])

    def test_play_is_not_a_general_command_separator(self):
        for request in (
            "Open Firefox and play a game of chess",
            "Open Firefox and play a game at example.com",
            "Open Firefox and play a game only if I am signed in",
            "Open Firefox and play a game and send the score",
            "Open Firefox and play music",
            'Type "Open Firefox and play a game"',
            "Search Firefox for work and play a game",
            "Open Firefox and search Google for work and play a game",
            "Write open Firefox and play a game",
            "Open Notes and play a game",
        ):
            with self.subTest(request=request):
                self.assertEqual(split_commands(request), [request])

    def test_then_use_after_switch_leaves_a_separate_visual_objective(self):
        request = "Switch to Notepad then use Next to reach the final page of the stock report"
        self.assertEqual(split_commands(request), ["Switch to Notepad", "use Next to reach the final page of the stock report"])
        for prompt in ("Type this then use Next", "Use Notes then open Calculator",
                       "Search for read then use", "Open Notes and use Next",
                       "Switch to Notepad then use Next only if the file is open"):
            self.assertEqual(split_commands(prompt), [prompt])

    def test_search_is_one_part_of_the_larger_request(self):
        search = "Open a new tab in Firefox and go to google.com and look up youtube"
        prompt = search + ", then open Calculator and switch back to Firefox"
        self.assertEqual(split_commands(prompt), [search, "open Calculator", "switch back to Firefox"])
        self.assertEqual(split_commands(search), [search])
        self.assertEqual(split_commands(search + " and click the first result"),
                         [search, "click the first result"])
        self.assertEqual(split_commands(search + " and summarize the top results"),
                         [search, "summarize the top results"])
        self.assertEqual(split_commands(search + " and open the top search result"),
                         [search, "open the top search result"])
        self.assertEqual(split_commands(search + ", then open Google Chrome"),
                         [search, "open Google Chrome"])

    def test_keeping_the_original_words_and_case(self):
        self.assertEqual(split_commands(' open Notepad, type "Hi" then open Calculator '),
                         ["open Notepad", 'type "Hi"', "open Calculator"])
        self.assertEqual(split_commands("Please launch Paint. Next, select the brush; then click the canvas."),
                         ["Please launch Paint", "select the brush", "click the canvas."])
        self.assertEqual(split_commands("Open Notepad and press Enter and switch back to Firefox"),
                         ["Open Notepad", "press Enter", "switch back to Firefox"])

    def test_quoted_instructions_are_text(self):
        for literal in ['"open Files, then click Settings"', "‘Save, then close’",
                        "'if ready, press Enter'", "'It isn't ready, then open Files'",
                        '“Fish and chips?\n2. Open Mail”',
                        r'"He said \"hi\", then open Calculator"']:
            with self.subTest(literal=literal):
                part = "type " + literal
                self.assertEqual(split_commands("Open Notepad, " + part + " and press Enter"),
                                 ["Open Notepad", part, "press Enter"])

    def test_numbered_instructions(self):
        expected = ["Open Notepad", 'Type "a, then open Calculator"', "Switch to Firefox"]
        for marker, sep in [(".", "\n"), (")", " "), (":", "\r\n")]:
            prompt = sep.join(f"{i}{marker} {command}" for i, command in enumerate(expected, 1))
            self.assertEqual(split_commands(prompt), expected)

    def test_conjunctions_are_not_always_actions(self):
        self.assertEqual(split_commands("Open Books and Music, then open Calendar"),
                         ["Open Books and Music", "open Calendar"])
        self.assertEqual(split_commands("Open John's notes and switch to Calculator"),
                         ["Open John's notes", "switch to Calculator"])

    def test_uncertain_or_ambiguous_requests_stay_whole(self):
        for prompt in [
            "Explain how to open Notepad, then open Calculator.",
            "If Calculator opens, type 123 then press Enter",
            "Open Firefox, then click Save only if the document is correct",
            "Open Firefox, then maybe open Calculator",
            "Open Notepad or open Calculator, then switch to Firefox",
            "Open Notepad, then open Calculator without closing the file",
            "Open Notepad, then open Calculator but don’t press Enter",
            "Open Calculator and type 'hi, then open another window",
            "Open Notepad, type the following text: Open Firefox, then switch to Calculator",
            "Read the directions in this example: Open Firefox, then open Calculator",
            "Click and select the item",
            "Search Google for free and open source programs",
            "Open Firefox and search Google for switch and click",
            "Do you know how to open Notepad, then type a note?",
            "1. Open Firefox\n3. Open Calculator",
            "1. Open Firefox\n2. If prompted, click Continue",
        ]:
            with self.subTest(prompt=prompt):
                self.assertEqual(split_commands(prompt), [prompt])
