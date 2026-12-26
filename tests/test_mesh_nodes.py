import asyncio
import json
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from qwen_runtime import ORA
from relay import Relay, make_app
from tests.test_access import ScriptedStudio
from tests.test_local_api_gateway import exchange, request


class MeshTests(TestCase):
    def setUp(self):
        path = self.enterContext(TemporaryDirectory())
        self.core = Relay(path, ScriptedStudio())
        self.addCleanup(self.core.close)
        self.core.persist("model", ORA)
        self.actor = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])
        self.app = make_app(self.core)
        self.origin = "https://relay.fixture.ts.net"
        self.peer = ("Fixture laptop", "user@example.test", ("100.88.23.4",))

    def grant(self, *scopes, peer=None):
        with mock.patch("mesh_nodes.discover", return_value=(self.origin, {"node-a": peer or self.peer})):
            return self.core.dispatch("mesh_settings", {"op": "grant", "peer": "node-a", "scopes": list(scopes)},
                                      "desktop", self.actor)

    def headers(self, key, **overrides):
        return {
            "authorization": "Bearer " + key, "x-forwarded-host": "relay.fixture.ts.net",
            "x-forwarded-proto": "https", "x-forwarded-for": "100.88.23.4",
            "tailscale-user-login": "user@example.test",
        } | overrides

    def send(self, method, path, key="", body=None, **overrides):
        status, _, content = asyncio.run(exchange(self.app, method, path, self.headers(key, **overrides), body))
        return status, json.loads(content) if content else None

    def test_text_inference_is_identity_bound_and_does_not_route_pc_actions(self):
        node = self.grant("inference")
        for headers, status in (
            ({"tailscale-user-login": ""}, 403),
            ({"x-forwarded-for": "100.88.23.5"}, 401),
            ({"x-forwarded-proto": "http"}, 403),
            ({"tailscale-funnel-request": "true"}, 403),
        ):
            with self.subTest(headers=headers):
                self.assertEqual(self.send("GET", "/v1/models", node["key"], **headers)[0], status)
        self.assertEqual(self.send("GET", "/v1/models", node["key"])[0], 200)
        self.assertEqual(self.send("POST", "/v1/mesh/library/search", node["key"], {"query": "test"})[0], 403)
        self.assertEqual(self.send("POST", "/api/mesh_settings", node["key"], {"op": "list"})[0], 403)
        job = {"state": "done", "id": "a" * 24, "answer": "An inference reply.", "created": 100}
        with (mock.patch("orchestrator.plan_turn") as plan,
              mock.patch.object(self.core, "submit", return_value={"id": job["id"]}) as submit,
              mock.patch.object(self.core, "job", return_value=job)):
            answer = self.send("POST", "/v1/chat/completions", node["key"], request())
            self.assertEqual(answer[0], 200, answer)
            plan.assert_not_called()
            data, actor = submit.call_args.args
            self.assertTrue(actor.satellite)
            self.assertNotIn("autoRoute", data)
            self.assertTrue(submit.call_args.kwargs["setting"])
        self.core.dispatch("mesh_settings", {"op": "revoke", "id": node["id"]}, "desktop", self.actor)
        self.assertEqual(self.send("GET", "/v1/models", node["key"])[0], 401)

    def test_library_transport_and_media_job_ownership(self):
        library = self.grant("library")
        video = self.grant("video")
        another = self.grant("video")
        self.assertEqual(self.send("GET", "/v1/models", library["key"])[0], 403)
        with mock.patch("library_index.search", return_value={"hits": [], "truncated": False}) as search:
            status, response = self.send("POST", "/v1/mesh/library/search", library["key"], {"query": "Fixture"})
            self.assertEqual((status, response), (200, {"hits": [], "truncated": False}))
            self.assertEqual(search.call_args.args[2], "owner")
            rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
            _, response = self.send("POST", "/v1/mesh/mcp", library["key"], rpc)
            self.assertEqual([item["name"] for item in response["result"]["tools"]], ["library_search"])
        self.assertEqual(self.send("POST", "/v1/mesh/jobs", video["key"],
                                   {"kind": "music", "prompt": "An original test piece"})[0], 403)
        jid = "b" * 24
        with mock.patch.object(self.core, "submit", return_value={"id": jid}) as submit:
            status, response = self.send("POST", "/v1/mesh/jobs", video["key"],
                                         {"kind": "video", "prompt": "An original paper collage", "seconds": 5})
            self.assertEqual((status, response["id"]), (202, jid))
            self.assertEqual(submit.call_args.args[0]["option"], "auto-video")
        self.assertEqual(self.send("GET", "/v1/mesh/jobs/" + jid, another["key"])[0], 404)
        with mock.patch.object(self.core, "job", return_value={"state": "done", "output": "fixture.mp4"}):
            self.assertEqual(self.send("GET", "/v1/mesh/jobs/" + jid, video["key"])[1]["artifact"], True)
            with mock.patch("media_files.download_personal_video", return_value=b"fixture mp4") as download:
                status, _, raw = asyncio.run(exchange(self.app, "GET", "/v1/mesh/jobs/" + jid + "/artifact",
                                                      self.headers(video["key"])))
                self.assertEqual((status, raw), (200, b"fixture mp4"))
                download.assert_called_once_with(self.core, "fixture.mp4")
