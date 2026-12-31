"""Convert raster artwork to millimeter SVGs and optional solid STL prints."""

from collections import defaultdict
from math import isfinite
from pathlib import Path
import re
from struct import pack
from xml.etree.ElementTree import Element, SubElement, tostring

import numpy as np
from PIL import Image, ImageOps


# Directed marching-squares segments, with the filled region on the right.
# The two saddle cases keep diagonally touching pixels on separate paths.
_TOP, _RIGHT, _BOTTOM, _LEFT = (1, 0), (2, 1), (1, 2), (0, 1)
_SEGMENTS = {
    1: ((_TOP, _LEFT),),
    2: ((_RIGHT, _TOP),),
    3: ((_RIGHT, _LEFT),),
    4: ((_BOTTOM, _RIGHT),),
    5: ((_TOP, _LEFT), (_BOTTOM, _RIGHT)),
    6: ((_BOTTOM, _TOP),),
    7: ((_BOTTOM, _LEFT),),
    8: ((_LEFT, _BOTTOM),),
    9: ((_TOP, _BOTTOM),),
    10: ((_RIGHT, _TOP), (_LEFT, _BOTTOM)),
    11: ((_RIGHT, _BOTTOM),),
    12: ((_LEFT, _RIGHT),),
    13: ((_TOP, _RIGHT),),
    14: ((_LEFT, _TOP),),
}


def _otsu(values):
    """Return the first threshold maximizing between-class variance."""
    histogram = np.bincount(values, minlength=256)
    bins = np.arange(256)
    population = histogram.cumsum()
    weighted = (histogram * bins).cumsum()
    denominator = population * (population[-1] - population)
    if not denominator.any():
        return 128
    difference = weighted * float(population[-1]) - population * float(weighted[-1])
    scores = np.divide(difference**2, denominator, out=np.zeros(256), where=denominator > 0)
    return int(scores.argmax())


def _tone_masks(image_path, threshold, invert, max_layers):
    with Image.open(image_path) as source:
        image = ImageOps.exif_transpose(source).convert("RGBA")
        luma = np.array(image.convert("L"))
        alpha = np.array(image.getchannel("A"))
    if invert:
        luma = 255 - luma
    visible = alpha >= 128
    if max_layers == 1:
        if threshold is None:
            threshold = _otsu(luma[visible])
        foreground = visible & (luma <= threshold)
    else:
        # Explicit transparency defines the background when it is available.
        foreground = visible if not visible.all() else luma < 250

    # Area opening of one-pixel specks with 4-connected neighbors. Keep
    # intentional single-pixel artwork, hollow centers, and narrow strokes.
    padded = np.pad(foreground, 1)
    neighbors = padded[:-2, 1:-1] | padded[2:, 1:-1] | padded[1:-1, :-2] | padded[1:-1, 2:]
    connected = foreground & neighbors
    if connected.any():
        foreground = connected
    if not foreground.any():
        raise ValueError("The image has no foreground at the selected settings.")

    ys, xs = np.nonzero(foreground)
    crop = np.s_[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    foreground, luma = foreground[crop], luma[crop]
    if max_layers == 1:
        yield 0, foreground
        return

    values = luma[foreground]
    low, high = int(values.min()), int(values.max())
    groups = (luma.astype(np.int32) - low) * max_layers // (high - low + 1)
    for group in np.unique(groups[foreground]):
        mask = foreground & (groups == group)
        yield round(float(luma[mask].mean())), mask


def _cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _edges(ring):
    return zip(ring, ring[1:] + ring[:1])


def _area(ring):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in _edges(ring))


def _trace(mask):
    padded = np.pad(mask.astype(np.uint8), 1)
    cells = padded[:-1, :-1] + 2 * padded[:-1, 1:] + 4 * padded[1:, 1:] + 8 * padded[1:, :-1]
    ys, xs = np.nonzero((cells != 0) & (cells != 15))
    successors = {}
    for row, col, case in zip(ys.tolist(), xs.tolist(), cells[ys, xs].tolist()):
        x, y = 2 * col - 1, 2 * row - 1
        for (ax, ay), (bx, by) in _SEGMENTS[case]:
            successors[x + ax, y + ay] = (x + bx, y + by)

    rings = []
    while successors:
        start = next(iter(successors))
        ring = [start]
        point = successors.pop(start)
        while point != start:
            ring.append(point)
            point = successors.pop(point)
        rings.append([
            point for i, point in enumerate(ring)
            if _cross(ring[i - 1], point, ring[(i + 1) % len(ring)])
        ])
    return rings


def _rdp(points, tolerance):
    """Simplify an open polyline using point-to-segment distances."""
    kept = {0, len(points) - 1}
    stack = [(0, len(points) - 1)]
    while stack:
        start, end = stack.pop()
        if end - start < 2:
            continue
        a, b = points[start], points[end]
        direction = b - a
        offsets = points[start + 1:end] - a
        fractions = np.clip((offsets @ direction) / (direction @ direction), 0, 1)
        residual = offsets - fractions[:, None] * direction
        distances = np.einsum("ij,ij->i", residual, residual)
        furthest = int(distances.argmax())
        if distances[furthest] ** 0.5 > tolerance:
            split = start + 1 + furthest
            kept.add(split)
            stack.extend(((start, split), (split, end)))
    return [tuple(map(int, points[i])) for i in sorted(kept)]


def _simplify_ring(ring, tolerance):
    # Pin axis extrema so simplifying cannot change the artwork's dimensions.
    indices = sorted({
        min(range(len(ring)), key=lambda i: ring[i][axis] * sign)
        for axis in (0, 1) for sign in (-1, 1)
    })
    candidate = []
    for start, end in zip(indices, indices[1:] + [indices[0] + len(ring)]):
        arc = (ring + ring)[start:end + 1]
        candidate.extend(_rdp(np.asarray(arc, dtype=float), tolerance)[:-1])
    return candidate if len(candidate) >= 3 and _area(candidate) * _area(ring) > 0 else ring


def _intersect(a, b, c, d):
    for axis in (0, 1):
        if max(a[axis], b[axis]) < min(c[axis], d[axis]) or max(c[axis], d[axis]) < min(a[axis], b[axis]):
            return False
    return _cross(a, b, c) * _cross(a, b, d) <= 0 and _cross(c, d, a) * _cross(c, d, b) <= 0


def _inside(point, ring):
    x, y = point
    return bool(sum(
        (a[1] > y) != (b[1] > y)
        and (b[1] > a[1]) == (_cross(a, b, point) > 0)
        for a, b in _edges(ring)
    ) % 2)


def _safe_simplification(original, simplified):
    """Check for edge contacts, intersections and changes in ring nesting."""
    grid = defaultdict(list)
    for ring in simplified:
        for a, b in _edges(ring):
            for x in range(min(a[0], b[0]) // 32, max(a[0], b[0]) // 32 + 1):
                for y in range(min(a[1], b[1]) // 32, max(a[1], b[1]) // 32 + 1):
                    bucket = grid[x, y]
                    for c, d in bucket:
                        shared = {a, b} & {c, d}
                        if not shared and _intersect(a, b, c, d):
                            return False
                        if shared and (len(shared) == 2 or _cross(a, b, d if c in shared else c) == 0):
                            return False
                    bucket.append((a, b))

    # The simplifier retains input vertices, which belong to only one ring.
    # Once crossings are excluded, one retained vertex identifies containment.
    for old, new in zip(original, simplified):
        if len(old) == len(new):
            continue
        left, top = map(min, zip(*old))
        right, bottom = map(max, zip(*old))
        for other in simplified:
            x, y = other[0]
            if other is not new and left <= x <= right and top <= y <= bottom:
                if _inside((x, y), old) != _inside((x, y), new):
                    return False
    return True


def _artwork(image_path, threshold, invert, simplify_tolerance, target_width_mm, max_layers):
    if threshold is not None and (not isinstance(threshold, int) or not 0 <= threshold <= 255):
        raise ValueError("threshold must be an integer from 0 to 255 or None for Otsu.")
    if not isinstance(max_layers, int) or not 1 <= max_layers <= 256:
        raise ValueError("max_layers must be an integer from 1 to 256.")
    if not isfinite(target_width_mm) or target_width_mm <= 0:
        raise ValueError("target_width_mm must be positive and finite.")
    if not isfinite(simplify_tolerance) or simplify_tolerance < 0:
        raise ValueError("simplify_tolerance must be nonnegative and finite.")

    layers = [(tone, _trace(mask)) for tone, mask in _tone_masks(image_path, threshold, invert, max_layers)]
    # Shared boundaries between tones retain their matching marching-squares
    # edges. Simplify a single tone only when its complete topology survives.
    if len(layers) == 1 and simplify_tolerance:
        tone, rings = layers[0]
        simplified = [_simplify_ring(ring, simplify_tolerance * 2) for ring in rings]
        if any(len(a) != len(b) for a, b in zip(rings, simplified)) and _safe_simplification(rings, simplified):
            layers[0] = tone, simplified

    points = [point for _, rings in layers for ring in rings for point in ring]
    left, top = map(min, zip(*points))
    right, bottom = map(max, zip(*points))
    return layers, left, top, right - left, bottom - top


def _svg_ring(ring, left, top):
    points = [f"{(x - left) / 2:.12g},{(y - top) / 2:.12g}" for x, y in ring]
    return f"M{points[0]} L{' '.join(points[1:])} Z"


def photo_to_3d_svg(
    image_path, output_svg_path, threshold=128, invert=False, simplify_tolerance=1.5,
    target_width_mm=80.0, max_layers=4,
):
    """Write a filled SVG and return its Path.

    Use max_layers=1 for a black silhouette. In this mode threshold is
    inclusive, or None to select it by Otsu's method. More layers group
    foreground pixels by brightness, with near-white opaque backgrounds
    omitted. Transparency is honored in both modes. Invert reverses luma
    before foreground selection. Geometry is cropped to the artwork.
    """
    layers, left, top, width, height = _artwork(
        image_path, threshold, invert, simplify_tolerance, target_width_mm, max_layers,
    )
    svg = Element("svg", {
        "xmlns": "http://www.w3.org/2000/svg",
        "width": f"{target_width_mm:.12g}mm",
        "height": f"{target_width_mm * height / width:.12g}mm",
        "viewBox": f"0 0 {width / 2:.12g} {height / 2:.12g}",
    })
    for index, (tone, rings) in enumerate(layers, 1):
        SubElement(svg, "path", {
            "id": f"tone-{index}",
            "fill": f"#{tone:02x}{tone:02x}{tone:02x}",
            "fill-rule": "nonzero",
            "d": " ".join(_svg_ring(ring, left, top) for ring in rings),
        })
    output = Path(output_svg_path)
    output.write_bytes(tostring(svg, encoding="utf-8", xml_declaration=True))
    return output


def requested_extrusion_height(request):
    """Read an explicit millimeter extrusion dimension after STL conversion is selected."""
    match = re.search(r"(?<![\w.])([0-9]+(?:[.][0-9]+)?)\s*mm\s*(?:thick(?:ness)?|extrusion|extruded)\b", request, re.I)
    if not match:
        match = re.search(r"\bextrud\w*\b[^.!?]{0,120}\b(?:by|to)\s+([0-9]+(?:[.][0-9]+)?)\s*mm\b(?!\s+(?:wide|long|across|in width)\b)",
                          request, re.I)
    return {"extrusion_height_mm": float(match[1])} if match else {}


def photo_to_3d_stl(
    image_path, output_stl_path, threshold=128, invert=False, simplify_tolerance=1.5,
    target_width_mm=80.0, extrusion_height_mm=2.0,
):
    """Extrude a silhouette as a binary STL in millimeters (Shapely 2.1+)."""
    if not isfinite(extrusion_height_mm) or extrusion_height_mm <= 0:
        raise ValueError("extrusion_height_mm must be positive and finite.")
    try:
        from shapely import Point, Polygon, constrained_delaunay_triangles
    except ImportError as exc:
        raise ImportError("STL export requires Shapely 2.1 or newer.") from exc

    layers, left, top, width, height = _artwork(
        image_path, threshold, invert, simplify_tolerance, target_width_mm, 1,
    )
    rings = layers[0][1]
    shells = sorted((ring for ring in rings if _area(ring) > 0), key=_area)
    outlines = [Polygon(ring) for ring in shells]
    holes = [[] for _ in shells]
    for ring in rings:
        if _area(ring) < 0:
            point = Point(ring[0])
            parent = next(index for index, shell in enumerate(outlines) if shell.covers(point))
            holes[parent].append(ring)

    scale = target_width_mm / width

    def xyz(point, z):
        return (point[0] - left) * scale, (top + height - point[1]) * scale, z

    facets = []
    for shell, interiors in zip(shells, holes):
        for triangle in constrained_delaunay_triangles(Polygon(shell, interiors)).geoms:
            a, b, c = list(triangle.exterior.coords)[:3]
            if _cross(a, b, c) > 0:
                b, c = c, b
            facets.append(tuple(xyz(p, extrusion_height_mm) for p in (a, b, c)))
            facets.append(tuple(xyz(p, 0) for p in (a, c, b)))
        for ring in [shell, *interiors]:
            for a, b in _edges(ring):
                a0, b0 = xyz(a, 0), xyz(b, 0)
                a1, b1 = xyz(a, extrusion_height_mm), xyz(b, extrusion_height_mm)
                facets.extend(((a0, a1, b1), (a0, b1, b0)))

    output = Path(output_stl_path)
    with output.open("wb") as stream:
        stream.write(pack("<80sI", b"Relay photo silhouette", len(facets)))
        for facet in facets:
            a, b, c = np.array(facet, dtype=float)
            normal = np.cross(b - a, c - a)
            normal /= np.linalg.norm(normal)
            stream.write(pack("<12fH", *normal, *facet[0], *facet[1], *facet[2], 0))
    return output
