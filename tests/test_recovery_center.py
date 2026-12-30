import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import recovery_center
import source_update
from relay import ROOT, Relay, make_app
from starlette.testclient import TestClient


class RecoveryTests(TestCase):
    def setUp(self):
        scratch = self.enterContext(TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, {"RELAY_OFFLINE": "1"}))
        self.root = Path(scratch)
        app = self.root / "app"
        app.mkdir()
        self.core = Relay(self.root / "profile")
        self.closed = False
        self.addCleanup(lambda: self.closed or self.core.close())
        self.center = recovery_center.Center(self.core, app)
        self.core.recovery = self.center
        self.token = self.core.login("desktop", self.core.pin)["token"]
        self.actor = self.core.auth("desktop", self.token)

    def call(self, **data):
        return self.center.dispatch("desktop", self.actor, data, True)

    def seal(self):
        self.core.close()
        self.closed = True
        with mock.patch("recovery_center.app_snapshot", return_value=("a" * 40, {"relay.py": b"fixture"})):
            return self.center.finish()

    def test_snapshot_checks_every_profile_and_app_file(self):
        (self.center.profile / "opaque.bin").write_bytes(b"fixture")
        slot = self.seal()
        proof = recovery_center.verify(slot)
        self.assertEqual(proof["revision"], "a" * 40)
        self.assertEqual(proof["profile"]["opaque.bin"], source_update.digest(b"fixture"))
        (slot / "profile" / "opaque.bin").unlink()
        with self.assertRaises(ValueError):
            recovery_center.verify(slot)

    def test_offline_restore_reopens_project_file_on_its_own_listener(self):
        import project_spaces
        import recovery_drill
        import space_files

        selection = project_spaces.dispatch(self.core, self.actor, {"op": "create", "name": "Workshop", "version": 0})
        space_files.upload(self.core, self.actor, selection["project"], selection["version"],
                           "restorable.txt", b"synthetic project file")
        self.core.close()
        self.closed = True
        # The drill loads code from the restored app. Build the fixture from
        # source directories so the test also works in an unpacked checkout.
        app = self.root / "app"
        files = {str(p.relative_to(ROOT).as_posix()): p.read_bytes()
                 for pattern in ("*.py", "web/*", "noca_win/*.py", "tools/*.py")
                 for p in ROOT.glob(pattern) if p.is_file()}
        source_update.tree(app, files)
        with mock.patch("recovery_center.app_snapshot", return_value=("a" * 40, files)):
            slot = self.center.finish()
        result = recovery_drill.drill(slot)
        self.assertEqual((result["http"], result["files"]), (200, 1))
        self.assertEqual(source_update.inventory(slot / "profile"), source_update.inventory(self.center.profile))

    def test_rejects_schema_mismatch_even_when_inventory_matches(self):
        slot = self.seal()
        path = slot / "manifest.json"
        proof = source_update.read(path)
        proof["schema"] = "unexpected"
        source_update.record(path, proof)
        with self.assertRaises(ValueError):
            recovery_center.verify(slot)

    def test_failed_attempt_keeps_verified_backup_and_reports_failure(self):
        slot = self.seal()
        with mock.patch("recovery_center.app_snapshot", side_effect=PermissionError("private path")):
            self.center.finish_safely()
        self.assertEqual(self.center.latest()[0], slot)
        self.assertEqual(source_update.read(self.center.folder() / "attempt.json")["state"], "failed")
        output = (self.center.folder() / "attempt.json").read_text()
        self.assertNotIn("private path", output)

    def test_disk_full_stops_before_any_profile_copy(self):
        self.core.close()
        self.closed = True
        with (mock.patch("recovery_center.app_snapshot", return_value=("a" * 40, {"relay.py": b"x"})),
              mock.patch("recovery_center.shutil.disk_usage", return_value=mock.Mock(free=0)),
              mock.patch("recovery_center.source.preserve") as preserve):
            with self.assertRaisesRegex(ValueError, "Free disk space"):
                self.center.finish()
            preserve.assert_not_called()

    def test_reviews_are_one_time_and_wait_for_gpu(self):
        review = self.call(op="review", action="backup")
        with self.core.gpu.reserve("fixture", "chat"):
            with self.assertRaisesRegex(ValueError, "Finish active"):
                self.call(op="apply", token=review["token"])
        self.assertFalse(self.core.stopping.is_set())
        with self.assertRaisesRegex(ValueError, "Review"):
            self.call(op="apply", token=review["token"])
        review = self.call(op="review", action="backup")
        self.assertEqual(self.call(op="apply", token=review["token"]), {"restart": True})
        self.assertTrue(self.center.handoff)

    def test_paired_cannot_get_diagnostics_or_review_backups(self):
        self.assertEqual(self.center.dispatch("paired", {}, {}, True), {"listener": "ready", "paired": True})
        with self.assertRaisesRegex(ValueError, "on the PC"):
            self.center.dispatch("paired", self.actor, {"op": "diagnostics"}, True)

    def test_cached_http_diagnostics_do_not_contain_local_paths_or_secrets(self):
        self.core.sql("INSERT OR REPLACE INTO prefs(k,v) VALUES(?,?)", "private_fixture", "secret-fixture")
        headers = {"Origin": "http://127.0.0.1:8765", "X-Relay": "1", "Authorization": "Bearer " + self.token}
        with TestClient(make_app(self.core), base_url="http://127.0.0.1:8765") as client:
            result = client.post("/api/recovery", json={"op": "diagnostics"}, headers=headers)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertNotIn("secret-fixture", result.text)
            self.assertNotIn(self.token, result.text)
            self.assertNotIn("profile", result.text)
            cached = client.post("/api/recovery", json={}, headers=headers).json()
            self.assertEqual(cached, result.json())

    def test_never_terminates_a_media_listener_without_a_child_handle(self):
        import comfy_runtime

        with (mock.patch.dict(os.environ, {"RELAY_OFFLINE": "0"}),
              mock.patch.dict(comfy_runtime._CHILDREN, {}, clear=True),
              mock.patch("comfy_runtime.HTTPConnection") as connection):
            with self.assertRaisesRegex(ValueError, "No Relay-owned"):
                comfy_runtime.restart_owned_idle(lambda: None)
            connection.assert_not_called()

    def test_owner_selects_cadence_without_interrupting_current_work(self):
        self.assertEqual(self.call(op="policy", days=3, quota_gib=2)["policy"], {"days": 3, "quota_gib": 2})
        self.assertTrue(self.center.due())
        with self.core.gpu.reserve("fixture", "chat"):
            self.assertFalse(self.center.due())
