"""Bounded local image edits. No network, paths, model calls or publication here."""
from io import BytesIO
import re

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from desk import SIZES, check
from model import Stopped
from vision_images import IMAGE_TYPES, _DECODE, _FORMATS, validate_image


SCHEMA = """Up to 12 ordered edits. Each has "op" and these fields:
"box":[left,top,right,bottom] in 0..1000 relative to the current picture, not pixels.
Required box: crop; fill (color); erase (samples flat surround);
text (text, color default auto, background transparent for overlay or auto to replace old text or a color);
paste (shape auto, ellipse for a disc, or rectangle).
Optional box (omit for whole picture): grayscale, invert, autocontrast, blur, pixelate, tint (color),
background (replace a plain background with color, default transparent), recolor (from, color),
brightness, contrast, saturation, sharpness (factor 0..4, 1 unchanged, 1.25 increases).
Colors are #RRGGBB or names. No box: resize (width and/or height in pixels), flip (axis horizontal or vertical),
rotate (degrees clockwise 90, 180 or 270)."""

_FACTORS = {"brightness": ImageEnhance.Brightness, "contrast": ImageEnhance.Contrast,
            "saturation": ImageEnhance.Color, "sharpness": ImageEnhance.Sharpness}
_BOX = "The planned edit needs a region inside the picture."
_BAD = "The planned image edit is unsupported."
_FIT = Image.Resampling.LANCZOS


def _bounds(width, height):
    check(all(type(n) is int and 1 <= n <= 8192 for n in (width, height))
          and width * height <= 16 * 1024 * 1024, "The editor supports up to 8192 pixels per side and 16 megapixels.")


def _decode(raw, ext):
    check(isinstance(raw, bytes) and isinstance(ext, str) and ext.lower() in IMAGE_TYPES, _BAD)
    validate_image(raw, ext)
    # Unlike the vision preview, edits keep transparent pixels and full resolution.
    with _DECODE, Image.open(BytesIO(raw), formats=[_FORMATS[ext.lower()]]) as source:
        _bounds(*source.size)
        ImageOps.exif_transpose(source, in_place=True)
        pixels = source.convert("RGBA")
        pixels.info.clear()
        return pixels


def _region(image, action):
    box = action.get("box", [0, 0, 1000, 1000])
    left, top, right, bottom = (round(n * span / 1000) for n, span in zip(box, image.size * 2))
    check(left < right and top < bottom, _BOX)
    return left, top, right, bottom


def _color(name):
    check(isinstance(name, str) and re.fullmatch(r"#[a-fA-F0-9]{3}(?:[a-fA-F0-9]{3})?|[a-zA-Z ]{1,28}", name),
          "The planned color is invalid.")
    try:
        return ImageColor.getrgb(name.replace(" ", ""))
    except ValueError:
        raise ValueError("The planned color is invalid.") from None


def validate(actions):
    """Check the vocabulary and all image-independent constraints before any lookup."""
    check(isinstance(actions, list) and 1 <= len(actions) <= 12, _BAD)
    for action in actions:
        check(isinstance(action, dict) and isinstance(action.get("op"), str), _BAD)
        op = action["op"]
        if "box" in action or op in ("crop", "paste", "text", "fill", "erase"):
            box = action.get("box")
            check(isinstance(box, list) and len(box) == 4
                  and all(type(n) in (float, int) and 0 <= n <= 1000 for n in box)
                  and box[0] < box[2] and box[1] < box[3], _BOX)
            check(op not in ("resize", "rotate", "flip") or box == [0, 0, 1000, 1000], _BAD)
        if op == "rotate":
            angle = action.get("degrees")
            check(type(angle) is int and abs(angle) in (90, 180, 270), _BAD)
        elif op == "flip":
            check(action.get("axis") in ("horizontal", "vertical"), _BAD)
        elif op == "resize":
            w, h = action.get("width"), action.get("height")
            check(w is not None or h is not None, _BAD)
            _bounds(1 if w is None else w, 1 if h is None else h)
        elif op == "paste":
            check(action.get("shape", "auto") in ("auto", "ellipse", "rectangle"), _BAD)
        elif op == "text":
            label = action.get("text")
            check(isinstance(label, str) and 0 < len(label) <= 180 and label.strip() and label.count("\n") <= 3
                  and label.replace("\n", " ").isprintable(), "The planned caption is too long or invalid.")
            if action.get("color", "auto") != "auto":
                _color(action["color"])
            if action.get("background", "transparent") not in ("auto", "transparent"):
                _color(action["background"])
        elif op in _FACTORS:
            factor = action.get("factor")
            check(type(factor) in (int, float) and 0 <= factor <= 4, "The planned adjustment is out of range.")
        elif op in ("fill", "tint", "recolor", "background"):
            if op == "recolor":
                _color(action.get("from"))
            if op in ("fill", "tint") or action.get("color", "transparent") != "transparent":
                _color(action.get("color"))
            check(op != "recolor" or "color" in action, _BAD)
        else:
            check(op in ("crop", "erase", "blur", "pixelate", "grayscale", "invert", "autocontrast"), _BAD)


def _surround(image, box):
    # Use a thin ring, so replacing lettering does not sample the old glyphs.
    x, y, r, b = box
    x, y, r, b = max(0, x-1), max(0, y-1), min(image.width, r+1), min(image.height, b+1)
    points = ([(i, j) for i in range(x, r, max(1, (r-x)//64)) for j in (y, b-1)] +
              [(i, j) for j in range(y, b, max(1, (b-y)//64)) for i in (x, r-1)])
    return tuple(sorted(channel)[len(points)//2] for channel in zip(*(image.getpixel(p) for p in points)))


def _runs(marked):
    """Half-open runs of marked rows or columns."""
    import numpy as np

    indices = np.flatnonzero(marked)
    if not len(indices):
        return []
    return [(int(run[0]), int(run[-1])+1)
            for run in np.split(indices, np.flatnonzero(np.diff(indices) > 1) + 1)]


def _lettering(image, box):
    """Snap a rough word box to intersecting ink on one line of a flat background."""
    import numpy as np

    x, y, r, b = box
    h = b-y
    if not 10 <= h <= 512 or r-x > 2048:
        return box
    pad = min(36, max(4, h//3))
    region = (max(0, x-pad), max(0, y-pad), min(image.width, r+pad), min(image.height, b+pad))
    left, top = region[:2]
    delta = np.abs(np.asarray(image.crop(region), dtype=np.int16) - np.array(_surround(image, region), dtype=np.int16))
    contrast = delta.max(axis=2)
    if (contrast < 8).mean() < .35:
        return box
    ink = contrast > 14
    rows = _runs(ink[:, x-left:r-left].any(axis=1))
    if not rows:
        return box

    def overlap(span):
        return min(span[1], b-top) - max(span[0], y-top)

    line = max(rows, key=overlap)
    if overlap(line) < h*.35 or sum(overlap(row) > h*.25 for row in rows) > 1:
        return box
    columns = [(i, j) for i, j in _runs(ink[line[0]:line[1]].any(axis=0)) if j > x-left and i < r-left]
    if not columns or columns[-1][1] - columns[0][0] < (r-x)*.55:
        return box
    return (max(0, left+columns[0][0]-2), max(0, top+line[0]-2),
            min(image.width, left+columns[-1][1]+2), min(image.height, top+line[1]+2))


def _caption(tile, background, action):
    label = action["text"]
    fill = action.get("background", "transparent")
    if fill != "transparent":
        background = background if fill == "auto" else _color(fill)
        tile.paste(background, (0, 0, *tile.size))
    foreground = action.get("color", "auto")
    if foreground == "auto":
        r, g, b = background[:3]
        foreground = "black" if 299*r + 587*g + 114*b > 145000 else "white"
    pen = ImageDraw.Draw(tile)
    low, high, best = 4, min(768, tile.height * 2), None
    while low <= high:
        size = (low + high) // 2
        try:
            font = ImageFont.truetype("seguisb.ttf" if fill == "transparent" else "arialbd.ttf", size)
        except OSError:
            font = ImageFont.load_default(size=size)
        left, top, right, bottom = pen.multiline_textbbox((0, 0), label, font=font, align="center")
        w, h = right-left, bottom-top
        if w <= tile.width and h <= tile.height:
            best = font, ((tile.width-w)//2-left, (tile.height-h)//2-top)
            low = size + 1
        else:
            high = size - 1
    check(best, "The caption does not fit the planned region.")
    pen.multiline_text(best[1], label, fill=_color(foreground), font=best[0], align="center")


def _disc(image, box):
    """Refine an approximate disc on a plain background. Ignore unrelated edge text."""
    import numpy as np

    x, y, r, b = box
    w, h = r-x, b-y
    if min(w, h) < 24 or not .45 <= w/h <= 2.2:
        return None
    left, top = max(0, x-w//5), max(0, y-h//5)
    width, height = min(image.width, r+w//5)-left, min(image.height, b+h//5)-top
    scale = min(1, 400/max(width, height))
    sample = image.resize((round(width*scale), round(height*scale)), Image.Resampling.BOX,
                          box=(left, top, left+width, top+height))
    pixels = np.asarray(sample, dtype=np.int16)
    edge = np.concatenate((pixels[0], pixels[-1], pixels[:, 0], pixels[:, -1]))
    # On a uniform backdrop a shadowed rim can be only a few levels
    # brighter than the background. Keep the stricter cutoff for noisy edges.
    surround = np.median(edge, axis=0)
    quiet = (abs(edge - surround).max(axis=1) <= 2).mean() > .9
    mask = np.max(abs(pixels - surround), axis=2) > (3 if quiet else 22)
    spans = []
    for axis in (0, 1):
        count = mask.sum(axis=axis)
        runs = _runs(count > max(2, count.max() * .12))
        if not runs:
            return None
        spans.append(max(runs, key=lambda run: run[1]-run[0]))
    (x0, x1), (y0, y1) = spans
    dx, dy = x1-x0, y1-y0
    if not .9 <= dx/dy <= 1.1 or min(dx, dy) < min(w, h)*scale*.36:
        return None
    yy, xx = np.ogrid[:dy, :dx]
    ideal = ((2*xx+1)/dx-1)**2 + ((2*yy+1)/dy-1)**2 <= 1
    if (mask[y0:y1, x0:x1] != ideal).mean() > .12:
        return None
    return (left + round(x0 * width/sample.width), top + round(y0 * height/sample.height),
            left + round(x1 * width/sample.width), top + round(y1 * height/sample.height))


def is_disc(raw: bytes, ext: str) -> bool:
    """Prefer a recognizable round subject when selecting a circular reference."""
    with _decode(raw, ext) as image:
        return _disc(image, (0, 0, *image.size)) is not None


def _align_disc(image, actions):
    """Recover a compressed coordinate axis only when the pixels confirm a round target."""
    targets = [a for a in actions if a["op"] == "paste" and a.get("shape") == "ellipse"]
    if len(targets) != 1 or any(a["op"] not in ("paste", "text") for a in actions):
        return actions
    target = targets[0]
    box = _region(image, target)
    x, y, r, b = box
    w, h = r-x, b-y
    if min(w, h) * 1.5 > max(w, h) or _disc(image, box):
        return actions
    # Some models report a short axis in pixels or on the long axis's scale.
    # Look for a disc starting at the same corner, without moving to a neighbor.
    side = max(w, h)
    found = _disc(image, (x, y, min(image.width, x+side), min(image.height, y+side)))
    if not found or any(abs(found[i]-box[i]) > side*.1 for i in (0, 1)):
        return actions
    axis = int(h < w)
    span = found[axis+2] - found[axis]
    if not .9*side <= span <= 1.1*side:
        return actions
    scale = span / min(w, h)
    length = image.size[axis]
    adjusted = []
    for action in actions:
        coords = list(action["box"])
        if action is target or (action["op"] == "text" and action.get("background", "transparent") != "transparent"):
            for i in (axis, axis+2):
                coords[i] = round(coords[i]*scale + (found[axis]-box[axis]*scale)*1000/length)
            if coords[axis] < 0 or coords[axis+2] > 1000:
                return actions
        adjusted.append(dict(action, box=coords))
    return adjusted


def _fit_picture(picture, size):
    """Keep a tall or wide photo visible over a muted version of its own edges."""
    ratio = picture.width * size[1] / (picture.height * size[0])
    if .8 <= ratio <= 1.25:
        return ImageOps.fit(picture, size, method=_FIT)
    scale = min(size[0]/picture.width, size[1]/picture.height)
    inset = picture.resize(tuple(max(1, round(d*scale)) for d in picture.size), _FIT)
    if picture.getchannel("A").getextrema() == (255, 255):
        backdrop = ImageOps.fit(picture, size, method=_FIT)
        blurred = backdrop.filter(ImageFilter.GaussianBlur(max(2, min(size)*.06)))
        fitted = ImageEnhance.Brightness(blurred).enhance(.8)
    else:
        fitted = Image.new("RGBA", size)
    fitted.alpha_composite(inset, ((size[0]-inset.width)//2, (size[1]-inset.height)//2))
    return fitted


def _paste(image, box, shape, reference):
    check(isinstance(reference, tuple) and len(reference) == 2,
          "No usable picture was available for this edit.")
    picture = _decode(*reference)
    if shape != "rectangle":
        target = _disc(image, box)
        disc = _disc(picture, (0, 0, *picture.size))
        if target:
            # A small bleed covers the old rim lost to the projection threshold.
            left, top, right, bottom = target
            pad = max(2, round((right-left)*.009))
            box = (max(0, left-pad), max(0, top-pad), min(image.width, right+pad), min(image.height, bottom+pad))
        if disc:
            picture = picture.crop(disc)
        if shape == "ellipse" or target:
            shape = "ellipse"
    x, y, r, b = box
    fitted = _fit_picture(picture, (r-x, b-y))
    if shape == "ellipse":
        mask = Image.new("L", fitted.size)
        ImageDraw.Draw(mask).ellipse((0, 0, fitted.width-1, fitted.height-1), fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(.65))
        fitted.putalpha(ImageChops.multiply(mask, fitted.getchannel("A")))
    image.alpha_composite(fitted, (x, y))


def _replace_color(tile, action):
    background = action["op"] == "background"
    if background:
        source = _surround(tile, (0, 0, *tile.size))[:3]
        target = action.get("color", "transparent")
    else:
        source, target = _color(action.get("from")), action.get("color")
    channels = ImageChops.difference(tile.convert("RGB"), Image.new("RGB", tile.size, source)).split()
    distance = ImageChops.lighter(channels[0], ImageChops.lighter(channels[1], channels[2]))
    # Keep a soft transition at antialiased edges while leaving other colors alone.
    mask = distance.point([max(0, min(255, (48-i)*8)) for i in range(256)])
    if background:
        perimeter = [mask.getpixel((i, j)) for i in range(mask.width) for j in (0, mask.height-1)]
        perimeter.extend(mask.getpixel((i, j)) for j in range(mask.height) for i in (0, mask.width-1))
        check(sum(perimeter) > len(perimeter)*155, "The background is too complex for a flat color edit.")
    alpha = tile.getchannel("A")
    if target == "transparent":
        tile.putalpha(ImageChops.multiply(alpha, ImageOps.invert(mask)))
    else:
        tile.paste(_color(target), (0, 0, *tile.size), mask)
        if not background:
            tile.putalpha(alpha)
    return tile


def _adjust(tile, action):
    op = action["op"]
    if op in ("background", "recolor"):
        return _replace_color(tile, action)
    if op == "blur":
        return tile.filter(ImageFilter.GaussianBlur(max(2, min(tile.size)/24)))
    if op == "pixelate":
        step = max(2, min(tile.size)//12)
        small = tile.resize(tuple(max(1, dim//step) for dim in tile.size), Image.Resampling.BOX)
        return small.resize(tile.size, Image.Resampling.NEAREST)
    rgb = tile.convert("RGB")
    if op in _FACTORS:
        result = _FACTORS[op](rgb).enhance(action["factor"])
    elif op == "tint":
        result = ImageOps.colorize(ImageOps.grayscale(rgb), "black", _color(action.get("color")))
    elif op in ("grayscale", "invert", "autocontrast"):
        result = getattr(ImageOps, op)(rgb).convert("RGB")
    else:
        raise ValueError(_BAD)
    result.putalpha(tile.getchannel("A"))
    return result


def _apply(image, action, reference):
    op = action["op"]
    if op == "rotate":
        return image.rotate(-action["degrees"], expand=True)
    if op == "flip":
        return ImageOps.mirror(image) if action["axis"] == "horizontal" else ImageOps.flip(image)
    if op == "resize":
        w, h = action.get("width"), action.get("height")
        w = w or max(1, round(h * image.width / image.height))
        h = h or max(1, round(w * image.height / image.width))
        _bounds(w, h)
        return image.resize((w, h), _FIT)
    box = _region(image, action)
    if op == "crop":
        return image.crop(box)
    if op == "paste":
        _paste(image, box, action.get("shape", "auto"), reference)
    elif op in ("fill", "erase"):
        image.paste(_surround(image, box) if op == "erase" else _color(action.get("color")), box)
    else:
        if op == "text" and action.get("background", "transparent") != "transparent":
            box = _lettering(image, box)
        tile = image.crop(box)
        if op == "text":
            _caption(tile, _surround(image, box), action)
        else:
            tile = _adjust(tile, action)
        image.paste(tile, box)
    return image


def render(raw: bytes, ext: str, actions: list[dict], references: dict[int, tuple[bytes, str]], cancelled) -> bytes:
    """Apply the complete sequence to a copy. Reference keys are zero-based action indexes."""
    validate(actions)
    check(isinstance(references, dict), _BAD)
    if cancelled():
        raise Stopped()
    original = _decode(raw, ext)
    image = original.copy()
    for index, action in enumerate(_align_disc(original, actions)):
        if cancelled():
            raise Stopped()
        image = _apply(image, action, references.get(index))
    check(image.size != original.size or ImageChops.difference(original, image).getbbox(alpha_only=False),
          "No pixels changed. The original is unchanged.")
    if cancelled():
        raise Stopped()
    if image.getchannel("A").getextrema() == (255, 255):
        image = image.convert("RGB")
    with BytesIO() as output:
        image.save(output, format="PNG")
        check(output.tell() <= SIZES, "The edited PNG exceeds Relay’s 8 MB limit.")
        if cancelled():
            raise Stopped()
        return output.getvalue()
