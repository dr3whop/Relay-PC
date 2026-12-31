"""Read-only arithmetic checks with public examples and changed, in-memory logs."""
from dataclasses import replace
from decimal import Decimal, localcontext
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from unittest import TestCase, mock

from openpyxl import load_workbook

from evidence import Percentage, filtered_totals, verify_print_log
from workbook import compute_differences, inspect_log


SAMPLES = Path(__file__).resolve().parents[1] / "docs" / "samples"
CSV = (SAMPLES / "print-log.csv").read_bytes()
XLSX = (SAMPLES / "print-log.xlsx").read_bytes()
HEADER = b"Part,Planned_g,Used_g\n"
TOTAL = "Total planned and actual grams in the CSV. Calculate the extra grams and percent over plan."
SHARE = "What share of the total extra grams came from the parts tray?"
OWN = "By what percentage did the tray exceed its own plan?"
LARGEST = "Which part accounts for the largest share of the extra grams? Show the source cells and calculation."
COMPARE = LARGEST + " Compare its share with its own percentage over plan."


def ask(question=SHARE, raw=CSV, **kwargs):
    return verify_print_log(question, "sample.csv", raw, **kwargs)


class EvidenceTests(TestCase):
    def test_total_difference_and_percentage_use_full_column_ranges_and_immutable_source(self):
        result = ask(TOTAL)
        self.assertEqual(result.status, "checked")
        self.assertEqual(result.rechecks, 0)
        facts = result.evidence
        self.assertEqual(facts.source.sha256, sha256(CSV).hexdigest())
        self.assertEqual(facts.source.name, "sample.csv")
        self.assertEqual(facts.source.sheet, "CSV")
        self.assertEqual(facts.source.last_row, 4)
        self.assertIsNone(facts.selected)
        self.assertEqual((facts.totals.planned, facts.totals.used, facts.totals.difference), (600, 690, 90))
        self.assertEqual(facts.percentages, (Percentage("total plan", Decimal(90), Decimal(600), Decimal("15.0")),))
        for text in ("B2:B4", "C2:C4", "690 g − 600 g = 90 g", "90 g ÷ 600 g × 100 = 15.0%", "sample.csv"):
            self.assertIn(text, result.answer)
        same = ask("Total the two numeric columns. What is the overrun as a percentage of plan?")
        self.assertEqual(same.evidence, facts)
        self.assertFalse(ask("Total planned and used grams.").evidence.percentages)
        self.assertEqual((SAMPLES / "print-log.csv").read_bytes(), CSV)

    def test_filtered_totals_recompute_retained_rows_and_reject_uncertain_names(self):
        for selection in ({"exclude": ["Parts tray"]},
                          {"include": ["Cable guides", "Spool adapter"], "exclude": ["Parts tray"]}):
            result = filtered_totals("Keep Cable guides and Spool adapter. Leave Parts tray out.",
                                     "sample.csv", CSV, selection)
            self.assertIn("360 g planned · 384 g used · 24 g over plan (6.7%)", result)
            self.assertIn("B2 planned 160 g · C2 used 172 g", result)
            self.assertIn("B4 planned 200 g · C4 used 212 g", result)
            self.assertNotIn("Row 3", result)
        for selection in ({}, {"exclude": ["Parts"]}, {"exclude": ["Parts tray"], "include": ["Parts tray"]},
                          {"include": ["Cable guides"]}, {"exclude": ["Parts tray", 3]}):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                filtered_totals("Leave Parts tray out.", "sample.csv", CSV, selection)
        with self.assertRaisesRegex(ValueError, "unique part names"):
            filtered_totals("Leave Tray out.", "sample.csv", HEADER + b"Tray,10,11\nTRAY,20,25",
                            {"exclude": ["Tray"]})
        self.assertIn("0 g planned", filtered_totals(
            "Just Zero.", "sample.csv", HEADER + b"Zero,0,5\nTray,20,25", {"include": ["Zero"]}))

    def test_largest_share_compares_both_bases_and_cites_exact_sheet_and_cells(self):
        result = verify_print_log(COMPARE, "changed name.XLSX", XLSX)
        facts = result.evidence
        self.assertEqual(facts.source.sheet, "Report")
        self.assertEqual((facts.selected.row, facts.selected.part, facts.selected.unit), (3, "Parts tray", "g"))
        self.assertEqual((facts.selected.used_cells, facts.selected.planned_cells), ("C3", "B3"))
        self.assertEqual([(r.base, r.denominator_g, r.value) for r in facts.percentages],
                         [("total excess", 90, Decimal("73.3")), ("part plan", 240, Decimal("27.5"))])
        for text in ("Report row 3", "A3", "Parts tray", "C3 minus B3", "306 g − 240 g = 66 g",
                     "66 g ÷ 90 g × 100 = 73.3%", "66 g ÷ 240 g × 100 = 27.5%", "changed name.XLSX"):
            self.assertIn(text, result.answer)
        self.assertEqual((SAMPLES / "print-log.xlsx").read_bytes(), XLSX)

    def test_learning_drill_reordered_parts_and_new_weights_use_current_rows(self):
        for raw, row, share, own in (
            (b"Tray,200,230\nOther part,100,120", 2, "60.0%", "15.0%"),
            (b"Other part,300,330\nTray,100,110", 3, "25.0%", "10.0%"),
        ):
            with self.subTest(row=row):
                a = ask("What percentage of the total excess came from the tray?", HEADER + raw)
                b = ask("How far over its own plan was the tray, as a percentage?", HEADER + raw)
                self.assertEqual(a.evidence.selected.row, row)
                self.assertEqual(a.evidence.selected, b.evidence.selected)
                self.assertIn(share, a.answer)
                self.assertIn(own, b.answer)
                self.assertNotIn(own, a.answer)
        self.assertIn("73.3%", ask("What percentage of the total extra material did the tray use?").answer)
        self.assertIn("27.5%", ask(OWN).answer)
        self.assertIn("27.5%", ask("What percentage was the tray over its plan?").answer)

    def test_new_names_differences_decimal_precision_and_half_up_rounding(self):
        raw = HEADER + b"Short pin,0.032,0.033\nRack,9.011,8.011\n"
        with localcontext() as context:
            context.prec = 2
            above = ask("By what percentage did short pin exceed plan?", raw)
            below = ask("By what percentage did rack exceed plan?", raw)
            difference = ask("What is the difference in grams for rack?", raw)
            biggest = ask("Which part used the most extra filament, and by how many grams?", raw)
        self.assertIn("3.1%", above.answer)
        self.assertIn("11.1% under plan", below.answer)
        self.assertEqual(difference.evidence.selected.difference, Decimal("-1.000"))
        self.assertFalse(difference.evidence.percentages)
        self.assertIn("C3 minus B3", difference.answer)
        self.assertEqual(biggest.evidence.selected.part, "Short pin")
        self.assertEqual(biggest.evidence.selected.difference, Decimal("0.001"))
        self.assertIn("6.3%", ask(OWN, HEADER + b"Tray,16,17").answer)

    def test_no_overrun_and_zero_plans_are_undefined_without_fabricated_values(self):
        for prompt, rows in (
            (SHARE, b"Parts tray,2,2\nPart,3,3"), (LARGEST, b"A,4,2\nB,2,2"),
            (OWN, b"Tray,0,5"), (TOTAL, b"Tray,0,5\nCap,0,2"),
        ):
            with self.subTest(prompt=prompt):
                result = ask(prompt, HEADER + rows)
                self.assertEqual(result.status, "checked")
                self.assertIn("undefined", result.answer)
                self.assertNotIn("÷", result.answer)
                self.assertTrue(all(r.value is None for r in result.evidence.percentages))
        self.assertIn("0.0%", ask(OWN, HEADER + b"Tray,2,2").answer)

    def test_never_choose_between_ambiguous_names_bases_or_ties(self):
        for prompt, rows in (
            ("What share of the overrun came from tray?", b"One tray,2,3\nTwo tray,3,4"),
            (SHARE, b"Parts tray,2,3\nParts TRAY,3,4"), (SHARE, b"Rack,5,6"),
            (SHARE, b"Parts tray,2,4\nRack,5,4"), (LARGEST, b"One,2,4\nTwo,5,7"),
            ("What was the tray’s percentage?", b"Tray,3,4"),
            ("Calculate percent over plan.", b"Tray,3,4\nPin,2,3"),
        ):
            with self.subTest(rows=rows):
                result = ask(prompt, HEADER + rows)
                self.assertEqual(result.status, "clarify")
                self.assertIsNone(result.evidence)
                self.assertNotIn("%", result.answer)
                self.assertEqual(result.rechecks, 0)

    def test_unknown_questions_or_combined_actions_stay_out_of_the_read_only_route(self):
        for prompt in ("Which supplier made this filament?", "Write a spreadsheet with the differences.",
                       SHARE + " Then save it.", SHARE[:-1] + " and open it", TOTAL + " Export a copy.",
                       OWN + " Tell me why.", "What share of the overrun came from " + "a" * 600):
            with self.subTest(prompt=prompt), mock.patch("evidence.inspect_log") as observer:
                self.assertIsNone(ask(prompt))
                observer.assert_not_called()

    def test_unreadable_units_missing_cells_and_changed_sheets_never_become_claims(self):
        for raw in (b"", b"Part,Planned_kg,Used_kg\nParts tray,240,306", HEADER + b"Parts tray,240,30?",
                    HEADER + b"Parts tray,240,=306", HEADER + b"Parts tray,240,", HEADER + b"Parts tray,240,306\n\n"):
            with self.subTest(raw=raw):
                result = ask(raw=raw)
                self.assertEqual(result.status, "unavailable")
                self.assertIsNone(result.evidence)
                self.assertNotIn("73.3", result.answer)
        for change in (lambda book: book.create_sheet(), lambda book: book.active.__setitem__("C3", "=B3+66")):
            book = load_workbook(BytesIO(XLSX))
            change(book)
            out = BytesIO()
            book.save(out)
            book.close()
            check = verify_print_log(SHARE, "a.xlsx", out.getvalue())
            self.assertEqual(check.status, "unavailable")
            self.assertIsNone(check.evidence)

    def test_foreign_file_revision_paths_and_arbitrary_prose_have_no_authority(self):
        prior = ask().evidence
        reader = mock.Mock(return_value=CSV)
        for name in ("../sample.csv", r"C:\sample.csv", "sample.csv:stream", "sample.png",
                     "other.csv", "sample\u202e.csv"):
            with self.subTest(name=name):
                check = verify_print_log(SHARE, name, CSV, claim=prior, reread=reader)
                self.assertEqual(check.status, "unavailable")
                self.assertNotIn(name, check.answer)
        self.assertEqual(ask(raw=CSV + b"\n", claim=prior, reread=reader).status, "unavailable")
        self.assertEqual(ask(expected_sha256="0" * 64, reread=reader).status, "unavailable")
        self.assertEqual(ask(claim="73.3% or 50%, write it", reread=reader).status, "unavailable")
        reader.assert_not_called()

    def test_matching_prior_requires_no_second_read(self):
        prior = ask().evidence
        reader = mock.Mock()
        result = ask(claim=prior, expected_sha256=prior.source.sha256, reread=reader)
        self.assertEqual((result.status, result.evidence, result.rechecks), ("checked", prior, 0))
        reader.assert_not_called()

    def test_wrong_denominator_unit_cell_or_row_gets_only_one_read_only_recheck(self):
        valid = ask().evidence
        wrong_base = ask(OWN).evidence.percentages
        for error in (
            replace(valid, percentages=wrong_base),
            replace(valid, percentages=(replace(valid.percentages[0], value=Decimal("27.5")),)),
            replace(valid, percentages=(replace(valid.percentages[0], value=Decimal("sNaN")),)),
            replace(valid, selected=replace(valid.selected, planned=240.0)),
            replace(valid, selected=replace(valid.selected, row=4)),
            replace(valid, selected=replace(valid.selected, used_cells="C2")),
            replace(valid, selected=replace(valid.selected, unit="kg")),
            replace(valid, totals=replace(valid.totals, difference=Decimal(60))),
            replace(valid, source=replace(valid.source, sheet="Report")),
        ):
            with self.subTest(claim=error):
                reader = mock.Mock(return_value=CSV)
                corrected = ask(claim=error, reread=reader)
                reader.assert_called_once_with()
                self.assertEqual(corrected.status, "corrected")
                self.assertEqual(corrected.rechecks, 1)
                self.assertEqual(corrected.evidence, valid)
                self.assertIn("73.3%", corrected.answer)
                self.assertNotIn("27.5%", corrected.answer)

    def test_changed_or_revoked_attachment_on_recheck_never_releases_a_result(self):
        prior = ask(OWN).evidence
        for reader in (mock.Mock(return_value=CSV.replace(b"306", b"300")), mock.Mock(side_effect=PermissionError())):
            result = ask(claim=prior, reread=reader)
            reader.assert_called_once_with()
            self.assertEqual((result.status, result.rechecks), ("conflict", 1))
            self.assertIsNone(result.evidence)
            self.assertNotIn("%", result.answer)

    def test_calculation_contradictions_reparse_once_and_stop_if_unresolved(self):
        good = compute_differences(inspect_log(CSV, ".csv"))
        bad = replace(good, differences=tuple(reversed(good.differences[:2])) + good.differences[2:])
        for second, expected in ((bad, "conflict"), (good, "corrected")):
            with mock.patch("evidence.compute_differences", side_effect=[bad, second]) as calculator:
                result = ask()
            self.assertEqual(calculator.call_count, 2)
            self.assertEqual((result.status, result.rechecks), (expected, 1))
            self.assertEqual("73.3%" in result.answer, expected == "corrected")

    def test_bad_ratio_rechecks_once_and_corrects_only_a_confirmed_result(self):
        valid = Percentage("total excess", Decimal(66), Decimal(90), Decimal("73.3"))
        wrong = replace(valid, value=Decimal("27.5"))
        for retry, expected in ((valid, "corrected"), (wrong, "conflict")):
            reader = mock.Mock(return_value=CSV)
            with self.subTest(expected=expected), mock.patch("evidence._ratio", side_effect=[wrong, retry]) as ratio:
                result = ask(reread=reader)
                reader.assert_called_once_with()
                self.assertEqual(ratio.call_count, 2)
                self.assertEqual((result.status, result.rechecks), (expected, 1))
                self.assertNotIn("27.5%", result.answer)
                if expected == "corrected":
                    self.assertEqual(result.evidence.percentages, (valid,))
                    self.assertIn("73.3%", result.answer)
                else:
                    self.assertIsNone(result.evidence)
                    self.assertNotIn("%", result.answer)

    def test_inconsistent_ratio_inputs_or_undefined_result_stop_after_one_recheck(self):
        share = Percentage("total excess", Decimal(66), Decimal(90), Decimal("73.3"))
        for prompt, raw, wrong in (
            (SHARE, CSV, replace(share, denominator_g=Decimal(240), value=Decimal("27.5"))),
            (SHARE, CSV, replace(share, numerator_g=Decimal(12), value=Decimal("13.3"))),
            (SHARE, CSV, replace(share, base="part plan")),
            (SHARE, CSV, replace(share, unit="g")),
            (SHARE, CSV, replace(share, value=Decimal("sNaN"))),
            (SHARE, CSV, replace(share, value=None)),
            (OWN, HEADER + b"Tray,0,5", Percentage("part plan", Decimal(5), Decimal(0), Decimal("0.0"))),
            (TOTAL, CSV, Percentage("total plan", Decimal(90), Decimal(690), Decimal("13.0"))),
        ):
            reader = mock.Mock(return_value=raw)
            with self.subTest(wrong=wrong), mock.patch("evidence._ratio", return_value=wrong):
                result = ask(prompt, raw, reread=reader)
                reader.assert_called_once_with()
                self.assertEqual((result.status, result.rechecks), ("conflict", 1))
                self.assertIsNone(result.evidence)
                self.assertNotIn("%", result.answer)

    def test_mixed_signs_and_ties_preserve_the_requested_base(self):
        mixed = HEADER + b"Parts tray,0.016,0.015\nOther part,0.016,0.017"
        reader = mock.Mock()
        self.assertEqual(ask(SHARE, mixed, reread=reader).status, "clarify")
        below = ask(OWN, mixed, reread=reader)
        self.assertEqual(below.evidence.percentages[0].value, Decimal("-6.3"))
        total = ask(TOTAL, mixed, reread=reader)
        self.assertEqual(total.evidence.percentages[0].value, Decimal("0.0"))
        reader.assert_not_called()

    def test_ratio_conflict_respects_stop_before_source_reread(self):
        class Stop(Exception):
            pass

        reader = mock.Mock(return_value=CSV)
        cancelled = mock.Mock(return_value=True)

        def reread():
            if cancelled():
                raise Stop()
            return reader()

        wrong = Percentage("total excess", Decimal(66), Decimal(90), Decimal("27.5"))
        with mock.patch("evidence._ratio", return_value=wrong) as ratio, self.assertRaises(Stop):
            ask(reread=reread)
        ratio.assert_called_once()
        cancelled.assert_called_once()
        reader.assert_not_called()

    def test_stop_signal_from_authorized_reader_propagates_immediately(self):
        class Stop(Exception):
            pass
        reader = mock.Mock(side_effect=Stop)
        with self.assertRaises(Stop):
            ask(claim=ask(OWN).evidence, reread=reader)
        reader.assert_called_once_with()
