import hashlib
import io
import json
import os
import socket
import unittest
from unittest.mock import patch

import bambu_printer_bridge as bambu
import google_home_bridge as google


class GoogleHomeTests(unittest.TestCase):
    def setUp(self):
        self.bridge = google.GoogleHomeBridge(
            home_assistant_url="http://192.168.1.50:8123",
            home_assistant_token="test-token",
            relay_url="http://100.64.0.2:3000",
            relay_user="test-user",
        )

    def mock_response(self, data):
        opener = self.enterContext(patch.object(google, "_local_opener")).return_value
        opener.open.return_value.__enter__.return_value.read.return_value = json.dumps(data).encode()
        return opener.open

    def test_list_entities_and_read_sensor(self):
        state = {"entity_id": "sensor.room_temperature", "state": "21.5", "attributes": {"unit_of_measurement": "°C"}}
        opened = self.mock_response([state])
        self.assertEqual(self.bridge.list_entities(), [state])
        request = opened.call_args.args[0]
        self.assertEqual(request.full_url, "http://192.168.1.50:8123/api/states")
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-token")

        opened.return_value.__enter__.return_value.read.return_value = json.dumps(state).encode()
        self.assertEqual(self.bridge.get_state("sensor.room_temperature"), state)
        self.assertTrue(opened.call_args.args[0].full_url.endswith("/api/states/sensor.room_temperature"))

    def test_call_services(self):
        opened = self.mock_response([])
        services = {
            "light.turn_on": {"entity_id": "light.porch"},
            "switch.turn_off": {"entity_id": "switch.desk"},
            "climate.set_temperature": {"entity_id": "climate.hall", "temperature": 21.5},
            "tts.google_translate_say": {"entity_id": "media_player.kitchen", "message": "Dinner"},
            "notify.mobile_app_phone": {"message": "Dinner"},
        }
        for service, data in services.items():
            with self.subTest(service=service):
                self.assertEqual(self.bridge.call_service(service, data), [])
                request = opened.call_args.args[0]
                self.assertEqual(request.get_method(), "POST")
                self.assertTrue(request.full_url.endswith("/api/services/" + service.replace(".", "/")))
                self.assertEqual(json.loads(request.data), data)
        self.bridge.call_service("weather.get_forecasts", return_response=True)
        self.assertTrue(opened.call_args.args[0].full_url.endswith("/weather/get_forecasts?return_response"))

    def test_assistant_commands_and_broadcast(self):
        opened = self.mock_response({"success": True})
        commands = {
            "turn on the outside lights": {"command": "turn on the outside lights", "user": "test-user"},
            "broadcast dinner is ready": {
                "command": "dinner is ready", "broadcast": True, "user": "test-user",
            },
        }
        for command, data in commands.items():
            with self.subTest(command=command):
                self.assertEqual(self.bridge.send_text_command(command), {"success": True})
                request = opened.call_args.args[0]
                self.assertEqual(request.full_url, "http://100.64.0.2:3000/assistant")
                self.assertEqual(request.get_method(), "POST")
                self.assertEqual(json.loads(request.data), data)
                self.assertIsNone(request.get_header("Authorization"))

    def test_unconfigured_setup(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(google, "_local_opener") as opener:
            bridge = google.GoogleHomeBridge()
            with self.assertRaisesRegex(google.GoogleHomeError, "HOME_ASSISTANT_URL and HOME_ASSISTANT_TOKEN"):
                bridge.list_entities()
            with self.assertRaisesRegex(google.GoogleHomeError, "GOOGLE_ASSISTANT_RELAY_URL"):
                bridge.send_text_command("turn on the outside lights")
            opener.assert_not_called()

    def test_environment_configuration(self):
        with patch.dict(os.environ, {
            "HOME_ASSISTANT_URL": "http://192.168.1.50:8123/api/",
            "HOME_ASSISTANT_TOKEN": "env-token",
            "GOOGLE_ASSISTANT_RELAY_URL": "http://100.64.0.2:3000/custom",
        }, clear=True):
            bridge = google.GoogleHomeBridge()
        opened = self.mock_response([])
        bridge.list_entities()
        self.assertEqual(opened.call_args.args[0].full_url, "http://192.168.1.50:8123/api/states")
        self.assertEqual(opened.call_args.args[0].get_header("Authorization"), "Bearer env-token")
        bridge.send_text_command("turn off the lights")
        self.assertEqual(opened.call_args.args[0].full_url, "http://100.64.0.2:3000/custom")

    def test_public_or_mixed_dns_is_rejected(self):
        addresses = [
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("192.168.1.50", 8123)),
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("203.0.113.2", 8123)),
        ]
        with (
            patch.object(google.socket, "getaddrinfo", return_value=addresses),
            patch.object(google, "_local_opener") as opener,
        ):
            with self.assertRaisesRegex(google.GoogleHomeError, "local, private, or Tailscale"):
                self.bridge.list_entities()
            opener.assert_not_called()

    def test_http_redirect_is_blocked_without_another_connection(self):
        incoming = io.BytesIO(
            b"HTTP/1.1 302 Found\r\nLocation: http://203.0.113.2/\r\nContent-Length: 0\r\n\r\n"
        )
        with (
            patch.object(google.socket, "getaddrinfo", return_value=[
                (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("192.168.1.50", 8123)),
            ]) as resolve,
            patch.object(google.socket, "socket") as create_socket,
        ):
            connection = create_socket.return_value
            connection.makefile.return_value = incoming
            with self.assertRaisesRegex(google.GoogleHomeError, "HTTP 302"):
                self.bridge.list_entities()
            resolve.assert_called_once()
            connection.connect.assert_called_once_with(("192.168.1.50", 8123))
            self.assertIn(b"Authorization: Bearer test-token", connection.sendall.call_args.args[0])


def mqtt_frame(header, body):
    length, digit = divmod(len(body), 128)
    if length:
        return bytes((header, digit | 128, length)) + body
    return bytes((header, digit)) + body


def printer_report(report, *, topic=b"device/TESTP1S/report", header=0x30):
    return mqtt_frame(header, len(topic).to_bytes(2, "big") + topic + json.dumps(report).encode())


class BambuTests(unittest.TestCase):
    def setUp(self):
        self.printer = bambu.BambuPrinterBridge(ip="192.168.1.51", access_code="12345678", serial="TESTP1S")

    def mock_mqtt(self, frames, *, login=b"\x20\x02\x00\x00"):
        incoming = io.BytesIO(login + b"\x90\x03\x00\x01\x00" + frames)
        connect = self.enterContext(patch.object(bambu.socket, "create_connection"))
        context = self.enterContext(patch.object(bambu.ssl, "SSLContext")).return_value
        tls = context.wrap_socket.return_value.__enter__.return_value
        tls.recv.side_effect = lambda size: incoming.read(min(size, 17))
        return connect, tls

    def test_p1_status_request_and_ams_parsing(self):
        full_status = {"print": {
            "command": "push_status", "msg": 0, "gcode_state": "RUNNING",
            "nozzle_temper": 219.75, "bed_temper": "60", "chamber_temper": 32,
            "mc_percent": 42, "mc_remaining_time": "17", "subtask_name": "Bracket",
            "ams": {"ams": [{"id": "0", "tray": [
                {"id": "0", "tray_type": "PLA", "tray_color": "fe8010ff", "remain": "38"},
                {"id": "1", "tray_type": "PETG", "tray_color": "010203", "remain": -1},
                {"id": "2"},
            ]}]},
        }}
        connect, tls = self.mock_mqtt(
            printer_report(full_status, header=0x31)
            + printer_report(full_status, topic=b"device/OTHER/report")
            + printer_report({"print": {"command": "push_status", "msg": 1, "mc_percent": 12}})
            + b"\x40\x02\x00\x02" + printer_report(full_status)
        )
        self.assertEqual(self.printer.get_status(), {
            "nozzle_temp_c": 219.75, "bed_temp_c": 60, "chamber_temp_c": 32,
            "progress_percent": 42, "remaining_minutes": 17, "job_name": "Bracket", "print_state": "RUNNING",
            "ams_trays": [
                {"ams_id": "0", "tray_id": "0", "filament_type": "PLA", "color": "#FE8010FF", "remaining_percent": 38},
                {"ams_id": "0", "tray_id": "1", "filament_type": "PETG", "color": "#010203", "remaining_percent": None},
                {"ams_id": "0", "tray_id": "2", "filament_type": None, "color": None, "remaining_percent": None},
            ],
        })
        connect.assert_called_once_with(("192.168.1.51", 8883), 10.0)
        connect_packet, subscribe, publish, disconnect = [call.args[0] for call in tls.sendall.call_args_list]
        self.assertIn(b"\x00\x04MQTT\x04\xc2\x00\x00", connect_packet)
        self.assertTrue(connect_packet.endswith(b"\x00\x04bblp\x00\x0812345678"))
        self.assertIn(b"device/TESTP1S/report", subscribe)
        self.assertIn(b"device/TESTP1S/request", publish)
        self.assertEqual(json.loads(publish[publish.index(b"{"):])["pushing"]["command"], "pushall")
        self.assertEqual(disconnect, b"\xe0\x00")

    def test_missing_and_invalid_telemetry(self):
        parsed = bambu.parse_telemetry({
            "gcode_state": "IDLE", "gcode_file": "stale.gcode",
            "nozzle_temper": "NaN", "mc_percent": 107, "mc_remaining_time": -1, "ams": None,
        })
        self.assertIsNone(parsed["nozzle_temp_c"])
        self.assertIsNone(parsed["chamber_temp_c"])
        self.assertIsNone(parsed["progress_percent"])
        self.assertIsNone(parsed["remaining_minutes"])
        self.assertIsNone(parsed["job_name"])
        self.assertEqual(parsed["ams_trays"], [])

    def test_command_waits_for_matching_printer_reply(self):
        reply = {"print": {"sequence_id": "42", "result": "SUCCESS"}}
        _, tls = self.mock_mqtt(
            b"\x40\x02\x00\x02"
            + printer_report({"print": {"command": "pause", "sequence_id": "99", "result": "failed"}})
            + printer_report(reply)
        )
        with patch.object(bambu.secrets, "randbelow", return_value=41):
            self.assertEqual(self.printer.send_command("pause", confirm=True), reply["print"])
        publish = tls.sendall.call_args_list[2].args[0]
        self.assertEqual(json.loads(publish[publish.index(b"{"):]), {
            "print": {"sequence_id": "42", "command": "pause", "param": ""},
        })

    def test_printer_rejection_is_reported(self):
        reply = {"print": {"command": "resume", "sequence_id": "42", "result": "FAIL"}}
        self.mock_mqtt(printer_report(reply))
        with patch.object(bambu.secrets, "randbelow", return_value=41):
            with self.assertRaisesRegex(bambu.BambuPrinterError, "rejected"):
                self.printer.send_command("resume")

    def test_fixed_commands_and_stop_confirmation(self):
        for mode in ("on", "off"):
            command = bambu.build_command(f"light_{mode}")["system"]
            self.assertEqual((command["led_node"], command["led_mode"]), ("chamber_light", mode))
        self.assertEqual(bambu.build_command("resume")["print"]["command"], "resume")
        self.assertEqual(bambu.build_command("stop", confirm=True)["print"]["command"], "stop")
        with patch.object(bambu.socket, "create_connection") as connect:
            for confirm in (False, "yes", 1):
                with self.assertRaisesRegex(bambu.BambuPrinterError, "confirm=True"):
                    self.printer.send_command("stop", confirm=confirm)
            with self.assertRaises(ValueError):
                self.printer.send_command("gcode_line")
            connect.assert_not_called()

    def test_certificate_mismatch_stops_before_login(self):
        _, tls = self.mock_mqtt(b"")
        tls.getpeercert.return_value = b"unexpected certificate"
        printer = bambu.BambuPrinterBridge(
            ip="192.168.1.51", access_code="12345678", serial="TESTP1S",
            cert_sha256=hashlib.sha256(b"expected certificate").hexdigest(),
        )
        with self.assertRaisesRegex(bambu.BambuPrinterError, "BAMBU_CERT_SHA256"):
            printer.get_status()
        tls.sendall.assert_not_called()

    def test_missing_config_or_non_lan_address_does_not_connect(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(bambu.socket, "create_connection") as connect:
            with self.assertRaisesRegex(bambu.BambuPrinterError, "BAMBU_IP, BAMBU_ACCESS_CODE, and BAMBU_SERIAL"):
                bambu.BambuPrinterBridge().get_status()
            with self.assertRaisesRegex(bambu.BambuPrinterError, "private LAN IP"):
                bambu.BambuPrinterBridge(ip="203.0.113.2", access_code="12345678", serial="TESTP1S").get_status()
            connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
