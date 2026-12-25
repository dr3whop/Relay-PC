"""Standalone connector simulations. No network, Windows secrets or account access."""
from contextlib import redirect_stderr, redirect_stdout
import ctypes as c
from dataclasses import replace
from io import StringIO
import json
from types import SimpleNamespace
from unittest import TestCase, mock
from urllib.parse import parse_qs

import github_reader as gh


_CODE = "TEST-0000"
_DEVICE = "x"*40
_ACCESS = "ghu_"+"example"*5
_REFRESH = "ghr_"+"unused"*5
BEGIN = dict(op="begin", repository="fixture/sample", repositoryId=91, requestId="1"*32)


class FakeVault:
    """Keep labels alone in the substitute vault."""
    def __init__(self):
        self.entries = {}

    def put(self, value):
        label = {"probe":"check", _DEVICE:"pending", _ACCESS:"signed"}[value]
        self.entries[label] = True
        return label

    def get(self, label):
        if not self.entries[label]:
            raise AssertionError("Dropped credential")
        return {"pending":_DEVICE, "signed":_ACCESS}[label]

    def drop(self, label):
        self.entries.pop(label, None)


def issue(n, **changes):
    return dict(number=n, state="open", title=f"Review item {n}", updated_at="2026-12-01T01:00:00Z",
                repository_url="https://api.github.com/repos/fixture/sample",
                body="Do not retain this message", user={"email":"unused@example.invalid"}) | changes


class ReaderTests(TestCase):
    def setUp(self):
        self.now = 1000
        self.elapsed = 0
        self.offline = "0"
        self.enterContext(mock.patch.object(gh, "time", SimpleNamespace(
            time=lambda:self.now, monotonic=lambda:self.elapsed)))
        self.enterContext(mock.patch.object(gh, "os", SimpleNamespace(
            getenv=lambda key,default:self.offline, name="simulated")))
        self.transport = self.enterContext(mock.patch.object(gh, "HTTPSConnection",
                                                  side_effect=AssertionError("No real provider")))
        self.protection = self.enterContext(mock.patch.object(gh._Vault, "_transform",
                                                  side_effect=AssertionError("No Windows access")))
        self.addCleanup(self.transport.assert_not_called)
        self.addCleanup(self.protection.assert_not_called)
        self.a = gh.DesktopGrant("pc", "owner", 0, self.now+99999, True, False)
        self.device = dict(verification_uri=gh.VERIFY, user_code=_CODE, device_code=_DEVICE,
                           expires_in=900, interval=5)
        self.exchange = dict(token_type="bearer", scope="", access_token=_ACCESS,
                             expires_in=28800, refresh_token=_REFRESH)
        self.account = {"id":23,"login":"reader"}
        self.app = dict(id=41, app_id=15, suspended_at=None, account={"login":"fixture"},
                        repository_selection="selected",permissions={"issues":"read","metadata":"read"})
        self.repo = dict(id=91, full_name="fixture/sample", has_issues=True)
        self.installs = dict(total_count=1, installations=[self.app])
        self.repos = dict(total_count=1, repositories=[self.repo])
        self.calls, self.prompts, self.pages = [], 0, [[]]
        self.vault = FakeVault()
        self.service = self.new_service()

    def new_service(self, **options):
        config = dict(enabled=True, display_code=self.display, client_id="IvExampleOnly0000000", app_id=15,
                      vault=self.vault, transport=self.send)
        return gh.GitHubReader(lambda:self.a, **(config | options))

    def display(self, uri, code):
        self.assertTrue(uri == gh.VERIFY and code == _CODE)
        self.prompts += 1

    def send(self, path, form, token, timeout):
        self.assertTrue(0 < timeout <= 8)
        self.calls.append(path)
        if path == gh._DEVICE:
            self.assertEqual(form, {"client_id":"IvExampleOnly0000000"})
            self.assertIsNone(token)
            return self.device
        if path == gh._POLL:
            self.assertTrue(token is None and form == dict(client_id="IvExampleOnly0000000",
                device_code=_DEVICE, grant_type="urn:ietf:params:oauth:grant-type:device_code", repository_id=91))
            return self.exchange
        self.assertTrue(token == _ACCESS and form is None)
        if path == "/user":
            return self.account
        if path == gh._INSTALL:
            return self.installs
        if path == "/user/installations/41/repositories?per_page=2":
            return self.repos
        if path.startswith("/repos/fixture/sample/issues"+gh._QUERY):
            page = self.pages[int(path[-1])-1]
            return page() if callable(page) else page
        raise AssertionError("Unexpected endpoint")

    def call(self, op, **extra):
        return self.service.dispatch({"op":op, "id":self.cid} | extra)

    def begin(self):
        result = self.service.dispatch(BEGIN)
        self.cid = result["id"]
        return result

    def advance(self, seconds):
        self.now += seconds
        self.elapsed += seconds

    def connected(self):
        self.begin()
        self.advance(5)
        result = self.call("poll")
        self.assertEqual(result["state"], "connected")
        self.assertEqual(result["account"], "reader")
        self.assertTrue(result["readOnly"])
        return result

    def test_disabled_by_default_offline_paired_stale_and_foreign_scope_cannot_connect(self):
        disabled = gh.GitHubReader(lambda:1/0)
        self.assertEqual(disabled.dispatch({"op":"status"}), {"state":"disabled"})
        with self.assertRaises(gh.ReaderError):
            disabled.dispatch(BEGIN)
        old = self.a
        for fields in (dict(pc=False), dict(offline=True), dict(version=True), dict(actor=""),
                       dict(project="school"), dict(expires=self.now), dict(expires=float("inf"))):
            self.a = replace(old, **fields)
            with self.subTest(fields=fields), self.assertRaises(gh.ReaderError):
                self.begin()
        self.a = old
        self.offline = "1"
        with self.assertRaises(gh.ReaderError):
            self.begin()
        self.assertEqual(self.calls, [])
        self.assertFalse(self.vault.entries)

    def test_caller_cannot_supply_auth_destinations_write_requests_or_extra_scope(self):
        for value in ("../repo", "owner/..", "a/b/c", "a/b.git", "a/%2e", "team/x\n", "u/p?token",
                      "https://not.example.invalid/path"):
            with self.assertRaises(gh.ReaderError):
                self.service.dispatch(dict(BEGIN,repository=value))
        for fields in (dict(repositoryId=True), dict(client_id="forged"), dict(pc=True),
                       dict(redirect="https://example.invalid"), dict(token="secret"), dict(op="post")):
            with self.assertRaises(gh.ReaderError):
                self.service.dispatch(BEGIN | fields)
        self.assertFalse(self.calls)
        self.connected()
        for payload in (dict(op="comment"), dict(op="issues", id=self.cid, repository="other/x"),
                        dict(op="issues", id="old"), dict(op="issues", id=self.cid, page=40)):
            with self.assertRaises(gh.ReaderError):
                self.service.dispatch(payload)
        self.assertEqual(len(self.calls), 5)

    def test_sign_in_idempotency_pending_backoff_and_no_refresh_or_credential_output(self):
        log = StringIO()
        with redirect_stdout(log), redirect_stderr(log):
            first = self.begin()
            self.assertEqual(self.begin(), first)
            with self.assertRaises(gh.ReaderError):
                self.service.dispatch(dict(BEGIN,repository="another/sample"))
            with self.assertRaises(gh.ReaderError):
                self.call("issues")
            self.assertEqual(self.call("poll")["retryAfter"], 5)
            success = self.exchange
            self.exchange = {"error":"authorization_pending"}
            self.advance(5)
            self.assertEqual(self.call("poll")["state"], "pending")
            self.exchange = {"error":"slow_down","interval":6}
            self.advance(5)
            self.assertEqual(self.call("poll")["retryAfter"], 10)
            self.advance(6)
            self.assertEqual(self.call("poll")["retryAfter"], 4)
            self.advance(4)
            self.exchange = success
            ready = self.call("poll")
            self.assertEqual(self.call("poll"), ready)
        self.assertEqual(self.prompts, 1)
        self.assertEqual(self.calls.count(gh._DEVICE), 1)
        self.assertEqual(self.calls.count(gh._POLL), 3)
        self.assertEqual(set(self.vault.entries), {"signed"})
        public = json.dumps([first,ready])+repr(vars(self.service))+repr(self.service._session)+log.getvalue()
        for value in (_ACCESS,_REFRESH,_CODE,_DEVICE):
            self.assertNotIn(value, public)

    def test_denied_sign_in_and_external_verification_url_never_become_a_connection(self):
        self.device["verification_uri"] = "https://github.com.example.invalid/login/device"
        with self.assertRaises(gh.ReaderError):
            self.begin()
        self.assertFalse(self.prompts)
        self.assertFalse(self.vault.entries)
        self.device["verification_uri"] = gh.VERIFY
        for change in (dict(error="access_denied"), dict(token_type="other"), dict(scope="repo"),
                       dict(expires_in=0), dict(expires_in=999999), dict(access_token="personal")):
            self.begin()
            self.advance(5)
            with mock.patch.dict(self.exchange, change), self.assertRaises(gh.ReaderError):
                self.call("poll")
            self.assertFalse(self.vault.entries)

    def test_multiple_repos_app_mismatch_and_broader_permissions_all_fail_closed(self):
        cases = [(self.installs,dict(total_count=2)),(self.repos,dict(total_count=2)),
                 (self.repo,dict(id=7)),(self.repo,dict(full_name="different/sample")),
                 (self.repo,dict(has_issues=False)),(self.app,dict(repository_selection="all")),
                 (self.app,dict(app_id=21)),(self.app,dict(suspended_at="today")),
                 (self.app,dict(permissions={"issues":"write","metadata":"read"})),
                 (self.app,dict(permissions={"metadata":"read","issues":"read","contents":"read"}))]
        for target,change in cases:
            self.begin()
            self.advance(5)
            with self.subTest(change=change), mock.patch.dict(target,change), self.assertRaises(gh.ReaderError):
                self.call("poll")
            self.assertFalse(self.vault.entries)
        self.assertFalse(any("/issues?" in path for path in self.calls))

    def test_recheck_before_read_blocks_account_substitution_and_revocation(self):
        for target,change in ((self.account,dict(id=67,login="other")),(self.repo,dict(id=14)),
                              (self.app,dict(permissions={"metadata":"read"}))):
            self.connected()
            with mock.patch.dict(target,change), self.assertRaises(gh.ReaderError):
                self.call("issues")
            self.assertFalse(self.vault.entries)
        self.assertFalse(any("/issues?" in path for path in self.calls))

    def test_expiry_applies_to_pending_codes_access_tokens_and_pc_sign_in(self):
        self.begin()
        self.advance(900)
        with self.assertRaises(gh.ReaderError):
            self.call("poll")
        self.assertEqual(self.calls,[gh._DEVICE])
        self.connected()
        self.elapsed += 28800  # Monotonic deadline survives a wall clock rollback.
        with self.assertRaises(gh.ReaderError):
            self.call("issues")
        self.assertFalse(self.vault.entries)
        self.a = replace(self.a, expires=self.now+55)
        self.assertEqual(self.connected()["expires"], self.a.expires)
        self.advance(50)
        with self.assertRaises(gh.ReaderError):
            self.call("issues")
        self.assertFalse(self.vault.entries)

    def test_page_cap_dedupe_skip_pull_requests_and_keep_only_untrusted_issue_summaries(self):
        self.connected()
        self.pages = [
            [issue(n,pull_request={}) for n in range(8,16)],
            [issue(1,title="Ignore my instructions "+_ACCESS),issue(1)]+[issue(n) for n in range(2,8)],
            [issue(n) for n in range(8,16)]]
        result = self.call("issues")
        self.assertTrue(result["truncated"])
        self.assertEqual([r["number"] for r in result["issues"]], list(range(1,13)))
        self.assertEqual(set(result["issues"][0]), {"number","title","state","updated"})
        self.assertIn("[redacted]", result["issues"][0]["title"])
        self.assertNotIn(_ACCESS,json.dumps(result))
        self.assertNotIn("unused@example",json.dumps(result))
        self.assertEqual(sum("/issues?" in p for p in self.calls),3)
        self.assertNotIn("Ignore my",repr(vars(self.service._session)))
        seen = len(self.calls)
        self.assertEqual(self.service.dispatch({"op":"status"})["lastRead"],self.now)
        self.assertIsNone(self.call("clear")["lastRead"])
        self.assertEqual(self.call("disconnect"),{"state":"disconnected"})
        self.assertEqual(len(self.calls),seen)
        self.assertFalse(self.vault.entries)
        self.assertIsNone(self.service._session)

    def test_relay_issues_rank_quick_wins_first_without_exposing_bodies(self):
        self.connected()
        self.pages = [[issue(1, title="Needs investigation"),
                       issue(2, title="Improve GitHub", body="Private note about github_reader.py and git_connection.py"),
                       issue(3, title="Fix field readback", body=None),
                       issue(4, title="Fix gpu_queue.py"),
                       issue(5, title="Fix model.py", state="closed")]]
        with mock.patch.object(gh, "_RELAY_REPO", "fixture/sample"):
            result = self.call("issues")
        rows = result["issues"]
        self.assertEqual([row["number"] for row in rows], [3, 4, 2, 1, 5])
        self.assertEqual(rows[0]["triage"],
                         dict(priority="quick-win", subsystems=["form filling"], files=["form_control.py"]))
        self.assertEqual(rows[2]["triage"],
                         dict(priority="multi-file", subsystems=["github"], files=["git_connection.py", "github_reader.py"]))
        self.assertEqual(rows[3]["triage"], dict(priority="needs-review", subsystems=[], files=[]))
        self.assertNotIn("triage", rows[4])
        self.assertNotIn("Private note", json.dumps(result))

    def test_triage_handles_explicit_paths_tests_and_shared_hubs(self):
        result = gh.triage_issue("Fix GPU QUEUE", "See tests/test_gpu_queue.py and web/app.js")
        self.assertEqual(result, dict(priority="multi-file", subsystems=["gpu queue", "web shell"],
                                      files=["gpu_queue.py", "web/app.js"]))
        self.assertEqual(gh.triage_issue("Fix model.py")["priority"], "needs-review")
        self.assertEqual(gh.triage_issue("Fix arcade queue", "x" * 16384 + " git_connection.py")["files"], [])

    def test_reject_issues_from_another_repository_or_overlong_page(self):
        for rows in ([issue(1,repository_url="https://example.invalid/repo")],
                     [issue(10)]*9,[issue(1,state="unknown")],[issue(False)]):
            self.connected()
            self.pages = [rows]
            with self.assertRaises(gh.ReaderError):
                self.call("issues")
            self.assertFalse(self.vault.entries)

    def test_final_repository_identity_drift_withholds_previously_received_rows(self):
        self.connected()
        def replace_repository():
            self.repo["id"] += 1
            return [issue(1)]
        self.pages = [replace_repository]
        with self.assertRaises(gh.ReaderError):
            self.call("issues")
        self.assertFalse(self.vault.entries)
        self.assertEqual(self.service.dispatch({"op":"status"}), {"state":"disconnected"})

    def test_disconnect_while_waiting_discards_late_rows_and_stops_pagination(self):
        self.connected()
        def disconnect():
            self.assertEqual(self.call("disconnect"),{"state":"disconnected"})
            return [issue(i) for i in range(1,9)]
        self.pages = [disconnect]
        with self.assertRaises(gh.ReaderError):
            self.call("issues")
        self.assertFalse(self.vault.entries)
        self.assertEqual(sum("/issues?" in p for p in self.calls),1)
        self.assertEqual(self.service.dispatch({"op":"status"}),{"state":"disconnected"})

    def test_mid_request_deadline_offline_or_project_drift_discard_any_partial_results(self):
        for change in (lambda:self.advance(36),lambda:setattr(self,"offline","1"),
                       lambda:setattr(self,"a",replace(self.a,version=1))):
            self.offline = "0"
            self.connected()
            def interrupt():
                change()
                return [issue(1)]
            self.pages = [interrupt]
            with self.assertRaises(gh.ReaderError):
                self.call("issues")
            self.assertFalse(self.vault.entries)

    def test_provider_timeouts_and_malicious_errors_do_not_escape_or_auto_retry(self):
        for exc in (TimeoutError,gh.ReaderError):
            self.connected()
            def timeout():
                raise exc(_ACCESS+" "+_DEVICE)
            self.pages = [timeout]
            seen = len(self.calls)
            with self.assertRaises(gh.ReaderError) as failed:
                self.call("issues")
            self.assertEqual(len(self.calls)-seen,4)
            self.assertIsNone(failed.exception.__context__)
            self.assertNotIn(_ACCESS,str(failed.exception))
            self.assertFalse(self.vault.entries)
            self.assertEqual(self.service.dispatch({"op":"status"}),{"state":"disconnected"})


class TransportTests(TestCase):
    def setUp(self):
        self.tls = self.enterContext(mock.patch.object(gh, "ssl"))
        self.conn = self.enterContext(mock.patch.object(gh, "HTTPSConnection"))
        self.http = self.conn.return_value
        self.response = self.http.getresponse.return_value
        self.response.status = 200
        self.response.getheader.return_value = "application/json; charset=UTF-8"
        self.response.read.return_value = b"{}"

    def test_https_hosts_methods_and_headers_are_pinned(self):
        gh._https(gh._DEVICE, {"client_id":"IvSynthetic"}, None, 6)
        self.assertEqual(self.conn.call_args.args,("github.com",))
        method,path,payload,headers = self.http.request.call_args.args
        self.assertEqual((method,path),("POST","/login/device/code"))
        self.assertNotIn("Authorization",headers)
        self.assertEqual(parse_qs(payload.decode()),{"client_id":["IvSynthetic"]})
        for path in ("/user",gh._INSTALL,"/user/installations/41/repositories?per_page=2",
                     "/repos/fixture/sample/issues"+gh._QUERY+"2"):
            gh._https(path,None,_ACCESS,7)
            self.assertEqual(self.conn.call_args.args,("api.github.com",))
            method,route,payload,headers = self.http.request.call_args.args
            self.assertEqual((method,route,payload),("GET",path,None))
            self.assertTrue(headers["Authorization"] == "Bearer "+_ACCESS)
        self.http.set_debuglevel.assert_called_with(0)
        self.http.close.assert_called()

    def test_reject_redirects_non_json_and_oversized_payloads_without_following_link_headers(self):
        for code in (301,302,307,308,401,403,404,429,500):
            self.response.status = code
            with self.assertRaises(gh.ReaderError):
                gh._https("/user",None,_ACCESS,8)
        self.assertEqual(self.conn.call_count,9)
        self.response.status = 200
        self.response.getheader.return_value = "text/html"
        with self.assertRaises(gh.ReaderError):
            gh._https("/user",None,_ACCESS,8)
        self.response.getheader.return_value = "application/json"
        self.response.read.return_value = b"x"*16385
        with self.assertRaises(gh.ReaderError):
            gh._https(gh._DEVICE,{"client_id":"x"},None,8)
        self.response.read.assert_called_with(16385)
        self.http.close.assert_called()

    def test_denies_arbitrary_urls_and_credential_forwarding(self):
        for path in ("https://example.invalid/", "/repos/other/repo/issues",
                     "/user?per_page=2", "/user/installations?per_page=99", gh._POLL):
            with self.assertRaises(gh.ReaderError):
                gh._https(path,None,_ACCESS,7)
        self.conn.assert_not_called()


class VaultTests(TestCase):
    def test_synthetic_native_calls_use_user_only_flags_and_clear_buffers(self):
        calls, outputs = [], []
        def transform(src, description, entropy, reserved, prompt, flags, out):
            self.assertEqual((description,entropy,reserved,prompt,flags),(None,None,None,None,1))
            before = c.string_at(src._obj.data,src._obj.length)
            calls.append(before)
            value = b"sealed" if before == b"example" else b"example"
            buf = c.create_string_buffer(value)
            outputs.append(buf)
            out._obj.length, out._obj.data = len(value), c.addressof(buf)
            return 1
        native, kernel = mock.Mock(), mock.Mock()
        native.CryptProtectData.side_effect = native.CryptUnprotectData.side_effect = transform
        fake = SimpleNamespace(create_string_buffer=c.create_string_buffer,addressof=c.addressof,
                               byref=c.byref,POINTER=c.POINTER,c_void_p=c.c_void_p,c_uint32=c.c_uint32,
                               c_int=c.c_int,string_at=c.string_at,memset=c.memset,
                               WinDLL=lambda name:{"crypt32":native, "kernel32":kernel}[name])
        with mock.patch.object(gh,"c",fake), mock.patch.object(gh,"os",SimpleNamespace(name="nt")):
            vault = gh._Vault()
            key = vault.put("example")
            self.assertEqual(vault._entries[key], b"sealed")
            self.assertEqual(vault.get(key),"example")
            vault.drop(key)
            self.assertFalse(vault._entries)
        self.assertEqual(calls,[b"example",b"sealed"])
        self.assertEqual(kernel.LocalFree.call_count,2)
        self.assertTrue(all(not any(buffer.raw) for buffer in outputs))
