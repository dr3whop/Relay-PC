"""Small synthetic raster fixtures for Relay's image validation and model transport."""
from base64 import b64decode
from io import BytesIO
from random import Random
from struct import pack
import tempfile
import unittest
from zlib import crc32

from PIL import Image

from desk import Desk, OUT_TYPES, TYPES
from vision_images import IMAGE_TYPES, image_url, validate_image


def raster(fmt="PNG", size=(8, 4), *, color=(90, 80, 70), **options):
    stream = BytesIO()
    mode = "RGBA" if len(color) == 4 else "RGB"
    with Image.new(mode, size, color) as fixture:
        fixture.save(stream, fmt, **options)
    return stream.getvalue()


def decode(url):
    prefix, data = url.split(",", 1)
    image = Image.open(BytesIO(b64decode(data, validate=True)))
    image.load()
    assert prefix == f"data:image/{image.format.lower()};base64"
    return image


class VisionInputs(unittest.TestCase):
    def test_accepted_uploads_and_unchanged_downloads(self):
        self.assertEqual(IMAGE_TYPES, {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"})
        self.assertTrue(IMAGE_TYPES <= TYPES)
        self.assertFalse(IMAGE_TYPES & OUT_TYPES)
        with tempfile.TemporaryDirectory() as directory:
            desk = Desk(directory)
            for ext in sorted(IMAGE_TYPES):
                with self.subTest(ext=ext):
                    data = raster("JPEG" if ext == ".jpg" else ext[1:].upper())
                    self.assertIsNone(validate_image(data, ext))
                    name = desk.store("Sample 1" + ext.upper(), data, upload=True)
                    self.assertEqual(desk.read(name), data)
                    with decode(image_url(data, ext)) as decoded:
                        self.assertEqual(decoded.size, (8, 4))
                        self.assertEqual(decoded.mode, "RGB")
            self.assertEqual(len(desk.listing()), len(IMAGE_TYPES))

    def test_no_unsupported_corrupt_or_renamed_inputs_stored(self):
        with tempfile.TemporaryDirectory() as directory:
            desk = Desk(directory)
            for data, ext in [(b"<svg/>", ".png"), (b"", ".jpeg"), (b"text", ".webp"),
                              (raster(), ".gif"), (raster("JPEG"), ".png"),
                              (raster()[:-16], ".png"), (raster()[:-1], ".png"),
                              (raster("GIF")[:-1], ".gif"), (raster("JPEG")[:-20], ".jpg"),
                              (raster("BMP")[:-12], ".bmp"), (raster(), ".svg")]:
                with self.subTest(ext=ext, length=len(data)):
                    with self.assertRaises(ValueError):
                        desk.store("wrong" + ext, data, upload=True)
                    with self.assertRaises(ValueError):
                        image_url(data, ext)
            self.assertEqual(desk.listing(), [])

    def test_declared_size_limits_before_pixel_decode(self):
        # Rewrite only IHDR and its CRC instead of allocating a giant bitmap.
        for width, height in [(17000, 4), (7000, 6000), (50000, 50000)]:
            data = bytearray(raster())
            data[16:24] = pack(">II", width, height)
            data[29:33] = pack(">I", crc32(data[12:29]))
            with self.assertRaisesRegex(ValueError, "smaller"):
                validate_image(bytes(data), ".png")

    def test_rotation_and_metadata(self):
        exif = Image.Exif()
        exif[274] = 6
        exif[315] = "private camera label"
        data = raster("JPEG", size=(120, 80), exif=exif)
        for thumbnail in (False, True):
            with decode(image_url(data, ".jpeg", thumbnail)) as frame:
                self.assertEqual(frame.size, (80, 120))
                self.assertFalse(frame.getexif())
                self.assertNotIn("exif", frame.info)

    def test_only_first_frame_and_transparency(self):
        with Image.new("RGB", (8, 4), "blue") as second:
            data = raster("GIF", color=(255, 0, 0), save_all=True, append_images=[second])
        with decode(image_url(data, ".gif")) as frame:
            self.assertEqual(frame.n_frames, 1)
            self.assertEqual(frame.getpixel((0, 0)), (255, 0, 0))
        with decode(image_url(raster(color=(0, 0, 0, 0)), ".PNG")) as frame:
            self.assertEqual(frame.getpixel((0, 0)), (255, 255, 255))

    def test_screenshot_dimensions_and_thumbnail_budget(self):
        data = raster(size=(4096, 1024))
        url = image_url(data, ".png")
        self.assertTrue(url.startswith("data:image/png;base64,"))
        self.assertLessEqual(len(url), 3 * 1024 * 1024)
        with decode(url) as frame:
            self.assertEqual(frame.size, (2048, 512))
        with decode(image_url(data, ".png", True)) as thumb:
            self.assertEqual(thumb.size, (320, 80))
        stream = BytesIO()
        with Image.frombytes("RGB", (320, 320), Random(7).randbytes(320 * 320 * 3)) as noisy:
            noisy.save(stream, "PNG")
        small = image_url(stream.getvalue(), ".png", True)
        self.assertTrue(small.startswith("data:image/jpeg;base64,"))
        self.assertLessEqual(len(small), 128 * 1024)


if __name__ == "__main__":
    unittest.main()
