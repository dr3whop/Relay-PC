from io import BytesIO
from zipfile import ZipFile
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import trimesh
from mesh_repair import inspect_or_repair
from orchestrator import UtilityRouting
from relay import Relay
from test_access import ScriptedStudio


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

    def test_auto_repairs_an_attachment_in_personal_and_keeps_the_original(self):
        folder = self.enterContext(TemporaryDirectory())
        relay = Relay(folder, ScriptedStudio())
        self.addCleanup(relay.close)
        owner = relay.auth("desktop", relay.login("desktop", relay.pin)["token"])
        relay.persist("model", "synthetic")
        raw = missing_triangle()
        name = relay.upload("fixture.stl", raw, "owner")
        selection = UtilityRouting((dict(tool="mesh_repair", arguments={"file": name, "action": "repair"}),))
        with mock.patch("orchestrator._utility_steps", return_value=selection) as route:
            ticket = relay.dispatch("submit", dict(mode="chat", autoRoute=True, files=[name],
                                    prompt="Please patch the hole in this mesh and give me a new STL copy."),
                                    "desktop", owner)
        self.assertIn("mesh_repair", route.call_args.args[4])
        self.assertTrue(relay.process_one())
        row = relay.job(ticket["id"])
        self.assertEqual(row["state"], "done", row["error"])
        self.assertIn("After", row["answer"])
        self.assertEqual(relay.desk.read(name), raw)
        repaired = relay.desk.read(row["output"])
        self.assertTrue(trimesh.load_mesh(BytesIO(repaired), file_type="stl").is_volume)
