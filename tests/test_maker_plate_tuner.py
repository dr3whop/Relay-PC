import math
from pathlib import Path
import struct
import tempfile
import unittest

from nozzle_advisor import recommend_slicer_settings
from print_bed_packer import Part, pack_parts_on_bed, parse_stl


def tetrahedron():
    a, b, c, d = (-40, 10, 100), (-30, 10, 100), (-40, 30, 100), (-40, 10, 130)
    return [(a, c, b), (a, b, d), (a, d, c), (b, c, d)]


class STLTests(unittest.TestCase):
    def read_mesh(self, contents):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mesh.stl"
            path.write_bytes(contents)
            return parse_stl(path)

    def assert_tetrahedron(self, stats):
        self.assertEqual((stats.width_mm, stats.depth_mm, stats.height_mm), (10, 20, 30))
        self.assertEqual(stats.triangle_count, 4)
        self.assertAlmostEqual(stats.volume_cm3, 1.0)

    def test_ascii_dimensions_and_volume(self):
        lines = ["solid tetrahedron"]
        for triangle in tetrahedron():
            lines.extend(["  facet normal 0 0 0", "    outer loop"])
            lines.extend(f"      vertex {x} {y} {z}" for x, y, z in triangle)
            lines.extend(["    endloop", "  endfacet"])
        lines.append("endsolid tetrahedron")
        self.assert_tetrahedron(self.read_mesh("\r\n".join(lines).encode("ascii")))

    def test_binary_solid_header_and_reversed_winding(self):
        header = b"solid binary".ljust(80, b"\0")
        facets = b"".join(
            struct.pack("<12fH", 0, 0, 0, *(value for vertex in reversed(face) for value in vertex), 0)
            for face in tetrahedron()
        )
        self.assert_tetrahedron(self.read_mesh(header + struct.pack("<I", 4) + facets))

    def test_invalid_meshes_raise(self):
        empty = b"solid empty\nendsolid empty\n"
        truncated = b"binary".ljust(80, b"\0") + struct.pack("<I", 1)
        nonfinite = b"""solid broken
facet normal 0 0 0
outer loop
vertex nan 0 0
vertex 0 0 0
vertex 1 1 1
endloop
endfacet
endsolid broken
"""
        for contents in (b"", empty, truncated, nonfinite):
            with self.subTest(contents=contents), self.assertRaises(ValueError):
                self.read_mesh(contents)


class PlateTests(unittest.TestCase):
    def test_overflow_respects_margin_spacing_and_full_bed_utilization(self):
        parts = [Part(f"Bracket {index}", 120, 120) for index in range(5)]
        result = pack_parts_on_bed(parts)
        self.assertEqual([len(plate.placements) for plate in result.plates], [4, 1])
        self.assertEqual(
            [(p.x_mm, p.y_mm) for p in result.plates[0].placements],
            [(5, 5), (129, 5), (5, 129), (129, 129)],
        )
        self.assertAlmostEqual(result.plates[0].utilization_percent, 100 * 4 * 120**2 / 256**2)
        markdown = result.to_markdown()
        self.assertIn("**Plates required:** 2", markdown)
        self.assertIn("### Plate 2", markdown)
        self.assertIn("| Bracket 4 | 5 | 5 | 120 | 120 |", markdown)

    def test_exact_search_improves_first_fit(self):
        parts = [Part(str(index), width, 1) for index, width in enumerate((6, 5, 3, 2, 2, 2))]
        result = pack_parts_on_bed(parts, 10, 1, 0, 0)
        self.assertEqual(len(result.plates), 2)
        self.assertTrue(all(plate.utilization_percent == 100 for plate in result.plates))

    def test_decimal_edge_fit_and_markdown_escape(self):
        parts = [Part("A|B", 0.1, 0.2), Part("Second", 0.2, 0.2)]
        result = pack_parts_on_bed(parts, 0.4, 0.4, 0.025, 0.05)
        self.assertEqual(len(result.plates), 1)
        self.assertIn("A&#124;B", result.to_markdown())

    def test_empty_and_invalid_inputs(self):
        self.assertEqual(pack_parts_on_bed([]).plates, ())
        with self.assertRaisesRegex(ValueError, "exceeds the usable bed"):
            pack_parts_on_bed([Part("oversized", 247, 30)])
        with self.assertRaisesRegex(ValueError, "finite"):
            pack_parts_on_bed([Part("invalid", math.inf, 1)])
        with self.assertRaisesRegex(ValueError, "Margin"):
            pack_parts_on_bed([], 10, 10)


class NozzleTests(unittest.TestCase):
    def test_recommendation_and_troubleshooting_markdown(self):
        result = recommend_slicer_settings(" PETG ", 0.6, "Hardened Steel", "bed adhesion/warping")
        markdown = result.to_markdown()
        self.assertIn("## PETG · 0.6 mm hardened steel", markdown)
        self.assertIn("- Nozzle 230–260 °C", markdown)
        self.assertIn("- Outer walls", markdown)
        self.assertIn("### Bed adhesion / warping", markdown)
        self.assertIn("1. Clean the build plate", markdown)
        self.assertIn("release-layer", markdown)
        self.assertEqual(markdown, result.to_markdown())

    def test_supported_profiles_and_defects(self):
        for diameter in (0.2, 0.4, 0.6, 0.8):
            for filament in ("PLA", "PETG", "TPU", "ABS", "ASA"):
                with self.subTest(diameter=diameter, filament=filament):
                    settings = recommend_slicer_settings(filament, diameter).settings
                    if diameter == 0.2 and filament == "TPU":
                        self.assertIsNone(settings)
                        continue
                    flow = settings.layer_height_mm * settings.line_width_mm * settings.outer_wall_mm_s
                    self.assertLessEqual(flow, settings.max_volumetric_flow_mm3_s)
        for defect in ("stringing", "warping", "layer shifts", "TPU jamming", "overhangs", "ironing"):
            with self.subTest(defect=defect):
                result = recommend_slicer_settings("TPU", 0.4, defect=defect)
                self.assertTrue(result.troubleshooting)
                self.assertIn(f"### {result.defect}\n\n1. ", result.to_markdown())

    def test_abrasion_and_specific_cf_profiles(self):
        for diameter, material in ((0.4, "stainless steel"), (0.2, "hardened steel")):
            result = recommend_slicer_settings("PLA-CF", diameter, material)
            self.assertFalse(result.compatible)
            self.assertIsNone(result.settings)
            self.assertIn("0.6 mm", result.to_markdown())
        generic = recommend_slicer_settings("CF-filled", 0.6, "hardened steel")
        self.assertTrue(generic.compatible)
        self.assertIsNone(generic.settings)
        self.assertIn("exact spool preset", generic.to_markdown())
        self.assertIsNotNone(recommend_slicer_settings("PLA-CF", 0.6, "hardened steel").settings)

    def test_geometry_changes_speed_and_ironing_spacing(self):
        small = recommend_slicer_settings("PLA", 0.4, defect="ironing")
        large = recommend_slicer_settings("PLA", 0.8, defect="ironing")
        self.assertLess(large.settings.outer_wall_mm_s, small.settings.outer_wall_mm_s)
        self.assertIn("0.10 mm", small.to_markdown())
        self.assertIn("0.20 mm", large.to_markdown())

    def test_invalid_inputs_raise(self):
        for kwargs in ({"filament": "wax"}, {"nozzle_diameter": 0.3},
                       {"nozzle_material": "brass"}, {"defect": "unknown"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                recommend_slicer_settings(**({"filament": "PLA"} | kwargs))


if __name__ == "__main__":
    unittest.main()
