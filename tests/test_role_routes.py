"""Authenticated role settings and optional text review, no live services."""
import asyncio
import io
import json
from unittest import TestCase, mock

from qwen_runtime import ORA
from tests import test_project_boundaries as boundaries
from tests.test_evidence import CSV, SHARE


class RoleRoutesTests(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict("os.environ", RELAY_OFFLINE="", LM_API_TOKEN=""))
        for name in ("subprocess.Popen", "subprocess.run", "model.HTTPConnection"):
            self.enterContext(mock.patch(name, side_effect=AssertionError("Unexpected device access")))
        self.enterContext(mock.patch("model_results.recent", return_value=[]))
        self.client = boundaries.ProjectBoundaryTests()
        self.addCleanup(self.client.doCleanups)
        self.client.setUp()
        self.core, self.api, self.studio = self.client.r, self.client.api, self.client.model
        self.studio.token = "fixture"
        self.studio.models = mock.Mock(return_value=["simulated", "reason", "alternate"])
        self.rows = [dict(type="llm", key=k, format="gguf", capabilities={"vision":False},
                          loaded_instances=[{"id":k+"-loaded"}]) for k in self.studio.models.return_value]
        self.sent = []
        self.studio.http = self.transport
        self.enterContext(mock.patch("model.Studio.http", side_effect=self.transport))

        # The shared ASGI fixture repeats its one request body on every read.
        # A live connection stays open after the first read until disconnected.
        app = self.client.app
        async def connected(scope, receive, send):
            consumed = False
            async def read():
                nonlocal consumed
                if consumed:
                    await asyncio.Future()
                consumed = True
                return await receive()
            await app(scope, read, send)
        self.client.app = connected

    def transport(self, path, payload=None, **kwargs):
        if path == "/api/v1/models":
            result = {"models":self.rows}
        elif path == "/v1/chat/completions":
            self.sent.append(payload)
            answer = dict(role="assistant", content="Independent assessment.", reasoning_content="PRIVATE")
            result = {"choices":[dict(message=answer, finish_reason="stop")]}
        else:
            raise AssertionError(path)
        return mock.Mock(), io.BytesIO(json.dumps(result).encode())

    def configure(self, reasoning="reason", model="simulated", expected=200):
        self.api("pc", "configure", model=model, reasoning_model=reasoning, expected=expected)

    def roles(self):
        return self.api("pc", "models", details=True)["roleMap"]

    def turn(self, client="pc", **params):
        job = self.api(client, "submit", prompt="What is two plus two?", **params)
        self.studio.steps.append("Four.")
        self.assertTrue(self.core.process_one())
        return self.api(client, "thread", topic=job["topic"])["messages"][-1]

    def review(self, row, *, client="pc", expected=200, **options):
        data = {"id":row["id"], "digest":row.get("reviewDigest", "a"*64), **options}
        return self.api(client, "second_opinion", data=data, expected=expected)

    def assert_hidden(self, row):
        self.assertFalse(row.get("canReview"))
        for field in ("reviewDigest", "reasoningModel", "context", "actor"):
            self.assertNotIn(field, row)

    def test_settings_preserve_profile_history_and_reject_unavailable_reasoner(self):
        initial = self.roles()
        self.assertEqual(initial["profile"], "online")
        self.assertTrue(initial["roles"]["reasoning"]["auto"])
        self.assertEqual(initial["roles"]["reasoning"]["effective"], "simulated")
        self.configure()
        saved = self.roles()
        self.assertGreater(saved["revision"], initial["revision"])
        self.assertEqual(saved["roles"]["reasoning"]["selected"], "reason")
        self.assertEqual(saved["roles"]["reasoning"]["previous"], "")
        self.configure("missing", "alternate", expected=400)
        self.assertEqual(saved, self.roles())
        self.assertEqual(self.api("pc", "restore_model", role="reasoning_model"), {"restored":""})
        self.assertTrue(self.roles()["roles"]["reasoning"]["auto"])

    def test_role_map_is_bound_by_server_and_duplicate_request_keeps_original_revision(self):
        self.configure()
        current = self.roles()
        payload = dict(prompt="Keep this role.", requestId="a"*32, roleMap={"profile":"injected"})
        job = self.api("pc", "submit", **payload)
        bound = self.core.job(job["id"])["context"]["roleMap"]
        self.assertEqual(bound["profile"], current["profile"])
        self.assertEqual(bound["revision"], current["revision"])
        for role, detail in current["roles"].items():
            self.assertEqual(bound["roles"][role]["configId"], detail["configId"])
            self.assertNotIn("reported", bound["roles"][role])
            self.assertNotIn("previous", bound["roles"][role])
        self.configure("alternate")
        self.assertEqual(self.api("pc", "submit", **payload), job)
        self.assertEqual(self.core.job(job["id"])["context"]["roleMap"], bound)
        self.assert_hidden(self.api("pc", "thread", topic=job["topic"])["messages"][0])

    def test_insert_failure_does_not_leave_an_orphaned_configuration_or_revision(self):
        self.core.sql("""CREATE TRIGGER fail_insert BEFORE INSERT ON jobs
                         BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        tables = ("jobs", "role_configurations", "role_revisions")
        before = [self.core.many("SELECT * FROM " + name) for name in tables]
        self.core.persist("model", "alternate")
        payload = dict(prompt="Try once.", requestId="e"*32)
        self.api("pc", "submit", **payload, expected=400)
        self.assertFalse(self.core.db.in_transaction)
        self.assertEqual(before, [self.core.many("SELECT * FROM " + name) for name in tables])
        self.core.sql("DROP TRIGGER fail_insert")
        task = self.api("pc", "submit", **payload)
        bound = self.core.job(task["id"])["context"]["roleMap"]
        self.assertEqual(bound["roles"]["chat"]["selected"], "alternate")

    def test_automatic_vision_accepts_only_local_metadata_and_keeps_original_binding(self):
        payload = {"details":True, "roleMap":{"vision":"fake"}, "models":[{"capabilities":{"vision":True}}]}
        first = self.api("pc", "models", **payload)["roleMap"]
        self.assertFalse(first["roles"]["vision"]["resolved"])
        task = self.api("pc", "submit", prompt="Describe a triangle.")
        self.rows[0]["capabilities"]["vision"] = True
        refreshed = self.roles()
        self.assertTrue(refreshed["roles"]["vision"]["resolved"])
        self.assertEqual(refreshed["roles"]["vision"]["effective"], "simulated")
        self.assertGreater(refreshed["revision"], first["revision"])
        old = self.core.job(task["id"])["context"]["roleMap"]
        self.assertFalse(old["roles"]["vision"]["resolved"])
        self.assertEqual(old["revision"], first["revision"])

    def test_offline_settings_and_review_stay_in_the_active_profile(self):
        self.configure()
        online = self.roles()
        row = self.turn()
        with mock.patch.object(self.core, "offline", True), mock.patch.dict(
                "os.environ", RELAY_OFFLINE_MODELS='["simulated","alternate"]'):
            self.configure("alternate")
            offline = self.roles()
            self.assertEqual(offline["profile"], "offline")
            self.assertEqual(offline["roles"]["reasoning"]["selected"], "alternate")
            self.assertEqual(offline["roles"]["reasoning"]["previous"], "")
            self.review(row, expected=400)
            self.assertEqual(self.review(self.turn(), role="reasoning")["model"], "alternate-loaded")
        self.assertEqual(self.roles(), online)
        self.assertEqual(len(self.sent), 1)

    def test_explicit_review_is_ephemeral_and_requests_only_one_loaded_instance(self):
        self.configure()
        row = self.turn()
        self.assertEqual(self.sent, [])
        self.assertTrue(row["canReview"])
        self.assertRegex(row["reviewDigest"], "^[a-f0-9]{64}$")
        self.assertEqual(row["reviewChatModel"], ORA)
        self.assertNotIn("reasoningModel", row)
        self.rows.append(dict(type="llm", key=ORA, format="gguf", loaded_instances=[{"id":ORA}]))
        before = self.core.db.total_changes
        self.review(row, role="reasoning", expected=400)
        self.assertEqual(self.sent, [])

        result = self.review(row)
        self.assertEqual((result["role"], result["model"]), ("chat", ORA))
        self.assertEqual(result["digest"], row["reviewDigest"])
        self.assertFalse(result["verified"])
        self.assertEqual(result["text"], "Independent assessment.")
        self.assertNotIn("PRIVATE", json.dumps(result))
        payload, = self.sent
        self.assertNotIn("tools", payload)
        self.assertEqual(payload["model"], ORA)
        self.assertEqual(self.core.db.total_changes, before)
        self.assertEqual(self.api("pc", "thread", topic=row["topic"])["messages"], [row])

    def test_review_requires_active_original_pc_session_and_denies_paired_requests(self):
        self.configure()
        row = self.turn()
        self.review(row, client="first", expected=400)
        paired = self.turn("first")
        self.assert_hidden(paired)
        self.assertNotIn("roleMap", self.core.job(paired["id"])["context"])
        self.review(paired, client="first", expected=400)
        for name in ("models", "configure", "restore_model"):
            self.api("first", name, details=True, model="alternate", role="reasoning_model", expected=400)
        other = self.core.login("desktop", self.core.pin)["token"]
        with mock.patch.dict(self.client.tokens, pc=other):
            message = self.api("pc", "thread", topic=row["topic"])["messages"][0]
            self.assert_hidden(message)
            self.review(row, expected=400)
        self.core.sql("UPDATE sessions SET expires=0 WHERE id=?", self.client.actors["pc"])
        self.review(row, expected=401)
        self.assertEqual(self.sent, [])

    def test_automatic_or_identical_roles_hide_alternate_and_stale_inputs_block_review(self):
        row = self.turn()
        self.assertTrue(row["canReview"])
        self.assertNotIn("reasoningModel", row)
        self.review(row, role="reasoning", expected=400)
        self.configure("simulated")
        self.assertNotIn("reasoningModel", self.turn())
        for field in (dict(digest="0"*64), dict(model="reason"), dict(role="tools"), dict(tools=[])):
            self.review(row, expected=400, **field)
        self.core.update(row["id"], answer="Changed")
        self.review(row, expected=400)
        self.assertEqual(self.sent, [])

    def test_verified_calculation_and_agent_turns_never_offer_text_review(self):
        name = self.api("pc", "upload?name=log.csv", data=CSV)["name"]
        job = self.api("pc", "submit", prompt=SHARE, files=[name])
        self.assertTrue(self.core.process_one())
        checked = self.api("pc", "thread", topic=job["topic"])["messages"][0]
        self.assertEqual(checked["evidence"]["status"], "checked")
        for row in (checked, self.turn(mode="agent")):
            self.assert_hidden(row)
            self.review(row, expected=400)
        self.assertEqual(self.sent, [])
