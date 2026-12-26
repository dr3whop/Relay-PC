"""Exact-edit coverage using synthesized, in-memory files only."""
import codecs
from io import BytesIO
import unittest
from zipfile import ZipFile

from desk import make_file
from edits import inspect_bytes, replace_text


def archive(raw):
    with ZipFile(BytesIO(raw)) as z:
        return {n: z.read(n) for n in z.namelist()}


class PlainEditTests(unittest.TestCase):
    def test_encoding_line_endings_and_extensionless(self):
        text = "Résumé\r\nfirst\r\nsecond\nlast\r\n"
        for codec, bom in [("utf-8", b""), ("utf-8", codecs.BOM_UTF8),
                           ("utf-16-le", codecs.BOM_UTF16_LE), ("utf-16-be", codecs.BOM_UTF16_BE),
                           ("utf-16-le", b""), ("utf-16-be", b"")]:
            with self.subTest(codec=codec, bom=bom):
                raw = bom + text.encode(codec)
                self.assertEqual(inspect_bytes(raw, ""), ("text", text))
                output = replace_text(raw, ".py", "first\nsecond", "A\nB")
                self.assertEqual(output, bom + "Résumé\r\nA\r\nB\nlast\r\n".encode(codec))

    def test_only_one_exact_match(self):
        self.assertEqual(replace_text(b"example", ".cfg", "ex", ""), b"ample")
        for raw, old in [(b"test", ""), (b"test", "Test"), (b"aaaa", "aaa"),
                         (b"line\r\none\nline\none", "line\none")]:
            with self.assertRaises(ValueError):
                replace_text(raw, ".txt", old, "new")
        self.assertEqual(replace_text(b"head\r\nword\r\nend", "", "word", "A\nB"), b"head\r\nA\r\nB\r\nend")

    def test_binary_preview_bounded(self):
        data = bytes(range(256)) * 20
        kind, preview = inspect_bytes(data, ".log")
        self.assertEqual(kind, "binary")
        self.assertEqual(bytes.fromhex(preview), data[:1024])
        with self.assertRaisesRegex(ValueError, "Binary"):
            replace_text(data, ".log", "abc", "def")

    def test_literal_table_values_only(self):
        for ext, sep in ((".tsv", "\t"), (".csv", ",")):
            data = f"city{sep}cost\r\nB{sep}1\r\n".encode()
            for expression in ("=1+2", " +SUM(2)", "@function", "-2+3"):
                with self.assertRaisesRegex(ValueError, "formula"):
                    replace_text(data, ext, "1", expression)
            self.assertEqual(replace_text(data, ext, "1", "-3.5"), data.replace(b"1", b"-3.5"))


class DocumentEditTests(unittest.TestCase):
    def test_word_preserves_runs_and_other_parts(self):
        from docx import Document
        doc = Document()
        p = doc.add_paragraph()
        p.add_run("The bright").bold = True
        p.add_run(" green field").italic = True
        doc.add_table(rows=1, cols=1).cell(0, 0).text = "Table text"
        stream = BytesIO()
        doc.save(stream)
        raw = stream.getvalue()
        self.assertEqual(inspect_bytes(raw, ".docx")[0], "docx")
        new = replace_text(raw, ".docx", "bright green", "blue & gold")
        before, after = archive(raw), archive(new)
        self.assertEqual([n for n in before if before[n] != after[n]], ["word/document.xml"])
        result = Document(BytesIO(new))
        self.assertEqual(result.paragraphs[0].text, "The blue & gold field")
        self.assertTrue(result.paragraphs[0].runs[0].bold)
        self.assertTrue(result.paragraphs[0].runs[1].italic)
        patched = replace_text(new, ".docx", "Table text", "Updated")
        self.assertEqual(Document(BytesIO(patched)).tables[0].cell(0, 0).text, "Updated")

    def test_slide_unique_across_deck(self):
        raw = make_file("deck.pptx", "First\nBlue\n---\nSecond\nBlue")
        with self.assertRaisesRegex(ValueError, "more than once"):
            replace_text(raw, ".pptx", "Blue", "Green")
        changed = replace_text(raw, ".pptx", "Second", "Final")
        kind, text = inspect_bytes(changed, ".pptx")
        self.assertEqual(kind, "pptx")
        self.assertIn("Final", text)
        self.assertNotIn("Second", text)
        before, after = archive(raw), archive(changed)
        self.assertEqual([n for n in before if before[n] != after[n]], ["ppt/slides/slide2.xml"])

    def test_workbook_preserves_existing_formulas_and_styles(self):
        from openpyxl import Workbook, load_workbook
        from openpyxl.styles import Font
        book = Workbook()
        sheet = book.active
        sheet.append(["Price", 120, "=B1*3"])
        sheet["A1"].font = Font(bold=True)
        sheet["B1"].number_format = "0.00"
        stream = BytesIO()
        book.save(stream)
        data = stream.getvalue()
        self.assertEqual(inspect_bytes(data, ".xlsx")[0], "xlsx")
        with self.assertRaises(ValueError):
            replace_text(data, ".xlsx", "Price", "=B1+10")
        with self.assertRaises(ValueError):
            replace_text(data, ".xlsx", "B1*3", "B1*5")
        new = replace_text(data, ".xlsx", "Price", "Cost")
        new = replace_text(new, ".xlsx", "120", "145")
        result = load_workbook(BytesIO(new)).active
        self.assertEqual(result["A1"].value, "Cost")
        self.assertTrue(result["A1"].font.bold)
        self.assertEqual(result["B1"].value, 145)
        self.assertEqual(result["B1"].number_format, "0.00")
        self.assertEqual(result["C1"].value, "=B1*3")

    def test_shared_string_references_are_counted_per_cell(self):
        import xlsxwriter
        stream = BytesIO()
        with xlsxwriter.Workbook(stream, {"in_memory": True}) as workbook:
            sheet = workbook.add_worksheet()
            sheet.write_row(0, 0, ["First", "Repeated", "Repeated"])
        data = stream.getvalue()
        with self.assertRaisesRegex(ValueError, "more than once"):
            replace_text(data, ".xlsx", "Repeated", "Other")
        new = replace_text(data, ".xlsx", "First", "Updated")
        self.assertEqual(inspect_bytes(new, ".xlsx")[1], "Updated | Repeated | Repeated")

    def test_pdf_and_macros_are_not_editable(self):
        from reportlab.pdfgen.canvas import Canvas
        stream = BytesIO()
        c = Canvas(stream)
        c.drawString(10, 30, "Extracted text")
        c.save()
        raw = stream.getvalue()
        kind, preview = inspect_bytes(raw, ".pdf")
        self.assertEqual(kind, "pdf")
        self.assertIn("Extracted text", preview)
        with self.assertRaisesRegex(ValueError, "PDF"):
            replace_text(raw, ".pdf", "Extracted", "New")
        stream = BytesIO(make_file("word.docx", "Hello"))
        with ZipFile(stream, "a") as z:
            z.writestr("word/vbaProject.bin", b"placeholder")
        with self.assertRaisesRegex(ValueError, "macro-free"):
            replace_text(stream.getvalue(), ".docx", "Hello", "New")


if __name__ == "__main__":
    unittest.main()
