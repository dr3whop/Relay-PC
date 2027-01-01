"""Listener-free tests of the selected-file action through authenticated ASGI."""
import asyncio
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import project_spaces
from relay import LOCAL, Relay, digest, key, make_app
import repository_manifest
from tests.test_access import ScriptedStudio


class SelectedManifestTests(TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.root = home / "repo"
        self.meta = self.root / ".git"
        (self.meta / "refs" / "heads").mkdir(parents=True)
        (self.meta / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (self.meta / "refs" / "heads" / "main").write_text("a" * 40 + "\n", encoding="utf-8")
        self.sources = {"app.py": b"from helper import call\r\n", "helper.py": b"def call():\n    return 1\n"}
        for path, raw in self.sources.items():
            (self.root / path).write_bytes(raw)
        (self.root / "not_selected.py").write_text("private_label = True\n", encoding="utf-8")
        self.core = Relay(home / "profile", ScriptedStudio())
        self.addCleanup(self.core.close)
        self.token = self.core.login("desktop", self.core.pin)["token"]
        self.actor = self.core.auth("desktop", self.token)
        self.draft = key()
        grant = self.core.dispatch("access", dict(op="add", draft=self.draft,
                                   path=str(self.root), write=False), "desktop", self.actor)
        self.root_id = grant["roots"][0]["id"]
        self.body = dict(op="git-manifest", root=self.root_id, topic="", draft=self.draft,
                         branch="main", commit="a" * 40, files=list(self.sources))
        self.app = make_app(self.core)

    def request(self, *, body=None, token=None, version="0", project="owner", origin=LOCAL, login=""):
        async def exchange():
            encoded = json.dumps(self.body if body is None else body).encode()
            headers = {
                "host": origin.split("://", 1)[1], "origin": origin, "x-relay": "1",
                "authorization": "Bearer " + (self.token if token is None else token),
                "content-type": "application/json", "x-relay-project": project,
                "x-relay-version": version,
            }
            if login:
                headers["tailscale-user-login"] = login
            scope = {"type": "http", "http_version": "1.1", "method": "POST", "scheme": "http",
                     "path": "/api/connections", "raw_path": b"/api/connections", "query_string": b"",
                     "root_path": "", "server": ("127.0.0.1", 80), "client": ("127.0.0.1", 1),
                     "headers": [(name.encode(), value.encode()) for name, value in headers.items()]}
            response = []

            async def receive():
                return {"type": "http.request", "body": encoded, "more_body": False}

            async def send(message):
                response.append(message)

            await self.app(scope, receive, send)
            return response[0]["status"], json.loads(response[1]["body"])

        return asyncio.run(exchange())

    def test_read_only_manifest_has_exact_observations_and_no_other_reads(self):
        with (mock.patch.object(repository_manifest, "_read_selected",
                                wraps=repository_manifest._read_selected) as read,
              mock.patch("subprocess.Popen", side_effect=AssertionError("Unexpected process"))):
            status, result = self.request()
        self.assertEqual(status, 200, result)
        self.assertEqual(result, {"kind": "observed_snapshot", "branch": "main", "commit": "a" * 40,
                                 "files": [{"path": path, "bytes": len(raw), "sha256": sha256(raw).hexdigest()}
                                           for path, raw in self.sources.items()]})
        self.assertEqual([call.args[1] for call in read.call_args_list], list(self.sources) * 2)
        self.assertNotIn(str(self.root), json.dumps(result))
        self.assertEqual(self.core.studio.requests, [])
        self.assertEqual(self.core.many("SELECT id FROM jobs"), [])
        self.assertEqual({path: (self.root / path).read_bytes() for path in self.sources}, self.sources)

    def test_deny_paired_foreign_stale_project_and_revoked_before_source_read(self):
        other_token = self.core.login("desktop", self.core.pin)["token"]
        origin = "https://fixture.relay.ts.net"
        login = "pair-test@example.invalid"
        scope = origin + "|" + digest(login)
        self.core.ticket = {"origin": origin, "code": "123456", "end": 9999999999}
        paired_token = self.core.login(scope, "123456")["token"]
        with mock.patch.object(repository_manifest, "_read_selected",
                               side_effect=AssertionError("Unexpected source read")) as read:
            self.assertIn(self.request(token=paired_token, origin=origin, login=login)[0], (400, 403))
            self.assertEqual(self.request(token=other_token)[0], 400)
            selected = project_spaces.dispatch(self.core, self.actor,
                                               {"op": "create", "version": 0, "name": "Fixture workspace"})
            self.assertEqual(self.request()[0], 400)
            self.assertEqual(self.request(version="1", project=selected["project"])[0], 400)
            project_spaces.dispatch(self.core, self.actor, {"op": "select", "version": 1, "project": "owner"})
            self.assertEqual(self.request(version="2", body=dict(self.body, draft=key()))[0], 400)
            self.core.dispatch("access", dict(op="remove", draft=self.draft, root=self.root_id),
                               "desktop", self.actor)
            self.assertEqual(self.request(version="2")[0], 400)
            read.assert_not_called()

    def test_stale_branch_oversize_and_bad_selection_are_rejected_before_content(self):
        with mock.patch.object(repository_manifest, "_read_selected",
                               side_effect=AssertionError("Unexpected source read")) as read:
            for files in (["app.py"], ["app.py", "APP.py"], ["app.py", "../outside.py"]):
                self.assertEqual(self.request(body=dict(self.body, files=files))[0], 400)
            (self.root / "helper.py").write_bytes(b"#" * 24000)
            self.assertEqual(self.request()[0], 400)
            (self.root / "helper.py").write_bytes(self.sources["helper.py"])
            (self.meta / "refs" / "heads" / "other").write_text("a" * 40 + "\n", encoding="utf-8")
            (self.meta / "HEAD").write_text("ref: refs/heads/other\n", encoding="utf-8")
            self.assertEqual(self.request()[0], 400)
            read.assert_not_called()

    def test_late_edit_and_post_read_revocation_discard_manifest(self):
        real_read = repository_manifest._read_selected
        order = []

        def read_then_edit(root, path, stamp, remaining):
            raw = real_read(root, path, stamp, remaining)
            if path == "helper.py":
                (self.root / "app.py").write_bytes(b"changed = True\n")
            return raw

        with mock.patch.object(repository_manifest, "_read_selected", side_effect=read_then_edit):
            status, problem = self.request()
        self.assertEqual(status, 400)
        self.assertEqual(set(problem), {"error"})
        (self.root / "app.py").write_bytes(self.sources["app.py"])

        def read_then_revoke(root, path, stamp, remaining):
            raw = real_read(root, path, stamp, remaining)
            order.append(path)
            if len(order) == 4:
                self.core.dispatch("access", dict(op="remove", draft=self.draft, root=self.root_id),
                                   "desktop", self.actor)
            return raw

        with mock.patch.object(repository_manifest, "_read_selected", side_effect=read_then_revoke):
            status, problem = self.request()
        self.assertEqual(order, list(self.sources) * 2)
        self.assertEqual(status, 400)
        self.assertEqual(set(problem), {"error"})
