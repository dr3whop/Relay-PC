"""Synthetic inputs and the two public sample fixtures. No Windows launch or writes."""
from dataclasses import replace
import datetime
from decimal import Decimal, localcontext
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from unittest import TestCase
from zipfile import ZipFile

from openpyxl import load_workbook

from workbook import (MAX_ROWS, OUTPUT_HEADERS, compute_differences, inspect_log,
                      percentage_answer, verify_copy, write_copy)


SAMPLES = Path(__file__).resolve().parents[1] / "docs" / "samples"
CSV = (SAMPLES / "print-log.csv").read_bytes()
XLSX = (SAMPLES / "print-log.xlsx").read_bytes()
HEADER = b"Part,Planned_g,Used_g\n"


def modified(raw, change):
    book = load_workbook(BytesIO(raw))
    change(book.active)
    data = BytesIO()
    book.save(data)
    book.close()
    return data.getvalue()


def changed_xml(raw, before, after):
    data = BytesIO()
    with ZipFile(BytesIO(raw)) as source, ZipFile(data, "w") as target:
        for name in source.namelist():
            content = source.read(name)
            if name == "xl/worksheets/sheet1.xml":
                if before not in content:
                    raise AssertionError("Worksheet test fixture changed")
                content = content.replace(before, after, 1)
            target.writestr(name, content)
    return data.getvalue()


class WorkbookTests(TestCase):
    def setUp(self):
        self.rows = inspect_log(XLSX, expected_sha256=sha256(XLSX).hexdigest())
        self.report = compute_differences(self.rows)

    def test_share_and_own_plan_use_different_denominators(self):
        share = percentage_answer("What percentage of the total extra material did the tray use?", XLSX, ".xlsx")
        plan = percentage_answer("How far over its own plan was the tray, as a percentage?", CSV, ".csv")
        self.assertIn("C3 minus B3", share)
        self.assertIn("66 g ÷ 90 g × 100 = 73.3%", share)
        self.assertIn("66 g ÷ 240 g × 100 = 27.5%", plan)

    def test_recalculates_other_rows_and_avoids_dividing_by_zero(self):
        question = "What share of the overrun came from the rack?"
        own = "By what percentage did rack exceed its own plan?"
        def ask(rows, prompt=question):
            return percentage_answer(prompt, HEADER + rows, ".csv")
        self.assertIn("40.0%", ask(b"Rack,25,27\nKnob,60,63\n"))
        self.assertIn("8.0%", ask(b"Rack,25,27\nKnob,60,63\n", own))
        self.assertIn("12.5% under", ask(b"Rack,8,7\n", own))
        self.assertIn("undefined", ask(b"Rack,2,2\n"))
        self.assertIn("undefined", ask(b"Rack,0,5\n", own))
        self.assertIn("unique", ask(b"A rack,2,3\nB rack,4,5\n"))
        self.assertIn("Should I", ask(b"Rack,5,4\nKnob,1,3\n"))

    def test_unsupported_questions_and_other_files_use_normal_path(self):
        prompt = "What share of the extra grams came from the tray?"
        self.assertIsNone(percentage_answer(prompt+" Then save it.", CSV, ".csv"))
        self.assertIsNone(percentage_answer(prompt, b"Item,Count\nTray,5\n", ".csv"))
        self.assertIsNone(percentage_answer("How much was the tray over?", XLSX, ".xlsx"))

    def test_sample_csv_and_xlsx_produce_same_verified_copy(self):
        self.assertEqual(self.rows, inspect_log(CSV, ".csv"))
        self.assertEqual(self.rows, inspect_log(b"\xef\xbb\xbf" + CSV, ".CSV"))
        self.assertEqual((self.rows[1].row, self.rows[1].part), (3, "Parts tray"))
        self.assertEqual((self.report.planned, self.report.used, self.report.total), (600, 690, 90))
        self.assertEqual(self.report.differences, (12, 66, 12))
        output = write_copy(self.report)
        self.assertTrue(verify_copy(output, self.report))
        self.assertEqual(output, write_copy(compute_differences(inspect_log(CSV, ".csv"))))
        book = load_workbook(BytesIO(output))
        self.assertEqual(book.sheetnames, ["Report"])
        self.assertEqual(list(book.active.values), [
            OUTPUT_HEADERS, ("Spool adapter", 160, 172, 12), ("Parts tray", 240, 306, 66),
            ("Cable guides", 200, 212, 12), ("Total", 600, 690, 90)])
        self.assertTrue(all(c.data_type == "n" for c in book.active["D"][1:]))
        book.close()
        self.assertEqual((SAMPLES / "print-log.xlsx").read_bytes(), XLSX)
        self.assertEqual((SAMPLES / "print-log.csv").read_bytes(), CSV)

    def test_decimal_savings_zero_and_rounded_context(self):
        raw = HEADER + b'Part one,0.001,0.000\n"Two, large",5.005,5.005\nThree,6.001,99999999.999'
        with localcontext() as ctx:
            ctx.prec = 4
            report = compute_differences(inspect_log(raw, ".csv"))
            self.assertEqual(report.differences, (Decimal("-0.001"), 0, Decimal("99999993.998")))
            self.assertEqual(report.total, Decimal("99999993.997"))
            self.assertTrue(verify_copy(write_copy(report), report))

    def test_part_name_is_always_literal_and_no_csv_formula_is_evaluated(self):
        rows = inspect_log(HEADER + b"=1+1,10,11\n#N/A,10,11", ".csv")
        report = compute_differences(rows)
        output = write_copy(report)
        self.assertTrue(verify_copy(output, report))
        book = load_workbook(BytesIO(output))
        self.assertEqual(book.active["A2"].value, "=1+1")
        self.assertEqual(book.active["A2"].data_type, "s")
        self.assertEqual(book.active["A3"].data_type, "s")
        book.close()

    def test_reject_stale_source_and_report(self):
        with self.assertRaisesRegex(ValueError, "source changed"):
            inspect_log(XLSX, expected_sha256=sha256(CSV).hexdigest())
        with self.assertRaisesRegex(ValueError, "before export"):
            write_copy(replace(self.report, total=Decimal(89)))
        with self.assertRaises(ValueError):
            verify_copy(write_copy(self.report), replace(self.report, total=Decimal(89)))

    def test_reject_bad_headers_blanks_bounds_and_invalid_csv(self):
        invalid = [b"", HEADER, b"Name,Planned_g,Used_g\nA,1,3",
                   HEADER + b"A,1,2,3", HEADER + b"A,1", HEADER + b"\nA,1,2",
                   HEADER + b" ,1,2", HEADER + b'A,1,"2', HEADER + b"\xff,1,2",
                   HEADER + b"X" * 121 + b",1,2", HEADER + b'A,1,2\n' * (MAX_ROWS + 1)]
        for value in [b"", b"-1", b"NaN", b"+Inf", b"1e3", b"0.0001", b"100000000", b"=1+1"]:
            invalid.append(HEADER + b"A,1," + value)
        for i, raw in enumerate(invalid):
            with self.subTest(case=i), self.assertRaises(ValueError):
                inspect_log(raw, ".csv")
        with self.assertRaises(ValueError):
            inspect_log(CSV, ".txt")

    def test_reject_wrong_cell_types_and_shapes(self):
        changes = [
            lambda s: setattr(s, "title", "Log"),
            lambda s: s.parent.create_sheet(),
            lambda s: s.__setitem__("D1", "Another column"),
            lambda s: s.__setitem__("B1", "Planned"),
            lambda s: s.__setitem__("C2", None),
            lambda s: s.__setitem__("A2", "=1+1"),
            lambda s: s.__setitem__("B2", "160"),
            lambda s: s.__setitem__("B2", True),
            lambda s: s.__setitem__("C2", datetime.date(2025, 5, 1)),
            lambda s: s.__setitem__("C2", "=B2+12"),
            lambda s: s.__setitem__("C2", -5),
            lambda s: s.__setitem__("C2", 1.0001),
            lambda s: s.__setitem__("A10", "gap"),
        ]
        for i, change in enumerate(changes):
            with self.subTest(case=i), self.assertRaises(ValueError):
                inspect_log(modified(XLSX, change))
        with self.assertRaises(ValueError):
            inspect_log(b"not a workbook")

    def test_hidden_formulas_and_false_sheet_dimensions_do_not_clip_rows(self):
        cached = changed_xml(XLSX, b"<v>172</v>", b"<f>B2+12</f><v>172</v>")
        short = changed_xml(XLSX, b'dimension ref="A1:C4"', b'dimension ref="A1:C3"')
        for raw in (cached, short):
            with self.assertRaises(ValueError):
                inspect_log(raw)

    def test_reopen_rejects_wrong_data_totals_formulas_extra_or_missing_rows(self):
        output = write_copy(self.report)
        for cell, value in (("A1", "Item"), ("A3", "Tray"), ("B2", 99), ("C2", 99),
                            ("D2", 13), ("D2", "12"), ("D3", "=C3-B3"),
                            ("B5", 601), ("C5", 691), ("D5", 91), ("D6", 90)):
            with self.subTest(cell=cell, value=value), self.assertRaises(ValueError):
                verify_copy(modified(output, lambda s: s.__setitem__(cell, value)), self.report)
        with self.assertRaises(ValueError):
            verify_copy(modified(output, lambda s: s.delete_rows(3)), self.report)
