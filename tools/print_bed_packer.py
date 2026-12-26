"""Measure STL meshes and minimize the number of fixed-orientation shelf plates.

Use parse_stl(path) for mesh measurements, then pass Part(name, width_mm,
depth_mm) instances to pack_parts_on_bed. Results use the bed's lower-left
corner as the origin. This is a rectangular footprint planner. Allow for
brims, supports, and printer-specific exclusion zones before slicing.
"""

from dataclasses import dataclass
from fractions import Fraction
import math
from pathlib import Path
import struct
from typing import Iterable


@dataclass(frozen=True)
class MeshStats:
    width_mm: float
    depth_mm: float
    height_mm: float
    triangle_count: int
    volume_cm3: float


@dataclass(frozen=True)
class Part:
    name: str
    width_mm: float
    depth_mm: float


@dataclass(frozen=True)
class Placement:
    part: Part
    x_mm: float
    y_mm: float


@dataclass(frozen=True)
class Plate:
    placements: tuple[Placement, ...]
    utilization_percent: float


@dataclass(frozen=True)
class PackingResult:
    bed_width_mm: float
    bed_depth_mm: float
    plates: tuple[Plate, ...]

    def to_markdown(self) -> str:
        """Report bounding-box utilization as a percentage of the full bed."""
        lines = [
            f"## Build plates ({self.bed_width_mm:g} × {self.bed_depth_mm:g} mm)",
            "",
            f"**Plates required:** {len(self.plates)}",
        ]
        for index, plate in enumerate(self.plates, 1):
            lines.extend([
                "",
                f"### Plate {index} · {plate.utilization_percent:.1f}% utilization",
                "",
                "| Part | X (mm) | Y (mm) | Width (mm) | Depth (mm) |",
                "| --- | ---: | ---: | ---: | ---: |",
            ])
            for placement in plate.placements:
                part = placement.part
                lines.append(
                    f"| {_markdown_cell(part.name)} | {placement.x_mm:g} | "
                    f"{placement.y_mm:g} | {part.width_mm:g} | {part.depth_mm:g} |"
                )
        return "\n".join(lines)


def _markdown_cell(name):
    replacements = {"&": "&amp;", "<": "&lt;", ">": "&gt;", "|": "&#124;"}
    escaped = (replacements.get(char, "\\" + char if char in "\\*_\u0060[]~" else char)
               for char in " ".join(name.split()))
    return "".join(escaped)


_BINARY_FACET = struct.Struct("<12fH")


def _binary_triangles(stream, count):
    for _ in range(count):
        record = stream.read(_BINARY_FACET.size)
        if len(record) != _BINARY_FACET.size:
            raise ValueError("Truncated binary STL facet")
        values = _BINARY_FACET.unpack(record)
        yield values[3:6], values[6:9], values[9:12]


def _ascii_triangles(stream):
    lines = (line.split() for line in stream if line.strip())

    def expect(*prefix, size=None):
        tokens = next(lines, [])
        if tuple(tokens[:len(prefix)]) != prefix or (size is not None and len(tokens) != size):
            raise ValueError(f"Expected {b' '.join(prefix).decode('ascii')} in ASCII STL")
        return tokens

    expect(b"solid")
    while (tokens := next(lines, []))[:1] != [b"endsolid"]:
        if len(tokens) != 5 or tokens[:2] != [b"facet", b"normal"]:
            raise ValueError("Expected facet normal or endsolid in ASCII STL")
        tuple(map(float, tokens[2:]))
        expect(b"outer", b"loop", size=2)
        vertices = [tuple(map(float, expect(b"vertex", size=4)[1:])) for _ in range(3)]
        expect(b"endloop", size=1)
        expect(b"endfacet", size=1)
        yield vertices
    if next(lines, None) is not None:
        raise ValueError("Unexpected content after ASCII STL endsolid")


def parse_stl(path: str | Path) -> MeshStats:
    """Return dimensions in mm and signed-tetrahedron volume magnitude in cm³.

    STL coordinates are assumed to be millimeters. Volume estimates require a
    closed, consistently wound mesh. Malformed or empty files raise ValueError.
    File access failures propagate as OSError.
    """
    with Path(path).open("rb") as stream:
        header = stream.read(84)
        stream.seek(0, 2)
        file_size = stream.tell()
        count = struct.unpack_from("<I", header, 80)[0] if len(header) == 84 else None
        if count is not None and file_size == 84 + _BINARY_FACET.size * count:
            stream.seek(84)
            return _measure(_binary_triangles(stream, count))
        stream.seek(0)
        return _measure(_ascii_triangles(stream))


def _measure(triangles):
    lower = [math.inf] * 3
    upper = [-math.inf] * 3
    origin = None
    count = 0

    def volume_terms():
        nonlocal count, origin
        for triangle in triangles:
            count += 1
            if origin is None:
                origin = triangle[0]
            shifted = []
            for vertex in triangle:
                for axis, value in enumerate(vertex):
                    if not math.isfinite(value):
                        raise ValueError("STL vertices must be finite")
                    lower[axis] = min(lower[axis], value)
                    upper[axis] = max(upper[axis], value)
                shifted.append(tuple(value - offset for value, offset in zip(vertex, origin)))
            (ax, ay, az), (bx, by, bz), (cx, cy, cz) = shifted
            yield (ax * (by * cz - bz * cy) + ay * (bz * cx - bx * cz)
                   + az * (bx * cy - by * cx)) / 6000.0

    try:
        volume_cm3 = abs(math.fsum(volume_terms()))
    except OverflowError as exc:
        raise ValueError("STL coordinates exceed the supported numeric range") from exc
    if not count:
        raise ValueError("STL contains no triangles")
    dimensions = [high - low for low, high in zip(lower, upper)]
    if not all(map(math.isfinite, (*dimensions, volume_cm3))):
        raise ValueError("STL coordinates exceed the supported numeric range")
    return MeshStats(*dimensions, count, volume_cm3)


def _distance(value, label, allow_zero=False):
    # Exact decimal arithmetic keeps a nominally exact fit valid.
    try:
        distance = Fraction(str(value))
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"{label} must be a finite number") from exc
    if distance < 0 or (not distance and not allow_zero):
        requirement = "nonnegative" if allow_zero else "positive"
        raise ValueError(f"{label} must be {requirement}")
    return distance


def _choices(plates, width, depth, bed_width, bed_depth, limit):
    """Yield new shelf states and the plate, X and Y of each placement."""
    seen_plates = set()
    for plate_index, shelves in enumerate(plates):
        signature = tuple(sorted(shelves))
        if signature in seen_plates:
            continue
        seen_plates.add(signature)

        y = 0
        seen_shelves = set()
        for shelf_index, (used, height) in enumerate(shelves):
            if used + width <= bed_width and (used, height) not in seen_shelves:
                seen_shelves.add((used, height))
                changed = shelves[:shelf_index] + ((used + width, height),) + shelves[shelf_index + 1:]
                yield (plates[:plate_index] + (changed,) + plates[plate_index + 1:],
                       (plate_index, used, y))
            y += height

        if y + depth <= bed_depth:
            changed = shelves + ((width, depth),)
            yield (plates[:plate_index] + (changed,) + plates[plate_index + 1:],
                   (plate_index, 0, y))
    if len(plates) < limit:
        yield plates + (((width, depth),),), (len(plates), 0, 0)


def _fit_within(rectangles, width, depth, limit):
    """Search shelf allocations without recursion or revisiting equivalent states."""
    def choices(plates, index):
        return _choices(plates, *rectangles[index], width, depth, limit)

    visited = [set() for _ in rectangles]
    search = [choices((), 0)]
    positions = []
    while search:
        option = next(search[-1], None)
        if option is None:
            search.pop()
            if positions:
                positions.pop()
            continue
        plates, position = option
        index = len(search)
        if index == len(rectangles):
            return positions + [position]
        signature = tuple(sorted(tuple(sorted(shelves)) for shelves in plates))
        if signature not in visited[index]:
            visited[index].add(signature)
            positions.append(position)
            search.append(choices(plates, index))
    return None


def pack_parts_on_bed(
    parts: Iterable[Part],
    bed_width: float = 256.0,
    bed_depth: float = 256.0,
    margin: float = 5.0,
    spacing: float = 4.0,
) -> PackingResult:
    """Return the minimum plate count for horizontal shelves and fixed XY footprints.

    Each shelf's depth equals its deepest part. Parts retain their input
    orientation and cannot share space outside their bounding boxes. The exact
    search can take exponential time on difficult inputs. Invalid dimensions
    or parts that exceed the usable bed raise ValueError.
    """
    bed_width = _distance(bed_width, "Bed width")
    bed_depth = _distance(bed_depth, "Bed depth")
    margin = _distance(margin, "Margin", allow_zero=True)
    spacing = _distance(spacing, "Spacing", allow_zero=True)
    usable_width = bed_width - 2 * margin
    usable_depth = bed_depth - 2 * margin
    if min(usable_width, usable_depth) <= 0:
        raise ValueError("Margin leaves no usable bed area")

    entries = []
    for part in parts:
        width = _distance(part.width_mm, "Part width")
        depth = _distance(part.depth_mm, "Part depth")
        if width > usable_width or depth > usable_depth:
            raise ValueError(f"Part {part.name!r} exceeds the usable bed")
        entries.append((part, width + spacing, depth + spacing))
    entries.sort(key=lambda entry: (entry[2], entry[1]), reverse=True)
    if not entries:
        return PackingResult(float(bed_width), float(bed_depth), ())

    # Padding each footprint adds one gap after it. Extend the usable area by
    # the same gap to avoid charging spacing at the right and top margins.
    width, depth = usable_width + spacing, usable_depth + spacing
    rectangles = [(w, d) for _, w, d in entries]
    shelves = ()
    best = []
    for rectangle in rectangles:
        shelves, position = next(_choices(shelves, *rectangle, width, depth, len(entries)))
        best.append(position)

    lower_bound = math.ceil(sum(w * d for w, d in rectangles) / (width * depth))
    plate_count = len(shelves)
    for limit in range(lower_bound, plate_count):
        positions = _fit_within(rectangles, width, depth, limit)
        if positions is not None:
            best = positions
            plate_count = limit
            break

    placements = [[] for _ in range(plate_count)]
    areas = [Fraction(0) for _ in range(plate_count)]
    for (part, w, d), (plate_index, x, y) in zip(entries, best):
        placements[plate_index].append(Placement(part, float(x + margin), float(y + margin)))
        areas[plate_index] += (w - spacing) * (d - spacing)
    plates = tuple(
        Plate(tuple(items), float(100 * area / (bed_width * bed_depth)))
        for items, area in zip(placements, areas)
    )
    return PackingResult(float(bed_width), float(bed_depth), plates)
