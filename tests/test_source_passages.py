"""Synthetic documents in memory. No live documents, network, inference or OCR."""
from hashlib import sha256
from io import BytesIO
import json
from unittest import TestCase, mock
from zipfile import ZipFile, ZIP_DEFLATED

from docx import Document
from lxml import etree
from openpyxl import Workbook
from PIL import Image
from pptx import Presentation
from pptx.util import Inches
import pypdf
from reportlab.pdfgen import canvas

import source_passages as sources


def save(document):
    stream = BytesIO()
    document.save(stream)
    return stream.getvalue()


def pdf(count=3, scanned=()):
    stream = BytesIO()
    document = canvas.Canvas(stream)
    for i in range(1, count + 1):
        if i in scanned:
            document.drawInlineImage(Image.new("RGB", (12, 9), "#103e36"), 50, 700)
        else:
            document.drawString(50, 700, "Unique marker 306 g" if i == 41 else f"Record {i}")
        document.showPage()
    document.save()
    return stream.getvalue()


def package(parts):
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as dest:
        for name, data in parts.items():
            dest.writestr(name, data)
    return output.getvalue()


def unpack(raw):
    with ZipFile(BytesIO(raw)) as src:
        return {name: src.read(name) for name in src.namelist()}


class PassageTests(TestCase):
    def check_round_trip(self, name, raw):
        result = sources.extract(name, raw)
        self.assertEqual(result["sha256"], sha256(raw).hexdigest())
        self.assertEqual(result["version"], sources.VERSION)
        self.assertEqual(result["name"], name)
        self.assertEqual(result["coverage"]["chars"], sum(len(p["text"]) for p in result["passages"]))
        self.assertEqual(result["coverage"]["limits"], sources.LIMITS)
        self.assertEqual(result, json.loads(json.dumps(result)))
        self.assertTrue(all(p["label"] and p["text"].strip() for p in result["passages"]))
        if result["passages"]:
            p = result["passages"][-1]
            self.assertEqual(sources.reopen(name, raw, result["sha256"], p["id"], result["version"]), p)
        return result

    def test_page_41_preserves_physical_page_number_and_skips_image_only_page(self):
        before = pypdf.get_configuration()
        raw = pdf(42, scanned=(2,))
        result = self.check_round_trip("manual.pdf", raw)
        self.assertEqual(pypdf.get_configuration(), before)
        coverage = result["coverage"]
        self.assertEqual((coverage["total"], coverage["visited"], coverage["withText"]), (42, 42, 41))
        self.assertEqual(coverage["noText"], ["Page 2"])
        self.assertFalse(coverage["complete"])
        self.assertFalse(coverage["truncated"])
        self.assertIn("OCR", " ".join(coverage["reasons"]))
        hit, = [p for p in result["passages"] if "306 g" in p["text"]]
        self.assertEqual((hit["page"], hit["label"], hit["id"]), (41, "Page 41", 40))
        self.assertEqual(sources.reopen("manual.pdf", raw, result["sha256"], hit["id"]), hit)

    def test_scan_only_and_truncated_pdf_report_missing_coverage(self):
        blank = self.check_round_trip("scan.pdf", pdf(2, scanned=(1, 2)))
        self.assertEqual(blank["passages"], [])
        self.assertEqual(blank["coverage"]["noText"], ["Page 1", "Page 2"])
        self.assertFalse(blank["coverage"]["complete"])
        with mock.patch.dict(sources.LIMITS, pages=2):
            result = self.check_round_trip("manual.pdf", pdf(3))
            self.assertEqual([p["page"] for p in result["passages"]], [1, 2])
            self.assertEqual(result["coverage"]["total"], 3)
            self.assertTrue(result["coverage"]["truncated"])
        with mock.patch.dict(sources.LIMITS, pdfTotalBytes=1):
            result = sources.extract("manual.pdf", pdf(1))
            self.assertTrue(result["coverage"]["truncated"])
            self.assertEqual(result["passages"], [])

    def test_word_body_and_tables_include_actual_empty_paragraph_positions(self):
        doc = Document()
        doc.sections[0].header.paragraphs[0].text = "Excluded header"
        doc.add_paragraph("First")
        doc.add_paragraph()
        table = doc.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Table marker"
        table.cell(0, 1).text = "Second cell"
        last = doc.add_paragraph("After ")
        last.add_run("the table").bold = True
        result = self.check_round_trip("notes.docx", save(doc))
        self.assertEqual([(p["paragraph"], p["text"]) for p in result["passages"]],
                         [(1, "First"), (3, "Table marker"), (4, "Second cell"), (5, "After the table")])
        self.assertEqual(result["coverage"]["visited"], 5)
        self.assertEqual(result["passages"][-1]["label"], "Paragraph 5")
        self.assertTrue(result["coverage"]["complete"])

    def test_presentation_order_follows_relationships_instead_of_zip_names(self):
        deck = Presentation()
        for title in ("First", "", "Last"):
            slide = deck.slides.add_slide(deck.slide_layouts[6])
            if title:
                slide.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(1)).text = title
        parts = unpack(save(deck))
        root = etree.fromstring(parts["ppt/presentation.xml"])
        order = root.find(sources._P + "sldIdLst")
        order.insert(0, order[-1])
        parts["ppt/presentation.xml"] = etree.tostring(root)
        result = self.check_round_trip("deck.pptx", package(parts))
        self.assertEqual([(p["slide"], p["text"]) for p in result["passages"]], [(1, "Last"), (2, "First")])
        self.assertEqual(result["coverage"]["noText"], ["Slide 3"])
        self.assertEqual(result["passages"][0]["label"], "Slide 1")

    def test_workbook_addressing_multi_sheet_formulas_and_hidden_content(self):
        book = Workbook()
        sheet = book.active
        sheet.title = "Maker's lab"
        sheet["B3"] = 306
        sheet["C3"] = "=B3*3"
        sheet["D3"] = "=B3+9"
        second = book.create_sheet("Study")
        second["XFD1048576"] = "Far corner"
        private = book.create_sheet("Hidden")
        private["A1"] = "Do not index me"
        private.sheet_state = "hidden"
        parts = unpack(save(book))
        xml = etree.fromstring(parts["xl/worksheets/sheet1.xml"])
        xml.find(".//" + sources._X + "c[@r='C3']/" + sources._X + "v").text = "918"
        parts["xl/worksheets/sheet1.xml"] = etree.tostring(xml)
        result = self.check_round_trip("materials.xlsx", package(parts))
        self.assertEqual([(p["sheet"], p["cell"], p["text"]) for p in result["passages"]],
                         [("Maker's lab", "B3", "306"), ("Study", "XFD1048576", "Far corner")])
        self.assertEqual(result["passages"][0]["label"], "'Maker''s lab'!B3")
        self.assertEqual(result["coverage"]["skipped"], ["Sheet 3"])
        self.assertEqual((result["coverage"]["formulas"], result["coverage"]["uncached"]), (2, 1))
        self.assertNotIn("Do not index", str(result))
        self.assertFalse(result["coverage"]["complete"])

    def test_shared_strings_and_invalid_cell_or_relationship_fail_closed(self):
        book = Workbook()
        book.active["A4"] = 0
        parts = unpack(save(book))
        path = "xl/worksheets/sheet1.xml"
        xml = etree.fromstring(parts[path])
        cell = xml.find(".//" + sources._X + "c")
        cell.set("t", "s")
        parts[path] = etree.tostring(xml)
        parts["xl/sharedStrings.xml"] = b"""<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
            <si><r><t>Print </t></r><r><t>log</t></r></si></sst>"""
        result = self.check_round_trip("work.xlsx", package(parts))
        self.assertEqual(result["passages"][0]["text"], "Print log")
        rels = "xl/_rels/workbook.xml.rels"
        original = parts[rels]
        parts[rels] = original.replace(b'/xl/worksheets/sheet1.xml', b'https://example.invalid/worksheet')
        self.assertRaises(ValueError, sources.extract, "work.xlsx", package(parts))
        parts[rels] = original
        for value in ("A5", "XFE4", "B0", "A4:B9", "../A1"):
            cell.set("r", value)
            parts[path] = etree.tostring(xml)
            self.assertRaises(ValueError, sources.extract, "work.xlsx", package(parts))

    def test_table_cells_preserve_physical_lines_across_multiline_fields_and_escape_formulas(self):
        raw = b'Part,Amount\r\n"first\r\nsecond",306\r\n"=1+1",-42\r\n'
        result = self.check_round_trip("example.csv", raw)
        hit = result["passages"][3]
        self.assertEqual((hit["cell"], hit["line"], hit["endLine"], hit["text"]), ("B2", 2, 3, "306"))
        self.assertEqual(result["passages"][4]["text"], "'=1+1")
        self.assertEqual(result["passages"][5]["text"], "-42")
        self.assertEqual(result["coverage"]["escaped"], 1)
        self.assertEqual(result["coverage"]["total"], 6)
        self.assertEqual(sources.extract("list.tsv", b"a\tb")["passages"][1]["cell"], "B1")
        with mock.patch.dict(sources.LIMITS, csvRecordChars=12):
            partial = sources.extract("example.csv", b'Part,Value\n"abc\n123456",5\n')
            self.assertEqual(partial["coverage"]["visited"], 2)
            self.assertTrue(partial["coverage"]["truncated"])
            self.assertIsNone(partial["coverage"]["total"])

    def test_line_addresses_encoding_and_bounded_passage_parts(self):
        text = "First\r\n\r\n" + "alphabet" * 200 + "\n# End"
        for name, encoding in (("notes.md", "utf-8-sig"), ("example.txt", "utf-16")):
            result = self.check_round_trip(name, text.encode(encoding))
            self.assertEqual(result["coverage"]["total"], 4)
            self.assertTrue(result["coverage"]["complete"])
            self.assertEqual([p["line"] for p in result["passages"]], [1, 3, 3, 4])
            self.assertEqual(result["passages"][2]["label"], "Line 3 · part 2")
            self.assertEqual(result["passages"][2]["offset"], sources.LIMITS["passageChars"])
            self.assertEqual("".join(p["text"] for p in result["passages"] if p["line"] == 3), "alphabet" * 200)

    def test_limit_reasons_are_visible_and_later_units_can_survive_a_long_line(self):
        with mock.patch.dict(sources.LIMITS, unitChars=4):
            result = self.check_round_trip("sample.txt", b"123456789\nFact")
            self.assertEqual([p["text"] for p in result["passages"]], ["1234", "Fact"])
            self.assertTrue(result["coverage"]["truncated"])
        for adjustment in (dict(chars=5), dict(passages=2), dict(units=2)):
            with self.subTest(adjustment=adjustment), mock.patch.dict(sources.LIMITS, **adjustment):
                result = self.check_round_trip("readme.md", b"one\ntwo\nthree\n")
                self.assertTrue(result["coverage"]["truncated"])
                self.assertFalse(result["coverage"]["complete"])
                self.assertTrue(result["coverage"]["reasons"])
                self.assertLessEqual(result["coverage"]["chars"], sources.LIMITS["chars"])
                self.assertLessEqual(len(result["passages"]), sources.LIMITS["passages"])

    def test_citations_require_the_original_hash_id_and_parser_version(self):
        raw = b"Original\nSecond"
        digest = sha256(raw).hexdigest()
        for content, index, version in ((b"Changed", 1, 1), (raw, 1, 2), (raw, 0, 1),
                                        (raw, True, 1), (raw, 1, True), (raw, 3, 1)):
            self.assertRaises(ValueError, sources.reopen, "doc.txt", content, digest, index, version)
        self.assertRaises(ValueError, sources.reopen, "doc.txt", raw, "bad", 1)

    def test_unsafe_packages_and_xml_are_rejected_without_resolving_an_entity(self):
        doc = Document()
        doc.add_paragraph("Original")
        parts = unpack(save(doc))
        for addition in ("../outside.xml", "word/embeddings/book.xlsx", "word/vbaProject.bin",
                         "word/Document.XML", "word/nested.zip"):
            self.assertRaises(ValueError, sources.extract, "sample.docx", package({**parts, addition: b"x"}))
        unsafe = ('<!DOCTYPE w:document [<!ENTITY test SYSTEM "https://example.invalid/value">]>'
                  f'<w:document xmlns:w="{sources._W[1:-1]}"><w:body><w:p><w:t>&test;</w:t>'
                  '</w:p></w:body></w:document>')
        for encoding in ("utf-8", "utf-16"):
            self.assertRaises(ValueError, sources.extract, "sample.docx",
                              package({"word/document.xml": unsafe.encode(encoding)}))
        for cap in (dict(officeParts=2), dict(officeBytes=100), dict(xmlBytes=100), dict(xmlElements=1)):
            with mock.patch.dict(sources.LIMITS, **cap):
                self.assertRaises(ValueError, sources.extract, "sample.docx", package(parts))

    def test_unsupported_malformed_and_oversized_input_is_rejected(self):
        for name, raw in (("../a.pdf", b"x"), ("x.png", b"png"), ("a.txt", b"\x00bin"),
                          ("a.csv", b'"unclosed'), ("a.docx", b"not a zip"),
                          ("a.pdf", b"not a pdf"), ("a.txt", b"0" * (sources.SIZES + 1)),
                          ("a.txt", b""), ("a.txt", "text")):
            with self.subTest(name=name), self.assertRaises(ValueError):
                sources.extract(name, raw)
