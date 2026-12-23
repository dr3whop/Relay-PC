"""Synthetic ETW records only. No Windows trace, network or external process."""
import ctypes as C
from ipaddress import ip_address
from struct import pack
from unittest import TestCase, mock

from tools import offline_trace as audit


def socket_event(ip, event=1018, marker=0):
    packed = ip_address(ip).packed
    addr = (pack("<H", 2) + b"\x04\xd2" + packed + bytes(8) if len(packed) == 4
            else pack("<H", 23) + b"\x04\xd2" + bytes(4) + packed + bytes(4))
    offset = 48 if event == 1007 else 44
    return pack("<I", marker) + bytes(offset-8) + pack("<I", len(addr)) + addr


def deliver(trace, payload, event=1018, provider=audit._AFD, pid=24, flags=0x40):
    buf = C.create_string_buffer(payload)
    record = audit._Record(pid=pid, flags=flags, provider=audit._GUID.from_buffer_copy(provider),
                           event=event, data=C.addressof(buf), length=len(payload))
    trace._receive(C.pointer(record))


class TraceTests(TestCase):
    def setUp(self):
        self.trace = audit.NetworkTrace()
        self.trace.watch(24)

    def finish(self):
        self.trace._done = True
        return self.trace.report()

    def test_loopback_tcp_udp_ipv6_and_completions(self):
        for ip, event in (("127.0.0.1", 1018), ("::1", 1021), ("::ffff:127.0.0.1", 1007)):
            deliver(self.trace, socket_event(ip, event), event)
            deliver(self.trace, socket_event(ip, event, marker=1), event)
        deliver(self.trace, "localhost.\0".encode("utf-16-le"), 3006, audit._DNS)
        self.assertEqual(self.finish(), dict(status="PASS", loopback=3, external=0, dns=0,
                                             lost=0, processes=1, issues=[]))

    def test_nonlocal_attempt_fails_even_if_blocked_and_no_control(self):
        for ip, event in (("192.0.2.1", 1018), ("::ffff:192.0.2.1", 1007), ("2001:db8::1", 1021)):
            deliver(self.trace, socket_event(ip, event), event)
        deliver(self.trace, "test.invalid\0".encode("utf-16-le"), 3006, audit._DNS)
        result = self.finish()
        self.assertEqual((result["status"], result["external"], result["dns"]), ("FAIL", 3, 1))
        for private in ("192.0.2.1", "2001:db8", "test.invalid"):
            self.assertNotIn(private, str(result))

    def test_unrelated_pids_and_providers_skip_payload_access(self):
        with mock.patch.object(C, "string_at") as read:
            deliver(self.trace, b"ignored", pid=39)
            deliver(self.trace, b"ignored", event=3006)  # AFD, not a DNS query.
            deliver(self.trace, b"ignored", provider=bytes(16))
            read.assert_not_called()
        self.assertEqual(self.finish()["status"], "INCOMPLETE")

    def test_new_child_registered_before_first_payload_read(self):
        self.trace._watcher = mock.Mock()
        self.trace._watcher.drain.side_effect = lambda pids: pids.add(34)
        deliver(self.trace, socket_event("127.0.0.1"), pid=34)
        self.assertEqual(self.finish()["processes"], 2)
        self.assertEqual(self.finish()["loopback"], 1)

    def test_malformed_payload_or_unknown_layout_cannot_pass(self):
        for raw, flags in ((b"bad", 0x40), (socket_event("127.0.0.1")[:-1], 0x40),
                           (socket_event("127.0.0.1"), 0x20)):
            trace = audit.NetworkTrace()
            trace.watch(24)
            deliver(trace, socket_event("127.0.0.1"))
            deliver(trace, raw, flags=flags)
            trace._done = True
            self.assertEqual(trace.report()["status"], "INCOMPLETE")

    def test_lost_events_and_unfinished_trace_cannot_pass(self):
        deliver(self.trace, socket_event("127.0.0.1"))
        self.assertEqual(self.trace.report()["status"], "INCOMPLETE")
        self.trace._lost = 1
        self.assertEqual(self.finish()["status"], "INCOMPLETE")
