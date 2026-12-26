"""Versioned role assignments in isolated profiles. Catalog data is entirely synthetic."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import model_choices
from relay import Relay
import role_registry as registry
from tests.test_access import ScriptedStudio


def catalog(model="alpha", vision=True, context=8192):
    return [dict(key=model, type="llm", format="gguf", quantization={"name":"Q4_K_M"},
                 capabilities=dict(vision=vision, trained_for_tool_use=True, reasoning=False),
                 loaded_instances=[dict(id=model + "-1", engine=dict(name="test", version="1.2"),
                                       config=dict(context_length=context, parallel=1))])]


class RoleRegistryTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.studio = ScriptedStudio()
        self.studio.models = mock.Mock(side_effect=AssertionError("Unexpected model discovery"))
        self.restart()
        self.addCleanup(lambda: self.core.close())

    def restart(self):
        if hasattr(self, "core"):
            self.core.close()
        self.core = Relay(self.root, self.studio)
        registry.migrate(self.core.db)

    def set_prefs(self, **values):
        for key, value in values.items():
            self.core.sql("INSERT OR REPLACE INTO prefs VALUES(?,?)", key, value)

    def test_migration_is_transactional_repeatable_and_never_requires_prefs(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("BEGIN")
        registry.migrate(db)
        registry.migrate(db)
        self.assertEqual(db.execute("SELECT count(*) FROM role_revisions").fetchone()[0], 0)
        self.assertEqual(db.execute("SELECT count(*) FROM role_configurations").fetchone()[0], 0)
        db.rollback()
        self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='role_revisions'").fetchone())
        self.set_prefs(model="alpha", private_note="hidden")
        before = self.core.many("SELECT * FROM prefs")
        registry.migrate(self.core.db)
        self.assertEqual(self.core.many("SELECT * FROM prefs"), before)
        self.assertNotIn("hidden", json.dumps(registry.current(self.core)))
        self.assertEqual(self.core.many("SELECT * FROM prefs"), before)
        self.studio.models.assert_not_called()
        self.assertEqual(self.studio.requests, [])

    def test_empty_and_automatic_roles_never_fabricate_an_installation(self):
        blank = registry.current(self.core)
        self.assertEqual(set(blank["roles"]), {"chat","tools","vision","reasoning"})
        for role, item in blank["roles"].items():
            self.assertEqual(item["auto"], role != "chat")
            self.assertIsNone(item["configId"])
            self.assertIsNone(item["effective"])
            self.assertIsNone(item["previous"])
            self.assertFalse(item["resolved"])
        self.set_prefs(model="alpha")
        active = registry.current(self.core)["roles"]
        for role in ("tools", "reasoning"):
            self.assertTrue(active[role]["auto"])
            self.assertEqual(active[role]["effective"], "alpha")
            self.assertEqual(active[role]["configId"], active["chat"]["configId"])
        self.assertTrue(active["vision"]["auto"])
        self.assertFalse(active["vision"]["resolved"])
        self.assertIsNone(active["vision"]["configId"])

    def test_job_binding_is_detached_and_history_survives_role_switch_and_restart(self):
        self.set_prefs(model="alpha", agent_model="alpha", vision_model="eye-a", reasoning_model="beta")
        original = registry.current(self.core)
        pinned = registry.bind(self.core)
        self.assertEqual(pinned["revision"], original["revision"])
        self.assertEqual(pinned["roles"]["reasoning"]["effective"], "beta")
        for item in pinned["roles"].values():
            self.assertFalse({"reported","previous","previousConfigId","changedAt"} & item.keys())
        self.set_prefs(vision_model="eye-b", **{"previous.vision_model":"eye-a"})
        updated = registry.current(self.core)
        self.assertEqual(updated["revision"], original["revision"] + 1)
        old = original["roles"]["vision"]
        new = updated["roles"]["vision"]
        self.assertEqual((new["previous"], new["previousConfigId"]), ("eye-a", old["configId"]))
        self.assertEqual(new["revision"], old["revision"] + 1)
        self.assertNotEqual(new["configId"], old["configId"])
        self.assertEqual(pinned["roles"]["vision"]["selected"], "eye-a")
        for role in ("chat","tools","reasoning"):
            self.assertEqual(updated["roles"][role], original["roles"][role])
        self.restart()
        self.assertEqual(registry.current(self.core), updated)
        pinned["roles"]["chat"]["selected"] = "tampered"
        self.assertEqual(registry.at(self.core, original["revision"]), original)

    def test_profile_scoped_configuration_ids_revisions_and_rollback_preferences(self):
        self.set_prefs(model="alpha", agent_model="beta", reasoning_model="gamma",
                       **{"previous.reasoning_model":"", "offline.model":"alpha",
                          "offline.reasoning_model":"delta", "previous.offline.reasoning_model":"alpha"})
        online = registry.current(self.core)
        self.assertEqual(online["roles"]["reasoning"]["previous"], "")
        with mock.patch.object(self.core, "offline", True):
            offline = registry.current(self.core)
            self.assertEqual((online["profile"], offline["profile"]), ("online", "offline"))
            self.assertEqual(offline["revision"], 1)
            self.assertEqual(offline["roles"]["tools"]["effective"], "alpha")
            self.assertEqual(offline["roles"]["reasoning"]["selected"], "delta")
            self.assertEqual(offline["roles"]["reasoning"]["previous"], "alpha")
            self.assertNotEqual(offline["roles"]["chat"]["configId"], online["roles"]["chat"]["configId"])
            updated = registry.observe(self.core, catalog())
            self.assertEqual(updated["revision"], 2)
            self.assertEqual(registry.at(self.core, 1), offline)
        self.assertEqual(registry.current(self.core), online)
        with self.assertRaises(ValueError):
            registry.at(self.core, 2)

    def test_legacy_model_choices_restore_preserves_independent_roles_and_auto(self):
        self.studio.models.side_effect = None
        self.studio.models.return_value = ["alpha", "beta", "gamma"]
        self.set_prefs(model="alpha", agent_model="", vision_model="eye-a")
        before = registry.current(self.core)
        model_choices.configure(self.core, dict(model="beta", agent_model="gamma"))
        changed = registry.current(self.core)
        self.assertEqual(changed["roles"]["chat"]["previous"], "alpha")
        self.assertEqual(changed["roles"]["tools"]["previous"], "")
        self.assertEqual(changed["roles"]["tools"]["previousConfigId"], before["roles"]["chat"]["configId"])
        self.assertEqual(changed["roles"]["reasoning"]["effective"], "beta")
        self.assertEqual(changed["roles"]["vision"], before["roles"]["vision"])
        model_choices.restore(self.core, "agent_model")
        restored = registry.current(self.core)
        self.assertTrue(restored["roles"]["tools"]["auto"])
        self.assertEqual(restored["roles"]["tools"]["effective"], "beta")
        self.assertIsNone(restored["roles"]["tools"]["previous"])
        model_choices.restore(self.core, "model")
        self.assertEqual(registry.current(self.core)["roles"]["chat"]["configId"],
                         before["roles"]["chat"]["configId"])

    def test_reported_runtime_settings_change_ids_without_rewriting_history(self):
        self.set_prefs(model="alpha", reasoning_model="beta")
        initial = registry.current(self.core)
        sample = registry.observe(self.core, catalog())
        self.assertEqual(sample, registry.observe(self.core, catalog()))
        self.assertNotEqual(initial["roles"]["chat"]["configId"], sample["roles"]["chat"]["configId"])
        self.assertEqual(sample["roles"]["vision"]["effective"], "alpha")
        self.assertTrue(sample["roles"]["vision"]["auto"])
        info = sample["roles"]["chat"]["reported"]
        self.assertEqual((info["engine"], info["version"], info["quantization"]), ("test","1.2","Q4_K_M"))
        self.assertEqual(info["context_length"], 8192)
        self.assertTrue(info["trained_for_tool_use"])
        self.assertFalse(info["reasoning"])
        changed = registry.observe(self.core, catalog(context=16384))
        self.assertNotEqual(changed["roles"]["chat"]["configId"], sample["roles"]["chat"]["configId"])
        self.assertEqual(changed["roles"]["reasoning"], sample["roles"]["reasoning"])
        self.assertEqual(registry.at(self.core, sample["revision"]), sample)
        self.assertEqual(registry.current(self.core), changed)
        self.studio.models.assert_not_called()

    def test_only_explicit_capability_and_unambiguous_instance_metadata_are_recorded(self):
        self.set_prefs(model="alpha")
        for rows in (catalog(vision=False), catalog(vision=1), catalog(vision="true"),
                     catalog() + catalog(), [], [{"type":"embedding", "key":"alpha"}]):
            self.assertFalse(registry.observe(self.core, rows)["roles"]["vision"]["resolved"])
        rows = catalog()
        rows[0]["loaded_instances"].append(dict(id="alpha-2", config=dict(context_length=4096)))
        choice = registry.observe(self.core, rows)
        self.assertNotIn("context_length", choice["roles"]["chat"]["reported"])
        self.set_prefs(model="alpha-2")
        alias = registry.observe(self.core, rows)["roles"]["chat"]["reported"]
        self.assertEqual((alias["key"], alias["context_length"]), ("alpha", 4096))

    def test_catalog_paths_credentials_and_test_claims_do_not_enter_the_registry(self):
        self.set_prefs(model="alpha")
        rows = catalog() + catalog("private-extra-model")
        rows[0].update(file="private-location", token="private-credential", tested=True, sha256="f"*64)
        rows[0]["loaded_instances"][0]["config"].update(prompt="private-text", context_length=True)
        rows[0]["loaded_instances"][0]["engine"]["version"] = "C:/private/runtime"
        original = deepcopy(rows)
        result = registry.observe(self.core, rows)
        self.assertEqual(original, rows)
        material = json.dumps([result, self.core.many("SELECT * FROM role_configurations"),
                               self.core.many("SELECT * FROM role_revisions")])
        for field in ("private", "sha256", "tested", "context_length", "f"*64):
            self.assertNotIn(field, material)
        with self.assertRaises(ValueError):
            registry.observe(self.core, {"rows":rows})

    def test_bind_and_configuration_creation_roll_back_with_submission(self):
        self.set_prefs(model="alpha")
        original = registry.current(self.core)
        self.core.sql("BEGIN IMMEDIATE")
        self.set_prefs(model="beta")
        temporary = registry.bind(self.core)
        self.assertTrue(self.core.db.in_transaction)
        self.assertEqual(temporary["roles"]["chat"]["effective"], "beta")
        self.core.db.rollback()
        self.assertEqual(registry.current(self.core), original)
        self.assertEqual(self.core.many("SELECT * FROM role_configurations WHERE model='beta'"), [])
        self.core.sql("""CREATE TRIGGER fail_role_map BEFORE INSERT ON role_revisions
                         BEGIN SELECT RAISE(ABORT, 'simulated failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            registry.observe(self.core, catalog())
        self.assertFalse(self.core.db.in_transaction)
        self.assertEqual(registry.current(self.core), original)
        self.assertEqual(self.core.one("SELECT count(*) n FROM role_configurations")["n"], 1)

    def test_repeated_concurrent_captures_and_non_model_settings_do_not_churn_revisions(self):
        self.set_prefs(model="alpha", agent_model="alpha")
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _:registry.current(self.core), range(12)))
        self.assertTrue(all(item == results[0] for item in results))
        self.set_prefs(display_name="Local", response_speed="default")
        self.assertEqual(registry.current(self.core), results[0])
        for table in ("role_revisions", "role_configurations"):
            self.assertEqual(self.core.one(f"SELECT count(*) n FROM {table}")["n"], 1)
        for revision in (0, True, -1, 1.0, "1", None, 2**63):
            with self.assertRaises(ValueError):
                registry.at(self.core, revision)
