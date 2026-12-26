import json
from io import BytesIO
from zipfile import ZipFile
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import trimesh
from checked_planning import select_tools
from mesh_repair import inspect_mesh, inspect_or_repair
from orchestrator import UtilityRouting
from relay import Relay
from tests.test_access import ScriptedStudio


def box():
    return trimesh.creation.box(extents=(4, 5, 6))


def missing_triangle():
    shape = box()
    mask = shape.faces[:, 0] >= 0
    mask[0] = False
    shape.update_faces(mask)
    return shape.export(file_type="stl")


class MeshRepairTests(TestCase):
    def test_stl_inspection_and_bounded_repair_verify_geometry(self):
        raw = missing_triangle()
        report, output = inspect_or_repair(raw, ".stl")
        self.assertIn("4.000 × 5.000 × 6.000 mm", report)
        self.assertIn("3 boundary edges", report)
        self.assertIn("Closed boundary loops: 1", report)
        self.assertIsNone(output)
        revised, output = inspect_or_repair(raw, ".stl", repair=True)
        self.assertIn("After: Bounds: 4.000 × 5.000 × 6.000 mm", revised)
        self.assertIn("0 boundary edges", revised.split("After:")[1])
        self.assertTrue(trimesh.load_mesh(BytesIO(output), file_type="stl").is_volume)

    def test_three_mf_dimensions_include_instanced_geometry(self):
        scene = trimesh.Scene()
        scene.add_geometry(box(), geom_name="first")
        transform = trimesh.transformations.translation_matrix((10, 0, 0))
        scene.add_geometry(box(), geom_name="second", transform=transform)
        source = scene.export(file_type="3mf")
        report, output = inspect_or_repair(source, ".3mf", repair=True)
        self.assertIn("14.000 × 5.000 × 6.000 mm", report)
        self.assertIn("24 triangles", report)
        self.assertIsInstance(output, bytes)

    def test_component_cycles_stop_before_the_mesh_loader(self):
        model = b"""<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
        <resources><object id="1"><components><component objectid="2"/></components></object>
        <object id="2"><components><component objectid="1"/></components></object></resources>
        <build><item objectid="1"/></build></model>"""
        stream = BytesIO()
        with ZipFile(stream, "w") as archive:
            archive.writestr("3D/3dmodel.model", model)
        with mock.patch("trimesh.load_scene") as load:
            with self.assertRaisesRegex(ValueError, "cycle"):
                inspect_or_repair(stream.getvalue(), ".3mf")
            load.assert_not_called()

    def test_repair_does_not_publish_unverified_geometry(self):
        # Three triangles share one edge; simple hole filling cannot resolve this.
        mesh = trimesh.Trimesh(vertices=[[0,0,0],[1,0,0],[0,1,0],[0,0,1],[0,-1,0]],
                               faces=[[0,1,2],[1,0,3],[0,1,4]], process=False)
        raw = mesh.export(file_type="stl")
        self.assertIn("1 non-manifold edges", inspect_or_repair(raw, ".stl")[0])
        with self.assertRaisesRegex(ValueError, "mesh still has"):
            inspect_or_repair(raw, ".stl", repair=True)

    def test_print_studio_checks_cad_topology_build_bounds_and_tpu_route(self):
        from bambu_print_studio import preflight
        from stl_cad_generator import generate_part

        folder = self.enterContext(TemporaryDirectory())
        with mock.patch("stl_cad_generator._find_openscad", return_value=None):
            cad = generate_part(folder, "box", width=257, depth=8, height=12)
        report = cad.print_preflight(material="TPU 95A", feed_route="ams")
        self.assertEqual(report["geometry"]["dimensions"], [257, 8, 12])
        self.assertTrue(report["geometry"]["watertight"])
        self.assertAlmostEqual(report["geometry"]["volume_mm3"], 257 * 8 * 12)
        self.assertEqual([issue["code"] for issue in report["issues"]], ["p1s_build_volume", "tpu_in_ams"])

        studio = preflight(cad.stl_path, material="TPU 95A", feed_route="external")
        self.assertFalse(studio["can_start"])
        self.assertEqual([issue["code"] for issue in studio["summary"]["mesh_preflight"]["issues"]],
                         ["p1s_build_volume"])

    def test_auto_repairs_an_attachment_in_personal_and_keeps_the_original(self):
        folder = self.enterContext(TemporaryDirectory())
        relay = Relay(folder, ScriptedStudio())
        self.addCleanup(relay.close)
        owner = relay.auth("desktop", relay.login("desktop", relay.pin)["token"])
        relay.persist("model", "synthetic")
        raw = missing_triangle()
        name = relay.upload("fixture.stl", raw, "owner")
        prompt = "Close the missing face and tell me if this will work on my P1S with 95A TPU through the original AMS."
        reply = json.dumps(dict(t="mesh_repair", a={"file": name, "action": "repair",
                                                    "material": "95A TPU", "feed_route": "ams"}))

        def classify(rules, inputs, schema):
            self.assertEqual(inputs["request"], prompt)
            self.assertIn("exporting 3MF by default", rules)
            return reply

        def route_mesh(core, model, message, context, names, stopped):
            steps, continued = select_tools(message, context, classify, route_pass=1, names=names)
            return UtilityRouting(steps, continued=continued)

        with mock.patch("orchestrator._utility_steps", side_effect=route_mesh) as route:
            ticket = relay.dispatch("submit", dict(mode="chat", autoRoute=True, files=[name], prompt=prompt),
                                    "desktop", owner)
        self.assertIn("mesh_repair", route.call_args.args[4])
        self.assertTrue(relay.process_one())
        row = relay.job(ticket["id"])
        self.assertEqual(row["state"], "done", row["error"])
        self.assertIn("After", row["answer"])
        self.assertIn("external rear spool", row["answer"])
        self.assertIn("fit the P1S bounds", row["answer"])
        self.assertEqual(row["output"], "fixture_repaired.3mf")
        self.assertEqual(relay.desk.read(name), raw)
        repaired = relay.desk.read(row["output"])
        geometry = inspect_mesh(repaired, ".3mf")
        self.assertTrue(geometry["volumes"])
        self.assertEqual(geometry["boundary"], 0)
        self.assertAlmostEqual(geometry["volume_mm3"], 120)
