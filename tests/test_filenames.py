"""Offline tests for filename handling and text exports."""
import csv
import io
import json
import tempfile
import unittest

from desk import Desk, NAME_LIMIT, OUT_TYPES, make_file, safe_name


class NameTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.desk = Desk(tmp.name)

    def draft(self, name, body="Hello"):
        return self.desk.proposal("write_file", {"name": name, "content": body})

    def test_model_path_is_a_label_only(self):
        for name in (r'"C:\Users\Person\Desktop\notes.txt"', "Downloads/notes.txt",
                     "/home/person/notes.txt", " `notes` "):
            with self.subTest(name=name):
                plan = self.draft(name)
                self.assertEqual(plan["name"], "notes.txt")
        self.assertEqual(self.desk.listing(), [])
        self.assertEqual(self.desk.perform(plan)[1], "notes.txt")
        self.assertEqual(self.desk.read("notes.txt"), b"Hello")
        self.assertEqual(self.desk.perform(plan)[1], "notes (1).txt")

    def test_title_cleanup_and_format_aliases(self):
        self.assertEqual(self.draft("Plan: 10:30? v2.DOC")["name"], "Plan- 10-30_ v2.docx")
        self.assertEqual(self.draft("Résumé & Q3 (2019).markdown")["name"], "Résumé & Q3 (2019).md")
        self.assertEqual(self.draft("Invoice.xls")["name"], "Invoice.xlsx")
        self.assertEqual(self.draft("Key points.ppt")["name"], "Key points.pptx")
        self.assertEqual(self.draft("Team minutes")["name"], "Team minutes.txt")

    def test_new_upload_preserves_unicode_and_shorten_only_new_names(self):
        actual = self.desk.store("  Résumé & 表 (3).TXT  ", b"abc", upload=True)
        self.assertEqual(actual, "Résumé & 表 (3).TXT")
        self.assertEqual(self.desk.read(actual), b"abc")
        for base in ("A" * 135, "😃" * 140):
            name = base + ".TXT"
            first = self.desk.store(name, b"first", upload=True)
            second = self.desk.store(name, b"second", upload=True)
            self.assertLessEqual(len(first), NAME_LIMIT)
            self.assertLessEqual(len(second), NAME_LIMIT)
            self.assertTrue(first.endswith(".TXT"))
            self.assertTrue(second.endswith(" (1).TXT"))
            self.assertEqual(self.desk.read(first), b"first")
            self.assertEqual(self.desk.read(second), b"second")
            self.assertEqual(self.draft(name)["name"], first)
            with self.assertRaisesRegex(ValueError, "characters"):
                self.desk.read(name)

    def test_uploads_reads_and_approved_writes_never_follow_paths(self):
        self.desk.store("notes.txt", b"original")
        for bad in ("Desktop/notes.txt", r"C:\Users\A\notes.txt", "../notes.txt",
                    r"..\notes.txt", "/tmp/notes.txt", "file:notes.txt"):
            with self.subTest(name=bad):
                with self.assertRaises(ValueError):
                    self.desk.store(bad, b"X", upload=True)
                with self.assertRaises(ValueError):
                    self.desk.read(bad)
                with self.assertRaises(ValueError):
                    self.desk.perform({"kind":"write_file", "name":bad, "content":"X"})
        self.assertEqual(len(self.desk.listing()), 1)
        self.assertEqual(self.desk.read("notes.txt"), b"original")

    def test_reserved_names_controls_and_unsupported_formats(self):
        for name in ("../draft.txt", r"Desktop\..\notes.txt", r"\\?\C:\notes.txt",
                     r"\\server\notes.txt", "a:b.txt", ".hidden.txt", "NUL.txt",
                     "COM1.txt", "A\u202e.txt", "A\n.txt", "a\x00b.txt", "a\ud800b.txt"):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    self.draft(name)
                with self.assertRaises(ValueError):
                    safe_name(name, OUT_TYPES)
        for name in ("file.exe", "folder/thing.cmd", "run.ps1", "link.lnk", "x.docm"):
            with self.assertRaisesRegex(ValueError, "Unsupported file type .*Relay can create"):
                self.draft(name)
        with self.assertRaisesRegex(ValueError, "extension.*Relay accepts"):
            self.desk.store("No type", b"body", upload=True)
        with self.assertRaisesRegex(ValueError, "Unsupported file type .xyz.*Relay accepts"):
            self.desk.store("sample.xyz", b"body", upload=True)

    def test_json_validated_before_review_and_save(self):
        data = '{\n  "café": [2, true, null]\n}\n'
        plan = self.draft("data.JSON", data)
        name = self.desk.perform(plan)[1]
        self.assertEqual(self.desk.read(name), data.encode())
        self.assertEqual(json.loads(self.desk.read(name)), json.loads(data))
        for body in ('{BROKEN', '[NaN]', '{"val": Infinity}', '"a\x01b"'):
            with self.subTest(body=body):
                with self.assertRaisesRegex(ValueError, "JSON"):
                    self.draft("data.json", body)
                with self.assertRaisesRegex(ValueError, "JSON"):
                    make_file("data.json", body)

    def test_csv_and_tsv_review_uses_safe_literal_cells(self):
        for ext, sep in ((".csv", ","), (".tsv", "\t")):
            dest = io.StringIO(newline="")
            cells = ["=2*3", "  @test", "+SUM(1,2)", "-2+3", "\t=2", "＝1+2", "\ufeff=1"]
            values = ["-30", "+4.8", "001", "a,b", "A\nB", "Hello", ""]
            writer = csv.writer(dest, delimiter=sep)
            writer.writerow(cells)
            writer.writerow(values)
            plan = self.draft("data" + ext, dest.getvalue())
            saved = self.desk.read(self.desk.perform(plan)[1]).decode()
            self.assertEqual(saved, plan["content"])
            rows = list(csv.reader(io.StringIO(saved, newline=""), delimiter=sep))
            self.assertEqual(rows, [["'" + c for c in cells], values])
        with self.assertRaisesRegex(ValueError, "separator"):
            self.draft("data.csv", "sep=;\n1;2;3")
        with self.assertRaisesRegex(ValueError, "formatting"):
            self.draft("data.csv", '"unclosed')

    def test_text_and_log_preserve_whitespace(self):
        body = "    leading indentation\nlast line\n"
        for ext in (".log", ".txt", ".md"):
            plan = self.draft("file" + ext, body)
            self.assertEqual(self.desk.read(self.desk.perform(plan)[1]), body.encode())


if __name__ == "__main__":
    unittest.main()
