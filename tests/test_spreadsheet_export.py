"""Reopen in-memory XLSX exports and check both the visible sheet and the package."""
from datetime import date
from io import BytesIO
import json
from unittest import TestCase
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, LineChart

import desk
from edits import replace_text
from spreadsheet_export import check_workbook_draft
from workbook import inspect_log


class SpreadsheetExportTests(TestCase):
    def export(self, body, *, insights=False):
        if insights:
            body = "# relay-insights\n" + body
        raw = desk.make_file("report.xlsx", body)
        desk.verify_zip(raw)
        book = load_workbook(BytesIO(raw), data_only=False)
        self.assertEqual(book.sheetnames, ["Report", "Summary"] if insights else ["Report"])
        self.assertEqual(book.active.freeze_panes, "A2")
        return raw, book.active

    def test_model_workbook_title_is_metadata_and_draft_rows_must_align(self):
        content = "# relay-title: Marigold Count\nItem,Count\nPeel tray,4\nSeed cup,7"
        rows, chart, title = check_workbook_draft(content)
        self.assertEqual((title, chart, rows[0]), ("Marigold Count", "", ["Item", "Count"]))
        _, sheet = self.export(content)
        self.assertEqual(list(sheet.values), [("Item", "Count"), ("Peel tray", 4), ("Seed cup", 7)])
        with self.assertRaisesRegex(ValueError, "same number of comma-separated cells"):
            check_workbook_draft("Here is the spreadsheet.\nItem,Count\nPeel tray,4")

    def test_checked_print_workbook_has_four_formulas_and_independent_cached_totals(self):
        from spreadsheet_export import VERIFIED_PRINT_LOG

        for source, totals in (
            ("Spool adapter,160,172\nCable guides,200,212", (360,384,24,24/360)),
            ("=not a formula,4,8\nKiln cover,16,18", (20,26,6,6/20)),
            ("Zero,0,2\nAlso zero,0,4", (0,6,6,None)),
        ):
            with self.subTest(source=source):
                raw,sheet=self.export(VERIFIED_PRINT_LOG+"Part,Planned_g,Used_g\n"+source)
                self.assertEqual([sheet.cell(4,j).data_type for j in range(2,6)],["f"]*4)
                self.assertEqual([sheet.cell(4,j).value for j in range(2,5)],
                                 ["=SUM(B2:B3)","=SUM(C2:C3)","=C4-B4"])
                self.assertEqual(sheet["E4"].value,'=IF(B4=0,"",D4/B4)')
                self.assertEqual(sheet["E4"].number_format,"0.00%")
                self.assertEqual(sheet["A2"].data_type,"s")
                self.assertEqual(sheet.auto_filter.ref,"A1:E3")
                cached=load_workbook(BytesIO(raw),data_only=True)
                self.assertEqual(tuple(cached.active.cell(4,j).value for j in range(2,5)),totals[:3])
                if totals[3] is None:
                    self.assertIsNone(cached.active["E4"].value)
                else:
                    self.assertAlmostEqual(cached.active["E4"].value,totals[3])
                cached.close()
        with self.assertRaises(ValueError):
            desk.make_file("bad.xlsx",VERIFIED_PRINT_LOG+"Part,Planned_g,Used_g\nA,2,=SUM(C4)")

    def test_dated_print_report_keeps_full_table_and_charts_only_used_grams(self):
        from spreadsheet_export import VERIFIED_DATED_LOG

        body = (VERIFIED_DATED_LOG + "Date,Part,Planned_g,Used_g\n"
                "2026-01-01,Fixture A,120,126\n2026-01-02,Fixture B,80,72\n"
                "2026-01-03,Fixture C,200,220\n2026-01-04,Fixture D,100,102")
        raw, sheet = self.export(body)
        self.assertEqual([cell.value.date() for cell in sheet["F"][1:5]],
                         [date(2026, 1, day) for day in range(1, 5)])
        self.assertEqual(sheet.auto_filter.ref, "A1:F5")
        self.assertEqual([sheet[f"D{i}"].value for i in range(2, 6)],
                         ["=C2-B2", "=C3-B3", "=C4-B4", "=C5-B5"])
        cached = load_workbook(BytesIO(raw), data_only=True, read_only=True)
        try:
            self.assertEqual([cached.active[f"D{i}"].value for i in range(2, 6)], [6, -8, 20, 2])
            self.assertEqual([cached.active[f"{column}6"].value for column in "BCDE"], [500, 520, 20, .04])
        finally:
            cached.close()
        chart, = sheet._charts
        self.assertIsInstance(chart, LineChart)
        series, = chart.series
        self.assertEqual(series.cat.numRef.f, "'Report'!$F$2:$F$5")
        self.assertEqual(series.val.numRef.f, "'Report'!$C$2:$C$5")
        self.assertEqual([cell.value for cell in sheet["C"][1:5]], [126, 72, 220, 102])
        with self.assertRaises(ValueError):
            self.export(body.replace("2026-01-01", "not-a-date"))

    def test_formula_preview_distinguishes_uncached_sum_from_empty_cells(self):
        book=Workbook()
        sheet=book.active
        sheet.append(("Part","Planned","Used","Excess","Percent"))
        sheet.append(("Spool",160,172))
        sheet.append(("Cable",200,212))
        sheet["A4"]="Total"
        sheet["C4"]="=SUM(C2:C3)"
        with BytesIO() as stream:
            book.save(stream)
            result=desk.sheet_preview(stream.getvalue(),10000)
        total=json.loads(result["preview"].splitlines()[3])
        self.assertEqual(total,{"A4":"Total","C4":{"formula":"=SUM(C2:C3)","cached_value":None,"status":"uncached"}})

    def test_requested_sum_is_a_native_same_sheet_formula_outside_the_table(self):
        content = ("# relay-title: Marigold Count\n# relay-sum: Count\n"
                   "Item,Count\nPeel tray,4\nSeed cup,7")
        rows, _, _ = check_workbook_draft(content)
        _, sheet = self.export(content)
        self.assertEqual(len(rows), 3)
        self.assertEqual(list(sheet.values), [("Item", "Count"), ("Peel tray", 4),
                                              ("Seed cup", 7), ("Total", "=SUM(B2:B3)")])
        self.assertEqual(sheet["B4"].data_type, "f")
        self.assertEqual(sheet.tables["ReportData"].ref, "A1:B3")

    def test_sum_requires_an_unambiguous_heading_and_native_numbers(self):
        for columns in ("Item,Count\nPeel tray,=SUM(D2:D9)", "Item,Count,Count\nPeel tray,4,5",
                        "Item,Count\nPeel tray,", "Item,Count\nPeel tray,04", "Item,Count"):
            with self.subTest(columns=columns), self.assertRaisesRegex(ValueError, "SUM"):
                check_workbook_draft("# relay-sum: Count\n" + columns)
        with self.assertRaisesRegex(ValueError, "SUM"):
            check_workbook_draft("# relay-sum: '[external.xlsx]Sheet1'!A1\nItem,Count\nPeel tray,4")

    def test_summary_profiles_ragged_csv_and_preserves_literal_labels(self):
        raw, _ = self.export("=Category,Sales,Cost,Product ID\nA,10,90,0001\nA,20,80,0002\n"
                             "B,,70,0003\nA,40,60,0004\nB,50,50,0005\nA,1000,40", insights=True)
        with BytesIO(raw) as stream:
            summary = load_workbook(stream)["Summary"]
        self.assertEqual(summary["A4"].value, "=Category")
        self.assertEqual(summary["A4"].data_type, "s")
        self.assertEqual(summary["E4"].value, "A (4)\nB (2)")
        self.assertEqual(summary["B2"].value, 6)
        self.assertEqual(summary["F2"].value, 2)
        self.assertEqual(summary["C5"].value, "1 of 6 blank")
        self.assertEqual(summary["F5"].value, "Rising")
        self.assertIn("Row 7: 1000", summary["G5"].value)
        self.assertEqual(summary["F6"].value, "Falling")
        self.assertEqual(summary["B7"].value, "Text")

    def test_table_freezes_filters_formats_and_wraps_without_shifting_rows(self):
        long = "Review the next step. " * 7
        raw, sheet = self.export('```csv\nItem,Cost,Notes\n"Tray, small",1420.50,"One\nTwo"\n'
                                 'Mat,-12.05,' + long + '\n```')
        table = sheet.tables["ReportData"]
        self.assertEqual(table.autoFilter.ref, "A1:C3")
        self.assertTrue(table.tableStyleInfo.showRowStripes)
        self.assertIsNone(sheet.auto_filter.ref)
        self.assertTrue(sheet["A1"].font.bold)
        self.assertEqual(sheet["A2"].value, "Tray, small")
        self.assertEqual(sheet["B2"].number_format, "#,##0.00")
        self.assertEqual(sheet["B3"].alignment.horizontal, "right")
        self.assertTrue(sheet["C3"].alignment.wrap_text)
        self.assertGreater(sheet.row_dimensions[3].height, sheet.row_dimensions[2].height)
        self.assertLessEqual(sheet.column_dimensions["C"].width, 56)
        self.assertEqual(desk.table_summary(raw, ".xlsx")["columns"][1]["sum"], "1408.45")
        self.assertFalse(sheet._charts)

    def test_column_width_uses_displayed_numbers_wide_text_and_longest_line(self):
        long = "x" * 80
        raw, sheet = self.export('ID,Amount,Description,Comments\n'
                                 'A,1234567890.12,"' + '界' * 12 + '\nShort",'
                                 + long + '\nB,1,Short,Brief')
        widths = [sheet.column_dimensions[key].width for key in "ABCD"]
        self.assertEqual(widths, [14, 19, 27, 56])
        self.assertEqual(sheet["B2"].number_format, "#,##0.00")
        self.assertEqual(sheet["D2"].value, long)
        self.assertGreater(sheet.row_dimensions[2].height, sheet.row_dimensions[3].height)
        self.assertFalse(sheet.sheet_view.showGridLines)
        self.assertEqual(desk.table_summary(raw, ".xlsx")["columns"][1]["sum"], "1234567891.12")

    def test_preserve_identifiers_precision_percent_and_dates_on_read_back(self):
        data = ("Order ID,SKU,ID,Zip,Code,Date,Year,Rate,Measure,Quantity\n"
                "123,654,777,00301,0009,2024-02-29,2024,12.50%,1234567890123456,0.0230\n"
                "456,998,010,45210,A9,2023-02-29,2023,-1%,0.12345678901234567,0\n"
                "1234,99,012,19000,B0,1800-01-01,1800,2%,not available,-5")
        raw, sheet = self.export(data)
        self.assertTrue(all(cell.data_type == "s" for cell in sheet[2][:5]))
        self.assertEqual(sheet["F2"].value, date(2024, 2, 29))
        self.assertEqual(sheet["F2"].number_format, "yyyy-mm-dd")
        self.assertEqual(sheet["F3"].value, "2023-02-29")
        self.assertEqual(sheet["F4"].value, "1800-01-01")
        self.assertEqual(sheet["G2"].number_format, "0")
        self.assertEqual(sheet["H2"].value, "12.50%")
        self.assertEqual(sheet["I2"].value, "1234567890123456")
        self.assertEqual(sheet["I3"].value, "0.12345678901234567")
        self.assertEqual(sheet["J2"].number_format, "#,##0.0000")
        expected = data.splitlines()[1].replace("0.0230", "0.023").split(",")
        self.assertEqual(list(desk.rows_of(raw, ".xlsx"))[1], expected)

    def test_untrusted_formulas_errors_and_urls_stay_literal(self):
        values = ["=1+2", "=SUM(B2:B8)", "-2+3", "+4+5", "@function", "#REF!",
                  "https://example.org/path", "file:///C:/example", "=cmd|' /C echo'!A0"]
        raw, sheet = self.export("Entry,Count\n" + "\n".join(f"{item},1" for item in values))
        self.assertEqual([c.value for c in sheet["A"][1:]], values)
        self.assertTrue(all(c.data_type == "s" and c.hyperlink is None for c in sheet["A"]))
        with ZipFile(BytesIO(raw)) as package:
            self.assertNotIn(b"<f>", package.read("xl/worksheets/sheet1.xml"))
            for name in package.namelist():
                if name.endswith(".rels"):
                    self.assertNotIn(b'TargetMode="External"', package.read(name))

    def test_filtered_range_retains_unsuitable_headers_and_ragged_rows(self):
        for body in ("A,a\n1,2", ",B\n3,4", "A,B\n5", "A,B", "=formula,B\n6,7", "A\n1,2"):
            with self.subTest(body=body):
                raw, sheet = self.export(body)
                self.assertFalse(sheet.tables)
                self.assertEqual(sheet.auto_filter.ref, sheet.dimensions)
                header = body.splitlines()[0].split(",")
                self.assertEqual(next(desk.rows_of(raw, ".xlsx")), header + [""] * (sheet.max_column - len(header)))

    def test_print_log_remains_compatible_with_verified_operations(self):
        raw, _ = self.export("Part,Planned_g,Used_g\n123,12.25,13\nTray,30,34.567")
        log = inspect_log(raw)
        self.assertEqual([r.part for r in log], ["123", "Tray"])
        self.assertEqual(str(log[1].used), "34.567")

    def test_chart_is_opt_in_editable_and_bound_only_to_the_actual_rows(self):
        for kind in ("bar", "column", "line"):
            with self.subTest(kind=kind):
                raw, sheet = self.export(f"# relay-chart: {kind}\nPart,Quantity\nPlate,7\nLid,10")
                chart, = sheet._charts
                self.assertIsInstance(chart, LineChart if kind == "line" else BarChart)
                self.assertIs(chart.x_axis.delete, False)
                self.assertIs(chart.y_axis.delete, False)
                self.assertIs(chart.title.overlay, False)
                if kind != "line":
                    self.assertEqual(chart.type, "col" if kind == "column" else "bar")
                series, = chart.series
                self.assertEqual(series.cat.strRef.f, "'Report'!$A$2:$A$3")
                self.assertEqual(series.val.numRef.f, "'Report'!$B$2:$B$3")
                self.assertIsNone(series.val.numRef.numCache)
                self.assertIsNone(series.cat.strRef.strCache)
                edited = replace_text(raw, ".xlsx", "10", "-30")
                reopened = load_workbook(BytesIO(edited)).active
                self.assertEqual(reopened["B3"].value, -30)
                self.assertEqual(reopened._charts[0].series[0].val.numRef.f, series.val.numRef.f)
                self.assertIsNone(reopened._charts[0].y_axis.scaling.min)

    def test_reject_charts_with_missing_or_unsuitable_data(self):
        for body in ("A,B\nX,1", "A,B\nX,1\nY,=2", "A,B\nX,1\nY,", "A,B\nX,1\nx,2",
                     "A,A\nX,1\nY,2", "A,B,C\nX,1,2\nY,2,3", "A,B\nX,1\nY,12%",
                     "A,B\nX,1\nY,10000000000000000", "A,B\n" + "\n".join(f"{i},1" for i in range(31))):
            with self.subTest(body=body), self.assertRaisesRegex(ValueError, "chart"):
                desk.make_file("chart.xlsx", "# relay-chart: bar\n" + body)
        with self.assertRaisesRegex(ValueError, "chart"):
            desk.make_file("chart.xlsx", "# relay-chart: =1+1\nA,B\nX,1\nY,2")

    def test_guard_limits_and_reject_truncation(self):
        for body in (("X\n" * 1001), ("X," * 50), ('X\n"unterminated'), ("X\n" + "a" * 32768),
                     ('X\n"' + ("a\n" * 254) + 'a"'), ("X\n" + "a" * 50000)):
            with self.subTest(length=len(body)), self.assertRaises(ValueError):
                desk.make_file("report.xlsx", body)

    def test_only_supported_edits_leave_table_headers_and_dates_intact(self):
        raw, _ = self.export("Item,Due date\nPlate,2024-02-29")
        with self.assertRaisesRegex(ValueError, "header"):
            replace_text(raw, ".xlsx", "Item", "Project")
        with self.assertRaisesRegex(ValueError, "valid date"):
            replace_text(raw, ".xlsx", "2024-02-29", "2023-02-29")
        updated = replace_text(raw, ".xlsx", "2024-02-29", "2025-03-01")
        updated = replace_text(updated, ".xlsx", "Plate", "Saucer")
        self.assertEqual(list(desk.rows_of(updated, ".xlsx"))[1], ["Saucer", "2025-03-01"])
