"""An explicit price applied to one verified print log. No model or browser."""
from dataclasses import replace
from decimal import Decimal, localcontext
from hashlib import sha256
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import evidence
import evidence_store
from relay import Relay
from tests.test_access import ScriptedStudio
from tools.evaluate import CASES, SAMPLES, score


NAME, QUESTION = CASES["07"]
CSV = (SAMPLES / NAME).read_bytes()
XLSX = (SAMPLES / "print-log.xlsx").read_bytes()
HEADER = b"Part,Planned_g,Used_g\n"


def ask(prompt=QUESTION, data=CSV, **options):
    return evidence.verify_print_log(prompt, NAME, data, **options)


class PriceTests(TestCase):
    def test_evaluation_prompt_measures_the_overrun_not_all_used_grams(self):
        result = ask(expected_sha256=sha256(CSV).hexdigest())
        self.assertEqual((result.status, result.rechecks), ("checked", 0))
        self.assertTrue(score("07", result.answer))
        self.assertEqual(result.evidence.request.metric, "cost")
        self.assertEqual(result.evidence.request.dollars_per_kg, Decimal(20))
        self.assertEqual(result.evidence.cost, evidence.Cost(Decimal("0.09"), Decimal("1.80")))
        self.assertIsNone(result.evidence.selected)
        self.assertEqual(result.evidence.percentages, ())
        for item in (NAME, "B2:B4", "C2:C4", "690 g − 600 g = 90 g", "90 g ÷ 1,000 g/kg = 0.09 kg",
                     "0.09 kg × $20/kg = $1.80"):
            self.assertIn(item, result.answer)

    def test_other_unambiguous_rates_and_changed_source_data(self):
        data = HEADER + b"A,1.5,100.5\nB,101,252\n"
        for question in ("At $13.50 per kg, what did all the extra filament cost?",
                         "At $13.50 / kilogram how much did the extra material cost?",
                         "At 13.50 dollars a kilo, what was the cost of all the extra filament?",
                         "What did all of the extra filament cost at USD 13.50/kg?",
                         "What does the extra filament cost at $13.50/KG? Show the source cells and calculation."):
            with self.subTest(question=question):
                result = ask(question, data)
                self.assertEqual(result.evidence.totals.difference, Decimal("250"))
                self.assertEqual(result.evidence.cost.extra_kg, Decimal("0.25"))
                self.assertIn("$3.38", result.answer)
                self.assertIn("B2:B3", result.answer)

    def test_round_once_on_full_weight_and_preserve_subgram_precision(self):
        with localcontext() as context:
            context.prec = 2
            result = ask(data=HEADER + b"A,0,0.125\nB,0,0.125\n")
        self.assertEqual(result.evidence.cost.extra_kg, Decimal("0.00025"))
        self.assertIn("$0.01", result.answer)
        self.assertIn("$0.00", ask(data=HEADER + b"A,0,0.249\n").answer)
        self.assertIn("$0.00", ask(QUESTION.replace("$20", "$0")).answer)

    def test_only_one_meaning_of_extra_and_no_negative_charges(self):
        for difference in (b"A,10,8\nB,1,1\n", b"A,5,5\n"):
            result = ask(data=HEADER + difference)
            self.assertEqual(result.evidence.cost.extra_kg, 0)
            self.assertIn("$0.00", result.answer)
            self.assertIn("No part exceeded", result.answer)
        for data in (b"A,10,8\nB,1,4", b"A,10,1\nB,1,3"):
            result = ask(data=HEADER + data)
            self.assertEqual(result.status, "clarify")
            self.assertIsNone(result.evidence)
            self.assertIn("net difference", result.answer)
            self.assertNotIn("$", result.answer)

    def test_no_assumed_rate_currency_basis_or_combined_actions(self):
        prompts = [QUESTION.replace("$20/kg", replacement) for replacement in (
            "20", "$20", "$20/g", "$20/lb", "20/kg", "€20/kg", "$-2/kg", "$1.111/kg",
            "$20/kg or $21/kg", "$20/kg plus tax", "$2e3/kg", "$1,00/kg", "$1/1000 g")]
        prompts += ["What did all the extra filament cost?", "At $20/kg what did all the filament cost?",
                    "At $20/kg what did the extra filament for the tray cost?",
                    "At $20/kg how much did the extra filament cost last week?",
                    QUESTION + " Then save the file.", QUESTION + " Explain the supplier invoice."]
        with mock.patch.object(evidence, "inspect_log") as read:
            for question in prompts:
                with self.subTest(question=question):
                    self.assertIsNone(ask(question))
            read.assert_not_called()

    def test_unavailable_and_conflicting_price_claims_do_not_replace_the_rate(self):
        for data in (CSV.replace(b"Planned_g", b"Planned_kg"), CSV.replace(b"306", b"306?")):
            self.assertEqual(ask(data=data).status, "unavailable")
        prior = ask().evidence
        for bad in (replace(prior, cost=replace(prior.cost, dollars=Decimal("13.80"))),
                    replace(prior, cost=replace(prior.cost, extra_kg=Decimal(90))),
                    replace(prior, cost=replace(prior.cost, dollars=1.8)),
                    replace(prior, request=replace(prior.request, dollars_per_kg=Decimal(50)))):
            reader = mock.Mock(return_value=CSV)
            checked = ask(claim=bad, reread=reader)
            reader.assert_called_once_with()
            self.assertEqual((checked.status, checked.evidence), ("corrected", prior))
        stale = ask(claim=bad, reread=lambda: CSV.replace(b"306", b"305"))
        self.assertEqual(stale.status, "conflict")
        self.assertIsNone(stale.evidence)
        self.assertNotIn("$1.80", stale.answer)

    def test_chat_and_agent_confirm_original_cells_and_store_decimal_strings(self):
        studio = ScriptedStudio()
        core = Relay(self.enterContext(TemporaryDirectory()), studio)
        self.addCleanup(core.close)
        user = core.auth("desktop", core.login("desktop", core.pin)["token"])
        for mode, filename, data in (("chat", "parts.csv", CSV), ("agent", "parts.xlsx", XLSX)):
            name = core.upload(filename, data, "owner")
            job = core.submit(dict(mode=mode, prompt=QUESTION, files=[name]), user)
            with mock.patch.object(core.desk, "perform") as action:
                self.assertTrue(core.process_one())
                action.assert_not_called()
            self.assertEqual(core.job(job["id"])["state"], "done")
            snapshot = evidence_store.public(core, "owner", job["id"])
            self.assertTrue(snapshot["current"])
            self.assertTrue(score("07", snapshot["answer"]))
            facts = snapshot["evidence"]
            self.assertEqual(facts["cost"], {"extra_kg": "0.09", "dollars": "1.80"})
            self.assertEqual(facts["request"]["dollars_per_kg"], "20")
            self.assertEqual(facts["source"]["sha256"], sha256(data).hexdigest())
            cells = evidence_store.cells(core, "owner", job["id"], 0)
            self.assertTrue(cells["current"])
            self.assertEqual([item["cell"] for item in cells["cells"]], ["B2", "C2", "B3", "C3", "B4", "C4"])
            self.assertEqual(core.desk.read(name), data)
        self.assertFalse(studio.requests)
