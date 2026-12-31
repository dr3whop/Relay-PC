"""Generate millimeter-scale OpenSCAD models and export printable artifacts.

Use generate_scad("mounting_bracket", width=45) to get editable source, or
generate_part(output_dir, "box", width=30) to write a model. render_scad accepts
self-contained OpenSCAD text. Each export gets its own directory. Install
OpenSCAD 2021.01 or newer for STL and PNG export, or use the built-in STL
exporter for boxes, cylinders, and plates. OpenSCAD itself checks full syntax.
"""

from dataclasses import dataclass
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile


@dataclass(frozen=True)
class CadResult:
    scad_path: Path
    stl_path: Path | None
    png_path: Path | None
    backend: str
    guidance: str = ""

    def print_preflight(self, *, material="", feed_route=""):
        """Check the generated STL when a P1S preflight was requested."""
        from bambu_print_studio import preflight_mesh
        from desk import SIZES

        if self.stl_path is None:
            raise ValueError("Generate an STL before requesting P1S geometry preflight.")
        with self.stl_path.open("rb") as stream:
            return preflight_mesh(stream.read(SIZES + 1), ".stl", material=material, feed_route=feed_route)


class CadRenderError(RuntimeError):
    """A render failed. The editable source remains at scad_path."""

    def __init__(self, scad_path, reason):
        self.scad_path = scad_path
        super().__init__(f"{reason} Editable source: {scad_path}")


_TEMPLATES = {
    "mounting_bracket": (
        dict(width=30, depth=30, height=30, thickness=4, hole=5),
        """difference() {
    union() {
        cube([width, depth, thickness]);
        cube([width, thickness, height]);
    }
    translate([width/2, depth/2, -1]) cylinder(d=hole, h=thickness+2);
    translate([width/2, thickness+1, height/2])
        rotate([90, 0, 0]) cylinder(d=hole, h=thickness+2);
}""",
    ),
    "cable_clip": (
        dict(diameter=8, width=10, wall=2, opening=5),
        """difference() {
    translate([0, 0, diameter/2+wall])
        rotate([90, 0, 0]) cylinder(d=diameter+2*wall, h=width, center=true);
    translate([0, 0, diameter/2+wall])
        rotate([90, 0, 0]) cylinder(d=diameter, h=width+2, center=true);
    translate([-opening/2, -width/2-1, diameter/2+wall])
        cube([opening, width+2, diameter/2+wall+1]);
}""",
    ),
    "enclosure": (
        dict(width=60, depth=40, height=25, wall=2),
        """difference() {
    cube([width, depth, height]);
    translate([wall, wall, wall])
        cube([width-2*wall, depth-2*wall, height]);
}""",
    ),
    "gridfinity_bin": (
        dict(columns=1, rows=1, height=21, wall=1.6),
        """width = columns*42-0.5;
depth = rows*42-0.5;
difference() {
    union() {
        translate([0, 0, 4]) cube([width, depth, height-4]);
        for (x = [0:columns-1], y = [0:rows-1])
            translate([20.75+42*x, 20.75+42*y, 0])
                hull() {
                    translate([0, 0, 0.05]) cube([36, 36, 0.1], center=true);
                    translate([0, 0, 4]) cube([41, 41, 0.2], center=true);
                }
    }
    translate([wall, wall, 4+wall])
        cube([width-2*wall, depth-2*wall, height]);
}""",
    ),
    "cylindrical_adapter": (
        dict(bottom_diameter=32, top_diameter=24, bore=18, height=20),
        """difference() {
    cylinder(d1=bottom_diameter, d2=top_diameter, h=height);
    translate([0, 0, -1]) cylinder(d=bore, h=height+2);
}""",
    ),
    "box": (dict(width=20, depth=20, height=20), "cube([width, depth, height]);"),
    "plate": (dict(width=40, depth=25, height=3), "cube([width, depth, height]);"),
    "cylinder": (dict(diameter=20, height=20), "cylinder(d=diameter, h=height);"),
}

_PART_ALIASES = {"block": "box", "rectangular block": "box", "rectangular_block": "box"}

_GUIDANCE = (
    "Install OpenSCAD 2021.01 or newer from https://openscad.org/downloads.html. "
    "Add openscad.exe to PATH or install it under Program Files, then rerun the "
    "export. In the OpenSCAD GUI, open the saved SCAD, press F6 to render, "
    "then choose File > Export > Export as STL."
)


def _parameters(part, overrides):
    if part not in _TEMPLATES:
        raise ValueError(f"Unknown part: {part!r}. Choose from {', '.join(_TEMPLATES)}.")
    values = _TEMPLATES[part][0].copy()
    unknown = overrides.keys() - values.keys()
    if unknown:
        raise ValueError(f"Unknown parameters for {part}: {', '.join(sorted(unknown))}.")
    for name, value in overrides.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0.1 <= value <= 1000:
            raise ValueError(f"{name} must be a number from 0.1 to 1000.")
        if name in ("columns", "rows") and (not isinstance(value, int) or value > 12):
            raise ValueError(f"{name} must be an integer from 1 to 12.")
        values[name] = value

    p = values
    if part == "mounting_bracket" and (
        p["hole"] >= min(p["width"], p["depth"] - 2*p["thickness"], p["height"] - 2*p["thickness"])
    ):
        raise ValueError("The bracket holes must fit between the bend and outer edges.")
    if part == "cable_clip" and p["opening"] >= p["diameter"]:
        raise ValueError("The clip opening must be narrower than its inside diameter.")
    if part == "enclosure" and p["wall"] >= min(p["width"]/2, p["depth"]/2, p["height"]):
        raise ValueError("The enclosure dimensions must leave room for its cavity.")
    if part == "gridfinity_bin" and (
        p["wall"] >= min((42*p["columns"]-0.5)/2, (42*p["rows"]-0.5)/2, p["height"]-4)
        or p["height"] <= 4.1
    ):
        raise ValueError("The bin dimensions must leave room above its base and inside its walls.")
    if part == "cylindrical_adapter" and p["bore"] >= min(p["bottom_diameter"], p["top_diameter"]):
        raise ValueError("The bore must be smaller than both outer diameters.")
    return values


def _source(part, values):
    declarations = "\n".join(f"{key} = {value};" for key, value in values.items())
    return f"// Relay {part} (mm)\n$fn = 64;\n{declarations}\n\n{_TEMPLATES[part][1]}\n"


def generate_scad(part, **parameters):
    """Return editable source. Accepted part names and dimensions are in _TEMPLATES."""
    part = _PART_ALIASES.get(part, part)
    return _source(part, _parameters(part, parameters))


_TOKEN = re.compile(
    r'(?P<skip>\s+|//[^\r\n]*|/\*[\s\S]*?\*/)'
    r'|(?P<string>"(?:[^"\\\r\n]|\\[^\r\n])*")'
    r'|(?P<identifier>[$a-zA-Z_][$a-zA-Z_0-9]*)'
    r'|(?P<other>[0-9.{}()[\];,?:=+*%/!#<>|&^\-])'
)
_FILE_OPERATIONS = {"include", "use", "import", "import_dxf", "import_stl", "surface"}
_CALLS = set("""
    module function if for intersection_for let assign assert each
    cube cylinder sphere polyhedron square circle polygon text offset
    translate rotate scale resize mirror multmatrix color render
    union difference intersection hull minkowski linear_extrude rotate_extrude projection
    children concat len lookup min max abs sign ceil floor round sqrt pow exp ln log
    cos sin tan acos asin atan atan2 norm cross rands str chr ord search version version_num
    is_undef is_bool is_num is_string is_list is_function parent_module echo
""".split())


def validate_scad(source):
    """Check lexical structure and accept self-contained geometry and calculations."""
    if not isinstance(source, str) or not source.strip() or len(source) > 100_000:
        raise ValueError("Provide nonempty OpenSCAD source up to 100,000 characters.")
    tokens = []
    position = 0
    while position < len(source):
        if source.startswith("/*", position) and source.find("*/", position + 2) == -1:
            raise ValueError("Unclosed OpenSCAD block comment.")
        match = _TOKEN.match(source, position)
        if match is None:
            raise ValueError(f"Invalid OpenSCAD token at character {position + 1}.")
        if match.lastgroup != "skip":
            tokens.append(match.group())
        position = match.end()

    if not tokens or tokens[-1] not in (";", "}"):
        raise ValueError("OpenSCAD source must end with a statement or block.")
    declared = {
        tokens[index + 1] for index, token in enumerate(tokens[:-2])
        if token in ("module", "function") and tokens[index + 2] == "("
    }
    pairs = {")": "(", "]": "[", "}": "{"}
    stack = []
    for index, token in enumerate(tokens):
        if token in _FILE_OPERATIONS:
            raise ValueError(f"External file operations are disabled: {token}.")
        if token in pairs.values():
            stack.append(token)
        if token in pairs and (not stack or stack.pop() != pairs[token]):
            raise ValueError("Unbalanced OpenSCAD delimiters.")
        if (
            index + 1 < len(tokens) and tokens[index + 1] == "("
            and _TOKEN.fullmatch(token).lastgroup == "identifier"
            and token not in _CALLS and token not in declared
        ):
            raise ValueError(f"Unsupported OpenSCAD call: {token}.")
    if stack:
        raise ValueError("Unbalanced OpenSCAD delimiters.")
    return source


def _find_openscad():
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        directory = os.environ.get(variable)
        if directory:
            candidate = Path(directory) / "OpenSCAD" / "openscad.exe"
            if candidate.is_file():
                return candidate.resolve()
    name = "openscad.exe" if os.name == "nt" else "openscad"
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        directory = Path(entry.strip('"'))
        candidate = directory / name
        if directory.is_absolute() and candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate.resolve()
    return None


_TRIANGLE = struct.Struct("<12fH")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _normal(a, b, c):
    ux, uy, uz = (end - start for start, end in zip(a, b))
    vx, vy, vz = (end - start for start, end in zip(a, c))
    cross = uy*vz - uz*vy, uz*vx - ux*vz, ux*vy - uy*vx
    length = math.hypot(*cross)
    if not length:
        raise ValueError("STL contains a degenerate facet.")
    return tuple(component / length for component in cross)


def _primitive_triangles(part, values):
    h = values["height"]
    if part == "cylinder":
        radius = values["diameter"] / 2
        ring = [(radius * math.cos(i * math.tau / 64), radius * math.sin(i * math.tau / 64))
                for i in range(64)]
        for index, (x, y) in enumerate(ring):
            nx, ny = ring[(index + 1) % len(ring)]
            a, b, c, d = (x, y, 0), (nx, ny, 0), (nx, ny, h), (x, y, h)
            yield a, b, c
            yield a, c, d
            yield (0, 0, 0), b, a
            yield (0, 0, h), d, c
        return

    w, d = values["width"], values["depth"]
    vertices = [(0, 0, 0), (w, 0, 0), (w, d, 0), (0, d, 0),
                (0, 0, h), (w, 0, h), (w, d, h), (0, d, h)]
    for a, b, c, e in ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
                       (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
        yield vertices[a], vertices[b], vertices[c]
        yield vertices[a], vertices[c], vertices[e]


def _write_primitive(path, part, values):
    triangles = list(_primitive_triangles(part, values))
    with path.open("xb") as output:
        output.write(b"Relay primitive".ljust(80, b"\0"))
        output.write(struct.pack("<I", len(triangles)))
        for a, b, c in triangles:
            output.write(_TRIANGLE.pack(*_normal(a, b, c), *a, *b, *c, 0))


def _check_stl(path):
    with path.open("rb") as model:
        header = model.read(84)
        if len(header) != 84:
            raise ValueError("OpenSCAD produced an incomplete binary STL.")
        count = struct.unpack_from("<I", header, 80)[0]
        if not 0 < count <= 500_000 or path.stat().st_size != 84 + count * _TRIANGLE.size:
            raise ValueError("OpenSCAD produced an empty, oversized, or invalid binary STL.")
        edges = {}
        for _ in range(count):
            facet = _TRIANGLE.unpack(model.read(_TRIANGLE.size))
            a, b, c = facet[3:6], facet[6:9], facet[9:12]
            if not all(map(math.isfinite, facet[:12])):
                raise ValueError("STL has non-finite coordinates or normals.")
            _normal(a, b, c)
            for start, end in ((a, b), (b, c), (c, a)):
                edge = (start, end)
                if edge in edges:
                    raise ValueError("STL has overlapping or inconsistently oriented facets.")
                edges[edge] = None
        if any((end, start) not in edges for start, end in edges):
            raise ValueError("STL has open edges.")


def _export(output_dir, source, primitive, timeout):
    if (
        isinstance(timeout, bool) or not isinstance(timeout, (int, float))
        or not 0 < timeout <= 600
    ):
        raise ValueError("timeout must be greater than zero and at most 600 seconds.")
    root = Path(output_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="relay-cad-", dir=root))
    scad = directory / "model.scad"
    stl = directory / "model.stl"
    png = directory / "preview.png"
    scad.write_text(source, encoding="utf-8")
    executable = _find_openscad()
    if executable is None:
        if primitive is None:
            return CadResult(scad, None, None, "scad", _GUIDANCE)
        _write_primitive(stl, *primitive)
        return CadResult(scad, stl, None, "stdlib", _GUIDANCE)

    env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR") if key in os.environ}
    env.update({key: str(directory) for key in (
        "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR", "OPENSCADPATH"
    )})
    try:
        for options, target in (
            (["--export-format", "binstl"], stl),
            (["--render", "--imgsize=800,600", "--viewall", "--autocenter"], png),
        ):
            subprocess.run(
                [str(executable), *options, "-o", target.name, scad.name],
                cwd=directory, env=env, shell=False, check=True, timeout=timeout,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            if target == stl:
                _check_stl(stl)
        with png.open("rb") as preview:
            if preview.read(16) != _PNG_SIGNATURE + b"\x00\x00\x00\rIHDR" or png.stat().st_size < 45:
                raise ValueError("OpenSCAD produced an invalid PNG preview.")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        for target in (stl, png):
            target.unlink(missing_ok=True)
        raise CadRenderError(scad, f"OpenSCAD export failed: {error}.") from error
    return CadResult(scad, stl, png, "openscad")


def render_scad(output_dir, source, *, timeout=60):
    """Render self-contained source with an isolated working directory and environment."""
    return _export(output_dir, validate_scad(source), None, timeout)


def generate_part(output_dir, part, *, timeout=60, **parameters):
    """Generate and export a named part. The timeout applies to each OpenSCAD call."""
    part = _PART_ALIASES.get(part, part)
    values = _parameters(part, parameters)
    primitive = (part, values) if part in ("box", "cylinder", "plate") else None
    return _export(output_dir, _source(part, values), primitive, timeout)
