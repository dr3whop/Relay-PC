"""Read Bambu Studio/OrcaSlicer print estimates with the Python standard library.

parse_print_summary returns JSON-ready data. handle_maker_request also returns
formatted text. Relative paths are searched in allowed_dirs, which defaults
to the working directory. Unknown values are None. Project totals cover all
sliced plates. AMS slots are one-based slicer assignments. Rates use the
caller's currency per kilogram.
"""

from collections import defaultdict
import json
from math import isfinite
from pathlib import Path, PurePosixPath
import re
import xml.etree.ElementTree as ET
import zipfile


_METADATA_LIMIT = 8 * 1024 * 1024
_GCODE_WINDOW = 1024 * 1024
_ZIP_FOOTER_LIMIT = 32 * 1024 * 1024
PRINT_TYPES = frozenset({".3mf", ".gcode"})
_DURATION_PART = re.compile(r"(\d{1,12})\s*([dhms])", re.I)
_COMMENT = re.compile(r"\s*;\s*([^:=;]+?)\s*[:=]\s*(.*)")
_HEATER = re.compile(r"^\s*M(104|109|140|190)\b[^;\r\n]*?\b[SR]\s*(\d+(?:\.\d+)?)", re.I | re.M)
_QUERY = re.compile(
    r"^(?:please\s+)?(?:summarize|analyze|inspect|estimate(?:\s+the\s+cost\s+of)?"
    r"|show\s+(?:me\s+)?(?:the\s+)?(?:print\s+)?summary\s+for)\s+"
    r"(?P<path>.+?\.(?:3mf|gcode)[\"']?)[?.]?$",
    re.I,
)


def _resolve_print_path(path, allowed_dirs):
    candidate = Path(path)
    if candidate.suffix.lower() not in PRINT_TYPES:
        raise ValueError("Choose a .3mf or .gcode file.")
    if any(":" in part for part in candidate.parts[1 if candidate.anchor else 0:]):
        raise ValueError("Choose a regular print file.")
    if candidate.anchor and not candidate.is_absolute():
        raise ValueError("Use an absolute path or a path relative to an allowed directory.")
    if allowed_dirs is None:
        allowed_dirs = (Path.cwd(),)
    elif isinstance(allowed_dirs, (str, Path)):
        allowed_dirs = (allowed_dirs,)
    roots = [Path(directory).resolve() for directory in allowed_dirs]
    candidates = (candidate,) if candidate.is_absolute() else (root / candidate for root in roots)
    permitted = False
    for entry in candidates:
        resolved = entry.resolve()
        if any(resolved.is_relative_to(root) for root in roots):
            permitted = True
            if resolved.is_file():
                return resolved
    if permitted:
        raise FileNotFoundError(f"Print file not found: {candidate.name}")
    raise ValueError("The print file is outside the allowed directories.")


def _number(value):
    try:
        value = float(value) if not isinstance(value, bool) else -1
    except (TypeError, ValueError, OverflowError):
        return None
    return value if isfinite(value) and value >= 0 else None


def _vector(value):
    if isinstance(value, list):
        return value
    return re.split(r"[,;]", value) if isinstance(value, str) else [value]


def _numbers(value):
    return [_number(item) for item in _vector(value)]


def _number_setting(value):
    numbers = _numbers(value)
    return numbers[0] if len(numbers) == 1 else (numbers if any(n is not None for n in numbers) else None)


def _string(value):
    return (value.strip().strip('"').strip() or None) if isinstance(value, str) else None


def _color(value):
    color = _string(value)
    if color and re.fullmatch(r"#?[0-9a-f]{6}(?:[0-9a-f]{2})?", color, re.I):
        return "#" + color.lstrip("#")[:6].upper()
    return None


def _percentage(value):
    number = _number(str(value).strip().removesuffix("%"))
    return number if number is not None and number <= 100 else None


def _boolean(value):
    return {"1": True, "true": True, "yes": True, "on": True,
            "0": False, "false": False, "no": False, "off": False}.get(str(value).strip().lower())


def _duration(value):
    number = _number(value)
    if number is not None:
        return round(number)
    if not isinstance(value, str):
        return None
    value = value.strip()
    if re.fullmatch(r"\d{1,12}(?::\d{2}){1,2}", value):
        seconds = 0
        for part in value.split(":"):
            seconds = seconds * 60 + int(part)
        return seconds
    if re.fullmatch(r"(?:\d{1,12}\s*[dhms]\s*)+", value, re.I):
        units = {"d": 86400, "h": 3600, "m": 60, "s": 1}
        return sum(int(count) * units[unit.lower()] for count, unit in _DURATION_PART.findall(value))
    return None


def _time_label(seconds):
    if seconds is None:
        return None
    parts = []
    for unit, factor in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        count, seconds = divmod(seconds, factor)
        if count:
            parts.append(f"{count}{unit}")
    return " ".join(parts) or "0s"


def _first(sources, keys, convert):
    for source in sources:
        for key in keys:
            if key in source:
                result = convert(source[key])
                if result is not None:
                    return result
    return None


def _gcode_metadata(stream, size, *, read_footer=True):
    """Inspect bounded windows without executing commands."""
    head = stream.read(_GCODE_WINDOW)
    if size > _GCODE_WINDOW:
        head = head.rpartition(b"\n")[0]
    chunks = [head]
    if size > _GCODE_WINDOW and read_footer:
        if size <= 2 * _GCODE_WINDOW:
            stream.seek(0)
            chunks = [stream.read(2 * _GCODE_WINDOW)]
        else:
            stream.seek(size - _GCODE_WINDOW)
            chunks.append(stream.read(_GCODE_WINDOW).partition(b"\n")[2])
    settings = {}
    for chunk in chunks:
        for line in chunk.decode("utf-8-sig", errors="replace").splitlines():
            match = _COMMENT.fullmatch(line)
            if match:
                key, value = match.groups()
                time = re.search(r";\s*total estimated time\s*[:=]\s*(.*)", value, re.I)
                if time:
                    settings.setdefault("total estimated time", time[1].strip())
                    value = value[:time.start()]
                settings.setdefault(key.strip().lower(), value.strip())
    for command, temperature in _HEATER.findall(head.decode("utf-8-sig", errors="replace")):
        if float(temperature) > 0:
            key = "startup_nozzle_temperature" if command in {"104", "109"} else "startup_bed_temperature"
            settings.setdefault(key, temperature)
    return settings


def _tag(element):
    return element.tag.rsplit("}", 1)[-1]


def _xml_settings(element):
    settings = dict(element.attrib)
    for child in element:
        if _tag(child) == "metadata" and "key" in child.attrib:
            settings[child.get("key")] = child.get("value", child.text)
    return settings


def _plate_index(value):
    value = str(value)
    return int(value) if re.fullmatch(r"[0-9]{1,9}", value) else None


def _embedded_index(name):
    match = re.fullmatch(r"plate_(\d{1,9})\.gcode", PurePosixPath(name).name, re.I)
    return int(match[1]) if match else None


def _read_config(archive, members, name, *, xml):
    member = members.get(f"metadata/{name}.config")
    if member is None:
        return None if xml else {}
    try:
        with archive.open(member) as stream:
            data = stream.read(_METADATA_LIMIT + 1)
        if len(data) > _METADATA_LIMIT:
            raise ValueError("Metadata size limit exceeded.")
        content = data.decode("utf-8-sig")
        if xml:
            if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", content, re.I):
                raise ValueError("DTD and entity declarations are unsupported.")
            return ET.fromstring(content)
        settings = json.loads(content)
        if not isinstance(settings, dict):
            raise ValueError("Expected a JSON settings object.")
        return settings
    except (UnicodeError, ET.ParseError, ValueError) as error:
        raise ValueError(f"Invalid {name}.config: {error}") from error


def _read_3mf(path):
    with zipfile.ZipFile(path) as archive:
        members = {item.filename.lower(): item.filename for item in archive.infolist() if not item.is_dir()}
        project = _read_config(archive, members, "project_settings", xml=False)
        model = _read_config(archive, members, "model_settings", xml=True)
        sliced = _read_config(archive, members, "slice_info", xml=True)
        model_plates = {}
        gcode_plates = {}
        if model is not None:
            for element in model.iter():
                if _tag(element) != "plate":
                    continue
                settings = _xml_settings(element)
                index = _plate_index(settings.get("plater_id", settings.get("index")))
                if index is not None:
                    model_plates[index] = settings
                    name = settings.get("gcode_file")
                    if name:
                        gcode_plates[name.replace("\\", "/").lower()] = index

        plate_data = {}
        if sliced is not None:
            for element in sliced.iter():
                if _tag(element) == "plate":
                    settings = _xml_settings(element)
                    index = _plate_index(settings.get("index", settings.get("plater_id")))
                    if index is None:
                        index = max(plate_data, default=0) + 1
                    filaments = [child.attrib for child in element if _tag(child) == "filament"]
                    if filaments or any(key in settings for key in ("prediction", "weight")):
                        plate_data[index] = settings, filaments

        embedded = {}
        unnumbered = []
        for name, member in members.items():
            posix_path = PurePosixPath(name.replace("\\", "/"))
            if posix_path.suffix != ".gcode" or posix_path.is_absolute() or ".." in posix_path.parts:
                continue
            index = gcode_plates.get(posix_path.as_posix(), _embedded_index(posix_path))
            if index is None:
                unnumbered.append(member)
            else:
                embedded[index] = member
        remaining = sorted(plate_data.keys() - embedded.keys())
        for member in sorted(unnumbered):
            index = remaining.pop(0) if remaining else max(plate_data.keys() | embedded.keys(), default=0) + 1
            embedded[index] = member

        plates = []
        for index in sorted(plate_data.keys() | embedded.keys()):
            settings, filaments = plate_data.get(index, ({}, []))
            gcode = {}
            if index in embedded:
                info = archive.getinfo(embedded[index])
                with archive.open(info) as stream:
                    gcode = _gcode_metadata(stream, info.file_size, read_footer=info.file_size <= _ZIP_FOOTER_LIMIT)
            plates.append(_summarize_plate(index, settings, gcode, model_plates.get(index, {}), project, filaments))

        if not plates and model is None and not project and not any(
            name.startswith("3d/") and name.endswith(".model") for name in members
        ):
            raise ValueError("The archive contains no recognizable 3MF print project.")
        return plates, _print_settings([project])


def _print_settings(sources):
    bed_type = _first(sources, ("curr_bed_type",), _string)
    bed_key = {
        "cool plate": "cool_plate_temp",
        "engineering plate": "eng_plate_temp",
        "high temp plate": "hot_plate_temp",
        "smooth pei plate": "hot_plate_temp",
        "textured pei plate": "textured_plate_temp",
        "bambu cool plate supertack": "supertack_plate_temp",
    }.get((bed_type or "").lower())
    bed_keys = (bed_key, bed_key + "_initial_layer") if bed_key else ()
    return {
        "printer_model": _first(sources, ("printer_model", "printer_model_id", "printer_settings_id"), _string),
        "nozzle_diameter_mm": _first(sources, ("nozzle_diameter", "nozzle_diameters"), _number_setting),
        "layer_height_mm": _first(sources, ("layer_height",), _number),
        "infill_percent": _first(sources, ("sparse_infill_density", "fill_density", "infill_density"), _percentage),
        "support_enabled": _first(sources, ("support_used", "enable_support", "support_material"), _boolean),
        "bed_temperature_c": _first(
            sources, ("bed_temperature", *bed_keys, "first_layer_bed_temperature"), _number_setting
        ),
        "nozzle_temperature_c": _first(
            sources, ("nozzle_temperature", "temperature", "nozzle_temperature_initial_layer",
                      "first_layer_temperature"), _number_setting
        ),
    }


def _slot(slot, material, color, weight, length):
    return {"slot": slot, "material": _string(material), "color": _color(color),
            "weight_g": weight, "length_m": length}


def _slot_settings(sources, keys):
    for settings in sources:
        for key in keys:
            if key in settings:
                return _vector(settings[key])
    return []


def _bambu_usage(gcode):
    weights = _numbers(gcode.get("total filament weight [g]"))
    lengths = _numbers(gcode.get("total filament length [mm]"))
    return weights, [None if value is None else value / 1000 for value in lengths]


def _filament_slots(sources, filaments, grams, metres, bambu_usage, total_g, total_m):
    materials = _slot_settings(sources, ("filament_type",))
    colors = _slot_settings(sources, ("filament_colour", "filament_color"))
    profile_count = max(len(materials), len(colors))
    active_slots = sorted({slot for entry in filaments if (slot := _plate_index(entry.get("id")))})
    if not filaments:
        active_slots = list(range(1, profile_count + 1))

    # Bambu writes one figure per used filament and omits unused slot IDs.
    # Recover the alignment only when the profile or XML identifies every row.
    usage_by_slot = {}
    for index, values in enumerate(bambu_usage):
        if len(values) == len(active_slots):
            usage_by_slot[index] = dict(zip(active_slots, values))
    count = max(profile_count, len(grams), len(metres))
    if count == 1:
        if grams == [None]:
            grams = [total_g]
        if metres == [None]:
            metres = [total_m]

    def at(values, slot):
        return values[slot - 1] if slot <= len(values) else None

    def usage(slot, index, explicit):
        value = at(explicit, slot)
        return usage_by_slot.get(index, {}).get(slot) if value is None else value

    if filaments:
        slots = []
        for entry in filaments:
            slot = _plate_index(entry.get("id"))
            if not slot:
                continue
            weight = _number(entry.get("used_g"))
            length = _number(entry.get("used_m"))
            slots.append(_slot(slot, entry.get("type") or at(materials, slot),
                               entry.get("color") or at(colors, slot),
                               usage(slot, 0, grams) if weight is None else weight,
                               usage(slot, 1, metres) if length is None else length))
        if len(slots) == 1:
            for field, total in (("weight_g", total_g), ("length_m", total_m)):
                if slots[0][field] is None:
                    slots[0][field] = total
        return sorted(slots, key=lambda item: item["slot"])

    slots = []
    has_usage = any(value is not None for value in grams + metres)
    for slot in range(1, count + 1):
        weight, length = usage(slot, 0, grams), usage(slot, 1, metres)
        if weight or length or (count == 1 and (has_usage or materials or colors)):
            slots.append(_slot(slot, at(materials, slot), at(colors, slot), weight, length))
    return slots


def _complete_total(items, key):
    values = [item[key] for item in items]
    if not values or any(value is None for value in values):
        return None
    return sum(values)


def _summarize_plate(index, sliced, gcode, model, project, filaments):
    sources = [sliced, gcode, model, project]
    settings = _print_settings(sources)
    for heater in ("bed", "nozzle"):
        field = f"{heater}_temperature_c"
        if settings[field] is None:
            settings[field] = _number(gcode.get(f"startup_{heater}_temperature"))
    seconds = _first(
        [sliced, gcode], ("prediction", "total estimated time", "estimated printing time (normal mode)",
                          "estimated printing time", "time", "model printing time"), _duration
    )
    grams = _numbers(gcode.get("filament used [g]"))
    metres = _numbers(gcode.get("filament used [m]"))
    if metres == [None]:
        metres = [None if mm is None else mm / 1000 for mm in _numbers(gcode.get("filament used [mm]"))]
    bambu_weights, bambu_lengths = _bambu_usage(gcode)

    total_g = _first([sliced, gcode], ("weight", "total filament used [g]"), _number)
    total_m = _number(gcode.get("total filament used [m]"))
    if total_m is None:
        mm = _number(gcode.get("total filament used [mm]"))
        total_m = None if mm is None else mm / 1000
    if total_g is None and all(value is not None for value in bambu_weights):
        total_g = sum(bambu_weights)
    if total_m is None and all(value is not None for value in bambu_lengths):
        total_m = sum(bambu_lengths)
    slots = _filament_slots(sources, filaments, grams, metres, (bambu_weights, bambu_lengths), total_g, total_m)
    if not filaments:
        if total_g is None and all(value is not None for value in grams):
            total_g = sum(grams)
        if total_m is None and all(value is not None for value in metres):
            total_m = sum(metres)
    return {
        "plate": index, **settings, "estimated_time_seconds": seconds, "estimated_time": _time_label(seconds),
        "filament_weight_g": _complete_total(slots, "weight_g") if total_g is None else total_g,
        "filament_length_m": _complete_total(slots, "length_m") if total_m is None else total_m,
        "ams_slots": slots,
    }


def parse_print_summary(path, *, allowed_dirs=None):
    """Parse a local print file. Raises OSError for I/O or ValueError for invalid input."""
    file = _resolve_print_path(path, allowed_dirs)
    extension = Path(path).suffix.lower()
    if extension == ".3mf":
        try:
            plates, settings = _read_3mf(file)
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as error:
            raise ValueError("Cannot read the 3MF archive.") from error
    else:
        with file.open("rb") as stream:
            size = stream.seek(0, 2)
            stream.seek(0)
            metadata = _gcode_metadata(stream, size)
        plates = [_summarize_plate(1, {}, metadata, {}, {}, [])]
        settings = _print_settings([])
    for key in settings:
        values = [plate[key] for plate in plates]
        if values:
            settings[key] = values[0] if all(value == values[0] for value in values) else None

    by_slot = defaultdict(list)
    for plate in plates:
        for slot in plate["ams_slots"]:
            by_slot[slot["slot"], slot["material"], slot["color"]].append(slot)
    slots = [
        _slot(slot, material, color, _complete_total(rows, "weight_g"), _complete_total(rows, "length_m"))
        for (slot, material, color), rows in sorted(by_slot.items(), key=lambda pair: pair[0][0])
    ]
    seconds = _complete_total(plates, "estimated_time_seconds")
    return {
        "file_name": Path(path).name, "format": extension[1:], "is_sliced": bool(plates),
        "message": None if plates else "This 3MF project is unsliced. Slice it and export a sliced 3MF or G-code.",
        **settings, "estimated_time_seconds": seconds, "estimated_time": _time_label(seconds),
        "filament_weight_g": _complete_total(plates, "filament_weight_g"),
        "filament_length_m": _complete_total(plates, "filament_length_m"),
        "ams_slots": slots, "plates": plates,
    }


def estimate_print_cost(summary, price_per_kg=20.0, material_rates=None):
    """Estimate filament cost, rounded to cents, or return None for unknown weight.

    Material rates override the default for matching slots (case-insensitive).
    Weight without a slot breakdown uses the default per-kg rate.
    """
    default = _number(price_per_kg)
    rates = {key.strip().casefold(): _number(value) for key, value in (material_rates or {}).items()}
    if default is None or any(value is None for value in rates.values()):
        raise ValueError("Filament prices must be finite, nonnegative amounts per kilogram.")
    plates = summary.get("plates") or [summary]
    cost = 0.0
    for plate in plates:
        weight = _number(plate.get("filament_weight_g"))
        slots = plate.get("ams_slots", ())
        if weight is None:
            weight = _complete_total(slots, "weight_g")
        if weight is None:
            return None
        known = 0.0
        for slot in slots:
            grams = _number(slot.get("weight_g"))
            if grams is not None:
                known += grams
                rate = rates.get((slot.get("material") or "").strip().casefold(), default)
                cost += grams / 1000 * rate
        cost += max(0.0, weight - known) / 1000 * default
    return round(cost, 2)


def _display(value):
    if value is None:
        return "Unknown"
    if isinstance(value, list):
        return ", ".join(map(_display, value))
    if isinstance(value, float):
        return f"{value:.6f}".rstrip("0").rstrip(".")
    return " ".join(str(value).split())


def format_print_summary(summary, *, markdown=True, price_per_kg=20.0, material_rates=None, currency="$"):
    """Format print data and estimated filament cost for a human reader."""
    def safe(value):
        value = _display(value)
        return re.sub(r"([\\\x60*_{}\[\]()<>#+\-.!|&~])", r"\\\1", value) if markdown else value

    def label(name, value):
        return f"- **{name}:** {value}" if markdown else f"{name}: {value}"

    def quantity(value, unit):
        return "Unknown" if value is None else f"{_display(value)}{unit}"

    def details(data):
        support = {True: "Enabled", False: "Disabled", None: "Unknown"}[data["support_enabled"]]
        return [
            label("Printer", safe(data["printer_model"])),
            label("Nozzle diameter", quantity(data["nozzle_diameter_mm"], " mm")),
            label("Layer height", quantity(data["layer_height_mm"], " mm")),
            label("Infill", quantity(data["infill_percent"], "%")),
            label("Supports", support),
            label("Bed temperature", quantity(data["bed_temperature_c"], " °C")),
            label("Nozzle temperature", quantity(data["nozzle_temperature_c"], " °C")),
            label("Estimated print time", _display(data["estimated_time"])),
            label("Filament weight", quantity(data["filament_weight_g"], " g")),
            label("Filament length", quantity(data["filament_length_m"], " m")),
        ]

    title = "Print summary: " + safe(summary["file_name"])
    lines = [f"## {title}" if markdown else title, ""]
    if summary["message"]:
        return "\n".join([*lines, summary["message"], *details(summary)[:7]])
    lines.extend(details(summary))
    cost = estimate_print_cost(summary, price_per_kg, material_rates)
    lines.append(label("Estimated filament cost", "Unknown" if cost is None else f"{safe(currency)}{cost:.2f}"))
    sections = summary["plates"] if len(summary["plates"]) > 1 else [summary]
    for section in sections:
        if section is not summary:
            title = f"Plate {section['plate']}"
            lines.extend(["", f"### {title}" if markdown else title, *details(section)])
        if section["ams_slots"]:
            lines.extend(["", "**Filament / AMS slots**" if markdown else "Filament / AMS slots"])
            for slot in section["ams_slots"]:
                lines.append(label(f"Slot {slot['slot']}", " · ".join([
                    safe(slot["material"]), safe(slot["color"]),
                    quantity(slot["weight_g"], " g"), quantity(slot["length_m"], " m"),
                ])))
    return "\n".join(lines)


def handle_maker_request(path_or_query, *, allowed_dirs=None, markdown=True, price_per_kg=20.0,
                         material_rates=None, currency="$"):
    """Return ok, summary and message for a path or 'summarize "my print.3mf"'."""
    candidate = str(path_or_query).strip()
    match = _QUERY.fullmatch(candidate)
    if match:
        candidate = match["path"].strip()
    if len(candidate) >= 2 and candidate[0] == candidate[-1] and candidate[0] in "\"'":
        candidate = candidate[1:-1]
    try:
        summary = parse_print_summary(candidate, allowed_dirs=allowed_dirs)
        message = format_print_summary(summary, markdown=markdown, price_per_kg=price_per_kg,
                                       material_rates=material_rates, currency=currency)
    except (OSError, ValueError) as error:
        return {"ok": False, "summary": None, "message": str(error)}
    return {"ok": True, "summary": summary, "message": message}
