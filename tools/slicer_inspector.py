"""Inspect Bambu Studio .3mf and .gcode files without loading them on a printer.

Run: python slicer_inspector.py job.3mf --map 1=3 --map 2=external

inspect_slicer_file(path, ams_mapping={1: 3, 2: "external"}) returns the
same JSON-ready report as the CLI. Filament IDs and physical AMS slots
are one-based. The mapping is the intended assignment at print time and
applies to all plates. Unmapped filaments have a null AMS slot and an
unknown feed route. Missing estimates are null. Project totals require
known estimates for every sliced plate. Preflight warnings are advisory.

The input is read-only. Invalid files or mappings raise ValueError.
File-access failures raise OSError. CLI input errors exit with status 2.
"""

import argparse
from collections import defaultdict
import json
from math import isfinite
from pathlib import Path
import re
import xml.etree.ElementTree as ET
import zipfile


_CONFIG_LIMIT = 8 * 1024 * 1024
_GCODE_LINE_LIMIT = 1024 * 1024
_ARCHIVE_GCODE_LIMIT = 1024 * 1024 * 1024
_COMMENT = re.compile(r"^\s*;\s*([^:=;]+?)\s*[:=]\s*(.*)")
_HEATER = re.compile(r"^\s*M(104|109|140|190)(?!\d)", re.I)
_SETPOINT = re.compile(r"[SR]\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))", re.I)
_TOOL = re.compile(r"^\s*(?:T(\d{1,3})(?=\s|$)|M620\s+S(\d{1,3})A(?=\s|$))", re.I)
_INLINE_TOTAL_TIME = re.compile(r";\s*total estimated time\s*[:=]\s*", re.I)
_DURATION_PART = re.compile(r"(\d{1,9})\s*([dhms])", re.I)
_BED_SETTINGS = {
    "cool plate": "cool_plate_temp",
    "bambu cool plate supertack": "supertack_plate_temp",
    "engineering plate": "eng_plate_temp",
    "high temp plate": "hot_plate_temp",
    "smooth pei plate": "hot_plate_temp",
    "textured pei plate": "textured_plate_temp",
}
# P1S specification and Bambu's filament compatibility guidance:
# https://bambulab.com/en/p1/tech-specs
# https://us.store.bambulab.com/products/tpu-for-ams
# https://us.store.bambulab.com/products/tpu-95a-hf


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if isfinite(value) and value >= 0 else None


def _vector(value):
    if isinstance(value, list):
        return value
    return re.split(r"[,;]", value) if isinstance(value, str) else [value]


def _numbers(value, divisor=1):
    return [None if (number := _number(item)) is None else number / divisor
            for item in _vector(value)]


def _first(sources, keys, convert):
    for source in sources:
        for key in keys:
            if key in source:
                result = convert(source[key])
                if result is not None:
                    return result
    return None


def _number_list(value):
    numbers = _numbers(value)
    return numbers if any(number is not None for number in numbers) else None


def _duration(value):
    number = _number(value)
    if number is not None:
        return round(number)
    if not isinstance(value, str):
        return None
    value = value.strip()
    if re.fullmatch(r"\d{1,9}(?::[0-5]\d){1,2}", value):
        seconds = 0
        for part in value.split(":"):
            seconds = 60 * seconds + int(part)
        return seconds
    if re.fullmatch(r"(?:\d{1,9}\s*[dhms]\s*)+", value, re.I):
        units = {"d": 86400, "h": 3600, "m": 60, "s": 1}
        return sum(int(count) * units[unit.lower()] for count, unit in _DURATION_PART.findall(value))
    return None


def _boolean(value):
    return {"1": True, "true": True, "0": False, "false": False}.get(str(value).lower().strip())


def _positive_id(value):
    value = str(value)
    return int(value) if re.fullmatch(r"[1-9]\d{0,8}", value) else None


def _at(values, filament_id):
    return values[filament_id - 1] if filament_id <= len(values) else None


def _total(values):
    values = list(values)
    if not values or any(value is None for value in values):
        return None
    answer = sum(values)
    return answer if isinstance(answer, int) or isfinite(answer) else None


def _text(value):
    return value.strip().strip('"').strip() or None if isinstance(value, str) else None


def _read_gcode(stream):
    settings, tools = {}, set()
    first_temps, max_temps = {}, {}
    tower_seen = False
    while line := stream.readline(_GCODE_LINE_LIMIT + 1):
        if len(line) > _GCODE_LINE_LIMIT:
            raise ValueError("A G-code line exceeds the inspection size limit.")
        line = line.decode("utf-8-sig", errors="replace").strip()
        if not line:
            continue
        if line.startswith(";"):
            if match := _COMMENT.fullmatch(line):
                key, value = match.groups()
                key = key.strip().lower()
                if total := _INLINE_TOTAL_TIME.search(value):
                    settings.setdefault("total estimated time", value[total.end():].strip())
                    value = value[:total.start()]
                settings.setdefault(key, value.strip())
                if key in {"feature", "type"} and value.strip().lower() in {
                    "prime tower", "wipe tower"
                }:
                    tower_seen = True
            continue

        command = line.partition(";")[0]
        if match := _HEATER.match(command):
            target = _SETPOINT.search(command, match.end())
            if target and (temperature := _number(target[1])):
                heater = "nozzle" if match[1] in {"104", "109"} else "bed"
                first_temps.setdefault(heater, temperature)
                max_temps[heater] = max(temperature, max_temps.get(heater, 0))
        elif match := _TOOL.match(command):
            tool = int(match[1] or match[2])
            if tool < 254:  # 254 and 255 are reserved selections, including unload.
                tools.add(tool + 1)
    return settings, sorted(tools), first_temps, max_temps, tower_seen


def _read_config(archive, members, name, *, xml=False):
    member = members.get(f"metadata/{name}.config")
    if member is None:
        return None if xml else {}
    try:
        with archive.open(member) as stream:
            data = stream.read(_CONFIG_LIMIT + 1)
        if len(data) > _CONFIG_LIMIT:
            raise ValueError("Metadata exceeds the inspection size limit.")
        data = data.decode("utf-8-sig")
        if xml:
            if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", data, re.I):
                raise ValueError("XML DTD and entity declarations are unsupported.")
            return ET.fromstring(data)
        settings = json.loads(data)
        if not isinstance(settings, dict):
            raise ValueError("Expected a JSON settings object.")
        return settings
    except (ValueError, ET.ParseError, RecursionError) as error:
        raise ValueError(f"Invalid {name}.config. {error}") from error


def _tag(element):
    return element.tag.rsplit("}", 1)[-1]


def _xml_plates(root):
    plates = {}
    if root is not None:
        for plate in root.iter():
            if _tag(plate) != "plate":
                continue
            settings = dict(plate.attrib)
            settings.update((child.get("key").lower(), child.get("value", child.text))
                            for child in plate if _tag(child) == "metadata" and child.get("key"))
            index = _positive_id(settings.get("index") or settings.get("plater_id"))
            if index is None:
                index = max(plates, default=0) + 1
            filaments = {}
            for child in plate:
                if _tag(child) == "filament" and (filament_id := _positive_id(child.get("id"))):
                    if filament_id in filaments:
                        raise ValueError(f"Duplicate filament ID {filament_id} on plate {index}.")
                    filaments[filament_id] = child.attrib
            if index in plates:
                raise ValueError(f"Duplicate metadata for plate {index}.")
            plates[index] = settings, filaments
    return plates


def _read_3mf(path, mapping):
    with zipfile.ZipFile(path) as archive:
        members = {}
        for member in archive.infolist():
            name = member.filename.replace("\\", "/").lower()
            if not member.is_dir():
                if name in members and name.startswith("metadata/"):
                    raise ValueError(f"Duplicate 3MF metadata member {name}.")
                members[name] = member
        project = _read_config(archive, members, "project_settings")
        sliced = _xml_plates(_read_config(archive, members, "slice_info", xml=True))
        model = _xml_plates(_read_config(archive, members, "model_settings", xml=True))
        embedded = {}
        for index, (settings, _) in model.items():
            name = settings.get("gcode_file")
            if name and (member := members.get(name.replace("\\", "/").lower())):
                if member.filename.lower().endswith(".gcode"):
                    embedded[index] = member
        for name, member in members.items():
            if match := re.fullmatch(r"metadata/plate_([1-9]\d{0,8})\.gcode", name):
                embedded.setdefault(int(match[1]), member)
        if sum(member.file_size for member in embedded.values()) > _ARCHIVE_GCODE_LIMIT:
            raise ValueError("Embedded G-code exceeds the inspection size limit.")
        if not (project or model or sliced or embedded or any(
            name.startswith("3d/") and name.endswith(".model") for name in members
        )):
            raise ValueError("The archive contains no recognizable Bambu 3MF data.")
        plates = []
        for index in sorted(sliced.keys() | embedded.keys()):
            settings, filaments = sliced.get(index, ({}, {}))
            gcode = {}, [], {}, {}, False
            if index in embedded:
                with archive.open(embedded[index]) as stream:
                    gcode = _read_gcode(stream)
            elif not filaments and not any(key in settings for key in ("prediction", "weight")):
                continue
            plates.append(_summarize_plate(index, settings, filaments, model.get(index, ({}, {}))[0],
                                           project, gcode, mapping))
    return project, plates


def _usage(settings, keys):
    for key, divisor in keys:
        if key in settings:
            values = _numbers(settings[key], divisor)
            if any(value is not None for value in values):
                return values
    return []


def _align_usage(values, ids, profile_count, compact):
    if not values:
        return {}
    if compact:
        if len(values) == len(ids):
            return dict(zip(ids, values))
        # A complete profile-order vector can include zeroes for unused filaments.
        if len(values) != profile_count:
            return {}
    return dict(enumerate(values, 1))


def _filament_rows(sources, filaments, tools, mapping, gcode, total_weight):
    materials = _first(sources, ("filament_type",), _vector) or []
    colors = _first(sources, ("filament_colour", "filament_color"), _vector) or []
    presets = _first(sources, ("filament_settings_id",), _vector) or []
    weights = _usage(gcode, (("filament used [g]", 1), ("total filament weight [g]", 1)))
    lengths = _usage(gcode, (("filament used [m]", 1), ("filament used [mm]", 1000),
                             ("total filament length [mm]", 1000)))
    profile_count = max(len(materials), len(colors), len(presets))
    ids = sorted(filaments) or tools
    if not ids:
        count = max(profile_count, len(weights), len(lengths))
        ids = list(range(1, count + 1))
    weights_by_id = _align_usage(weights, ids, profile_count, "filament used [g]" not in gcode)
    lengths_by_id = _align_usage(lengths, ids, profile_count, not (
        "filament used [m]" in gcode or "filament used [mm]" in gcode
    ))
    rows = []
    for filament_id in ids:
        entry = filaments.get(filament_id, {})
        weight, length = _number(entry.get("used_g")), _number(entry.get("used_m"))
        if weight is None:
            weight = weights_by_id.get(filament_id)
            if weight is None and len(ids) == 1:
                weight = total_weight
        if length is None:
            length = lengths_by_id.get(filament_id)
        if not (filaments or tools or weight or length or len(ids) == 1):
            continue
        material = _text(entry.get("type")) or _text(_at(materials, filament_id))
        color = _text(entry.get("color")) or _text(_at(colors, filament_id))
        if color and re.fullmatch(r"#?[0-9a-f]{6}(?:[0-9a-f]{2})?", color, re.I):
            color = "#" + color.lstrip("#")[:6].upper()
        assignment = mapping.get(filament_id)
        route = "external" if assignment == "external" else "ams" if assignment else "unknown"
        rows.append({
            "filament_id": filament_id, "ams_slot": assignment if route == "ams" else None,
            "feed_route": route, "material": material, "color": color,
            "preset": _text(_at(presets, filament_id)), "weight_g": weight, "length_m": length,
        })
    totals = []
    for values, key in ((weights, "weight_g"), (lengths, "length_m")):
        total = _total(row[key] for row in rows)
        if not (filaments or tools) and values and _total(values) is None:
            # Missing positions in the original vector remain unknown even when
            # the corresponding profile row lacks evidence of filament use.
            total = None
        if total is None:
            total = _total(values)
        totals.append(total)
    used_count = max(sum(bool(value) for value in values) for values in (weights, lengths))
    return rows, totals[0], totals[1], used_count


def _settings(sources, first_temps=None):
    first_temps = first_temps or {}
    bed_type = _first(sources, ("curr_bed_type",), _text)
    bed_key = _BED_SETTINGS.get((bed_type or "").lower())
    bed_keys = (bed_key, bed_key + "_initial_layer") if bed_key else ()
    result = {
        "printer_model": _first(sources, ("printer_model", "printer_model_id", "printer_settings_id"), _text),
        "layer_height_mm": _first(sources, ("layer_height",), _number),
    }
    for field, keys, heater in (
        ("nozzle_diameter_mm", ("nozzle_diameter", "nozzle_diameters"), None),
        ("nozzle_temperature_c", ("nozzle_temperature", "temperature", "nozzle_temperature_initial_layer",
                                  "first_layer_temperature"), "nozzle"),
        ("bed_temperature_c", ("bed_temperature", *bed_keys, "bed_temperature_initial_layer",
                               "first_layer_bed_temperature"), "bed"),
    ):
        numbers = _first(sources, keys, _number_list)
        result[field] = first_temps.get(heater) if numbers is None else numbers[0] if len(numbers) == 1 else numbers
    return result


def _warning(warnings, code, message, **details):
    warnings.append({"code": code, "message": message, **details})


def _preflight(plate, sources, max_temps, used_count):
    warnings = []
    nozzle = plate["nozzle_diameter_mm"]
    if any(abs(value - 0.4) > 0.001 for value in _vector(nozzle) if value is not None):
        _warning(warnings, "nozzle_mismatch", "This plate was sliced for a nozzle other than 0.4 mm.")
    elif nozzle is None:
        _warning(warnings, "nozzle_unknown", "Verify that this plate was sliced for a 0.4 mm nozzle.")

    printer = plate["printer_model"]
    if printer and not re.search(r"\bP1S\b|^C12$", printer, re.I):
        _warning(warnings, "printer_mismatch", f"The file specifies {printer}. Verify the P1S printer profile.")

    bed_type = _first(sources, ("curr_bed_type",), _text)
    bed_key = _BED_SETTINGS.get((bed_type or "").lower())
    bed_initial = ("bed_temperature_initial_layer", "first_layer_bed_temperature")
    if bed_key:
        bed_initial += (bed_key + "_initial_layer",)
    for heater, ceiling, initial_keys in (
        ("nozzle", 300, ("nozzle_temperature_initial_layer", "first_layer_temperature")),
        ("bed", 100, bed_initial),
    ):
        values = _vector(plate[f"{heater}_temperature_c"]) + [max_temps.get(heater)]
        for key in initial_keys:
            values.extend(_first(sources, (key,), _number_list) or [])
        if any(value is not None and value > ceiling for value in values):
            _warning(warnings, f"{heater}_temperature_exceeds_limit",
                     f"The requested {heater} temperature exceeds the P1S limit of {ceiling} C.")

    active = [row for row in plate["filaments"]
              if (row["weight_g"] is None and row["length_m"] is None)
              or row["weight_g"] or row["length_m"]]
    for row in active:
        material = " ".join(row[key] or "" for key in ("material", "preset"))
        if not re.search(r"\bTPU\b", material, re.I) or re.search(r"\bTPU\s+for\s+AMS\b", material, re.I):
            continue
        filament_id = row["filament_id"]
        if row["feed_route"] == "ams":
            _warning(warnings, "tpu_in_ams",
                     f"Filament {filament_id} is TPU mapped to AMS slot {row['ams_slot']}. "
                     "Use the external spool for soft TPU unless its preset confirms first-generation AMS compatibility.",
                     filament_id=filament_id, ams_slot=row["ams_slot"])
        elif row["feed_route"] == "unknown":
            _warning(warnings, "tpu_route_unknown",
                     f"Verify the feed route for TPU filament {filament_id}. Use the external spool for soft TPU.",
                     filament_id=filament_id)

    if max(len(active), used_count) > 1 and plate["prime_tower_enabled"] is not True:
        if plate["prime_tower_enabled"] is False:
            _warning(warnings, "prime_tower_disabled",
                     "Multiple filaments are used and the prime tower is disabled. Check priming and color transitions.")
        else:
            _warning(warnings, "prime_tower_unknown",
                     "Multiple filaments are used. Verify the prime tower and priming settings.")
    return warnings


def _summarize_plate(index, sliced, filaments, model, project, gcode_data, mapping):
    gcode, tools, first_temps, max_temps, tower_seen = gcode_data
    sources = [sliced, gcode, model, project]
    weight = _first([sliced, gcode], ("weight", "total filament used [g]"), _number)
    length = _number(gcode.get("total filament used [m]"))
    if length is None and (millimeters := _number(gcode.get("total filament used [mm]"))) is not None:
        length = millimeters / 1000
    rows, estimated_weight, estimated_length, used_count = _filament_rows(
        sources, filaments, tools, mapping, gcode, weight
    )
    if len(rows) == 1 and rows[0]["length_m"] is None:
        rows[0]["length_m"] = length
    seconds = _duration(gcode.get("total estimated time"))
    if seconds is None:
        seconds = _first(sources[:2], ("prediction", "estimated printing time (normal mode)",
                                       "estimated printing time", "time", "model printing time"), _duration)
    tower = True if tower_seen else _first(sources, ("enable_prime_tower", "wipe_tower"), _boolean)
    plate = {
        "plate": index, **_settings(sources, first_temps), "prime_tower_enabled": tower,
        "estimated_time_seconds": seconds,
        "filament_weight_g": estimated_weight if weight is None else weight,
        "filament_length_m": estimated_length if length is None else length,
        "filaments": rows,
    }
    plate["warnings"] = _preflight(plate, sources, max_temps, used_count)
    return plate


def inspect_slicer_file(path, *, ams_mapping=None):
    """Inspect a local file or return its saved Bambu export settings."""
    path = Path(path)
    return _inspect(path, path.name, path.suffix.lower(), ams_mapping)


def inspect_3mf_bytes(raw, *, ams_mapping=None):
    """Read slicer profiles directly from verified workspace bytes."""
    from io import BytesIO

    return _inspect(BytesIO(raw), "preview.3mf", ".3mf", ams_mapping, preview=True)


def _inspect(source, name, extension, ams_mapping, *, preview=False):
    mapping = dict(ams_mapping) if ams_mapping is not None else {}
    if any(type(key) is not int or key < 1 or
           not (slot == "external" or type(slot) is int and 1 <= slot <= 4)
           for key, slot in mapping.items()):
        raise ValueError("Map one-based filament IDs to AMS slots 1–4 or 'external'.")
    if extension == ".3mf":
        try:
            project, plates = _read_3mf(source, mapping)
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as error:
            raise ValueError("Cannot read the 3MF archive.") from error
    elif extension == ".gcode":
        project = {}
        with source.open("rb") as stream:
            plates = [_summarize_plate(1, {}, {}, {}, project, _read_gcode(stream), mapping)]
    else:
        raise ValueError("Choose a .3mf or .gcode file.")

    settings = _settings([project])
    for field in settings:
        if plates:
            first = plates[0][field]
            settings[field] = first if all(plate[field] == first for plate in plates) else None
    groups = defaultdict(list)
    for plate in plates:
        for row in plate["filaments"]:
            key = tuple(row[field] for field in ("filament_id", "ams_slot", "feed_route", "material", "color", "preset"))
            groups[key].append(row)
    filaments = []
    for rows in groups.values():
        filaments.append({
            **rows[0], **{field: _total(row[field] for row in rows) for field in ("weight_g", "length_m")},
        })
    if preview and not filaments:
        materials = _vector(project.get("filament_type")) or []
        colors = _vector(project.get("filament_colour") or project.get("filament_color")) or []
        profiles = _vector(project.get("filament_settings_id")) or []
        count = min(32, max(len(materials), len(colors), len(profiles)))
        filaments = _filament_rows([project], {i: {} for i in range(1, count + 1)}, [], mapping, {}, None)[0]
    warnings = [{"plate": plate["plate"], **warning} for plate in plates for warning in plate["warnings"]]
    if not plates:
        _warning(warnings, "unsliced_project", "Slice the 3MF project to inspect print estimates and plate preflight.")
    return {
        "file_name": name, "format": extension[1:], "is_sliced": bool(plates), **settings,
        **{field: _total(plate[field] for plate in plates)
           for field in ("estimated_time_seconds", "filament_weight_g", "filament_length_m")},
        "filaments": filaments, "ams_slots": [row for row in filaments if row["feed_route"] == "ams"],
        "plates": plates, "warnings": warnings,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Inspect Bambu Studio print files for a P1S with a 0.4 mm nozzle.")
    parser.add_argument("file", help="Path to a .3mf or .gcode file")
    parser.add_argument("--map", action="append", default=[], metavar="FILAMENT=SLOT",
                        help="Map a filament ID to AMS slot 1–4 or external. Repeat for each assignment.")
    args = parser.parse_args(argv)
    mapping = {}
    for value in args.map:
        match = re.fullmatch(r"([1-9]\d{0,8})=([1-4]|external)", value)
        if not match:
            parser.error("Use --map FILAMENT=SLOT with slot 1–4 or external.")
        filament_id = int(match[1])
        if filament_id in mapping:
            parser.error(f"Duplicate mapping for filament {filament_id}.")
        mapping[filament_id] = match[2] if match[2] == "external" else int(match[2])
    try:
        report = inspect_slicer_file(args.file, ams_mapping=mapping)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
