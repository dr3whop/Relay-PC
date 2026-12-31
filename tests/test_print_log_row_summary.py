"""Bounded, literal row arithmetic for attachment summaries (C05)."""
from io import BytesIO
import unittest

from openpyxl import Workbook

from desk import table_summary


HEADER = b"Part,Planned_g,Used_g\n"


class PrintLogRowSummaryTests(unittest.TestCase):
    def test_same_extra_has_two_different_percentages(self):
        # Exact data from the user-style C05 Chrome reproduction. The old
        # summary had correct column sums, but not the two distinct ratios.
        raw = HEADER + b"Spool adapter,160,172\nParts tray,240,306\nCable guides,200,212\n"
        result = table_summary(raw, ".csv")
        self.assertEqual(result["columns"][1]["sum"], "600")
        self.assertEqual(result["columns"][2]["sum"], "690")
        checked = result["checked_print_log"]
        self.assertEqual(
            [(r["source_row"], r["part"], r["difference_g"], r["percent_over_own_plan"])
             for r in checked["parts"]],
            [(2, "Spool adapter", "12", "7.5"), (3, "Parts tray", "66", "27.5"),
             (4, "Cable guides", "12", "6.0")],
        )
        self.assertEqual(checked["total"], dict(planned_g="600", used_g="690",
                         difference_g="90", percent_over_total_plan="15.0"))

    def test_zero_plan_and_negative_delta_have_explicit_meaning(self):
        result = table_summary(HEADER + b"Zero,0,5\nUnder,8,7\n", ".csv")["checked_print_log"]
        self.assertIsNone(result["parts"][0]["percent_over_own_plan"])
        self.assertEqual(result["parts"][1]["percent_over_own_plan"], "-12.5")
        self.assertEqual(result["total"]["percent_over_total_plan"], "50.0")
        self.assertIsNone(table_summary(HEADER + b"Zero,0,2\n", ".csv")
                          ["checked_print_log"]["total"]["percent_over_total_plan"])

    def test_non_print_log_and_incomplete_or_large_source_remain_generic(self):
        sources = [b"Item,Cost,Code\nA,5.5,3\n", HEADER + b"Bad,1,\n",
                   HEADER + b"Negative,-10,12\n", HEADER + b"Wide,1,2,3\n",
                   HEADER + b"Blank,1,2\n\n",
                   HEADER + b"".join(f"Part {i},1,2\n".encode() for i in range(33))]
        for raw in sources:
            with self.subTest(raw=raw[:100]):
                self.assertNotIn("checked_print_log", table_summary(raw, ".csv"))

    def test_literal_xlsx_only(self):
        book = Workbook()
        book.active.title = "Report"
        book.active.append(["Part", "Planned_g", "Used_g"])
        book.active.append(["Cable guides", 200, 212])
        blob = BytesIO()
        book.save(blob)
        checked = table_summary(blob.getvalue(), ".xlsx")["checked_print_log"]
        self.assertEqual(checked["parts"][0]["percent_over_own_plan"], "6.0")
        book.active["C2"] = "=B2+12"
        blob = BytesIO()
        book.save(blob)
        self.assertNotIn("checked_print_log", table_summary(blob.getvalue(), ".xlsx"))
        book.close()


if __name__ == "__main__":
    unittest.main()
