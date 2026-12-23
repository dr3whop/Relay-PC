"""Scripted in-memory HTTP and time only. Never connect to a ComfyUI service."""
from hashlib import sha256
from http.client import HTTPResponse
from io import BytesIO
import json
import os
from types import SimpleNamespace
from unittest import TestCase, mock

import comfy_receipts as receipts
from test_vision_images import raster


ID = "fake-comfy-id"
IMAGE = {"filename": "Relay 001.png", "subfolder": "batch/first", "type": "output"}
GRAPH = {
    "2": {"class_type": "KSampler", "inputs": {"seed": 99}},
    "3": {"class_type": "KSampler", "inputs": {"seed": 2**61 + 1}},
    "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0]}},
    "9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0]}},
}
PNG = raster()


def history(**fields):
    item = {
        "prompt": [0, ID, GRAPH, {}, ["9"]],
        "status": {"status_str": "success", "completed": True,
                   "messages": [["execution_success", {"prompt_id": ID}]]},
        "outputs": {"9": {"images": [IMAGE]}},
    }
    return {ID: item | fields}


def wire(body):
    """Use the real HTTP parser over bytes, including the last chunk boundary."""
    chunk = f"{len(body):x}\r\n".encode() + body + b"\r\n0\r\n\r\n"
    stream = BytesIO(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n" + chunk)
    response = HTTPResponse(SimpleNamespace(makefile=lambda _: stream))
    response.begin()
    return response


class Response(BytesIO):
    def __init__(self, data, status=200, **headers):
        super().__init__(data if isinstance(data, bytes) else json.dumps(data).encode())
        self.status = status
        self.getheader = headers.get


class ComfyReceiptTests(TestCase):
    def setUp(self):
        self.now = 0
        self.replies, self.calls, self.connections = [], [], []
        self.enterContext(mock.patch.dict(os.environ, RELAY_OFFLINE="0", RELAY_COMFY_PORT="8188"))
        self.enterContext(mock.patch.object(receipts, "HTTPConnection", side_effect=self.connect))
        self.enterContext(mock.patch.object(receipts, "time",
                                          SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep)))

    def sleep(self, seconds):
        self.assertTrue(0 <= seconds <= 0.1)
        self.now += seconds

    def connect(self, host, port, *, timeout):
        self.assertEqual(host, "127.0.0.1")
        self.assertTrue(0 < timeout <= 3)
        connection = mock.Mock()
        connection.request.side_effect = lambda method, path, **kw: self.calls.append((port, method, path))
        connection.getresponse.side_effect = [self.replies.pop(0)]
        self.connections.append(connection)
        return connection

    def tearDown(self):
        for connection in self.connections:
            connection.close.assert_called_once_with()
        for _, method, path in self.calls:
            self.assertEqual(method, "GET")
            self.assertTrue(path == "/history/" + ID or path.startswith("/view?filename="))
        self.assertEqual(self.replies, [])

    def once(self, *values, **options):
        self.replies.extend(item if isinstance(item, (Response, HTTPResponse, Exception)) else Response(item)
                            for item in values)
        return receipts.check_once(ID, **options)

    def test_acknowledgment_is_pending_and_restart_reads_only_the_saved_prompt(self):
        received = receipts.acknowledge(200, json.dumps({"prompt_id": ID, "number": 0, "node_errors": {}}).encode())
        self.assertEqual((received.state, received.prompt_id, received.image), ("pending", ID, None))
        self.assertEqual(self.once({}).state, "pending")
        saved_id = json.loads(json.dumps({"id": received.prompt_id}))["id"]
        self.replies.extend([Response({}), Response(history()), Response(PNG)])
        result = receipts.poll(saved_id, port=9001, interval=0.5)
        self.assertEqual(result.state, "verified")
        self.assertEqual(result.prompt_id, ID)
        self.assertAlmostEqual(self.now, 0.5)
        self.assertEqual(result.image.raw, PNG)
        self.assertEqual(result.image.sha256, sha256(PNG).hexdigest())
        self.assertEqual((result.image.node_id, result.image.seed), ("9", 2**61 + 1))
        self.assertEqual((result.image.name, result.image.subfolder), ("Relay 001.png", "batch/first"))
        self.assertEqual(self.calls, [(8188, "GET", "/history/" + ID),
                                      (9001, "GET", "/history/" + ID), (9001, "GET", "/history/" + ID),
                                      (9001, "GET", "/view?filename=Relay+001.png&subfolder=batch%2Ffirst&type=output")])

    def test_unknown_submission_or_mismatched_response_does_not_invent_an_id(self):
        for code, data in ((500, b'{"prompt_id":"a"}'), (200, b'{"error":"secret","prompt_id":"bad"}'),
                           (200, b"{}"), (200, b'{"prompt_id":"a","prompt_id":"b"}'),
                           (200, b" " * 150001), (200, b"bad"), (200, None), (200, b'{"prompt_id":"../x"}')):
            result = receipts.acknowledge(code, data)
            self.assertEqual((result.state, result.prompt_id), ("unresolved", None))
            self.assertNotIn("secret", result.message)
        rejected = receipts.acknowledge(400, b'{"error":{"message":"do not forward this"}}')
        self.assertEqual(rejected.state, "failed")
        self.assertNotIn("forward", rejected.message)
        self.assertEqual(self.calls, [])

    def test_invalid_ids_ports_offline_and_precancelled_requests_never_open_a_connection(self):
        for value in (None, {}, [], True, "", "/history/x", "../x", "x%2F", "https://example.invalid",
                      "abc?other", "abc#fragment", "xyz\n", "a" * 129):
            self.assertEqual(receipts.poll(value).state, "unresolved")
        for port in (True, 0, -1, 65536, "8188", "localhost:8188", 8188.5):
            self.assertEqual(receipts.poll(ID, port=port).state, "unresolved")
        for args in (dict(timeout=0), dict(timeout=float("nan")), dict(interval=0), dict(offline=True)):
            self.assertEqual(receipts.poll(ID, **args).state, "unresolved")
        for env in (dict(RELAY_COMFY_PORT="outside.invalid"), dict(RELAY_OFFLINE="1")):
            with mock.patch.dict(os.environ, env):
                self.assertEqual(receipts.poll(ID).state, "unresolved")
        self.assertEqual(receipts.poll(ID, cancelled=lambda: True).state, "cancelled")
        self.assertEqual(self.calls, [])

    def test_history_must_match_id_and_have_unambiguous_success(self):
        for item in ({"other": history()[ID]}, {**history(), "other": {}}, history(prompt_id="other"),
                     history(prompt=[0, "other", GRAPH]), history(prompt=[]), history(status=None),
                     history(status={"status_str": "success", "completed": 1}),
                     history(status={"status_str": "success", "completed": False}),
                     history(status={"status_str": "success", "completed": True,
                                     "messages": [["execution_success", {"prompt_id": "other"}]]}),
                     history(status={"status_str": "success", "completed": True,
                                     "messages": [["execution_error", {}]]}),
                     history(status={"status_str": "error", "completed": False,
                                     "messages": [["execution_success", {}]]}),
                     b'{"fake-comfy-id":{},"fake-comfy-id":{}}', b'{"other":NaN}', b"not json"):
            with self.subTest(item=item):
                result = self.once(item)
                self.assertEqual((result.state, result.image), ("unresolved", None))
        self.assertTrue(all("/history/" in call[2] for call in self.calls))

    def test_failure_or_interrupt_never_fetches_a_partial_image_or_surfaces_raw_diagnostics(self):
        for event, state in (("execution_error", "failed"), ("execution_interrupted", "cancelled")):
            status = {"status_str": "error", "completed": False, "messages": [[event, {"text": "secret"}]]}
            result = self.once(history(status=status))
            self.assertEqual((result.state, result.image), (state, None))
            self.assertNotIn("secret", result.message)
        self.assertEqual(len(self.calls), 2)

    def test_output_location_cannot_escape_into_a_path_input_file_url_or_preview(self):
        invalid = [dict(filename=name) for name in (
            "../a.png", "..\\a.png", "C:\\test.png", "/absolute.png", "page.png:alternate", "a%2fb.png",
            "a&subfolder=x.png", "a?type=input.png", "hidden.txt", "image.svg", ".hidden.png", "NUL.png",
            "bad\u202e.png", "x [input].png", "https://example.invalid/a.png", None, ["name.png"])]
        invalid += [dict(subfolder=folder) for folder in (
            "..", ".", "x/../y", "x/.", "/etc", "x//y", "x\\y", "C:", "x/", "%2e%2e", "NUL", None, [])]
        invalid += [dict(type=kind) for kind in ("temp", "input", "arbitrary", "OUTPUT", None)]
        for fields in invalid:
            with self.subTest(fields=fields):
                result = self.once(history(outputs={"9": {"images": [IMAGE | fields]}}))
                self.assertEqual(result.state, "unresolved")
        self.assertEqual(len(invalid), len(self.calls))

    def test_one_final_output_required_and_preview_is_not_imported(self):
        for outputs in ({}, {"9": {}}, {"9": {"images": [IMAGE, IMAGE]}},
                        {"9": {"images": [IMAGE]}, "2": {"images": [IMAGE]}},
                        {"2": {"images": [IMAGE]}}, {"../../9": {"images": [IMAGE]}}):
            self.assertEqual(self.once(history(outputs=outputs)).state, "unresolved")
        outputs = {"1": {"images": [IMAGE | {"type": "temp"}]}, "9": {"images": [IMAGE | {"subfolder": ""}]}}
        result = self.once(history(outputs=outputs), PNG)
        self.assertEqual((result.state, result.image.subfolder), ("verified", ""))
        self.assertEqual(sum("/view?" in call[2] for call in self.calls), 1)

    def test_no_guess_from_a_different_sampler_dynamic_link_or_out_of_range_seed(self):
        for seed in (True, -1, 2**64, "12", ["2", 0]):
            graph = GRAPH | {"3": {"class_type": "KSampler", "inputs": {"seed": seed}}}
            result = self.once(history(prompt=[0, ID, graph]), PNG)
            self.assertIsNone(result.image.seed)
        advanced = GRAPH | {"3": {"class_type": "KSamplerAdvanced", "inputs": {"noise_seed": 4}}}
        self.assertEqual(self.once(history(prompt=[0, ID, advanced]), PNG).image.seed, 4)

    def test_invalid_oversize_and_truncated_responses_are_never_verified(self):
        for body in (b"", b"<html>", PNG[:-1], raster("JPEG"), Response(PNG, 302, Location="https://example.invalid"),
                     Response(PNG, **{"Content-Length": "99999999"}), Response(PNG, **{"Content-Length": "10"}),
                     Response(PNG, **{"Content-Encoding": "gzip"}), PermissionError()):
            result = self.once(history(), body)
            self.assertEqual((result.state, result.image), ("unresolved", None))
        with mock.patch.object(receipts, "SIZES", 30):
            self.assertEqual(self.once(history(), PNG).state, "unresolved")
        with mock.patch.object(receipts, "_HISTORY_LIMIT", 100):
            self.assertEqual(self.once(history()).state, "unresolved")
        for error in (Response({}, 301), Response({}, 404), TimeoutError(), ConnectionRefusedError()):
            self.assertEqual(self.once(error).state, "unresolved")
        self.assertEqual(self.once(wire(json.dumps(history()).encode()), wire(PNG)).state, "verified")

    def test_empty_history_stops_at_deadline_or_absolute_poll_limit(self):
        self.replies.extend([Response({}), Response({})])
        result = receipts.poll(ID, timeout=0.35, interval=0.2)
        self.assertEqual((result.state, result.prompt_id, result.image), ("unresolved", ID, None))
        self.assertAlmostEqual(self.now, 0.35)
        with mock.patch.object(receipts, "_POLL_LIMIT", 2):
            self.replies.extend([Response({}), Response({})])
            self.assertEqual(receipts.poll(ID, timeout=60).state, "unresolved")
        self.assertEqual(len(self.calls), 4)

    def test_stop_while_waiting_or_validating_never_interrupts_a_shared_queue_or_accepts_an_image(self):
        self.replies.append(Response({}))
        result = receipts.poll(ID, cancelled=lambda: self.now > 0)
        self.assertEqual(result.state, "cancelled")
        self.assertIn("may still", result.message)
        stopped = []
        with mock.patch.object(receipts, "validate_image", side_effect=lambda *_: stopped.append(True)):
            after = self.once(history(), PNG, cancelled=lambda: bool(stopped))
        self.assertEqual((after.state, after.image), ("cancelled", None))
