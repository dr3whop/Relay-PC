"""Only fixed, reviewed code can implement an approved answer check."""
from unittest import TestCase, mock

import patch_sources as patches
import review


class PatchSourceTests(TestCase):
    def function(self, kind):
        return patches.load(kind, patches.source(kind))

    def test_only_exact_trusted_text_can_reach_compilation(self):
        source = patches.source("bullets")
        class Impostor(str):
            def __ne__(self, other):
                return False
        with mock.patch("builtins.compile", side_effect=AssertionError("Compiled untrusted bytes")):
            for text in (source.replace("\n", "\r\n"), source + "raise Exception()\n",
                         source.encode(), Impostor("raise Exception()"), patches.source("json")):
                with self.assertRaises(ValueError):
                    patches.load("bullets", text)
            for kind in ("__builtins__", "bullets\n", None, [], Impostor("bullets")):
                with self.assertRaises(ValueError):
                    patches.source(kind)

    def test_all_patches_have_positive_and_negative_checks_and_reject_broken_behavior(self):
        for kind in ("arithmetic", "expression", "bullets", "words", "json"):
            with self.subTest(kind=kind):
                fn = self.function(kind)
                self.assertGreaterEqual(patches.verify(kind, fn), 6)
                self.assertNotIn("__import__", fn.__globals__["__builtins__"])
                self.assertNotIn("open", fn.__globals__["__builtins__"])
                with self.assertRaises(ValueError):
                    patches.verify(kind, lambda plan, draft: None)
                with self.assertRaises(ValueError):
                    patches.verify(kind, lambda plan, draft: fn(plan, draft) or "incorrect fallback")
                self.assertIsNone(fn(review.plan("What is 4 + 6 kg?"), None))

    def test_calculator_shortcuts_use_only_the_current_operation_and_its_own_mode(self):
        for kind, prompt, expected in (("arithmetic", "What is 42 - 67?", "-25"),
                                       ("expression", "Calculate 12 * (8 - 8). Number only.", "0")):
            plan = review.plan(prompt)
            self.assertEqual(self.function(kind)(plan, None), expected)
            self.assertIsNone(self.function(kind)(plan, "numeric-looking draft"))
            other = "expression" if kind == "arithmetic" else "arithmetic"
            self.assertIsNone(self.function(other)(plan, None))

    def test_bullets_preserve_text_and_must_also_meet_word_limit(self):
        fn = self.function("bullets")
        plan = review.plan("Give two bullets. Use exactly three words.")
        self.assertEqual(fn(plan, None).count("- …"), 2)
        self.assertEqual(fn(plan, "1. Café  noir\r\n2. 雪"), "- Café  noir\n- 雪")
        for draft in ("1. One\n2. Two", "1. Item A\n3. B", "1. Item A\n2. ",
                      "1. First\n2. Second\n3. Third", "A list\n1. A\n2. B", "- Item A\n- B"):
            self.assertIsNone(fn(plan, draft))

    def test_words_budget_can_change_without_editing_answer_text(self):
        fn = self.function("words")
        plan = review.plan("Give three bullets. Use exactly eight words.")
        self.assertIn("exactly 8 words", fn(plan, None))
        self.assertIn("3, 3, 2", fn(plan, None))
        short = review.plan("Describe a garden in under 5 words.")
        self.assertIn("at most 4 words", fn(short, None))
        self.assertIsNone(fn(short, "A garden is full of flowers."))

    def test_json_uses_only_an_exact_prefix_and_validates_the_entire_remainder(self):
        fn = self.function("json")
        plan = review.plan("Return only JSON.")
        value = '{"raw":"Here is the JSON:", "date":"2026-12-23"}'
        self.assertEqual(fn(plan, "Here is the JSON:\n" + value), value)
        for draft in (value, "JSON: NaN", 'JSON: {"x":1,"x":2}', "JSON: {} optional",
                      "Here is the JSON: {} {}", "My notes\nJSON: {}", "JSON: [1,]"):
            self.assertIsNone(fn(plan, draft))
