"""In-memory HTTP responses and isolated launcher copies. No real model or pairing."""
import asyncio
import http.client
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import phone_check
from relay import LOCAL, make_app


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
        with mock.patch.object(phone_check, "running_mode") as mode:
            for args in ([], ["--before-model"]):
                mode.return_value = "online"
                self.assertIsNone(phone_check.main(args))
                for value in ("offline","unknown"):
                    mode.return_value = value
                    with self.assertRaises(SystemExit):
                        phone_check.main(args)
            mode.return_value = "absent"
            self.assertIsNone(phone_check.main(["--before-model"]))
            with self.assertRaises(SystemExit):
                phone_check.main([])
            mode.reset_mock()
            with mock.patch.dict(os.environ, RELAY_OFFLINE="1"):
                with self.assertRaises(SystemExit):
                    phone_check.main([])
            mode.assert_not_called()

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
            self.assertIn("probe --before-model" if name.startswith("Start") else "probe", run.stdout)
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
