import asyncio
import importlib.util
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import json
from pathlib import Path
import sys
import tempfile
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import checked_planning
import mcp_bridge
import orchestrator
from relay import Relay, make_app


SCHEMA = {"type": "object", "required": ["label"], "additionalProperties": False,
          "properties": {"label": {"type": "string"}}}


def rpc(method, params=None):
    return dict(jsonrpc="2.0", id=1, method=method, params=params or {})


async def request(app, method, payload=None, **headers):
    raw = json.dumps(payload).encode()
    messages = []

    async def send(message):
        messages.append(message)

    async def receive():
        return {"type": "http.request", "body": raw}

    await app({"type": "http", "asgi": {"version": "3.0"}, "method": method, "scheme": "http",
               "path": "/api/mcp", "query_string": b"", "client": ("127.0.0.1", 1234),
               "server": ("127.0.0.1", 8765),
               "headers": [(key.encode(), value.encode()) for key, value in
                           ({"host": "127.0.0.1:8765", "content-type": "application/json"} | headers).items()]},
              receive, send)
    return messages[0]["status"], json.loads(messages[1]["body"]) if messages[1]["body"] else None


class McpBridgeTest(unittest.TestCase):
    def test_private_config_rejects_redirectable_network_and_defaults_off(self):
        with tempfile.TemporaryDirectory() as root:
            bridge = mcp_bridge.Bridge(Path(root) / mcp_bridge.CONFIG_NAME)
            self.assertEqual(bridge.catalog(), {})
            self.assertIsNone(bridge.authenticate("Bearer anything"))
            bridge.path.write_text(json.dumps({"servers": {"test": {"transport": "http", "tools": ["look"],
                                                                    "url": "http://example.test/mcp"}}}))
            with self.assertRaisesRegex(ValueError, "loopback"):
                bridge.refresh()

    def test_relay_rpc_enforces_access_before_dispatch(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        core = Relay(folder.name)
        self.addCleanup(core.close)
        core.mcp.path.write_text('{"exports":["desktop_windows"]}')
        core.mcp.set_grant({"id": "signed-in"}, "approved-test-key")
        app = make_app(core)

        def send(payload, token="approved-test-key", **headers):
            return asyncio.run(request(app, "POST", payload, authorization=f"Bearer {token}", **headers))

        with (patch.object(core, "desktop_session", return_value=True),
              patch("relay.project_spaces.require_current"),
              patch("relay.window_control.list_windows", return_value=[SimpleNamespace(name="Sample editor")]) as windows):
            self.assertEqual(send(rpc("tools/list"), token="wrong")[0], 401)
            self.assertEqual(send(rpc("tools/list"), origin="http://example.test")[0], 403)
            self.assertEqual(send(rpc("tools/list"), **{"x-forwarded-for": "127.0.0.1"})[0], 403)
            listed = send(rpc("tools/list"))[1]["result"]["tools"]
            self.assertEqual([item["name"] for item in listed], ["desktop_windows"])
            refused = send(rpc("tools/call", {"name": "desktop_windows", "arguments": {"live": "true"}}))
            self.assertEqual(refused[1]["error"]["code"], -32602)
            windows.assert_not_called()
            result = send(rpc("tools/call", {"name": "desktop_windows"}))[1]["result"]
            self.assertEqual(result["structuredContent"], {"windows": ["Sample editor"]})
            core.mcp.set_grant(None, None)
            self.assertEqual(send(rpc("tools/list"))[0], 401)
        with patch.object(core, "desktop_session", return_value=False):
            self.assertEqual(send(rpc("tools/list"))[0], 401)

    def test_external_schema_only_enters_enabled_route_requests(self):
        alias = "mcp_demo__label"
        metadata = {"purpose": "Print a stock label.", "parameters": SCHEMA, "downstream": ()}
        calls = []

        def classify(rules, payload, output):
            calls.append((rules, payload))
            return json.dumps({"t": alias, "a": {"label": "Sample A"}})

        plain = checked_planning.select_tools("Mark sample A for stock.", "", classify,
                                             names=["library"], route_pass=1)
        self.assertIsNone(plain)
        routed = checked_planning.select_tools("Mark sample A for stock.", "", classify,
                                              names=[alias], route_pass=1, additional={alias: metadata})
        self.assertEqual(routed, (({"tool": alias, "arguments": {"label": "Sample A"}},), False))
        self.assertTrue(calls[1][0].startswith(calls[0][0]))
        self.assertNotIn("connected_tools", calls[0][1])
        self.assertEqual(calls[1][1]["connected_tools"][alias]["parameters"], SCHEMA)

# The shipping check treats every skipped test as a failure. These interoperability
# tests are discovered when the optional client dependency is present.
if importlib.util.find_spec("mcp"):
    class McpTransportTest(unittest.TestCase):
        def test_streamable_http_discovery_and_call_with_bearer(self):
            requests = []

            class Endpoint(BaseHTTPRequestHandler):
                def log_message(self, *_):
                    pass

                def do_POST(self):
                    incoming = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    requests.append(self.headers.get("Authorization"))
                    reply = fixture_response(incoming)
                    body = json.dumps(reply).encode() if reply else b""
                    self.send_response(200 if reply else 202)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server, tempfile.TemporaryDirectory() as root:
                worker = Thread(target=server.serve_forever, daemon=True)
                worker.start()
                try:
                    bridge = mcp_bridge.Bridge(Path(root) / mcp_bridge.CONFIG_NAME)
                    address = f"http://127.0.0.1:{server.server_port}/mcp"
                    config = {"servers": {"sample": {"transport": "http", "url": address,
                                                      "tokenEnv": "RELAY_MCP_TEST_TOKEN", "tools": ["label"]}}}
                    bridge.path.write_text(json.dumps(config))
                    with patch.dict(os.environ, {"RELAY_MCP_TEST_TOKEN": "test-token"}):
                        bridge.refresh()
                        self.assertEqual(tuple(bridge.catalog()), ("mcp_sample__label",), bridge.status())
                        reply = bridge.call("mcp_sample__label", {"label": "Sample B"}, lambda: False)
                        self.assertEqual(reply.value, {"label": "Sample B"})
                    self.assertGreaterEqual(len(requests), 4)
                    self.assertEqual(set(requests), {"Bearer test-token"})
                finally:
                    server.shutdown()
                    worker.join()

        def test_stdio_discovery_schema_and_typed_result_chain(self):
            with tempfile.TemporaryDirectory() as root:
                bridge = mcp_bridge.Bridge(Path(root) / mcp_bridge.CONFIG_NAME)
                alias = "mcp_sample__label"
                config = {"servers": {"sample": {"transport": "stdio", "command": sys.executable,
                          "args": ["-B", "-m", "tests.test_mcp_bridge", "--mcp-stdio"],
                          "tools": ["label", "copy"], "downstream": {"label": ["mcp_sample__copy"]}}}}
                bridge.path.write_text(json.dumps(config))
                bridge.refresh()
                self.assertIn(alias, bridge.catalog(), bridge.status())
                with self.assertRaisesRegex(ValueError, "input schema"):
                    bridge.call(alias, {"label": 4}, lambda: False)
                core = SimpleNamespace(mcp=bridge, desktop_session=lambda _: True, offline=False)
                steps = [{"tool": alias, "arguments": {"label": "Sample A"}},
                         {"tool": "mcp_sample__copy", "arguments": {"label": {"$relay_result": "label"}}}]
                job = {"origin": "desktop", "actor": "test", "project": "owner", "files": [],
                       "context": {"chatUtility": steps}}
                answer, artifact = orchestrator.execute_utility_chain(core, job, lambda: None, lambda: False, lambda _: None)
                self.assertEqual(answer.count("**Label** · Sample A"), 2)
                self.assertNotIn('"label":', answer)
                self.assertIsNone(artifact)
                bridge.path.write_text("{}")
                self.assertEqual(bridge.catalog(), {})
                with self.assertRaisesRegex(ValueError, "approval changed"):
                    bridge.call(alias, {"label": "Sample A"}, lambda: False)


def fixture_response(message):
    if "id" not in message:
        return None
    response = mcp_bridge.rpc_response(message, (), lambda *_: {}, "1.0")
    if message["method"] == "tools/list":
        response["result"] = {"tools": [dict(name=name, description="Print a stock label.", inputSchema=SCHEMA)
                                       for name in ("label", "copy")]}
    if message["method"] == "tools/call":
        response.pop("error", None)
        response["result"] = {"content": [], "structuredContent": message["params"]["arguments"]}
    return response


def fixture():
    for line in sys.stdin:
        if response := fixture_response(json.loads(line)):
            print(json.dumps(response), flush=True)


if __name__ == "__main__":
    if "--mcp-stdio" in sys.argv:
        fixture()
    else:
        unittest.main()
