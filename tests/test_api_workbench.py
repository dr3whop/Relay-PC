import ipaddress
import json
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

import api_workbench as workbench


class ProbeTests(unittest.TestCase):
    def test_loopback_get_formats_json_without_following_redirects(self):
        hits = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path)
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/unexpected")
                    self.end_headers()
                    return
                body = b'{"models":[{"id":"local"}]}'
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.relay+json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                with patch.dict("os.environ", {"HTTP_PROXY": "http://127.0.0.1:1"}):
                    health = workbench.probe_local_endpoint(base + "/v1/models?check=1")
                redirect = workbench.probe_local_endpoint(base + "/redirect")
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(hits, ["/v1/models?check=1", "/redirect"])
        self.assertTrue(health["ok"], health)
        self.assertIsNone(health["error"])
        self.assertEqual(json.loads(health["structured"]["formatted_text"]),
                         {"models": [{"id": "local"}]})
        self.assertEqual(redirect["status"], 302)
        self.assertFalse(redirect["ok"])

    def test_bad_urls_do_not_resolve(self):
        urls = (
            "file://localhost/config", "http://user:secret@localhost/",
            "http://localhost:0/", "http://localhost:70000/", "http://localhost/#foo",
            "http://localhost\\@example.com", "http://local\nhost/",
            "http://[fe80::1%25eth0]/",
        )
        with patch.object(workbench.socket, "getaddrinfo") as resolve:
            for url in urls:
                with self.subTest(url=url):
                    result = workbench.probe_local_endpoint(url)
                    self.assertIsNone(result["status"])
                    self.assertTrue(result["error"])
            resolve.assert_not_called()

    def test_remote_or_mixed_dns_answers_are_blocked_before_connecting(self):
        local = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.2", 80))
        public = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 80))
        with patch.object(workbench.socket, "getaddrinfo", return_value=[local, public]):
            with patch.object(workbench.socket, "create_connection") as connect:
                result = workbench.probe_local_endpoint("http://service.local/")
                self.assertIn("permitted networks", result["error"])
                connect.assert_not_called()

    def test_timeout_and_opt_in_use_the_resolved_numeric_address(self):
        public = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))
        with patch.object(workbench.socket, "getaddrinfo", return_value=[public]):
            with patch.object(workbench.socket, "create_connection",
                              side_effect=TimeoutError) as connect:
                result = workbench.probe_local_endpoint(
                    "https://service.example/", timeout_s=1, allow_remote=True,
                )
        self.assertEqual(result["error"], "Endpoint probe timed out.")
        endpoint, timeout = connect.call_args.args
        self.assertEqual(endpoint, ("8.8.8.8", 443))
        self.assertLessEqual(timeout, 1)

    def test_address_policy_handles_ipv6_and_avoids_special_ranges(self):
        accepted = ("127.0.0.1", "::1", "::ffff:127.0.0.1", "10.0.0.2",
                    "172.16.0.2", "192.168.0.2", "100.100.10.2", "fd7a:115c:a1e0::2")
        rejected = ("0.0.0.0", "169.254.169.254", "fe80::1", "224.0.0.1", "ff02::1")
        for value in accepted:
            with self.subTest(address=value):
                self.assertTrue(workbench._allowed_address(ipaddress.ip_address(value), False))
        for value in rejected:
            with self.subTest(address=value):
                self.assertFalse(workbench._allowed_address(ipaddress.ip_address(value), True))

    def test_response_limit_and_non_structured_types(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html" if self.path == "/html" else "application/json")
                self.send_header("Content-Length", "500000")
                self.end_headers()

            def log_message(self, *_):
                pass

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                oversized = workbench.probe_local_endpoint(base + "/json")
                html = workbench.probe_local_endpoint(base + "/html")
            finally:
                server.shutdown()
                thread.join()
        self.assertTrue(oversized["ok"])
        self.assertIn("size limit", oversized["error"])
        self.assertTrue(html["ok"])
        self.assertIsNone(html["structured"])
        self.assertIsNone(html["error"])

    def test_rejects_invalid_timeouts(self):
        with patch.object(workbench.socket, "getaddrinfo") as resolve:
            for timeout in (0, -1, float("inf"), float("nan"), None):
                with self.subTest(timeout=timeout):
                    result = workbench.probe_local_endpoint("http://localhost", timeout)
                    self.assertTrue(result["error"])
            resolve.assert_not_called()


class StructuredTextTests(unittest.TestCase):
    def test_json_formatting_preserves_keys_and_values(self):
        result = workbench.validate_and_format_structured_text('{"z":true,"a":[1,null]}')
        self.assertTrue(result["ok"])
        self.assertEqual(result["format"], "json")
        self.assertFalse(result["repaired"])
        self.assertEqual(result["formatted_text"], '{\n  "z": true,\n  "a": [\n    1,\n    null\n  ]\n}\n')

    def test_trailing_comma_repair_does_not_change_strings(self):
        result = workbench.validate_and_format_structured_text('{"value":",}", "items":[1, ],}')
        self.assertTrue(result["repaired"])
        self.assertEqual(json.loads(result["formatted_text"]), {"value": ",}", "items": [1]})

    def test_invalid_json_has_location_and_no_partial_repair(self):
        result = workbench.validate_and_format_structured_text('{\n "a": [1 2,]\n}')
        self.assertFalse(result["ok"])
        self.assertFalse(result["repaired"])
        self.assertEqual((result["line"], result["column"]), (2, 10))
        self.assertIsNone(result["formatted_text"])

    def test_invalid_values_are_rejected(self):
        for text in ('{"a": 1, "a": 2}', "[NaN]", "[1e999]", "[,]", "[1,,]",
                     "", " " * (workbench._MAX_BYTES + 1), "[" * 100 + "]" * 100):
            with self.subTest(text=text[:32]):
                self.assertFalse(workbench.validate_and_format_structured_text(text)["ok"])

    def test_yaml_formatting_or_missing_dependency_diagnostic(self):
        result = workbench.validate_and_format_structured_text("# comment\nservice:\n  ports: [1234, 8188]\n")
        if workbench.yaml is None:
            self.assertIn("Install PyYAML", result["error"])
            self.assertFalse(result["ok"])
            return
        self.assertEqual(result["format"], "yaml")
        self.assertEqual(result["formatted_text"], "service:\n  ports:\n  - 1234\n  - 8188\n")
        flow = workbench.validate_and_format_structured_text("---\n{ports: [8188]}")
        self.assertTrue(flow["ok"], flow)

    def test_yaml_malformed_flow_reports_parser_location(self):
        from api_workbench import validate_and_format_structured_text

        result = validate_and_format_structured_text(
            "name: fixture\nversion: 3\nlabels: [alpha, beta\n", format_hint="yaml", allow_repair=False)
        self.assertFalse(result["ok"])
        self.assertIn("expected", result["error"])
        self.assertIn("starts on line 3", result["error"])
        self.assertEqual((result["line"], result["column"]), (4, 1))

    def test_yaml_rejects_unsafe_or_ambiguous_constructs(self):
        for text in (
            "config: !!python/object:example.Name {}", "a: 1\na: 2",
            "a: &loop [*loop]", "a: [broken", "a: 1\n---\nb: 2",
        ):
            with self.subTest(text=text):
                result = workbench.validate_and_format_structured_text(text)
                self.assertFalse(result["ok"])
                self.assertIsNone(result["formatted_text"])
                if workbench.yaml is not None:
                    self.assertIsNotNone(result["line"])

    def test_diff_ignores_formatting_and_mapping_order(self):
        result = workbench.diff_structured_configs(
            '{"z":[1,2],"a":{"b":1,"a":2}}',
            '{"a": {"a":2,"b":1}, "z": [1,2]}',
        )
        self.assertEqual((result["ok"], result["changed"], result["diff"]), (True, False, ""))

    def test_diff_reports_sequence_and_value_changes(self):
        result = workbench.diff_structured_configs('{"ports":[1,2]}', '{"ports":[2,3]}')
        self.assertTrue(result["changed"])
        self.assertIn("--- before\n+++ after\n", result["diff"])
        self.assertIn("-    1,\n", result["diff"])
        self.assertIn("+    3\n", result["diff"])

    def test_diff_identifies_the_invalid_input(self):
        result = workbench.diff_structured_configs('{"ready":true}', '{"broken": }')
        self.assertFalse(result["ok"])
        self.assertEqual(result["side"], "after")
        self.assertEqual(result["line"], 1)

    def test_mixed_format_diff(self):
        result = workbench.diff_structured_configs(
            '{"service":{"port":8188}}', "service:\n  port: 8188\n",
        )
        if workbench.yaml is None:
            self.assertEqual(result["side"], "after")
            self.assertIn("Install PyYAML", result["error"])
            return
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["changed"])


if __name__ == "__main__":
    unittest.main()
