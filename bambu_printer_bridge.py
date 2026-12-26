"""On-demand Bambu P1S status and controls using LAN MQTT over TLS.

Enable LAN Only mode, and Developer Mode on firmware that requires it for
third-party MQTT controls. Set BAMBU_IP, BAMBU_ACCESS_CODE and BAMBU_SERIAL
from the printer's network and device screens. The printer presents its own
certificate. Set BAMBU_CERT_SHA256 to a SHA-256 fingerprint obtained from a
trusted printer certificate to verify its identity before sending the code.
With no pin, use a trusted LAN because TLS only encrypts the connection.

    printer = BambuPrinterBridge()
    status = printer.get_status()
    printer.send_command("light_on")
    printer.send_command("pause", confirm=True)
    printer.send_command("resume")
    printer.send_command("stop", confirm=True)  # Cancels the active job.

Call get_status() on demand. It requests a full P1 snapshot, which should
not be used as a tight polling loop. Unreported temperatures and filament
estimates are None. A chamber temperature field is raw firmware telemetry
when present. The stock P1S has no dedicated chamber temperature sensor.
BambuPrinterError gives setup or communication guidance.
A command can take effect even if its reply is lost. Check the printer
before repeating an action with an uncertain outcome.

Protocol notes: https://github.com/Doridian/OpenBambuAPI/blob/main/mqtt.md
Vendor setup: https://wiki.bambulab.com/en/knowledge-sharing/enable-developer-mode
"""

from contextlib import contextmanager
import hashlib
import ipaddress
import json
import math
import os
import re
import secrets
import socket
import ssl
import time


class BambuPrinterError(RuntimeError):
    """Setup, transport, or printer command failure."""


def _object(value):
    return value if isinstance(value, dict) else {}


def _objects(value):
    return (item for item in value if isinstance(item, dict)) if isinstance(value, list) else ()


def _number(value, minimum=None, maximum=None):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number):
        return None
    if (minimum is not None and number < minimum) or (maximum is not None and number > maximum):
        return None
    return int(number) if number.is_integer() else number


def parse_telemetry(payload):
    """Normalize a decoded MQTT status report or its inner print object."""
    if not isinstance(payload, dict):
        raise ValueError("Bambu telemetry must be a JSON object.")
    report = payload.get("print", payload)
    if not isinstance(report, dict):
        raise ValueError("Bambu print telemetry must be a JSON object.")
    trays = []
    for unit in _objects(_object(report.get("ams")).get("ams")):
        for tray in _objects(unit.get("tray")):
            color = tray.get("tray_color")
            if isinstance(color, str) and re.fullmatch(r"[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", color):
                color = "#" + color.upper()
            else:
                color = None
            trays.append({
                "ams_id": unit.get("id"),
                "tray_id": tray.get("id"),
                "filament_type": tray.get("tray_type") or None,
                "color": color,
                "remaining_percent": _number(tray.get("remain"), 0, 100),
            })

    state = report.get("gcode_state")
    job_id = report.get("subtask_id")
    if isinstance(job_id, (str, int)) and str(job_id) not in {"", "0"} and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", str(job_id)):
        identity = {"job_id": str(job_id)}
    else:
        identity = {}
    job = report.get("subtask_name") or report.get("gcode_file") or None
    if isinstance(state, str) and state.upper() in {"IDLE", "FINISH", "FAILED"}:
        job = None
    current_tray = _number(_object(report.get("ams")).get("tray_now"), 0, 15)
    return {
        **({"current_tray": current_tray} if type(current_tray) is int else {}),
        "nozzle_temp_c": _number(report.get("nozzle_temper")),
        "bed_temp_c": _number(report.get("bed_temper")),
        **({"nozzle_target_c": _number(report["nozzle_target_temper"], 0, 300)}
           if "nozzle_target_temper" in report else {}),
        **({"bed_target_c": _number(report["bed_target_temper"], 0, 120)}
           if "bed_target_temper" in report else {}),
        **({"print_error": _print_error(report["print_error"])} if "print_error" in report else {}),
        "chamber_temp_c": _number(report.get("chamber_temper")),
        "progress_percent": _number(report.get("mc_percent"), 0, 100),
        "remaining_minutes": _number(report.get("mc_remaining_time"), 0),
        "job_name": job,
        **identity,
        "print_state": state,
        "ams_trays": trays,
    }


def active_material(snapshot):
    slot = snapshot.get("current_tray")
    if type(slot) is not int:
        return None
    for tray in snapshot.get("ams_trays", ()):
        unit = _number(tray.get("ams_id"), 0, 3)
        index = _number(tray.get("tray_id"), 0, 3)
        material = tray.get("filament_type")
        if (type(unit) is int and type(index) is int and 4 * unit + index == slot
                and isinstance(material, str) and material.isprintable()):
            return material[:40]
    return None


def _print_error(value):
    if isinstance(value, str) and re.fullmatch(r"(?:0x)?[0-9a-fA-F]{8}", value) and (
            value.startswith("0") or not value.isdecimal()):
        return int(value.removeprefix("0x"), 16)
    number = _number(value, 0, 0xFFFFFFFF)
    return number if type(number) is int else None


def build_command(action, *, confirm=False, sequence_id="0"):
    """Build an allowlisted request. Pause and stop require explicit confirmation."""
    sequence_id = str(sequence_id)
    if not re.fullmatch(r"[0-9]{1,10}", sequence_id):
        raise ValueError("Use a numeric Bambu command sequence ID.")
    if action in {"light_on", "light_off"}:
        return {"system": {
            "sequence_id": sequence_id, "command": "ledctrl",
            "led_node": "chamber_light", "led_mode": action.removeprefix("light_"),
            "led_on_time": 500, "led_off_time": 500, "loop_times": 1, "interval_time": 1000,
        }}
    if action in {"pause", "resume", "stop"}:
        if action == "pause" and confirm is not True:
            raise BambuPrinterError("Pausing changes the active print. Pass confirm=True to send it.")
        if action == "stop" and confirm is not True:
            raise BambuPrinterError("Stopping cancels the active print. Pass confirm=True to send it.")
        return {"print": {"sequence_id": sequence_id, "command": action, "param": ""}}
    raise ValueError("Use light_on, light_off, pause, resume, or stop.")


_MAX_PACKET = 2 * 1024 * 1024
_LAN_NETWORKS = tuple(map(ipaddress.ip_network, (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
    "fc00::/7", "fe80::/10",
)))


def _mqtt_string(value):
    raw = value.encode("utf-8")
    return len(raw).to_bytes(2, "big") + raw


def _packet(header, body):
    length = len(body)
    encoded_length = bytearray()
    while length >= 128:
        length, digit = divmod(length, 128)
        encoded_length.append(digit | 128)
    encoded_length.append(length)
    return bytes([header]) + encoded_length + body


class _MQTTSession:
    """The MQTT 3.1.1 subset needed for one printer request."""

    def __init__(self, connection, deadline, serial):
        self._connection = connection
        self._deadline = deadline
        self._request_topic = f"device/{serial}/request"
        self._report_topic = f"device/{serial}/report".encode("utf-8")

    def _set_timeout(self):
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        self._connection.settimeout(remaining)

    def _write(self, header, body=b""):
        self._set_timeout()
        self._connection.sendall(_packet(header, body))

    def _read_exactly(self, size):
        result = bytearray()
        while len(result) < size:
            self._set_timeout()
            chunk = self._connection.recv(size - len(result))
            if not chunk:
                raise OSError("MQTT connection closed.")
            result.extend(chunk)
        return bytes(result)

    def _read(self):
        header = self._read_exactly(1)[0]
        length = 0
        for shift in range(0, 28, 7):
            digit = self._read_exactly(1)[0]
            length += (digit & 127) << shift
            if digit < 128:
                if length > _MAX_PACKET:
                    break
                return header, self._read_exactly(length)
        raise BambuPrinterError("The printer sent an invalid or oversized MQTT packet.")

    def connect(self, access_code):
        # Clean session, username and password, zero keep-alive for this brief session.
        credentials = _mqtt_string("relay-" + secrets.token_hex(6))
        credentials += _mqtt_string("bblp") + _mqtt_string(access_code)
        self._write(0x10, _mqtt_string("MQTT") + b"\x04\xc2\x00\x00" + credentials)
        if self._read() != (0x20, b"\x00\x00"):
            raise BambuPrinterError("The printer refused MQTT login. Check the LAN access code and printer mode.")

        self._write(0x82, b"\x00\x01" + _mqtt_string(self._report_topic.decode("utf-8")) + b"\x00")
        if self._read() != (0x90, b"\x00\x01\x00"):
            raise BambuPrinterError("The printer refused the report subscription. Check the serial and printer mode.")

    def publish(self, payload):
        body = _mqtt_string(self._request_topic) + b"\x00\x02"
        self._write(0x32, body + json.dumps(payload, separators=(",", ":")).encode("utf-8"))

    def reports(self):
        while True:
            header, body = self._read()
            # This client subscribes at QoS 0. Skip PUBACK and retained reports.
            if header != 0x30 or len(body) < 2:
                continue
            size = int.from_bytes(body[:2], "big")
            if body[2:2 + size] != self._report_topic:
                continue
            try:
                report = json.loads(body[2 + size:])
            except (ValueError, UnicodeError):
                continue
            if isinstance(report, dict):
                yield report

    def disconnect(self):
        self._write(0xE0)


class BambuPrinterBridge:
    """Use explicit settings when supplied, with environment defaults."""

    def __init__(self, *, ip=None, access_code=None, serial=None, cert_sha256=None, timeout=10.0):
        self._ip = ip if ip is not None else os.getenv("BAMBU_IP")
        self._access_code = access_code if access_code is not None else os.getenv("BAMBU_ACCESS_CODE")
        self._serial = serial if serial is not None else os.getenv("BAMBU_SERIAL")
        self._cert_sha256 = cert_sha256 if cert_sha256 is not None else os.getenv("BAMBU_CERT_SHA256")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be a positive number of seconds.")
        self._timeout = timeout

    def _check_settings(self):
        if not all(value and value.strip() for value in (self._ip, self._access_code, self._serial)):
            raise BambuPrinterError(
                "Set BAMBU_IP, BAMBU_ACCESS_CODE, and BAMBU_SERIAL from your printer. "
                "Enable LAN Only mode and Developer Mode if your firmware requires it for MQTT control."
            )
        try:
            address = ipaddress.ip_address(self._ip)
        except ValueError:
            raise BambuPrinterError("BAMBU_IP must be the printer's private LAN IP address.") from None
        if not any(address in network for network in _LAN_NETWORKS):
            raise BambuPrinterError("BAMBU_IP must be the printer's private LAN IP address.")
        if not re.fullmatch(r"[a-zA-Z0-9]{1,64}", self._serial):
            raise BambuPrinterError("BAMBU_SERIAL must be the alphanumeric printer serial.")
        if "\x00" in self._access_code or len(self._access_code.encode("utf-8")) > 65535:
            raise BambuPrinterError("BAMBU_ACCESS_CODE must be a valid printer LAN access code.")
        pin = (self._cert_sha256 or "").replace(":", "").lower()
        if pin and not re.fullmatch(r"[a-f0-9]{64}", pin):
            raise BambuPrinterError("BAMBU_CERT_SHA256 must be a SHA-256 certificate fingerprint.")
        return str(address), pin

    @contextmanager
    def _session(self):
        address, pin = self._check_settings()
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        deadline = time.monotonic() + self._timeout
        try:
            with socket.create_connection((address, 8883), self._timeout) as connection:
                connection.settimeout(max(0.001, deadline - time.monotonic()))
                with context.wrap_socket(connection, server_hostname=address) as tls:
                    if pin and hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest() != pin:
                        raise BambuPrinterError("The printer certificate does not match BAMBU_CERT_SHA256.")
                    session = _MQTTSession(tls, deadline, self._serial)
                    session.connect(self._access_code)
                    try:
                        yield session
                    finally:
                        try:
                            session.disconnect()
                        except OSError:
                            pass
        except TimeoutError:
            raise BambuPrinterError(
                "Timed out waiting for the printer. Check LAN access, Developer Mode, and the current printer state."
            ) from None
        except OSError:
            raise BambuPrinterError(
                "Could not communicate with the printer on LAN MQTT port 8883. Check the current printer state."
            ) from None

    def get_status(self):
        """Return a normalized full P1 status snapshot."""
        with self._session() as session:
            session.publish({"pushing": {
                "command": "pushall", "sequence_id": "0", "version": 1, "push_target": 1,
            }})
            for report in session.reports():
                snapshot = _object(report.get("print"))
                if snapshot.get("command") != "push_status":
                    continue
                marker = snapshot.get("msg")
                if marker in (0, "0") or (
                    marker is None and {"gcode_state", "nozzle_temper", "bed_temper"} <= snapshot.keys()
                ):
                    return parse_telemetry(snapshot)

    def send_command(self, action, *, confirm=False):
        """Send one command and return the matching successful printer reply."""
        sequence = str(secrets.randbelow(2**31 - 1) + 1)
        payload = build_command(action, confirm=confirm, sequence_id=sequence)
        section, request = next(iter(payload.items()))
        with self._session() as session:
            session.publish(payload)
            for report in session.reports():
                reply = _object(report.get(section))
                if str(reply.get("sequence_id")) != sequence:
                    continue
                if reply.get("command", request["command"]) != request["command"]:
                    continue
                result = str(reply.get("result") or "").casefold()
                if result == "success":
                    return reply
                if result:
                    raise BambuPrinterError("The printer rejected the command. Check printer state and Developer Mode.")
