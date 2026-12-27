import ftplib
import hashlib
import json
import math
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import zipfile

import bambu_print_studio as studio


GCODE = """; estimated printing time = 1h 2m
; filament_type = TPU
; filament_settings_id = Generic TPU 95A
; filament used [g] = 12.5
; printer_model = Bambu Lab P1S
; nozzle_diameter = 0.4
; nozzle_temperature = 225
; bed_temperature = 45
; filament_max_volumetric_speed = 8
M104 S210 ; initial heat
M109 R225
M140 S45
M190 S45
M106 P1 S220
M106 P2 S50
M83
G1 Z0.2 F600
G1 X10 E1 F600
G1 X20 E1
G1 Y5
G1 X30 E-0.5
M104 S0 ; shutdown
M140 S0
M106 P1 S0
M107
"""

MODEL = """<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
    xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06"
    unit="centimeter">
  <resources>
    <object id="7"><components>
      <component objectid="2" p:path="/3D/Objects/sub.model"
        transform="1 0 0 0 1 0 0 0 1 1 0 0"/>
    </components></object>
  </resources>
  <build>
    <item objectid="7"/>
    <item objectid="7" transform="1 0 0 0 1 0 0 0 1 3 1 0"/>
    <item objectid="7" printable="0"/>
  </build>
</model>"""

SUBMODEL = """<model><resources><object id="2"><mesh><vertices>
  <vertex x="0" y="0" z="0"/><vertex x="2" y="0" z="1"/>
  <vertex x="0" y="2" z="0"/>
</vertices></mesh></object></resources></model>"""


class _Fixtures(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name).resolve(strict=True)

    def write(self, name, data):
        file = self.directory / name
        file.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
        return file

    def three_mf(self, *, gcode=GCODE, plate=2, empty=False, member=None, filament_id=1):
        path = self.directory / ("model.3mf" if empty else "sample.gcode.3mf")
        gcode_name = member or f"Metadata/plate_{plate}.gcode"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.comment = b"original comment"
            archive.writestr("3D/3dmodel.model", MODEL)
            archive.writestr("3D/Objects/sub.model", SUBMODEL)
            archive.writestr("Metadata/thumbnail.png", b"placeholder")
            archive.writestr("Metadata/project_settings.config", json.dumps({
                "filament_type": ["TPU"], "nozzle_diameter": ["0.4"],
                "printer_model": "Bambu Lab P1S", "curr_bed_type": "Textured PEI Plate",
                "textured_plate_temp": ["45"], "nozzle_temperature_initial_layer": ["225"],
                "filament_max_volumetric_speed": ["8"], "fan_max_speed": ["75"],
            }))
            if not empty:
                archive.writestr("Metadata/model_settings.config", f"""
                    <config><plate><metadata key="plater_id" value="{plate}"/>
                    <metadata key="gcode_file" value="{gcode_name}"/></plate></config>
                """)
                material = "TPU" if "filament_type = TPU" in gcode else "PLA"
                archive.writestr("Metadata/slice_info.config", f"""
                    <config><plate index="{plate}" prediction="3720" weight="12.5">
                    <filament id="{filament_id}" type="{material}" used_g="12.5"/>
                    </plate></config>
                """)
                archive.writestr(gcode_name, gcode)
                archive.writestr(gcode_name + ".md5", hashlib.md5(
                    gcode.encode(), usedforsecurity=False
                ).hexdigest().upper() + "\r\n")
        return path


class PrintStudioTests(_Fixtures):
    def test_inspects_gcode_estimates_routes_and_toolpath_dimensions(self):
        path = self.write("sample.gcode", GCODE)
        report = studio.inspect_file(path, ams_mapping={1: "external"})
        self.assertEqual(report["dimensions_mm"], [20, 0, 0])
        self.assertEqual(report["dimension_basis"], "extrusion_toolpath")
        self.assertEqual(report["estimated_time_seconds"], 3720)
        self.assertEqual(report["filament_weight_g"], 12.5)
        self.assertEqual(report["filaments"][0]["material"], "TPU")
        self.assertEqual(report["filaments"][0]["feed_route"], "external")
        self.assertEqual(report["nozzle_temperature_c"], 225)
        self.assertEqual(report["bed_temperature_c"], 45)

    def test_inspects_gcode_bounds_and_named_objects(self):
        header = "\n".join(f"; {bound}{axis}:{value}" for axis in "XYZ"
                           for bound, value in (("MIN", 0), ("MAX", 10)))
        path = self.write("sample.gcode", header + "\nEXCLUDE_OBJECT_DEFINE NAME=a\n"
                          "EXCLUDE_OBJECT_DEFINE NAME=a\nEXCLUDE_OBJECT_DEFINE NAME=b\n" + GCODE)
        report = studio.inspect_file(path)
        self.assertEqual(report["dimensions_mm"], [10, 10, 10])
        self.assertEqual(report["part_count"], 2)

    def test_inspects_3mf_build_components_plate_and_ams(self):
        path = self.three_mf(member="Metadata/custom.gcode")
        report = studio.inspect_file(path, ams_mapping={1: 3})
        self.assertEqual(report["dimensions_mm"], [50, 30, 10])
        self.assertEqual((report["part_count"], report["mesh_count"]), (2, 2))
        self.assertEqual(report["plates"][0]["gcode_member"], "Metadata/custom.gcode")
        self.assertEqual(report["plates"][0]["plate"], 2)
        self.assertEqual(report["estimated_time_seconds"], 3720)
        self.assertEqual(report["filament_weight_g"], 12.5)
        self.assertEqual(report["ams_slots"][0]["ams_slot"], 3)

    def test_inspects_binary_and_ascii_stl(self):
        binary = b"solid binary".ljust(80, b"\0") + struct.pack("<I", 1)
        binary += struct.pack("<12fH", 0, 0, 1, 0, 0, 0, 4, 0, 0, 0, 2, 1, 0)
        report = studio.inspect_file(self.write("sample.stl", binary))
        self.assertEqual((report["dimensions_mm"], report["mesh_count"]), ([4, 2, 1], 1))
        ascii_stl = """solid mesh
        facet normal 0 0 1
        outer loop
        vertex 0 0 0
        vertex 1 0 0
        vertex 0 1 0
        endloop
        endfacet
        endsolid mesh"""
        report = studio.inspect_file(self.write("text.stl", ascii_stl))
        self.assertEqual((report["dimensions_mm"], report["part_count"]), ([1, 1, 0], 1))
        self.assertIsNone(report["filament_weight_g"])

    def test_scad_only_edits_top_level_unambiguous_literals(self):
        source = ('// width = 100;\r\nwidth = 10; wall = -1.25e0;\r\n'
                  'enabled = true;\r\nmodule inside() { width = 90; }\r\n'
                  'label = "width = 90;";\r\nrepeat = 5; repeat = 6;\r\n'
                  'derived = width/2;\r\nif (enabled) cube(width);\r\n')
        path = self.write("shape.scad", source)
        self.assertEqual(studio.inspect_file(path)["scad_variables"],
                         {"width": 10, "wall": -1.25, "enabled": True})
        edited = studio.edit_scad(path, {"width": 12, "wall": .8, "enabled": False})
        self.assertEqual(path.read_bytes(), source.encode())
        self.assertEqual(edited.read_bytes(), source.replace("width = 10;", "width = 12;")
                         .replace("-1.25e0", "0.8").replace("true", "false").encode())
        for variables in ({"repeat": 1}, {"derived": 2}, {"wall": float("inf")}):
            with self.subTest(variables=variables), self.assertRaises(ValueError):
                studio.edit_scad(path, variables)
        with self.assertRaises(FileExistsError):
            studio.edit_scad(path, {"width": 11}, destination=path)
        studio.edit_scad(path, {"width": 11}, destination=path, overwrite=True)
        self.assertEqual(studio.inspect_file(path)["scad_variables"]["width"], 11)

    def test_optional_scad_render_validates_output(self):
        path = self.write("shape.scad", "width = 2; cube(width);")
        with patch.object(studio, "_find_openscad", return_value=None):
            with self.assertRaises(FileNotFoundError):
                studio.render_scad(path)
        def run(command, **options):
            self.assertEqual(Path(command[-1]).read_text(), "width = 2; cube(width);")
            self.assertEqual(options["timeout"], 60)
            Path(command[2]).write_bytes(bytes(80) + struct.pack("<I12fH", 1, 0, 0, 1,
                                                                 0, 0, 0, 2, 0, 0, 0, 2, 0, 0))
            return MagicMock(returncode=0)
        with patch.object(studio, "_find_openscad", return_value="openscad.exe"), \
                patch.object(studio.subprocess, "run", side_effect=run):
            report = studio.inspect_file(path, render_geometry=True)
        self.assertEqual(report["dimensions_mm"], [2, 2, 0])
        self.assertFalse((self.directory / "shape.stl").exists())

    def test_edits_live_gcode_preserving_off_commands_modal_feed_and_original(self):
        path = self.write("sample.gcode", GCODE.replace("\n", "\r\n"))
        result = studio.edit_print(path, nozzle_temp=230, bed_temp=50, fan_percent=40,
                                   flow_cap=3.2, ams_mapping={1: "external"})
        text = result.read_text()
        for line in ("M104 S230 ; initial heat", "M109 R230", "M190 S50", "M106 P1 S102",
                     "M106 P2 S50", "M104 S0 ; shutdown", "M140 S0", "M106 P1 S0", "M107"):
            self.assertIn(line + "\n", text)
        feed_limit = 3.2 * 60 * 10 / (math.pi * .875 ** 2)
        self.assertIn("G1 X10 E1 F600", text)
        # A separate faster segment demonstrates capping and restoration.
        fast = self.write("fast.gcode", GCODE.replace("X10 E1 F600", "X10 E1 F1800"))
        capped = studio.edit_print(fast, flow_cap=3.2).read_text()
        self.assertIn(f"G1 X10 E1 F{math.floor(feed_limit * 1000) / 1000:.3f}", capped)
        self.assertIn("G1 X20 E1\n", capped)
        self.assertIn("G1 Y5 F1800.000", capped)
        self.assertEqual(path.read_bytes(), GCODE.replace("\n", "\r\n").encode())
        self.assertIn(b"\r\n", result.read_bytes())
        report = studio.inspect_file(result)
        self.assertTrue(report["estimates_stale"])
        self.assertIsNone(report["estimated_time_seconds"])
        self.assertEqual(report["ams_mapping"], {1: "external"})

    def test_flow_absolute_extrusion_and_arc_chord(self):
        path = self.write("curve.gcode",
                          "M82\nG92 E0\nG1 X10 E1 F1800\nG2 X20 I5 J0 E2\nG1 Y10\n")
        edited = studio.edit_print(path, flow_cap=3.2).read_text()
        rate = float(edited.split("G1 X10 E1 F")[1].splitlines()[0])
        self.assertLessEqual(rate * math.pi * .875 ** 2 / 600, 3.2)
        self.assertIn("G2 X20 I5 J0 E2\n", edited)
        self.assertIn("G1 Y10 F1800.000", edited)

    def test_invalid_or_unsupported_edit_never_publishes(self):
        source = "G20\n" + GCODE
        path = self.write("sample.gcode", source)
        for changes in ({"flow_cap": 3.2}, {"nozzle_temp": 301}, {"ams_mapping": {1: 5}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                studio.edit_print(path, **changes)
            self.assertFalse((self.directory / "sample.edited.gcode").exists())
        self.assertEqual(path.read_text(), source)

    def test_3mf_edits_config_embedded_gcode_and_checksum(self):
        path = self.three_mf(member="Metadata/custom.gcode")
        original = path.read_bytes()
        result = studio.edit_print(path, nozzle_temp=230, bed_temp=52, flow_cap=3.2, fan_percent=80,
                                   ams_mapping={1: "external"})
        self.assertEqual(path.read_bytes(), original)
        with zipfile.ZipFile(result) as archive:
            settings = json.loads(archive.read("Metadata/project_settings.config"))
            self.assertEqual(settings["filament_max_volumetric_speed"], ["3.2"])
            self.assertEqual(settings["textured_plate_temp_initial_layer"], ["52"])
            self.assertEqual(settings["fan_max_speed"], ["80"])
            gcode = archive.read("Metadata/custom.gcode")
            self.assertIn(b"M106 P1 S204", gcode)
            digest = hashlib.md5(gcode, usedforsecurity=False).hexdigest().upper()
            self.assertEqual(archive.read("Metadata/custom.gcode.md5"), digest.encode() + b"\r\n")
            self.assertEqual(archive.read("Metadata/thumbnail.png"), b"placeholder")
            self.assertEqual(archive.comment, b"original comment")
        report = studio.inspect_file(result)
        self.assertEqual(report["nozzle_temperature_c"], 230)
        self.assertEqual(report["ams_mapping"], {1: "external"})

    def test_unsliced_edit_changes_settings_without_creating_a_sliced_plate(self):
        edited = studio.edit_print(self.three_mf(empty=True), flow_cap=5, nozzle_temp=235)
        report = studio.inspect_file(edited)
        self.assertFalse(report["is_sliced"])
        self.assertEqual(report["nozzle_temperature_c"], 235)
        self.assertFalse(studio.preflight(edited)["can_start"])

    def test_p1s_preflight_blocks_tpu_ams_nozzle_and_unsafe_heater(self):
        path = self.three_mf(gcode=GCODE.replace("nozzle_diameter = 0.4", "nozzle_diameter = 0.6")
                               .replace("M109 R225", "M109 R305"))
        preflight = studio.preflight(path, plate=2, ams_mapping={1: 3})
        errors = {row["code"] for row in preflight["issues"] if row["severity"] == "error"}
        self.assertEqual(errors, {"tpu_in_ams", "nozzle_mismatch", "nozzle_temperature_exceeds_limit"})
        self.assertFalse(preflight["can_start"])
        safe = self.three_mf()
        self.assertTrue(studio.preflight(safe, plate=2, ams_mapping={1: "external"})["can_start"])
        self.assertFalse(studio.preflight(safe, plate=2)["can_start"])
        self.assertFalse(studio.preflight(safe, plate=1, ams_mapping={1: "external"})["can_start"])

    def test_raw_ams_commands_block_external_spool_start(self):
        path = self.write("sample.gcode", GCODE + "M620 S0A\n")
        result = studio.preflight(path, ams_mapping={1: "external"})
        self.assertIn("raw_ams_routing", {row["code"] for row in result["issues"]})


class LanTests(_Fixtures):
    def setUp(self):
        super().setUp()
        self.bridge = studio.BambuPrinterBridge(ip="192.168.1.61", access_code="mock-code",
                                               serial="MOCKSERIAL")
        self.client = studio.BambuPrintStudio(self.bridge)

    def test_protected_upload_uses_unique_sd_name_and_preserves_bytes(self):
        path = self.three_mf()
        payload = path.read_bytes()
        with patch.object(studio, "_ImplicitFTPS") as connection:
            ftp = connection.return_value
            received = {}
            ftp.storbinary.side_effect = lambda command, stream: received.update(
                command=command, payload=stream.read()
            )
            first = self.client.upload(path)
            second = self.client.upload(path)
        self.assertRegex(first, r"^/sample-[a-f0-9]{16}\.gcode\.3mf$")
        self.assertNotEqual(first, second)
        self.assertEqual(received, {"command": "STOR " + second, "payload": payload})
        ftp.connect.assert_called_with("192.168.1.61")
        ftp.login.assert_called_with("bblp", "mock-code")
        ftp.prot_p.assert_called()
        ftp.close.assert_called()

    def test_sync_root_and_cache_atomically(self):
        self.assertEqual(self.client.list_cached_jobs(), ())
        with patch.object(studio, "_ImplicitFTPS") as connection:
            ftp = connection.return_value
            ftp.nlst.side_effect = [
                ["/widget.gcode.3mf", "/photo.jpg", "a.gcode"],
                ["/cache/b.3mf", "b.3mf", "."],
            ]
            jobs = self.client.sync_jobs()
            self.assertEqual(jobs, ("/a.gcode", "/cache/b.3mf", "/widget.gcode.3mf"))
            ftp.nlst.side_effect = [["new.3mf"], ftplib.error_perm("550 permission denied")]
            with self.assertRaises(studio.BambuPrinterError):
                self.client.sync_jobs()
            self.assertEqual(self.client.list_cached_jobs(), jobs)
            ftp.nlst.side_effect = [["new.3mf"], ftplib.error_perm("550 no such directory")]
            self.assertEqual(self.client.sync_jobs(), ("/new.3mf",))

    def test_implicit_tls_before_greeting_and_reuses_control_session(self):
        context = MagicMock()
        client = studio._ImplicitFTPS(context=context, pin="", timeout=2)
        raw, tls, data = MagicMock(), MagicMock(), MagicMock()
        tls.makefile.return_value.readline.return_value = "220 P1S ready\r\n"
        context.wrap_socket.side_effect = [tls, MagicMock()]
        with patch.object(studio.socket, "create_connection", return_value=raw) as dial:
            self.assertEqual(client.connect("192.168.1.61"), "220 P1S ready")
        dial.assert_called_once_with(("192.168.1.61", 990), 2)
        context.wrap_socket.assert_called_once_with(raw, server_hostname="192.168.1.61", session=None)
        with patch.object(ftplib.FTP, "ntransfercmd", return_value=(data, 17)):
            _, size = client.ntransfercmd("STOR /test.gcode")
        self.assertEqual(size, 17)
        context.wrap_socket.assert_called_with(data, server_hostname="192.168.1.61", session=tls.session)
        client.close()

    def test_ftps_certificate_mismatch_closes_before_login(self):
        context, raw = MagicMock(), MagicMock()
        tls = context.wrap_socket.return_value
        tls.getpeercert.return_value = b"wrong certificate"
        client = studio._ImplicitFTPS(context=context, pin="a" * 64, timeout=2)
        with patch.object(studio.socket, "create_connection", return_value=raw):
            with self.assertRaisesRegex(studio.BambuPrinterError, "certificate"):
                client.connect("192.168.1.61")
        tls.close.assert_called_once()
        tls.makefile.assert_not_called()

    def mock_start(self, *, outcome="success", stale=False):
        manager = patch.object(self.bridge, "_session")
        session = self.enterContext(manager).return_value.__enter__.return_value
        def replies():
            request = session.publish.call_args.args[0]["print"]
            yield {"print": {"command": request["command"], "sequence_id": "ignored", "result": "success"}}
            if not stale:
                yield {"print": {"command": request["command"], "sequence_id": request["sequence_id"],
                                 "result": outcome}}
        session.reports.side_effect = replies
        status = self.enterContext(patch.object(self.bridge, "get_status", return_value={"print_state": "IDLE"}))
        upload = self.enterContext(patch.object(self.client, "upload", return_value="/stage.gcode.3mf"))
        return session, status, upload

    def test_send_sliced_plate_uses_mapped_ams_tray_and_matching_ack(self):
        path = self.three_mf(gcode=GCODE.replace("TPU", "PLA"), filament_id=3)
        session, _, upload = self.mock_start()
        uploaded = {}
        def stage(source):
            uploaded["contents"] = source.read_bytes()
            self.assertNotEqual(source, path)
            return "/stage.gcode.3mf"
        upload.side_effect = stage
        result = self.client.send(path, plate=2, confirm=True, ams_mapping={3: 2})
        self.assertEqual(uploaded["contents"], path.read_bytes())
        self.assertEqual(result["reply"]["result"], "success")
        payload = session.publish.call_args.args[0]["print"]
        self.assertEqual(payload["param"], "Metadata/plate_2.gcode")
        self.assertEqual(payload["url"], "file:///sdcard/stage.gcode.3mf")
        self.assertEqual(payload["ams_mapping"], [-1, -1, 1])
        self.assertEqual(payload["ams_mapping2"][2], {"ams_id": 0, "slot_id": 1})
        self.assertTrue(payload["use_ams"])

    def test_send_raw_external_gcode_and_firmware_rejection(self):
        path = self.write("sample.gcode", GCODE)
        session, _, upload = self.mock_start(outcome="fail")
        upload.return_value = "/stage.gcode"
        with self.assertRaisesRegex(studio.BambuPrinterError, "rejected start"):
            self.client.send(path, confirm=True, ams_mapping={1: "external"})
        payload = session.publish.call_args.args[0]["print"]
        self.assertEqual(payload["command"], "gcode_file")
        self.assertEqual(payload["param"], "/stage.gcode")

    def test_send_requires_confirmation_preflight_idle_and_matching_reply(self):
        path = self.three_mf()
        session, status, upload = self.mock_start(stale=True)
        with self.assertRaisesRegex(ValueError, "confirm=True"):
            self.client.send(path, plate=2, ams_mapping={1: "external"})
        with self.assertRaisesRegex(ValueError, "preflight"):
            self.client.send(path, confirm=True, plate=2, ams_mapping={1: 2})
        status.assert_not_called()
        status.return_value = {"print_state": "RUNNING"}
        with self.assertRaisesRegex(studio.BambuPrinterError, "idle"):
            self.client.send(path, confirm=True, plate=2, ams_mapping={1: "external"})
        upload.assert_not_called()
        session.publish.assert_not_called()
        status.return_value = {"print_state": "IDLE"}
        with self.assertRaisesRegex(studio.BambuPrinterError, "No start acknowledgement"):
            self.client.send(path, confirm=True, plate=2, ams_mapping={1: "external"})
        request = session.publish.call_args.args[0]["print"]
        self.assertFalse(request["use_ams"])
        self.assertEqual(request["ams_mapping"], [-1])
        session.publish.assert_called_once()

    def test_slicer_handoff_uses_argument_array_and_connect_keeps_local_path(self):
        path = self.write("folder name.gcode", GCODE)
        with patch.object(studio.shutil, "which", return_value="C:/Bambu Studio/BambuStudio.exe"), \
                patch.object(studio.subprocess, "Popen") as launch:
            result = studio.open_in_slicer(path)
        self.assertEqual(result["application"], "bambu")
        launch.assert_called_once_with(["C:/Bambu Studio/BambuStudio.exe", str(path)])
        with patch.object(studio.webbrowser, "open", return_value=True) as browser:
            result = studio.open_in_slicer(path, application="connect")
        browser.assert_called_once_with(studio._CONNECT)
        self.assertTrue(result["manual_import"])
        self.assertEqual(result["file"], str(path))
