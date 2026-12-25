import base64
import hashlib
import html
import re
import tempfile
import unittest
from pathlib import Path

from diagram_export import build_mermaid_diagram, export_diagram_html


class DiagramExportTest(unittest.TestCase):
    def test_flowchart_escapes_labels_and_uses_opaque_ids(self):
        spec = {
            "direction": "LR",
            "nodes": [
                {"id": "end\nA --> B", "label": 'Read "[file]"'},
                {"id": "write", "label": "Write <data> & #quot;"},
            ],
            "edges": [{"from": "end\nA --> B", "to": "write", "label": "yes | no\nnext"}],
        }
        source = build_mermaid_diagram('Load: "config"\n---', "flowchart", spec)

        self.assertEqual(
            source.splitlines(),
            [
                "---",
                'title: "Load: \\"config\\" ---"',
                "---",
                "flowchart LR",
                '    node1["Read #34;#91;file#93;#34;"]',
                '    node2["Write #60;data#62; #38; #35;quot#59;"]',
                '    node1 -->|"yes #124; no next"| node2',
            ],
        )

    def test_flowchart_accepts_node_list(self):
        self.assertIn(
            'flowchart TD\n    node1["Ready"]',
            build_mermaid_diagram("States", "flowchart", [{"id": "Ready"}]),
        )

    def test_architecture_groups_services_and_links_across_groups(self):
        spec = {
            "nodes": [
                {"id": "ui", "group": 'Client ["apps"]'},
                {"id": "api", "group": 'Client ["apps"]'},
                {"id": "store", "group": "Storage"},
            ],
            "edges": [{"from": "api", "to": "store"}],
        }
        code = build_mermaid_diagram("Services", "architecture-map", spec)
        self.assertIn(
            'flowchart LR\n    subgraph group1["Client #91;#34;apps#34;#93;"]\n'
            '        node1["ui"]\n        node2["api"]\n    end\n'
            '    subgraph group2["Storage"]\n        node3["store"]\n    end\n'
            '    node2 --> node3\n',
            code,
        )

    def test_sequence_escapes_message_and_participant_labels(self):
        spec = {
            "participants": [{"id": "browser", "label": 'Client ["browser"]'}, {"id": "api"}],
            "messages": [
                {"from": "browser", "to": "api", "label": "Get: [item]; next"},
                {"from": "api", "to": "browser", "label": '"OK"', "reply": True},
            ],
        }
        self.assertIn(
            "sequenceDiagram\n    participant node1 as Client #91;#34;browser#34;#93;\n"
            "    participant node2 as api\n"
            "    node1->>node2: Get#58; #91;item#93;#59; next\n"
            "    node2-->>node1: #34;OK#34;\n",
            build_mermaid_diagram("Request", "sequence", spec),
        )

    def test_rejects_invalid_specs(self):
        cases = [
            ("mindmap", {"nodes": [{"id": "api"}]}, "unsupported diagram type"),
            ("flowchart", [], "at least one"),
            ("flowchart", [{"id": "api"}, {"id": "api"}], "duplicate id"),
            ("flowchart", [{"id": "api", "label": 5}], "label must be text"),
            ("flowchart", {"nodes": [{"id": "api"}], "direction": []}, "direction"),
            (
                "flowchart",
                {"nodes": [{"id": "api"}], "edges": [{"from": "api", "to": "db"}]},
                "unknown to id",
            ),
            (
                "sequence",
                {
                    "participants": [{"id": "api"}],
                    "messages": [{"from": "api", "to": "api", "label": "ok", "reply": "false"}],
                },
                "reply must be a boolean",
            ),
        ]
        for kind, spec, error in cases:
            with self.subTest(spec=spec), self.assertRaisesRegex(ValueError, error):
                build_mermaid_diagram("Demo", kind, spec)

    def test_export_preserves_source_and_configures_svg_download(self):
        source = 'flowchart LR\n    A["</code><script>alert(1)</script> & text"]'
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "preview.html"
            self.assertEqual(export_diagram_html(source, path), path)
            page = path.read_text(encoding="utf-8")
        self.assertIn(f'<code id="source">{html.escape(source, quote=False)}</code>', page)
        self.assertNotIn("<script>alert(1)", page)
        self.assertIn('securityLevel: "strict"', page)
        self.assertIn('link.download = "diagram.svg"', page)
        self.assertIn("image/svg+xml", page)
        script = re.search(r'<script type="module">(.*?)</script>', page, re.S)[1]
        digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        self.assertIn(f"'sha256-{digest}'", page)

    def test_export_accepts_generated_front_matter_and_rejects_bad_header(self):
        code = build_mermaid_diagram("Example", "sequence", {"participants": [{"id": "api"}]})
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "preview.html"
            export_diagram_html(code, path)
            self.assertTrue(path.is_file())
            for invalid in ("", "classDiagram\nA", "---\ntitle: Broken\nflowchart TD"):
                with self.subTest(source=invalid), self.assertRaises(ValueError):
                    export_diagram_html(invalid, path)
                self.assertIn("sequenceDiagram", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
