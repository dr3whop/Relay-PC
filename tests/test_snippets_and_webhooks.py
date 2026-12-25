from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import hmac
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from snippet_vault import MissingVariablesError, SnippetVault, render_template
from webhook_bridge import WebhookBridge, WebhookRejected, verify_webhook_signature


class SnippetVaultTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "private" / "snippets.json"
        self.vault = SnippetVault(self.path)

    def test_starters_and_persistent_crud(self):
        self.assertEqual(
            [item.title for item in self.vault.search()],
            ["3D Print Check", "Traceback Fix", "Code Review", "Summarize Page", "Music Track"],
        )
        snippet = self.vault.add(
            "Release Notes", "Draft an update for {{audience}}.",
            category="Writing", tags=[" Changelog ", "Update", "Update"],
        )
        reopened = SnippetVault(self.path)
        self.assertEqual(reopened.get(snippet.id), snippet)
        self.assertEqual(snippet.tags, ("Changelog", "Update"))
        self.assertEqual(snippet.variables, ("audience",))
        self.assertEqual(reopened.search("release audience", category="WRITING", tag="update"), [snippet])
        self.assertEqual(reopened.search(tag="other"), [])

        updated = reopened.update(snippet.id, title="Release Summary", tags=[])
        self.assertEqual(self.vault.get(snippet.id), updated)
        self.assertEqual(updated.category, "Writing")
        self.assertEqual(updated.body, snippet.body)
        self.assertEqual(updated.tags, ())
        reopened.delete(snippet.id)
        reopened.delete("code-review")
        with self.assertRaises(KeyError):
            self.vault.get(snippet.id)
        self.assertEqual(self.vault.search("code review"), [])

    def test_substitution_uses_one_snapshot_and_leaves_replacement_text_literal(self):
        clipboard = Mock(return_value="Copied {{topic}}")
        vault = SnippetVault(self.path, clipboard=clipboard)
        item = vault.add("Test", "{{clipboard}} on {{date}} at {{time}}: {{ topic }} / {{clipboard}}")
        result = vault.render(item.id, {"topic": "café"}, now=datetime(2026, 12, 25, 9, 8, 7))
        self.assertEqual(result, "Copied {{topic}} on 2026-12-25 at 09:08:07: café / Copied {{topic}}")
        clipboard.assert_called_once_with()
        clipboard.reset_mock()
        self.assertEqual(render_template("{{clipboard}}", {"clipboard": ""}, clipboard=clipboard), "")
        clipboard.assert_not_called()

    def test_reports_unique_missing_variables(self):
        with self.assertRaises(MissingVariablesError) as caught:
            render_template("{{who}} {{clipboard}} {{who}} {{when}}", clipboard=lambda: None)
        self.assertEqual(caught.exception.variables, ("who", "clipboard", "when"))

    def test_concurrent_instances_preserve_all_updates(self):
        def save(index):
            vault = SnippetVault(self.path, include_starters=False)
            return vault.add(f"Snippet {index}", "Test body").id

        with ThreadPoolExecutor(max_workers=6) as pool:
            ids = set(pool.map(save, range(18)))
        self.assertEqual({item.id for item in self.vault.search()}, ids)

    def test_failed_replace_preserves_existing_json(self):
        original = self.vault.add("Original", "Existing text")
        with patch("snippet_vault.os.replace", side_effect=OSError("replace failed")):
            with self.assertRaises(OSError):
                self.vault.update(original.id, title="Changed")
        self.assertEqual(self.vault.get(original.id), original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])


class WebhookBridgeTests(unittest.TestCase):
    secret = b"local-testing-key"
    now = 1_800_000_000

    def setUp(self):
        self.handler = Mock(side_effect=lambda event: event)
        self.wall = Mock(return_value=self.now)
        self.tick = Mock(return_value=10)
        self.bridge = WebhookBridge(
            self.secret, {("n8n", "workflow.ready"): self.handler},
            replay_window_seconds=60, rate_limit=2, rate_window_seconds=10,
            max_body_bytes=1024, clock=self.wall, monotonic=self.tick,
        )

    def request(self, *, timestamp=None, delivery_id="sample", source="n8n", event="workflow.ready"):
        stamp = str(self.now if timestamp is None else timestamp)
        body = json.dumps(
            {"source": source, "event": event, "data": {"name": "Example"}, "id": delivery_id}
        ).encode()
        return body, stamp, self.sign(body, stamp)

    def sign(self, body, timestamp):
        message = timestamp.encode("ascii") + b"." + body
        return "sha256=" + hmac.digest(self.secret, message, "sha256").hex()

    def dispatch(self, request):
        body, timestamp, signature = request
        return self.bridge.dispatch(body, timestamp=timestamp, signature=signature)

    def assert_rejected(self, code, request):
        with self.assertRaises(WebhookRejected) as caught:
            self.dispatch(request)
        self.assertEqual(caught.exception.code, code)

    def test_raw_body_signature_matches_github_documentation_vector(self):
        body = b"Hello, World!"
        secret = "It's a Secret to Everybody"
        digest = "757107ea0eb2509fc211221cce984b8a37570b6d7586c22c46f4379c8b043e17"
        self.assertTrue(verify_webhook_signature(body, "sha256=" + digest, secret))
        self.assertFalse(verify_webhook_signature(body, digest, "wrong key"))
        self.assertFalse(verify_webhook_signature(body, "sha256=" + "é" * 64, secret))
        self.assertFalse(verify_webhook_signature(body, digest, ""))

    def test_signature_covers_raw_body_and_timestamp_and_uses_allowlist(self):
        body, timestamp, signature = self.request(source=" N8N ", event="Workflow.Ready")
        self.assertTrue(verify_webhook_signature(body, signature, self.secret, timestamp=timestamp))
        self.assert_rejected("invalid_signature", (body + b" ", timestamp, signature))
        self.assert_rejected("invalid_signature", (body, str(self.now + 1), signature))
        raw_signature = hmac.digest(self.secret, body, "sha256").hex()
        self.assert_rejected("invalid_signature", (body, timestamp, raw_signature))
        self.assert_rejected("unknown_route", self.request(event="different"))
        self.handler.assert_not_called()

        event = self.dispatch((body, timestamp, signature))
        self.handler.assert_called_once_with(event)
        self.assertEqual((event.source, event.event), ("n8n", "workflow.ready"))
        self.assertEqual(event.timestamp, self.now)
        self.assertEqual(event.delivery_id, "sample")
        self.assertEqual(event.data, {"name": "Example"})

    def test_rejects_expired_future_and_malformed_timestamps(self):
        self.assert_rejected("expired_timestamp", self.request(timestamp=self.now - 61))
        self.assert_rejected("expired_timestamp", self.request(timestamp=self.now + 61))
        self.assert_rejected("invalid_timestamp", self.request(timestamp="01"))
        self.handler.assert_not_called()
        self.dispatch(self.request(timestamp=self.now - 60))

    def test_replay_and_rate_limiting(self):
        request = self.request()
        self.dispatch(request)
        body, stamp, sig = request
        self.assert_rejected("replay", (body, stamp, sig.removeprefix("sha256=").upper()))
        self.assert_rejected("replay", self.request(timestamp=self.now + 1))
        self.dispatch(self.request(delivery_id="another"))
        next_request = self.request(delivery_id="next")
        self.assert_rejected("rate_limit", next_request)
        self.tick.return_value += 10
        self.dispatch(next_request)
        self.assertEqual(self.handler.call_count, 3)

    def test_concurrent_replays_dispatch_only_once(self):
        request = self.request(delivery_id=None)

        def deliver(_index):
            try:
                self.dispatch(request)
            except WebhookRejected as error:
                return error.code
            return "accepted"

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(deliver, range(12)))
        self.assertEqual(results.count("accepted"), 1)
        self.assertEqual(results.count("replay"), 11)
        self.handler.assert_called_once()

    def test_rejects_oversize_and_ambiguous_json(self):
        stamp = str(self.now)
        self.assert_rejected("invalid_body", (b" " * 1025, stamp, ""))
        body = b'{"source":"n8n","event":"workflow.ready","event":"unknown"}'
        self.assert_rejected("invalid_event", (body, stamp, self.sign(body, stamp)))
        self.handler.assert_not_called()


if __name__ == "__main__":
    unittest.main()
