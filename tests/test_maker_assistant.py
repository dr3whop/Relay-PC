from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from maker_assistant import (
    estimate_print_cost,
    format_print_summary,
    handle_maker_request,
    parse_print_summary,
)


class MakerAssistantTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.workspace = Path(workspace.name)
        self.root = self.workspace / "prints"
        self.root.mkdir()

    def archive(self, name="job.3mf", **members):
        buffer = BytesIO()
        with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
            for entry, content in members.items():
                archive.writestr(entry, content)
        path = self.root / name
        path.write_bytes(buffer.getvalue())
        return path

    def gcode(self, content, name="job.gcode"):
        path = self.root / name
        path.write_bytes(content.encode("utf-8"))
        return path

    def parse(self, path):
        return parse_print_summary(path, allowed_dirs=[self.root])

    def test_bambu_sliced_3mf_reads_xml_json_and_embedded_header(self):
        path = self.archive(**{
            "Metadata/slice_info.config": """
                <config>
                  <plate>
                    <metadata key="index" value="1"/>
                    <metadata key="printer_model_id" value="BL-P001"/>
                    <metadata key="nozzle_diameters" value="0.4"/>
                    <metadata key="support_used" value="false"/>
                    <metadata key="prediction" value="4567"/>
                    <metadata key="weight" value="40.50"/>
                    <filament id="1" type="PLA" color="#ff0011" used_m="10" used_g="30"/>
                    <filament id="3" type="PETG" color="#0022ff" used_m="3.1" used_g="10.5"/>
                  </plate>
                </config>""",
            "Metadata/model_settings.config": """
                <config><plate><metadata key="plater_id" value="1"/>
                  <metadata key="gcode_file" value="Metadata/custom.gcode"/>
                  <metadata key="layer_height" value="0.18"/>
                </plate></config>""",
            "Metadata/project_settings.config": json.dumps({
                "printer_model": "Bambu Lab X1 Carbon", "nozzle_diameter": ["0.6"],
                "layer_height": "0.2", "sparse_infill_density": "15%", "enable_support": "1",
                "curr_bed_type": "Textured PEI Plate", "textured_plate_temp": ["55"],
                "nozzle_temperature": ["220", "0", "250"],
            }),
            "Metadata/custom.gcode": "; sparse_infill_density = 20%\n; total estimated time: 1m 5s\n",
        })
        summary = self.parse(path)
        self.assertTrue(summary["is_sliced"])
        self.assertEqual(len(summary["plates"]), 1)
        self.assertEqual(summary["printer_model"], "BL-P001")
        self.assertEqual(summary["nozzle_diameter_mm"], .4)
        self.assertEqual(summary["layer_height_mm"], .18)
        self.assertEqual(summary["infill_percent"], 20)
        self.assertFalse(summary["support_enabled"])
        self.assertEqual(summary["bed_temperature_c"], 55)
        self.assertEqual(summary["nozzle_temperature_c"], [220, 0, 250])
        self.assertEqual(summary["estimated_time"], "1h 16m 7s")
        self.assertEqual(summary["estimated_time_seconds"], 4567)
        self.assertEqual(summary["filament_weight_g"], 40.5)
        self.assertAlmostEqual(summary["filament_length_m"], 13.1)
        self.assertEqual(summary["ams_slots"], [
            {"slot": 1, "material": "PLA", "color": "#FF0011", "weight_g": 30, "length_m": 10},
            {"slot": 3, "material": "PETG", "color": "#0022FF", "weight_g": 10.5, "length_m": 3.1},
        ])
        self.assertEqual(estimate_print_cost(summary, 24, {"petg": 30}), 1.03)
        self.assertEqual(json.loads(json.dumps(summary)), summary)

    def test_orca_3mf_multiple_plates_and_conflicting_settings(self):
        path = self.archive(**{
            "Metadata/project_settings.config": json.dumps({
                "printer_model": "Orca test printer", "nozzle_diameter": ["0.4", "0.6"],
                "filament_type": ["TPU"], "filament_colour": ["ccee0099"],
            }),
            "Metadata/slice_info.config": """
                <config xmlns="urn:sample"><plate>
                  <metadata key="index" value="2"/>
                  <metadata key="prediction" value="1d 2h 3m 4s"/>
                  <filament id="1" used_m="3" used_g="10"/>
                </plate></config>""",
            "Metadata/plate_2.gcode": "; layer_height = 0.2\n; support_material = 1\n",
            "Metadata/plate_4.gcode": (
                "; estimated printing time (normal mode) = 02:10\n"
                "; layer_height = 0.3\n; support_material = 0\n"
                "; filament used [mm] = 1500\n; filament used [g] = 5\n"
            ),
        })
        summary = self.parse(path)
        self.assertEqual([p["plate"] for p in summary["plates"]], [2, 4])
        self.assertEqual(summary["estimated_time"], "1d 2h 5m 14s")
        self.assertEqual(summary["estimated_time_seconds"], 93914)
        self.assertEqual(summary["filament_weight_g"], 15)
        self.assertEqual(summary["filament_length_m"], 4.5)
        self.assertEqual(summary["layer_height_mm"], None)
        self.assertEqual(summary["nozzle_diameter_mm"], [0.4, 0.6])
        self.assertEqual(summary["ams_slots"], [
            {"slot": 1, "material": "TPU", "color": "#CCEE00", "weight_g": 15, "length_m": 4.5},
        ])
        self.assertEqual([p["support_enabled"] for p in summary["plates"]], [True, False])
        self.assertIn("### Plate 4", format_print_summary(summary))

    def test_unsliced_3mf_returns_settings_and_clear_message(self):
        path = self.archive(**{
            "3D/3dmodel.model": "<model/>",
            "Metadata/model_settings.config": '<config><plate plater_id="1"/></config>',
            "Metadata/slice_info.config": '<config><plate index="1"/></config>',
            "Metadata/project_settings.config": '{"printer_model":"Bambu Lab A1","layer_height":"0.2"}',
        })
        reply = handle_maker_request(path, allowed_dirs=self.root, markdown=False)
        self.assertTrue(reply["ok"])
        summary = reply["summary"]
        self.assertFalse(summary["is_sliced"])
        self.assertEqual(summary["printer_model"], "Bambu Lab A1")
        self.assertIsNone(summary["filament_weight_g"])
        self.assertIsNone(estimate_print_cost(summary))
        self.assertEqual(summary["plates"], [])
        self.assertIn("unsliced", reply["message"])
        self.assertIn("Slice it", reply["message"])

    def test_bambu_gcode_uses_compact_vectors_and_combined_time(self):
        path = self.gcode(
            "; model printing time: 12m 15s; total estimated time: 13m 25s\n"
            "; total filament length [mm] : 2500,4300\n"
            "; total filament weight [g] : 7.5,12.5\n"
            "; printer_model = Bambu Lab A1\n; filament_type = PLA;PETG\n"
            "; filament_colour = #ffffff;#001abc\n"
            "; nozzle_diameter = 0.4\n; layer_height = 0.16\n; sparse_infill_density = 17%\n"
            "; enable_support = true\n; curr_bed_type = Textured PEI Plate\n"
            "; textured_plate_temp = 55,75\n; nozzle_temperature = 220,245\n"
        )
        summary = self.parse(path)
        self.assertEqual(summary["printer_model"], "Bambu Lab A1")
        self.assertEqual(summary["estimated_time_seconds"], 805)
        self.assertEqual(summary["filament_length_m"], 6.8)
        self.assertEqual(summary["filament_weight_g"], 20)
        self.assertEqual(summary["bed_temperature_c"], [55, 75])
        self.assertEqual(summary["nozzle_temperature_c"], [220, 245])
        self.assertEqual([slot["material"] for slot in summary["ams_slots"]], ["PLA", "PETG"])
        self.assertEqual([slot["weight_g"] for slot in summary["ams_slots"]], [7.5, 12.5])
        self.assertEqual([slot["color"] for slot in summary["ams_slots"]], ["#FFFFFF", "#001ABC"])

    def test_compact_vectors_do_not_guess_sparse_slot_numbers(self):
        path = self.gcode(
            "; total filament length [mm] : 1800\n; total filament weight [g] : 5.2\n"
            "; filament_type = PLA;PETG;TPU\n; filament_colour = #ffffff;#001abc;#010101\n"
        )
        summary = self.parse(path)
        self.assertEqual(summary["filament_weight_g"], 5.2)
        self.assertEqual(summary["filament_length_m"], 1.8)
        self.assertEqual(summary["ams_slots"], [])

    def test_3mf_uses_xml_slot_ids_to_align_compact_gcode_usage(self):
        path = self.archive(**{
            "Metadata/slice_info.config": """
                <config><plate index="1"><filament id="4" type="TPU"/>
                                      <filament id="2" type="PETG"/></plate></config>""",
            "Metadata/plate_1.gcode": (
                "; total filament weight [g] : 10,15\n; total filament length [mm] : 3300,4800\n"
            ),
        })
        summary = self.parse(path)
        self.assertEqual([slot["slot"] for slot in summary["ams_slots"]], [2, 4])
        self.assertEqual([slot["weight_g"] for slot in summary["ams_slots"]], [10, 15])
        self.assertEqual([slot["length_m"] for slot in summary["ams_slots"]], [3.3, 4.8])

    def test_standalone_footer_preserves_sparse_tool_ids(self):
        path = self.gcode(
            "M140 S65\nM104 S234\n"
            + "G1 X0 Y1 E0.05\n" * 200_000
            + "M104 S0\nM140 S0\n"
            "; estimated printing time (normal mode) = 42s\n"
            "; filament used [mm] = 2300,0,700\n; filament used [g] = 8,0,2\n"
            "; filament_type = PETG;PLA;TPU\n; filament_color = #123456;#ffffff;#654321\n"
        )
        summary = self.parse(path)
        self.assertEqual(summary["estimated_time"], "42s")
        self.assertEqual(summary["bed_temperature_c"], 65)
        self.assertEqual(summary["nozzle_temperature_c"], 234)
        self.assertEqual(summary["filament_length_m"], 3)
        self.assertEqual([slot["slot"] for slot in summary["ams_slots"]], [1, 3])

    def test_missing_metadata_does_not_invent_usage_or_cost(self):
        summary = self.parse(self.gcode("G28\n; layer_height = malformed\n; total filament weight [g] : nan\n"))
        self.assertIsNone(summary["layer_height_mm"])
        self.assertIsNone(summary["support_enabled"])
        self.assertIsNone(summary["estimated_time"])
        self.assertIsNone(summary["filament_weight_g"])
        self.assertIsNone(estimate_print_cost(summary))

    def test_incomplete_plate_total_keeps_project_estimate_unknown(self):
        summary = self.parse(self.archive(**{
            "Metadata/plate_1.gcode": "; TIME: 600\n; total filament weight [g] : 20\n",
            "Metadata/plate_2.gcode": "; TIME: 30\n",
        }))
        self.assertEqual(summary["estimated_time_seconds"], 630)
        self.assertEqual(summary["plates"][0]["filament_weight_g"], 20)
        self.assertIsNone(summary["filament_weight_g"])
        self.assertIsNone(estimate_print_cost(summary))

    def test_cost_uses_default_for_unassigned_grams_and_validates_rates(self):
        summary = {"filament_weight_g": 100, "ams_slots": [
            {"material": "PETG", "weight_g": 40},
            {"material": "TPU", "weight_g": None},
        ]}
        self.assertEqual(estimate_print_cost(summary), 2)
        self.assertEqual(estimate_print_cost(summary, 20, {"PETG": 35}), 2.6)
        self.assertEqual(estimate_print_cost(summary, 0), 0)
        for rate in (-1, float("inf"), None, True):
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                estimate_print_cost(summary, material_rates={"TPU": rate})

    def test_request_formats_markdown_or_plain_text_and_handles_errors(self):
        path = self.gcode(
            "; printer_model = Test [Printer]\n; total filament weight [g] : 50\n"
            "; filament_type = PLA\n; filament_colour = #123456\n",
            name="test print.gcode",
        )
        reply = handle_maker_request(f'Summarize "{path.name}"?', allowed_dirs=self.root)
        self.assertTrue(reply["ok"])
        self.assertIn("## Print summary", reply["message"])
        self.assertIn(r"Test \[Printer\]", reply["message"])
        self.assertIn("**Slot 1:**", reply["message"])
        self.assertIn("$1.00", reply["message"])
        plain = handle_maker_request(path, allowed_dirs=self.root, markdown=False, price_per_kg=30)["message"]
        self.assertIn("Printer: Test [Printer]", plain)
        self.assertIn("Slot 1: PLA", plain)
        self.assertIn("$1.50", plain)
        error = handle_maker_request("missing.gcode", allowed_dirs=self.root)
        self.assertFalse(error["ok"])
        self.assertIsNone(error["summary"])
        self.assertIn("not found", error["message"])

    def test_allowed_directories_block_traversal_and_allow_multiple_roots(self):
        outside = self.workspace / "outside.GCODE"
        outside.write_text("; TIME: 120\n", encoding="utf-8")
        for path in (outside, Path("..") / outside.name):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "outside the allowed"):
                self.parse(path)
        self.assertEqual(
            parse_print_summary(outside.name, allowed_dirs=[self.root, self.workspace])["estimated_time_seconds"],
            120,
        )
        with patch("maker_assistant.Path.cwd", return_value=self.workspace):
            self.assertEqual(parse_print_summary(outside.name)["estimated_time_seconds"], 120)
        with self.assertRaisesRegex(ValueError, "allowed directories"):
            parse_print_summary(outside, allowed_dirs=[])
        with self.assertRaisesRegex(ValueError, "3mf or .gcode"):
            self.parse("model.stl")
        with self.assertRaises(FileNotFoundError):
            self.parse("missing.gcode")

    def test_resolved_symlink_cannot_escape_allowlist(self):
        outside = self.workspace / "outside.gcode"
        outside.write_text("; TIME: 20\n", encoding="utf-8")
        link = self.root / "inside.gcode"
        try:
            link.symlink_to(outside)
        except OSError:
            self.skipTest("Windows does not allow creating symlinks in this session")
        with self.assertRaisesRegex(ValueError, "outside the allowed"):
            self.parse(link)

    def test_invalid_3mf_archives_and_metadata_fail_cleanly(self):
        bad = self.root / "invalid.3mf"
        bad.write_bytes(b"not a ZIP")
        with self.assertRaisesRegex(ValueError, "Cannot read the 3MF archive"):
            self.parse(bad)
        cases = [
            ({"other.txt": ""}, "no recognizable 3MF"),
            ({"Metadata/project_settings.config": "[]"}, "Expected a JSON settings object"),
            ({"Metadata/slice_info.config": "<config>"}, "Invalid slice_info"),
            ({"Metadata/model_settings.config": "<!DOCTYPE config><config/>"}, "DTD and entity"),
        ]
        for members, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.parse(self.archive(**members))

    def test_no_extraction_and_metadata_read_limit(self):
        path = self.archive(**{
            "3D/3dmodel.model": "<model/>", "../unexpected.gcode": "; TIME: 35\n",
        })
        self.assertFalse(self.parse(path)["is_sliced"])
        self.assertFalse((self.workspace / "unexpected.gcode").exists())
        path = self.archive(**{"Metadata/project_settings.config": '{"printer_model":"Test"}'})
        with patch("maker_assistant._METADATA_LIMIT", 4):
            with self.assertRaisesRegex(ValueError, "Metadata size limit"):
                self.parse(path)


if __name__ == "__main__":
    unittest.main()
