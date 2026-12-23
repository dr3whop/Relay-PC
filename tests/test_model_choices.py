"""Model choices are profile settings. These tests never contact a model server."""
from unittest.mock import patch

from test_relay import Base


class ModelChoiceTests(Base):
    def setUp(self):
        super().setUp()
        self.owner = self.r.auth("desktop", self.r.login("desktop", self.r.pin)["token"])
        self.models = ["alpha", "beta", "gamma"]
        self.eyes = ["eye-a", "eye-b"]
        self.catalog = self.enterContext(patch.object(self.r.studio, "models", return_value=self.models))
        self.enterContext(patch("model_choices.vision_models", return_value=self.eyes))
        self.enterContext(patch("relay.model_guide", return_value={"vision_models":self.eyes}))

    def pc(self, method, **data):
        return self.r.dispatch(method, data, "desktop", self.owner)

    def previous(self):
        return self.pc("models", details=True)["previous"]

    def test_private_draft_key_survives_role_switch_and_offline_mode(self):
        original = self.pc("home")["draftScope"]
        self.assertRegex(original, "^[a-f0-9]{64}$")
        self.assertNotIn(self.owner["id"], original)
        self.pc("configure", model="alpha", vision_model="eye-a")
        self.pc("configure", model="alpha", vision_model="eye-b")
        self.assertEqual(self.pc("home")["draftScope"], original)
        self.assertEqual(self.r.home(False, self.owner)["draftScope"], "")
        self.assertEqual(self.r.home(True)["draftScope"], "")
        other = self.r.auth("desktop", self.r.login("desktop", self.r.pin)["token"])
        self.assertNotEqual(self.r.home(True, other)["draftScope"], original)
        with patch.object(self.r, "offline", True):
            self.assertEqual(self.pc("home")["draftScope"], original)

    def test_one_level_per_role_and_noop_save(self):
        self.pc("configure", model="alpha", agent_model="beta", vision_model="eye-a")
        self.assertEqual(self.previous(), {"agent_model":"", "vision_model":""})
        self.assertNotIn("previous", self.pc("models"))
        self.pc("configure", model="beta", vision_model="eye-b")
        self.pc("configure", model="beta", fast=False)
        self.assertEqual(self.previous(), {"agent_model":"", "vision_model":"eye-a", "model":"alpha"})
        self.assertEqual(self.pc("restore_model", role="model"), {"restored":"alpha"})
        self.assertEqual(self.r.pref("agent_model"), "beta")
        self.assertEqual(self.r.pref("vision_model"), "eye-b")
        self.assertEqual(self.r.pref("response_speed"), "default")
        with self.assertRaises(ValueError):
            self.pc("restore_model", role="model")
        self.assertEqual(self.pc("restore_model", role="agent_model"), {"restored":""})
        self.assertEqual(self.pc("restore_model", role="vision_model"), {"restored":"eye-a"})
        self.assertEqual(self.previous(), {})

    def test_missing_candidate_lost_capability_and_bad_settings_are_atomic(self):
        self.pc("configure", model="alpha", vision_model="eye-a")
        self.pc("configure", model="beta", vision_model="eye-b")
        self.eyes.remove("eye-a")
        self.models.remove("alpha")
        before = self.r.many("SELECT * FROM prefs ORDER BY k")
        for role in ("model", "vision_model", "../prefs", None, []):
            with self.assertRaises(ValueError):
                self.pc("restore_model", role=role)
        for change in ({"vision_model":"eye-a"}, {"fast":0}, {"agent_model":"alpha"}, {"agent_model":None}):
            with self.assertRaises(ValueError):
                self.pc("configure", model="gamma", **change)
        self.assertEqual(self.r.many("SELECT * FROM prefs ORDER BY k"), before)

    def test_rejected_phone_and_expired_owner(self):
        self.pc("configure", model="alpha")
        self.pc("configure", model="beta")
        self.r.sql("DELETE FROM sessions")
        self.catalog.reset_mock()
        with self.assertRaises(ValueError):
            self.pc("restore_model", role="model")
        for method in ("configure", "models", "restore_model"):
            with self.assertRaises(ValueError):
                self.r.dispatch(method, {"model":"gamma", "role":"model"}, "mobile", {"id":"paired"})
        self.catalog.assert_not_called()
        self.assertEqual(self.r.pref("model"), "beta")

    def test_offline_choices_do_not_change_online_rollback(self):
        self.pc("configure", model="alpha")
        self.pc("configure", model="beta")
        with patch.object(self.r, "offline", True):
            self.assertEqual(self.previous(), {})
            self.pc("configure", model="gamma")
            self.pc("configure", model="alpha")
            self.assertEqual(self.pc("restore_model", role="model"), {"restored":"gamma"})
        self.assertEqual(self.r.pref("model"), "beta")
        self.assertEqual(self.previous(), {"model":"alpha"})

    def test_queue_uses_original_model_and_vision(self):
        self.pc("configure", model="alpha", agent_model="beta", vision_model="eye-a")
        task = self.pc("submit", prompt="Hello", mode="agent")
        self.pc("configure", model="gamma", agent_model="gamma", vision_model="eye-b")
        self.pc("restore_model", role="model")
        original = self.r.job(task["id"])
        self.assertEqual(original["model"], "beta")
        self.assertEqual(original["context"]["vision_model"], "eye-a")

    def test_failed_write_rolls_back_current_and_history(self):
        self.pc("configure", model="alpha")
        persist = self.r.persist
        def fail(key, value):
            if key == "agent_model":
                raise OSError("Simulated write failure")
            persist(key, value)
        with patch.object(self.r, "persist", side_effect=fail), self.assertRaises(OSError):
            self.pc("configure", model="beta", agent_model="gamma")
        self.assertEqual(self.r.pref("model"), "alpha")
        self.assertEqual(self.previous(), {})
