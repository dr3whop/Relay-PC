"""One-shot local guidance via the actual Relay routes. Native effects are fakes."""
from contextlib import nullcontext
import unittest
from unittest.mock import Mock, patch

import test_desktop_auto as prior
import live_desktop as live


class LiveTests(unittest.TestCase):
    pc = prior.DesktopAutoTests.pc
    thread = prior.DesktopAutoTests.thread
    submit = prior.DesktopAutoTests.submit
    denied = prior.DesktopAutoTests.denied
    dispatch = prior.DesktopAutoTests.dispatch
    run_steps = prior.DesktopAutoTests.run_steps

    def setUp(self):
        prior.DesktopAutoTests.setUp(self)
        self.body.update(desktopAuto="live", desktopLive=True, desktopGuide=False, desktopEpoch=self.r.desktop_epoch)
        self.watch = Mock()
        self.monitor = self.enterContext(patch("live_overlay.watch", return_value=nullcontext(self.watch)))
        self.models = self.enterContext(patch("live_desktop._loaded", return_value="local"))
        self.api._window_class.return_value = "custom"
        self.api._user32.WindowFromPoint.return_value = 42
        self.enterContext(patch("window_control.client_rect", return_value=(0,0,640,480)))
        self.enterContext(patch("window_control.target", side_effect=lambda target, **kw: target))
        self.enterContext(patch("live_desktop.time.sleep"))
        self.enterContext(patch("window_control.activate", return_value=prior.EDITOR))
        self.preview = self.enterContext(patch("window_control.check_preview"))
        self.verify = self.enterContext(patch("desktop_plan.check_target", return_value=("ok", "Field")))
        self.readback = self.enterContext(patch("desktop_plan.check_result", return_value=("complete", "Visible")))
        self.point = self.enterContext(patch("live_desktop.locate", return_value=prior.CLICK))
        self.capture.side_effect = lambda *a, **kw: prior.window_control.Frame(
            (640, 480), f"frame {len(self.sent)}".encode(), 42)

    def test_epoch_permission_and_scope_are_explicit(self):
        self.denied("submit", {k:v for k,v in self.body.items() if k!="desktopGuide"})
        for bad in (dict(desktopEpoch="old"), dict(desktopAuto=True), dict(desktopGuide=1),
                    dict(desktopLive=False), dict(desktopScope="entire"), dict(desktopRemember=True),
                    dict(mode="agent"), dict(desktopAuto="continue")):
            self.denied("submit", self.body | bad)
        self.assertFalse(self.r.desktop.grants)
        self.assertFalse(self.r.desktop.tasks)
        self.assertFalse(self.monitor.called)

    def test_guide_never_dispatches_or_leaves_a_grant(self):
        self.submit(desktopGuide=True)
        active = self.thread()["messages"][-1]
        self.assertEqual(active["liveWindow"], prior.EDITOR.name)
        self.assertTrue(self.pc("progress", id=self.jid)["desktopGuide"])
        result = self.run_steps()
        self.assertEqual(result["state"], "done", result)
        self.assertTrue(result["desktopLive"])
        self.assertTrue(result["desktopGuide"])
        self.assertNotIn("liveWindow", result)
        self.watch.show.assert_any_call(prior.CLICK, guide=True)
        self.assertFalse(self.apply.called or self.propose.called)
        self.assertIsNone(self.thread().get("desktopAccess"))
        self.denied("submit", self.body | dict(topic=self.topic))
        self.assertNotIn(self.window["id"], str(self.r.job(self.jid)))

    def test_guide_refuses_input_and_changed_frame(self):
        self.point.return_value = prior.TYPE
        self.submit(desktopGuide=True)
        self.assertEqual(self.run_steps()["state"], "failed")
        self.assertFalse(self.sent)
        self.assertFalse(self.watch.show.call_args_list[-1].kwargs.get("guide"))

    def test_stale_guide_never_marks(self):
        self.preview.side_effect = ValueError("stale")
        self.submit(desktopGuide=True)
        self.assertEqual(self.run_steps()["state"], "failed")
        self.assertFalse(any(call.kwargs.get("guide") for call in self.watch.show.call_args_list))

    def test_single_use_actions_rechecked(self):
        self.submit(prompt="Click the field and type Example")
        result = self.run_steps(prior.CLICK, prior.TYPE, prior.DONE)
        self.assertEqual(result["state"], "done", result)
        self.assertEqual(self.sent, [prior.CLICK, prior.TYPE])
        self.assertEqual(self.verify.call_count, 2)
        self.readback.assert_called_once()
        self.assertFalse(self.r.desktop.grants)
        self.assertNotIn("liveWindow", result)

    def test_stop_between_preview_and_input(self):
        def takeover(target, frame, action, stage, guard, commit, **kwargs):
            self.monitor.call_args.args[1]()
            commit(lambda: self.sent.append(action))
        self.apply.side_effect = takeover
        self.submit()
        self.assertEqual(self.run_steps(prior.CLICK)["state"], "cancelled")
        self.assertFalse(self.sent)

    def test_unverified_control_and_unverified_result(self):
        self.verify.return_value = ("adjust", "Wrong field")
        self.submit()
        self.assertEqual(self.run_steps(prior.CLICK)["state"], "failed")
        self.assertFalse(self.sent)
        self.body["window"] = self.pc("desktop_windows")["windows"][0]["id"]
        self.verify.return_value = ("ok", "Ready")
        self.readback.return_value = ("incomplete", "No change")
        self.submit()
        self.assertEqual(self.run_steps(prior.CLICK, prior.DONE)["state"], "failed")
        self.assertEqual(self.sent, [prior.CLICK])

    def test_unrequested_typing_never_sent(self):
        self.submit(prompt="Click the box")
        self.assertEqual(self.run_steps(prior.CLICK, prior.TYPE)["state"], "failed")
        self.assertEqual(self.sent, [prior.CLICK])

    def test_truncated_value_is_not_authorized(self):
        self.submit(prompt="Enter R-728 in the code field")
        self.assertEqual(self.run_steps(prior.CLICK, prior.TYPE | {"text":"R-72"})["state"], "failed")
        self.assertEqual(self.sent, [prior.CLICK])

    def test_cannot_fall_back_when_clicked_edit_loses_focus(self):
        self.api._window_class.side_effect = lambda handle: "Edit" if handle.value==99 else "button"
        self.api._user32.WindowFromPoint.return_value = 99
        self.submit(prompt="Type Example")
        self.assertEqual(self.run_steps(prior.CLICK, prior.TYPE)["state"], "failed")
        self.assertEqual(self.sent, [prior.CLICK])

    def test_late_autofill_is_not_overwritten(self):
        self.api._window_class.return_value = "Edit"
        self.submit(prompt="Enter Example")
        with patch("window_control.focused_control", return_value=42), \
             patch("live_desktop._edit_matches",side_effect=[True,False]):
            self.assertEqual(self.run_steps(prior.CLICK, prior.TYPE)["state"], "failed")
        self.assertEqual(self.sent, [prior.CLICK])

    def test_native_field_must_match_click_before_typing(self):
        self.api._window_class.return_value = "Edit"
        self.api._user32.WindowFromPoint.return_value = 999
        self.submit(prompt="Enter Example")
        with patch("window_control.focused_control", return_value=42), \
             patch("window_control.client_rect", return_value=(0,0,640,480)):
            self.assertEqual(self.run_steps(prior.CLICK, prior.TYPE)["state"], "failed")
        self.assertEqual(self.sent, [prior.CLICK])

    def test_confirmed_focus_updates_proposal_without_replaying_click(self):
        self.api._window_class.return_value = "Edit"
        self.capture.side_effect = lambda *a, **kw: prior.window_control.Frame(
            (640, 480), b"frame", 42, (("Edit", 100, 150),))
        self.submit(prompt="Type Example")
        with patch("window_control.focused_control", return_value=42), \
             patch("live_desktop._edit_matches") as read:
            result = self.run_steps(prior.CLICK, prior.CLICK)
        self.assertEqual(result["state"], "failed")
        self.assertEqual(self.sent, [prior.CLICK])
        first, second = self.propose.call_args_list
        self.assertTrue(first.args[-1])
        self.assertFalse(second.args[-1])
        self.assertIn("has keyboard focus", second.args[4][-1])
        self.assertNotIn("has keyboard focus", first.args[4][-1])
        read.assert_not_called()

    def test_failed_readback_stops_before_other_steps(self):
        self.api._window_class.return_value = "Edit"
        self.api._user32.WindowFromPoint.return_value = 42
        self.submit(prompt="Enter Example")
        with patch("window_control.focused_control", return_value=42), \
             patch("window_control.client_rect", return_value=(0,0,640,480)), \
             patch("live_desktop._edit_matches",side_effect=[True,True,False]) as match:
            result = self.run_steps(prior.CLICK, prior.TYPE, prior.DONE)
            self.assertEqual(result["state"], "failed", result)
            match.assert_called_with(42, "Example")
        self.assertEqual(self.sent, [prior.CLICK, prior.TYPE])
        self.assertFalse(self.readback.called)

    def test_duplicate_input_cannot_replay(self):
        self.submit()
        self.assertEqual(self.run_steps(prior.CLICK, prior.CLICK)["state"], "failed")
        self.assertEqual(self.sent, [prior.CLICK])

    def test_changed_focus_ends_run(self):
        self.api.active_root_handle.return_value = prior.OTHER.handle
        self.submit()
        self.assertEqual(self.run_steps(prior.CLICK)["state"], "failed")
        self.assertFalse(self.sent)

    def test_revoke_queued_task(self):
        self.submit()
        self.pc("desktop_access", topic=self.topic, op="revoke")
        self.assertEqual(self.r.job(self.jid)["state"], "cancelled")
        self.assertFalse(self.r.process_one())

    def test_busy_or_paused_gpu_never_defers_unattended_input(self):
        self.r.gpu.set_paused(True)
        self.denied("submit", self.body)
        self.r.gpu.set_paused(False)
        with self.r.gpu.reserve("another-job", "chat"):
            self.denied("submit", self.body)
        self.submit()
        self.denied("submit", self.body | {"window":self.other["id"]})
        self.r.gpu.set_paused(True)
        self.assertEqual(self.run_steps()["state"], "failed")
        self.assertFalse(self.monitor.called or self.sent)

    def test_delayed_job_cannot_arm(self):
        self.submit()
        self.r.desktop.tasks[self.jid].arm_by = 0
        self.assertEqual(self.run_steps()["state"], "failed")
        self.assertFalse(self.capture.called or self.sent)

    def test_mismatched_guide_flag_cannot_start_act(self):
        self.submit(desktopGuide=True)
        self.r.desktop.tasks[self.jid].guide = False
        self.assertEqual(self.run_steps(prior.CLICK)["state"], "failed")
        self.assertFalse(self.capture.called or self.sent)

    def test_changed_title_cannot_become_a_new_target(self):
        from dataclasses import replace
        self.submit()
        with patch("window_control.activate", return_value=replace(prior.EDITOR, title="Different")):
            self.assertEqual(self.run_steps(prior.CLICK)["state"], "failed")
        self.assertFalse(self.capture.called or self.sent)

    def test_practice_command_cannot_skip_guide_restriction(self):
        self.submit(prompt="Fill local print form: Part=Tray; Planned_g=240; Used_g=306", desktopGuide=True)
        with patch("local_form.execute") as adapter:
            self.assertEqual(self.run_steps()["state"], "failed")
            adapter.assert_not_called()
        self.assertFalse(self.sent)


class PreviewTests(unittest.TestCase):
    def test_preview_never_redirects_the_installed_profile(self):
        from pathlib import Path
        import relay
        root = Path.cwd()
        with patch.dict("os.environ", {"LOCALAPPDATA": str(root)}):
            self.assertEqual(relay.startup_home(["--live-preview"]),
                             root/"RelayDevelopment"/"LivePreview"/"RelayPC")
            self.assertEqual(relay.startup_home([]), root/"RelayPC")
            with self.assertRaises(SystemExit):
                relay.startup_home(["--live-preview", "../RelayPC"])
        with patch.dict("os.environ", {"LOCALAPPDATA": ""}):
            with self.assertRaises(SystemExit):
                relay.startup_home(["--live-preview"])


class CatalogTests(unittest.TestCase):
    def test_loaded_instance_required(self):
        row = dict(type="llm", format="gguf", key="model", capabilities={"vision":True},
                   loaded_instances=[{"id":"instance"}])
        with patch("vision_models._records", return_value=[row]):
            self.assertEqual(live._loaded(None,"model"), "instance")
            self.assertEqual(live._loaded(None,"instance"), "instance")
            with self.assertRaises(ValueError):
                live._loaded(None,"other")
            row["format"]="api"
            with self.assertRaises(ValueError):
                live._loaded(None,"model")
            row.update(format="gguf", loaded_instances=[])
            with self.assertRaises(ValueError):
                live._loaded(None,"model")
