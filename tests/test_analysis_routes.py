"""Run the analysis service through the authenticated ASGI interface with synthetic data."""
from unittest import TestCase, mock

import code_worker
from tests import test_space_routes as routes
from tests.test_table_analysis import CSV, book, packed


class AnalysisRoutes(TestCase):
    def setUp(self):
        f = self.f = routes.SpaceRouteTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.name = f.call("upload?name=sample.csv", data=CSV)["name"]
        info = self.call("catalog", name=self.name)
        self.inputs = dict(name=self.name, sha256=info["sha256"], selections=[dict(sheet="CSV", range="A1:C4")])

    def call(self, op, **params):
        return self.f.call("analysis", op=op, **params)

    def check(self, **opts):
        return self.call("code", **({"program":"print(sum(differences))", **self.inputs} | opts))

    def test_clickable_source_chart_and_receipt_replay(self):
        report = self.call("analyze", **self.inputs)
        self.assertEqual(report["totals"]["difference"], "90")
        self.assertEqual(report["rows"][1]["usedCell"], "C3")
        save = self.inputs | dict(requestId="a"*32)
        with mock.patch.object(self.f.core.desk, "perform", side_effect=AssertionError()):
            result = self.call("export", **save)
            self.assertTrue(result["verified"])
            self.assertEqual(self.call("export", **save), result)
            self.assertEqual(self.call("recheck", id=result["id"]), result)
        self.assertEqual(self.f.call("download", name=self.name), CSV)
        self.assertEqual(len(self.f.call("home")["files"]), 2)
        self.assertEqual(self.f.model.requests, [])

    def test_reads_second_sheet_only_and_rejects_cross_project_or_forged_rows(self):
        b = book()
        page = b.create_sheet("June")
        page.append(["Item","Planned_g","Used_g"])
        page.append(["Widget",4,11])
        self.f.call("upload?name=parts.xlsx",data=packed(b))
        info = self.call("catalog", name="parts.xlsx")
        self.assertEqual(len(info["sheets"]), 2)
        data = self.call("analyze", name="parts.xlsx", sha256=info["sha256"],
                         selections=[dict(sheet="June",range="A1:C2")])
        self.assertEqual(data["totals"]["difference"], "7")
        with mock.patch.object(code_worker, "check_python") as worker:
            self.check(differences=[1], expected=400)
            self.check(sha256="1"*64, expected=400)
            self.check(client="first", expected=400)
            self.f.switch(name="Studio")
            self.check(expected=400)
            self.call("catalog",name=self.name, expected=400)
            worker.assert_not_called()

    def test_program_gets_only_numeric_differences_and_empty_control(self):
        with mock.patch.object(code_worker, "check_python", side_effect=["90","0","90","4","18","0"]) as worker:
            result = self.check()
            self.assertTrue(result["matches"])
            self.assertEqual((result["expected"], result["empty"], result["count"]), ("90","0",3))
            self.assertEqual([c.args[1] for c in worker.call_args_list], [[12,66,12],[]])
            self.assertFalse(self.check()["matches"])
            self.assertFalse(self.check()["matches"])
        self.assertEqual(self.f.call("download", name=self.name), CSV)

    def test_worker_failure_or_stop_never_writes_files_or_disables_checked_tables(self):
        for error in (ValueError("Unavailable"), InterruptedError(), TimeoutError()):
            with mock.patch.object(code_worker, "check_python", side_effect=error) as worker:
                message = self.check(expected=400)
                self.assertNotIn("model",str(message))
                worker.assert_called_once()
        self.assertEqual(self.call("analyze", **self.inputs)["totals"]["difference"],"90")
        self.assertEqual(len(self.f.call("home")["files"]), 1)
        self.assertFalse(self.f.core.many("SELECT * FROM analysis_exports"))

    def test_changed_source_during_code_check_cannot_yield_a_result(self):
        def change(_program, rows, **_kw):
            (self.f.core.desk.files/self.name).write_bytes(CSV.replace(b"306",b"322"))
            return str(sum(rows))
        with mock.patch.object(code_worker, "check_python", side_effect=change):
            self.check(expected=400)
