"""Synthetic, explicit percentage questions. No model, files or app required."""
from re import escape
from unittest import TestCase

from text_ratios import calculate


TRAY = (
    "A tray was planned for 240 grams and used 306 grams. "
    "Total extra material for all parts was 90 grams. "
    "What share of the extra material was from the tray? "
    "Give just the percentage and the division."
)
INCREASE = "What is the percentage increase from 240 g to 306 g?"


class TextRatioTests(TestCase):
    def percentage(self, prompt, expected):
        answer = calculate(prompt)
        self.assertIsInstance(answer, str)
        self.assertRegex(answer, rf"(?<![\d.+-]){escape(expected)}\s*%")
        return answer

    def test_percent_of_total_and_increase_have_different_bases(self):
        self.percentage("What percentage is 66 of 90?", "73.3")
        self.percentage(INCREASE, "27.5")
        self.percentage("What percentage is 0 of 90?", "0")
        self.percentage("What percentage is 10 of 40?", "25")

    def test_percent_of_an_amount_returns_an_amount(self):
        for prompt, expected in (
            ("What is 15% of 600?", "90"),
            ("What is 12.5% of 80?", "10"),
        ):
            with self.subTest(prompt=prompt):
                answer = calculate(prompt)
                self.assertIsInstance(answer, str)
                self.assertRegex(answer, rf"(?<![\d.+-]){expected}(?!\d|[.]\d|\s*%)")

    def test_share_uses_extra_over_total_extra_and_shows_the_division(self):
        answer = self.percentage(TRAY, "73.3")
        self.assertNotIn("27.5%", answer)
        self.assertRegex(answer, r"(?<![\d.])66\s*(?:g(?:rams?)?)?\s*[÷/]\s*90(?!\d)")
        rack = TRAY.replace("tray", "rack").replace("240", "120").replace("306", "148").replace("90", "80")
        answer = self.percentage(rack, "35")
        self.assertRegex(answer, r"(?<![\d.])28\s*(?:g(?:rams?)?)?\s*[÷/]\s*80(?!\d)")

    def test_grams_and_kilograms_are_converted_before_arithmetic(self):
        self.percentage("What is the percentage increase from 2 kg to 3 kg?", "50")
        self.percentage("What is the percentage increase from 0.24 kg to 306 g?", "27.5")
        mixed = TRAY.replace("240 grams", "0.24 kg").replace(" grams", " g")
        self.percentage(mixed, "73.3")
        self.percentage(TRAY.replace("90 grams", "0.09 kg"), "73.3")

    def test_ties_round_half_up_instead_of_to_even(self):
        self.percentage("What percentage is 1 of 16?", "6.3")
        self.percentage("What is the percentage increase from 16 g to 17 g?", "6.3")

    def test_zero_denominator_is_undefined(self):
        for prompt in (
            "What percentage is 66 of 0?",
            "What is the percentage increase from 0 g to 306 g?",
            TRAY.replace("306 grams", "240 grams").replace("90 grams", "0 grams"),
        ):
            with self.subTest(prompt=prompt):
                answer = calculate(prompt)
                self.assertIsInstance(answer, str)
                self.assertIn("undefined", answer.lower())

    def test_ambiguous_or_unrelated_text_is_left_to_the_normal_chat_path(self):
        for prompt in (
            TRAY.replace("from the tray?", "from the rack?"),
            TRAY.replace("306 grams", "306 mL"),
            TRAY.replace("90 grams", "90 cm"),
            INCREASE.replace("306 g", "306 mL"),
            INCREASE.replace("240 g", "240"),
            "What percentage is 66 g of 90?",
            TRAY + " Also make a chart.",
            "What percentage is 66 of 90? Then explain the history of fractions.",
            "What is 15% of 600? What is 12% of 300?",
            "What percentage is -66 of 90?",
            "What is 15% of -600?",
            "",
        ):
            with self.subTest(prompt=prompt):
                self.assertIsNone(calculate(prompt))
