from io import BytesIO
import json
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from PIL import Image
from local_barcodes import generate, scan, wifi_payload
from orchestrator import UtilityRouting
from relay import Relay
from tests.test_access import ScriptedStudio


class LocalBarcodeTests(TestCase):
    def test_qr_and_linear_barcode_decode_to_the_supplied_value(self):
        url = "https://example.org/relay?note=rain"
        png, qr = generate(url)
        self.assertTrue(qr)
        self.assertEqual(scan(png), [{"format": "QR Code", "text": url}])
        png, qr = generate("Relay-fixture 2754", "code 128")
        self.assertFalse(qr)
        self.assertEqual(scan(png), [{"format": "Code 128", "text": "Relay-fixture 2754"}])
        unicode_qr, _ = generate("Hello 世界")
        self.assertEqual(scan(unicode_qr)[0]["text"], "Hello 世界")

    def test_wifi_escapes_delimiters_and_round_trips_without_opening_anything(self):
        payload = wifi_payload("Test;WiFi", "fixture:secret", security="wpa2", hidden=True)
        self.assertEqual(payload, "WIFI:T:WPA;S:Test\\;WiFi;P:fixture\\:secret;H:true;;")
        png, qr = generate(payload)
        self.assertTrue(qr)
        self.assertEqual(scan(png)[0]["text"], payload)
        self.assertEqual(wifi_payload("Open Fixture", security="open"), "WIFI:T:nopass;S:Open Fixture;;")
        with self.assertRaisesRegex(ValueError, "password"):
            wifi_payload("Test", "fixture", security="open")

    def test_validates_check_digits_and_unreadable_images(self):
        png, _ = generate("012345678901", "ean-13")
        self.assertEqual(scan(png)[0]["text"], "0123456789012")
        with self.assertRaises(ValueError):
            generate("0123456789010", "ean13")
        with self.assertRaisesRegex(ValueError, "barcode image"):
            scan(b"not an image")
        blank = BytesIO()
        Image.new("RGB", (256, 256), "white").save(blank, format="PNG")
        self.assertEqual(scan(blank.getvalue()), [])

    def test_auto_generates_and_reads_a_personal_qr_copy(self):
        folder = self.enterContext(TemporaryDirectory())
        relay = Relay(folder, ScriptedStudio())
        self.addCleanup(relay.close)
        owner = relay.auth("desktop", relay.login("desktop", relay.pin)["token"])
        relay.persist("model", "synthetic")
        payload = "https://example.org/pair"
        create = UtilityRouting((dict(tool="barcode", arguments=dict(action="generate", payload=payload)),))
        with mock.patch("orchestrator._utility_steps", return_value=create):
            ticket = relay.dispatch("submit", dict(mode="chat", autoRoute=True,
                                    prompt="Make a scannable square for " + payload), "desktop", owner)
        self.assertTrue(relay.process_one())
        job = relay.job(ticket["id"])
        self.assertEqual(job["state"], "done", job["error"])
        self.assertEqual(job["output"], "Relay-qr-code.png")
        original = relay.desk.read(job["output"])
        read = UtilityRouting((dict(tool="barcode", arguments=dict(action="scan", file=job["output"])),))
        with mock.patch("orchestrator._utility_steps", return_value=read):
            ticket = relay.dispatch("submit", dict(mode="chat", autoRoute=True, files=[job["output"]],
                                    prompt="What link does this attached QR code contain?"), "desktop", owner)
        self.assertTrue(relay.process_one())
        job = relay.job(ticket["id"])
        self.assertEqual(job["state"], "done", job["error"])
        self.assertEqual(json.loads(job["answer"].split("\n", 1)[1].rsplit("\n", 1)[0]),
                         [{"format": "QR Code", "text": payload}])
        self.assertFalse(job["output"])
        self.assertEqual(relay.desk.read("Relay-qr-code.png"), original)

    def test_wifi_fields_verify_even_when_the_model_includes_redundant_syntax(self):
        from orchestrator import _barcode_utility

        job = dict(files=[], prompt='Wi-Fi QR for "Relay Lab", with password "fixture-demo", hidden.')
        answer, (name, raw) = _barcode_utility(None, job, dict(
            action="generate", format="qr", ssid="Relay Lab", password="fixture-demo", hidden=True,
            payload="WIFI:T:WPA;S:wrong network;P:wrong password;;"))
        self.assertIn("read back", answer)
        self.assertEqual(name, "Relay-qr-code.png")
        self.assertEqual(scan(raw)[0]["text"], "WIFI:T:WPA;S:Relay Lab;P:fixture-demo;H:true;;")

    def test_refuses_to_encode_text_the_model_invented(self):
        folder = self.enterContext(TemporaryDirectory())
        relay = Relay(folder, ScriptedStudio())
        self.addCleanup(relay.close)
        owner = relay.auth("desktop", relay.login("desktop", relay.pin)["token"])
        relay.persist("model", "synthetic")
        route = UtilityRouting((dict(tool="barcode", arguments=dict(action="generate", payload="invented")),))
        with mock.patch("orchestrator._utility_steps", return_value=route):
            ticket = relay.dispatch("submit", dict(mode="chat", autoRoute=True,
                                    prompt="Make a QR code for this"), "desktop", owner)
        self.assertTrue(relay.process_one())
        job = relay.job(ticket["id"])
        self.assertEqual(job["state"], "done")
        self.assertIn("Supply the exact text", job["answer"])
        self.assertFalse(job["output"])
