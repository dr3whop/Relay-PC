"""Synthetic images, temporary Relay profiles and no running services."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
from unittest import TestCase, mock

from PIL import Image, ImageOps

import crop_sources
from relay import Relay
from tests.test_vision_images import raster


RECT = dict(x=1, y=1, width=3, height=2, sourceWidth=6, sourceHeight=4)
RATIOS = dict(x=1 / 6, y=1 / 4, width=3 / 6, height=2 / 4)


def pattern(fmt="PNG", **options):
    out = BytesIO()
    mode = "RGBA" if fmt == "PNG" else "RGB"
    with Image.new(mode, (6, 4)) as image:
        for x in range(image.width):
            for y in range(image.height):
                color = (40 * x, 60 * y, 120)
                image.putpixel((x, y), color + (x * 30,) if mode == "RGBA" else color)
        image.save(out, fmt, **options)
    return out.getvalue()


class CropSourceTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.core = Relay(self.root)
        self.addCleanup(lambda: self.core.close())
        crop_sources.migrate(self.core.db)
        self.token = self.core.login("desktop", self.core.pin)["token"]
        self.session = self.core.auth("desktop", self.token)
        self.raw = pattern()
        self.source = self.core.upload("Original.png", self.raw, "owner")
        self.digest = sha256(self.raw).hexdigest()

    def save(self, **options):
        request = dict(session=self.session, project="owner", source=self.source, source_sha256=self.digest,
                       rect=RECT, crop_name="Area.png")
        return crop_sources.save(self.core, **(request | options))

    def lookup(self, name="Area.png", project="owner"):
        return crop_sources.lookup(self.core, project, name)

    def test_exact_rgba_pixels_preserve_original_and_provenance_after_restart(self):
        result = self.save(rect={**RECT, "normalized": RATIOS})
        self.assertEqual(result["name"], "Area.png")
        self.assertTrue(result["verified"])
        self.assertEqual((result["source"], result["sourceSha256"]), (self.source, self.digest))
        self.assertEqual(result["crop"], RECT)
        self.assertEqual(self.core.desk.read(self.source), self.raw)
        crop = self.core.desk.read(result["name"])
        self.assertEqual(sha256(crop).hexdigest(), result["sha256"])
        with Image.open(BytesIO(crop)) as image, Image.open(BytesIO(self.raw)) as original:
            self.assertEqual((image.format, image.mode, image.size), ("PNG", "RGBA", (3, 2)))
            self.assertEqual(image.tobytes(), original.crop((1, 1, 4, 3)).tobytes())
        self.core.close()
        self.core = Relay(self.root)
        crop_sources.migrate(self.core.db)
        crop_sources.migrate(self.core.db)
        self.assertEqual(self.lookup(), result)
        self.assertIsNone(self.lookup(self.source))

    def test_jpeg_uses_oriented_dimensions_and_drops_private_metadata(self):
        exif = Image.Exif()
        exif[274] = 6
        exif[315] = "Private source label"
        raw = pattern("JPEG", exif=exif, subsampling=0)
        name = self.core.upload("Photo.jpg", raw, "owner")
        args = dict(source=name, source_sha256=sha256(raw).hexdigest())
        with self.assertRaises(ValueError):
            self.save(**args)  # Raw width and height are no longer the view dimensions.
        result = self.save(**args, rect={**RECT, "sourceWidth": 4, "sourceHeight": 6})
        saved = self.core.desk.read(result["name"])
        self.assertNotIn(b"Private source label", saved)
        with Image.open(BytesIO(saved)) as image, Image.open(BytesIO(raw)) as original:
            self.assertFalse(image.getexif())
            self.assertNotIn("exif", image.info)
            self.assertEqual(image.tobytes(), ImageOps.exif_transpose(original).crop((1, 1, 4, 3)).tobytes())

    def test_animation_uses_only_first_frame(self):
        with Image.new("RGB", (6, 4), "blue") as second:
            raw = raster("GIF", size=(6, 4), color=(255, 0, 0), save_all=True, append_images=[second])
        name = self.core.upload("Clip.gif", raw, "owner")
        result = self.save(source=name, source_sha256=sha256(raw).hexdigest())
        self.assertEqual(result["frame"], 0)
        with Image.open(BytesIO(self.core.desk.read(result["name"]))) as image:
            self.assertEqual(image.n_frames, 1)
            self.assertEqual(image.getpixel((1, 1))[:3], (255, 0, 0))

    def test_duplicate_target_uses_new_numbered_file_without_touching_existing_image(self):
        self.core.upload("Area.png", self.raw, "owner")
        first, second = self.save(), self.save()
        self.assertEqual((first["name"], second["name"]), ("Area (1).png", "Area (2).png"))
        self.assertEqual(self.lookup(first["name"]), first)
        self.assertEqual(self.lookup(second["name"]), second)
        self.assertIsNone(self.lookup())
        self.assertEqual(self.core.desk.read("Area.png"), self.raw)

    def test_invalid_name_revision_bounds_normalization_and_frame_cannot_upload(self):
        invalid = [dict(source=name) for name in ("../Original.png", "original.png", r"C:\Original.png", "x.txt", 0)]
        invalid += [dict(crop_name=name) for name in ("../crop.png", "x.jpg", "original.png", "x.png:stream", None)]
        invalid += [dict(source_sha256=value) for value in ("0" * 64, "", None, self.digest + "\n")]
        invalid += [dict(rect=value) for value in (None, [], {}, RECT | RATIOS)]
        bad_fields = (
            {"x": -1}, {"x": True}, {"y": 1.0}, {"width": 0}, {"height": -1}, {"height": "2"},
            {"width": 6}, {"y": 3}, {"sourceWidth": 5}, {"sourceHeight": 7},
            {"sourceWidth": 16385}, {"sourceWidth": 7000, "sourceHeight": 6000},
            {"x": 0, "y": 0, "width": 6, "height": 4}, {"frame": 1}, {"pixels": "other data"},
            {"normalized": RATIOS | {"x": float("nan")}}, {"normalized": RATIOS | {"height": 0.25}},
            {"normalized": RATIOS | {"width": True}}, {"normalized": {}},
        )
        invalid += [dict(rect=RECT | fields) for fields in bad_fields]
        with mock.patch.object(self.core, "upload") as upload:
            for options in invalid:
                with self.subTest(options=options), self.assertRaises(ValueError):
                    self.save(**options)
            upload.assert_not_called()
        self.assertEqual(self.core.many("SELECT * FROM crop_sources"), [])

    def test_manual_file_must_pass_image_validation_and_output_budget(self):
        path = self.core.desk.files / "Manual.png"
        for bad in (self.raw[:-5], pattern("JPEG"), b"not an image"):
            path.write_bytes(bad)
            with self.assertRaises(ValueError):
                self.save(source=path.name, source_sha256=sha256(bad).hexdigest())
        path.write_bytes(self.raw)
        with mock.patch.object(crop_sources, "SIZES", 8), self.assertRaisesRegex(ValueError, "smaller"):
            self.save(source=path.name)
        self.assertIsNone(self.lookup())
        result = self.save(source=path.name)
        self.assertEqual(self.lookup(), result)

    def test_lookup_rechecks_missing_and_replaced_crop_or_original_without_leaking_old_source(self):
        self.save()
        for malformed in ("../Area.png", "area.png", {"name": "Area.png"}):
            self.assertIsNone(self.lookup(malformed))
        for name in (self.source, "Area.png"):
            path = self.core.desk.files / name
            old = path.read_bytes()
            path.unlink()
            for state in ("missing", "changed"):
                if state == "changed":
                    path.write_bytes(raster())
                with self.subTest(name=name, state=state):
                    result = self.lookup()
                    self.assertFalse(result["verified"])
                    self.assertIn("missing or changed", result["reason"])
                    self.assertEqual(set(result), {"name", "verified", "reason"})
            path.write_bytes(old)
            self.assertTrue(self.lookup()["verified"])

    def test_revision_change_even_with_restored_bytes_invalidates_reference(self):
        self.save()
        self.core.sql("UPDATE artifacts SET revision=revision+1 WHERE name=?", self.source)
        self.assertFalse(self.lookup()["verified"])

    def test_session_and_source_are_checked_again_after_render_before_upload(self):
        render = crop_sources._render
        def change_source(*args):
            (self.core.desk.files / self.source).write_bytes(raster())
            return render(*args)
        def revoke(*args):
            self.core.sql("DELETE FROM sessions WHERE id=?", self.session["id"])
            return render(*args)
        for action in (change_source, revoke):
            (self.core.desk.files / self.source).write_bytes(self.raw)
            with mock.patch.object(crop_sources, "_render", side_effect=action), self.assertRaises(ValueError):
                self.save()
        self.assertEqual([item["name"] for item in self.core.desk.listing()], [self.source])
        self.assertIsNone(self.lookup())

    def test_paired_workspace_cannot_read_owner_metadata_or_authorize_another_workspace(self):
        self.save()
        self.core.offline = False
        phone = {"id": "mock-client"}
        self.core.sql("INSERT INTO sessions VALUES(?,?,?,?,?)", phone["id"], "synthetic", "phone", 0, time.time() + 60)
        paired = "paired-" + phone["id"]
        self.assertIsNone(self.lookup(project=paired))
        for options in (dict(session=phone), dict(project=paired), dict(session=phone, project=paired),
                        dict(session=None), dict(session={"id": "forged"})):
            with self.assertRaises(ValueError):
                self.save(**options)
        name = self.core.upload("Phone.png", self.raw, paired)
        result = self.save(session=phone, project=paired, source=name, crop_name="Phone crop.png")
        self.assertEqual(self.lookup(result["name"], paired), result)
        self.assertIsNone(self.lookup(result["name"], "owner"))
        self.core.offline = True
        with self.assertRaises(ValueError):
            self.save(session=phone, project=paired, source=name)

    def test_failed_source_record_reports_partial_save_without_replaying_upload_or_losing_ownership(self):
        sql = self.core.sql
        def fail_record(statement, *params):
            if "INTO crop_sources" in statement:
                raise sqlite3.OperationalError("simulated database error")
            return sql(statement, *params)
        with mock.patch.object(self.core, "sql", side_effect=fail_record), self.assertRaisesRegex(ValueError, "PNG was saved"):
            self.save()
        self.assertIsNone(self.lookup())
        self.assertEqual(len(self.core.desk.listing()), 2)
        self.assertEqual(self.core.one("SELECT project FROM artifacts WHERE name='Area.png'")["project"], "owner")
        upload = self.core.upload
        def replace_after_upload(*args):
            saved = upload(*args)
            (self.core.desk.files / saved).write_bytes(raster())
            return saved
        with mock.patch.object(self.core, "upload", side_effect=replace_after_upload), self.assertRaisesRegex(ValueError, "PNG was saved"):
            self.save(crop_name="Changed.png")
        self.assertIsNone(self.lookup("Changed.png"))
