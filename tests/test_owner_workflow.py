"""Authenticated owner requests with temporary profiles and a recording launcher."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
from unittest import TestCase, mock

from desk import sheet_preview
from relay import Relay
import operations
import projects
import workbook


PROMPT="Read the sample print log, add the difference for each part, save a new workbook and open it."
SOURCE=Path(__file__).resolve().parents[1]/"docs"/"samples"/"print-log.xlsx"


class OwnerWorkflow(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.core=Relay(self.root)
        self.addCleanup(lambda:self.core.close())
        self.token=self.core.login("desktop",self.core.pin)["token"]
        self.session=self.core.auth("desktop",self.token)
        self.name=self.core.upload("sample.xlsx",SOURCE.read_bytes(),"owner")
        self.payload=dict(requestId="b"*32,prompt=PROMPT,mode="agent",files=[self.name])
        self.open=self.enterContext(mock.patch.object(operations,"launch_workbook"))

    def call(self,route="submit",**params):
        return self.core.dispatch(route,params,"desktop",self.session)

    def restart(self):
        self.core.close()
        self.core=Relay(self.root)
        self.session=self.core.auth("desktop",self.token)

    def run_one(self,req):
        self.assertTrue(self.core.process_one())
        return self.core.job(req["id"])

    def test_read_only_percentage_checks_each_source_without_model_or_file_action(self):
        self.core.persist("model","synthetic")
        with mock.patch.object(self.core.studio,"generate",side_effect=AssertionError("model called")):
            for mode in ("chat","agent"):
                job=self.run_one(self.call(mode=mode,files=[self.name],
                    prompt="What share of the total extra grams came from the parts tray?"))
                self.assertEqual(job["state"],"done",job["error"])
                self.assertIn("73.3%",job["answer"])
                self.assertIn("Report row 3",job["answer"])
                self.assertFalse(job["output"])
        self.open.assert_not_called()
        self.assertEqual(len(self.core.desk.listing()),1)

    def test_success_without_model_or_review_and_deduplication(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            first,second=pool.map(lambda _:self.call(**self.payload),range(2))
        self.assertEqual(first,second)
        job=self.run_one(first)
        self.assertEqual(job["state"],"done",job["error"])
        self.assertEqual(self.core.desk.read(self.name),SOURCE.read_bytes())
        self.assertIn("90 g",job["answer"])
        self.assertTrue(workbook.verify_copy(self.core.desk.read(job["output"]),
            workbook.compute_differences(workbook.inspect_log(SOURCE.read_bytes()))))
        self.open.assert_called_once_with(self.core.desk.files/job["output"])
        self.restart()
        self.assertEqual(first,self.call(**self.payload))
        self.assertFalse(self.core.process_one())
        with self.assertRaisesRegex(ValueError,"request ID"):
            self.call(**(self.payload | dict(mode="chat")))
        self.assertEqual(len(self.core.desk.listing()),2)
        item=self.call("thread",topic=first["topic"])["messages"][0]
        self.assertTrue(item["workbook"])
        self.assertNotIn("actor",item)
        self.assertNotIn("request_hash",item)

    def test_cancel_before_and_after_save_resumes_same_operation(self):
        req=self.call(**self.payload)
        self.call("action",id=req["id"],action="cancel")
        self.assertFalse(self.core.process_one())
        self.assertEqual(len(self.core.desk.listing()),1)
        self.assertEqual(self.call("action",id=req["id"],action="retry"),req)
        def stop(*args):
            self.call("action",id=req["id"],action="cancel")
            args[3]()
        with mock.patch.object(operations,"_open",side_effect=stop):
            cancelled=self.run_one(req)
        self.assertEqual(cancelled["state"],"cancelled")
        self.assertTrue(cancelled["output"])
        self.open.assert_not_called()
        self.restart()
        self.assertEqual(self.call("action",id=req["id"],action="retry"),req)
        resumed=self.run_one(req)
        self.assertEqual(resumed["output"],cancelled["output"])
        self.assertEqual(resumed["state"],"done")
        self.assertEqual(len(self.core.desk.listing()),2)
        self.open.assert_called_once()

    def test_pending_launch_never_replayed_even_after_restart(self):
        req=self.call(**self.payload)
        job=self.run_one(req)
        self.core.sql("UPDATE workbook_operations SET state='launching'")
        self.core.update(req["id"],state="running")
        self.restart()
        self.call("action",id=req["id"],action="retry")
        resumed=self.run_one(req)
        self.assertIn("could not be confirmed",resumed["answer"])
        self.assertEqual(resumed["output"],job["output"])
        self.open.assert_called_once()

    def test_expired_owner_and_revoked_access_block_effects(self):
        req=self.call(**self.payload)
        self.call("workbook_access",enabled=False)
        self.call("workbook_access",enabled=True)
        self.assertIn("access changed",self.run_one(req)["error"])
        other=self.call(**(self.payload | dict(requestId="c"*32)))
        self.core.sql("UPDATE sessions SET expires=0")
        self.assertIn("sign-in expired",self.run_one(other)["error"])
        self.open.assert_not_called()
        self.assertEqual(len(self.core.desk.listing()),1)

    def test_changed_file_and_foreign_retry(self):
        req=self.call(**self.payload)
        (self.core.desk.files/self.name).write_bytes(SOURCE.read_bytes()+b"revision")
        self.assertIn("source changed",self.run_one(req)["error"])
        self.session=self.core.auth("desktop",self.core.login("desktop",self.core.pin)["token"])
        with self.assertRaisesRegex(ValueError,"original PC"):
            self.call("action",id=req["id"],action="retry")
        self.open.assert_not_called()

    def test_only_requested_actions_on_attached_log(self):
        for prompt in ["Don't "+PROMPT,PROMPT+" Send the result.", "Explain how to "+PROMPT,
                       "Summarize my spreadsheet.","Calculate the difference per row and overwrite my file."]:
            self.assertIsNone(projects.workbook_request(self.payload,prompt,[self.name]))
        for mode in ("chat","agent","xlsx"):
            data=dict(self.payload,mode=mode)
            self.assertTrue(projects.workbook_request(data,PROMPT,[self.name]))
            self.assertTrue(projects.workbook_request(data,PROMPT.replace("sample","attached").replace(" and open",", and open"),[self.name]))
        for condition in (dict(files=[]),dict(files=[self.name]*2),dict(links=["other"]),dict(due=100)):
            with self.assertRaises(ValueError):
                self.call(**(self.payload|condition))
        with self.assertRaises(ValueError):
            self.core.dispatch("submit",self.payload|dict(owner=True),"phone",self.session)
        self.core.offline=True
        with self.assertRaisesRegex(ValueError,"Offline"):
            self.call(**self.payload)
        req=self.call(**(self.payload|dict(prompt=PROMPT.replace(" and open it",""))))
        self.assertEqual(self.run_one(req)["state"],"done")
        self.open.assert_not_called()

    def test_sheet_addresses_and_limits(self):
        preview=sheet_preview(SOURCE.read_bytes(),1000)
        self.assertEqual(preview["worksheet"],"Report")
        self.assertIn('"B3": "240"',preview["preview"])
        self.assertIn('"C3": "306"',preview["preview"])
        self.assertFalse(preview["preview_clipped"])
        self.assertTrue(sheet_preview(SOURCE.read_bytes(),30)["preview_clipped"])
