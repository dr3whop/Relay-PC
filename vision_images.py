"""Bounded, in-memory raster inputs for Relay's local vision model and previews."""
from base64 import b64encode
from io import BytesIO
from threading import Lock

from PIL import Image, ImageOps


_FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP",
            ".gif": "GIF", ".bmp": "BMP"}
IMAGE_TYPES = frozenset(_FORMATS)
_DECODERS = tuple(dict.fromkeys(_FORMATS.values()))
# Pillow can decode complete pixels even after a truncated PNG or GIF trailer.
_TRAILERS = {"PNG": b"\0\0\0\0IEND\xaeB\x60\x82", "GIF": b"\0;"}
_MAX_PIXELS = 32 * 1024 * 1024
_MAX_SIDE = 16384
_SIZE_ERROR = "Choose a smaller picture. Use at most 33.5 megapixels and 16,384 pixels on each side."
_DECODE = Lock()  # Several concurrent requests must not each expand a full-size photo.


class _ImageError(ValueError):
    pass


def _frame(raw, ext, side=None):
    """Verify the container and actually decode the first frame. Never serve raw metadata."""
    ext = ext.lower()
    if ext not in IMAGE_TYPES:
        raise ValueError("Choose a PNG, JPEG, WebP, GIF or BMP image.")
    if not 0 < len(raw) <= 8 * 1024 * 1024:
        raise ValueError("Choose a nonempty image up to 8 MB.")
    try:
        with _DECODE:
            with Image.open(BytesIO(raw), formats=_DECODERS) as probe:
                if probe.format != _FORMATS[ext]:
                    raise _ImageError(f"The image is {probe.format} data, but the name ends in {ext}. "
                                      "Use the correct extension or export it again.")
                if max(probe.size) > _MAX_SIDE or probe.width * probe.height > _MAX_PIXELS:
                    raise _ImageError(_SIZE_ERROR)
                if not raw.endswith(_TRAILERS.get(probe.format, b"")):
                    raise _ImageError("The image is incomplete. Export it again and retry.")
                probe.verify()
            # verify() invalidates the file handle. Loading separately also catches
            # truncated pixel data for formats whose verify() only checks headers.
            with Image.open(BytesIO(raw), formats=_DECODERS) as frame:
                frame.load()
                if side is None:
                    return None
                ImageOps.exif_transpose(frame, in_place=True)
                alpha = "A" in frame.getbands() or "transparency" in frame.info
                mode = "RGBA" if alpha else "RGB"
                source = frame if frame.mode == mode else frame.convert(mode)
                source.thumbnail((side, side), Image.Resampling.LANCZOS)
                # A fresh canvas discards EXIF, GPS, comments, profiles and later frames.
                image = Image.new("RGB", source.size, "white")
                image.paste(source, mask=source.getchannel("A") if alpha else None)
                return image
    except _ImageError:
        raise
    except Image.DecompressionBombError as exc:
        raise ValueError(_SIZE_ERROR) from exc
    except Exception as exc:
        raise ValueError("Could not decode this image. Try exporting a fresh PNG or JPEG.") from exc


def validate_image(raw: bytes, ext: str) -> None:
    _frame(raw, ext)


def image_url(raw: bytes, ext: str, thumbnail=False) -> str:
    """Use lossless PNG for screenshots where possible, then cap large photo payloads."""
    side = 320 if thumbnail else 2048
    budget = 128 * 1024 if thumbnail else 3 * 1024 * 1024
    with _frame(raw, ext, side) as image:
        for fmt, options in (("PNG", {}), ("JPEG", {"quality": 93, "subsampling": 0}),
                             ("JPEG", {"quality": 86}), ("JPEG", {"quality": 80})):
            if options.get("quality") == 80:
                image.thumbnail((side // 2, side // 2), Image.Resampling.LANCZOS)
            output = BytesIO()
            image.save(output, format=fmt, **options)
            prefix = f"data:image/{fmt.lower()};base64,"
            if len(prefix) + 4 * ((output.tell() + 2) // 3) <= budget:
                return prefix + b64encode(output.getbuffer()).decode("ascii")
    raise ValueError("The image is too large to process. Try a smaller crop.")
