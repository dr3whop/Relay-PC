"""Build Mermaid source from structured diagram data and export browser previews.

The preview is one HTML file. It loads a pinned Mermaid renderer from jsDelivr
and can download the rendered diagram as a standalone SVG.
"""

import base64
import hashlib
import html
import json
import re
from collections.abc import Mapping
from pathlib import Path


_DIRECTIONS = {"TB", "TD", "BT", "LR", "RL"}
_LABEL_ENTITIES = {ord(char): f"#{ord(char)};" for char in '\\"\'[](){}<>|&;#`%:'}
_MERMAID_URL = "https://cdn.jsdelivr.net/npm/mermaid@11.14.0/dist/mermaid.esm.min.mjs"
_HEADER = re.compile(
    r"(?:(?:flowchart|graph)[ \t]+(?:TB|TD|BT|LR|RL)|sequenceDiagram|architecture-beta)"
    r"(?=[ \t;\n]|$)"
)


def _text(value, field, *, allow_empty=False):
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    # A label always occupies one physical line, including with pasted text.
    value = " ".join(value.split())
    if (not value and not allow_empty) or any(
        ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in value
    ):
        raise ValueError(f"{field} must contain valid text")
    return value


def _records(spec, key):
    records = spec.get(key, [])
    if not isinstance(records, (list, tuple)) or any(
        not isinstance(record, Mapping) for record in records
    ):
        raise ValueError(f"{key} must be a list of mappings")
    return records


def _endpoint(record, field, aliases):
    ref = record.get(field)
    if not isinstance(ref, str) or ref not in aliases:
        raise ValueError(f"unknown {field} id: {ref!r}")
    return aliases[ref]


def build_mermaid_diagram(title, diagram_type, nodes_or_spec):
    """Return Mermaid source for a flowchart, sequence diagram, or architecture map.

    Flowcharts and architecture maps accept a mapping with nodes and optional
    edges and direction, or a list of node mappings. Nodes have a unique id and
    optional label. Edges have from and to ids and an optional label. Architecture
    nodes can also have a group name, rendered as a Mermaid subgraph.

    Sequence diagrams accept participants (id and optional label) and messages
    (from, to, label, and optional boolean reply) in a mapping. Ids are opaque
    strings and are never interpolated into Mermaid syntax. Invalid specs raise
    ValueError. Text is normalized to a single line.
    """
    title = _text(title, "title")
    if not isinstance(diagram_type, str):
        raise ValueError("diagram_type must be text")
    kind = diagram_type.strip().lower().replace("_", "-")
    if kind not in {"flowchart", "sequence", "sequence-diagram", "architecture", "architecture-map"}:
        raise ValueError(f"unsupported diagram type: {diagram_type!r}")
    sequence = kind in {"sequence", "sequence-diagram"}
    architecture = kind in {"architecture", "architecture-map"}
    spec = nodes_or_spec
    if not sequence and isinstance(spec, (list, tuple)):
        spec = {"nodes": spec}
    if not isinstance(spec, Mapping):
        raise ValueError("diagram spec must be a mapping")

    entries = "participants" if sequence else "nodes"
    connections = "messages" if sequence else "edges"
    records = _records(spec, entries)
    if not records:
        raise ValueError(f"{entries} must contain at least one item")
    if sequence:
        header = "sequenceDiagram"
    else:
        direction = spec.get("direction", "LR" if architecture else "TD")
        if not isinstance(direction, str) or direction not in _DIRECTIONS:
            raise ValueError(f"unsupported flowchart direction: {direction!r}")
        header = f"flowchart {direction}"

    lines = ["---", f"title: {json.dumps(title, ensure_ascii=False)}", "---", header]
    aliases = {}
    groups = {}
    for record in records:
        ref = record.get("id")
        _text(ref, "id")
        if ref in aliases:
            raise ValueError(f"duplicate id: {ref!r}")
        alias = f"node{len(aliases) + 1}"
        aliases[ref] = alias
        label = _text(record.get("label", ref), "label").translate(_LABEL_ENTITIES)
        if sequence:
            lines.append(f"    participant {alias} as {label}")
        else:
            declaration = f'{alias}["{label}"]'
            group = record.get("group") if architecture else None
            if group is None:
                lines.append(f"    {declaration}")
            else:
                name = _text(group, "group").translate(_LABEL_ENTITIES)
                groups.setdefault(name, []).append(declaration)

    for index, (name, declarations) in enumerate(groups.items(), 1):
        lines.append(f'    subgraph group{index}["{name}"]')
        lines.extend(f"        {declaration}" for declaration in declarations)
        lines.append("    end")

    for record in _records(spec, connections):
        source = _endpoint(record, "from", aliases)
        target = _endpoint(record, "to", aliases)
        label = _text(record.get("label", ""), "label", allow_empty=not sequence)
        label = label.translate(_LABEL_ENTITIES)
        if sequence:
            reply = record.get("reply", False)
            if not isinstance(reply, bool):
                raise ValueError("reply must be a boolean")
            arrow = "-->>" if reply else "->>"
            lines.append(f"    {source}{arrow}{target}: {label}")
        else:
            edge_label = f'|"{label}"|' if label else ""
            lines.append(f"    {source} -->{edge_label} {target}")
    return "\n".join(lines) + "\n"


def arrow_line_graph(source):
    """Read separate lines of arrow edges without connecting unrelated lines."""
    lines = [line for line in source.splitlines() if line.strip()]
    arrow = re.compile(r"\s*(?:--?>|→)\s*")
    if len(lines) < 2 or not all(arrow.search(line) for line in lines):
        return None
    chains = [[label.strip() for label in arrow.split(line)] for line in lines]
    if any(not label for chain in chains for label in chain):
        raise ValueError("Give each arrow a source and target.")
    nodes = list(dict.fromkeys(label for chain in chains for label in chain))
    edges = [{"from": start, "to": end} for chain in chains for start, end in zip(chain, chain[1:])]
    if len(nodes) > 40 or len(edges) > 80:
        raise ValueError("Use at most 40 nodes and 80 edges.")
    return {"nodes": [{"id": label} for label in nodes],
            "edges": edges}


def normalize_mermaid_source(mermaid_code):
    """Normalize newlines and require a supported Mermaid header."""
    if not isinstance(mermaid_code, str):
        raise ValueError("Mermaid source must be text")
    source = mermaid_code.strip().replace("\r\n", "\n").replace("\r", "\n")
    header = source
    if header.startswith("---\n"):
        _, delimiter, header = header[4:].partition("\n---\n")
        if not delimiter:
            raise ValueError("Mermaid front matter must be closed")
    header = re.sub(r"\A(?:[ \t]*(?:%%[^\n]*)?\n)*", "", header)
    if not _HEADER.match(header.lstrip()):
        raise ValueError("expected a Mermaid flowchart, sequence diagram, or architecture header")

    return source


def export_diagram_html(mermaid_code, output_path):
    """Write a single preview HTML file and return its Path.

    Accepts source from build_mermaid_diagram or handwritten source with a
    supported header. Mermaid reports full syntax errors in the browser.
    The source remains available in the preview if loading or rendering fails.
    """
    source = normalize_mermaid_source(mermaid_code)
    script = _SCRIPT.replace("{{MERMAID_URL}}", _MERMAID_URL)
    digest = base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode("ascii")
    page = _HTML.replace("{{SCRIPT_HASH}}", digest)
    page = page.replace("{{MODULE_DIR}}", _MERMAID_URL.rsplit("/", 1)[0] + "/")
    page = page.replace("{{SCRIPT}}", script)
    page = page.replace("{{SOURCE}}", html.escape(source, quote=False))
    path = Path(output_path)
    path.write_text(page, encoding="utf-8")
    return path


_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy"
      content="default-src 'none'; script-src 'sha256-{{SCRIPT_HASH}}' {{MODULE_DIR}}; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'">
<title>Mermaid diagram preview</title>
<style>
body { font: 1rem system-ui, sans-serif; color: #172033; margin: 2rem auto;
       max-width: 72rem; padding: 0 1rem; }
#preview { overflow: auto; margin: 1rem 0; }
button { font: inherit; padding: .4rem .75rem; }
pre { overflow: auto; padding: 1rem; background: #f3f5f8; }
</style>
</head>
<body>
<main>
<h1>Mermaid diagram preview</h1>
<button id="download" type="button" disabled>Download SVG</button>
<p id="status" role="status">Loading Mermaid. An internet connection is required.</p>
<div id="preview"></div>
<details id="source-panel" open><summary>Mermaid source</summary>
<pre><code id="source">{{SOURCE}}</code></pre></details>
<noscript><p>Enable JavaScript to render this diagram and download its SVG.</p></noscript>
</main>
<script type="module">{{SCRIPT}}</script>
</body>
</html>
"""


_SCRIPT = """
const status = document.getElementById("status");
const download = document.getElementById("download");
const preview = document.getElementById("preview");
try {
    const { default: mermaid } = await import("{{MERMAID_URL}}");
    // Mermaid decodes escaped labels correctly in its HTML label renderer.
    mermaid.initialize({
        startOnLoad: false, securityLevel: "strict", htmlLabels: true,
        secure: ["secure", "securityLevel", "startOnLoad", "htmlLabels", "maxTextSize", "maxEdges"]
    });
    const { svg } = await mermaid.render("diagram-svg", document.getElementById("source").textContent, preview);
    preview.innerHTML = svg;
    download.addEventListener("click", () => {
        const link = document.createElement("a");
        link.href = URL.createObjectURL(new Blob([svg], { type: "image/svg+xml;charset=utf-8" }));
        link.download = "diagram.svg";
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    });
    download.disabled = false;
    document.getElementById("source-panel").open = false;
    status.textContent = "";
} catch (error) {
    preview.replaceChildren();
    status.textContent = "Could not render diagram. " + error.message;
}
"""
