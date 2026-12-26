import os
import socket
import subprocess
import unittest
from ipaddress import IPv4Address
from unittest.mock import call, patch

from bench_mode import build_part_inspection_prompt, format_for_bench_tts
from network_scanner import (
    format_status_table,
    parse_arp_neighbors,
    read_arp_neighbors,
    scan_hosts,
    validate_target,
)


class NetworkScannerTests(unittest.TestCase):
    def test_accepts_only_private_and_shared_range_ipv4(self):
        for target in ("10.1.0.3", "172.16.0.5", "172.31.255.3", "192.168.0.20",
                       "100.64.0.0", "100.127.255.255"):
            with self.subTest(target=target):
                self.assertEqual(validate_target(target), IPv4Address(target))
        for target in ("8.8.8.8", "1.1.1.1", "172.15.0.1", "172.32.0.1", "100.63.255.255",
                       "100.128.0.0", "169.254.1.1", "127.0.0.1", "192.0.2.1", "224.0.0.1",
                       "::ffff:192.168.0.20", "fd7a:115c:a1e0::1", "192.168.0.0/24",
                       "printer.local", "http://192.168.0.20", "192.168.00.1", "", 1234):
            with self.subTest(target=target), self.assertRaises(ValueError):
                validate_target(target)

    @patch("network_scanner.socket.socket")
    def test_rejects_mixed_or_oversized_targets_before_opening_sockets(self, make_socket):
        with self.assertRaises(ValueError):
            scan_hosts(["192.168.0.20", "8.8.8.8"])
        with self.assertRaises(ValueError):
            scan_hosts(["192.168.0.20"] * 65)
        self.assertEqual(scan_hosts([]), ())
        make_socket.assert_not_called()

    @patch("network_scanner.sys.platform", "win32")
    @patch("network_scanner.subprocess.run")
    def test_reads_windows_arp_cache(self, run):
        output = """Interface: 192.168.0.15 --- 0x8
  Internet Address      Physical Address      Type
  192.168.0.20          22-33-44-55-66-77     dynamic
  100.64.1.5            AA-11-22-33-44-55     dynamique
  192.168.0.20          22-33-44-55-66-77     static
  192.168.0.255         ff-ff-ff-ff-ff-ff     static
  192.168.0.21          00-00-00-00-00-00     static
  224.0.0.22            01-00-5e-00-00-16     static
  8.8.8.8               aa-bb-cc-dd-ee-ff     dynamic
  192.168.00.22         aa-bb-cc-dd-ee-ff     dynamic
  192.168.0.23          invalid               dynamic
"""
        run.return_value.stdout = output
        self.assertEqual(read_arp_neighbors(), ("192.168.0.20", "100.64.1.5"))
        args, kwargs = run.call_args
        self.assertEqual(os.path.basename(args[0][0]), "arp.exe")
        self.assertEqual(args[0][1:], ["-a"])
        self.assertTrue(kwargs["check"])
        self.assertTrue(kwargs["capture_output"])
        self.assertGreater(kwargs["timeout"], 0)
        self.assertEqual(parse_arp_neighbors("No ARP Entries Found."), ())

        run.side_effect = subprocess.TimeoutExpired("arp", 5)
        with self.assertRaises(subprocess.TimeoutExpired):
            read_arp_neighbors()

    @patch("network_scanner.sys.platform", "linux")
    @patch("network_scanner.subprocess.run")
    def test_rejects_arp_reads_on_other_platforms(self, run):
        with self.assertRaises(OSError):
            read_arp_neighbors()
        run.assert_not_called()

    @patch("network_scanner.socket.socket")
    def test_tcp_checks_distinguish_open_refused_and_no_reply(self, make_socket):
        connection = make_socket.return_value.__enter__.return_value
        open_ports = {80, 443, 990, 1234, 8188, 8765, 8883}

        def connect(endpoint):
            host, port = endpoint
            if port == 21 and host in {"192.168.0.20", "100.64.1.5"}:
                raise ConnectionRefusedError
            if host != "192.168.0.20" or port not in open_ports:
                raise TimeoutError

        connection.connect.side_effect = connect
        hosts = ["192.168.0.20", "100.64.1.5", "10.0.0.2", "192.168.0.20"]
        printer, refused, silent = results = scan_hosts(hosts)
        self.assertEqual([str(result.host) for result in results], hosts[:3])
        self.assertEqual(printer.open_ports, tuple(sorted(open_ports)))
        self.assertGreaterEqual(printer.latency_ms, 0)
        self.assertTrue(refused.reachable)
        self.assertEqual(refused.open_ports, ())
        self.assertFalse(silent.reachable)
        self.assertIsNone(silent.latency_ms)
        self.assertEqual(make_socket.call_args_list[0], call(socket.AF_INET, socket.SOCK_STREAM))
        connection.send.assert_not_called()
        connection.sendall.assert_not_called()
        self.assertEqual(make_socket.return_value.__exit__.call_count, make_socket.call_count)
        self.assertEqual(connection.settimeout.call_count, make_socket.call_count)

        table = format_status_table(results)
        self.assertIn("| Host | Status | Latency | Open Ports |", table)
        self.assertIn("1234 (LM Studio)", table)
        self.assertIn("| 100.64.1.5 | Reachable |", table)
        self.assertIn("| 10.0.0.2 | No TCP response | - | - |", table)


class BenchModeTests(unittest.TestCase):
    def test_formats_mixed_markdown_for_speech(self):
        source = """# Bracket inspection

See **the** [part guide](https://example.com/guide(v2)).
| Setting | Value |
| --- | --- |
| Internal | 555 |

~~~python
print("Skip this.")
~~~
- Check the `M3` screw
- Is the bracket square?
- Keep this step out of the readback.
"""
        self.assertEqual(
            format_for_bench_tts(source),
            "See the part guide. Check the M3 screw. Is the bracket square?",
        )

    def test_strips_unbordered_table_and_unclosed_code(self):
        source = """Inspection notes
================
Name | Value
--- | ---
Hidden | no
The gap is 2.5 mm. Compare it with the spare.
```text
Skip this unfinished code.
"""
        self.assertEqual(format_for_bench_tts(source, 1), "The gap is 2.5 mm.")
        self.assertEqual(
            format_for_bench_tts(source, 2), "The gap is 2.5 mm. Compare it with the spare."
        )

    def test_strips_urls_and_keeps_reference_labels(self):
        source = (
            "See [the guide][ref]. Confirm the fit at https://example.com/part.\n"
            "Try again! <https://example.com>\n\n[ref]: https://example.com"
        )
        self.assertEqual(
            format_for_bench_tts(source), "See the guide. Confirm the fit at the link. Try again!"
        )
        self.assertEqual(format_for_bench_tts("<https://example.com>"), "")
        self.assertEqual(format_for_bench_tts("Inspect the part", 0), "")
        with self.assertRaises(ValueError):
            format_for_bench_tts("Inspect the part", -1)

    def test_builds_photo_prompt_with_context_and_evidence_limits(self):
        prompt = build_part_inspection_prompt(
            "  spacer bracket ", goal="locate the wear", known_measurements="2.5 mm gap"
        )
        for phrase in ("spacer bracket", "locate the wear", "2.5 mm gap", "scale reference",
                       "one short question", "no photo is attached"):
            self.assertIn(phrase, prompt)
        self.assertIn("No part details supplied.", build_part_inspection_prompt())

    def test_written_inspection_asks_for_evidence_and_a_markdown_checklist(self):
        prompt = build_part_inspection_prompt(goal="check the edge", spoken=False)
        self.assertIn("check the edge", prompt)
        self.assertIn("Markdown checklist of three practical next checks", prompt)
        self.assertIn("measurements or a scale reference", prompt)


if __name__ == "__main__":
    unittest.main()
