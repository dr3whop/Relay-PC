"""Exercise restart authorization, job checks and the server lifecycle."""
import asyncio
import json
import threading
from unittest import IsolatedAsyncioTestCase, TestCase, mock

import relay


class RestartRouteTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.core = mock.Mock()
        self.core.offline = False
        self.core.improvements = None
        self.core.lock = threading.RLock()
        self.core.stopping = threading.Event()
        self.core.desktop_epoch = "old-instance"
        self.core.auth.side_effect = lambda scope, token: (
            {"id": "pc"} if (scope, token) == ("desktop", "local-token") else {})
        self.core.many.return_value = []
        self.core.gpu.status.return_value = {"busy": False, "kind": None}
        self.core.studio.active = None
        self.restart = mock.AsyncMock()
        self.app = relay.make_app(self.core, self.restart)

    async def request(self, *, path="/api/system/restart", method="POST", body=None,
                      client="127.0.0.1", headers=None):
        request_headers = {"host": f"127.0.0.1:{relay.PORT}", "origin": relay.LOCAL,
                           "authorization": "Bearer local-token", "x-relay": "1",
                           "content-type": "application/json"}
        request_headers.update(headers or {})
        scope = {"type": "http", "method": method, "path": path, "query_string": b"",
                 "client": (client, 12345), "scheme": "http",
                 "headers": [(name.encode(), value.encode()) for name, value in request_headers.items()]}
        messages = []

        async def receive():
            return {"type": "http.request", "body": json.dumps(body or {}).encode()}

        async def send(message):
            self.restart.assert_not_awaited()
            messages.append(message)

        await self.app(scope, receive, send)
        return messages[0]["status"], json.loads(messages[1]["body"])

    async def test_rejects_non_loopback_paired_and_cross_origin_requests(self):
        for client, headers in [
            ("192.0.2.10", {}),
            ("127.0.0.1", {"tailscale-user-login": "paired@example.test"}),
            ("127.0.0.1", {"x-forwarded-for": "192.0.2.10"}),
            ("127.0.0.1", {"forwarded": "for=192.0.2.10"}),
            ("127.0.0.1", {"origin": "https://other.example"}),
            ("127.0.0.1", {"host": f"other.example:{relay.PORT}"}),
        ]:
            with self.subTest(client=client, headers=headers):
                self.assertEqual((await self.request(client=client, headers=headers))[0], 403)
        self.core.auth.assert_not_called()

    async def test_requires_local_session(self):
        status, _ = await self.request(headers={"authorization": "Bearer paired-token"})
        self.assertEqual(status, 401)
        self.restart.assert_not_awaited()

    async def test_conflict_returns_job_details_and_boolean_force_restarts_once(self):
        jobs = [{"id": "generation", "mode": "movie", "state": "running"}]
        self.core.many.return_value = jobs
        status, body = await self.request()
        self.assertEqual((status, body["activeJobs"]), (409, jobs))
        self.assertEqual((await self.request(body={"force": "true"}))[0], 400)
        self.assertFalse(self.core.stopping.is_set())
        self.restart.assert_not_awaited()

        self.assertEqual(await self.request(body={"force": True}), (202, {"instance": "old-instance"}))
        self.assertTrue(self.core.stopping.is_set())
        self.restart.assert_awaited_once_with()
        self.restart.reset_mock()
        self.assertEqual((await self.request(body={"force": True}))[0], 503)
        self.restart.assert_not_awaited()

    async def test_gpu_activity_without_a_database_job_conflicts(self):
        self.core.gpu.status.return_value = {"busy": True, "kind": "temporary-chat"}
        status, body = await self.request()
        self.assertEqual((status, body["activeJobs"]),
                         (409, [{"mode": "temporary-chat", "state": "running"}]))
        self.restart.assert_not_awaited()

    async def test_local_health_and_idle_restart(self):
        health = {"path": "/api/health", "method": "GET"}
        self.assertEqual(await self.request(**health), (200, {"instance": "old-instance"}))
        self.assertEqual((await self.request(client="192.0.2.10", **health))[0], 403)
        self.assertEqual(await self.request(), (202, {"instance": "old-instance"}))
        self.restart.assert_awaited_once_with()
        self.restart.reset_mock()
        self.assertEqual((await self.request(**health))[0], 503)


class RestartLifecycleTests(TestCase):
    def test_server_requests_exit_then_closes_worker_and_socket_before_respawn(self):
        core = mock.Mock(offline=True, improvements=None, pin="0123456789", tray_drafts=None)
        core.desk.tray_hotkey.return_value = "Ctrl+/"
        core.recovery.due.return_value = False
        server = mock.Mock(should_exit=False)
        handles = mock.Mock()

        def run(*, sockets):
            self.assertEqual(sockets, [handles.socket])
            callback = app.call_args.args[1]
            asyncio.run(callback())
            self.assertTrue(server.should_exit)

        server.run.side_effect = run
        handles.worker = core
        with (mock.patch.object(relay, "listen_for_relay", return_value=handles.socket),
              mock.patch.object(relay, "Relay", return_value=core),
              mock.patch.object(relay, "make_app") as app,
              mock.patch.object(relay.uvicorn, "Server", return_value=server),
              mock.patch.object(relay, "restart_process", handles.respawn),
              mock.patch.object(relay.sys, "argv", ["relay.py"]),
              mock.patch.dict(relay.os.environ, RELAY_NO_TRAY="0"),
              mock.patch("noca_win.tray.start", return_value=handles.tray) as start_tray,
              mock.patch("builtins.print") as console):
            relay.serve()

        before_shutdown = [mock.call.worker.start()]
        before_close = []
        if relay.os.name == "nt":
            self.assertEqual(start_tray.call_args.kwargs, {"mode": "connection"})
            self.assertEqual(start_tray.call_args.args[-1](), core.pin)
            before_shutdown.append(mock.call.worker.desk.tray_hotkey())
            before_close.append(mock.call.tray.join(2))
        else:
            start_tray.assert_not_called()
        self.assertNotIn(core.pin, str(console.call_args_list))
        self.assertEqual(handles.mock_calls,
                         [*before_shutdown, mock.call.worker.recovery.due(), mock.call.worker.close(worker_timeout=10),
                          *before_close, mock.call.socket.close(), mock.call.respawn()])
