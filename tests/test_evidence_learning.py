"""Evidence checks use supplied source data, never model self-grades."""
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import evidence_learning as evidence
import learning
from relay import Relay
from tests.test_access import ScriptedStudio


PASSAGE = ("A synthetic archived measurement states an explicit scope for the documented experiment "
           "and supplies its outcome in a controlled comparison. ")


def sources(value):
    return [
        {"kind": "page", "url": "https://www.nist.gov/fixture", "title": "First synthetic study",
         "snippet": PASSAGE + f"The observed value was {value}."},
        {"kind": "page", "url": "https://www.nih.gov/fixture", "title": "Second synthetic study",
         "snippet": PASSAGE + f"This comparison observes a value of {value}."},
    ]


class EvidenceLearningTests(TestCase):
    def setUp(self):
        self.studio = ScriptedStudio()
        self.core = Relay(Path(self.enterContext(TemporaryDirectory())), self.studio)
        self.addCleanup(self.core.close)
        self.core.persist("model", "fixture")
        self.session = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])

    def dispatch(self, op="status"):
        return self.core.dispatch("learning", {"op": op}, "desktop", self.session)

    def research(self, value, draft="The published measurement used a control [1]."):
        self.studio.steps = [draft]
        job = self.core.submit({"prompt": "Compare the two published measurements.", "mode": "chat"},
                               self.session, search="Published comparison measurements", deep=True)
        with mock.patch("web_research.gather", return_value=sources(value)):
            self.assertTrue(self.core.process_one())
        row = self.core.job(job["id"])
        self.assertEqual(row["state"], "done", row.get("error"))
        return row

    def test_exact_percentages_and_changed_inputs_are_independent(self):
        self.assertEqual(evidence.grade_numeric("66.0%", Decimal("73.3")), "unresolved")
        self.assertEqual(evidence.grade_numeric("73.3%", Decimal("73.3")), "passed")
        self.assertEqual(evidence.grade_numeric("73.3%", Decimal("25")), "unresolved")
        self.assertEqual(evidence.grade_numeric("I cannot see the cells.", Decimal("25")), "unknown")
        self.assertEqual(evidence.grade_numeric("25%", None), "unknown")
        self.assertEqual(evidence.holdout(), (True,)*7)

    def test_one_publisher_and_unread_source_do_not_teach(self):
        rows=sources(4)
        rows[1]["url"]="https://data.nist.gov/another"
        groups,_=evidence.source_receipt(rows)
        self.assertEqual(evidence.indexes(groups), ())
        self.assertEqual(evidence._grade_case("Two comparisons [1][2].", rows, groups), "unknown")
        rows=sources(5)
        rows[1]["kind"]="preview"
        groups,_=evidence.source_receipt(rows)
        self.assertEqual(evidence._grade_case("Two comparisons [1][2].", rows, groups), "unknown")

    def test_repeatable_misses_require_two_changed_examples_and_enable_safe_guidance(self):
        first = self.research(10)
        self.research(10)
        learning.idle(self.core)
        self.assertNotIn("guidance", self.dispatch()["evidenceCards"][0])
        self.research(13)
        learning.idle(self.core)
        status = self.dispatch()["evidenceCards"][0]
        self.assertEqual(status["unresolved"], 3)
        self.assertEqual(status["guidance"]["state"], "active")
        self.assertEqual(status["guidance"]["checked"], 7)
        self.studio.requests.clear()
        self.research(20, "The first trial used a control [1]. A separate result confirmed the difference [2].")
        self.assertIn("passages [1] and [2] from separate publishers", self.studio.requests[-1][0][0]["content"])
        status = self.dispatch()["evidenceCards"][0]
        self.assertEqual((status["before"],status["beforeTotal"],status["after"],status["afterTotal"]), (0,3,1,1))
        self.dispatch("undo_evidence")
        self.studio.requests.clear()
        self.research(25)
        self.assertNotIn("passages [1] and [2] from separate publishers", self.studio.requests[-1][0][0]["content"])
        self.assertEqual(self.dispatch()["evidenceCards"][0]["guidance"]["state"], "undone")
        self.assertIn("The published measurement",self.core.job(first["id"])["answer"])

    def test_failed_holdout_and_source_removal_undo_suggested_behavior(self):
        self.research(10)
        self.research(13)
        with mock.patch.object(evidence, "holdout", return_value=(True,False)):
            learning.idle(self.core)
        card, = self.dispatch()["evidenceCards"]
        self.assertEqual(card["guidance"]["state"], "failed")
        self.dispatch("reset")
        self.research(12)
        second = self.research(14)
        learning.idle(self.core)
        self.core.dispatch("remove_topic", {"topic":second["id"]}, "desktop", self.session)
        self.assertEqual(self.dispatch()["evidenceCards"][0]["guidance"]["state"], "expired")

    def test_pause_model_role_change_and_project_isolation(self):
        self.research(10)
        self.research(13)
        learning.idle(self.core)
        self.assertEqual(self.dispatch("pause")["evidenceCards"][0]["guidance"]["state"], "paused")
        self.dispatch("resume")
        self.core.persist("model","another")
        self.research(14)
        card, = self.dispatch()["evidenceCards"]
        self.assertNotIn("guidance", card)
        spaces = self.core.dispatch("spaces", {"op":"create","name":"New study","version":0},
                                    "desktop", self.session)
        bound = dict(self.session,_space=spaces["project"],_version=spaces["version"])
        self.assertEqual(self.core.dispatch("learning",{"op":"status"},"desktop",bound)["evidenceCards"],[])

    def test_verified_numeric_outcome_has_no_fictitious_first_draft(self):
        name = self.core.upload("Fixture.csv", b"Part,Planned_g,Used_g\nTray,24,30\nFrame,20,21\n", "owner")
        task = self.core.submit({"prompt": "Which part used the most extra filament? Show the cells and the math.",
                                 "mode":"chat","files":[name]}, self.session)
        self.assertTrue(self.core.process_one())
        self.assertEqual(self.core.job(task["id"])["state"],"done")
        numeric, = self.dispatch()["evidenceCards"]
        self.assertEqual((numeric["kind"],numeric["verified"],numeric["beforeTotal"],numeric["unknown"]),
                         ("print_log",1,0,1))
        self.assertNotIn(name,str(numeric))
        learning.invalidate(self.core,"owner",name)
        self.assertEqual(self.dispatch()["evidenceCards"],[])
