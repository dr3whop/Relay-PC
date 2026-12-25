"""In-memory draft and PDF fixtures. No user files, model or viewer."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from unittest import TestCase, mock

from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, TextStringObject

import pdf_copy as pdf


def reader(raw):
    return PdfReader(BytesIO(raw), strict=True)


def descriptor(page):
    font, = page["/Resources"]["/Font"].values()
    return font.get_object()["/FontDescriptor"]


def changed(raw, mutate):
    writer = PdfWriter(clone_from=reader(raw))
    mutate(writer)
    result = BytesIO()
    writer.write(result)
    return result.getvalue()


class ClipboardTests(TestCase):
    def test_pyperclip_preserves_unicode_whitespace_and_empty_text(self):
        with mock.patch.object(pdf, "pyperclip") as backend, mock.patch.object(pdf, "_clipboard_powershell") as fallback:
            for text in ("  Échantillon\t📋\r\nsecond line\n", ""):
                backend.paste.return_value = text
                pdf.write_clipboard_text(text)
                backend.copy.assert_called_with(text)
                self.assertEqual(pdf.read_clipboard_text(), text)
            fallback.assert_not_called()

    def test_unavailable_backend_uses_powershell_and_keeps_text_out_of_arguments(self):
        text = '  📋\t$env:USERNAME; "quotes"\r\nnext\n'
        with mock.patch.object(pdf, "pyperclip", None), mock.patch.object(pdf, "_clipboard_powershell") as shell:
            pdf.write_clipboard_text(text)
            script, payload = shell.call_args.args
            self.assertIn("Set-Clipboard", script)
            self.assertNotIn(text, script)
            self.assertEqual(payload, text.encode("utf-8"))
            for value in (text, ""):
                shell.return_value = value.encode("utf-8")
                self.assertEqual(pdf.read_clipboard_text(), value)
                self.assertIn("Get-Clipboard -Raw", shell.call_args.args[0])

    def test_failed_backend_falls_back_and_rejects_unusable_text(self):
        with mock.patch.object(pdf, "pyperclip") as backend, mock.patch.object(pdf, "_clipboard_powershell") as shell:
            backend.PyperclipException = RuntimeError
            backend.copy.side_effect = backend.paste.side_effect = RuntimeError
            shell.return_value = b"fallback"
            self.assertEqual(pdf.read_clipboard_text(), "fallback")
            pdf.write_clipboard_text("")
            self.assertEqual(shell.call_args.args[1], b"")
            shell.return_value = b"\0"
            with self.assertRaisesRegex(ValueError, "1 MiB"):
                pdf.read_clipboard_text()
            shell.reset_mock()
            for value in ("é" * (pdf.MAX_CLIPBOARD_BYTES // 2 + 1), "nul\0", "\ud800", None):
                with self.subTest(value_type=type(value)), self.assertRaises(ValueError):
                    pdf.write_clipboard_text(value)
            shell.assert_not_called()


class PDFCopyTests(TestCase):
    def test_literal_content_and_quoted_commands_cannot_create_actions_or_links(self):
        content = ('# Keep this heading\n- Keep this list item\n'
                   'BT (fake) Tj ET /OpenAction /JS (alert) \\\n'
                   '<img src="https://example.invalid"> & https://example.invalid\n'
                   'file:///C:/inert.txt\n=HYPERLINK("x")')
        with mock.patch("subprocess.run") as process, mock.patch("socket.socket") as socket:
            raw = pdf.build(content)
            self.assertEqual(pdf.verify(raw, content), 1)
            process.assert_not_called()
            socket.assert_not_called()
        doc = reader(raw)
        self.assertFalse(doc.is_encrypted)
        self.assertFalse({"/Names", "/OpenAction", "/AcroForm", "/AA"} & set(doc.root_object))
        self.assertNotIn("/Annots", doc.pages[0])
        self.assertEqual(doc.pages[0].extract_text(), content + "\n")
        self.assertIn("/FontFile2", descriptor(doc.pages[0]))

    def test_spaces_blank_lines_endings_and_tab_stops_are_visible_in_page_geometry(self):
        content = "\tHeading  \r\n\r\nAB\tC\r  four  \n"
        raw = pdf.build(content)
        page = reader(raw).pages[0]
        self.assertEqual(page.extract_text(), "    Heading  \nAB  C\n  four  \n")
        baselines = [args[-1] for args, op in page.get_contents().operations if op == b"Tm"]
        self.assertEqual(baselines, [720,704,688,672,656])
        self.assertEqual(pdf.verify(raw, content), 1)
        self.assertRaises(ValueError, pdf.verify, raw, content.rstrip())

    def test_wrap_pages_and_long_unbroken_words_never_lose_middle_or_tail(self):
        content = ("The quick brown fox jumps over the lazy dog.  " * 175 +
                   "W"*3400 + " middle marker " + "i"*3000 + " END OF REPORT")
        raw = pdf.build(content)
        pages = reader(raw).pages
        self.assertGreater(len(pages), 2)
        self.assertEqual(pdf.verify(raw, content), len(pages))
        self.assertEqual("".join(p.extract_text().replace("\n", "") for p in pages), content)
        for page in pages:
            for line in page.extract_text().splitlines():
                self.assertLessEqual(pdf._font()[0].stringWidth(line, 11), 480)
        self.assertRaises(ValueError, pdf.verify, raw, content.replace("middle marker", "middle change"))
        self.assertRaises(ValueError, pdf.verify, raw, content[:-1])

    def test_printable_font_repertoire_round_trips_including_typographic_quotes(self):
        source = pdf._font()[0].face
        chars = "".join(chr(i) for i,g in sorted(source.charToGlyph.items())
                        if g and chr(i).isprintable() and source.charWidths.get(i, 0) > 0)
        self.assertGreater(len(chars), 200)
        content = "“Café” • résumé — £3.50 × 2 = £7.00 … € ©\n" + chars
        raw = pdf.build(content)
        self.assertEqual(reader(raw).pages[0].extract_text().replace("\n", ""), content.replace("\n", ""))
        self.assertEqual(pdf.verify(raw, content), 1)

    def test_unsupported_glyphs_invisible_controls_and_surrogates_are_never_replaced(self):
        for char in ("本", "🔬", "→", "\u0301", "\u200d", "\u202e", "\u00a0", "\x00", "\x7f",
                     "\u00ad", "\ud800", "\ufffd"):
            with self.subTest(code=ord(char)):
                content = "Visible" + char + "text"
                for func in (pdf.validate, pdf.build):
                    with self.assertRaisesRegex(ValueError, f"U\\+{ord(char):04X}"):
                        func(content)

    def test_draft_page_and_byte_limits(self):
        for bad in (None, 3, b"not a string", "", " \n\t", "x"*50001, "\t"*13000+"x", "x\n"*1640):
            self.assertRaises(ValueError, pdf.validate, bad)
        full = "W"*50000
        self.assertEqual(pdf.verify(pdf.build(full), full), pdf.validate(full))
        limit = "\n"*1639+"Last page"
        self.assertEqual(pdf.verify(pdf.build(limit), limit), 40)
        for data in (None, b"", "PDF", b"not a PDF", b"x"*(pdf.SIZES+1)):
            self.assertRaises(ValueError, pdf.verify, data, "text")
        with mock.patch.object(pdf, "SIZES", 100):
            self.assertRaises(ValueError, pdf.build, "small")

    def test_injected_action_overlay_modified_page_and_trailing_bytes_fail_before_parse(self):
        text = "Original text"
        raw = pdf.build(text)
        def attach_action(writer):
            writer.root_object[NameObject("/OpenAction")] = DictionaryObject({
                NameObject("/S"):NameObject("/JavaScript"), NameObject("/JS"):TextStringObject("/* test */")})
        replacements = [raw+b"\nextra", raw[:-15], raw.replace(b"Relay", b"Other"),
                        changed(raw, attach_action),
                        changed(raw, lambda w:w.add_blank_page(width=612, height=792))]
        with mock.patch.object(pdf, "PdfReader", side_effect=AssertionError("Never parse these")) as parse:
            for altered in replacements:
                self.assertRaises(ValueError, pdf.verify, altered, text)
            parse.assert_not_called()

    def test_font_swap_is_detected_even_when_extracted_unicode_is_identical(self):
        raw = pdf.build("é")
        wrong = descriptor(reader(pdf.build("à")).pages[0])["/FontFile2"].get_data()
        def replace_font(writer):
            font = DecodedStreamObject()
            font.set_data(wrong)
            descriptor(writer.pages[0])[NameObject("/FontFile2")] = font
        tampered = changed(raw, replace_font)
        self.assertEqual(reader(tampered).pages[0].extract_text(), "é\n")
        # Simulate a defective writer so the independent reopen check must fail.
        with mock.patch.object(pdf, "_render", return_value=tampered):
            self.assertRaises(ValueError, pdf.build, "é")
            self.assertRaises(ValueError, pdf.verify, tampered, "é")

    def test_reopen_detects_clipping_invisible_text_or_incomplete_output_from_writer(self):
        text = "First line\nFinal line"
        raw = pdf.build(text)
        for old, new in ((b"66 720 Tm", b"66 900 Tm"), (b"BT ", b"BT 3 Tr ")):
            def alter(writer):
                page = writer.pages[0]
                original = page.get_contents().get_data()
                self.assertIn(old, original)
                stream = DecodedStreamObject()
                stream.set_data(original.replace(old, new))
                page[NameObject("/Contents")] = stream
            tampered = changed(raw, alter)
            self.assertEqual(reader(tampered).pages[0].extract_text(), text+"\n")
            with mock.patch.object(pdf, "_render", return_value=tampered):
                self.assertRaises(ValueError, pdf.verify, tampered, text)
        with mock.patch.object(pdf, "_render", return_value=pdf.build("First line")):
            self.assertRaises(ValueError, pdf.build, text)

    def test_concurrent_copies_are_deterministic_and_do_not_share_text_or_char_maps(self):
        content = ["é sample"+str(i) if i%2 else "ä other"+str(i) for i in range(8)]
        with ThreadPoolExecutor(4) as pool:
            copies = list(pool.map(pdf.build, content))
        for raw, text in zip(copies, content):
            self.assertEqual(raw, pdf.build(text))
            self.assertEqual(reader(raw).pages[0].extract_text(), text+"\n")
