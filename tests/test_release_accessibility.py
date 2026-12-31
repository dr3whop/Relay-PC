"""Release checks for accessibility, pairing, and the in-process API boundary.

These catch specific source regressions. They do not measure rendered layout,
the accessibility tree, speech output or keyboard behavior. Run the Access
drill in docs/EVALUATION.md as a separate manual release check.
"""
import ast
import json
from html.parser import HTMLParser
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import threading
import unittest
from unittest import mock

from access import (pairing_device_label, prepare_pairing_audit, recent_pairing_events,
                    revoke_paired_session, save_paired_session)
from security import PairingCooldown


ROOT = Path(__file__).resolve().parents[1]


def web(name):
    return (ROOT / "web" / name).read_text(encoding="utf-8")


def template(filename, name, **fragments):
    """Read the standalone print page without executing the Windows modules."""
    module = ast.parse((ROOT / filename).read_text(encoding="utf-8"))
    def literal(node):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return literal(node.left) + literal(node.right)
        if isinstance(node, ast.Attribute):
            return fragments[node.attr]
        return ast.literal_eval(node)
    for node in module.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            return literal(node.value)
    raise AssertionError(f"Missing {name} in {filename}")


class Page(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags, self.labels, self.ids = [], set(), {}
        self.inside_label = False
        self.feed(text)
        self.close()

    def handle_starttag(self, name, attrs):
        tag = dict(attrs)
        self.tags.append((name, tag))
        if "id" in tag:
            if tag["id"] in self.ids:
                raise AssertionError("Duplicate control ID " + tag["id"])
            self.ids[tag["id"]] = tag
        if name == "label":
            self.inside_label = True
            if tag.get("for"):
                self.labels.add(tag["for"])
        if self.inside_label and name in ("input", "select", "textarea") and tag.get("id"):
            self.labels.add(tag["id"])

    def handle_endtag(self, name):
        if name == "label":
            self.inside_label = False


def rule(css, selector):
    """Selected ordinary declarations only, not a CSS cascade simulation."""
    result = {}
    for group, body in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", css, flags=re.S)):
        if selector in (s.strip() for s in group.split(",")):
            for field in body.split(";"):
                key, _, value = field.partition(":")
                result[key.strip()] = value.strip()
    if not result:
        raise AssertionError("Missing CSS rule " + selector)
    return result


def color(value, palette):
    match = re.search(r"var\((--[\w-]+)\)|#[\da-fA-F]{3,6}\b|\bwhite\b", value)
    if not match:
        raise AssertionError(f"Review the color in {value!r}")
    token = palette[match[1]] if match[1] else match[0]
    return "#ffffff" if token == "white" else token


def contrast(fg, bg):
    """Relative luminance ratio for two solid sRGB hex colors."""
    def luminance(value):
        digits = value.removeprefix("#")
        if len(digits) == 3:
            digits = "".join(c * 2 for c in digits)
        channels = (n / 255 for n in bytes.fromhex(digits))
        r, g, b = [n / 12.92 if n <= .04045 else ((n + .055) / 1.055) ** 2.4 for n in channels]
        return .2126 * r + .7152 * g + .0722 * b
    lo, hi = sorted((luminance(fg), luminance(bg)))
    return (hi + .05) / (lo + .05)


class ReleaseAccessibility(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.main = Page(web("index.html"))
        cls.practice = Page(template("local_form.py", "HTML", MARKUP=template("form_control.py", "MARKUP")))
        cls.app, cls.css = web("app.js"), web("style.css")
        cls.base = rule(cls.css, ":root")

    def test_toast_has_its_own_row_before_the_composer_dock(self):
        html = (ROOT / "web/index.html").read_text(encoding="utf-8")
        css = (ROOT / "web/style.css").read_text(encoding="utf-8")
        self.assertRegex(html, r'id="snack" role="status" hidden></div>\s*<div id="dock"')
        self.assertIn("flex:none", css.split("#snack{", 1)[1].split("}", 1)[0])
        self.assertNotIn("position:fixed", css.split("#snack{", 1)[1].split("}", 1)[0])

    def test_static_pages_keep_zoom_names_and_natural_tab_order(self):
        for page in (self.main, self.practice):
            self.assertTrue(any(tag == "html" and a.get("lang") for tag, a in page.tags))
            viewport, = [a["content"] for tag, a in page.tags if tag == "meta" and a.get("name") == "viewport"]
            self.assertNotRegex(viewport.lower(), r"user-scalable\s*=\s*(?:0|no)")
            for limit in re.findall(r"maximum-scale\s*=\s*([\d.]+)", viewport.lower()):
                self.assertGreaterEqual(float(limit), 2)
            for tag, attrs in page.tags:
                with self.subTest(tag=tag, control=attrs.get("id", attrs.get("data-do"))):
                    self.assertLessEqual(int(attrs.get("tabindex", 0)), 0)
                    if tag == "img":
                        self.assertIn("alt", attrs)
                    if tag in ("input", "select", "textarea") and "hidden" not in attrs:
                        self.assertTrue(attrs.get("id") in page.labels or attrs.get("aria-label")
                                        or attrs.get("aria-labelledby") in page.ids, attrs)
                    if tag == "button" and "icon" in attrs.get("class", "").split():
                        self.assertTrue(attrs.get("aria-label") or attrs.get("aria-labelledby") in page.ids, attrs)

    def test_popup_has_a_programmatic_name_and_replacement_focus(self):
        dialog = self.main.ids["dialog"]
        popup = re.search(r"function\s+popup\b.*?\n\}", self.app, re.S)[0]
        self.assertIn("showModal(", popup)
        with self.subTest(check="dialog heading"):
            heading = dialog.get("aria-labelledby")
            if heading:
                self.assertRegex(popup, rf"""<h[1-6]\b[^>]*\bid=["']{re.escape(heading)}["']""")
            else:
                self.assertTrue(dialog.get("aria-label") or re.search(r"""setAttribute\(['"]aria-label['"]""", popup),
                                "Give the shared dialog its current heading as its accessible name.")
        with self.subTest(check="replaced dialog body"):
            self.assertRegex(popup, r"\.focus(?:\?\.)?\(",
                             "Replacing an already open dialog removes its focused control.")

    def test_token_and_dictation_overflow_have_names_beyond_placeholders(self):
        for name, text, pattern in (
                ("LM Studio token", self.app, r'<input\b[^>]*\bid="lmkey"[^>]*>'),
                ("Dictation transcript", web("dictation.js"), r"<textarea\b[^>]*\breadonly\b[^>]*>")):
            with self.subTest(name=name):
                match = re.search(pattern, text)
                self.assertIsNotNone(match)
                attrs = Page(match[0]).tags[0][1]
                self.assertTrue(attrs.get("aria-label") or attrs.get("aria-labelledby") or
                                (attrs.get("id") and f'for="{attrs["id"]}"' in text), name)

    def test_live_progress_and_stop_controls(self):
        for name in ("voiceStatus", "uploadStatus", "snack"):
            self.assertEqual(self.main.ids[name]["role"], "status")
        self.assertEqual(self.main.ids["gateError"]["role"], "alert")
        self.assertEqual(self.practice.ids["practiceStatus"]["role"], "status")
        self.assertEqual(self.practice.ids["practiceStop"]["type"], "button")
        for key in ("voiceStop", "voiceCancel"):
            self.assertEqual(self.main.ids[key]["type"], "button")
        self.assertRegex(self.app, r'<[^>]*id="runStage"[^>]*role="status"')
        self.assertRegex(self.app, r"""btn\(['"]cancel['"],\s*['"]Stop['"]""")
        self.assertIn("Stop reading", web("read-aloud.js"))

    def test_edit_panel_keyboard_resize_and_focus_return(self):
        editor = web("workpanel.js")
        divider = Page(re.search(r'<div\b[^>]*id="workDivider"[^>]*>', editor)[0]).ids["workDivider"]
        self.assertEqual((divider["role"], divider["tabindex"]), ("separator", "0"))
        self.assertTrue(divider.get("aria-label"))
        for key in ("ArrowLeft", "ArrowRight", "Escape"):
            self.assertIn(key, editor)
        self.assertRegex(editor, r"(?s)function\s+close\b.*?\.focus\(")

    def test_wide_tables_offer_named_keyboard_scroll_regions(self):
        for name, selector in (("analysis", ".analysis-scroll"), ("evidence", ".ev-scroll"),
                               ("formatted", ".formatted .fm-table")):
            with self.subTest(renderer=name):
                props = rule(web(name + ".css"), selector)
                self.assertIn(props.get("overflow-x", props.get("overflow")), ("auto", "scroll"))
                regions = re.findall(r'<div\b[^>]*class="' + selector.split()[-1][1:] + '"[^>]*>', web(name + ".js"))
                self.assertTrue(regions)
                for tag in regions:
                    attrs = Page(tag).tags[0][1]
                    self.assertEqual(attrs.get("tabindex"), "0")
                    self.assertTrue(attrs.get("aria-label") or attrs.get("aria-labelledby"))

    def test_system_and_workspace_motion_preferences(self):
        compact = re.sub(r"\s+", "", self.css)
        self.assertIn("@media(prefers-reduced-motion:reduce)", compact)
        media = compact.split("@media(prefers-reduced-motion:reduce)", 1)[1].split("}}", 1)[0]
        panel = rule(web("appearance.css"), "html[data-relay-motion=reduce] *")
        for prop in ("animation", "transition"):
            self.assertIn(prop + ":none", media)
            self.assertTrue(panel[prop].startswith("none"))
        self.assertTrue(panel["scroll-behavior"].startswith("auto"))

    def test_base_palette_small_text_and_focus_contrast(self):
        for selector, prop, bg, ratio in (
                (".side-title", "color", self.base["--side"], 4.5),
                ("#recent p", "color", self.base["--side"], 4.5),
                ("input::placeholder", "color", "#fff", 4.5),
                ("textarea::placeholder", "color", "#fff", 4.5),
                ("button:focus-visible", "outline", "#fff", 3),
                ("#box:focus-within", "border-color", "#fff", 3)):
            with self.subTest(selector=selector):
                fg = color(rule(self.css, selector)[prop], self.base)
                self.assertGreaterEqual(contrast(fg, bg), ratio, f"{selector} uses {fg} on {bg}")

    def test_light_and_dark_theme_text_and_accents(self):
        appearance = web("appearance.css")
        for theme in ("", "[data-relay-theme=midnight]"):
            for accent in ("", "[data-relay-accent=ocean]", "[data-relay-accent=iris]"):
                with self.subTest(theme=theme, accent=accent):
                    palette = self.base.copy()
                    if theme:
                        palette.update(rule(appearance, "html" + theme))
                    if accent:
                        palette.update(rule(appearance, "html" + theme + accent))
                    for fg, bg in (("--ink", "--bg"), ("--muted", "--side"), ("--green", "--soft")):
                        self.assertGreaterEqual(contrast(palette[fg], palette[bg]), 4.5)

    def test_mobile_composer_disclosures_and_single_set_of_controls(self):
        page = Page(web("index.html"))
        tools = page.ids["composerToolsToggle"]
        minimize = page.ids["composerMinimize"]
        self.assertEqual(tools["aria-expanded"], "false")
        self.assertEqual(minimize["aria-expanded"], "true")
        for disclosure in (tools, minimize):
            self.assertTrue(set(disclosure["aria-controls"].split()) <= page.ids.keys())
        for control in ("prompt", "voiceChoice", "mic", "send", "startLive", "mode"):
            self.assertIn(control, page.ids)
        self.assertEqual(rule(self.css, "#box.composer-tools-open #composerOptions")["display"], "flex")
        self.assertEqual(rule(self.css, "#composerGrid textarea#prompt")["min-height"], "44px")

    def test_dialog_cards_and_form_fields_share_the_theme_panel(self):
        for selector in (".card", ".list", "dialog", "input", "select", "textarea"):
            with self.subTest(selector=selector):
                self.assertEqual(rule(self.css, selector)["background"], "var(--panel)")
        for palette in (self.base, rule(self.css, "html:root:not([data-relay-theme=paper])")):
            self.assertGreaterEqual(contrast(palette["--ink"], palette["--panel"]), 4.5)
            self.assertGreaterEqual(contrast(palette["--muted"], palette["--panel"]), 4.5)

    def test_secondary_actions_use_the_dark_panel_and_mobile_dictation_has_label_space(self):
        self.assertEqual(rule(self.css, ".secondary")["background"], "var(--panel)")
        self.assertEqual(rule(self.css, ".secondary")["color"], "var(--ink)")
        palette = rule(self.css, "html:root:not([data-relay-theme=paper])")
        self.assertGreaterEqual(contrast(palette["--ink"], palette["--panel"]), 4.5)
        self.assertRegex(self.css, r"min-width:122px;max-width:100%")
        self.assertIn("Smart prompt", web("voice-modes.js"))


class SubmitBoundary(unittest.IsolatedAsyncioTestCase):
    async def test_bambu_status_reports_setup_offline_and_live_as_http_200(self):
        from bambu_printer_bridge import BambuPrinterError
        from relay import LOCAL, make_app

        core = mock.Mock(offline=False, improvements=None)
        core.auth.return_value = {"id": "desktop-session"}
        app = make_app(core)
        headers = [(b"host", LOCAL.removeprefix("http://").encode()), (b"origin", LOCAL.encode()),
                   (b"x-relay", b"1"), (b"content-type", b"application/json"),
                   (b"authorization", b"Bearer test")]
        scope = {"type":"http", "method":"POST", "scheme":"http", "client":("127.0.0.1",12345),
                 "path":"/api/bridges/bambu_printer_bridge/status", "headers":headers}
        settings = {"ip":"192.168.1.5", "access_code":"12345678", "serial":"SYNTHETIC"}
        for status, config, result in (
            ("not_configured", settings | {"ip":""}, None),
            ("offline", settings, BambuPrinterError("private protocol details")),
            ("connected", settings, {"print_state":"IDLE"}),
        ):
            with self.subTest(status=status):
                with (mock.patch("relay.project_spaces.begin_request", return_value=None),
                      mock.patch("relay.project_spaces.require_current"),
                      mock.patch("tool_provisioner.require"),
                      mock.patch("orchestrator.bridge_settings", return_value=config),
                      mock.patch("orchestrator._bambu_telemetry") as read):
                    core.lock = mock.MagicMock()
                    if isinstance(result, Exception):
                        read.side_effect = result
                    else:
                        read.return_value = result
                    receive = mock.AsyncMock(return_value={"type":"http.request","body":b"{}"})
                    send = mock.AsyncMock()
                    await app(scope, receive, send)
                    self.assertEqual(send.await_args_list[0].args[0]["status"],200)
                    raw = send.await_args_list[1].args[0]["body"]
                    body = json.loads(raw)
                    self.assertEqual(body["status"],status)
                    self.assertEqual(body["configured"],status!="not_configured")
                    self.assertNotIn(b"private protocol details",raw)
                    self.assertNotIn(b"12345678",raw)
                    if status=="connected":
                        self.assertEqual(body["telemetry"],result)
                    else:
                        self.assertIn("Settings",body["hint"])
                    self.assertEqual(read.call_count,int(status!="not_configured"))

    async def test_bridge_config_requires_authenticated_direct_loopback(self):
        from relay import LOCAL, make_app

        core = mock.Mock(offline=False, improvements=None)
        core.auth.return_value = {"id": "desktop-session"}
        app = make_app(core)
        for client, proxy, authorized, expected in (
            ("127.0.0.1", [], True, 200),
            ("127.0.0.1", [], False, 401),
            ("127.0.0.1", [(b"x-forwarded-for", b"100.64.0.1")], True, 403),
            ("192.168.1.2", [], True, 403),
        ):
            with self.subTest(client=client, proxy=proxy, authorized=authorized):
                headers = [(b"host", LOCAL.removeprefix("http://").encode()), (b"origin", LOCAL.encode()),
                           (b"x-relay", b"1"), (b"content-type", b"application/json"), *proxy]
                if authorized:
                    headers.append((b"authorization", b"Bearer test"))
                scope = {"type": "http", "method": "POST", "scheme": "http", "client": (client, 12345),
                         "path": "/api/bridges/google_home_bridge/config", "headers": headers}
                receive = mock.AsyncMock(return_value={"type": "http.request", "body": b'{}'})
                send = mock.AsyncMock()
                with (mock.patch("relay.project_spaces.begin_request", return_value=None),
                      mock.patch("relay.bridge_request", return_value={"saved": True}) as dispatch):
                    await app(scope, receive, send)
                    self.assertEqual(send.await_args_list[0].args[0]["status"], expected)
                    self.assertEqual(dispatch.call_count, int(expected == 200))

    async def test_malformed_request_json_returns_http_400_before_dispatch(self):
        from relay import LOCAL, make_app

        core = mock.Mock(offline=False, improvements=None)
        core.auth.return_value = {"id": "desktop-session"}
        app = make_app(core)
        scope = {
            "type": "http", "method": "POST", "scheme": "http", "path": "/api/submit",
            "headers": [(b"host", LOCAL.removeprefix("http://").encode()),
                        (b"origin", LOCAL.encode()), (b"x-relay", b"1"),
                        (b"authorization", b"Bearer test"), (b"content-type", b"application/json")],
        }
        for body in (b'{"prompt":', b'{"prompt":"\xff"}'):
            with self.subTest(body=body):
                receive = mock.AsyncMock(return_value={"type": "http.request", "body": body})
                send = mock.AsyncMock()
                await app(scope.copy(), receive, send)
                start, response = (call.args[0] for call in send.await_args_list)
                self.assertEqual(start["status"], 400)
                self.assertEqual(json.loads(response["body"]), {"error": "Request body is not valid JSON."})
        core.dispatch.assert_not_called()


    async def test_free_vram_requires_signed_in_local_origin(self):
        from relay import LOCAL, make_app

        core = mock.Mock(offline=False, improvements=None)
        core.auth.return_value = {"id": "desktop-session"}
        core.free_idle_vram.return_value = {"modelsUnloaded": 1}
        app = make_app(core)
        remote = "https://relay.example.ts.net"
        for origin, proxy, authorized, expected in (
            (LOCAL, [], True, 200),
            (LOCAL, [], False, 401),
            (remote, [(b"tailscale-user-login", b"relay@example.com")], True, 400),
            (LOCAL, [(b"x-forwarded-for", b"100.64.1.1")], True, 400),
        ):
            with self.subTest(origin=origin, proxy=proxy, authorized=authorized):
                headers = [(b"host", LOCAL.removeprefix("http://").encode()),
                           (b"origin", origin.encode()), (b"x-relay", b"1"),
                           (b"content-type", b"application/json"), *proxy]
                if authorized:
                    headers.append((b"authorization", b"Bearer test"))
                scope = {"type": "http", "method": "POST", "scheme": "http",
                         "path": "/api/free_vram", "headers": headers}
                receive = mock.AsyncMock(return_value={"type": "http.request", "body": b"{}"})
                send = mock.AsyncMock()
                with mock.patch("relay.project_spaces.begin_request", return_value=None):
                    await app(scope, receive, send)
                self.assertEqual(send.await_args_list[0].args[0]["status"], expected)
        core.free_idle_vram.assert_called_once_with({"id": "desktop-session"})


class ToolDrawerClient(unittest.TestCase):
    def test_mobile_telemetry_does_not_force_a_second_header_row(self):
        css = web("style.css")
        page = Page(web("index.html"))
        self.assertIn("PC status", page.ids["telemetry"]["aria-label"])
        self.assertIn("telemetry-icon", web("index.html"))
        self.assertEqual(rule(css, ".top")["flex-wrap"], "nowrap")
        self.assertEqual(rule(css, ".top")["height"], "50px")
        self.assertEqual(rule(css, "#telemetry>.telemetry-icon")["display"], "inline-flex")
        self.assertEqual(rule(css, "#telemetry")["min-height"], "44px")


    @unittest.skipUnless(shutil.which('node'), 'Node.js is unavailable')
    def test_tool_drawer_telemetry_and_preview_safety(self):
        script = r"""
"use strict";
const {readFileSync}=require('node:fs');
const {runInNewContext}=require('node:vm');
const {test}=require('node:test');
const assert=require('node:assert/strict');

const app=readFileSync('web/app.js','utf8');
const range=(start,end)=>app.slice(app.indexOf(start),app.indexOf(end));
const FakeDOMParser=class {
  parseFromString(){
    return {documentElement:this.constructor.svg};
  }
};
const {telemetryVram,artifactKind,safeOutline,diagramSvg,quickToolPrompts}=runInNewContext(
  range('const esc=','const I=')+range('function telemetryVram','function telemetryModel')+
  range('const artifactKind','function artifactCard')+range('const quickToolPrompts','function fillQuickTool')+
  '({telemetryVram,artifactKind,safeOutline,diagramSvg,quickToolPrompts})',
  {DOMParser:FakeDOMParser}
);

test('VRAM thresholds use unrounded memory totals rather than GPU load',()=>{
  const vram=free=>telemetryVram('Name, free VRAM, total VRAM, GPU load\nGPU, '+free+' MiB, 10000 MiB, 100%');
  assert.deepEqual([2501,2500,1000,999].map(n=>vram(n).level),['healthy','elevated','elevated','high']);
  const reading=telemetryVram('Name, free VRAM, total VRAM, GPU load\nGPU, 11571 MiB, 16282 MiB, 99%');
  assert.equal(reading.label,'VRAM 4.6 / 15.9 GB');
  assert.equal(reading.level,'healthy');
  assert.equal(vram(10001),null);
});

test('quick tools have matching composer buttons and editable prompts',()=>{
  const html=readFileSync('web/index.html','utf8');
  const ids=[...html.matchAll(/data-do="quickTool" data-id="([^"]+)"/g)].map(match=>match[1]);
  assert.deepEqual(ids,[...quickToolPrompts.keys()]);
  assert.equal(ids.length,12);
  assert.match(quickToolPrompts.get('mesh'),/STL or 3MF/);
  assert.match(quickToolPrompts.get('barcode'),/QR code/);
  assert.match(quickToolPrompts.get('maker'),/\.3mf.*\.gcode/);
});

test('outline preview copies only SVG geometry and blocks non-path content',()=>{
  const ns='http://www.w3.org/2000/svg';
  const element=(localName,attrs,children=[])=>({
    localName,namespaceURI:ns,children,getAttribute:name=>attrs[name]??null
  });
  const geometry={width:'80mm',height:'40mm',viewBox:'0 0 4 2',onload:'alert(1)'};
  const path=element('path',{d:'M0,0 L4,2 Z',fill:'#030303',style:'fill:url(https://example.com)'});
  FakeDOMParser.svg=element('svg',geometry,[path]);
  const svg=safeOutline('<svg/>');
  assert.match(svg,/<path fill="#030303"/);
  assert.doesNotMatch(svg,/onload|https|style/);
  FakeDOMParser.svg=element('svg',geometry,[path,element('foreignObject',{})]);
  assert.throws(()=>safeOutline('<svg/>'),/Unsupported SVG path/);
  assert.throws(()=>safeOutline('<!DOCTYPE svg>'),/Invalid SVG/);
  assert.equal(artifactKind('Relay-outline (2).svg'),'outline');
  assert.equal(artifactKind('upload.svg'),'');
});

test('diagram export reads only bounded generated Mermaid source and escapes labels',()=>{
  const html='<script>disallowed()</script><pre><code id="source">'+
    '---\ntitle: "Architecture diagram"\n---\nflowchart LR\n'+
    'node1["#60;img src=x#62;"]\nsubgraph group1["APIs"]\nnode2["LM Studio"]\nend\n'+
    'node1 -->|"request"| node2</code></pre>';
  const svg=diagramSvg(html);
  assert.match(svg,/&lt;img src=x&gt;/);
  assert.match(svg,/APIs/);
  const canvasSvg=diagramSvg(html.replaceAll('"','&quot;').replace('id=&quot;source&quot;', 'id="source"'));
  assert.match(canvasSvg,/>LM Studio<\/text>/);
  assert.doesNotMatch(canvasSvg,/&amp;quot;/);
  assert.match(svg,/marker-end="url\(#tip\)"/);
  assert.doesNotMatch(svg,/<script|<img|disallowed/);
  assert.throws(()=>diagramSvg(html.replace('node1 -->','click node1 -->')),/Unsupported/);
  assert.equal(artifactKind('Relay-diagram (1).html'),'diagram');
});
"""
        result = subprocess.run(['node', '-'], input=script, cwd=ROOT, text=True,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class FreeIdleVram(unittest.TestCase):
    def setUp(self):
        from gpu_queue import GPUQueue
        from relay import Relay

        self.gpu = GPUQueue()
        self.core = mock.Mock(offline=False, gpu=self.gpu, lock=threading.RLock())
        self.core.stopping = threading.Event()
        self.core.one.return_value = None
        self.core.studio.active = None
        self.core.studio.loaded_instances.return_value = {"local-a": {}, "local-b": {}}
        self.free = lambda: Relay.free_idle_vram(self.core, {"id": "local"})

    @mock.patch("relay.comfy_runtime.release_idle", return_value=True)
    def test_unloads_under_a_gpu_reservation_and_releases_the_idle_worker(self, release):
        def verify_reservation(_):
            self.assertEqual(self.gpu.status()["kind"], "maintenance")

        self.core.studio.unload_instance.side_effect = verify_reservation
        self.assertEqual(self.free(), {"modelsUnloaded": 2, "workerReleaseRequested": True,
                                       "interrupted": False, "modelError": False})
        self.assertEqual(self.core.studio.unload_instance.call_args_list,
                         [mock.call("local-a"), mock.call("local-b")])
        release.assert_called_once_with()
        self.assertFalse(self.gpu.status()["busy"])

    @mock.patch("relay.comfy_runtime.release_idle")
    def test_busy_queued_and_offline_work_are_preserved(self, release):
        with self.gpu.reserve("chat", "chat") as active:
            with self.assertRaisesRegex(ValueError, "GPU is in use"):
                self.free()
            self.assertFalse(active.cancelled())
        self.core.one.return_value = {"job": 1}
        with self.assertRaisesRegex(ValueError, "current work"):
            self.free()
        self.core.one.return_value = None
        self.core.studio.active = object()
        with self.assertRaisesRegex(ValueError, "LM Studio request"):
            self.free()
        self.core.offline = True
        with self.assertRaisesRegex(ValueError, "offline profile"):
            self.free()
        self.core.studio.loaded_instances.assert_not_called()
        release.assert_not_called()

    @mock.patch("relay.comfy_runtime.release_idle", return_value=True)
    def test_reports_partial_cleanup_and_still_requests_idle_worker_release(self, release):
        self.core.studio.unload_instance.side_effect = [None, ValueError("unconfirmed")]
        result = self.free()
        self.assertEqual(result["modelsUnloaded"], 1)
        self.assertTrue(result["modelError"])
        release.assert_called_once_with()


class PairingSecurity(unittest.TestCase):
    def setUp(self):
        self.now = 1000
        self.cooldown = PairingCooldown(lambda: self.now)
        self.db = sqlite3.connect(":memory:", isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.execute("""CREATE TABLE sessions (
            id TEXT PRIMARY KEY, hash TEXT UNIQUE, scope TEXT, created INTEGER, expires INTEGER)""")
        prepare_pairing_audit(self.db)

    def test_repeated_invalid_pins_raise_a_bounded_cooldown(self):
        for _ in range(4):
            self.cooldown.require_ready()
            self.cooldown.failed()
        for delay in (30, 60, 120, 240, 300, 300):
            self.cooldown.require_ready()
            self.cooldown.failed()
            with self.assertRaisesRegex(ValueError, f"{delay} seconds"):
                self.cooldown.require_ready()
            self.now += delay

    def test_ticket_lockout_applies_across_identities_and_new_tickets(self):
        origin = "https://relay.example.ts.net"
        ticket = dict(origin=origin, code="1234567890", end=self.now + 300)
        for bad_code in ("0000000000", None, 123, "", "x" * 65):
            with self.assertRaisesRegex(ValueError, "Incorrect"):
                self.cooldown.verify_pin(ticket, origin + "|first", bad_code, self.now)
        new_ticket = dict(ticket, code="0123456789")
        with self.assertRaisesRegex(ValueError, "30 seconds"):
            self.cooldown.verify_pin(new_ticket, origin + "|second", "01234-56789", self.now)
        self.now += 30
        self.cooldown.verify_pin(new_ticket, origin + "|second", "01234-56789", self.now)

    def test_attempts_without_a_matching_active_ticket_leave_cooldown_clear(self):
        origin = "https://relay.example.ts.net"
        expired = dict(origin=origin, code="1234567890", end=self.now)
        valid = dict(expired, end=self.now + 300)
        for _ in range(6):
            with self.assertRaisesRegex(ValueError, "Incorrect"):
                self.cooldown.verify_pin(expired, origin + "|phone", "1234567890", self.now)
            with self.assertRaisesRegex(ValueError, "Incorrect"):
                self.cooldown.verify_pin(valid, "https://other.example.ts.net|phone", "1234567890", self.now)
        self.cooldown.verify_pin(valid, origin + "|phone", "1234567890", self.now)

    def test_idle_timeout_and_success_reset_failures(self):
        for reset in (False, True):
            for _ in range(5):
                self.cooldown.failed()
            if reset:
                self.now += 30
                self.cooldown.reset()
            else:
                self.now += 900
            self.cooldown.failed()
            self.cooldown.require_ready()

    def save_device(self, session_id, connection_type="Tailscale", device_label="iPhone"):
        save_paired_session(self.db, session_id=session_id, token_hash=f"hash-{session_id}",
                            scope="remote-origin|identity-hash", created=self.now,
                            expires=self.now + 3600, device_label=device_label,
                            connection_type=connection_type)

    def test_audit_only_stores_fixed_label_transport_and_timestamp(self):
        self.save_device("first")
        self.now += 1
        self.save_device("second", "LAN", pairing_device_label("Android\nprivate-data"))
        prepare_pairing_audit(self.db)
        self.assertEqual(recent_pairing_events(self.db), [
            {"device_label": "Android", "connection_type": "LAN", "timestamp": 1001},
            {"device_label": "iPhone", "connection_type": "Tailscale", "timestamp": 1000},
        ])
        self.assertEqual(pairing_device_label("unknown-private-data"), "Phone browser")

    def test_audit_failure_rolls_back_session(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.save_device("invalid", device_label="arbitrary-private-data")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM sessions").fetchone(), (0,))
        self.assertEqual(recent_pairing_events(self.db), [])

    def test_revocation_invalidates_only_the_selected_remote_token(self):
        self.save_device("first")
        self.save_device("second")
        self.db.execute("INSERT INTO sessions VALUES (?,?,?,?,?)",
                        ("pc", "hash-pc", "desktop", self.now, self.now + 3600))
        self.assertTrue(revoke_paired_session(self.db, "first"))
        self.assertFalse(revoke_paired_session(self.db, "first"))
        self.assertFalse(revoke_paired_session(self.db, "pc"))
        self.assertEqual(self.db.execute("SELECT hash FROM sessions ORDER BY hash").fetchall(),
                         [("hash-pc",), ("hash-second",)])
        self.assertEqual(len(recent_pairing_events(self.db)), 2)

    def test_live_login_and_disconnect_use_the_security_helpers(self):
        from relay import Relay
        from voice_turns import VoiceTurns

        core = Relay.__new__(Relay)
        core.db = self.db
        self.db.row_factory = sqlite3.Row
        core.lock = threading.RLock()
        core.voice_turns = VoiceTurns(core)
        core.offline = False
        core.pairing_cooldown = self.cooldown
        origin = "https://relay.example.ts.net"
        scope = origin + "|phone"
        core.ticket = dict(origin=origin, code="1234567890", end=float("inf"))
        for _ in range(5):
            with self.assertRaisesRegex(ValueError, "Incorrect"):
                core.login(scope, "0000000000")
        with self.assertRaisesRegex(ValueError, "30 seconds"):
            core.login(scope, "1234567890")
        self.now += 30
        token = core.login(scope, "1234567890", "Mobile iPhone")["token"]
        self.assertIsNone(core.ticket)
        with self.assertRaisesRegex(ValueError, "Incorrect"):
            core.login(scope, "1234567890")
        event, = recent_pairing_events(self.db)
        self.assertEqual(event["device_label"], "iPhone")
        self.assertEqual(event["connection_type"], "Tailscale")
        device_id = core.auth(scope, token)["id"]
        with self.assertRaisesRegex(ValueError, "require the PC"):
            core.dispatch("revoke", {"id": device_id}, scope, {"id": device_id})
        core.dispatch("revoke", {"id": device_id}, "desktop", {"id": "pc"})
        self.assertEqual(core.auth(scope, token), {})
        self.assertEqual(recent_pairing_events(self.db), [event])


if __name__ == "__main__":
    unittest.main()
