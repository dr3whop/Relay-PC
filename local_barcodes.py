"""Encode supplied text and read barcode images locally."""
from io import BytesIO
import re

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError
import segno
import zxingcpp

from desk import SIZES, check


_FORMATS = {
    "qr": zxingcpp.BarcodeFormat.QRCode,
    "code128": zxingcpp.BarcodeFormat.Code128,
    "code39": zxingcpp.BarcodeFormat.Code39,
    "ean13": zxingcpp.BarcodeFormat.EAN13,
    "datamatrix": zxingcpp.BarcodeFormat.DataMatrix,
    "pdf417": zxingcpp.BarcodeFormat.PDF417,
}
_AUTH = {"wpa": "WPA", "wpa2": "WPA", "wep": "WEP", "open": "nopass", "nopass": "nopass"}
_MAX_PIXELS = 16_000_000
_MAX_RESULTS = 16


def _value(value):
    escaped = "".join("\\" + character if character in '\\;,":' else character for character in value)
    if re.fullmatch(r"(?:[0-9a-f]{2})+", value, re.I):
        return '"' + escaped + '"'
    return escaped


def wifi_payload(ssid, password="", *, security="wpa", hidden=False):
    check(isinstance(ssid, str) and ssid.isprintable() and 0 < len(ssid.encode("utf-8")) <= 32,
          "Provide the exact Wi-Fi network name, up to 32 UTF-8 bytes.")
    check(isinstance(security, str) and security.casefold() in _AUTH and type(hidden) is bool,
          "Choose WPA, WPA2, WEP, or open for the Wi-Fi code.")
    auth = _AUTH[security.casefold()]
    check(isinstance(password, str) and len(password) <= 128 and (not password or password.isprintable())
          and bool(password) == (auth != "nopass"),
          "Provide a password for secured Wi-Fi, or choose open for a network with no password.")
    fields = [f"T:{auth}", f"S:{_value(ssid)}"]
    if password:
        fields.append(f"P:{_value(password)}")
    if hidden:
        fields.append("H:true")
    return "WIFI:" + ";".join(fields) + ";;"


def _symbols(image, **options):
    return zxingcpp.read_barcodes(image, text_mode=zxingcpp.TextMode.Plain, **options)


def generate(payload, format="qr"):
    check(isinstance(payload, str) and payload.strip() and "\x00" not in payload
          and len(payload.encode("utf-8")) <= 1800, "Provide up to 1,800 UTF-8 bytes to encode.")
    check(isinstance(format, str), "Choose a barcode format.")
    name = re.sub(r"[\s-]", "", format.casefold())
    if name == "qrcode":
        name = "qr"
    check(name in _FORMATS, "Choose QR, Code 128, Code 39, EAN-13, Data Matrix, or PDF417.")
    output = BytesIO()
    try:
        if name == "qr":
            segno.make_qr(payload, error="m").save(output, kind="png", scale=6, border=4)
            expected = payload
        else:
            check(len(payload) <= 128 and payload.isascii() and payload.isprintable(),
                  "Use up to 128 printable ASCII characters for this barcode format.")
            if name == "ean13":
                check(re.fullmatch(r"[0-9]{12,13}", payload), "Enter 12 or 13 EAN-13 digits.")
            try:
                barcode = zxingcpp.create_barcode(payload, _FORMATS[name])
            except ValueError as error:
                raise ValueError("The supplied value does not match the selected barcode format.") from error
            bitmap = np.asarray(zxingcpp.write_barcode_to_image(barcode, scale=3))
            Image.fromarray(bitmap).save(output, format="PNG")
            expected = barcode.text if name == "ean13" and len(payload) == 12 else payload
        raw = output.getvalue()
        with Image.open(BytesIO(raw)) as image:
            results = _symbols(image, formats=_FORMATS[name], is_pure=True)
        check(len(results) == 1 and results[0].text == expected,
              "The generated barcode could not be read back reliably.")
        return raw, name == "qr"
    except (segno.DataOverflowError, OSError, RuntimeError) as error:
        raise ValueError("The supplied content could not be encoded in that format.") from error


def scan(raw):
    check(type(raw) is bytes and 0 < len(raw) <= SIZES, "Attach one image up to 8 MB.")
    try:
        with Image.open(BytesIO(raw)) as image:
            check(image.format in {"PNG", "JPEG", "WEBP", "GIF", "BMP"}
                  and 0 < image.width * image.height <= _MAX_PIXELS,
                  "Choose a supported image with at most 16 million pixels.")
            results = _symbols(ImageOps.exif_transpose(image).convert("L"))
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, RuntimeError) as error:
        raise ValueError("Could not read this barcode image.") from error
    check(len(results) <= _MAX_RESULTS and all(len(code.bytes) <= 4096 for code in results),
          "Crop the image to a smaller set of codes.")
    return [{"format": str(code.format), "text": code.text} for code in results]
