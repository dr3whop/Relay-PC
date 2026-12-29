"""Exercise service wake and paired write-only routing with isolated state."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from starlette.testclient import TestClient

import mesh_coordinator
import project_spaces
import qwen_runtime
import relay
import space_files


class MeshQuickShare(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.core = relay.Relay(Path(tmp.name))
        self.addCleanup(self.core.close)
        self.client = TestClient(relay.make_app(self.core), base_url=relay.LOCAL, client=("127.0.0.1", 5000))
        self.addCleanup(self.client.close)
        self.pc = {"X-Relay": "1", "Origin": relay.LOCAL}
        self.pc["Authorization"] = "Bearer " + self.post("login", {"code": self.core.pin}, self.pc).json()["token"]
        self.phone = self.pair("fixture")
        self.device = self.post("quick-share", {"op": "list"}, self.pc).json()["devices"][0]["id"]
        with self.core.lock:
            self.project = project_spaces._create(self.core, "Shared prints")
            self.private = project_spaces._create(self.core, "Unshared prints")

    def post(self, path, data, headers):
        return self.client.post("/api/" + path, headers=headers, json=data)

    def pair(self, label):
        origin = f"https://{label}.test-quick-share.ts.net"
        phone = {"Origin": origin, "X-Relay": "1", "Tailscale-User-Login": f"{label}@example.test"}
        code = self.post("pair", {"origin": origin}, self.pc).json()["code"]
        phone["Authorization"] = "Bearer " + self.post("login", {"code": code}, phone).json()["token"]
        return phone

    def grant(self, dest, operation="grant"):
        result = self.post("quick-share", {"op": operation, "device": self.device, "destination": dest}, self.pc)
        self.assertEqual(result.status_code, 200, result.text)

    def send(self, dest, content=b"https://example.org/plan", *, filename="", phone=None):
        return self.client.post("/api/quick-share", params={"destination": dest, "name": filename},
                                content=content, headers=(phone or self.phone) | {"Content-Type": "application/octet-stream"})

    def test_only_allowed_device_and_project_may_receive_links(self):
        self.assertEqual(self.send(self.project).status_code, 400)
        self.grant(self.project)
        self.assertEqual([item["id"] for item in self.post("quick-share", {"op": "list"}, self.phone)
                          .json()["destinations"]], [self.project])
        self.assertEqual(self.send(self.private).status_code, 400)
        self.assertEqual(self.send(self.project, phone=self.pair("other")).status_code, 400)
        response = self.send(self.project)
        self.assertEqual(response.status_code, 200, response.text)
        label = response.json()["name"]
        self.assertEqual(space_files.read(self.core, self.project, label), b"https://example.org/plan\n")
        self.assertEqual(space_files.listing(self.core, self.private), [])
        self.grant(self.project, "revoke")
        self.assertEqual(self.send(self.project).status_code, 400)

    def test_invalid_files_links_and_pairing_revocation(self):
        self.grant(self.project)
        for filename, raw in (("", b"javascript:alert(1)"), ("", b"https://user:pw@example.org"),
                              ("wrong.exe", b"abc"), ("broken.3mf", b"PK"), ("broken.png", b"abc")):
            with self.subTest(filename=filename):
                self.assertEqual(self.send(self.project, raw, filename=filename).status_code, 400)
        response = self.send(self.project, b"solid example\nendsolid example\n", filename="Sample.stl")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.post("revoke", {"id": self.device}, self.pc).status_code, 200)
        self.assertEqual(self.send(self.project).status_code, 401)

    def test_clipboard_and_wol_require_pc_authorization(self):
        with mock.patch("operations.write_clipboard") as clipboard:
            self.assertEqual(self.send("clipboard").status_code, 400)
            self.grant("clipboard")
            self.assertEqual(self.send("clipboard").status_code, 200)
            clipboard.assert_called_once_with(None, "https://example.org/plan")
            self.assertEqual(self.send("clipboard", b"model", filename="block.stl").status_code, 400)
        config = {"op": "register", "node": "Workshop", "broadcast": "192.168.10.255",
                  "mac": "02:11:22:33:44:55"}
        self.assertEqual(self.post("services/wake", config, self.phone).status_code, 400)
        self.assertEqual(self.post("services/wake", config | {"broadcast": "8.8.8.8"}, self.pc).status_code, 400)
        result = self.post("services/wake", config, self.pc)
        self.assertEqual(result.json(), {"nodes": ["Workshop"]})
        with mock.patch.object(mesh_coordinator, "_wake_packet") as send:
            self.assertEqual(self.post("services/wake", {"op": "wol", "node": "Unlisted"}, self.pc).status_code, 400)
            result = self.post("services/wake", {"op": "wol", "node": "Workshop"}, self.pc)
            self.assertEqual(result.json(), {"sent": True})
            send.assert_called_once_with("192.168.10.255", "021122334455")

    def test_wake_uses_existing_gpu_reservation_and_local_runtime(self):
        with mock.patch("comfy_runtime.ready") as ready:
            with self.core.gpu.reserve("paint", "render"):
                result = self.post("services/wake", {"service": "comfyui"}, self.phone)
                self.assertEqual(result.json()["state"], "busy")
            ready.assert_not_called()
            result = self.post("services/wake", {"service": "comfyui"}, self.phone)
            self.assertEqual(result.json(), {"state": "ready", "service": "comfyui"})
            ready.assert_called_once()
        with (mock.patch.object(self.core.studio, "manage_ora", True),
              mock.patch.object(qwen_runtime, "start_server") as start,
              mock.patch.object(qwen_runtime, "ensure_resident") as load):
            result = self.post("services/wake", {"service": "lm_studio"}, self.phone)
            self.assertEqual(result.json()["state"], "ready")
            self.assertIs(start.call_args.args[0], self.core.studio)
            self.assertIs(load.call_args.args[0], self.core.studio)

    def test_lm_studio_refusal_wakes_only_loopback_once(self):
        with (mock.patch("qwen_runtime.os") as platform, mock.patch("qwen_runtime.Path") as home,
              mock.patch.object(qwen_runtime, "_listening", side_effect=[False, False, True, True]),
              mock.patch.object(qwen_runtime.subprocess, "run") as cli):
            platform.name = "nt"
            self.assertTrue(qwen_runtime.start_server(self.core.studio, lambda: False, lambda _: None))
            self.assertFalse(qwen_runtime.start_server(self.core.studio, lambda: False, lambda _: None))
            cli.assert_called_once()
            self.assertEqual(cli.call_args.args[0][1:], ["server", "start", "--port", "1234", "--bind", "127.0.0.1"])
            home.home.assert_called_once()
