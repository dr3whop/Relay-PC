"""Exercise audit failure paths without starting a real trace or native process."""
import json
import os
from pathlib import Path
import tempfile
from unittest import TestCase, mock

from tools import disconnected as check
from tools import offline_workload as child


class OfflineTrialTests(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.box=mock.Mock(root=self.root,job=13)
        self.enterContext(mock.patch.object(check,"isolated")).return_value.__enter__.return_value=self.box
        self.enterContext(mock.patch.object(check,"_interpreter",return_value=self.root/"python"))
        self.enterContext(mock.patch.object(check,"_stage",return_value="synthetic"))
        self.enterContext(mock.patch.object(check.time,"sleep"))
        self.trace=self.enterContext(mock.patch.object(check,"NetworkTrace")).return_value
        self.trace.__enter__.return_value=self.trace
        self.launch=self.enterContext(mock.patch.object(check,"_run"))
        self.control=dict(status="FAIL",loopback=1,external=1,dns=0,lost=0,issues=[])

    def test_calibration_must_observe_one_blocked_and_one_local_attempt(self):
        self.trace.report.return_value=self.control
        self.assertTrue(check._control())
        for change in ({"external":0},{"external":2},{"loopback":0},{"dns":1},{"lost":1},{"issues":["gap"]}):
            self.trace.report.return_value=self.control | change
            with self.assertRaisesRegex(ValueError,"control"):
                check._control()

    def test_reject_incomplete_workload_or_extra_report_data(self):
        complete=dict.fromkeys(check.REQUIRED,True)
        self.assertEqual(check._validated("first",complete),complete)
        for bad in (None,{},complete,complete | {"prior_outputs":False},
                    complete | {"prior_outputs":True,"unrelated":"anything"}):
            with self.assertRaisesRegex(ValueError,"missing"):
                check._validated("restart",bad)

    def test_attempt_is_retained_even_if_runtime_exits_early(self):
        self.launch.side_effect=[None,ValueError("synthetic runtime error")]
        self.trace.report.return_value=self.control
        report={}
        with self.assertRaisesRegex(ValueError,"synthetic runtime"):
            check.run(self.root,report)
        self.assertEqual(report["status"],"FAIL")
        self.assertEqual(report["network"]["external"],1)
        self.assertNotIn("synthetic runtime",str(report))

    def test_no_credentials_proxies_or_provider_files_inherited(self):
        with mock.patch.dict(os.environ,{"SystemRoot":str(self.root),"HTTP_PROXY":"other",
                                         "LM_API_TOKEN":"sample","RELAY_LM_PORT":"8888"}):
            env=check._environment(self.root)
        self.assertFalse({"HTTP_PROXY","LM_API_TOKEN","RELAY_LM_PORT"} & env.keys())
        self.assertEqual(env["RELAY_BUNDLE"],self.root/"kit")
        self.assertEqual(env["RELAY_OFFLINE"],"1")
        self.assertEqual(env["USERPROFILE"],self.root)

    def test_host_must_never_attest_a_listener_outside_the_job(self):
        (self.root/"owner.request").write_text(json.dumps(["nonce",2345]),encoding="ascii")
        self.box.wait.side_effect=[None,0]
        self.box.contains.return_value=False
        with mock.patch("tools.offline_engine.windows_listener",return_value=123):
            with self.assertRaisesRegex(ValueError,"outside"):
                self.original_run(self.box,["abc"],self.trace,3)
        self.assertFalse((self.root/"owner.answer").exists())

    def test_workload_rejects_running_from_a_normal_checkout(self):
        with mock.patch.dict(os.environ,RELAY_OFFLINE="1"):
            with self.assertRaises(ValueError):
                child.check_isolation()

    def test_sandbox_pin_keeps_all_normal_child_checks_and_rejects_siblings(self):
        import workspace_files
        pinned=self.root/"sandbox"
        target=pinned/"files"
        target.mkdir(parents=True)
        with workspace_files._folder(target,pinned_root=pinned) as path:
            self.assertEqual(path,target)
        with self.assertRaisesRegex(ValueError,"outside"):
            with workspace_files._folder(self.root,pinned_root=pinned):
                self.fail("Path outside test root accepted")
        with self.assertRaisesRegex(ValueError,"local path"):
            with workspace_files._folder(target/"..",pinned_root=pinned):
                self.fail("Parent traversal accepted")

    original_run=staticmethod(check._run)
