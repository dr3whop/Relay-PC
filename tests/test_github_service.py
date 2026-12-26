"""The test helper is a real isolated Python child with no network access."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
import time
from unittest import TestCase, mock, skipUnless


def _fixture():
    def guard(event, args):
        if event.startswith("socket."):
            raise AssertionError("No socket calls in this test")
    sys.addaudithook(guard)
    if "RELAY_TEST_PRIVATE" in os.environ or not sys.flags.isolated or not sys.flags.no_site:
        raise AssertionError("Inherited an unrelated setting")
    sys.path.append(str(Path(__file__).resolve().parents[1]))
    import github_service
    import github_reader as reader

    def send(path, form, token, timeout):
        if path == reader._DEVICE:
            if form["client_id"] == "IvExampleStalled":
                time.sleep(8)
            return dict(verification_uri=reader.VERIFY, user_code="DEMO-0000", device_code="z"*40,
                        expires_in=900, interval=5)
        if path == reader._POLL:
            return dict(access_token="ghu_"+"example"*5, refresh_token="ghr_"+"unused"*5,
                        token_type="bearer", expires_in=28800, scope="")
        if path == "/user":
            return dict(login="fixture",id=42)
        if path == reader._INSTALL:
            return dict(total_count=1,installations=[dict(id=11,app_id=3,suspended_at=None,
                account={"login":"dr3whop"},repository_selection="selected",
                permissions={"issues":"read","metadata":"read"})])
        if path == "/user/installations/11/repositories?per_page=2":
            return dict(total_count=1,repositories=[dict(id=21,full_name="dr3whop/Relay-PC",has_issues=True)])
        if path in ("/repos/dr3whop/Relay-PC/issues"+reader._QUERY+"1", reader._OPEN_ISSUES+"1"):
            return [dict(number=5,title="Read only",state="open",updated_at="2026-01-02T00:00:00Z",
                         repository_url="https://api.github.com/repos/dr3whop/Relay-PC",
                         body="private body about github_reader.py")]
        raise AssertionError("Test endpoint missing")

    # The reader suite tests real interval arithmetic. Avoid wall-clock sleeps
    # here while testing communication with a separately launched process.
    begin = reader.GitHubReader._begin
    def ready(client, session):
        begin(client,session)
        session.next_poll=0
    reader.GitHubReader._begin=ready
    reader._https = send
    reader._Vault._transform = staticmethod(lambda value, protect:value)
    try:
        github_service._serve()
    except EOFError:
        return


if __name__=="__main__" and sys.argv[1:]==["--synthetic"]:
    _fixture()
    sys.exit(0)


import github_service as host
from relay import Relay
from tests.test_access import ScriptedStudio
import project_spaces


BEGIN = dict(op="begin", repository="dr3whop/Relay-PC", repositoryId=21, requestId="a"*32)


class HostTests(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, RELAY_OFFLINE="0", RELAY_ENABLE_GITHUB="1",
            RELAY_GITHUB_APP_ID="3", RELAY_GITHUB_CLIENT_ID="IvExampleFixture", RELAY_TEST_PRIVATE="unused"))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.core = Relay(self.root,ScriptedStudio())
        self.addCleanup(self.core.close)
        self.pc = self.login()
        self.service = host.GitHubService(self.core)
        self.processes = []
        self.addCleanup(self.check_closed)
        self.addCleanup(self.service.close)
        command = [sys.executable,"-I","-S","-B","-u",str(Path(__file__).resolve()),"--synthetic"]
        self.enterContext(mock.patch.object(host,"_command",return_value=command))
        launch = subprocess.Popen
        def guarded(args, **kwargs):
            self.assertEqual(args,command)
            self.assertEqual(kwargs["stderr"],subprocess.DEVNULL)
            self.assertTrue(kwargs["close_fds"])
            self.assertFalse(set(kwargs["env"])-{"WINDIR","SystemRoot","SystemDrive",
                                                "RELAY_ENABLE_GITHUB","RELAY_OFFLINE"})
            if os.name=="nt":
                self.assertTrue(kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW)
            proc = launch(args,**kwargs)
            self.processes.append(proc)
            return proc
        self.enterContext(mock.patch.object(host.subprocess,"Popen",side_effect=guarded))

    def check_closed(self):
        for process in self.processes:
            self.assertIsNotNone(process.poll())
            self.assertTrue(process.stdin.closed)
            self.assertTrue(process.stdout.closed)

    def login(self):
        return self.core.auth("desktop",self.core.login("desktop",self.core.pin)["token"])

    def call(self, op, **params):
        return self.service.dispatch(self.pc,dict(op=op, **params))

    def begin(self):
        return self.service.dispatch(self.pc,dict(BEGIN))

    def test_real_pipe_round_trip_code_visible_once_and_only_to_initiating_desktop(self):
        self.assertEqual(self.call("status"),dict(state="disconnected",appId=3))
        self.assertFalse(self.processes)
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            first = self.begin()
            cid = first["id"]
            self.assertEqual(first["state"],"pending")
            self.assertEqual(first.pop("verificationUri"),"https://github.com/login/device")
            self.assertEqual(first.pop("userCode"),"DEMO-0000")
            self.assertEqual(first,self.begin())
            self.assertEqual(first,self.call("status"))
            self.assertEqual(self.service.dispatch(self.login(),{"op":"status"})["state"],"disconnected")
            ready = self.call("poll",id=cid)
            self.assertEqual(ready["state"],"connected")
            self.assertEqual(ready["account"],"fixture")
            issues = self.call("issues",id=cid)
            self.assertEqual(issues["issues"],[dict(number=5,title="Read only",state="open",
                updated="2026-01-02T00:00:00Z",
                triage=dict(priority="quick-win", subsystems=["github"], files=["github_reader.py"]))])
            self.assertIsNotNone(issues["lastRead"])
            cleared = self.call("clear",id=cid)
            self.assertIsNone(cleared["lastRead"])
            self.assertFalse(self.core.one("SELECT 1 FROM jobs"))
            self.assertFalse(self.core.grants)
            raw = json.dumps([first,ready,issues,cleared])+repr(vars(self.service._children[self.pc["id"]]))
            for secret in ("DEMO-0000","ghu_","ghr_","z"*40,"private body","RELAY_TEST_PRIVATE"):
                self.assertNotIn(secret,raw)
            self.assertEqual(self.call("disconnect",id=cid),dict(state="disconnected",appId=3))
        self.assertEqual(output.getvalue(),"")
        self.assertEqual(len(self.processes),1)
        self.assertEqual(self.processes[0].returncode,0)
        self.check_closed()

    def test_chat_triage_prefers_the_existing_connection_and_returns_only_issue_data(self):
        identifier = self.begin()["id"]
        self.call("poll", id=identifier)
        with (mock.patch.object(self.core, "github", self.service),
              mock.patch("github_reader.public_relay_triage") as public):
            result = host.chat_triage(self.core, self.pc)
        public.assert_not_called()
        self.assertEqual(set(result), {"issues", "truncated"})
        self.assertEqual(result["issues"][0]["triage"]["files"], ["github_reader.py"])

    def test_chat_triage_reads_only_public_open_relay_issues_without_a_connection(self):
        repo_url = "https://api.github.com/repos/dr3whop/Relay-PC"
        issue = dict(number=5, title="Read only", state="open", updated_at="2026-01-02T00:00:00Z",
                     repository_url=repo_url, body="private body about github_reader.py")
        rows = [issue, dict(issue, number=6, pull_request={}), dict(issue, number=7, state="closed")]
        with (mock.patch.object(self.core, "github", None),
              mock.patch("github_reader._https", return_value=rows) as transport):
            result = host.chat_triage(self.core, self.pc)
        transport.assert_called_once_with(
            "/repos/dr3whop/Relay-PC/issues?state=open&sort=updated&direction=desc&per_page=8&page=1",
            None, None, 8)
        self.assertEqual([row["number"] for row in result["issues"]], [5])
        self.assertNotIn("body", result["issues"][0])
        self.assertFalse(result["truncated"])

    def test_disabled_invalid_configuration_offline_paired_and_expired_never_spawn(self):
        for fields in (dict(RELAY_ENABLE_GITHUB="0"),dict(RELAY_OFFLINE="1"),
                       dict(RELAY_GITHUB_APP_ID="-1"),dict(RELAY_GITHUB_CLIENT_ID="")):
            with mock.patch.dict(os.environ,fields), self.assertRaises(ValueError):
                self.begin()
        self.core.offline = True
        with self.assertRaises(ValueError):
            self.begin()
        self.core.offline = False
        self.core.sql("INSERT INTO sessions VALUES('phone','phone','paired',0,9999999999)")
        for session in (None,{},{"id":"phone"},self.pc|{"_space":"elsewhere"},self.pc|{"_version":9}):
            with self.assertRaises(ValueError):
                self.service.dispatch(session,BEGIN)
        self.core.sql("UPDATE sessions SET expires=0")
        with self.assertRaises(ValueError):
            self.service.dispatch(dict(self.pc,expires=9999999999),BEGIN)
        self.assertFalse(self.processes)

    def test_unsupported_input_and_mismatched_repository_cannot_repurpose_a_child(self):
        for fields in (dict(op="write"),dict(privileged=True),dict(offline=False),dict(repository="../wrong"),
                       dict(repositoryId=True),dict(requestId="x"),dict(redirect="https://example.invalid")):
            with self.assertRaises(ValueError):
                self.service.dispatch(self.pc,BEGIN|fields)
        self.assertFalse(self.processes)
        cid = self.begin()["id"]
        with self.assertRaises(ValueError):
            self.service.dispatch(self.pc,BEGIN|dict(repository="demo/other"))
        with self.assertRaises(ValueError):
            self.call("disconnect",id="0"*24)
        with self.assertRaises(ValueError):
            self.call("issues",id=cid)
        self.assertEqual(self.call("status")["state"],"pending")

    def test_cancel_handles_lost_pending_result_and_a_begin_that_arrives_late(self):
        self.call("cancel",requestId=BEGIN["requestId"])
        with self.assertRaises(ValueError):
            self.begin()
        self.assertFalse(self.processes)
        self.service.dispatch(self.pc,BEGIN|dict(requestId="b"*32))
        with self.assertRaises(ValueError):
            self.call("cancel",requestId="c"*32)
        self.assertEqual(self.call("cancel",requestId="b"*32)["state"],"disconnected")
        self.check_closed()

    def test_session_removal_or_selection_change_rejects_obsolete_grants(self):
        self.begin()
        project_spaces.dispatch(self.core,self.pc,dict(op="create",name="School",version=0))
        with self.assertRaises(ValueError):
            self.call("status")
        self.check_closed()
        self.pc = self.login()
        cid = self.begin()["id"]
        self.core.sql("DELETE FROM sessions WHERE id=?",self.pc["id"])
        with self.assertRaises(ValueError):
            self.call("poll",id=cid)
        self.check_closed()

    def test_recheck_before_each_provider_step_loses_authority_mid_poll(self):
        cid = self.begin()["id"]
        old = self.service._grant
        count = 0
        def grant(*args):
            nonlocal count
            count += 1
            if count==5:
                self.core.sql("UPDATE sessions SET expires=0")
            return old(*args)
        with mock.patch.object(self.service,"_grant",side_effect=grant), self.assertRaises(ValueError):
            self.call("poll",id=cid)
        self.assertEqual(count,5)
        self.check_closed()

    def test_logout_while_child_checks_permission_cannot_deadlock_or_return_code(self):
        old = self.service._grant
        check, allow = Event(), Event()
        def grant(*args):
            if self.processes:
                check.set()
                allow.wait(2)
            return old(*args)
        with mock.patch.object(self.service,"_grant",side_effect=grant), ThreadPoolExecutor(1) as executor:
            pending = executor.submit(self.begin)
            self.assertTrue(check.wait(5))
            with self.core.lock:
                allow.set()
                self.service.revoke(self.pc["id"])
                self.core.sql("DELETE FROM sessions WHERE id=?",self.pc["id"])
            with self.assertRaises(ValueError):
                pending.result(timeout=3)
        self.check_closed()

    def test_idle_expiry_ends_process_without_any_browser_poll(self):
        self.core.sql("UPDATE sessions SET expires=?",time.time()+1.4)
        self.begin()
        self.processes[0].wait(timeout=4)
        with self.service._lock:
            self.assertFalse(self.service._children)
        self.check_closed()

    def test_stalled_child_is_stopped_with_bounded_sanitized_error(self):
        with mock.patch.dict(os.environ,RELAY_GITHUB_CLIENT_ID="IvExampleStalled"), \
             mock.patch.object(host,"_TIMEOUT",0.4):
            with self.assertRaisesRegex(ValueError,"ended"):
                self.begin()
        self.check_closed()

    def test_cancel_while_signing_in_stops_helper_before_any_code_reaches_the_browser(self):
        started = Event()
        original = self.service._grant
        checks = 0
        def grant(*args):
            nonlocal checks
            checks += 1
            if checks == 3:
                started.set()
            return original(*args)
        with mock.patch.dict(os.environ,RELAY_GITHUB_CLIENT_ID="IvExampleStalled"), \
             mock.patch.object(self.service,"_grant",side_effect=grant), ThreadPoolExecutor(1) as executor:
            pending = executor.submit(self.begin)
            self.assertTrue(started.wait(5))
            self.assertEqual(self.call("cancel",requestId=BEGIN["requestId"])["state"],"disconnected")
            with self.assertRaises(ValueError):
                pending.result(timeout=3)
        self.check_closed()

    def test_app_configuration_drift_drops_existing_connection_instead_of_relabeling_it(self):
        cid = self.begin()["id"]
        self.call("poll",id=cid)
        with mock.patch.dict(os.environ,RELAY_GITHUB_APP_ID="4"):
            self.assertEqual(self.call("status"),dict(state="disconnected",appId=4))
            with self.assertRaises(ValueError):
                self.call("issues",id=cid)
        self.check_closed()

    def test_two_sign_ins_are_isolated_and_close_is_final(self):
        other = self.login()
        first = self.begin()["id"]
        second = self.service.dispatch(other,BEGIN)["id"]
        self.assertNotEqual(first,second)
        with self.assertRaises(ValueError):
            self.service.dispatch(other,dict(op="poll",id=first))
        self.service.revoke(self.pc["id"])
        self.assertEqual(self.service.dispatch(other,dict(op="status"))["id"],second)
        self.service.close()
        self.check_closed()
        with self.assertRaises(ValueError):
            self.begin()
        self.assertEqual(len(self.processes),2)

    def test_unexpected_fields_or_code_on_repeat_are_rejected(self):
        self.begin()
        for extra in (dict(access_token="invalid"),dict(userCode="DEMO-0000",verificationUri=host._VERIFY)):
            status = self.call("status")
            status.pop("appId")
            with self.assertRaises(ValueError):
                host.GitHubService._public(self.service._children[self.pc["id"]],status|extra,"status")


@skipUnless(os.name=="nt", "Requires current-user Windows DPAPI")
class NativeVaultTests(TestCase):
    def test_disposable_random_user_data_round_trip(self):
        from github_reader import _Vault
        payload = secrets.token_bytes(64)
        protected = _Vault._transform(payload,True)
        self.assertTrue(payload!=protected and _Vault._transform(protected,False)==payload)
