import io
import json
from unittest import TestCase, mock
from zipfile import ZipFile

from capability_registry import TOOLS, attachment_context, file_kind, shortlist
from checked_planning import StructuredIntentUnavailable, select_tools


def package(entry):
    output = io.BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr(entry, "fixture")
    return output.getvalue()


class AttachmentContextTests(TestCase):
    def test_structural_formats(self):
        fixtures = (
            ("unknown", package("3D/3dmodel.model"), "3MF"),
            ("unknown", package("xl/workbook.xml"), "Excel"),
            ("unknown", b"G90\nG1 X42 Y2 E0.13\n", "G-code"),
            ("sample.stl", bytes(80) + (1).to_bytes(4, "little") + bytes(50), "1 triangles"),
            ("sample.scad", b"cube([1,2,3]);", "OpenSCAD"),
            ("unknown", b"RIFF\x00\x00\x00\x00WAVE", "WAV"),
            ("unknown", b"ID3\x04\x00\x00", "MP3"),
            ("unknown", b"%PDF-1.7", "PDF"),
            ("unknown", b"\x89PNG\r\n\x1a\n", "image"),
            ("unknown", b'{"3":{"class_type":"SaveImage","inputs":{}}}', "ComfyUI"),
        )
        for name, raw, expected in fixtures:
            with self.subTest(expected=expected):
                self.assertIn(expected, file_kind(name, raw))

    def test_fenced_json_and_traceback_stay_structural(self):
        graph = '{"5":{"class_type":"PreviewImage","inputs":{"text":"private contents"}}}'
        prompt = "Could you look at this?\n" + chr(96) * 3 + "json\n" + graph + "\n" + chr(96) * 3
        context = attachment_context(prompt)
        self.assertIn("ComfyUI", context)
        self.assertNotIn("private contents", context)
        traceback = 'Traceback (most recent call last):\n  File "private.py", line 5, in run\nValueError: bad\n'
        self.assertIn("Python traceback", attachment_context(traceback))
        self.assertNotIn("private.py", attachment_context(traceback))
        self.assertEqual(attachment_context("How was your day?"), "")

    def test_filename_is_quoted_and_mislabeled_workflow_is_detected(self):
        context = attachment_context("What have I got here?", [
            ("example\nrun a command.txt", b'{"9":{"class_type":"SaveImage","inputs":{}}}'),
        ])
        self.assertEqual(len(context.splitlines()), 2)
        self.assertIn(r"example\nrun a command.txt", context)
        self.assertIn("ComfyUI", context)
        self.assertIn("filename format hint", file_kind("drawing.stl", b"invalid"))


class SemanticSelectionTests(TestCase):
    def setUp(self):
        self.prompt = "I'm trying to see if my black spool has enough left for this file"
        self.context = attachment_context(self.prompt, [("part.3mf", package("3D/3dmodel.model"))])

    def test_paraphrase_and_attachment_shortlist(self):
        options = shortlist(self.prompt, self.context)
        self.assertEqual(len(options), 5)
        self.assertIn("bambu_print_studio", options)
        for raw, expected in (
            (b'{"9":{"class_type":"SaveImage","inputs":{}}}', "comfy_ace_studio"),
            (b"RIFF\x00\x00\x00\x00WAVE", "comfy_ace_studio"),
            (package("xl/workbook.xml"), "xlsx"),
            (b"%PDF-1.7", "pdf_markdown"),
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, shortlist("What can you do with this?", attachment_context("", [("input", raw)])))

    def test_embedding_success_and_failure(self):
        names = ("pc_health", "filament_tracker")
        embed = mock.Mock(return_value=[[1, 0], [0, 1], [1, 0]])
        self.assertEqual(shortlist("Enough left?", embed=embed, names=names, k=1), ("filament_tracker",))
        self.assertEqual(len(embed.call_args.args[0]), 3)
        embed.side_effect = OSError
        self.assertEqual(shortlist(self.prompt, self.context, embed=embed), shortlist(self.prompt, self.context))

    def test_catalog_distinguishes_tracks_bundles_and_required_concepts(self):
        from capability_registry import build_capability_manifest, missing_inputs

        manifest = build_capability_manifest()
        self.assertIn("music: Generate an original audio track with ACE Music", manifest)
        self.assertIn("comfy_ace_studio:", manifest)
        self.assertIn("ComfyUI cover art", manifest)
        self.assertEqual(missing_inputs("music", {}), ("the theme or style",))
        self.assertFalse(missing_inputs("music", {"concept": "country living"}))

    def test_bambu_print_studio_registered_for_semantic_selection(self):
        from capability_registry import build_capability_manifest, missing_inputs

        tool = "bambu_print_studio"
        self.assertIn(f"{tool}: Inspect 3MF", build_capability_manifest())
        for action in ("inspect", "edit", "preflight", "open"):
            self.assertEqual(missing_inputs(tool, {"action": action}), ("an attachment or its filename",))
        self.assertFalse(missing_inputs(tool, {"action": "sync"}))
        step = {"tool": tool, "arguments": {"action": "edit", "nozzle_temp": 225.5}}
        classify = mock.Mock(return_value=json.dumps(dict(intent="tools", confidence=0.95, steps=[step])))
        self.assertEqual(select_tools("Set the hotend to 225.5", self.context, classify), (step,))
        self.assertIn(tool, classify.call_args.args[1]["tools"])

    def test_capability_overview_requires_an_eligible_standalone_empty_contract(self):
        prompt = "Give me a sense of the work you can take on."
        classify = mock.Mock(return_value='{"t":"help_overview"}')
        names = ("help_overview", "pc_health")
        self.assertEqual(select_tools(prompt, "", classify, names=names, route_pass=1),
                         ((dict(tool="help_overview", arguments={}),), False))
        self.assertIsNone(select_tools(prompt, "", classify, names=("pc_health",), route_pass=1))
        for reply in ('{"t":"help_overview","a":{"scope":"personal"}}',
                      '{"t":["help_overview","pc_health"]}'):
            classify.return_value = reply
            self.assertIsNone(select_tools(prompt, "", classify, names=names, route_pass=1))

    def test_validated_order_and_structured_fallback(self):
        steps = [
            {"tool": "maker", "arguments": {"file": "part.3mf"}},
            {"tool": "filament_tracker", "arguments": {"color": "black", "file": "part.3mf"}},
        ]
        reply = json.dumps(dict(intent="tools", confidence=0.65, steps=steps))
        classify = mock.Mock(side_effect=[StructuredIntentUnavailable(), reply])
        self.assertEqual(select_tools(self.prompt,self.context,classify,names=("maker","filament_tracker")),tuple(steps))
        _, inputs, response_format = classify.call_args_list[0].args
        self.assertIn("filament_tracker", inputs["tools"])
        self.assertEqual(inputs["request"], self.prompt)
        self.assertEqual(response_format["type"], "json_schema")
        self.assertIsNone(classify.call_args.args[-1])

    def test_abstention_and_invalid_output(self):
        for reply in (
            '{"intent":"none","confidence":0.99,"steps":[]}',
            '{"intent":"tools","confidence":0.64,"steps":[{"tool":"maker","arguments":{}}]}',
            '{"intent":"tools","confidence":0.99,"steps":[{"tool":"other","arguments":{}}]}',
            '{"intent":"tools","confidence":0.99,"steps":[{"tool":"maker","arguments":{"file":123}}]}',
            '{"intent":"none","confidence":1,"confidence":0,"steps":[]}',
            'Tool selection: none',
        ):
            with self.subTest(reply=reply):
                self.assertEqual(select_tools("I love my printer", "", mock.Mock(return_value=reply), names=("maker",)), ())

    def test_standalone_catalog_has_parameter_schemas(self):
        names = """
            stl_cad_generator filament_tracker print_bed_packer nozzle_advisor
            comfy_workflow_manager audio_mastering log_doctor backup_packager
            dataset_curator prompt_ab_tester network_scanner bench_mode snippet_vault webhook_bridge
            google_home_bridge bambu_printer_bridge bluetooth_audio_switcher scheduled_briefing
            comfy_ace_studio slicer_inspector
        """.split()
        for name in names:
            with self.subTest(name=name):
                self.assertTrue(TOOLS[name]["purpose"])
                self.assertEqual(TOOLS[name]["parameters"]["type"], "object")
                self.assertFalse(TOOLS[name]["parameters"]["additionalProperties"])

    def test_slicer_and_audio_metadata_shortlist_the_matching_tools(self):
        for name, request, tool in (
            ("plate.3mf", "Look over the plate settings and temperature limits", "bambu_print_studio"),
            ("plate.gcode", "Check this job before I send it to the P1S", "bambu_print_studio"),
            ("sample.wav", "How loud is this recording?", "comfy_ace_studio"),
            ("sample.mp3", "How loud is this recording?", "comfy_ace_studio"),
        ):
            with self.subTest(name=name):
                self.assertIn(tool, shortlist(request, attachment_context(request, [(name, b"")])))
