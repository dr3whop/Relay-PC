"""Verify real Word packages in memory, with no page fetches or Office process."""
from io import BytesIO
from unittest import TestCase, mock

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt

import desk
from document_operations import _verify
from edits import replace_text


class PaperExportTests(TestCase):
    def reopen(self, draft):
        raw = desk.make_file("paper.docx", draft)
        _verify(raw, "docx", draft)
        doc = Document(BytesIO(raw))
        self.assertEqual(desk.extract(raw, ".docx"), "\n".join(p.text for p in doc.paragraphs))
        return doc

    def test_academic_layout_and_page_field(self):
        doc = self.reopen("# Title\n\n## Abstract\nText [1].\n### Methods\n#### Detail\nEnd.")
        self.assertEqual([p.style.name for p in doc.paragraphs],
                         ["Title", "Normal", "Heading 1", "Normal", "Heading 2", "Heading 3", "Normal"])
        section = doc.sections[0]
        self.assertEqual((section.page_width, section.page_height), (Inches(8.5), Inches(11)))
        self.assertEqual([section.left_margin, section.right_margin, section.top_margin,
                          section.bottom_margin], [Inches(1)] * 4)
        self.assertEqual(doc.styles["Title"].paragraph_format.alignment, WD_ALIGN_PARAGRAPH.CENTER)
        self.assertTrue(doc.styles["Heading 1"].paragraph_format.keep_with_next)
        normal = doc.styles["Normal"]
        self.assertEqual((normal.font.name, normal.font.size), ("Times New Roman", Pt(12)))
        self.assertTrue(normal.paragraph_format.widow_control)
        self.assertLess(doc.paragraphs[1].paragraph_format.line_spacing, normal.paragraph_format.space_after)
        footer = section.footer.paragraphs[0]
        self.assertEqual(footer.alignment, WD_ALIGN_PARAGRAPH.CENTER)
        self.assertEqual(footer._p.xpath("w:fldSimple/@w:instr"), ["PAGE"])

    def test_executive_section_styles_text_and_bullets_until_next_heading(self):
        doc = self.reopen("# Study\n## Executive Summary\nThe main result.\n"
                          "- Follow-up action.\n## Methods\nOrdinary text.")
        _, heading, callout, bullet, _, ordinary = doc.paragraphs
        self.assertEqual(str(heading.style.font.color.rgb), "006E68")
        self.assertEqual(callout.style.name, "Executive Takeaways")
        self.assertGreater(callout.style.paragraph_format.left_indent, 0)
        self.assertEqual(callout.style.element.xpath("w:pPr/w:shd/@w:fill"), ["E0EFEC"])
        self.assertEqual(bullet.style.name, "List Bullet")
        self.assertEqual(bullet._p.xpath("w:pPr/w:shd/@w:fill"), ["E0EFEC"])
        self.assertEqual(ordinary.style.name, "Normal")

    def test_notes_keep_plain_text_bullets_numbering_and_inline_emphasis(self):
        draft = ("**Decisions** for *Tuesday* and _Friday_\n- Run `check_file()`\n* 2*3*4 is 24\n"
                 "1. Keep *unfinished markup and user_id_2.\n2. Check [2]\tand [1].\x00")
        doc = self.reopen(draft)
        title, bullet, product, numbered, last = doc.paragraphs
        self.assertEqual(title.style.name, "Normal")
        self.assertEqual([r.text for r in title.runs if r.bold], ["Decisions"])
        self.assertEqual([r.text for r in title.runs if r.italic], ["Tuesday", "Friday"])
        self.assertEqual("".join(r.text for r in title.runs if not r.font.hidden),
                         "Decisions for Tuesday and Friday")
        self.assertEqual((bullet.style.name, product.style.name), ("List Bullet", "List Bullet"))
        self.assertEqual([r.text for r in bullet.runs if r.font.name == "Courier New"], ["check_file()"])
        self.assertFalse(any(r.font.hidden for p in (product, numbered) for r in p.runs))
        self.assertLess(numbered.paragraph_format.first_line_indent, 0)
        self.assertEqual(last.text, "2. Check [2]\tand [1].")

    def test_numbered_sources_only_activate_literal_public_https_urls(self):
        url = "https://example.org/study?year=2024&edition=2"
        rejected = ["file:///C:/local", "http://example.org", "https://127.0.0.1/",
                    "https://example.org/?token=secret", "https://user@example.org/",
                    "https://example.org/?next=https://example.net/", "https://localhost/"]
        draft = ("Claims [1] and [2]. [Link](https://example.com/)\n## Search sources\n"
                 "[1] **Untrusted** — title — " + url + "\n" +
                 "\n".join(f"[{i}] Study — {target}" for i, target in enumerate(rejected, 2)) +
                 "\n## Appendix\n[1] Another study — https://example.net/")
        with mock.patch("socket.getaddrinfo", side_effect=AssertionError("unexpected DNS lookup")):
            doc = self.reopen(draft)
        self.assertEqual([r.target_ref for r in doc.part.rels.values() if r.is_external], [url])
        source = doc.paragraphs[2]
        self.assertEqual(source.hyperlinks[0].text, url)
        self.assertEqual(source.hyperlinks[0].url, url)
        self.assertFalse(any(r.font.hidden for r in source.runs))
        self.assertTrue(source.paragraph_format.keep_together)
        self.assertLess(source.paragraph_format.first_line_indent, 0)

    def test_existing_word_guards(self):
        for draft in ("", "x" * 50001, "line\n" * 801):
            with self.subTest(length=len(draft)), self.assertRaises(ValueError):
                desk.make_file("draft.docx", draft)
        self.assertEqual(len(self.reopen("line\n" * 800).paragraphs), 800)

    def test_exact_edit_preserves_visible_replacement_and_link_destination(self):
        raw = desk.make_file("copy.docx", "**Initial**\n## Search sources\n[1] Site — https://example.org/")
        updated = replace_text(raw, ".docx", "**Initial**", "Changed")
        updated = replace_text(updated, ".docx", "Site", "Publisher")
        doc = Document(BytesIO(updated))
        self.assertEqual("".join(r.text for r in doc.paragraphs[0].runs if not r.font.hidden), "Changed")
        self.assertEqual(doc.paragraphs[-1].hyperlinks[0].url, "https://example.org/")
        with self.assertRaisesRegex(ValueError, "destination"):
            replace_text(updated, ".docx", "example.org", "another.org")
