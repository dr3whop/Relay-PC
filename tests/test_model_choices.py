"""Model choices are profile settings. These tests never contact a model server."""
from unittest import TestCase
from unittest.mock import patch

from model_choices import pick_loaded
from tests.test_relay import Base
from qwen_runtime import ORA


class LoadedModelRoutingTests(TestCase):
    def test_calibration_retries_a_truncated_reasoning_probe(self):
        import json
        from model import Studio
        from model_choices import _probe

        model = "candidate"
        rows = [self.model(model, 6, context=8192)]
        model += "-resident"
        studio = Studio()
        steps = [dict(tool="diagram", arguments=dict(source="Start -> Review -> End")),
                 dict(tool="validate_config", arguments=dict(text='{"ready":true}'))]

        def response(content, finish="stop"):
            return {"choices":[{"finish_reason":finish,"message":{"content":content}}]}

        with patch.object(studio, "_intent_response", side_effect=[
                response("", "length"), response('{"ready":true}'),
                response(json.dumps({"intent":"tools","confidence":.95,"steps":steps})),
        ]) as complete:
            profile = _probe(studio, model, rows, lambda: False)
        self.assertTrue(profile["verified"])
        self.assertTrue(profile["quickReasoning"])
        self.assertEqual(complete.call_args_list[1].args[1]["reasoning_effort"], "none")
        self.assertEqual(complete.call_args_list[2].args[1]["model"], model)

    @staticmethod
    def model(key, size, *, vision=False, tools=False, context=16384, loaded=True):
        return dict(key=key, type="llm", format="gguf", size_bytes=size,
                    capabilities=dict(vision=vision, trained_for_tool_use=tools),
                    loaded_instances=[dict(id=key + "-resident",
                                           config=dict(context_length=context))] if loaded else [])

    def test_quick_chat_prefers_smaller_general_model_with_headroom(self):
        active = self.model("qwen-35b", 35)
        coder = self.model("qwen-coder", 3)
        small = self.model("qwen-4b", 4, context=2048)
        medium = self.model("qwen-9b", 9)
        self.assertEqual(pick_loaded([coder, active, small, medium], "qwen-35b", "quick chat",
                                     min_context=4096), "qwen-9b-resident")

    def test_vision_requires_images_and_tools_capability_when_needed(self):
        current = self.model("qwen-chat", 12)
        eye = self.model("gemma-vision", 8, vision=True)
        both = self.model("qwen-vl", 7, vision=True, tools=True)
        unloaded = self.model("gemma-xl", 30, vision=True, tools=True, loaded=False)
        rows = [current, eye, both, unloaded]
        self.assertEqual(pick_loaded(rows, "qwen-chat", "vision", tools=True), "qwen-vl-resident")
        self.assertEqual(pick_loaded([current, eye, unloaded], "qwen-chat", "vision", tools=True),
                         "qwen-chat")

    def test_coding_ignores_unloaded_models_and_ambiguous_ids(self):
        coder = self.model("qwen-coder", 14)
        large = self.model("codestral", 22, loaded=False)
        duplicate = self.model("embedding", 2)
        duplicate.update(type="embedding", loaded_instances=coder["loaded_instances"])
        self.assertEqual(pick_loaded([coder, large], "qwen-chat", "code"), "qwen-coder-resident")
        self.assertEqual(pick_loaded([coder, large, duplicate], "qwen-chat", "code"), "qwen-chat")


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

    def test_calibration_changes_primary_only_after_verified_probes(self):
        from model_choices import load_primary

        self.r.persist("model", ORA)
        profile = dict(context=8192, structured=True, reasoning="none", vision=False, verified=True)
        with patch("model.Studio._model_management", return_value={"models": []}), patch(
                "model_choices._probe", side_effect=[ValueError("No verified route"), profile]):
            result = self.pc("calibrate_model", model="beta")
            self.assertFalse(result["verified"])
            self.assertEqual(self.r.pref("model"), ORA)
            result = self.pc("calibrate_model", model="beta")
        self.assertTrue(result["verified"])
        self.assertEqual(self.r.studio.primary_model, "beta")
        self.r.studio.primary_model = ORA
        load_primary(self.r)
        self.assertEqual(self.r.studio.primary_model, "beta")
        self.assertEqual(self.r.studio.primary_profile["context"], 8192)

    def test_residency_is_independent_of_the_available_catalog(self):
        with patch.object(self.r.studio, "loaded_instances", side_effect=[{}, {ORA: {}}, ValueError]) as native:
            self.assertEqual(self.pc("models"), {"models": self.models})
            native.assert_not_called()
            self.assertEqual(self.pc("models", residency=True), {"models": self.models, "loaded_models": []})
            self.assertEqual(self.pc("models", residency=True), {"models": self.models, "loaded_models": [ORA]})
            self.assertEqual(self.pc("models", residency=True), {"models": self.models, "loaded_models": None})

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

    def test_queue_uses_ora_and_preserves_existing_desktop_preferences(self):
        self.pc("configure", model="alpha", agent_model="beta", vision_model="eye-a")
        task = self.pc("submit", prompt="Hello", mode="agent")
        self.pc("configure", model="gamma", agent_model="gamma", vision_model="eye-b")
        self.pc("restore_model", role="model")
        original = self.r.job(task["id"])
        self.assertEqual(original["model"], ORA)
        self.assertEqual(original["context"]["vision_model"], "eye-a")

    def test_configuring_ora_syncs_models_before_saving(self):
        self.models.append(ORA)
        with patch.object(self.r.studio, "sync_ora") as sync:
            self.pc("configure", model=ORA)
        sync.assert_called_once()
        self.assertEqual(self.r.pref("model"), ORA)

    def test_configuring_ora_does_not_unload_while_relay_has_gpu_work(self):
        self.models.append(ORA)
        with (self.r.gpu.reserve("busy", "chat"),
              patch.object(self.r.studio, "sync_ora") as sync,
              self.assertRaisesRegex(ValueError, "current Relay tasks")):
            self.pc("configure", model=ORA)
        sync.assert_not_called()
        self.assertNotEqual(self.r.pref("model"), ORA)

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
