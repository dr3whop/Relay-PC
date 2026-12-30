"""The Lab retains measured synthetic receipts and isolates device permissions."""
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from starlette.testclient import TestClient

from model import ORA
import performance_lab as lab
import relay
from tests.test_access import ScriptedStudio


def receipt(**changes):
    base=dict(scenario="routes",fixture="sample",model=ORA,system="Windows",gpu=["GPU"],drivers=["1"],
              config={"context_length":8192,"flash_attention":False},completed=100,queueMs=0,samples=3,
              peakVramMiB=4300,peakCpuPercent=None,peakRamPercent=None,peakTempC=None,peakPowerW=None,
              metrics={"medianMs":2000,"p95Ms":3500,"samples":28,"passed":28,"total":28,
                       "chainsPassed":8,"chainsTotal":8})
    return base | changes


class PerformanceLabTests(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.core=relay.Relay(self.root,ScriptedStudio())
        self.addCleanup(lambda:self.core.close())
        self.token=self.core.login("desktop",self.core.pin)["token"]
        self.session=self.core.auth("desktop",self.token)

    def test_p95_keeps_outliers_and_unavailable_is_not_zero(self):
        self.assertIsNone(lab.percentile([]))
        self.assertEqual(lab.percentile([1]*18+[27,100]),27)
        self.assertEqual(lab.percentile([1]*17+[27,100]),100)
        self.assertEqual(lab._telemetry([])["samples"],0)
        self.assertIsNone(lab._telemetry([])["peakVramMiB"])
        self.assertIsNone(lab._number("N/A"))

    def test_compatibility_checks_fixture_and_quality_before_speedup(self):
        good=receipt(config={"context_length":8192,"flash_attention":True},
                     metrics=receipt()["metrics"] | {"p95Ms":3000})
        self.assertEqual(lab.compare(receipt(),good)["speedup"],1.167)
        self.assertTrue(lab.compatible_profiles(receipt(),good))
        self.assertIsNone(lab.compare(receipt(),good | {"fixture":"unmatched"}))
        self.assertIsNone(lab.compare(receipt(),good | {"drivers":["2"]}))
        self.assertIsNone(lab.compare(receipt(),good | {"metrics":good["metrics"] | {"passed":27}}))
        self.assertFalse(lab.compatible_profiles(receipt(),good | {"config":{"context_length":4096}}))

    def test_four_live_selector_invocations_preserve_all_routes_and_chains(self):
        route={"cases":[{"milliseconds":1,"expected":[],"outcome":"match"} for _ in range(5)]+
                        [{"milliseconds":90,"expected":["a","b"],"outcome":"match"} for _ in range(2)]}
        with mock.patch("self_test_runner.replay_routes",return_value=route) as replay:
            _,result=lab.route_sample(mock.Mock(),lambda:False)
        self.assertEqual(replay.call_count,4)
        self.assertEqual((result["passed"],result["chainsPassed"],result["p95Ms"]),(28,8,90))

    def test_cancellation_busy_foreground_and_restart_leave_incomplete_receipts(self):
        runner=self.core.performance_lab
        runner.save("queued","routes")
        with self.core.gpu.reserve("foreground","existing work"):
            runner.run(dict(self.session,_version=0),"routes",lab.monotonic(),lambda:False)
        self.assertEqual(runner.read()["state"],"cancelled")
        self.assertEqual(runner.read()["runs"],[])
        runner.save("running","routes")
        self.core.close()
        self.core=relay.Relay(self.root,ScriptedStudio())
        self.assertEqual(self.core.performance_lab.read()["state"],"interrupted")

    def test_receipt_has_metrics_without_prompt_or_private_files(self):
        expected={"medianMs":1,"p95Ms":2,"samples":28,"passed":28,"total":28}
        self.core.studio.primary_model=ORA
        self.core.studio.primary_profile={}
        self.core.studio.hardware_limits=None
        self.core.studio.token=""
        self.core.studio.loaded_instances=lambda:{ORA:{"model":ORA,"context_length":8192}}
        with (mock.patch.object(lab,"samples",return_value=nullcontext([])),
              mock.patch.object(lab,"_runtime",return_value={"python":"fixture","lmStudioCli":None}),
              mock.patch.object(lab,"route_sample",return_value=("test fixture",expected))):
            self.core.performance_lab.run(dict(self.session,_version=0),"routes",lab.monotonic(),lambda:False)
        report=self.core.performance_lab.read()
        self.assertEqual(report["state"],"complete")
        saved,=report["runs"]
        self.assertEqual(saved["metrics"],expected)
        self.assertEqual(saved["config"],{"context_length":8192})
        self.assertNotIn(str(self.root),str(saved))
        self.assertIsNone(saved["peakVramMiB"])

    def test_profile_reverts_when_target_settings_cannot_be_verified(self):
        baseline=receipt()
        proposal=receipt(config={"context_length":8192,"flash_attention":True},
                         metrics=receipt()["metrics"] | {"p95Ms":2500})
        self.core.performance_lab.save("complete","routes",baseline)
        self.core.performance_lab.save("complete","routes",proposal)
        studio=self.core.studio
        studio.active=None
        studio.primary_model=ORA
        studio.manage_ora=False
        original={"model":ORA,**baseline["config"]}
        studio.loaded_instances=lambda:{ORA:original}
        with (mock.patch.object(lab,"Studio",ScriptedStudio),
              mock.patch.object(lab,"_replace",side_effect=[ValueError("fixture"),None]) as restore):
            with self.assertRaisesRegex(ValueError,"previous profile was restored"):
                self.core.performance_lab.dispatch(self.session,True,"owner",{"op":"apply"})
        self.assertEqual(restore.call_args.args[1],original)
        self.assertFalse(self.core.pref(lab._RESTORE))

    def test_read_only_grant_never_includes_platform_config_or_control(self):
        with TestClient(relay.make_app(self.core),base_url=relay.LOCAL,client=("127.0.0.1",5000)) as client:
            pc={"X-Relay":"1","Origin":relay.LOCAL,"Authorization":"Bearer "+self.token}
            origin="https://performance.fixture.ts.net"
            phone={"X-Relay":"1","Origin":origin,"Tailscale-User-Login":"fixture@example.test"}
            code=client.post("/api/pair",headers=pc,json={"origin":origin}).json()["code"]
            token=client.post("/api/login",headers=phone,json={"code":code}).json()["token"]
            phone["Authorization"]="Bearer "+token
            device,=client.post("/api/home",headers=pc,json={}).json()["devices"]
            url="/api/performance-lab"
            self.core.performance_lab.save("complete","routes",receipt())
            self.assertEqual(client.post(url,headers=phone,json={"op":"status"}).status_code,400)
            self.assertEqual(client.post(url,headers=pc,json={"op":"share","id":device["id"]}).status_code,200)
            viewed=client.post(url,headers=phone,json={"op":"status"}).json()
            self.assertFalse(viewed["manage"])
            self.assertEqual(set(viewed["recent"]),{"scenario","completed","metrics"})
            self.assertEqual(client.post(url,headers=phone,json={"op":"run","scenario":"routes"}).status_code,400)
            self.assertEqual(client.post(url,headers=pc,json={"op":"unshare","id":device["id"]}).status_code,200)
            self.assertEqual(client.post(url,headers=phone,json={"op":"status"}).status_code,400)
