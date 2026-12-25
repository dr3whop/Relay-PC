import unittest

from prompt_refiner import analyze_prompt_intent, expand_structured_prompt


class PromptRefinerTests(unittest.TestCase):
    def test_classifies_clear_requests(self):
        prompts = [
            ("Fix the timeout in relay.py.", "coding"),
            ("Write a Python script that totals receipts as JSON.", "coding"),
            ("Generate a 10-second video of a lighthouse as MP4.", "media_creation"),
            ("Create a slide deck about neighborhood transit.", "media_creation"),
            ("Draft an email inviting Sam to the planning meeting.", "media_creation"),
            ("Edit preview.mp4 to remove its first two seconds.", "media_creation"),
            ("Research residential heat pumps and compare installation costs.", "research"),
            ("Open Notepad.", "desktop_action"),
            ("Visit https://example.org/docs.", "desktop_action"),
            ("Find all PDF files in Downloads.", "file_ops"),
            ("Rename draft.txt to report.txt.", "file_ops"),
            ("What is a heat pump?", "general_chat"),
            ("How can I create a video?", "general_chat"),
        ]
        for prompt, category in prompts:
            with self.subTest(prompt=prompt):
                result = analyze_prompt_intent(prompt)
                self.assertEqual(result["category"], category)
                self.assertFalse(result["needs_clarification"])

    def test_extracts_paths_formats_and_constraints(self):
        result = analyze_prompt_intent(
            r'Fix the parser in "C:\My Repo\parse.py" and tests/test_parse.py, '
            r'return it as a unified diff, without new dependencies, keep the public API.'
        )
        self.assertEqual(result["files"], [r"C:\My Repo\parse.py", "tests/test_parse.py"])
        self.assertEqual(result["target"], r"C:\My Repo\parse.py")
        self.assertEqual(result["output_format"], "unified diff")
        self.assertEqual(result["constraints"], ["without new dependencies", "keep the public API"])
        self.assertFalse(result["needs_clarification"])

    def test_keeps_urls_separate_from_files(self):
        result = analyze_prompt_intent(
            "Summarize (https://example.org/a_(b)/guide.pdf) and compare it with notes.pdf."
        )
        self.assertEqual(result["urls"], ["https://example.org/a_(b)/guide.pdf"])
        self.assertEqual(result["files"], ["notes.pdf"])
        self.assertEqual(len(result["tasks"]), 2)

    def test_literal_or_compound_object_does_not_split_task(self):
        result = analyze_prompt_intent(
            'Create an image titled "First then update the map" using blue and orange.'
        )
        self.assertEqual(len(result["tasks"]), 1)
        self.assertEqual(result["constraints"], ["using blue and orange"])

    def test_splits_ordered_requests_and_aggregates_references(self):
        result = analyze_prompt_intent(
            "Fix app.py without new dependencies, then render a 5-second clip of a heron as MP4;"
            "\n- Open https://example.org/reference"
        )
        self.assertEqual([task["category"] for task in result["tasks"]],
                         ["coding", "media_creation", "desktop_action"])
        self.assertEqual(result["files"], ["app.py"])
        self.assertEqual(result["urls"], ["https://example.org/reference"])
        self.assertEqual(result["constraints"], ["without new dependencies", "5-second"])
        self.assertEqual(result["tasks"][1]["output_format"], "mp4")
        expanded = expand_structured_prompt(
            "Fix app.py and then generate a video of a heron as MP4."
        )
        self.assertIn("1. [coding] Fix app.py", expanded)
        self.assertIn("2. [media_creation] generate a video", expanded)
        self.assertIn("Output format: mp4", expanded)

    def test_vague_requests_return_one_question(self):
        prompts = {
            "": "What would you like me to help with?",
            "Help me": "What would you like me to help with?",
            "Can you help me with this?": "What would you like me to help with?",
            "Fix it": "What code, file, or behavior should I work on?",
            "Make something": "What should I create?",
            "Write a Python script": "What should the code do?",
            "Generate a new video": "What should the requested artifact be about?",
            "Research this": "What topic or source should I look into?",
            "Open it": "What app, website, or control should I use?",
            "Delete everything": "Which file or folder should I work on?",
            "Move notes.txt": "Where should I move it?",
            "Rename report.txt": "What should the new name be?",
            "Convert the file to PDF": "What file should I convert?",
            "Convert notes.txt": "What format should I convert it to?",
        }
        for prompt, question in prompts.items():
            with self.subTest(prompt=prompt):
                result = analyze_prompt_intent(prompt)
                self.assertTrue(result["needs_clarification"])
                self.assertEqual(result["clarifying_question"], question)
                self.assertEqual(expand_structured_prompt(prompt), question)

    def test_later_blocker_stops_expansion(self):
        prompt = "Fix app.py, then move it, then open that app."
        result = analyze_prompt_intent(prompt)
        self.assertEqual(len(result["tasks"]), 3)
        self.assertIsNone(result["tasks"][0]["clarifying_question"])
        self.assertEqual(expand_structured_prompt(prompt), "Which file or folder should I work on?")

    def test_context_resolves_a_follow_up(self):
        hints = {"target": "src/reader.py", "constraints": ["read-only"],
                 "output_format": "unified diff"}
        result = analyze_prompt_intent("Fix it", hints)
        self.assertEqual(result["target"], "src/reader.py")
        self.assertEqual(result["files"], ["src/reader.py"])
        self.assertEqual(result["constraints"], ["read-only"])
        self.assertEqual(result["output_format"], "unified diff")
        self.assertFalse(result["needs_clarification"])

    def test_explicit_values_override_context_and_context_is_not_mutated(self):
        hints = {"target": "old.txt", "category": "coding", "destination": "Old",
                 "constraints": ["offline"], "output_format": "CSV"}
        result = analyze_prompt_intent("Move new.txt to Archive, without overwriting.", hints)
        self.assertEqual(result["category"], "file_ops")
        self.assertEqual(result["target"], "new.txt")
        self.assertEqual(result["destination"], "Archive")
        self.assertEqual(result["constraints"], ["without overwriting"])
        result["constraints"].clear()
        self.assertEqual(hints["constraints"], ["offline"])
        converted = analyze_prompt_intent("Convert new.txt to .PDF.", hints)
        self.assertEqual(converted["output_format"], "pdf")

    def test_context_does_not_fill_unrelated_parts(self):
        result = analyze_prompt_intent(
            "Copy src.txt to Backup; move notes.txt", {"destination": "Archive"}
        )
        self.assertEqual(result["tasks"][0]["destination"], "Backup")
        self.assertIsNone(result["tasks"][1]["destination"])
        self.assertEqual(result["clarifying_question"], "Where should I move it?")

    def test_context_can_supply_a_destination_or_format(self):
        moved = analyze_prompt_intent('Move "notes to self.txt"', {"destination": "Archive"})
        self.assertEqual(moved["target"], "notes to self.txt")
        self.assertEqual(moved["destination"], "Archive")
        self.assertFalse(moved["needs_clarification"])
        converted = analyze_prompt_intent("Convert it", {"target": "notes.txt",
                                                        "output_format": "pdf"})
        self.assertFalse(converted["needs_clarification"])

    def test_blank_or_unsupported_hints_do_not_resolve_a_target(self):
        result = analyze_prompt_intent("Move it", {"target": " ", "files": ["a.txt", "b.txt"]})
        self.assertTrue(result["needs_clarification"])
        self.assertIsNone(result["target"])

    def test_validates_argument_types(self):
        with self.assertRaisesRegex(TypeError, "user_text"):
            analyze_prompt_intent(None)
        with self.assertRaisesRegex(TypeError, "context_hints"):
            expand_structured_prompt("Fix it", ["a.py", "b.py"])


if __name__ == "__main__":
    unittest.main()
