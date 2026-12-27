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
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve(strict=True)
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
        with self.assertRaises(ValueError):
            check._validated("first",complete,voice=True)
        check._validated("first",dict(complete,dictation=True),voice=True)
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
        nonce="0123456789abcdef"
        request=self.root/f"owner-{nonce}.request"
        request.write_text(json.dumps([nonce,2345]),encoding="ascii")
        self.box.wait.side_effect=[None,0]
        self.box.contains.return_value=False
        with mock.patch("tools.offline_engine.windows_listener",return_value=123):
            with self.assertRaisesRegex(ValueError,"outside"):
                self.original_run(self.box,["abc"],self.trace,3)
        self.assertFalse(request.with_suffix(".answer").exists())

    def test_listener_handshakes_never_reuse_paths_held_from_an_earlier_run(self):
        with mock.patch("tools.offline_engine.windows_listener",side_effect=[123,124]) as lookup:
            self.box.contains.return_value=True
            with self.subTest(phase="first"):
                nonce="a"*16
                first=self.root/f"owner-{nonce}.request"
                first.write_text(json.dumps([nonce,2345]),encoding="ascii")
                self.box.wait.side_effect=[None,None,0]
                self.original_run(self.box,["abc"],self.trace,3)
            with first.open("rb"),first.with_suffix(".answer").open("rb"):
                nonce="b"*16
                second=self.root/f"owner-{nonce}.request"
                second.write_text(json.dumps([nonce,2346]),encoding="ascii")
                self.box.wait.side_effect=[None,None,0]
                self.original_run(self.box,["abc"],self.trace,3)
            self.assertEqual(lookup.call_args_list,[mock.call(2345),mock.call(2346)])
            self.assertEqual(json.loads(second.with_suffix(".answer").read_text()),[nonce,124])

    def test_listener_rejects_wrong_challenge_before_inspecting_any_port(self):
        request=self.root/("owner-"+"a"*16+".request")
        request.write_text(json.dumps(["b"*16,2345]),encoding="ascii")
        self.box.wait.side_effect=[None,0]
        with mock.patch("tools.offline_engine.windows_listener") as lookup:
            with self.assertRaisesRegex(ValueError,"Mismatched"):
                self.original_run(self.box,["abc"],self.trace,3)
            lookup.assert_not_called()

    def test_only_short_permission_failures_on_observer_files_are_retryable(self):
        from tools.offline_engine import _exchange_file
        read=mock.Mock(side_effect=[PermissionError(), PermissionError(), "bytes"])
        self.assertEqual(_exchange_file(read, "ascii"), "bytes")
        self.assertEqual(read.call_args_list, [mock.call("ascii")]*3)
        denied=mock.Mock(side_effect=PermissionError())
        with self.assertRaises(PermissionError):
            _exchange_file(denied)
        self.assertEqual(denied.call_count,8)
        other=mock.Mock(side_effect=FileNotFoundError())
        with self.assertRaises(FileNotFoundError):
            _exchange_file(other)
        other.assert_called_once()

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
