"""Track filament in a local SQLite database using only the standard library.

Create FilamentTracker(path), add spools with add_spool, and pass slicer weights
to check_print. Record actual consumption with deduct_usage after printing.
Weights are in grams and costs use the same currency as cost_per_kg.
"""

from collections.abc import Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
import re
import sqlite3


_MATERIALS = {"PLA", "PETG", "TPU", "ABS", "ASA"}
_TOLERANCE = 1e-9


@dataclass(frozen=True)
class Spool:
    spool_id: str
    brand: str
    material: str
    color_name: str
    color_hex: str
    initial_weight_g: float
    remaining_weight_g: float
    cost_per_kg: float
    ams_slot: int | None = None

    @property
    def remaining_value(self):
        return (self.remaining_weight_g / 1000) * self.cost_per_kg


@dataclass(frozen=True)
class PrintCheck:
    enough: bool
    estimated_cost: float | None
    warnings: tuple[str, ...]


class InsufficientFilament(ValueError):
    """A deduction exceeded the available filament."""


def _number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1e12:
        raise ValueError(f"{label} must be a nonnegative finite number up to 1e12.")
    return float(value)


def _slot(value):
    if type(value) is not int or not 1 <= value <= 4:
        raise ValueError("AMS slot must be an integer from 1 to 4.")
    return value


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be nonempty text.")
    return value.strip()


def _validate(spool):
    material = _text(spool.material, "Material").upper()
    if material not in _MATERIALS:
        raise ValueError(f"Material must be one of {', '.join(sorted(_MATERIALS))}.")
    color = _text(spool.color_hex, "Color hex")
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
        raise ValueError("Color hex must use #RRGGBB format.")
    initial = _number(spool.initial_weight_g, "Initial weight")
    remaining = _number(spool.remaining_weight_g, "Remaining weight")
    if initial == 0 or remaining > initial:
        raise ValueError("Initial weight must be positive and at least the remaining weight.")
    return Spool(
        _text(spool.spool_id, "Spool ID"), _text(spool.brand, "Brand"), material,
        _text(spool.color_name, "Color name"), color.upper(), initial, remaining,
        _number(spool.cost_per_kg, "Cost per kg"),
        None if spool.ams_slot is None else _slot(spool.ams_slot),
    )


def _markdown(value):
    value = value.translate(str.maketrans({"&": "&amp;", "<": "&lt;", ">": "&gt;"}))
    return re.sub(r"([\\|*_~\[\]`])", r"\\\1", " ".join(value.splitlines()))


class FilamentTracker:
    """An on-disk inventory. Each operation uses its own SQLite connection."""

    def __init__(self, database_path, *, low_filament_g=100):
        self.path = Path(database_path).resolve()
        self.low_filament_g = _number(low_filament_g, "Low-filament threshold")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._database(write=True) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS spools (
                    spool_id TEXT PRIMARY KEY NOT NULL,
                    brand TEXT NOT NULL,
                    material TEXT NOT NULL,
                    color_name TEXT NOT NULL,
                    color_hex TEXT NOT NULL,
                    initial_weight_g REAL NOT NULL CHECK (initial_weight_g > 0),
                    remaining_weight_g REAL NOT NULL CHECK (
                        remaining_weight_g >= 0 AND remaining_weight_g <= initial_weight_g
                    ),
                    cost_per_kg REAL NOT NULL CHECK (cost_per_kg >= 0),
                    ams_slot INTEGER UNIQUE CHECK (ams_slot BETWEEN 1 AND 4)
                )
            """)

    @contextmanager
    def _database(self, *, write=False):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def _get(db, spool_id):
        row = db.execute("SELECT * FROM spools WHERE spool_id = ?", (spool_id,)).fetchone()
        if row is None:
            raise KeyError(spool_id)
        return Spool(*row)

    def add_spool(
        self, spool_id, *, brand, material, color_name, color_hex, initial_weight_g,
        cost_per_kg, remaining_weight_g=None, ams_slot=None,
    ):
        """Add a spool. Remaining weight defaults to the initial fill weight."""
        spool = _validate(Spool(
            spool_id, brand, material, color_name, color_hex, initial_weight_g,
            initial_weight_g if remaining_weight_g is None else remaining_weight_g,
            cost_per_kg, ams_slot,
        ))
        try:
            with self._database(write=True) as db:
                db.execute("INSERT INTO spools VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (
                    spool.spool_id, spool.brand, spool.material, spool.color_name,
                    spool.color_hex, spool.initial_weight_g, spool.remaining_weight_g,
                    spool.cost_per_kg, spool.ams_slot,
                ))
        except sqlite3.IntegrityError as error:
            raise ValueError("The spool ID or AMS slot is already in use.") from error
        return spool

    def get_spool(self, spool_id):
        with self._database() as db:
            return self._get(db, _text(spool_id, "Spool ID"))

    def list_spools(self):
        with self._database() as db:
            return [Spool(*row) for row in db.execute("SELECT * FROM spools ORDER BY spool_id")]

    def update_spool(self, spool_id, **changes):
        """Update spool fields by name. Pass ams_slot=None to clear the mapping."""
        allowed = Spool.__dataclass_fields__.keys() - {"spool_id"}
        if changes.keys() - allowed:
            raise ValueError("Only existing spool fields other than spool_id can be updated.")
        spool_id = _text(spool_id, "Spool ID")
        try:
            with self._database(write=True) as db:
                spool = _validate(replace(self._get(db, spool_id), **changes))
                db.execute("""
                    UPDATE spools SET brand=?, material=?, color_name=?, color_hex=?,
                    initial_weight_g=?, remaining_weight_g=?, cost_per_kg=?, ams_slot=?
                    WHERE spool_id=?
                """, (
                    spool.brand, spool.material, spool.color_name, spool.color_hex,
                    spool.initial_weight_g, spool.remaining_weight_g, spool.cost_per_kg,
                    spool.ams_slot, spool_id,
                ))
        except sqlite3.IntegrityError as error:
            raise ValueError("The AMS slot is already in use.") from error
        return spool

    def deduct_usage(self, spool_id, grams):
        """Deduct actual consumption atomically and return the updated spool."""
        grams = _number(grams, "Filament usage")
        with self._database(write=True) as db:
            spool = self._get(db, _text(spool_id, "Spool ID"))
            remaining = spool.remaining_weight_g - grams
            if remaining < -_TOLERANCE:
                raise InsufficientFilament(
                    f"Spool {spool.spool_id} is short by {-remaining:.2f} g."
                )
            updated = replace(spool, remaining_weight_g=max(0.0, remaining))
            db.execute("UPDATE spools SET remaining_weight_g=? WHERE spool_id=?", (
                updated.remaining_weight_g, updated.spool_id,
            ))
        return updated

    def check_print(self, *, total_grams=None, spool_id=None, per_slot=None):
        """Check one spool or an AMS breakdown such as per_slot={1: 22, 3: 8}."""
        with self._database() as db:
            if per_slot is None:
                if total_grams is None or spool_id is None:
                    raise ValueError("A total weight requires a spool ID.")
                grams = _number(total_grams, "Print weight")
                spool = self._get(db, _text(spool_id, "Spool ID"))
                requests = [(spool, grams, f"Spool {spool.spool_id}")]
            else:
                if total_grams is not None or spool_id is not None:
                    raise ValueError("Choose either a spool total or a per-slot breakdown.")
                if not isinstance(per_slot, Mapping) or not per_slot:
                    raise ValueError("Provide a nonempty AMS slot-to-grams mapping.")
                weights = {_slot(slot): _number(grams, "Print weight")
                           for slot, grams in per_slot.items()}
                mapped = {row[-1]: Spool(*row) for row in db.execute(
                    "SELECT * FROM spools WHERE ams_slot IS NOT NULL"
                )}
                requests = [(mapped.get(slot), grams, f"AMS slot {slot}")
                            for slot, grams in sorted(weights.items()) if grams > 0]

        warnings = []
        enough = True
        estimated_cost = 0.0
        for spool, grams, label in requests:
            if spool is None:
                warnings.append(f"{label} has no spool assigned.")
                enough = False
                estimated_cost = None
                continue
            if estimated_cost is not None:
                estimated_cost += (grams / 1000) * spool.cost_per_kg
            remaining = spool.remaining_weight_g - grams
            if remaining < -_TOLERANCE:
                warnings.append(f"{label} needs {-remaining:.2f} g more filament.")
                enough = False
            elif remaining <= self.low_filament_g + _TOLERANCE:
                warnings.append(f"{label} will have {max(0.0, remaining):.2f} g left after printing.")
        return PrintCheck(enough, estimated_cost, tuple(warnings))

    def format_inventory(self):
        """Return a Markdown table with weights, unit costs, and remaining value."""
        lines = [
            "| Spool | Brand | Material | Color | Initial (g) | Remaining (g) | Cost/kg | Remaining value | AMS |",
            "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for spool in self.list_spools():
            slot = spool.ams_slot if spool.ams_slot is not None else "—"
            color = f"{_markdown(spool.color_name)} ({spool.color_hex})"
            lines.append(
                f"| {_markdown(spool.spool_id)} | {_markdown(spool.brand)} | {spool.material} | {color} | "
                f"{spool.initial_weight_g:.2f} | {spool.remaining_weight_g:.2f} | {spool.cost_per_kg:.2f} | "
                f"{spool.remaining_value:.2f} | {slot} |"
            )
        return "\n".join(lines)
