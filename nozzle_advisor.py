"""Deterministic starting settings and troubleshooting for FFF printers.

Call recommend_slicer_settings(filament, nozzle_diameter, nozzle_material,
defect) for structured advice. Use Recommendation.to_markdown() for display.
Temperature windows assume a compatible textured PEI plate. Start with the
printer and filament manufacturer's preset and respect the printer limits.
"""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class _FilamentProfile:
    nozzle_c: tuple[int, int]
    bed_c: tuple[int, int]
    wall_speed_mm_s: int
    flow_mm3_s: float
    first_layer_mm_s: int


# Temperature windows follow Bambu's filament guide for the corresponding
# families. Speed and flow are conservative trial settings, with no claim
# about a specific printer's calibrated limits.
# https://cdn1.bambulab.com/filament/filament-guide/bcv8wbl4hj/filament-guide-en.pdf
_PROFILES = {
    "PLA": _FilamentProfile((190, 230), (55, 65), 65, 10, 25),
    "PETG": _FilamentProfile((230, 260), (60, 80), 50, 8, 20),
    "TPU": _FilamentProfile((220, 240), (55, 65), 25, 2.5, 15),
    "ABS": _FilamentProfile((240, 280), (90, 100), 50, 8, 20),
    "ASA": _FilamentProfile((240, 280), (90, 100), 50, 8, 20),
    "PLA-CF": _FilamentProfile((210, 240), (60, 80), 40, 5, 20),
    "PETG-CF": _FilamentProfile((240, 270), (70, 100), 40, 5, 20),
    "ASA-CF": _FilamentProfile((250, 290), (90, 100), 40, 5, 20),
}

# Layer height and line width in mm, by nozzle diameter.
_GEOMETRY = {0.2: (0.10, 0.22), 0.4: (0.20, 0.44), 0.6: (0.28, 0.66), 0.8: (0.36, 0.88)}
_NOZZLES = {"stainless": "stainless steel", "stainless steel": "stainless steel",
            "hardened": "hardened steel", "hardened steel": "hardened steel"}
_TPU_95A = re.compile(r"(?:TPU-(?:SHORE-)?95-?A|(?:SHORE-)?95-?A-TPU)")
_TOUGH_PLA = frozenset({"TOUGH-PLA", "PLA-TOUGH"})
_DEFECTS = {
    "stringing": "Stringing",
    "bed adhesion": "Bed adhesion / warping",
    "warping": "Bed adhesion / warping",
    "bed adhesion/warping": "Bed adhesion / warping",
    "bed adhesion / warping": "Bed adhesion / warping",
    "layer shifts": "Layer shifts",
    "layer shift": "Layer shifts",
    "tpu jamming": "TPU jamming",
    "overhangs": "Overhangs",
    "ironing": "Ironing",
}


@dataclass(frozen=True)
class SlicerSettings:
    nozzle_c: tuple[int, int]
    bed_c: tuple[int, int]
    layer_height_mm: float
    line_width_mm: float
    outer_wall_mm_s: int
    first_layer_mm_s: int
    max_volumetric_flow_mm3_s: float


@dataclass(frozen=True)
class Recommendation:
    filament: str
    nozzle_diameter_mm: float
    nozzle_material: str
    compatible: bool
    settings: SlicerSettings | None
    notes: tuple[str, ...]
    defect: str | None
    troubleshooting: tuple[str, ...]

    def to_markdown(self) -> str:
        """Format the setup, trial settings and requested defect guidance."""
        lines = [f"## {self.filament} · {self.nozzle_diameter_mm:g} mm {self.nozzle_material}"]
        if self.settings is not None:
            settings = self.settings
            nozzle_low, nozzle_high = settings.nozzle_c
            bed_low, bed_high = settings.bed_c
            lines.extend([
                "",
                "### Slicer starting points",
                "",
                f"- Nozzle {nozzle_low}–{nozzle_high} °C",
                f"- Textured PEI bed {bed_low}–{bed_high} °C",
                f"- Layer height {settings.layer_height_mm:.2f} mm",
                f"- Line width {settings.line_width_mm:.2f} mm",
                f"- Outer walls {settings.outer_wall_mm_s} mm/s",
                f"- First layer {settings.first_layer_mm_s} mm/s",
                f"- Max volumetric flow {settings.max_volumetric_flow_mm3_s:g} mm³/s",
            ])
        lines.append("")
        lines.extend(f"- {note}" for note in self.notes)
        if self.defect is not None:
            lines.extend(["", f"### {self.defect}", ""])
            lines.extend(f"{index}. {step}" for index, step in enumerate(self.troubleshooting, 1))
        return "\n".join(lines)


def _normalize(value):
    return " ".join(value.strip().casefold().replace("_", " ").split())


def recommend_slicer_settings(
    filament: str,
    nozzle_diameter: float = 0.4,
    nozzle_material: str = "stainless steel",
    defect: str | None = None,
) -> Recommendation:
    """Return settings and optional troubleshooting for a supported setup.

    The compatible flag indicates the nozzle passes this advisor's baseline
    checks. The spool's preset still takes precedence. Generic CF-filled
    filament requires the spool's own settings because its base polymer varies.
    Unsupported input identifiers raise ValueError.
    """
    filament = _normalize(filament).upper().replace(" ", "-")
    if _TPU_95A.fullmatch(filament):
        filament = "TPU"
    elif filament in _TOUGH_PLA:
        filament = "PLA"
    elif filament == "CF":
        filament = "CF-FILLED"
    profile = _PROFILES.get(filament)
    if profile is None and filament != "CF-FILLED":
        raise ValueError("Use PLA, PETG, TPU, ABS, ASA, CF-filled, PLA-CF, PETG-CF, or ASA-CF")
    if nozzle_diameter not in _GEOMETRY:
        raise ValueError("Nozzle diameter must be 0.2, 0.4, 0.6, or 0.8 mm")
    material = _NOZZLES.get(_normalize(nozzle_material))
    if material is None:
        raise ValueError("Nozzle material must be stainless steel or hardened steel")
    title = None
    if defect is not None:
        title = _DEFECTS.get(_normalize(defect).replace("-", " "))
        if title is None:
            raise ValueError(f"Unsupported print defect {defect!r}")

    abrasive = filament == "CF-FILLED" or filament.endswith("-CF")
    notes = []
    compatible = True
    if abrasive:
        compatible = material == "hardened steel" and nozzle_diameter >= 0.4
        if compatible:
            notes.append("Confirm the spool approves your nozzle size. A 0.6 mm hardened steel nozzle reduces clog risk.")
        else:
            notes.append("Change to a spool-approved hardened steel nozzle before printing CF-filled filament. Start with 0.6 mm.")
        notes.append("Verify the extruder drive gears are rated for abrasive filament.")
    if filament == "CF-FILLED":
        notes.append("Use the exact spool preset for temperatures, cooling, and speed. CF filler alone does not identify the base polymer.")
    elif filament == "TPU":
        compatible = nozzle_diameter >= 0.4
        if not compatible:
            notes.append("Use a spool-approved 0.4 mm or larger nozzle for this TPU baseline.")
        notes.append("Dry the TPU as directed by its maker and use a supported feed path with low drag.")
    elif filament in {"ABS", "ASA", "ASA-CF"}:
        notes.append("Use a draft-free enclosure and appropriate ventilation per the printer and filament makers.")

    settings = None
    if compatible and profile is not None:
        height, width = _GEOMETRY[nozzle_diameter]
        # Approximate extruded cross-section as width × height. Keep the
        # commanded walls under the trial flow cap even with a wide nozzle.
        wall_limit = min(profile.wall_speed_mm_s, int(profile.flow_mm3_s / (height * width)))
        if nozzle_diameter == 0.2:
            wall_limit = min(wall_limit, 35)
        settings = SlicerSettings(
            profile.nozzle_c, profile.bed_c, height, width, wall_limit,
            min(profile.first_layer_mm_s, wall_limit), profile.flow_mm3_s,
        )
    if material == "hardened steel":
        notes.append("Use the matching hotend preset and calibrate temperature and flow after changing nozzles.")
    notes.append("Use your spool and plate presets within the printer's limits.")
    steps = _troubleshoot(title, filament, nozzle_diameter, settings) if title else ()
    label = "CF-filled" if filament == "CF-FILLED" else filament
    return Recommendation(label, nozzle_diameter, material, compatible, settings, tuple(notes), title, steps)


def _troubleshoot(defect, filament, diameter, settings):
    if defect == "Stringing":
        retraction = (
            "Use the spool's flexible-filament retraction preset and tune conservatively."
            if filament == "TPU" else
            "Start with the printer preset and tune retraction distance and speed one at a time."
        )
        return ("Dry the spool according to its instructions and run a small stringing test.",
                "Try reducing nozzle temperature in 5 °C steps within the spool's range.", retraction)
    if defect == "Bed adhesion / warping":
        step = "Check the first layer and slow it down if the lines do not bond."
        if settings:
            step = f"Check first-layer squish at about {settings.first_layer_mm_s} mm/s."
        material_tip = "Add a brim if corners still lift."
        if filament in {"ABS", "ASA", "ASA-CF"}:
            material_tip = "Avoid drafts, use the enclosure and add a brim if corners still lift."
        elif filament.removesuffix("-CF") in {"PETG", "TPU"}:
            material_tip = "Use a plate approved for the filament and follow its release-layer instructions."
        return ("Clean the build plate as its manufacturer directs and re-run bed leveling.",
                step, material_tip)
    if defect == "Layer shifts":
        return ("Pause the print and check for a loose part or a curled edge catching the nozzle.",
                "With the printer stopped, check for motion obstructions and follow its belt and pulley checks.",
                "If the motion system passes, test with lower acceleration and travel speed.")
    if defect == "TPU jamming":
        tip = ("Start with a spool-approved 0.4 mm or larger nozzle." if diameter < 0.4 else
               "Check the nozzle for a partial clog using the printer's maintenance procedure.")
        return ("For flexible filament, use a low-drag feed path and dry the spool per its instructions.",
                tip, "Reduce volumetric flow and test with the printer's flexible-filament retraction preset.")
    if defect == "Overhangs":
        cooling = ("Keep cooling within the filament preset to limit warping."
                   if filament in {"ABS", "ASA", "ASA-CF"} else
                   "Try more overhang cooling within the spool preset.")
        return ("Reorient the part or add supports for steep overhangs.",
                "Try a shorter layer height and slower overhang walls.", cooling)
    if filament == "TPU":
        return ("Start with ironing off. Tune top solid layers and extrusion on a flat test piece.",)
    return ("Calibrate extrusion and top solid layers on a flat test piece.",
            f"Try ironing topmost surfaces only, with about {diameter / 4:.2f} mm line spacing.",
            "Use the slicer preset for ironing flow and speed, then adjust one setting at a time.")
