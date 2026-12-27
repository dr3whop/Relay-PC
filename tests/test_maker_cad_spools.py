import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zlib

from filament_tracker import FilamentTracker, InsufficientFilament
import stl_cad_generator as cad


def png_bytes():
    def chunk(name, data):
        return (struct.pack(">I", len(data)) + name + data
                + struct.pack(">I", zlib.crc32(name + data)))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\0\xff\0\0"))
        + chunk(b"IEND", b"")
    )


class CadTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve(strict=True) / "output with spaces"

    def test_parametric_templates_and_dimensions(self):
        cases = [
            ("mounting_bracket", {"width": 45}, "width = 45;"),
            ("cable_clip", {"opening": 4}, "opening = 4;"),
            ("enclosure", {"wall": 3}, "wall = 3;"),
            ("gridfinity_bin", {"columns": 2, "rows": 3}, "rows = 3;"),
            ("cylindrical_adapter", {"bore": 16}, "bore = 16;"),
        ]
        for part, parameters, expected in cases:
            with self.subTest(part=part):
                source = cad.generate_scad(part, **parameters)
                self.assertIn(expected, source)
                self.assertEqual(cad.validate_scad(source), source)
        invalid = [
            ("box", {"width": float("inf")}), ("plate", {"height": True}),
            ("box", {"width": "1; include <asset.scad>"}), ("box", {"hole": 1}),
            ("mounting_bracket", {"thickness": 14}), ("cable_clip", {"opening": 8}),
            ("enclosure", {"wall": 20}), ("gridfinity_bin", {"columns": 2.5}),
            ("gridfinity_bin", {"height": 5}), ("cylindrical_adapter", {"bore": 24}),
        ]
        for part, parameters in invalid:
            with self.subTest(part=part, parameters=parameters), self.assertRaises(ValueError):
                cad.generate_scad(part, **parameters)

    def test_user_source_validation(self):
        source = """
            // use <some file.scad>
            module tray(size) {
                difference() { cube(size); translate([1, 1, 1]) cube(size-[2, 2, 0]); }
            }
            /* surface(file="anything") */
            tray([12, 12, 8]);
            echo("import(\\\"sample.stl\\\")");
        """
        self.assertEqual(cad.validate_scad(source), source)
        for invalid in (
            'include <outside.scad>; cube(2);', 'use <outside.scad>; cube(1);',
            'import("outside.stl");', 'import_stl("outside.stl");',
            'import_dxf("outside.dxf");', 'surface(file="outside.png");',
            'unexpected_call();', "cube([2, 3);", "cube(2)", "/* unfinished", "// comment",
        ):
            with self.subTest(source=invalid), self.assertRaises(ValueError):
                cad.render_scad(self.root, invalid)
        self.assertFalse(self.root.exists())

    @patch.object(cad, "_find_openscad", return_value=None)
    def test_binary_primitive_fallback(self, _find):
        cases = [
            ("box", dict(width=7, depth=8, height=9), 12, (0, 0, 0), (7, 8, 9), 504),
            ("plate", dict(width=20, depth=30, height=1.5), 12, (0, 0, 0), (20, 30, 1.5), 900),
            ("cylinder", dict(diameter=10, height=12), 256, (-5, -5, 0), (5, 5, 12),
             32 * 25 * math.sin(math.tau / 64) * 12),
        ]
        directories = set()
        for part, parameters, count, minimum, maximum, volume in cases:
            with self.subTest(part=part):
                result = cad.generate_part(self.root, part, **parameters)
                self.assertEqual(result.backend, "stdlib")
                self.assertEqual(result.scad_path.parent.parent, self.root)
                self.assertIsNone(result.png_path)
                self.assertIn("openscad.exe", result.guidance)
                self.assertEqual(result.scad_path.read_text(), cad.generate_scad(part, **parameters))
                data = result.stl_path.read_bytes()
                self.assertEqual(len(data), 84 + 50 * count)
                self.assertEqual(struct.unpack_from("<I", data, 80)[0], count)
                facets = list(struct.iter_unpack("<12fH", data[84:]))
                vertices = [facet[index:index+3] for facet in facets for index in (3, 6, 9)]
                self.assertEqual(tuple(map(min, zip(*vertices))), minimum)
                self.assertEqual(tuple(map(max, zip(*vertices))), maximum)
                signed_volume = 0
                for facet in facets:
                    a, b, c = facet[3:6], facet[6:9], facet[9:12]
                    signed_volume += sum(a[i]*b[(i+1) % 3]*c[(i+2) % 3]
                                         - a[i]*b[(i+2) % 3]*c[(i+1) % 3] for i in range(3)) / 6
                self.assertAlmostEqual(signed_volume, volume, places=4)
                cad._check_stl(result.stl_path)
                directories.add(result.scad_path.parent)
        self.assertEqual(len(directories), len(cases))

    @patch.object(cad, "_find_openscad", return_value=None)
    def test_complex_and_custom_parts_keep_source_without_renderer(self, _find):
        for result in (
            cad.generate_part(self.root, "enclosure"),
            cad.render_scad(self.root, "cube(10);"),
        ):
            self.assertEqual(result.backend, "scad")
            self.assertIsNone(result.stl_path)
            self.assertIsNone(result.png_path)
            self.assertIn("F6", result.guidance)
            self.assertEqual(list(result.scad_path.parent.iterdir()), [result.scad_path])

    def test_openscad_commands_and_artifacts(self):
        executable = self.root / "OpenSCAD" / "openscad.exe"

        def run(command, **options):
            directory = options["cwd"]
            self.assertEqual(directory.parent, self.root)
            self.assertEqual(command[0], str(executable))
            self.assertEqual(command[-1], "model.scad")
            self.assertTrue((directory / command[-1]).is_file())
            self.assertFalse(options["shell"])
            self.assertTrue(options["check"])
            self.assertEqual(options["timeout"], 9)
            self.assertEqual(options["env"]["OPENSCADPATH"], str(directory))
            self.assertNotIn("PATH", options["env"])
            target = directory / command[-2]
            if target.suffix == ".stl":
                self.assertIn("binstl", command)
                cad._write_primitive(target, "box", dict(width=2, depth=2, height=2))
            else:
                self.assertIn("--render", command)
                target.write_bytes(png_bytes())

        with patch.object(cad, "_find_openscad", return_value=executable):
            with patch.object(cad.subprocess, "run", side_effect=run) as process:
                result = cad.render_scad(self.root, "cube(2);", timeout=9)
        self.assertEqual(process.call_count, 2)
        self.assertEqual(result.backend, "openscad")
        self.assertEqual(result.png_path.read_bytes(), png_bytes())
        self.assertTrue(result.stl_path.is_file())

    def test_failed_preview_keeps_only_source(self):
        def run(command, **options):
            target = options["cwd"] / command[-2]
            if target.suffix == ".png":
                target.write_bytes(b"partial")
                raise subprocess.TimeoutExpired(command, options["timeout"])
            cad._write_primitive(target, "box", dict(width=2, depth=2, height=2))

        with patch.object(cad, "_find_openscad", return_value=Path("openscad.exe")):
            with patch.object(cad.subprocess, "run", side_effect=run):
                with self.assertRaises(cad.CadRenderError) as failure:
                    cad.generate_part(self.root, "box")
        scad = failure.exception.scad_path
        self.assertTrue(scad.is_file())
        self.assertEqual(list(scad.parent.iterdir()), [scad])

    def test_rejects_open_mesh_before_preview(self):
        def run(command, **options):
            target = options["cwd"] / command[-2]
            cad._write_primitive(target, "box", dict(width=2, depth=2, height=2))
            mesh = target.read_bytes()
            target.write_bytes(mesh[:80] + struct.pack("<I", 11) + mesh[84:-50])

        with patch.object(cad, "_find_openscad", return_value=Path("openscad.exe")):
            with patch.object(cad.subprocess, "run", side_effect=run) as process:
                with self.assertRaisesRegex(cad.CadRenderError, "open edges"):
                    cad.generate_part(self.root, "box")
        self.assertEqual(process.call_count, 1)


class FilamentTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.database = Path(temporary.name) / "inventory" / "spools.sqlite"
        self.tracker = FilamentTracker(self.database, low_filament_g=50)

    def add(self, spool_id="blue-pla", **changes):
        fields = dict(brand="Maker | Co", material="pla", color_name="Ocean\nBlue", color_hex="#aabbcc",
                      initial_weight_g=1000, remaining_weight_g=180, cost_per_kg=25, ams_slot=1)
        fields.update(changes)
        return self.tracker.add_spool(spool_id, **fields)

    def test_persistence_cost_and_markdown(self):
        self.add()
        other = self.add("clear-tpu", material="TPU", ams_slot=None, remaining_weight_g=None)
        self.assertEqual(other.remaining_weight_g, 1000)
        self.tracker.update_spool("blue-pla", material="petg", ams_slot=3, cost_per_kg=30)
        updated = self.tracker.deduct_usage("blue-pla", 40)
        reopened = FilamentTracker(self.database)
        self.assertEqual(reopened.get_spool("blue-pla"), updated)
        self.assertEqual(updated.remaining_value, 4.2)
        self.assertEqual(updated.material, "PETG")
        self.assertEqual(updated.color_hex, "#AABBCC")
        markdown = reopened.format_inventory()
        self.assertIn(r"Maker \| Co", markdown)
        self.assertIn("Ocean Blue (#AABBCC)", markdown)
        self.assertIn("| 1000.00 | 140.00 | 30.00 | 4.20 | 3 |", markdown)

    def test_total_checks_low_warning_and_insufficiency(self):
        original = self.add()
        plenty = self.tracker.check_print(spool_id="blue-pla", total_grams=100)
        self.assertTrue(plenty.enough)
        self.assertEqual(plenty.warnings, ())
        low = self.tracker.check_print(spool_id="blue-pla", total_grams=150)
        self.assertTrue(low.enough)
        self.assertEqual(low.estimated_cost, 3.75)
        self.assertIn("30.00 g left", low.warnings[0])
        short = self.tracker.check_print(spool_id="blue-pla", total_grams=184.5)
        self.assertFalse(short.enough)
        self.assertIn("4.50 g more", short.warnings[0])
        with self.assertRaises(InsufficientFilament):
            self.tracker.deduct_usage("blue-pla", 181)
        self.assertEqual(self.tracker.get_spool("blue-pla"), original)
        self.assertEqual(self.tracker.deduct_usage("blue-pla", 180).remaining_weight_g, 0)

    def test_ams_breakdown_cost_missing_slot_and_unique_mapping(self):
        self.add()
        self.add("white-asa", material="ASA", ams_slot=2, remaining_weight_g=60, cost_per_kg=30)
        fit = self.tracker.check_print(per_slot={1: 40, 2: 20, 4: 0})
        self.assertTrue(fit.enough)
        self.assertAlmostEqual(fit.estimated_cost, 1.60)
        self.assertIn("AMS slot 2", fit.warnings[0])
        missing = self.tracker.check_print(per_slot={2: 65, 4: 10})
        self.assertFalse(missing.enough)
        self.assertIsNone(missing.estimated_cost)
        self.assertIn("5.00 g more", missing.warnings[0])
        self.assertIn("AMS slot 4 has no spool", missing.warnings[1])
        with self.assertRaises(ValueError):
            self.tracker.update_spool("white-asa", ams_slot=1)
        self.assertEqual(self.tracker.get_spool("white-asa").ams_slot, 2)
        self.tracker.update_spool("blue-pla", ams_slot=None)
        self.assertEqual(self.tracker.update_spool("white-asa", ams_slot=1).ams_slot, 1)

    def test_invalid_spool_or_usage_does_not_change_inventory(self):
        original = self.add(material="ABS")
        for fields in (
            {"material": "steel"}, {"color_hex": "white"}, {"ams_slot": True},
            {"ams_slot": 5}, {"remaining_weight_g": 1001}, {"cost_per_kg": float("nan")},
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.add("invalid", **fields)
        for grams in (-1, float("inf"), True, "20"):
            with self.subTest(grams=grams), self.assertRaises(ValueError):
                self.tracker.deduct_usage("blue-pla", grams)
        with self.assertRaises(ValueError):
            self.add(ams_slot=4)
        with self.assertRaises(ValueError):
            self.tracker.check_print(per_slot={1: 20}, total_grams=20)
        with self.assertRaises(KeyError):
            self.tracker.get_spool("missing")
        self.assertEqual(self.tracker.list_spools(), [original])

    def test_concurrent_deductions_cannot_overspend(self):
        self.add(remaining_weight_g=20)
        second = FilamentTracker(self.database)

        def deduct(index):
            tracker = second if index % 2 else self.tracker
            try:
                tracker.deduct_usage("blue-pla", 1)
            except InsufficientFilament:
                return False
            return True

        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(deduct, range(40))), 20)
        self.assertEqual(self.tracker.get_spool("blue-pla").remaining_weight_g, 0)


if __name__ == "__main__":
    unittest.main()
