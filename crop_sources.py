"""Crop an authorized Relay Files image and retain its exact source revision.

The browser supplies a selection, never the pixels to be saved. Coordinates
refer to the first frame after EXIF orientation, as in web/crop.js.
"""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
import sqlite3
import time

from PIL import Image, ImageOps

from desk import SIZES, check, safe_name
import projects
from vision_images import IMAGE_TYPES, _DECODE, _DECODERS, _MAX_PIXELS, _MAX_SIDE, validate_image


_FIELDS = ("x", "y", "width", "height", "sourceWidth", "sourceHeight")
_RECT_ERROR = "Select a smaller area inside the original image."
_CHANGED = "The original image changed. Reopen it and choose the area again."
_SESSION = "Unlock this workspace again before saving the crop."


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS crop_sources (
        project TEXT NOT NULL, name TEXT NOT NULL, sha256 TEXT NOT NULL,
        crop_id TEXT NOT NULL, crop_revision INTEGER NOT NULL,
        source TEXT NOT NULL, source_sha256 TEXT NOT NULL,
        source_id TEXT, source_revision INTEGER,
        x INTEGER NOT NULL, y INTEGER NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL,
        sourceWidth INTEGER NOT NULL, sourceHeight INTEGER NOT NULL,
        PRIMARY KEY(project, name))""")


def _authorize(core, session, project):
    actor = session.get("id") if isinstance(session, dict) else None
    check(isinstance(actor, str) and actor, _SESSION)
    row = core.one("SELECT scope FROM sessions WHERE id=? AND expires>?", actor, time.time())
    pc = row.get("scope") == "desktop"
    check(row.get("scope") and (pc or not core.offline) and projects.workspace(pc, session) == project, _SESSION)


def _read(core, project, name, digest):
    """Require the actual leaf spelling too, even on case-insensitive storage."""
    safe_name(name, IMAGE_TYPES)
    check(projects.can_read(core, name, project), "Choose an image in this workspace.")
    check(any(item["name"] == name for item in core.desk.listing()), _CHANGED)
    raw = projects.read(core, name, project)
    check(sha256(raw).hexdigest() == digest, _CHANGED)
    artifact = core.one("SELECT id,revision FROM artifacts WHERE normalized=?", name.casefold())
    # Manually added PC files have no artifact record until Relay registers them.
    return raw, (artifact.get("id"), artifact.get("revision"))


def _selection(rect):
    check(type(rect) is dict and set(rect) - {"normalized"} == set(_FIELDS), _RECT_ERROR)
    check(all(type(rect[key]) is int for key in _FIELDS), _RECT_ERROR)
    x, y, width, height, w, h = (rect[key] for key in _FIELDS)
    check(0 < w <= _MAX_SIDE and 0 < h <= _MAX_SIDE and w * h <= _MAX_PIXELS
          and 0 <= x < w and 0 <= y < h and 0 < width <= w - x and 0 < height <= h - y
          and (width, height) != (w, h), _RECT_ERROR)
    if "normalized" in rect:
        ratios = rect["normalized"]
        check(type(ratios) is dict and set(ratios) == set(_FIELDS[:4]), _RECT_ERROR)
        for key, size in zip(_FIELDS[:4], (w, h, w, h)):
            value = ratios[key]
            check(type(value) in (int, float) and 0 <= value <= 1
                  and abs(value - rect[key] / size) <= 1e-12, _RECT_ERROR)
    return {key: rect[key] for key in _FIELDS}


class _PNG(BytesIO):
    def write(self, chunk):
        check(self.tell() + len(chunk) <= SIZES, "Select a smaller area to fit the PNG in 8 MB.")
        return super().write(chunk)


def _render(raw, source, rect):
    # Use the same format, size, trailer and decoding checks as image uploads.
    # Work outside core.lock. Avoid concurrent full-frame decodes with vision.
    validate_image(raw, Path(source).suffix.lower())
    x, y, width, height, w, h = (rect[key] for key in _FIELDS)
    with _DECODE, Image.open(BytesIO(raw), formats=_DECODERS) as image:
        image.seek(0)
        ImageOps.exif_transpose(image, in_place=True)
        check(image.size == (w, h), _CHANGED)
        mode = "RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB"
        with image.crop((x, y, x + width, y + height)) as region, region.convert(mode) as pixels:
            pixels.info.clear()  # No EXIF, location data, comments or color profiles.
            with _PNG() as output:
                pixels.save(output, format="PNG")
                return output.getvalue()


def _verified(name, digest, source, source_sha256, crop):
    return dict(name=name, verified=True, sha256=digest, source=source,
                sourceSha256=source_sha256, crop=crop, frame=0)


def save(core, session, project, source, source_sha256, rect, crop_name):
    """Save only a newly encoded PNG. The original is never written."""
    safe_name(source, IMAGE_TYPES)
    safe_name(crop_name, {".png"})
    check(source.casefold() != crop_name.casefold(), "Choose a separate name for the crop.")
    check(isinstance(source_sha256, str) and re.fullmatch("[0-9a-f]{64}", source_sha256), _CHANGED)
    crop = _selection(rect)
    with core.lock:
        _authorize(core, session, project)
        raw, original = _read(core, project, source, source_sha256)

    try:
        png = _render(raw, source, crop)
    except (OSError, SyntaxError, OverflowError) as exc:
        raise ValueError("Could not decode the selected image. Try exporting a fresh PNG.") from exc
    digest = sha256(png).hexdigest()
    with core.lock:
        _authorize(core, session, project)
        _, current = _read(core, project, source, source_sha256)
        check(original == current, _CHANGED)
        # Keep core.upload's exclusive creation, workspace registration and
        # collision numbering. Never roll back ownership of an existing file
        # if the following separate metadata insert fails.
        name = core.upload(crop_name, png, project)
        try:
            saved = core.one("SELECT id,revision FROM artifacts WHERE project=? AND name=? AND sha256=?",
                             project, name, digest)
            check(saved and sha256(projects.read(core, name, project)).hexdigest() == digest, _CHANGED)
            core.sql("""INSERT OR REPLACE INTO crop_sources
                (project,name,sha256,crop_id,crop_revision,source,source_sha256,source_id,source_revision,
                 x,y,width,height,sourceWidth,sourceHeight)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", project, name, digest, saved["id"], saved["revision"],
                     source, source_sha256, *original, *(crop[key] for key in _FIELDS))
        except (sqlite3.Error, OSError, ValueError) as exc:
            raise ValueError("The PNG was saved, but its source details could not be verified. Check Relay Files.") from exc
    return _verified(name, digest, source, source_sha256, crop)


def lookup(core, project, name):
    """Resolve only a recorded crop within the caller's authorized workspace."""
    try:
        safe_name(name, {".png"})
    except ValueError:
        return None
    with core.lock:
        row = core.one("SELECT * FROM crop_sources WHERE project=? AND name=?", project, name)
        if not row:
            return None
        try:
            _, current = _read(core, project, name, row["sha256"])
            check(current == (row["crop_id"], row["crop_revision"]), _CHANGED)
        except (ValueError, OSError):
            return dict(name=name, verified=False, reason="The cropped image is missing or changed.")
        try:
            _, original = _read(core, project, row["source"], row["source_sha256"])
            check(original == (row["source_id"], row["source_revision"]), _CHANGED)
            crop = _selection({key: row[key] for key in _FIELDS})
        except (ValueError, OSError):
            return dict(name=name, verified=False, reason="The original image is missing or changed.")
        return _verified(name, row["sha256"], row["source"], row["source_sha256"], crop)
