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
import sqlite3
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


class SubmitBoundary(unittest.IsolatedAsyncioTestCase):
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

        core = Relay.__new__(Relay)
        core.db = self.db
        self.db.row_factory = sqlite3.Row
        core.lock = threading.RLock()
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
