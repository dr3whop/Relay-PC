import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import textwrap
import unittest
import zipfile

from slicer_inspector import inspect_slicer_file


class SlicerInspectorTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def gcode(self, snippet):
        path = self.root / "test.GCODE"
        path.write_text(textwrap.dedent(snippet).lstrip(), encoding="utf-8-sig")
        return path

    def archive(self, members):
        fixture = io.BytesIO()
        with zipfile.ZipFile(fixture, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, data in members.items():
                archive.writestr(name, data)
        path = self.root / "print.gcode.3mf"
        path.write_bytes(fixture.getvalue())
        return path

    def codes(self, report):
        return {warning["code"] for warning in report["warnings"]}

    def test_gcode_settings_and_physical_ams_mapping(self):
        path = self.gcode("""
            ; BambuStudio 02.00.00.00
            ; model printing time: 1h 2m 3s; total estimated time: 1h 5m 3s
            ; filament used [mm] = 1000, 0, 525
            ; filament used [g] = 3.2, 0, 1.5
            ; filament_type = PLA;TPU;PETG
            ; filament_colour = #ff0000;#000000;#00aabbff
            ; printer_model = C12
            ; nozzle_diameter = 0.4
            ; layer_height = 0.2
            ; nozzle_temperature = 210,230,250
            ; curr_bed_type = Textured PEI Plate
            ; textured_plate_temp = 55,40,70
            ; enable_prime_tower = 1
        """)
        report = inspect_slicer_file(path, ams_mapping={1: 4, 3: 2})
        self.assertEqual(report["file_name"], "test.GCODE")
        self.assertEqual(report["format"], "gcode")
        self.assertTrue(report["is_sliced"])
        self.assertEqual(report["estimated_time_seconds"], 3903)
        self.assertEqual(report["filament_weight_g"], 4.7)
        self.assertEqual(report["filament_length_m"], 1.525)
        self.assertEqual(report["nozzle_diameter_mm"], 0.4)
        self.assertEqual(report["layer_height_mm"], 0.2)
        self.assertEqual(report["nozzle_temperature_c"], [210, 230, 250])
        self.assertEqual(report["bed_temperature_c"], [55, 40, 70])
        self.assertEqual(
            [(row["filament_id"], row["ams_slot"], row["material"], row["color"])
             for row in report["ams_slots"]],
            [(1, 4, "PLA", "#FF0000"), (3, 2, "PETG", "#00AABB")],
        )
        self.assertEqual(report["warnings"], [])
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_compact_bambu_vectors_align_with_sparse_tool_selections(self):
        path = self.gcode("""
            ; filament_type = PLA;TPU;PETG
            ; total filament weight [g] : 12, 19
            ; total filament length [mm] : 3000, 4000
            M620 S2A
            T2
            T0
            T255
            M620 S255A
            ; nozzle_diameter = 0.4
            ; FEATURE: Prime tower
        """)
        report = inspect_slicer_file(path)
        self.assertEqual([(row["filament_id"], row["weight_g"]) for row in report["filaments"]],
                         [(1, 12), (3, 19)])
        self.assertEqual(report["filament_length_m"], 7)
        self.assertEqual(report["ams_slots"], [])
        self.assertTrue(report["plates"][0]["prime_tower_enabled"])
        self.assertEqual(report["warnings"], [])

    def test_compact_ambiguous_usage_preserves_totals(self):
        path = self.gcode("""
            ; filament_type = PLA;PETG;TPU
            ; total filament weight [g] : 12,19
            ; total filament length [mm] : 3000,4000
            ; enable_prime_tower = 0
        """)
        report = inspect_slicer_file(path)
        self.assertEqual(report["filament_weight_g"], 31)
        self.assertEqual(report["filament_length_m"], 7)
        self.assertEqual(report["filaments"], [])
        self.assertIn("prime_tower_disabled", self.codes(report))

    def test_commands_supply_temperatures_and_flag_later_high_setpoints(self):
        path = self.gcode("""
            M104 S0
            M109R210
            M140 S55 ; cooling later
            M140 S0
            ; M104 S500
            M104 S250 ; S700
            M190 R105
            M104 S301
        """)
        report = inspect_slicer_file(path)
        self.assertEqual(report["nozzle_temperature_c"], 210)
        self.assertEqual(report["bed_temperature_c"], 55)
        self.assertEqual(self.codes(report), {"nozzle_unknown", "nozzle_temperature_exceeds_limit",
                                              "bed_temperature_exceeds_limit"})

    def test_safety_checks_on_known_ams_tpu_and_disabled_tower(self):
        path = self.gcode("""
            ; printer_model = Bambu Lab A1
            ; nozzle_diameter = 0.6
            ; nozzle_temperature = 300
            ; bed_temperature = 100
            ; filament_type = TPU;PLA
            ; filament_settings_id = "Bambu TPU 95A HF @BBL P1S";"Bambu PLA Basic @BBL P1S"
            ; total filament weight [g] = 8,12
            ; enable_prime_tower = false
        """)
        report = inspect_slicer_file(path, ams_mapping={1: 2, 2: 4})
        self.assertEqual(self.codes(report), {"nozzle_mismatch", "printer_mismatch",
                                              "tpu_in_ams", "prime_tower_disabled"})
        tpu_warning = next(warning for warning in report["warnings"] if warning["code"] == "tpu_in_ams")
        self.assertEqual((tpu_warning["plate"], tpu_warning["filament_id"], tpu_warning["ams_slot"]), (1, 1, 2))
        self.assertIn("tpu_route_unknown", self.codes(inspect_slicer_file(path)))
        external = inspect_slicer_file(path, ams_mapping={1: "external", 2: 4})
        self.assertEqual(external["filaments"][0]["feed_route"], "external")
        self.assertNotIn("tpu_in_ams", self.codes(external))
        self.assertNotIn("tpu_route_unknown", self.codes(external))

    def test_tpu_for_ams_and_unknown_tower(self):
        path = self.gcode("""
            ; filament_type = TPU;PLA
            ; filament_settings_id = Bambu TPU for AMS;Generic PLA
            ; filament used [g] = 12,15
            ; nozzle_diameter = 0.4
        """)
        report = inspect_slicer_file(path, ams_mapping={1: 1, 2: 2})
        self.assertEqual(self.codes(report), {"prime_tower_unknown"})

    def test_3mf_merges_xml_project_settings_and_embedded_gcode(self):
        path = self.archive({
            "Metadata/project_settings.config": json.dumps({
                "printer_model": "Bambu Lab P1S",
                "filament_type": ["PLA", "PETG", "TPU"],
                "filament_colour": ["#FF0000", "#222222", "#00FF00"],
                "layer_height": "0.2",
                "nozzle_diameter": ["0.4"],
                "nozzle_temperature": ["205", "240", "225"],
                "curr_bed_type": "Textured PEI Plate",
                "textured_plate_temp": ["55", "70", "45"],
                "enable_prime_tower": "0",
            }),
            "Metadata/slice_info.config": '''
                <config xmlns="urn:bambu">
                  <plate>
                    <metadata key="index" value="1"/>
                    <metadata key="prediction" value="1:02:03"/>
                    <metadata key="weight" value="33.3"/>
                    <filament id="3" type="TPU" color="#ABCDEF" used_g="13.3"/>
                    <filament id="1" used_m="6" used_g="20"/>
                  </plate>
                  <plate index="2" prediction="600">
                    <filament id="2" used_m="2" used_g="8"/>
                  </plate>
                </config>''',
            "Metadata/model_settings.config": '''
                <config><plate><metadata key="plater_id" value="1"/>
                <metadata key="gcode_file" value="Metadata/custom.gcode"/></plate></config>''',
            "Metadata/custom.gcode": """
                ; total filament length [mm] : 6000, 3500
                ; model printing time: 1h; total estimated time: 1h 10m
                ; layer_height = 0.16
                ; FEATURE: Prime tower
                T2
                T0
            """,
        })
        report = inspect_slicer_file(path, ams_mapping={1: 1, 2: 3, 3: "external"})
        self.assertEqual([plate["plate"] for plate in report["plates"]], [1, 2])
        self.assertEqual(report["estimated_time_seconds"], 4800)
        self.assertEqual(report["filament_weight_g"], 41.3)
        self.assertEqual(report["filament_length_m"], 11.5)
        self.assertIsNone(report["layer_height_mm"])
        self.assertEqual([plate["layer_height_mm"] for plate in report["plates"]], [0.16, 0.2])
        self.assertEqual(report["nozzle_temperature_c"], [205, 240, 225])
        self.assertEqual(report["bed_temperature_c"], [55, 70, 45])
        self.assertEqual(report["filaments"][1]["color"], "#ABCDEF")
        self.assertEqual(report["filaments"][1]["length_m"], 3.5)
        self.assertEqual(report["filaments"][2]["material"], "PETG")
        self.assertTrue(report["plates"][0]["prime_tower_enabled"])
        self.assertEqual(report["warnings"], [])

    def test_3mf_aggregate_totals_require_all_plate_estimates(self):
        path = self.archive({
            "Metadata/plate_1.gcode": "; total filament weight [g] = 3\n; total filament used [m] = 2",
            "Metadata/plate_2.gcode": "; total filament weight [g] = 4\n; nozzle_diameter = 0.4",
        })
        report = inspect_slicer_file(path)
        self.assertEqual(report["filament_weight_g"], 7)
        self.assertIsNone(report["filament_length_m"])
        self.assertEqual(report["filaments"][0]["weight_g"], 7)
        self.assertIsNone(report["filaments"][0]["length_m"])
        self.assertEqual([warning["plate"] for warning in report["warnings"]], [1])

    def test_unsliced_3mf_exposes_settings(self):
        path = self.archive({
            "3D/3dmodel.model": "<model/>",
            "Metadata/project_settings.config": '{"nozzle_diameter":["0.4"], "layer_height":"0.28"}',
        })
        report = inspect_slicer_file(path)
        self.assertFalse(report["is_sliced"])
        self.assertEqual(report["plates"], [])
        self.assertEqual(report["nozzle_diameter_mm"], 0.4)
        self.assertIsNone(report["filament_weight_g"])
        self.assertEqual(self.codes(report), {"unsliced_project"})

    def test_malformed_metadata_and_unrecognized_archives(self):
        cases = [
            ({"Metadata/slice_info.config": "<config>"}, "Invalid slice_info"),
            ({"Metadata/slice_info.config": '<!DOCTYPE a [<!ENTITY b "text">]><a>&b;</a>'}, "DTD"),
            ({"Metadata/project_settings.config": "[]"}, "JSON settings object"),
            ({"notes.txt": "not a print file"}, "no recognizable"),
        ]
        for members, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                inspect_slicer_file(self.archive(members))
        path = self.root / "bad.3mf"
        path.write_bytes(b"invalid zip data")
        with self.assertRaisesRegex(ValueError, "Cannot read"):
            inspect_slicer_file(path)

    def test_nonfinite_and_missing_estimates_remain_null(self):
        report = inspect_slicer_file(self.gcode("""
            ; filament used [g] = NaN, -1
            ; filament used [mm] = inf, 500
            ; estimated printing time (normal mode) = unknown
            ; nozzle_diameter = NaN
            ; filament_type = PLA;PETG
        """))
        self.assertIsNone(report["filament_weight_g"])
        self.assertIsNone(report["filament_length_m"])
        self.assertIsNone(report["estimated_time_seconds"])
        self.assertIsNone(report["nozzle_diameter_mm"])
        self.assertEqual(report["filaments"][0]["filament_id"], 2)
        self.assertEqual(report["filaments"][0]["length_m"], 0.5)
        json.dumps(report, allow_nan=False)

    def test_first_layer_limits_use_only_selected_bed_type(self):
        report = inspect_slicer_file(self.gcode("""
            ; nozzle_diameter = 0.4
            ; nozzle_temperature = 230
            ; nozzle_temperature_initial_layer = 305
            ; curr_bed_type = Textured PEI Plate
            ; hot_plate_temp_initial_layer = 120
            ; textured_plate_temp_initial_layer = 75
        """))
        self.assertEqual(self.codes(report), {"nozzle_temperature_exceeds_limit"})
        self.assertEqual(report["bed_temperature_c"], 75)

    def test_invalid_mapping_and_unsupported_extension(self):
        path = self.gcode("; nozzle_diameter = 0.4\n")
        for mapping in ({0: 1}, {1: 5}, {1: True}, {True: 1}, {1: "2"}, {1: "unknown"}):
            with self.subTest(mapping=mapping), self.assertRaisesRegex(ValueError, "Map one-based"):
                inspect_slicer_file(path, ams_mapping=mapping)
        with self.assertRaisesRegex(ValueError, "Choose a"):
            inspect_slicer_file(self.root / "test.stl")

    def test_cli_json_and_input_error(self):
        path = self.gcode("; filament_type = PLA\n; total filament weight [g] = 4")
        script = Path(__file__).resolve().parents[1] / "slicer_inspector.py"
        result = subprocess.run([sys.executable, str(script), str(path), "--map", "1=2"],
                                capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout)["ams_slots"][0]["ams_slot"], 2)
        bad = subprocess.run([sys.executable, str(script), str(path), "--map", "1=0"],
                             capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)
        self.assertIn("FILAMENT=SLOT", bad.stderr)
        self.assertEqual(bad.stdout, "")


if __name__ == "__main__":
    unittest.main()
