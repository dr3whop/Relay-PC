"""The offline CPU test adapter never starts a service or opens a socket here."""
import io
import json
import os
from pathlib import Path
import socket
import struct
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from tools import offline_assets as assets
from tools import offline_engine as engine


class LocalEngineTests(TestCase):
    def setUp(self):
        self.kit = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, RELAY_OFFLINE="1", LM_API_TOKEN="synthetic",
                                         HTTPS_PROXY="should not be inherited"))
        self.enterContext(mock.patch.object(assets, "_direct_dependencies"))
        self.popen = self.enterContext(mock.patch.object(engine.subprocess, "Popen"))
        self.proc = self.popen.return_value
        self.proc.pid = 8102
        self.proc.poll.return_value = None
        self.sock = self.enterContext(mock.patch.object(socket, "socket"))
        self.sock.return_value.__enter__.return_value.getsockname.return_value = ("127.0.0.1", 49851)
        self.listener = self.enterContext(mock.patch.object(engine, "_listener", return_value=self.proc.pid))
        self.http = self.enterContext(mock.patch("model.HTTPConnection"))
        self.response = self.http.return_value.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = b'{"data":[{"id":"sample"}]}'
        wheel = self.kit / "wheelhouse" / "test-1-py3-none-any.whl"
        wheel.parent.mkdir()
        wheel.write_bytes(b"synthetic")
        lock = self.kit / assets.LOCK
        lock.write_text("test==1 --hash=sha256:" + assets._digest(wheel), encoding="ascii")
        records = {}
        for key, relative in (("runtime", "runtime/llama-server.exe"), ("license", "license.txt"),
                              ("core","runtime/core.dll"), ("vendor","vendor/vendor.dll"),
                              ("weights","model/base.gguf"), ("projector","model/vision.gguf")):
            path = self.kit / relative
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"fake file")
            records[key] = dict(path=relative, sha256=assets._digest(path), kind=key, model_id="sample")
        self.manifest = dict(schema=1, platform=assets.PLATFORM, python=assets.PYTHON,
                             runtime_version="1", requirements_sha256=assets._digest(assets.REQUIREMENTS),
                             lock_sha256=assets._digest(lock), assets=records,
                             models={"chat":dict(id="sample", weights="weights"),
                                     "vision":dict(id="sample", weights="weights", projector="projector")})
        (self.kit / "manifest.json").write_text(json.dumps(self.manifest), encoding="utf-8")

    def test_verified_cpu_engine_scopes_requests_and_cleans_up(self):
        with engine.local_engine(self.kit, "sample") as studio:
            args, kwargs = self.popen.call_args
            cmd = args[0]
            self.assertIn("--offline", cmd)
            self.assertIn("--no-mmproj-offload", cmd)
            self.assertEqual(cmd[cmd.index("-ngl") + 1], "0")
            self.assertEqual(cmd[cmd.index("--host") + 1], "127.0.0.1")
            self.assertFalse(Path(cmd[cmd.index("--api-key-file") + 1]).exists())
            self.assertNotIn("LM_API_TOKEN", kwargs["env"])
            self.assertNotIn("HTTPS_PROXY", kwargs["env"])
            self.assertIn(str(self.kit / "vendor"), kwargs["env"]["PATH"])
            self.assertEqual(studio.models(), ["sample"])
            self.assertTrue(studio.offline_catalog()[0]["capabilities"]["vision"])
            self.http.assert_called_with("127.0.0.1", 49851, timeout=5)
            auth = self.http.return_value.request.call_args.args[-1]["Authorization"]
            self.assertNotIn("synthetic", auth)
            self.assertNotIn(auth.removeprefix("Bearer "), str(cmd))
            with self.assertRaises(ValueError):
                studio.http("/api/v1/models")
            with self.assertRaises(ValueError):
                studio.http("/v1/chat/completions", {"model":"other"})
            self.response.__iter__.return_value = io.BytesIO(
                b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n'
                b'data: [DONE]\n')
            self.response.getheader.return_value = "text/event-stream"
            reply, reason = studio.generate("sample", [], [], lambda *_: None, lambda:False)
            self.assertEqual((reply["content"], reason), ("ok","stop"))
            self.listener.return_value = self.proc.pid + 1
            with self.assertRaises(ValueError):
                studio.models()
        self.proc.terminate.assert_called_once()
        self.proc.wait.assert_called_once()

    def test_visual_input_requests_greedy_decoding_without_changing_text_settings(self):
        with engine.local_engine(self.kit, "sample") as studio:
            for fast, content, expected in (
                (True, "describe the image_url field", 0.35),
                (False, "test", 0.65),
                (False, [{"type":"text", "text":"hello"}], 0.65),
                (False, [{"type":"image_url", "image_url":{"url":"synthetic"}}], 0),
                (True, [{"type":"text"}, {"type":"image_url"}], 0),
            ):
                studio.fast = fast
                self.response.__iter__.return_value = io.BytesIO(
                    b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n'
                    b'data: [DONE]\n')
                self.response.getheader.return_value = "text/event-stream"
                studio.generate("sample", [{"role":"user","content":content}], [], lambda *_:None, lambda:False)
                payload = json.loads(self.http.return_value.request.call_args.args[2])
                self.assertEqual(payload["temperature"], expected)

    def test_missing_changed_or_unlisted_file_never_runs(self):
        for relative in ("vendor/vendor.dll","runtime/llama-server.exe","model/base.gguf","model/vision.gguf",
                         "runtime/unknown.dll"):
            path = self.kit / relative
            path.write_bytes(b"unexpected")
            with self.subTest(relative=relative), self.assertRaises(ValueError):
                with engine.local_engine(self.kit, "sample"):
                    self.fail("Bad kit started")
            path.unlink()
            if relative != "runtime/unknown.dll":
                path.write_bytes(b"fake file")
        with self.assertRaises(ValueError):
            with engine.local_engine(self.kit, "another"):
                self.fail("Wrong model started")
        self.popen.assert_not_called()
        self.sock.assert_not_called()

    def test_pid_conflict_and_wrong_catalog_clean_up_before_use(self):
        self.listener.return_value = self.proc.pid + 1
        with self.assertRaisesRegex(ValueError,"different process"), engine.local_engine(self.kit,"sample"):
            self.fail("Wrong process")
        self.http.assert_not_called()
        self.listener.return_value = self.proc.pid
        self.response.read.return_value = b'{"data":[{"id":"sample"},{"id":"other"}]}'
        with self.assertRaisesRegex(ValueError,"unexpected model"), engine.local_engine(self.kit,"sample"):
            self.fail("Unexpected model")
        self.assertEqual(self.proc.terminate.call_count, 2)

    def test_windows_listener_requires_local_ipv4_and_one_owner(self):
        address = 0x0100007f
        def query(buf, size, *_):
            row = struct.pack("<7I", 1, 2, address, socket.htons(49851), 0, 0, 8102)
            size._obj.value = len(row)
            if buf is None:
                return 122
            buf.raw = row
            return 0
        self.listener.return_value = None
        with mock.patch.object(engine.ctypes, "WinDLL") as dll:
            dll.return_value.GetExtendedTcpTable.side_effect = query
            self.assertEqual(_listener(49851), 8102)
            self.assertIsNone(_listener(49852))
            address = 0
            with self.assertRaises(ValueError):
                _listener(49851)


_listener = engine._listener
