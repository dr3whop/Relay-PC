from collections import Counter
from pathlib import Path
import re
import struct
import tempfile
import unittest
from xml.etree import ElementTree

from PIL import Image, ImageDraw

from svg_vectorizer import photo_to_3d_stl, photo_to_3d_svg, requested_extrusion_height


def _rings(path):
    data = path.attrib["d"]
    commands = re.findall(r"([MLZ])([^MLZ]*)", data)
    rings = []
    for command, points in commands:
        if command == "M":
            ring = []
        if command == "Z":
            rings.append(ring)
        else:
            ring.extend(tuple(map(float, pair.split(","))) for pair in points.split())
    return rings


def _area(ring):
    return sum(
        x1 * y2 - x2 * y1
        for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1])
    ) / 2


class SvgVectorizerTests(unittest.TestCase):
    def test_requested_extrusion_height_does_not_use_footprint_dimensions(self):
        self.assertEqual(requested_extrusion_height("Make it 80 mm wide and 3 mm thick."),
                         {"extrusion_height_mm": 3})
        self.assertEqual(requested_extrusion_height("Extrude the attached icon by 4.5 mm."),
                         {"extrusion_height_mm": 4.5})
        self.assertEqual(requested_extrusion_height("Extrude the emblem to 22 mm wide."), {})

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / "source.png"
        self.svg = Path(directory.name) / "print.svg"

    def _convert(self, image, **options):
        image.save(self.source)
        self.assertEqual(photo_to_3d_svg(self.source, self.svg, **options), self.svg)
        root = ElementTree.parse(self.svg).getroot()
        paths = list(root)
        self.assertTrue(paths)
        for path in paths:
            self.assertEqual(path.tag, "{http://www.w3.org/2000/svg}path")
            self.assertEqual(path.get("fill-rule"), "nonzero")
            self.assertEqual(path.attrib["d"].count("M"), path.attrib["d"].count("Z"))
            self.assertTrue(path.attrib["d"].endswith(" Z"))
            self.assertTrue(all(len(set(ring)) >= 3 for ring in _rings(path)))
        return root, paths

    def test_ring_nested_island_and_noise(self):
        image = Image.new("L", (64, 64), 255)
        draw = ImageDraw.Draw(image)
        draw.ellipse((8, 8, 55, 55), fill=0)
        draw.ellipse((16, 16, 47, 47), fill=255)
        draw.ellipse((27, 27, 36, 36), fill=0)
        draw.point((2, 2), fill=0)
        root, paths = self._convert(image, max_layers=1, threshold=None)
        self.assertEqual(root.get("width"), "80mm")
        self.assertEqual(root.get("height"), "80mm")
        self.assertEqual(root.get("viewBox"), "0 0 48 48")
        self.assertEqual(len(paths), 1)
        areas = sorted(map(_area, _rings(paths[0])), key=abs, reverse=True)
        self.assertEqual(len(areas), 3)
        self.assertGreater(areas[0], 0)
        self.assertLess(areas[1], 0)
        self.assertGreater(areas[2], 0)

    def test_multitone_blocks_use_disjoint_ordered_paths_and_print_dimensions(self):
        image = Image.new("RGB", (60, 40), "white")
        draw = ImageDraw.Draw(image)
        for index, value in enumerate((20, 110, 210)):
            draw.rectangle((6 + index * 16, 10, 21 + index * 16, 33), fill=(value,) * 3)
        root, paths = self._convert(image, max_layers=3, target_width_mm=105.5)
        self.assertEqual(root.get("width"), "105.5mm")
        self.assertEqual(root.get("height"), "52.75mm")
        self.assertEqual(root.get("viewBox"), "0 0 48 24")
        self.assertEqual([path.get("fill") for path in paths], ["#141414", "#6e6e6e", "#d2d2d2"])
        for index, path in enumerate(paths):
            ring, = _rings(path)
            self.assertEqual(min(x for x, _ in ring), index * 16)
            self.assertEqual(max(x for x, _ in ring), (index + 1) * 16)
        _, paths = self._convert(image, max_layers=2)
        self.assertEqual(len(paths), 2)

    def test_invert_threshold_and_transparency(self):
        image = Image.new("RGBA", (40, 30), (255, 255, 255, 0))
        draw = ImageDraw.Draw(image)
        draw.rectangle((5, 5, 26, 16), fill=(175, 175, 175, 255))
        draw.rectangle((13, 9, 18, 12), fill=(255, 255, 255, 0))
        root, paths = self._convert(image, invert=True, threshold=80, max_layers=1)
        self.assertEqual(root.get("viewBox"), "0 0 22 12")
        self.assertEqual(sorted(area > 0 for area in map(_area, _rings(paths[0]))), [False, True])
        with self.assertRaisesRegex(ValueError, "no foreground"):
            photo_to_3d_svg(self.source, self.svg, threshold=79, invert=True, max_layers=1)

        # White ink on transparent paper remains present in multitone mode.
        draw.rectangle((28, 5, 33, 16), fill="white")
        _, paths = self._convert(image)
        self.assertEqual([path.get("fill") for path in paths], ["#afafaf", "#ffffff"])

    def test_diagonal_contacts_remain_separate_and_tiny_holes_survive(self):
        image = Image.new("L", (20, 20), 255)
        draw = ImageDraw.Draw(image)
        draw.rectangle((3, 3, 7, 7), fill=0)
        draw.rectangle((8, 8, 12, 12), fill=0)
        draw.point((5, 5), fill=255)
        _, paths = self._convert(image, max_layers=1, simplify_tolerance=10)
        rings = _rings(paths[0])
        self.assertEqual(sorted(area > 0 for area in map(_area, rings)), [False, True, True])
        for index, ring in enumerate(rings):
            self.assertTrue(all(set(ring).isdisjoint(other) for other in rings[index + 1:]))

    def test_simplification_reduces_contours_without_changing_size(self):
        image = Image.new("L", (120, 100), 255)
        ImageDraw.Draw(image).ellipse((10, 10, 109, 89), fill=0)
        raw, raw_paths = self._convert(image, max_layers=1, simplify_tolerance=0)
        smooth, smooth_paths = self._convert(image, max_layers=1, simplify_tolerance=1.5)
        self.assertEqual(raw.attrib, smooth.attrib)
        self.assertLess(len(_rings(smooth_paths[0])[0]), len(_rings(raw_paths[0])[0]))

    def test_blank_or_invalid_parameters_do_not_create_output(self):
        Image.new("L", (16, 16), 255).save(self.source)
        for options in ({}, {"threshold": 300}, {"max_layers": 0},
                        {"simplify_tolerance": -1}, {"target_width_mm": float("nan")}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                photo_to_3d_svg(self.source, self.svg, **options)
        self.assertFalse(self.svg.exists())

    def test_stl_is_watertight_with_ring_hole_and_dimensions(self):
        image = Image.new("L", (28, 28), 255)
        draw = ImageDraw.Draw(image)
        draw.rectangle((4, 4, 23, 23), fill=0)
        draw.rectangle((9, 9, 18, 18), fill=255)
        _, paths = self._convert(image, max_layers=1)
        stl = self.svg.with_suffix(".stl")
        try:
            from shapely import constrained_delaunay_triangles  # noqa: F401
        except ImportError:
            with self.assertRaisesRegex(ImportError, "Shapely 2.1"):
                photo_to_3d_stl(self.source, stl)
            self.assertFalse(stl.exists())
            return
        self.assertEqual(photo_to_3d_stl(self.source, stl, extrusion_height_mm=3), stl)
        data = stl.read_bytes()
        count, = struct.unpack_from("<I", data, 80)
        self.assertEqual(len(data), 84 + 50 * count)
        edges = Counter()
        vertices = set()
        top_area = 0
        for facet in struct.iter_unpack("<12fH", data[84:]):
            triangle = [facet[i:i + 3] for i in (3, 6, 9)]
            vertices.update(triangle)
            for a, b in zip(triangle, triangle[1:] + triangle[:1]):
                edges[a, b] += 1
            if all(z == 3 for _, _, z in triangle):
                top_area += _area([point[:2] for point in triangle])
        self.assertTrue(all(count == edges[b, a] == 1 for (a, b), count in edges.items()))
        self.assertEqual(len(vertices) - len(edges) // 2 + count, 0)
        self.assertEqual([(min(axis), max(axis)) for axis in zip(*vertices)], [(0, 80), (0, 80), (0, 3)])
        self.assertAlmostEqual(top_area, 16 * sum(map(_area, _rings(paths[0]))))


if __name__ == "__main__":
    unittest.main()
