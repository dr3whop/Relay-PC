import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import ace_music
import capability_registry
import git_connection
import orchestrator
import self_doc_sync
from self_routing_audit import Attempt, RoutingAudit, report
import self_test_runner
import self_vram_advisor
import source_improvements


class SelfToolsTests(unittest.TestCase):
    def test_audit_records_real_pass_outcomes_without_tool_args(self):
        client = SimpleNamespace(ora_cold_route=False)
        expected = dict(tool="media_gallery", arguments={"private": "fixture"})
        with patch.object(orchestrator, "_classify_utility",
                          side_effect=[TimeoutError(), ((expected,), False)]):
            route = orchestrator._route_utility(client, "Ora", "private prompt", "", ("media_gallery",), lambda: False)
        audit = RoutingAudit()
        audit.record("owner", route.attempts, (step["tool"] for step in route.steps), route.fallback)
        rows = audit.recent("owner")
        self.assertEqual([(row["number"], row["outcome"]) for row in rows[0]["attempts"]],
                         [(1, "timeout"), (2, "matched")])
        self.assertEqual(rows[0]["tools"], ["media_gallery"])
        self.assertNotIn("private", json.dumps(rows))
        self.assertFalse(audit.recent("other"))
        audit.record("owner", [Attempt(1, "matched", 20)], iter(["self_routing_audit"]), "")
        self.assertEqual(audit.recent("owner"), rows)
        for _ in range(18):
            audit.record("owner", [Attempt(1, "no_match", 100)], (), "pass_3_audit")
        self.assertEqual(len(audit.recent("owner")), 12)
        self.assertEqual(audit.recent("owner")[0]["fallback"], "pass_3_audit")

    def test_review_uses_the_idle_source_controller_without_auto_apply(self):
        with tempfile.TemporaryDirectory() as folder:
            core = SimpleNamespace(lock=threading.RLock(), pref=Mock(return_value="Ora"),
                                   wake=threading.Event(), routing_audit=RoutingAudit())
            controller = object.__new__(source_improvements.Controller)
            controller.core = core
            controller.routing_review = controller.proposal = controller.handoff = controller.task = None
            controller.pending = Path(folder) / "pending.json"
            controller._current = Mock()
            controller._idle_locked = Mock(side_effect=[False, True])
            controller._launch = Mock()
            controller._auto_apply = Mock(return_value=True)
            core.improvements = controller
            actor = {"id": "owner", "_version": 2}
            core.routing_audit.record("owner", [Attempt(1, "matched", 10)], ("media_gallery",), "")
            self.assertIn("Queued", report(core, actor, "propose")["review"])
            controller.idle()
            controller._launch.assert_not_called()
            controller.idle()
            args = controller._launch.call_args.args
            self.assertEqual(args[3], actor)
            self.assertIn("capability_registry.py", args[5])
            self.assertEqual(args[7:], (False, False))
            controller._auto_apply.assert_not_called()
            self.assertIsNone(controller.routing_review)

    def test_invalid_chain_is_rejected_before_starting_container(self):
        with self.assertRaisesRegex(ValueError, "declared downstream"):
            self_test_runner.run("media_gallery", "self_doc_sync")

    @unittest.skipUnless(os.name == "nt", "Windows AppContainer")
    def test_real_appcontainer_reads_fixed_individual_and_linked_contracts(self):
        individual = self_test_runner.run("media_gallery")
        self.assertEqual(individual["tools"], ["media_gallery"])
        chain = self_test_runner.run("clipboard_history", "bambu_print_studio")
        self.assertEqual(chain["result"], "passed")
        self.assertEqual(chain["selection_passes"], [1, 2])
        self.assertEqual(chain["tools"], ["clipboard_history", "bambu_print_studio"])
        self.assertIn("an attachment or its filename",
                      chain["required_inputs_without_fixture_data"]["bambu_print_studio"])

    def test_doc_sync_links_guides_and_saved_prs(self):
        changes = b"abcd123\tMedia dashboard (#244)\n123abcd\tNo PR suffix"
        with patch.object(git_connection, "_git", side_effect=[b"ab\nab", changes]) as git:
            result = self_doc_sync.report("self_routing_audit")
        self.assertTrue(result["matches_saved_main"])
        self.assertEqual([p["pr"] for p in result["merged_prs"]], [244])
        self.assertEqual(result["downstream"], ["self_test_runner", "self_doc_sync"])
        self.assertTrue(result["guide_sections"])
        self.assertTrue(all("fetch" not in call.args for call in git.call_args_list))

    def test_vram_cleanup_requires_idle_lease_and_preserves_ora(self):
        from gpu_queue import GPUQueue
        gpu = GPUQueue()
        studio = Mock()
        studio._model_management.return_value = {"models": [
            {"key": "qwen4-35b-a3b-ora", "type": "llm", "format": "gguf", "loaded_instances": [
                {"id": "qwen4-35b-a3b-ora", "config": {"context_length": 4096}}]}]}
        core = SimpleNamespace(gpu=gpu, studio=studio, routing_audit=RoutingAudit())
        core.routing_audit.record("owner", [Attempt(1, "matched", 30, 1024)], ("media_gallery",), "")
        with (patch.object(self_vram_advisor, "collect_system_health_snapshot", return_value={"gpus": []}),
              patch.object(self_vram_advisor.comfy_runtime, "release_idle", return_value=True) as comfy,
              patch.object(ace_music, "release_idle_owned", return_value=False) as ace,
              patch.object(ace_music, "worker_status", return_value={"state": "idle"}),
              patch.object(self_vram_advisor.comfy_runtime, "worker_status", return_value={"state": "idle"})):
            with gpu.reserve("render", "image"):
                busy = self_vram_advisor.report(core, {"id": "test", "actor": "owner"}, "cleanup")
                self.assertIn("waiting", busy["cleanup"])
                comfy.assert_not_called()
                ace.assert_not_called()
            idle = self_vram_advisor.report(core, {"id": "test", "actor": "owner"}, "cleanup")
        comfy.assert_called_once_with()
        ace.assert_called_once_with()
        self.assertEqual(idle["ora"], {"loaded": True, "context_limit_tokens": 4096, "active_context_tokens": None,
                                      "recent_route_prompt_tokens": 1024, "recent_route_context_percent": 25})
        self.assertTrue(idle["cleanup"]["comfyui_cache_release_requested"])
        self.assertTrue(all(not call.args for call in studio._model_management.call_args_list))

    def test_user_started_ace_worker_cannot_receive_cleanup(self):
        with patch.object(ace_music, "_idle_child", None), patch.object(ace_music, "_call") as call:
            self.assertFalse(ace_music.release_idle_owned())
        call.assert_not_called()

    def test_self_tools_are_dispatched_only_in_pc_personal(self):
        for tool in orchestrator._SELF_UTILITIES:
            self.assertIn(tool, capability_registry.TOOLS)
            self.assertNotIn(tool, orchestrator._eligible_utilities(paired=True))
        with (patch.object(orchestrator.project_spaces, "require_current") as guard,
              patch.object(self_doc_sync, "report", return_value={"fixture": "ok"})):
            selected = {"prompt": "check docs", "origin": "desktop", "project": "owner",
                        "actor": "owner", "context": {"chatUtilityVersion": 2,
                        "chatUtility": {"tool": "self_doc_sync", "arguments": {}}}}
            core = object()
            answer, artifact = orchestrator.execute_utility(core, selected)
            guard.assert_called_once_with(core, {"id": "owner", "_version": 2}, "owner", 2)
            self.assertIn("**Fixture** · ok", answer)
            self.assertIsNone(artifact)
            with self.assertRaisesRegex(ValueError, "Personal"):
                orchestrator.execute_utility(core, dict(selected, origin="paired"))


if __name__ == "__main__":
    unittest.main()
