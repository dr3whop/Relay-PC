"""Subject selection is local and deterministic and never authorizes a write."""
from unittest import TestCase

from desk import safe_name
from output_names import available_name, descriptive_name, matches_name


class OutputNamesTests(TestCase):
    def test_short_subjects_preserve_title_case_and_use_only_the_requested_type(self):
        samples = [
            ("Can you please draw a picture of a blue fox at dawn, watercolor", "png", "Blue fox at dawn.png"),
            ("Create a 5-slide PowerPoint about NASA missions for me?", ".pptx", "NASA missions.pptx"),
            ("# The Art of Flight\nUnrelated body text", ".docx", "The Art of Flight.docx"),
            ("Title: Café by the sea.PPTX", ".pptx", "Café by the sea.pptx"),
            ("星空の写真", ".png", "星空の写真.png"),
            ("Please create a Word document about polar bears", ".docx", "Polar bears.docx"),
            ("Create an Excel workbook to track monthly spending", ".xlsx", "Monthly spending.xlsx"),
            ("Build a spreadsheet for Q4 sales", "xlsx", "Q4 sales.xlsx"),
        ]
        for text, ext, expected in samples:
            with self.subTest(text=text):
                self.assertEqual(descriptive_name(text, ext, "File"), expected)

    def test_rejects_paths_opaque_ids_secrets_and_windows_devices(self):
        for text in ("..\\owner\\secret.txt", "C:\\private\\file", "https://example.org/a", "CON", "LPT1",
                     "api_key = do-not-export", "email user@example.org", "a"*24, "\u202e", "", None,
                     "Account number: 12345", "Card 1234-5678-1234-5678", "PIN = 1234"):
            with self.subTest(text=text):
                self.assertEqual(descriptive_name(text, "png", "Illustration"), "Illustration.png")
        with self.assertRaises(ValueError):
            descriptive_name("River", ".exe", "Illustration")
        name = descriptive_name("Sunrise\u202e over <hills>? More detail", ".png", "Illustration")
        self.assertEqual(name, "Sunrise over hills.png")
        self.assertEqual(safe_name(name, {".png"}), name)

    def test_long_words_and_numbered_collisions_remain_readable_leaves(self):
        name = descriptive_name("Technical reconstruction and implementation of a mechanistic arrangement",
                                ".docx", "Document")
        self.assertEqual(name, "Technical reconstruction and implementation of a mechanistic.docx")
        used = {"River.png", "River (2).png"}
        self.assertEqual(available_name("River.png", used.__contains__), "River (3).png")
        self.assertEqual(available_name("River.docx", used.__contains__), "River.docx")
        for candidate in ("River.png", "River (2).png", "River (10000).png"):
            self.assertTrue(matches_name("River.png", candidate))
        for candidate in ("Other.png", "River (1).png", "River (02).png", "River (10001).png", "River (2).exe"):
            self.assertFalse(matches_name("River.png", candidate))
        with self.assertRaises(ValueError):
            available_name("../River.png", used.__contains__)
