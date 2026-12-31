from datetime import datetime
from decimal import Decimal
from io import BytesIO
import json
import unittest
from unittest.mock import Mock

from openpyxl import load_workbook

from desk import make_file
from expense_reconciliation import VERIFIED_EXPENSES, recognizes, reconcile, summary


class ExpenseReport(unittest.TestCase):
    source = (b"Receipt,Date,Merchant,Currency,Amount\n"
              b"A3,2026-12-02,Office,USD,12.45\n"
              b"A4,2026-12-04,Supply,USD,\n"
              b"A5,2026-12-07,Transit,USD,7.29\n"
              b"A5,2026-12-07,Transit,USD,7.29\n"
              b"A6,2026-12-10,Refund,USD,-2.06\n"
              b"A7,2026-12-13,Supply,GBP,9.99\n"
              b"A8,2027-01-02,Office,USD,5.60\n"
              b"A9,2026-12-23,,USD,1.11\n")

    def test_reconciliation_and_native_workbook_keep_one_duplicate_and_exact_cents(self):
        included, exclusions = reconcile(self.source, "2026-12", "USD")
        self.assertEqual([(key, amount) for key, _, amount, _ in included],
                         [("A3", Decimal("12.45")), ("A5", Decimal("7.29")),
                          ("A6", Decimal("-2.06")), ("A9", Decimal("1.11"))])
        self.assertEqual(included[-1][3], "")
        self.assertEqual([key for _, key, _ in exclusions], ["A4", "A5", "A7", "A8"])
        self.assertIn("18.79 USD", summary("receipts.csv", "2026-12", "USD", included, exclusions))
        text = VERIFIED_EXPENSES + json.dumps(
            {"csv": self.source.decode(), "month": "2026-12", "currency": "USD"})
        raw = make_file("receipts.xlsx", text)
        workbook = load_workbook(BytesIO(raw), keep_links=False)
        sheet = workbook["Receipts"]
        self.assertEqual(sheet["B3"].value, datetime(2026, 12, 7))
        self.assertEqual(sheet["C4"].value, -2.06)
        self.assertEqual(sheet["C6"].value, "=SUM(C2:C5)")
        self.assertEqual(workbook["Exclusions"]["C2"].value, "Amount unrecorded")
        workbook.close()
        cached = load_workbook(BytesIO(raw), read_only=True, data_only=True)
        self.assertEqual(cached["Receipts"]["C6"].value, 18.79)
        cached.close()

    def test_conflicting_receipt_or_malformed_amount_refuses_instead_of_choosing(self):
        conflict = self.source + b"A5,2026-12-07,Transit,USD,7.30\n"
        with self.assertRaisesRegex(ValueError, "Conflicting rows for receipt A5"):
            reconcile(conflict, "2026-12", "USD")
        malformed = self.source.replace(b"12.45", b"=2+3")
        with self.assertRaisesRegex(ValueError, "signed decimal"):
            reconcile(malformed, "2026-12", "USD")
        self.assertFalse(recognizes(b"Part,Planned_g,Used_g\nGear,10,12\n"))
        with self.assertRaisesRegex(ValueError, "one month and one three-letter currency"):
            reconcile(self.source, "", "USD")

    def test_incomplete_scope_does_not_fall_back_to_an_unchecked_total(self):
        from model import _checked_expense_report

        studio = Mock(fast=False, budget=4096)
        studio.generate.return_value = ({"content": ""}, "length")
        desk = Mock()
        job = {"model":"fixture", "mode":"xlsx", "prompt":"Reconcile December US-dollar receipts."}
        with self.assertRaisesRegex(ValueError, "scope check did not complete"):
            _checked_expense_report(studio, desk, job, "expenses.csv", self.source, (), lambda:False, Mock())
        desk.proposal.assert_not_called()
        self.assertEqual((studio.fast, studio.budget), (False, 4096))
