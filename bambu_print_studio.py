"""Standalone P1S print preparation and LAN handoff.

Use inspect_file(), edit_print(), edit_scad(), render_scad() and preflight()
with local paths. Missing estimates or geometry are reported as None. IDs
and AMS slots are one-based; use "external" for the external spool. An
explicit mapping replaces the saved mapping. Edited paths default to a
sibling copy. SCAD rendering needs OpenSCAD and accepts self-contained
designs. There is no slicing dependency.

BambuPrintStudio uses the bridge's BAMBU_IP, BAMBU_ACCESS_CODE, BAMBU_SERIAL
and optional BAMBU_CERT_SHA256. sync_jobs() refreshes the read-only SD
snapshot; upload() stages files without starting them. send() runs preflight,
checks idle state, uploads a unique file and waits for an MQTT start reply.
Always review warnings and the physical printer before passing confirm=True.
open_in_slicer() hands off locally or opens the official Connect help page
for manual import. No file is sent to the browser.

Verification: python -m unittest tests/test_bambu_print_studio.py
Protocol references: github.com/bambulab/BambuStudio (3MF/config),
github.com/Doridian/OpenBambuAPI/blob/main/mqtt.md (LAN MQTT), and
github.com/voska/bambu/blob/main/docs/protocol.md (implicit FTPS).
"""

from contextlib import contextmanager
from copy import copy
import ftplib
import hashlib
import json
import math
import os
from pathlib import Path
import posixpath
import re
import secrets
import shutil
import socket
import ssl
import struct
import subprocess
import tempfile
from urllib.parse import quote
import webbrowser
import xml.etree.ElementTree as ET
import zipfile

from bambu_printer_bridge import BambuPrinterBridge, BambuPrinterError
import slicer_inspector as slicer
from stl_cad_generator import _find_openscad, validate_scad


P1S_BUILD_MM = 256
_LIMIT = 128 * 1024 * 1024
_CONFIG = "metadata/project_settings.config"
_STUDIO = "metadata/relay_print_studio.config"
_PLATE = re.compile(r"metadata/plate_([1-9]\d{0,8})\.gcode", re.I)
_MARKER = "; relay_print_studio = "
_NUM = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
_PARAM = re.compile(r"([A-Z])\s*(" + _NUM + r")(?![\d.])", re.I)
_COMMAND = re.compile(r"^\s*([GMT])(\d+)(?![\d.])", re.I)
_SCAD_TOKEN = re.compile(
    r'//[^\r\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|'
    r'[A-Za-z_$][\w$]*|' + _NUM + r'(?:[eE][+-]?\d+)?|\s+|.', re.ASCII
)
_SCAD_LITERAL = re.compile(r"(?:true|false|" + _NUM + r"(?:[eE][+-]?\d+)?)$")
_CONNECT = "https://wiki.bambulab.com/en/software/bambu-connect"
_EXTENSIONS = {".3mf", ".gcode", ".stl", ".scad"}
_BLOCKING = {
    "nozzle_mismatch", "printer_mismatch", "tpu_in_ams", "tpu_route_unknown",
    "nozzle_temperature_exceeds_limit", "bed_temperature_exceeds_limit",
}


def _file(path, allowed=_EXTENSIONS):
    path = Path(path)
    if path.suffix.lower() not in allowed:
        raise ValueError("Choose a supported print file.")
    if not path.is_file():
        raise FileNotFoundError(path)
    return path.resolve()


def _read(stream, limit=_LIMIT):
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Print data exceeds the supported size limit.")
    return data


def _write_copy(source, destination, extension, overwrite, writer):
    default = ".edited" if source.suffix.lower() == extension else ""
    target = Path(destination) if destination is not None else source.with_name(
        source.stem + default + extension
    )
    if target.suffix.lower() != extension:
        raise ValueError(f"The destination must end in {extension}.")
    target = target.absolute()
    # Stage next to the destination. Linking publishes a complete new file
    # atomically and fails if a concurrent writer created the destination.
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        pending = Path(directory) / target.name
        writer(pending)
        if overwrite:
            os.replace(pending, target)
        else:
            os.link(pending, target)
    return target


def _mapping(mapping):
    result = dict(mapping or {})
    if any(type(key) is not int or not 1 <= key <= 254 or
           not (value == "external" or type(value) is int and 1 <= value <= 4)
           for key, value in result.items()):
        raise ValueError("Map filament IDs 1–254 to AMS slots 1–4 or 'external'.")
    return result


def _saved(data):
    settings = json.loads(data)
    if not isinstance(settings, dict) or not isinstance(settings.get("ams_mapping", {}), dict):
        raise ValueError("Invalid saved print studio settings.")
    try:
        settings["ams_mapping"] = _mapping({int(k): v for k, v in settings.get("ams_mapping", {}).items()})
    except (TypeError, ValueError):
        raise ValueError("Invalid saved AMS mapping.") from None
    return settings


def _members(archive):
    members = {}
    for entry in archive.infolist():
        name = entry.filename.replace("\\", "/").lower()
        if name in members:
            raise ValueError(f"Duplicate 3MF member {name}.")
        members[name] = entry
    return members


def _member(archive, entry, limit=_LIMIT):
    with archive.open(entry) as stream:
        return _read(stream, limit)


def _xml(archive, entry):
    data = _member(archive, entry).decode("utf-8-sig")
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", data, re.I):
        raise ValueError("3MF XML declarations for DTDs and entities are unsupported.")
    return ET.fromstring(data)


def _plates(archive, members):
    result = {int(match[1]): entry.filename for name, entry in members.items()
              if (match := _PLATE.fullmatch(name))}
    entry = members.get("metadata/model_settings.config")
    if entry:
        for index, (settings, _) in slicer._xml_plates(_xml(archive, entry)).items():
            name = (settings.get("gcode_file") or "").replace("\\", "/").lower()
            if name.endswith(".gcode") and name in members:
                result[index] = members[name].filename
    return result


class _Bounds:
    def __init__(self):
        self.low = [math.inf] * 3
        self.high = [-math.inf] * 3

    def add(self, point):
        for axis, value in enumerate(point):
            if not math.isfinite(value):
                raise ValueError("Geometry contains a nonfinite coordinate.")
            self.low[axis] = min(self.low[axis], value)
            self.high[axis] = max(self.high[axis], value)

    def dimensions(self):
        return ([round(high - low, 5) for low, high in zip(self.low, self.high)]
                if self.low[0] != math.inf else None)


_IDENTITY = (1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0)
_UNITS = {"micron": .001, "millimeter": 1, "centimeter": 10, "inch": 25.4,
          "foot": 304.8, "meter": 1000}


def _transform(point, matrix):
    return tuple(sum(point[row] * matrix[row * 3 + axis] for row in range(3))
                 + matrix[9 + axis] for axis in range(3))


def _attr(node, name):
    return next((value for key, value in node.attrib.items()
                 if key.rsplit("}", 1)[-1] == name), None)


def _model_geometry(archive, members):
    root_name = "3d/3dmodel.model"
    if entry := members.get("_rels/.rels"):
        for relation in _xml(archive, entry):
            if relation.get("Type", "").endswith("/3dmodel"):
                root_name = relation.get("Target", "").lstrip("/").lower()
                break
    if root_name not in members:
        return None, None, None
    models = {}
    bounds = _Bounds()
    mesh_count = 0
    visits = 0

    def load(name):
        if name not in models:
            if name not in members:
                raise ValueError(f"Missing 3MF model {name}.")
            root = _xml(archive, members[name])
            objects = {node.get("id"): node for node in root.findall("./{*}resources/{*}object")}
            models[name] = root, objects
        return models[name]

    def walk(name, node, chain=(), ancestors=()):
        nonlocal mesh_count, visits
        visits += 1
        if len(ancestors) >= 64 or visits > 100_000:
            raise ValueError("3MF component expansion exceeds the supported limit.")
        location = _attr(node, "path") or name
        if location != name:
            location = posixpath.normpath(location.lstrip("/") if location.startswith("/")
                                          else posixpath.join(posixpath.dirname(name), location)).lower()
        key = location, node.get("objectid")
        _, objects = load(location)
        if key in ancestors or key[1] not in objects:
            raise ValueError("Invalid or cyclic 3MF component reference.")
        matrix = tuple(map(float, node.get("transform", "").split())) or _IDENTITY
        if len(matrix) != 12 or not all(map(math.isfinite, matrix)):
            raise ValueError("Invalid 3MF transform.")
        chain = (matrix,) + chain
        obj = objects[key[1]]
        mesh = obj.find("{*}mesh")
        if mesh is not None:
            mesh_count += 1
            for vertex in mesh.findall("./{*}vertices/{*}vertex"):
                point = tuple(float(vertex.attrib[axis]) for axis in "xyz")
                for transform in chain:
                    point = _transform(point, transform)
                bounds.add(tuple(value * scale for value in point))
        for component in obj.findall("./{*}components/{*}component"):
            walk(location, component, chain, ancestors + (key,))

    root, _ = load(root_name)
    scale = _UNITS.get(root.get("unit", "millimeter"))
    if scale is None:
        raise ValueError("Unsupported 3MF geometry unit.")
    items = [item for item in root.findall("./{*}build/{*}item")
             if item.get("printable", "1").lower() not in {"0", "false"}]
    for item in items:
        walk(root_name, item)
    return bounds.dimensions(), mesh_count, len(items)


def _stl_geometry(path):
    with path.open("rb") as stream:
        data = _read(stream)
    count = struct.unpack_from("<I", data, 80)[0] if len(data) >= 84 else 0
    if count and len(data) == 84 + 50 * count:
        triangles = (struct.unpack_from("<9f", data, 96 + index * 50) for index in range(count))
    else:
        body = data.decode("ascii", errors="replace")
        if not re.match(r"\s*solid\b", body, re.I) or not re.search(r"(?im)^\s*endsolid\b", body):
            raise ValueError("Invalid or empty STL.")
        facets = re.findall(r"\bfacet\s+normal\b(.*?)\bendfacet\b", body, re.I | re.S)
        triangles = (
            tuple(float(value) for vertex in re.findall(
                r"(?im)^\s*vertex\s+(\S+)\s+(\S+)\s+(\S+)\s*$", facet
            ) for value in vertex)
            for facet in facets
        )

    bounds = _Bounds()
    edges, parents = {}, []

    def root(index):
        while index != parents[index]:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    for index, triangle in enumerate(triangles):
        if len(triangle) != 9:
            raise ValueError("Incomplete STL triangle.")
        vertices = [triangle[start:start + 3] for start in (0, 3, 6)]
        parents.append(index)
        for vertex in vertices:
            bounds.add(vertex)
        for first, second in zip(vertices, vertices[1:] + vertices[:1]):
            edge = tuple(sorted((first, second)))
            previous = edges.setdefault(edge, index)
            parents[root(index)] = root(previous)
    if not parents:
        raise ValueError("Invalid or empty STL.")
    return bounds.dimensions(), len({root(index) for index in range(len(parents))})


def _scad_variables(source):
    tokens = [match for match in _SCAD_TOKEN.finditer(source)
              if not match.group().isspace() and not match.group().startswith(("//", "/*"))]
    variables, assigned = {}, set()
    depth = 0
    boundary = True
    for index, token in enumerate(tokens):
        text = token.group()
        if depth == 0 and boundary and re.fullmatch(r"[A-Za-z_$][\w$]*", text):
            tail = tokens[index + 1:index + 4]
            if tail and tail[0].group() == "=":
                if text in assigned:
                    variables.pop(text, None)
                elif len(tail) == 3 and tail[2].group() == ";" and _SCAD_LITERAL.fullmatch(tail[1].group()):
                    literal = tail[1].group()
                    value = {"true": True, "false": False}.get(literal)
                    if value is None:
                        value = float(literal) if re.search(r"[.eE]", literal) else int(literal)
                    if type(value) is not float or math.isfinite(value):
                        variables[text] = value, tail[1].span()
                assigned.add(text)
        if text in {"(", "[", "{"}:
            depth += 1
        elif text in {")", "]", "}"}:
            depth -= 1
        boundary = depth == 0 and text in {";", "}"}
    return variables


def _scad_source(path):
    with path.open("rb") as stream:
        return _read(stream, 100_000).decode("utf-8-sig")


def _literal(value):
    if type(value) is bool:
        return str(value).lower()
    if type(value) is int or type(value) is float and math.isfinite(value):
        return str(value)
    raise ValueError("Use finite numeric or boolean OpenSCAD values.")


def edit_scad(path, variables, *, destination=None, overwrite=False):
    """Edit unambiguous top-level scalar assignments and return the copy path."""
    path = _file(path, {".scad"})
    source = _scad_source(path)
    available = _scad_variables(source)
    if not variables or set(variables) - available.keys():
        raise ValueError("Choose existing, unambiguous top-level numeric or boolean variables.")
    edits = [(available[name][1], _literal(value)) for name, value in variables.items()]
    for (start, end), replacement in sorted(edits, reverse=True):
        source = source[:start] + replacement + source[end:]
    return _write_copy(path, destination, ".scad", overwrite,
                       lambda pending: pending.write_bytes(source.encode("utf-8")))


def render_scad(path, *, destination=None, overwrite=False, timeout=60):
    """Render a self-contained SCAD file with installed OpenSCAD and verify the STL."""
    path = _file(path, {".scad"})
    source = validate_scad(_scad_source(path))
    executable = _find_openscad()
    if executable is None:
        raise FileNotFoundError("Install the OpenSCAD CLI to render STL.")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Use a positive render timeout.")

    def render(pending):
        with tempfile.TemporaryDirectory(dir=pending.parent) as directory:
            # Render the exact validated source from a private staging directory.
            staged = Path(directory) / "model.scad"
            staged.write_text(source, encoding="utf-8")
            completed = subprocess.run(
                [str(executable), "-o", str(pending), str(staged)],
                cwd=directory, capture_output=True, timeout=timeout, check=False,
            )
            if completed.returncode or not pending.is_file():
                raise ValueError("OpenSCAD could not render the design.")
        _stl_geometry(pending)

    return _write_copy(path, destination, ".stl", overwrite, render)

class _Motion:
    """Track nominal P1S linear motion in mm and filament length in mm."""

    def __init__(self):
        self.xyz = [0.0] * 3
        self.e = 0.0
        self.absolute = True
        self.absolute_e = True
        self.feed = None
        self.bounds = _Bounds()
        self.linear = True
        self.arc_extrusion = False
        self.moved = False
        self.ams_commands = False
        self.flow_factor = 1.0

    def step(self, command, params):
        if command in {"G20", "G5", "G10", "G11", "M200"}:
            if command != "M200" or params.get("D", params.get("S")) != 0:
                self.linear = False
        if command in {"M620", "M621"}:
            self.ams_commands = True
        if command in {"G90", "G91"}:
            self.absolute = command == "G90"
        if command in {"M82", "M83"}:
            self.absolute_e = command == "M82"
        if command == "M221" and "S" in params:
            self.flow_factor = params["S"] / 100
        if command == "G28":
            for index, axis in enumerate("XYZ"):
                if axis in params or not params.keys() & {"X", "Y", "Z"}:
                    self.xyz[index] = 0
        if command == "G92":
            for index, axis in enumerate("XYZ"):
                if axis in params:
                    self.xyz[index] = params[axis]
            self.e = params.get("E", self.e)
        if command not in {"G0", "G1", "G2", "G3"}:
            return 0.0, 0.0
        self.moved |= bool(params.keys() & {"X", "Y", "Z", "E"})
        self.feed = params.get("F", self.feed)
        previous = self.xyz
        self.xyz = [
            params[axis] + (0 if self.absolute else old) if axis in params else old
            for axis, old in zip("XYZ", previous)
        ]
        extrusion = 0.0
        if "E" in params:
            extrusion = params["E"] - self.e if self.absolute_e else params["E"]
            self.e += extrusion
        distance = math.dist(previous, self.xyz)
        if command in {"G2", "G3"}:
            self.arc_extrusion |= extrusion > 0
            # A chord is a conservative lower bound for an arc's length.
            if extrusion > 0 and distance == 0:
                if "R" in params or not (radius := math.hypot(params.get("I", 0), params.get("J", 0))):
                    self.linear = False
                else:
                    distance = math.tau * radius
        if extrusion > 0 and distance > 0:
            self.bounds.add(previous)
            self.bounds.add(self.xyz)
        return extrusion, distance


def _gcode_line(line):
    code, separator, comment = line.rstrip("\r\n").partition(";")
    ending = line[len(line.rstrip("\r\n")):]
    match = _COMMAND.match(code)
    if not match:
        return code, separator + comment + ending, "", {}
    command = match[1].upper() + str(int(match[2]))
    params = {param[1].upper(): float(param[2]) for param in _PARAM.finditer(code, match.end())}
    if not all(map(math.isfinite, params.values())):
        raise ValueError("Invalid G-code numeric parameter.")
    return code, separator + comment + ending, command, params


def _gcode_info(source):
    motion = _Motion()
    settings, heaters, objects = {}, {}, set()
    for line in source.splitlines():
        code, _, command, params = _gcode_line(line)
        motion.step(command, params)
        if command in {"M104", "M109", "M140", "M190"}:
            heater = "nozzle" if command in {"M104", "M109"} else "bed"
            heaters[heater] = max(heaters.get(heater, 0), params.get("S", 0), params.get("R", 0))
        if match := re.match(r"^\s*;\s*((?:MIN|MAX)[XYZ])\s*[:=]\s*(" + _NUM + r")\s*$", line, re.I):
            settings[match[1].upper()] = float(match[2])
        if match := re.match(r"\s*EXCLUDE_OBJECT_DEFINE\s+NAME=(\S+)", code, re.I):
            objects.add(match[1])
    dims = [settings.get(f"MAX{axis}", math.nan) - settings.get(f"MIN{axis}", math.nan) for axis in "XYZ"]
    if all(math.isfinite(value) and value >= 0 for value in dims):
        dimensions, basis = [round(value, 5) for value in dims], "gcode_header"
    elif motion.linear and not motion.arc_extrusion and (dimensions := motion.bounds.dimensions()) is not None:
        basis = "extrusion_toolpath"
    else:
        dimensions, basis = None, None
    return {
        "dimensions_mm": dimensions, "dimension_basis": basis,
        "part_count": len(objects) or None,
        "has_motion": motion.moved, "has_ams_commands": motion.ams_commands,
        "max_heater_c": heaters,
    }


def _decode_gcode(data):
    return data.decode("utf-8-sig")


def _gcode_source(path):
    with path.open("rb") as stream:
        return _decode_gcode(_read(stream))


def _saved_gcode(source):
    entries = [line[len(_MARKER):] for line in source.splitlines() if line.startswith(_MARKER)]
    if len(entries) > 1:
        raise ValueError("Multiple studio settings records in G-code.")
    return _saved(entries[0]) if entries else {}


def inspect_file(path, *, ams_mapping=None, render_geometry=False):
    """Return a JSON-ready format, geometry, estimates, settings and per-plate summary."""
    path = _file(path)
    extension = path.suffix.lower()
    base = dict(
        file_name=path.name, format=extension[1:], is_sliced=False,
        dimensions_mm=None, dimension_basis=None, mesh_count=None, part_count=None,
        estimated_time_seconds=None, filament_weight_g=None, filament_length_m=None,
        nozzle_temperature_c=None, bed_temperature_c=None, nozzle_diameter_mm=None,
        printer_model=None, filaments=[], ams_slots=[], plates=[], warnings=[],
        ams_mapping={}, scad_variables={}, estimates_stale=False,
    )
    if extension == ".scad":
        base["scad_variables"] = {name: value for name, (value, _) in
                                  _scad_variables(_scad_source(path)).items()}
        if render_geometry:
            with tempfile.TemporaryDirectory() as directory:
                stl = render_scad(path, destination=Path(directory) / "model.stl")
                dimensions, count = _stl_geometry(stl)
            base.update(dimensions_mm=dimensions, mesh_count=count, part_count=count,
                        dimension_basis="rendered_scad")
        return base
    if extension == ".stl":
        dimensions, count = _stl_geometry(path)
        return dict(base, dimensions_mm=dimensions, mesh_count=count, part_count=count,
                    dimension_basis="stl_mesh")

    motion = {}
    if extension == ".gcode":
        source = _gcode_source(path)
        saved = _saved_gcode(source)
        motion = {1: _gcode_info(source)}
        base.update(dimensions_mm=motion[1]["dimensions_mm"], dimension_basis=motion[1]["dimension_basis"],
                    part_count=motion[1]["part_count"])
    else:
        try:
            with zipfile.ZipFile(path) as archive:
                members = _members(archive)
                saved = _saved(_member(archive, members[_STUDIO], 65536)) if _STUDIO in members else {}
                dims, meshes, parts = _model_geometry(archive, members)
                base.update(dimensions_mm=dims, mesh_count=meshes, part_count=parts,
                            dimension_basis="3mf_build" if dims is not None else None)
                for plate, member in _plates(archive, members).items():
                    motion[plate] = dict(
                        _gcode_info(_decode_gcode(_member(archive, archive.getinfo(member)))),
                        gcode_member=member,
                    )
                if dims is None and len(motion) == 1:
                    info = next(iter(motion.values()))
                    base.update(dimensions_mm=info["dimensions_mm"], dimension_basis=info["dimension_basis"],
                                part_count=info["part_count"])
        except (zipfile.BadZipFile, ET.ParseError, KeyError) as error:
            raise ValueError("Invalid 3MF archive or model.") from error

    mapping = _mapping(saved.get("ams_mapping") if ams_mapping is None else ams_mapping)
    base.update(slicer.inspect_slicer_file(path, ams_mapping=mapping))
    base["ams_mapping"] = mapping
    base["estimates_stale"] = bool(saved.get("estimates_stale"))
    for plate in base["plates"]:
        plate.update(motion.get(plate["plate"], {}))
        if base["estimates_stale"]:
            plate["estimated_time_seconds"] = None
    if base["estimates_stale"]:
        base["estimated_time_seconds"] = None
    return base


_NOZZLE = {"nozzle_temperature", "nozzle_temperature_initial_layer", "temperature", "first_layer_temperature"}
_BED = {"bed_temperature", "bed_temperature_initial_layer", "first_layer_bed_temperature"}
_BED |= {key + suffix for key in slicer._BED_SETTINGS.values() for suffix in ("", "_initial_layer")}
_FAN = {"fan_min_speed", "fan_max_speed", "overhang_fan_speed"}
_FLOW = "filament_max_volumetric_speed"


def _validated_edits(nozzle_temp, bed_temp, flow_cap, fan_percent):
    edits = {}
    for name, value, lower, upper in (
        ("nozzle", nozzle_temp, 170, 300), ("bed", bed_temp, 0, 100),
        ("flow", flow_cap, .1, 32), ("fan", fan_percent, 0, 100),
    ):
        if value is not None:
            if type(value) not in {int, float} or not lower <= value <= upper:
                raise ValueError(f"{name} must be a number from {lower} to {upper}.")
            edits[name] = value
    return edits


def _setting_edits(edits):
    groups = {"nozzle": _NOZZLE, "bed": _BED, "flow": {_FLOW}, "fan": _FAN}
    return {key: value for name, value in edits.items() for key in groups[name]}


def _config_copy(settings, edits):
    if not isinstance(settings, dict):
        raise ValueError("Expected a 3MF project settings object.")
    types = slicer._vector(settings.get("filament_type")) or []
    replacements = _setting_edits(edits)
    for key, value in replacements.items():
        current = settings.get(key)
        if isinstance(current, list):
            settings[key] = [str(value) if isinstance(entry, str) else value for entry in current]
        elif key in settings:
            settings[key] = str(value) if isinstance(current, str) else value
    defaults = {"nozzle": {"nozzle_temperature", "nozzle_temperature_initial_layer"},
                "bed": {"bed_temperature", "bed_temperature_initial_layer"},
                "flow": {_FLOW}, "fan": _FAN}
    if "bed" in edits and (key := slicer._BED_SETTINGS.get(str(settings.get("curr_bed_type", "")).lower())):
        defaults["bed"].update({key, key + "_initial_layer"})
    for name, value in edits.items():
        for key in defaults[name]:
            settings.setdefault(key, [str(value)] * max(1, len(types)))
    return json.dumps(settings, ensure_ascii=False, indent=2).encode("utf-8")


def _plot_feed(code, params, motion, extrusion, distance, cap, emitted):
    if motion.flow_factor < 0:
        raise ValueError("Reslice G-code using a supported extrusion multiplier.")
    target = motion.feed
    if extrusion > 0:
        if target is None or target <= 0:
            raise ValueError("Reslice G-code with an explicit positive feed rate.")
        # For an E-only move the commanded F is filament mm/min.
        ratio = (distance or extrusion) / extrusion
        area = math.pi * (1.75 / 2) ** 2
        effective = area * motion.flow_factor
        if effective:
            ceiling = math.floor(cap * 60 * ratio / effective * 1000) / 1000
            if ceiling <= 0:
                raise ValueError("Reslice this toolpath to apply such a low flow cap.")
            target = min(target, ceiling)
    if target is None or target == params.get("F", emitted):
        return code, target if "F" in params else emitted
    if "F" in params:
        code = re.sub(r"(?i)F\s*" + _NUM, f"F{target:.3f}", code, count=1)
    else:
        code = code.rstrip() + f" F{target:.3f} "
    return code, target


def _edit_gcode(source, edits, saved, *, write_record):
    new_lines = []
    changed_settings = set()
    motion = _Motion()
    emitted_feed = None
    settings = _setting_edits(edits)
    for line in source.splitlines(keepends=True):
        if line.startswith(_MARKER):
            continue
        code, suffix, command, params = _gcode_line(line)
        if edits and (re.match(r"^\s*N\d", code, re.I) or "*" in code):
            raise ValueError("Reslice checksummed or numbered G-code before editing.")
        if command in {"M104", "M109", "M140", "M190", "M106"}:
            name = ("nozzle" if command in {"M104", "M109"} else
                    "bed" if command in {"M140", "M190"} else "fan")
            if name in edits and (name != "fan" or params.get("P", 1) == 1):
                target = edits[name] if name != "fan" else round(edits[name] * 255 / 100)
                letters = "S" if name == "fan" else "SR"
                if any(params.get(letter, 0) > 0 for letter in letters):
                    changed_settings.add(name)
                    code = re.sub(
                        rf"(?i)([{letters}]\s*)(" + _NUM + r")",
                        lambda match: f"{match[1]}{target}" if float(match[2]) > 0 else match[0], code,
                    )
        if "flow" in edits:
            extrusion, distance = motion.step(command, params)
            if not motion.linear or command in {"G18", "G19", "G93", "G95"} or (
                command == "M220" and params.get("S", 100) != 100
            ):
                raise ValueError("Reslice G-code with unsupported motion or speed modes to cap flow.")
            if command in {"G0", "G1", "G2", "G3"}:
                code, emitted_feed = _plot_feed(code, params, motion, extrusion, distance, edits["flow"], emitted_feed)
                if extrusion > 0:
                    changed_settings.add("flow")
        if match := re.match(r"(\s*;\s*)([\w ]+?)(\s*[:=]\s*)([^\r\n]*)(\r?\n|\r|$)", line):
            key = match[2].strip().lower()
            if key in settings:
                old = match[4]
                separator = ";" if ";" in old else "," if "," in old else ""
                replacement = str(settings[key])
                if separator:
                    replacement = separator.join(replacement for _ in old.split(separator))
                new_lines.append(match[1] + match[2] + match[3] + replacement + match[5])
                continue
        new_lines.append(code + suffix)
    if missing := edits.keys() - changed_settings:
        raise ValueError(f"No supported active G-code commands found for {', '.join(sorted(missing))}. Reslice the project.")
    output = "".join(new_lines)
    if write_record:
        newline = "\r\n" if "\r\n" in source else "\n"
        output = _MARKER + json.dumps(saved, sort_keys=True) + newline + output
    return output.encode("utf-8")


def edit_print(path, *, destination=None, overwrite=False, nozzle_temp=None, bed_temp=None,
               flow_cap=None, fan_percent=None, ams_mapping=None):
    """Copy and edit print settings. Flow caps apply at nominal printer speed.

    Flow edits use 1.75 mm filament and preserve the modal feed for following
    moves. XY arc extrusion is limited conservatively by chord length. Reslice
    inputs with unsupported extrusion or speed modes.
    Heater shutdown and zero fan commands are preserved. AMS entries are
    handoff metadata and keep the slicer's logical tool IDs intact.
    """
    path = _file(path, {".3mf", ".gcode"})
    extension = path.suffix.lower()
    edits = _validated_edits(nozzle_temp, bed_temp, flow_cap, fan_percent)
    mapping = None if ams_mapping is None else _mapping(ams_mapping)
    if not edits and mapping is None:
        raise ValueError("Provide at least one print setting to edit.")

    def update(saved):
        if mapping is not None:
            saved["ams_mapping"] = mapping
        if "flow" in edits:
            saved["estimates_stale"] = True
        return saved

    def write(pending):
        if extension == ".gcode":
            source = _gcode_source(path)
            data = _edit_gcode(source, edits, update(_saved_gcode(source)), write_record=True)
            pending.write_bytes(data)
            return
        with zipfile.ZipFile(path) as archive, zipfile.ZipFile(pending, "w", zipfile.ZIP_DEFLATED) as output:
            members = _members(archive)
            if sum(entry.file_size for entry in members.values()) > 1024**3:
                raise ValueError("The expanded 3MF exceeds 1 GiB.")
            saved = update(_saved(_member(archive, members[_STUDIO], 65536)) if _STUDIO in members else {})
            replacements = {_STUDIO: json.dumps(saved, sort_keys=True).encode("utf-8")}
            if edits:
                config = json.loads(_member(archive, members[_CONFIG], 8 * 1024**2)) if _CONFIG in members else {}
                plates = _plates(archive, members)
                if not plates and _CONFIG not in members:
                    raise ValueError("Print settings require a Bambu project profile or sliced plate.")
                if _CONFIG in members:
                    replacements[_CONFIG] = _config_copy(config, edits)
                for member in set(plates.values()):
                    name = member.replace("\\", "/").lower()
                    data = _member(archive, members[name])
                    replacements[name] = _edit_gcode(_decode_gcode(data), edits, {}, write_record=False)
                    if name + ".md5" in members:
                        before = _member(archive, members[name + ".md5"], 256)
                        digest = hashlib.md5(replacements[name], usedforsecurity=False).hexdigest()
                        if before.strip().isupper():
                            digest = digest.upper()
                        replacements[name + ".md5"] = before.replace(before.strip(), digest.encode("ascii"), 1) if before.strip() else digest.encode("ascii")
            output.comment = archive.comment
            for name, entry in members.items():
                if name in replacements:
                    output.writestr(entry, replacements.pop(name))
                elif entry.is_dir():
                    output.writestr(entry, b"")
                else:
                    with archive.open(entry) as source, output.open(copy(entry), "w") as target:
                        shutil.copyfileobj(source, target)
            for name, data in replacements.items():
                output.writestr("Metadata/" + name.split("/", 1)[1], data)

    return _write_copy(path, destination, extension, overwrite, write)


def _active(plate):
    return [row for row in plate["filaments"]
            if row["weight_g"] is None and row["length_m"] is None
            or row["weight_g"] or row["length_m"]]


def _is_tpu_95a(material):
    return re.search(r"\b95\s*A\b", material, re.I) and re.search(r"\bTPU\b", material, re.I)


def _route_errors(plate, raw):
    errors = []
    filaments = _active(plate)
    routes = {row["feed_route"] for row in filaments}
    if not filaments or any(not row["material"] and not row["preset"] for row in filaments):
        errors.append(("material_unknown", "Identify every active filament before starting a LAN print."))
    if "unknown" in routes:
        errors.append(("routing_unknown", "Explicitly assign every active filament to an AMS slot or the external spool."))
    if "external" in routes and (len(filaments) != 1 or routes != {"external"}):
        errors.append(("external_multifilament", "The single external spool can feed only one filament for a LAN start."))
    if raw and (routes != {"external"} or plate.get("has_ams_commands")):
        errors.append(("raw_ams_routing", "Use sliced 3MF for AMS commands or tray mapping. Raw LAN start requires one external filament."))
    for filament in filaments:
        material = " ".join(filament[key] or "" for key in ("material", "preset"))
        # Catch a 95A preset even when a generic label claims AMS compatibility.
        if _is_tpu_95a(material):
            if filament["feed_route"] == "ams":
                errors.append(("tpu_in_ams", "Use the external spool for 95A TPU on the first-generation AMS."))
    return errors


def _flight(summary, plate):
    if type(plate) is not int or plate < 1:
        raise ValueError("Select a positive, one-based plate number.")
    selected = next((row for row in summary["plates"] if row["plate"] == plate), None)
    warnings = [row for row in summary["warnings"] if row.get("plate", plate) == plate]
    if selected is None or summary["format"] == "3mf" and not selected.get("gcode_member"):
        warnings.append({"code": "unsliced_plate", "message": "Export a sliced plate before starting a LAN print."})
    elif selected:
        if not selected.get("has_motion"):
            warnings.append({"code": "motion_missing", "message": "The selected plate has no recognized motion."})
        existing = {row["code"] for row in warnings}
        for code, message in _route_errors(selected, summary["format"] == "gcode"):
            if code not in existing:
                warnings.append({"code": code, "message": message})
                existing.add(code)
        for heater, limit in (("nozzle", 300), ("bed", 100)):
            code = f"{heater}_temperature_exceeds_limit"
            if selected.get("max_heater_c", {}).get(heater, 0) > limit and code not in existing:
                warnings.append({"code": code, "message": f"The {heater} target exceeds {limit} °C."})
    extra = {"unsliced_plate", "motion_missing", "material_unknown", "routing_unknown",
             "external_multifilament", "raw_ams_routing"}
    return [{"severity": "error" if row["code"] in _BLOCKING | extra else "warning", **row}
            for row in warnings]


def preflight(path, *, plate=1, ams_mapping=None, material="", feed_route=""):
    """Return the selected plate and any blocking or advisory P1S findings."""
    summary = inspect_file(path, ams_mapping=ams_mapping)
    issues = _flight(summary, plate)
    if summary["format"] in {"stl", "3mf"} and not summary["is_sliced"] and summary["dimensions_mm"] is not None:
        from desk import SIZES

        try:
            with Path(path).open("rb") as stream:
                mesh = preflight_mesh(stream.read(SIZES + 1), "." + summary["format"],
                                      material=material, feed_route=feed_route)
        except (ImportError, ValueError):
            issues.append({"code": "mesh_geometry_unavailable", "severity": "error",
                           "message": "The mesh could not be verified. Inspect a supported STL or 3MF before slicing."})
        else:
            summary["mesh_preflight"] = mesh
            issues.extend(mesh["issues"])
    return {"plate": plate, "can_start": not any(row["severity"] == "error" for row in issues),
            "issues": issues, "summary": summary}


def preflight_dimensions(dimensions):
    """Compare three observed millimeter extents with nominal P1S build bounds."""
    return len(dimensions) == 3 and all(0 < size <= P1S_BUILD_MM + 1e-6 for size in dimensions)


def preflight_mesh(raw, extension, *, material="", feed_route=""):
    """Check a geometry-only model before slicing for the P1S."""
    from mesh_repair import inspect_mesh

    if feed_route not in {"", "ams", "external"}:
        raise ValueError("Choose the first-generation AMS or the external spool.")
    mesh = inspect_mesh(raw, extension)
    fits = preflight_dimensions(mesh["dimensions"])
    issues = []
    if not fits:
        issues.append({"code": "p1s_build_volume", "severity": "error",
                       "message": "The mesh bounds exceed the 256 × 256 × 256 mm P1S build volume or have an empty axis."})
    if not mesh["volumes"] or mesh["non_manifold"] or mesh["degenerate"]:
        issues.append({"code": "mesh_topology", "severity": "error",
                       "message": "Repair open, non-manifold or inconsistently oriented geometry before slicing."})
    if _is_tpu_95a(material) and feed_route != "external":
        code = "tpu_in_ams" if feed_route == "ams" else "tpu_route_unknown"
        issues.append({"code": code, "severity": "error",
                       "message": "Use the external rear spool for 95A TPU on a P1S with a first-generation AMS."})
    return {"geometry": mesh, "fits_build_volume": fits, "issues": issues,
            "can_slice": not issues, "can_start": False}


def visual_preview(raw, extension):
    """Combine printable-volume checks and filament profiles with Canvas geometry."""
    from visual_3d_studio import preview

    report = preview(raw, extension)
    report.update(buildVolume=P1S_BUILD_MM, fits=preflight_dimensions(report["dimensions"]))
    report["filaments"] = []
    if extension == ".3mf":
        from io import BytesIO

        with zipfile.ZipFile(BytesIO(raw)) as archive:
            members = _members(archive)
            saved = _saved(_member(archive, members[_STUDIO], 65536)) if _STUDIO in members else {}
        slicer_report = slicer.inspect_3mf_bytes(raw, ams_mapping=_mapping(saved.get("ams_mapping")))
        for row in slicer_report["filaments"][:32]:
            label = " ".join(row[key] or "" for key in ("material", "preset"))
            color = row.get("color") or ""
            report["filaments"].append({
                "id": row["filament_id"], "label": label[:100],
                "color": color if re.fullmatch(r"#[0-9a-fA-F]{6}", color) else "",
                "isTpu95a": bool(_is_tpu_95a(label)),
                "slot": "external" if row["feed_route"] == "external" else row["ams_slot"],
            })
    return report


def describe_mesh_preflight(result):
    fit = "fit the P1S bounds" if result["fits_build_volume"] else "fail the P1S bounds"
    findings = [issue["message"] for issue in result["issues"]]
    next_step = ("Slice this geometry in Bambu Studio before printing." if result["can_slice"]
                 else "Resolve the preflight findings before slicing this geometry in Bambu Studio.")
    return "\n\n".join([f"Print Studio preflight: the model dimensions {fit}.", *findings, next_step])


class _ImplicitFTPS(ftplib.FTP_TLS):
    """P1S SD card service uses TLS before the greeting, on port 990."""

    def __init__(self, *, context, pin, timeout):
        super().__init__(context=context, timeout=timeout, encoding="utf-8")
        self.pin = pin

    def _secure(self, connection, *, session=None):
        tls = self.context.wrap_socket(connection, server_hostname=self.host, session=session)
        if self.pin and hashlib.sha256(tls.getpeercert(binary_form=True) or b"").hexdigest() != self.pin:
            tls.close()
            raise BambuPrinterError("The FTPS certificate does not match BAMBU_CERT_SHA256.")
        return tls

    def connect(self, host, port=990):
        self.host, self.port = host, port
        self.sock = socket.create_connection((host, port), self.timeout)
        self.af = self.sock.family
        self.sock = self._secure(self.sock)
        self.file = self.sock.makefile("r", encoding=self.encoding)
        self.welcome = self.getresp()
        return self.welcome

    def ntransfercmd(self, cmd, rest=None):
        # Use the control host for PASV, and reuse its TLS session on data sockets.
        connection, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        try:
            return self._secure(connection, session=self.sock.session), size
        except BaseException:
            connection.close()
            raise


def _start_request(path, summary, plate, remote, sequence):
    if path.suffix.lower() == ".gcode":
        return {"command": "gcode_file", "sequence_id": sequence, "param": remote}
    selected = next(row for row in summary["plates"] if row["plate"] == plate)
    filaments = _active(selected)
    use_ams = any(row["feed_route"] == "ams" for row in filaments)
    mapping = [-1] * max(row["filament_id"] for row in filaments) if use_ams else [-1]
    if use_ams:
        for row in filaments:
            mapping[row["filament_id"] - 1] = row["ams_slot"] - 1
    return {
        "command": "project_file", "sequence_id": sequence, "param": selected["gcode_member"],
        "url": "file:///sdcard" + quote(remote, safe="/"), "file": remote, "md5": "",
        "subtask_name": path.name.removesuffix(path.suffix).removesuffix(".gcode"),
        "project_id": "0", "profile_id": "0", "task_id": "0", "subtask_id": "0",
        "use_ams": use_ams, "ams_mapping": mapping,
        "ams_mapping2": [{"ams_id": 0, "slot_id": slot} if slot >= 0 else
                         {"ams_id": 255, "slot_id": 255} for slot in mapping],
        "bed_type": "auto", "bed_leveling": True, "flow_cali": False,
        "vibration_cali": True, "layer_inspect": False, "timelapse": False,
    }


class BambuPrintStudio:
    """Stage files, refresh the printer's job cache and request a LAN print."""

    def __init__(self, bridge=None, **settings):
        if bridge is not None and settings:
            raise ValueError("Pass a configured bridge or printer settings.")
        self.bridge = bridge if bridge is not None else BambuPrinterBridge(**settings)
        self._cached_jobs = ()

    @contextmanager
    def _ftp(self):
        address, pin = self.bridge._check_settings()
        code = self.bridge._access_code
        if "\r" in code or "\n" in code:
            raise BambuPrinterError("Invalid LAN access code for FTPS.")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        client = _ImplicitFTPS(context=context, pin=pin, timeout=self.bridge._timeout)
        try:
            client.connect(address)
            client.login("bblp", code)
            client.prot_p()
            yield client
        except ftplib.all_errors:
            raise BambuPrinterError("Printer FTPS failed. Check LAN access, printer mode and SD storage.") from None
        finally:
            client.close()

    def list_cached_jobs(self):
        """Return SD root and cache paths from the last successful sync."""
        return self._cached_jobs

    def sync_jobs(self):
        """Refresh the in-memory snapshot using protected FTPS directory listings."""
        jobs = set()
        with self._ftp() as ftp:
            for directory in ("/", "/cache"):
                try:
                    rows = ftp.nlst(directory)
                except ftplib.error_perm as error:
                    if directory == "/cache" and str(error).startswith("550") and re.search(
                        r"not found|no such|does not exist", str(error), re.I
                    ):
                        continue
                    raise
                for row in rows:
                    name = posixpath.basename(row.rstrip("/"))
                    if name.lower().endswith((".3mf", ".gcode")):
                        jobs.add(posixpath.join(directory, name))
        self._cached_jobs = tuple(sorted(jobs, key=lambda path: (path.casefold(), path)))
        return self._cached_jobs

    def upload(self, path):
        """Upload a uniquely named SD-root file and return its remote path."""
        path = _file(path, {".3mf", ".gcode"})
        sliced_name = path.name.lower().endswith(".gcode.3mf")
        basename = path.name[:-10] if sliced_name else path.stem
        basename = re.sub(r"[^a-zA-Z0-9_-]+", "_", basename).strip("_-")[:64] or "print"
        suffix = ".gcode.3mf" if path.suffix.lower() == ".3mf" else ".gcode"
        remote = f"/{basename}-{secrets.token_hex(8)}{suffix}"
        with path.open("rb") as source, self._ftp() as ftp:
            ftp.storbinary(f"STOR {remote}", source)
        return remote

    def send(self, path, *, confirm=False, plate=1, ams_mapping=None):
        """Upload and start one selected plate. Returns the matching accepted reply."""
        if confirm is not True:
            raise ValueError("Review the plate and confirm=True to request print start.")
        path = _file(path, {".3mf", ".gcode"})
        with tempfile.TemporaryDirectory() as directory:
            staged = Path(directory) / path.name
            shutil.copyfile(path, staged)
            result = preflight(staged, plate=plate, ams_mapping=ams_mapping)
            if not result["can_start"]:
                messages = [issue["message"] for issue in result["issues"] if issue["severity"] == "error"]
                raise ValueError("Print preflight blocked start. " + " ".join(messages))
            status = self.bridge.get_status()
            if str(status.get("print_state")).upper() not in {"IDLE", "FINISH", "FAILED"}:
                raise BambuPrinterError("The printer did not report an idle state.")
            remote = self.upload(staged)
            sequence = str(secrets.randbelow(2**31 - 1) + 1)
            request = _start_request(staged, result["summary"], plate, remote, sequence)
            try:
                with self.bridge._session() as session:
                    session.publish({"print": request})
                    for report in session.reports():
                        reply = report.get("print")
                        if not isinstance(reply, dict) or str(reply.get("sequence_id")) != sequence:
                            continue
                        if reply.get("command") != request["command"]:
                            continue
                        outcome = str(reply.get("result", "")).casefold()
                        if outcome == "success":
                            return {"remote_path": remote, "reply": reply}
                        if outcome:
                            raise _PrintRejected
            except _PrintRejected:
                raise BambuPrinterError(f"The printer rejected start. The uploaded file is {remote}.") from None
            except BambuPrinterError:
                raise BambuPrinterError(
                    f"No start acknowledgement for {remote}. Check printer state before retrying."
                ) from None
            raise BambuPrinterError(f"No start acknowledgement for {remote}. Check printer state before retrying.")


class _PrintRejected(Exception):
    pass


def open_in_slicer(path, *, application="auto"):
    """Open Bambu Studio/OrcaSlicer, or the Connect page for manual handoff."""
    path = _file(path, _EXTENSIONS - {".scad"})
    commands = {
        "bambu": ("BambuStudio", "Bambu Studio", "bambu-studio"),
        "orca": ("orca-slicer", "OrcaSlicer", "Orca Slicer"),
    }
    if application not in {"auto", "bambu", "orca", "connect"}:
        raise ValueError("Choose auto, bambu, orca, or connect.")
    choices = tuple(commands) if application == "auto" else (application,)
    for name in choices:
        for command in commands.get(name, ()):
            executable = shutil.which(command)
            if not executable and os.name == "nt":
                for root in (os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
                    if not root:
                        continue
                    for folder in commands[name]:
                        candidate = Path(root) / folder / f"{command}.exe"
                        if candidate.is_file():
                            executable = str(candidate)
                            break
                    if executable:
                        break
            if executable:
                subprocess.Popen([executable, str(path)])
                return {"application": name, "file": str(path), "manual_import": False}
    if application in commands:
        raise FileNotFoundError(f"The requested {application} slicer executable was not found.")
    if not webbrowser.open(_CONNECT):
        raise OSError("Could not open the Bambu Connect page.")
    return {"application": "connect", "file": str(path), "manual_import": True, "url": _CONNECT}

def _print_result(core, job, arguments):
    from desk import check, safe_name
    from orchestrator import _utility_input
    from tempfile import TemporaryDirectory
    from tools import maker_assistant
    import projects
    types = maker_assistant.PRINT_TYPES
    if job["files"]:
        name, raw = _utility_input(core, job, types, "Choose one attached .3mf or .gcode file.", arguments)
    else:
        name = arguments.get("file", "")
        check(name and name in job["prompt"], "Choose a print file from this workspace.")
        safe_name(name, types)
        raw = projects.read(core, name, job["project"])
    with TemporaryDirectory(prefix="relay-print-") as folder:
        (Path(folder) / name).write_bytes(raw)
        result = maker_assistant.handle_maker_request(name, allowed_dirs=(folder,))
    check(result["ok"], result["message"])
    return result


def _filament_utility(core, job, arguments):
    from desk import check
    from tools import maker_assistant
    from tools.filament_tracker import FilamentTracker

    tracker = FilamentTracker(core.desk.root / "filament.sqlite3")
    spool_id, color, grams = (arguments.get(key) for key in ("spool_id", "color", "grams"))
    material = (arguments.get("material") or "").strip().upper()
    slot = arguments.get("ams_slot")
    if slot is not None:
        check(type(slot) is int and 1 <= slot <= 4, "Choose an AMS slot from 1 through 4.")
        assigned = next((spool for spool in tracker.list_spools() if spool.ams_slot == slot), None)
        check(assigned is not None, f"Relay's inventory has no spool assigned to AMS slot {slot}.")
        check((not spool_id or spool_id == assigned.spool_id) and
              (not color or color.casefold() == assigned.color_name.casefold()),
              "The requested spool or color does not match the spool assigned to that AMS slot.")
        spool_id = assigned.spool_id
    if color and not spool_id:
        matches = [spool for spool in tracker.list_spools()
                   if spool.color_name.casefold() == color.casefold() and (not material or spool.material == material)]
        check(len(matches) == 1, "Choose a spool ID. The inventory needs exactly one spool of that color.")
        spool_id = matches[0].spool_id
    spool = tracker.get_spool(spool_id) if spool_id else None
    if material:
        check(spool is not None and spool.material == material,
              "Choose a spool that matches the requested filament material.")
    summary = None
    if arguments.get("file") or any(Path(name).suffix.lower() in maker_assistant.PRINT_TYPES
                                    for name in job["files"]):
        summary = _print_result(core, job, arguments)["summary"]
    if summary and not spool_id and grams is None:
        slots = summary["ams_slots"]
        weights = {slot["slot"]: slot["weight_g"] for slot in slots}
        total = summary["filament_weight_g"]
        check(weights and len(weights) == len(slots) and all(value is not None for value in weights.values())
              and (total is None or abs(sum(weights.values()) - total) < 0.1),
              "The print needs a complete AMS breakdown. Choose a spool ID and weight to check one spool.")
        result = tracker.check_print(per_slot=weights)
        required = "Sliced print needs " + ", ".join(f"{weight:g} g from AMS slot {slot}" for slot, weight in weights.items()) + "."
    elif spool and (summary or grams is not None):
        grams = summary["filament_weight_g"] if grams is None else grams
        check(grams is not None, "The sliced file has no total weight. Provide the required grams.")
        result = tracker.check_print(total_grams=grams, spool_id=spool_id)
        required = f"The selected spool has {spool.remaining_weight_g:g} g available and the print needs {grams:g} g."
    elif spool:
        return f"{spool.spool_id}: {spool.remaining_weight_g:g} g of {spool.color_name} {spool.material} remaining.", None
    else:
        check(grams is None, "Choose a spool ID or color to check the requested weight.")
        return tracker.format_inventory(), None
    status = "There is enough filament." if result.enough else "There is insufficient filament."
    return "\n".join([required, status, *result.warnings]), None


def _cad_utility(core, job, arguments):
    from desk import check
    from orchestrator import _utility_input
    from tempfile import TemporaryDirectory
    from tools.stl_cad_generator import CadRenderError, generate_part, render_scad

    with TemporaryDirectory(prefix="relay-cad-") as folder:
        try:
            if arguments.get("file") or any(Path(name).suffix.lower() == ".scad" for name in job["files"]):
                _, raw = _utility_input(core, job, {".scad"}, "Choose one attached OpenSCAD design.", arguments)
                result = render_scad(folder, raw.decode("utf-8-sig"))
            else:
                part = arguments.get("part")
                check(part, "Name a supported part and provide its dimensions in millimeters.")
                dimensions = {}
                for name, value in arguments.get("dimensions", {}).items():
                    key = name.removesuffix("_mm")
                    check(key not in dimensions or dimensions[key] == value,
                          f"Provide one value for {key}.")
                    dimensions[key] = value
                check(not {"output_dir", "part", "timeout"}.intersection(dimensions),
                      "Provide dimensions named for the part.")
                result = generate_part(folder, part, **dimensions)
        except CadRenderError as error:
            return str(error), ("Relay-part.scad", error.scad_path.read_bytes())
        if result.stl_path:
            answer = "Created the STL part."
            if arguments.get("preflight"):
                preflight = result.print_preflight(material=arguments.get("material", ""),
                                                   feed_route=arguments.get("feed_route", ""))
                answer += "\n\n" + describe_mesh_preflight(preflight)
            return answer, ("Relay-part.stl", result.stl_path.read_bytes())
        return result.guidance or "Created the OpenSCAD design.", ("Relay-part.scad", result.scad_path.read_bytes())


def _bed_utility(core, job, arguments):
    from desk import check, safe_name
    from tempfile import TemporaryDirectory
    import projects
    from tools.print_bed_packer import Part, pack_parts_on_bed, parse_stl

    names = [safe_name(name, {".stl"}) for name in job["files"] if Path(name).suffix.lower() == ".stl"]
    check(names, "Attach at least one STL part to pack the print bed.")
    parts = []
    with TemporaryDirectory(prefix="relay-bed-") as folder:
        path = Path(folder) / "part.stl"
        for name in names:
            path.write_bytes(projects.read(core, name, job["project"]))
            stats = parse_stl(path)
            parts.append(Part(name, stats.width_mm, stats.depth_mm))
    result = pack_parts_on_bed(parts, arguments.get("bed_width_mm", 256), arguments.get("bed_depth_mm", 256))
    return result.to_markdown(), None


def _nozzle_utility(core, job, arguments):
    from desk import check
    from tools.nozzle_advisor import recommend_slicer_settings

    material = arguments.get("material")
    check(material, "Specify a filament material for the nozzle recommendation.")
    return recommend_slicer_settings(material, arguments.get("nozzle_mm", 0.4)).to_markdown(), None


def inspect_slicer_attachment(core, job, arguments):
    from desk import check
    from orchestrator import _utility_input, validate_bridge_arguments
    from tempfile import TemporaryDirectory
    from tools.slicer_inspector import inspect_slicer_file

    validate_bridge_arguments("slicer_inspector", arguments)
    name, raw = _utility_input(core, job, {".3mf", ".gcode"}, "Attach one 3MF or G-code file.", arguments)
    mapping = arguments.get("ams_mapping", {})
    check(all(isinstance(key, str) and re.fullmatch(r"[1-9][0-9]{0,5}", key) for key in mapping),
          "Map one-based filament IDs to AMS slots or external.")
    with TemporaryDirectory(prefix="relay-slicer-") as folder:
        path = Path(folder) / name
        path.write_bytes(raw)
        return inspect_slicer_file(path, ams_mapping={int(key): value for key, value in mapping.items()})


def _slicer_utility(core, job, arguments):
    result = inspect_slicer_attachment(core, job, arguments)
    seconds = result["estimated_time_seconds"]
    grams = result["filament_weight_g"]
    lines = [f"Slicer inspection · {result['file_name']}",
             f"Estimated print time: {seconds / 60:g} minutes." if seconds is not None else "Print time unavailable.",
             f"Estimated filament: {grams:g} g." if grams is not None else "Filament weight unavailable."]
    for label, field in (("Nozzle diameter", "nozzle_diameter_mm"), ("Layer height", "layer_height_mm")):
        if (value := result[field]) is not None:
            lines.append(f"{label}: {value:g} mm.")
    for heater in ("nozzle", "bed"):
        value = result[f"{heater}_temperature_c"]
        if value is not None:
            values = value if isinstance(value, (list, tuple)) else (value,)
            known = ", ".join(f"{item:g} °C" for item in values if item is not None)
            if known:
                lines.append(f"{heater.title()} temperature: {known}.")
    lines.extend(warning.get("message", warning["code"]) for warning in result["warnings"])
    return "\n\n".join(lines), ("Relay-slicer-report.json", json.dumps(result, indent=2).encode("utf-8"))
