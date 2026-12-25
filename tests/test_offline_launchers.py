"""In-memory HTTP responses and isolated launcher copies. No real model or pairing."""
import asyncio
import http.client
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock
from contextlib import redirect_stdout
from io import StringIO
import json

import phone_check
from relay import LOCAL, PhoneSetup, make_app


ROOT = Path(__file__).resolve().parents[1]


async def get_headers(offline, *, path="/", host=LOCAL[7:], extra=()):
    app = make_app(mock.Mock(offline=offline))
    messages = []
    async def receive():
        return {"type":"http.request", "body":b""}
    async def send(message):
        messages.append(message)
    await app({"type":"http", "method":"GET", "path":path, "scheme":"http",
               "query_string":b"", "headers":[(b"host",host.encode()),*extra]}, receive, send)
    return dict(messages[0]["headers"])


class LauncherProfileTests(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, RELAY_OFFLINE="0"))

    def test_mode_is_only_advertised_on_direct_local_index(self):
        header = b"x-relay-mode"
        for offline in (True,False):
            expected = b"offline" if offline else b"online"
            self.assertEqual(asyncio.run(get_headers(offline))[header], expected)
            self.assertNotIn(header, asyncio.run(get_headers(offline, path="/app.js")))
            self.assertNotIn(header, asyncio.run(get_headers(offline, host="other.invalid")))
            for proxy in (b"x-forwarded-for", b"tailscale-user-login"):
                self.assertNotIn(header, asyncio.run(get_headers(offline, extra=[(proxy,b"test")])))

    def test_active_server_keeps_assets_together_until_restart(self):
        app = make_app(mock.Mock(offline=True))
        original = (ROOT/"web"/"app.js").read_bytes()
        messages = []
        async def receive():
            return {"type":"http.request","body":b""}
        async def send(message):
            messages.append(message)
        with mock.patch.object(Path,"read_bytes",return_value=b"new incompatible client"):
            asyncio.run(app({"type":"http","method":"GET","path":"/app.js","scheme":"http",
                             "query_string":b"","headers":[(b"host",LOCAL[7:].encode())]},receive,send))
        self.assertEqual(messages[0]["status"],200)
        self.assertEqual(messages[1]["body"],original)

    def test_probe_checks_response_body_status_and_explicit_header(self):
        with mock.patch("phone_check.http.client.HTTPConnection") as server:
            conn = server.return_value
            response = conn.getresponse.return_value
            for status, mode, html, result in (
                    (200,"online",b"<title>Relay server", "online"),
                    (200,"offline",b"<title>Relay server", "offline"),
                    (200,None,b"<title>Relay legacy", "unknown"),
                    (200,"other",b"<title>Relay server", "unknown"),
                    (302,"online",b"<title>Relay redirect", "unknown"),
                    (200,"online",b"<title>Another app", "unknown")):
                response.status = status
                response.getheader.return_value = mode
                response.read.return_value = html
                self.assertEqual(phone_check.running_mode(), result)
                server.assert_called_with("127.0.0.1",8765,timeout=4)
                conn.request.assert_called_with("GET","/")
                response.getheader.assert_called_with("X-Relay-Mode")
            self.assertEqual(conn.close.call_count, 6)

    def test_absent_server_is_distinct_from_timeout_and_invalid_response(self):
        with mock.patch("phone_check.http.client.HTTPConnection") as server:
            conn = server.return_value
            conn.connect.side_effect = ConnectionRefusedError()
            self.assertEqual(phone_check.running_mode(), "absent")
            conn.connect.side_effect = TimeoutError()
            self.assertEqual(phone_check.running_mode(), "unknown")
            conn.connect.side_effect = None
            conn.getresponse.side_effect = http.client.BadStatusLine("invalid")
            self.assertEqual(phone_check.running_mode(), "unknown")
            self.assertEqual(conn.close.call_count, 3)

    def test_only_normal_mode_can_start_phone_or_reconnect_model(self):
        with (mock.patch.object(phone_check, "running_mode") as mode,
              mock.patch.object(phone_check, "serve_phone") as serve):
            for args in ([], ["--before-model"], ["--phone"]):
                mode.return_value = "online"
                self.assertIsNone(phone_check.main(args))
                for value in ("offline","unknown"):
                    mode.return_value = value
                    with self.assertRaises(SystemExit):
                        phone_check.main(args)
            mode.return_value = "absent"
            self.assertIsNone(phone_check.main(["--before-model"]))
            with self.assertRaises(SystemExit):
                phone_check.main(["--phone"])
            mode.reset_mock()
            with mock.patch.dict(os.environ, RELAY_OFFLINE="1"):
                with self.assertRaises(SystemExit):
                    phone_check.main([])
            mode.assert_not_called()
            serve.assert_called_once_with()

    def test_windows_lan_diagnostics_keep_only_valid_private_ipv4(self):
        with mock.patch.object(phone_check, "command_output", return_value=(
                "192.168.1.2\n172.20.1.2\n192.168.1.2\n10.88.2.1\n10.0.0.999\n"
                "127.0.0.1\n169.254.2.1\n100.70.58.11\n2001:db8::3\n")):
            self.assertEqual(phone_check.lan_addresses(Path("Windows/System32")),
                             ["10.88.2.1", "172.20.1.2", "192.168.1.2"])

    def test_phone_urls_return_private_https_and_all_lan_diagnostics(self):
        system32 = Path("Windows/System32")
        status = {"BackendState": "Running", "Self": {
            "DNSName": "RELAY.Example.TS.NET.", "TailscaleIPs": ["100.64.1.2"]}}
        with (mock.patch.object(phone_check, "lan_addresses",
                                return_value=["192.168.1.2", "192.168.1.10"]) as lan,
              mock.patch.object(phone_check, "command_output", return_value=json.dumps(status))):
            urls, ips, error = phone_check.phone_urls(system32, "tailscale.exe")

        lan.assert_called_once_with(system32)
        self.assertEqual(urls, {"tailscale": "https://relay.example.ts.net/",
                                "lan": ("http://192.168.1.2:8765/", "http://192.168.1.10:8765/")})
        self.assertEqual(ips, ["100.64.1.2"])
        self.assertIsNone(error)

    def test_phone_urls_keep_lan_diagnostics_without_a_valid_tailnet(self):
        with (mock.patch.object(phone_check, "lan_addresses", return_value=["192.168.1.2"]),
              mock.patch.object(phone_check, "command_output") as read):
            for executable, status in (
                    (None, None),
                    ("tailscale.exe", {"BackendState": "Stopped"}),
                    ("tailscale.exe", {"BackendState": "Running", "Self": {"DNSName": 123}}),
                    ("tailscale.exe", {"BackendState": "Running", "Self": {"DNSName": "outside.example"}}),
            ):
                with self.subTest(executable=executable, status=status):
                    read.return_value = json.dumps(status)
                    urls, ips, error = phone_check.phone_urls(Path("Windows/System32"), executable)
                    self.assertIsNone(urls["tailscale"])
                    self.assertEqual(urls["lan"], ("http://192.168.1.2:8765/",))
                    self.assertEqual(ips, ())
                    self.assertTrue(error)

    def test_phone_prints_private_setup_link_and_serves_only_loopback(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        install = root / "Programs" / "Tailscale" / "tailscale.exe"
        install.parent.mkdir(parents=True)
        install.touch()
        self.enterContext(mock.patch.dict(os.environ, SystemRoot=str(root), ProgramFiles=str(root / "Programs")))
        self.enterContext(mock.patch.object(phone_check, "lan_addresses", return_value=["192.168.0.42"]))
        status = {"BackendState": "Running", "Self": {
            "DNSName": "relay.test-tailnet.ts.net.", "TailscaleIPs": ["100.64.1.2", "fd7a:115c:a1e0::1"]}}
        output = self.enterContext(redirect_stdout(StringIO()))
        browser = self.enterContext(mock.patch.object(phone_check.webbrowser, "open"))
        with (mock.patch.object(phone_check, "command_output", return_value=json.dumps(status)) as read,
              mock.patch.object(phone_check.subprocess, "run",
                                return_value=mock.Mock(returncode=0)) as run):
            phone_check.serve_phone()
            read.assert_called_once_with([str(install), "status", "--json"])
            run.assert_called_once_with([str(install), "serve", "http://127.0.0.1:8765"],
                                         cwd=root / "System32")
            for state, name in (("Stopped", "relay.test-tailnet.ts.net."),
                                ("Running", "relay.example.com.")):
                status["BackendState"] = state
                status["Self"]["DNSName"] = name
                read.return_value = json.dumps(status)
                with self.assertRaises(SystemExit):
                    phone_check.serve_phone()
            self.assertEqual(run.call_count, 1)
        browser.assert_called_once_with("http://127.0.0.1:8765/#phone=relay.test-tailnet.ts.net", new=2)
        self.assertIn("LAN URLs (diagnostic only): http://192.168.0.42:8765/", output.getvalue())
        self.assertIn("Tailscale IP: 100.64.1.2", output.getvalue())
        self.assertIn("https://relay.test-tailnet.ts.net/", output.getvalue())
        self.assertIn("http://127.0.0.1:8765/#phone=relay.test-tailnet.ts.net", output.getvalue())

    def test_phone_auto_setup_requires_online_loopback_and_local_session(self):
        core = mock.Mock(offline=False, improvements=None)
        core.auth.side_effect = lambda scope, token: {"id": "pc"} if (scope, token) == ("desktop", "pc") else {}

        async def request(*, client="127.0.0.1", **overrides):
            headers = {"host": LOCAL[7:], "origin": LOCAL, "x-relay": "1",
                       "authorization": "Bearer pc", "content-type": "application/json", **overrides}
            messages = []

            async def receive():
                return {"type": "http.request", "body": b'{"start":true}'}

            async def send(message):
                messages.append(message)

            await app({"type": "http", "method": "POST", "path": "/api/system/phone-setup",
                       "scheme": "http", "query_string": b"", "client": (client, 12345),
                       "headers": [(k.encode(), v.encode()) for k, v in headers.items()]}, receive, send)
            return messages[0]["status"], json.loads(messages[1]["body"])

        with mock.patch.object(PhoneSetup, "run"), mock.patch.object(PhoneSetup, "request") as setup:
            app = make_app(core)
            for options in ({"client": "192.0.2.1"}, {"tailscale-user-login": "paired"},
                            {"origin": "https://outside.example"}, {"x-forwarded-for": "192.0.2.1"}):
                self.assertEqual(asyncio.run(request(**options))[0], 403)
            self.assertEqual(asyncio.run(request(authorization="Bearer paired"))[0], 401)
            core.offline = True
            self.assertEqual(asyncio.run(request())[0], 403)
            setup.assert_not_called()
            core.offline = False
            setup.return_value = {"state": "starting"}
            self.assertEqual(asyncio.run(request()), (200, {"state": "starting"}))
            setup.assert_called_once_with(True)

    def test_phone_auto_setup_reads_approval_then_confirms_private_proxy(self):
        setup = PhoneSetup()
        origin = "https://relay.example.ts.net"
        host = "relay.example.ts.net:443"
        node = {"BackendState": "Running", "Self": {"DNSName": "Relay.Example.TS.Net."}}
        config = {"TCP": {"443": {"HTTPS": True}}, "Web": {host: {"Handlers": {"/": {"Proxy": LOCAL}}}}}
        approval = "https://login.tailscale.com/f/serve?node=sample"
        process = mock.MagicMock()
        process.__enter__.return_value = process
        process.wait.return_value = 0

        def output():
            yield "https://tailscale.com.evil.example/serve\n"
            self.assertEqual(setup.request(False), {"state": "idle"})
            yield f"Open {approval}\n"
            self.assertEqual(setup.request(True), {"state": "approval", "approval": approval})

        process.stdout = output()
        with (mock.patch("relay.os", SimpleNamespace(environ=os.environ, name="nt")),
              mock.patch.object(Path, "is_file", return_value=True),
              mock.patch("relay.subprocess.CREATE_NO_WINDOW", 0, create=True),
              mock.patch("relay.subprocess.run") as run,
              mock.patch("relay.subprocess.Popen", return_value=process) as launch):
            run.side_effect = [mock.Mock(stdout=json.dumps(value)) for value in (node, {}, config)]
            setup.run()
            self.assertEqual(setup.request(False), {"state": "ready", "origin": origin})
            self.assertEqual(launch.call_args.args[0][1:], ["serve", "--bg", LOCAL])
            launch.reset_mock()
            run.side_effect = [mock.Mock(stdout=json.dumps(value)) for value in (node, {"Foreground": {"phone": config}})]
            setup.run()
            self.assertEqual(setup.request(False), {"state": "ready", "origin": origin})
            run.side_effect = [mock.Mock(stdout=json.dumps(value)) for value in (node, {**config, "AllowFunnel": {host: True}})]
            setup.run()
            self.assertEqual(setup.request(False)["state"], "failed")
            launch.assert_not_called()
            approved = {"Self": {"CapMap": {"https": None}}}
            run.side_effect = [mock.Mock(stdout=json.dumps(value))
                               for value in (node, {}, {}, approved, {}, config)]
            with mock.patch.object(setup, "enable", side_effect=(approval, None)) as enable:
                setup.run()
            self.assertEqual(enable.call_count, 2)
            self.assertEqual(setup.request(False), {"state": "ready", "origin": origin})

    def test_windows_launchers_obey_the_check_before_starting_helpers(self):
        if os.name != "nt":
            self.skipTest("Requires the Windows batch launcher")
        root = Path(self.enterContext(TemporaryDirectory()))
        # Replace only the interpreter location. Neither LMS nor Tailscale exists
        # under the temporary roots and the probe only prints its arguments.
        (root / "phone_check.py").write_text(
            "import sys\nprint('probe', *sys.argv[1:])\nsys.exit(1)\n", encoding="utf-8")
        for name in ("Phone.cmd","Start with Qwen.cmd"):
            template = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn(r".venv\Scripts\python.exe",template)
            launch = root / name
            launch.write_text(template.replace(r".venv\Scripts\python.exe",sys.executable),
                              encoding="utf-8")
            env = dict(os.environ, USERPROFILE=str(root), ProgramFiles=str(root),
                       RELAY_NO_BROWSER="1", RELAY_OFFLINE="0")
            run = subprocess.run([str(launch)],cwd=root,env=env,input="\n",capture_output=True,
                                 timeout=15,text=True,creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(run.returncode,1,run.stdout)
            self.assertIn("probe --before-model" if name.startswith("Start") else "probe --phone", run.stdout)
            self.assertNotIn("Tailscale",run.stdout)
            self.assertNotIn("LM Studio",run.stdout)
            self.assertNotIn("Could not start Qwen",run.stdout)
            if name=="Phone.cmd":
                env["RELAY_OFFLINE"]="1"
                run = subprocess.run([str(launch)],cwd=root,env=env,input="\n",capture_output=True,
                                     timeout=15,text=True,creationflags=subprocess.CREATE_NO_WINDOW)
                self.assertEqual(run.returncode,1)
                self.assertNotIn("probe",run.stdout)
                self.assertIn("offline",run.stdout)
