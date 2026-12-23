"""Static release checks. No browser, native APIs, network or app imports.

These catch specific source regressions. They do not measure rendered layout,
the accessibility tree, speech output or keyboard behavior. Run the Access
drill in docs/EVALUATION.md as a separate manual release check.
"""
import ast
from html.parser import HTMLParser
from pathlib import Path
import re
import unittest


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


if __name__ == "__main__":
    unittest.main()
