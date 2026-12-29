"""Verify real model previews and workspace permissions without a printer."""
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from starlette.testclient import TestClient
import trimesh

import bambu_print_studio
import relay


def sample_stl(extents=(35, 22, 12)):
    return trimesh.creation.box(extents=extents).export(file_type="stl")


def sample_3mf():
    box = trimesh.creation.box(extents=(35, 22, 12))
    model = trimesh.Scene()
    model.add_geometry(box, geom_name="first")
    model.add_geometry(box, geom_name="second",
                       transform=trimesh.transformations.translation_matrix((48, 0, 0)))
    result = BytesIO(model.export(file_type="3mf"))
    with ZipFile(result, "a") as archive:
        archive.writestr("Metadata/project_settings.config",
                         json.dumps({"filament_type": ["TPU", "PLA"], "filament_colour": ["#A0BC20", "#146754"],
                                     "filament_settings_id": ["95A TPU", "Basic PLA"]}))
        archive.writestr(bambu_print_studio._STUDIO, json.dumps({"ams_mapping": {"1": 3, "2": "external"}}))
    return result.getvalue()


class VisualStudioTests(TestCase):
    def test_stl_report_contains_plate_fit_and_real_geometry(self):
        for size, fits in ((35, True), (257, False)):
            report = bambu_print_studio.visual_preview(sample_stl((size, 22, 12)), ".stl")
            self.assertEqual(report["dimensions"], [size, 22, 12])
            self.assertEqual(report["fits"], fits)
            self.assertEqual(report["buildVolume"], 256)
            self.assertEqual(report["overhangPercent"], 0)
            self.assertTrue(report["orientationVerified"])
            self.assertEqual(report["triangleCount"], 12)
            self.assertTrue(all(len(row) == 9 for row in report["triangles"]))

    def test_3mf_instances_profiles_and_ams_assignments(self):
        report = bambu_print_studio.visual_preview(sample_3mf(), ".3mf")
        self.assertEqual(report["dimensions"], [83, 22, 12])
        self.assertEqual(report["triangleCount"], 24)
        self.assertEqual([(row["color"], row["slot"], row["isTpu95a"]) for row in report["filaments"]],
                         [("#A0BC20", 3, True), ("#146754", "external", False)])

    def test_sampling_bounds_preview_without_changing_risk_measurement(self):
        model = trimesh.creation.icosphere(subdivisions=5, radius=10)
        report = bambu_print_studio.visual_preview(model.export(file_type="stl"), ".stl")
        self.assertEqual(report["triangleCount"], 20480)
        self.assertEqual(len(report["triangles"]), 3200)
        self.assertGreater(report["overhangPercent"], 0)

    def test_paired_http_preview_cannot_read_the_pc_model(self):
        with TemporaryDirectory() as folder:
            core = relay.Relay(Path(folder))
            try:
                with TestClient(relay.make_app(core), base_url=relay.LOCAL, client=("127.0.0.1", 5000)) as client:
                    pc = {"X-Relay": "1", "Origin": relay.LOCAL}
                    pc["Authorization"] = "Bearer " + client.post("/api/login", headers=pc, json={"code": core.pin}).json()["token"]
                    origin = "https://mesh-preview.fixture.ts.net"
                    phone = {"X-Relay": "1", "Origin": origin, "Tailscale-User-Login": "fixture@example.test"}
                    code = client.post("/api/pair", headers=pc, json={"origin": origin}).json()["code"]
                    phone["Authorization"] = "Bearer " + client.post("/api/login", headers=phone, json={"code": code}).json()["token"]
                    for identity, name in ((pc, "Owner.stl"), (phone, "Mobile.stl")):
                        headers = identity | {"Content-Type": "application/octet-stream"}
                        stored = client.post("/api/upload", headers=headers, params={"name": name}, content=sample_stl())
                        self.assertEqual(stored.status_code, 200, stored.text)
                    response = client.post("/api/mesh-preview", headers=phone, json={"name": "Owner.stl"})
                    self.assertEqual(response.status_code, 400)
                    response = client.post("/api/mesh-preview", headers=phone, json={"name": "Mobile.stl"})
                    self.assertEqual(response.json()["dimensions"], [35, 22, 12])
            finally:
                core.close()
