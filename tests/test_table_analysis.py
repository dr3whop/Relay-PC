"""In-memory roundtrips of selected quantities, local charts and server receipts."""
from datetime import date
from hashlib import sha256
from io import BytesIO
import json
from unittest import TestCase
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

from openpyxl import Workbook, load_workbook

import table_analysis as tables


HEADER = ("Part", "Planned_g", "Used_g")
ROWS = [("Spool adapter", 160, 172), ("Parts tray", 240, 306), ("Cable guides", 200, 212)]
CSV = b"Part,Planned_g,Used_g\nSpool adapter,160,172\nParts tray,240,306\nCable guides,200,212\n"
SIMPLE = [dict(sheet="Report", range="A1:C4")]
TOTAL = [dict(sheet="Report", range="A1:C5", totals=True)]


def digest(data):
    return sha256(data).hexdigest()


def book():
    result = Workbook()
    sheet = result.active
    sheet.title = "Report"
    sheet.append(HEADER)
    for row in ROWS:
        sheet.append(row)
    return result


def packed(workbook):
    stream = BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def edit_part(raw, path, change):
    data = BytesIO()
    with ZipFile(BytesIO(raw)) as old, ZipFile(data, "w", ZIP_DEFLATED) as new:
        for name in old.namelist():
            item = old.read(name)
            new.writestr(name, change(item) if name == path else item)
    return data.getvalue()


def cached(raw, address, value):
    def change(data):
        root = ET.fromstring(data)
        cell = root.find(".//" + tables._X + "c[@r='" + address + "']")
        cell.find(tables._X + "v").text = str(value)
        return ET.tostring(root)
    return edit_part(raw, "xl/worksheets/sheet1.xml", change)


class TableTests(TestCase):
    def analyze(self, raw, selections=SIMPLE, name="source.xlsx", **options):
        return tables.analyze(name, raw, selections, expected_sha256=digest(raw), **options)

    def roundtrip(self, raw, selections=SIMPLE, name="source.xlsx", **options):
        before = digest(raw)
        report = self.analyze(raw, selections, name, **options)
        output, receipt = tables.export(name, raw, selections, expected_sha256=before, **options)
        received = json.loads(json.dumps(receipt))
        self.assertEqual(tables.verify(name, raw, output, received), report)
        self.assertEqual(received["outputSha256"], digest(output))
        self.assertEqual(received["sourceSha256"], before)
        self.assertEqual(before, digest(raw))
        self.assertNotEqual(output, raw)
        self.assertEqual(received["rowCount"], len(report["rows"]))
        return report, output, receipt

    def test_sample_csv_and_xlsx_export_real_editable_cells_and_matching_chart(self):
        for name, raw, selection in (("example.csv", CSV, [dict(sheet="CSV", range="A1:C4")]),
                                     ("example.xlsx", packed(book()), SIMPLE)):
            with self.subTest(name=name):
                report, output, receipt = self.roundtrip(raw, selection, name)
                self.assertEqual(report["totals"], dict(planned="600", used="690", difference="90"))
                self.assertEqual(report["unit"], "g")
                self.assertEqual(report["rows"][1]["plannedCell"], "B3")
                self.assertEqual(report["rows"][1]["usedCell"], "C3")
                saved = load_workbook(BytesIO(output))
                self.assertEqual(saved.sheetnames, ["Report", "Summary"])
                self.assertEqual([saved["Report"][f"D{i}"].value for i in range(2, 6)], [12, 66, 12, 90])
                chart, = saved["Summary"]._charts
                self.assertEqual(chart.series[0].val.numRef.f, "'Report'!$D$2:$D$4")
                self.assertEqual(chart.series[0].cat.strRef.f, "'Report'!$I$2:$I$4")
                self.assertEqual(receipt["chart"]["scope"], "rows")
                self.assertIn("Parts tray", saved["Report"]["I3"].value)
                self.assertEqual(saved["Summary"]["B5"].value, digest(raw))
                self.assertFalse(saved["Report"].protection.sheet)
                saved["Report"]["D3"] = 7
                self.assertEqual(load_workbook(BytesIO(packed(saved)))["Report"]["D3"].value, 7)
                self.assertRaises(ValueError, tables.verify, name, raw, packed(saved), receipt)

    def test_non_origin_offset_and_explicit_reordered_columns_across_sheets(self):
        source = book()
        other = source.create_sheet("Maker's lab")
        other["A1"] = "Excluded"
        for i, row in enumerate((("Actual (grams)", "Batch", "Notes", "Target [g]"),
                                 (10.125, "A", "Ignore", 12.5), (20, "B", "Ignore", 15)), 7):
            for j, value in enumerate(row, 4):
                other.cell(i, j, value)
        raw = packed(source)
        catalog = tables.catalog("log.xlsx", raw)
        self.assertEqual([s["range"] for s in catalog["sheets"]], ["A1:C4", "A1:G9"])
        self.assertEqual(catalog["sha256"], digest(raw))
        ranges = SIMPLE + [dict(sheet="Maker's lab", range="D7:G9", label="E", planned="G", used="D")]
        report, output, _ = self.roundtrip(raw, ranges)
        self.assertEqual(report["totals"], dict(planned="627.5", used="720.125", difference="92.625"))
        self.assertEqual(report["ranges"][1]["totals"]["difference"], "2.625")
        self.assertEqual(report["rows"][3]["difference"], "-2.375")
        self.assertEqual(report["rows"][3]["plannedCell"], "G8")
        self.assertEqual(report["rows"][3]["usedCell"], "D8")
        self.assertEqual(load_workbook(BytesIO(output))["Summary"]["A3"].value, "'Maker''s lab'!D7:G9")

    def test_literal_final_totals_must_match_and_cannot_be_counted_as_data(self):
        source = book()
        source.active.append(("Total", 600, 690))
        raw = packed(source)
        report, _, _ = self.roundtrip(raw, TOTAL)
        self.assertEqual(report["ranges"][0]["checks"]["used"], {"method": "literal", "cell": "C5"})
        self.assertEqual(len(report["rows"]), 3)
        with self.assertRaisesRegex(ValueError, "A5"):
            self.analyze(raw, [dict(sheet="Report", range="A1:C5")])
        source.active["C5"] = 691
        with self.assertRaisesRegex(ValueError, "C5"):
            self.analyze(packed(source), TOTAL)
        source.active["A5"] = "More items"
        with self.assertRaisesRegex(ValueError, "A5"):
            self.analyze(packed(source), TOTAL)

    def test_workbook_cell_audit_distinguishes_cache_formula_and_blank(self):
        source = book()
        source.active.append(("Total", "=SUM(B2:B4)", "=SUM(C2:C4)"))
        raw = cached(packed(source), "C5", 700)
        selected = {"cells": ["B5", "C5", "D5"], "worksheet": "log.xlsx"}
        response = tables.audit_workbook_cells("log.xlsx", raw, selected, "Inspect B5, C5 and D5.",
                                               expected_sha256=digest(raw))
        self.assertIn("Report!B5** · Stored formula: `=SUM(B2:B4)`. Uncached.", response)
        self.assertIn("Report!C5** · Stored formula: `=SUM(C2:C4)`. Cached value: 700.", response)
        self.assertIn("Report!D5** · Empty cell.", response)
        self.assertNotIn("690", response)
        with self.assertRaisesRegex(ValueError, "from the request"):
            tables.audit_workbook_cells("log.xlsx", raw, selected, "Look at B5 and C5.",
                                        expected_sha256=digest(raw))

    def test_exact_sum_is_recomputed_for_missing_and_matching_caches(self):
        source = book()
        source.active.append(("Total", "=sum( $B$2 : $B$4 )", "=SUM(C2:C4)"))
        raw = packed(source)
        self.assertEqual(tables.catalog("log.xlsx", raw)["sheets"][0]["uncached"], 2)
        raw = cached(raw, "C5", 690)
        report, output, _ = self.roundtrip(raw, TOTAL)
        checks = report["ranges"][0]["checks"]
        self.assertEqual(checks["planned"], dict(cell="B5", method="SUM", cache="missing"))
        self.assertEqual(checks["used"], dict(cell="C5", method="SUM", cache="matches"))
        self.assertEqual(report["totals"]["difference"], "90")
        self.assertTrue(all(c.data_type != "f" for sheet in load_workbook(BytesIO(output))
                            for row in sheet for c in row))
        with self.assertRaisesRegex(ValueError, "C5.*conflicts"):
            self.analyze(cached(raw, "C5", 900), TOTAL)

    def test_wrong_sum_ranges_and_arbitrary_formulas_never_run_even_with_plausible_cache(self):
        for formula in ("=SUM(B1:B4)", "=SUM(B2:B3)", "=SUM(C2:C4)", "=SUM(B2:B4)+0",
                        "=SUM(Report!B2:B4)", "=B2+B3+B4", "=TODAY()", "=SUM(B2:B4,B2)"):
            source = book()
            source.active.append(("Total", formula, 690))
            with self.subTest(formula=formula), self.assertRaisesRegex(ValueError, r"B5.*SUM\(B2:B4\)"):
                self.analyze(cached(packed(source), "B5", 600), TOTAL)
        source = book()
        source.active["C2"] = "=B2+12"
        with self.assertRaisesRegex(ValueError, "C2.*formula"):
            self.analyze(cached(packed(source), "C2", 172))

    def test_unrelated_formulas_are_out_of_scope_only_outside_the_selected_rectangle(self):
        source = book()
        source.active["D1"] = "Notes"
        source.active["D3"] = "=C3-B3"
        raw = packed(source)
        self.assertEqual(self.analyze(raw)["totals"]["difference"], "90")
        with self.assertRaisesRegex(ValueError, "D3.*formula"):
            self.analyze(raw, [dict(sheet="Report", range="A1:D4", label="A", planned="B", used="C")])

    def test_nonoverlapping_tables_in_one_sheet_reconcile_independently(self):
        source = book()
        source.active.append(HEADER)
        source.active.append(("Spare", 10, 5))
        source.active.append(("Total", 10, "=SUM(C6:C6)"))
        ranges = SIMPLE + [dict(sheet="Report", range="A5:C7", totals=True)]
        report, _, receipt = self.roundtrip(packed(source), ranges)
        self.assertEqual([r["totals"]["difference"] for r in report["ranges"]], ["90", "-5"])
        self.assertEqual(receipt["totals"]["difference"], "85")

    def test_precision_negative_differences_and_single_point_chart(self):
        data = b"Label\tBudget_USD\tSpent_USD\nLine\t99999999.999\t0.001"
        report, output, _ = self.roundtrip(data, [dict(sheet="TSV", range="A1:C2")], "test.tsv")
        self.assertEqual(report["totals"]["difference"], "-99999999.998")
        self.assertEqual(report["chart"]["values"], "'Report'!$D$2")
        self.assertEqual(load_workbook(BytesIO(output))["Report"]["D3"].value, -99999999.998)

    def test_large_tables_chart_every_selected_range_total_without_clipping_rows(self):
        source = book()
        extra = source.create_sheet("Second")
        extra.append(HEADER)
        for i in range(25):
            extra.append((str(i), 20, 19))
        selections = SIMPLE + [dict(sheet="Second", range="A1:C26")]
        report, output, receipt = self.roundtrip(packed(source), selections)
        self.assertEqual(receipt["rowCount"], 28)
        self.assertEqual(report["totals"]["difference"], "65")
        self.assertEqual(receipt["chart"]["scope"], "ranges")
        sheet = load_workbook(BytesIO(output))["Summary"]
        self.assertEqual(sheet._charts[0].series[0].val.numRef.f, "'Summary'!$D$2:$D$3")
        self.assertEqual([sheet[f"D{i}"].value for i in range(2, 5)], [90, -25, 65])

    def test_missing_units_require_explicit_choice_and_no_conversions_are_guessed(self):
        unlabelled = b"Item,Planned,Actual\nA,3,4"
        selected = [dict(sheet="CSV", range="A1:C2")]
        self.assertRaises(ValueError, self.analyze, unlabelled, selected, "x.csv")
        report, _, _ = self.roundtrip(unlabelled, selected, "x.csv", unit="kg")
        self.assertEqual(report["unit"], "kg")
        self.assertRaises(ValueError, self.analyze, packed(book()), unit="kg")
        for headers in ((b"Item,Planned_g,Actual_kg"), (b"Item,Planned,Actual_g"),
                        (b"Item,Target_xyz,Used_xyz"), (b"Item,Used_g,Used_g"), (b"Item,Actual_g,Target_g")):
            self.assertRaises(ValueError, self.analyze, headers + b"\nA,1,2", selected, "x.csv")
        source = book()
        extra = source.create_sheet("Extra")
        extra.append(("Product", "Planned_kg", "Used_kg"))
        extra.append(("Piece", 1, 2))
        with self.assertRaisesRegex(ValueError, "different units"):
            self.analyze(packed(source), SIMPLE + [dict(sheet="Extra", range="A1:C2")])

    def test_invalid_values_blanks_dates_percent_and_duplicate_roles_are_located(self):
        for field in (None, "306", " ", False, -1, 100000000, 1.0001, date(2026, 1, 1), "#N/A"):
            source = book()
            source.active["C3"] = field
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "C3"):
                self.analyze(packed(source))
        source = book()
        source.active["C2"].number_format = "0%"
        with self.assertRaisesRegex(ValueError, "C2"):
            self.analyze(packed(source))
        source = book()
        source.active["D1"] = "Actual_g"
        with self.assertRaisesRegex(ValueError, "D1"):
            self.analyze(packed(source), [dict(sheet="Report", range="A1:D4", label="A", planned="B", used="C")])

    def test_hidden_merged_and_misdeclared_dimensions(self):
        for change in (lambda s: setattr(s.row_dimensions[3], "hidden", True),
                       lambda s: setattr(s.column_dimensions["B"], "hidden", True),
                       lambda s: s.merge_cells("A2:A3")):
            source = book()
            change(source.active)
            with self.assertRaisesRegex(ValueError, "merged or hidden"):
                self.analyze(packed(source))
        source = book()
        source.create_sheet("Hidden").sheet_state = "hidden"
        raw = edit_part(packed(source), "xl/worksheets/sheet1.xml",
                        lambda data: data.replace(b'dimension ref="A1:C4"', b'dimension ref="A1:C2"'))
        self.assertEqual([s["name"] for s in tables.catalog("raw.xlsx", raw)["sheets"]], ["Report"])
        self.assertEqual(self.analyze(raw)["totals"]["difference"], "90")
        self.assertRaises(ValueError, self.analyze, raw, [dict(sheet="Hidden", range="A1:C3")])

    def test_bad_specs_overlaps_limits_and_invalid_sources_are_rejected(self):
        raw = packed(book())
        for selections in ([], SIMPLE * 2, SIMPLE * 9, [dict(sheet="Report", range="A1:C2002")],
                           [dict(sheet="Report", range="A1:D4")], [dict(sheet="Report", range="A1:C4", totals=1)],
                           [dict(sheet="Report", range="A1:C4", label="A", planned="B", used="B")],
                           [dict(sheet="Report", range="A1:C4", command="run")],
                           [dict(sheet="Report", range="B2:XFE3")], [dict(sheet="Report", range="A2:C1")],
                           [dict(sheet="Report", range="Sheet!A1:C4")], [dict(sheet="Report", range="A:A")]):
            with self.subTest(selection=selections):
                self.assertRaises(ValueError, self.analyze, raw, selections)
        for name, content in (("../log.csv", CSV), ("bad.csv", b'"unterminated'), ("bad.xlsx", b"bad"),
                              ("huge.csv", b"0" * (tables.SIZES + 1)), ("empty.csv", b""), ("a.xlsm", raw)):
            self.assertRaises(ValueError, tables.catalog, name, content)

    def test_formula_like_csv_labels_and_errors_are_strings_in_saved_file(self):
        raw = b"Part,Planned_g,Used_g\n=1+1,1,3\n#N/A,2,3"
        _, output, _ = self.roundtrip(raw, [dict(sheet="CSV", range="A1:C3")], "read.csv")
        saved = load_workbook(BytesIO(output)).active
        for address, label in (("A2", "=1+1"), ("A3", "#N/A")):
            self.assertEqual((saved[address].value, saved[address].data_type), (label, "s"))
        self.assertRaises(ValueError, self.analyze, b"Part,Planned_g,Used_g\nA,1,=1+1",
                          [dict(sheet="CSV", range="A1:C2")], "x.csv")

    def test_stale_sources_receipts_cell_edits_and_chart_substitutions_fail_verification(self):
        raw = packed(book())
        _, output, receipt = self.roundtrip(raw)
        self.assertRaises(ValueError, tables.export, "source.xlsx", raw, SIMPLE, expected_sha256="0" * 64)
        self.assertRaises(ValueError, tables.verify, "source.xlsx", raw + b"changed", output, receipt)
        for patch in (dict(rowCount=2), dict(version=True), dict(unit="kg"), dict(chart={}),
                      dict(reportSha256="wrong"), dict(totals={"difference": "90"})):
            self.assertRaises(ValueError, tables.verify, "source.xlsx", raw, output, dict(receipt, **patch))
        changed = edit_part(output, "xl/charts/chart1.xml",
                            lambda x: x.replace(b"$D$2:$D$4", b"$C$2:$C$4"))
        self.assertNotEqual(changed, output)
        report = self.analyze(raw)
        self.assertRaises(ValueError, tables._reopen, changed, report)
        self.assertRaises(ValueError, tables.verify, "source.xlsx", raw, changed, dict(receipt, outputSha256=digest(changed)))
        edited = load_workbook(BytesIO(output))
        edited["Report"]["D3"] = 7
        self.assertRaises(ValueError, tables._reopen, packed(edited), report)
