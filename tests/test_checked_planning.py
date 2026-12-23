from tempfile import TemporaryDirectory
from unittest import TestCase
from contextlib import closing
import checked_planning as timing
from relay import Relay
from test_access import ScriptedStudio
from tools.evaluate import CASES, score


class WorkPlanningTests(TestCase):
    def test_baseline_and_unseen_durations(self):
        prompt = CASES["02"][1]
        self.assertTrue(score("02", timing.calculate(prompt)))
        for a, b, c, n, expected in ((15,9,27,2,27), (5,13,7,1,25), (9,11,8,2,20), (1,1,1,3,2)):
            request = (f"Job Top takes {a} minutes. Seal depends on Top and takes {b} min. "
                       f"Dry is independent and takes {c} min. {n} workers can run jobs in parallel. "
                       "What is the earliest finish time?")
            answer = timing.calculate(request)
            self.assertIn(f"Earliest finish is {expected} minutes.", answer)
            self.assertIn("after TOP finishes",answer)

    def test_halfway_ready_worker_cannot_override_a_dependency(self):
        jobs = dict(a=(20,None), b=(15,'a'), c=(10,None))
        self.assertFalse(timing._valid(dict(a=(0,0,20),b=(1,10,25),c=(1,0,10)),2,jobs))
        self.assertFalse(timing._valid(dict(a=(0,0,20),b=(0,20,35),c=(0,0,10)),2,jobs))
        self.assertTrue(timing._valid(timing._solve(2,jobs),2,jobs))

    def test_worker_capacity_can_determine_optimum(self):
        jobs=dict(p=(8,None),q=(7,None),r=(6,None),s=(5,None),t=(4,None))
        plan=timing._solve(2,jobs)
        self.assertTrue(timing._valid(plan,2,jobs))
        self.assertEqual(max(v[2] for v in plan.values()),15)

    def test_missing_or_circular_prerequisites_and_unsupported_requests(self):
        end=" Two workers can run jobs concurrently. Earliest finish?"
        self.assertIn("missing", timing.calculate("B needs A and takes 5 min."+end))
        self.assertIn("cycle", timing.calculate("B needs A and takes 5 min. A needs B and takes 2 min."+end))
        for prompt in ("A takes 1 min. A takes 2 min.", "A takes 0 min.", "B needs A or C and takes 10 min.",
                       "A takes ten hours.", "A takes 2 min. Open a window."):
            self.assertIsNone(timing.calculate(prompt+end))
        self.assertIsNone(timing.calculate(CASES["02"][1]+" Save the report."))

    def test_both_relay_modes_finish_without_executing_jobs_or_using_tools(self):
        with TemporaryDirectory() as folder, closing(Relay(folder,ScriptedStudio())) as core:
            pc = core.auth("desktop",core.login("desktop",core.pin)["token"])
            for mode in ("chat","agent"):
                ref=core.submit(dict(mode=mode,prompt=CASES["02"][1]),pc)
                self.assertTrue(core.process_one())
                row=core.job(ref["id"])
                self.assertEqual(row["state"],"done",row["error"])
                self.assertTrue(score("02",row["answer"]))
                self.assertIsNone(row["plan"])
            self.assertFalse(core.studio.requests)
            self.assertFalse(core.desk.listing())
