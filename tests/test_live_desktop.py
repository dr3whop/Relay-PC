"""One-shot local guidance via the actual Relay routes. Native effects are fakes."""
from contextlib import nullcontext
import unittest
from unittest.mock import Mock, patch

from tests import test_desktop_auto as prior
import live_desktop as live


class ScreenContextTests(unittest.TestCase):
    def test_formats_bounded_screenshot_evidence(self):
        button = dict(kind="button", label="  Export\n PDF ", bounds=[30, 60, 300, 150])
        field = dict(kind="input", label="Name", bounds=[30, 200, 400, 280], value="private")
        data = dict(window_title="Guessed title", controls=[
            button, button, field, dict(kind="button", bounds=[False, 0, 100, 100]),
            dict(kind="link", bounds=[100, 0, 50, 50]), None],
            errors=[" Disk\n full ", "Disk full", "", None, "X" * 250])
        self.assertEqual(live._format_screen_context(data, "  Active\twindow  "), dict(
            window_title="Active window", controls=[
                dict(kind="button", label="Export PDF", bounds=[30, 60, 300, 150]),
                dict(kind="input", label="Name", bounds=[30, 200, 400, 280])],
            errors=["Disk full", "X" * 180]))

    def test_malformed_model_response_preserves_verified_title(self):
        with patch("desktop_plan.generate", return_value="unreadable") as generate:
            self.assertEqual(live.extract_screen_context(None, "local", "image", lambda: False, "Editor"),
                             dict(window_title="Editor", controls=[], errors=[]))
        messages = generate.call_args.args[2]
        self.assertEqual(messages[1]["content"][0]["image_url"]["url"], "image")
        self.assertEqual(messages[1]["content"][1]["text"], "{}")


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
        self.context = self.enterContext(patch("live_desktop.extract_screen_context",
                                               return_value=live._format_screen_context({})))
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

    def entire(self, **extra):
        token=self.pc("desktop_windows",live=True)["liveEntire"]
        return dict(desktopScope="entire",window=token,**extra)

    def test_entire_guide_points_on_overview_without_activation(self):
        self.submit(**self.entire(desktopGuide=True, prompt="Point at the taskbar"))
        frame=prior.window_control.Frame((800,600),b"screen",method="desktop")
        with patch("live_desktop._desktop_frame",return_value=frame) as grab, \
             patch("window_control.activate") as activate:
            result=self.run_steps()
        self.assertEqual(result["state"],"done",result)
        self.assertEqual(grab.call_count,2)
        self.watch.show.assert_any_call(prior.CLICK, guide=True, step=1, label="", bounds=None)
        self.assertFalse(activate.called or self.sent or self.capture.called)

    def test_entire_act_changes_windows_but_never_carries_focus(self):
        self.submit(**self.entire(prompt="Click Editor then type Example in Other note"))
        self.api.active_root_handle.return_value=prior.EDITOR.handle
        def switch(item,*args):
            self.api.active_root_handle.return_value=item.handle
            return item
        route={"action":"switch","index":1,"explanation":"Choose Editor"}
        with patch("window_control.desktop_windows",return_value=[prior.EDITOR,prior.OTHER]), \
             patch("window_control.activate",side_effect=switch):
            result=self.run_steps(route,prior.CLICK,route,prior.TYPE)
        self.assertEqual(result["state"],"failed")
        self.assertEqual(self.sent,[prior.CLICK])
        self.watch.retarget.assert_any_call(prior.EDITOR)
        self.watch.retarget.assert_any_call(None)
        self.watch.retarget.assert_any_call(prior.OTHER)
        self.assertEqual(self.monitor.call_count,1)

    def test_notepad_native_richedit_gets_focus_hint_and_readback(self):
        from dataclasses import replace
        target=replace(prior.EDITOR,app="Notepad.exe",title="Untitled - Notepad")
        self.api._window_class.return_value="RichEditD2DPT"
        self.api.window_snapshot.side_effect=lambda handle: target if len(self.sent)<2 else replace(
            target,title="*Example - Notepad")
        self.submit(**self.entire(prompt="Type Example in Notepad"))
        with patch("window_control.desktop_windows",return_value=[target,prior.OTHER]), \
             patch("window_control.activate",return_value=target), \
             patch("window_control.focused_control",return_value=42), \
             patch("live_desktop._edit_matches",return_value=True) as read:
            result=self.run_steps(prior.CLICK,prior.TYPE,prior.DONE)
        self.assertEqual(result["state"],"done",result)
        self.assertIn("keyboard focus",self.propose.call_args_list[1].args[4][-1])
        self.assertTrue(self.propose.call_args_list[1].kwargs["focused_edit"])
        self.assertEqual(self.propose.call_count,2)
        self.readback.assert_called_once()
        self.assertEqual(self.sent,[prior.CLICK,prior.TYPE])
        read.assert_any_call(42,"")
        read.assert_called_with(42,"Example")
        self.watch.retarget.assert_called_once_with(target)

    def test_notepad_title_change_requires_literal_and_identical_editor(self):
        from dataclasses import replace
        from types import SimpleNamespace
        target=replace(prior.EDITOR,app="Notepad.exe",title="Untitled - Notepad")
        task=SimpleNamespace(choice=SimpleNamespace(target=target))
        with patch("live_desktop._edit",return_value=False) as read:
            for current in (replace(target,title="*another - Notepad"),
                            replace(target,title="*Example - Notepad",pid=999),
                            replace(target,title="*Example - Notepad")):
                self.api.window_snapshot.side_effect=None
                self.api.window_snapshot.return_value=current
                self.assertFalse(live._notepad_after_type(task,target,42,prior.CLICK,"Example"))
                self.assertEqual(task.choice.target,target)
        read.assert_called_once()

    def test_entire_requires_explicit_fresh_scope(self):
        self.assertNotIn("liveEntire",self.pc("desktop_windows"))
        self.denied("desktop_windows",{"live":1})
        self.denied("desktop_windows",{"live":True,"desktopAuto":True})
        old=self.entire()
        listed=self.pc("desktop_windows",live=True)
        token=listed["liveEntire"]
        window=listed["windows"][0]["id"]
        self.assertNotEqual(token,window)
        request=self.body | dict(window=token,desktopScope="entire")
        for bad in (old,dict(window=None),dict(window=window),dict(desktopScope="window"),
                    dict(desktopEpoch="old"),dict(desktopAuto=True),dict(desktopGuide=0),
                    dict(desktopRemember=True),dict(requestId="a"*32),dict(due=1)):
            with self.subTest(bad=bad):
                self.denied("submit",request | bad)
        for key in ("desktopLive","desktopGuide","desktopEpoch","window","desktopScope","desktopAuto"):
            self.denied("submit",{k:v for k,v in request.items() if k!=key})
        for id_ in (token,window):
            for auto in (False,True,"continue"):
                ordinary=dict(mode="desktop",window=id_,prompt="Click",desktopAuto=auto)
                self.denied("submit",ordinary)
                self.denied("submit",ordinary | dict(desktopScope="entire"))
        self.assertFalse(self.r.desktop.tasks or self.r.desktop.grants)
        self.assertFalse(self.r.process_one())

    def test_entire_live_one_shot_and_private_label(self):
        choice=self.entire()
        self.submit(**choice)
        self.assertNotIn(choice["window"],str(self.r.job(self.jid)))
        self.assertNotIn(choice["window"],self.r.desktop.choices)
        task=self.r.desktop.tasks[self.jid]
        self.assertTrue(task.choice.entire)
        self.assertIsNone(task.choice.target)
        for target in (None,prior.OTHER):
            task.choice.target=target
            for row in (self.thread()["messages"][-1],self.pc("progress",id=self.jid)):
                self.assertEqual(row["desktopScope"],"entire")
                self.assertEqual(row["liveWindow"],"Entire desktop")
                self.assertNotIn(prior.OTHER.name,str(row))
        task.choice.target=None
        with patch("live_desktop.run",return_value="Installed test runner.") as run:
            result=self.run_steps()
        run.assert_called_once()
        self.assertIsNone(self.monitor.call_args.args[0])
        self.assertEqual(result["state"],"done",result)
        self.assertEqual(result["desktopScope"],"entire")
        self.assertNotIn("liveWindow",result)
        self.assertIsNone(self.thread()["desktopAccess"])
        self.denied("submit",self.body | choice)
        self.denied("desktop_access",dict(topic=self.topic,op="remember",desktopScope="entire",desktopAuto=True))
        self.assertFalse(self.r.desktop.grants or self.r.desktop.tasks)
        self.assertFalse(self.r.many("SELECT * FROM remembered_desktops"))

    def test_entire_guide_and_lost_scope_cannot_commit(self):
        for guide in (True,False):
            self.submit(**self.entire(desktopGuide=guide))
            def attempted(task,studio,job,stage,log,cancelled,guard,commit,*args):
                guard()
                if not guide:
                    task.choice.entire=False
                commit(lambda:self.sent.append("unexpected"))
            with patch("live_desktop.run",side_effect=attempted) as run:
                self.assertEqual(self.run_steps()["state"],"failed")
            run.assert_called_once()
            self.assertFalse(self.sent or self.r.desktop.tasks or self.r.desktop.grants)

    def test_entire_expiry_delay_and_failure_leave_no_access(self):
        expired=self.entire()
        self.r.desktop.choices[expired["window"]].expires=0
        self.denied("submit",self.body | expired)
        self.submit(**self.entire())
        self.r.desktop.tasks[self.jid].arm_by=0
        self.assertEqual(self.run_steps()["state"],"failed")
        self.assertFalse(self.monitor.called)
        self.submit(**self.entire())
        with patch("live_desktop.run",side_effect=ValueError("No active window.")):
            result=self.run_steps()
        self.assertEqual(result["state"],"failed")
        self.assertIn("No active window",result["error"])
        self.denied("action",dict(id=self.jid,action="retry"))
        self.assertFalse(self.r.desktop.tasks or self.r.desktop.grants)

    def test_entire_cannot_borrow_or_persist_authority(self):
        choice=self.entire()
        other=self.pc("login",code=self.r.pin)["token"]
        self.denied("submit",self.body | choice,other)
        self.r.desktop.choices[choice["window"]].live_version=1234
        self.denied("submit",self.body | choice)
        self.submit(**self.entire())
        self.pc("desktop_access",topic=self.topic,op="revoke")
        self.assertEqual(self.r.job(self.jid)["state"],"cancelled")
        self.assertFalse(self.r.process_one())
        ordinary=dict(mode="desktop",prompt="Review",topic=self.topic,desktopScope="entire",desktopAuto=True)
        with patch("desktop.Task.run",return_value="Normal task complete."):
            self.pc("submit",**ordinary)
            self.assertEqual(self.run_steps()["state"],"done")
        grant=self.thread()["desktopAccess"]
        self.denied("submit",self.body | self.entire(topic=self.topic))
        self.assertEqual(self.thread()["desktopAccess"],grant)

    def test_guide_never_dispatches_or_leaves_a_grant(self):
        self.submit(desktopGuide=True)
        active = self.thread()["messages"][-1]
        self.assertEqual(active["liveWindow"], prior.EDITOR.name)
        self.assertEqual(active["desktopScope"],"window")
        progress=self.pc("progress",id=self.jid)
        self.assertTrue(progress["desktopGuide"])
        self.assertEqual(progress["liveWindow"],prior.EDITOR.name)
        self.assertEqual(progress["desktopScope"],"window")
        result = self.run_steps()
        self.assertEqual(result["state"], "done", result)
        self.assertTrue(result["desktopLive"])
        self.assertTrue(result["desktopGuide"])
        self.assertNotIn("liveWindow", result)
        self.watch.show.assert_any_call(prior.CLICK, guide=True, step=1, label="", bounds=None)
        self.assertFalse(self.apply.called or self.propose.called)
        self.assertIsNone(self.thread().get("desktopAccess"))
        self.denied("submit", self.body | dict(topic=self.topic))
        self.assertNotIn(self.window["id"], str(self.r.job(self.jid)))

    def test_guide_uses_visible_region_and_finishes_when_dismissed(self):
        x, y = prior.CLICK["x"], prior.CLICK["y"]
        bounds = [x - 5, y - 5, x + 5, y + 5]
        self.context.return_value = dict(window_title="Editor", errors=[], controls=[
            dict(kind="button", label="Export", bounds=bounds)])
        self.watch.dismissed.return_value = True
        self.submit(desktopGuide=True)
        self.assertEqual(self.run_steps()["state"], "done")
        self.point.assert_called_once()
        self.assertIs(self.point.call_args.kwargs["screen_context"], self.context.return_value)
        self.watch.show.assert_any_call(prior.CLICK, guide=True, step=1, label="Export", bounds=bounds)
        self.watch.dismissed.assert_called_once()
        self.apply.assert_not_called()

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

    def test_incomplete_command_is_corrected_before_next_command(self):
        self.submit(prompt="Click the field then type Ready")
        corrected = prior.CLICK | {"x": 900}
        entry = prior.TYPE | {"text": "Ready"}
        self.readback.side_effect = [("incomplete", "The field is still unfocused."),
                                     ("complete", "Field focused."), ("complete", "Text entered.")]
        result = self.run_steps(prior.CLICK, corrected, entry)
        self.assertEqual(result["state"], "done", result)
        self.assertEqual(self.sent, [prior.CLICK, corrected, entry])
        self.assertEqual([call.args[2]["user_request"] for call in self.readback.call_args_list],
                         ["Click the field", "Click the field", "Click the field then type Ready"])

    def test_stop_during_failed_command_verification_prevents_correction(self):
        self.submit(prompt="Click the field then type Ready")

        def stop(*args):
            self.monitor.call_args.args[1]()
            return "incomplete", "The field is still unfocused."

        self.readback.side_effect = stop
        result = self.run_steps(prior.CLICK, prior.CLICK | {"x": 900}, prior.TYPE)
        self.assertEqual(result["state"], "cancelled", result)
        self.assertEqual(self.sent, [prior.CLICK])
        self.propose.assert_called_once()

    def test_incomplete_command_stops_after_two_corrections(self):
        self.submit(prompt="Click the field then type Ready")
        clicks = [prior.CLICK | {"x": x} for x in (100, 400, 700, 900)]
        self.readback.return_value = ("incomplete", "The field is still unfocused.")
        result = self.run_steps(*clicks)
        self.assertEqual(result["state"], "failed", result)
        self.assertIn("ran out of safe rechecks", result["error"])
        self.assertEqual(self.sent, clicks[:3])

    def test_stop_between_preview_and_input(self):
        def takeover(target, frame, action, stage, guard, commit, **kwargs):
            self.monitor.call_args.args[1]()
            commit(lambda: self.sent.append(action))
        self.apply.side_effect = takeover
        self.submit()
        self.assertEqual(self.run_steps(prior.CLICK)["state"], "cancelled")
        self.assertFalse(self.sent)

    def test_takeover_at_commit_stops_with_reason(self):
        def takeover(target, frame, action, stage, guard, commit, **kwargs):
            self.watch.activity.is_set.return_value=True
            commit(lambda: self.sent.append(action))
        self.apply.side_effect=takeover
        self.submit(**self.entire(prompt="Click Editor"))
        with patch("window_control.desktop_windows",return_value=[prior.EDITOR]):
            result=self.run_steps(prior.CLICK)
        self.assertEqual(result["state"],"cancelled")
        self.assertIn("Stopped · You took control",result["events"])
        self.assertFalse(self.sent)

    def test_app_switch_sequence_retargets_the_same_monitor(self):
        import desktop_apps
        from dataclasses import replace
        other=replace(prior.OTHER,app="Other.exe")
        apps=[desktop_apps.App("Editor","Editor.exe"),desktop_apps.App("Other","Other.exe")]
        self.submit(**self.entire(prompt="Switch to Other then switch to Editor"))
        def activate(item, *args):
            self.api.active_root_handle.side_effect = [0, item.handle]
            return item
        with patch("desktop_apps.catalog",return_value=apps), \
             patch("window_control.desktop_windows",return_value=[prior.EDITOR,other]), \
             patch("window_control.activate",side_effect=activate) as switch:
            result=self.run_steps()
        self.assertEqual(result["state"],"done",result)
        self.assertEqual(switch.call_count, 2)
        self.assertEqual([c.args[0] for c in self.watch.retarget.call_args_list],
                         [None,other,None,prior.EDITOR])
        self.assertEqual(self.monitor.call_count,1)
        self.assertFalse(self.sent)

    def test_polite_website_request_uses_one_direct_tab_without_clicks(self):
        from dataclasses import replace
        import desktop_apps
        app=desktop_apps.App("Firefox","firefox.exe")
        page=replace(prior.EDITOR,app="firefox.exe",title="Example Domain — Mozilla Firefox")
        prompt="Open up Firefox and go to example.com for me?"
        self.submit(**self.entire(prompt=prompt))
        with patch("task_planning.website",return_value="visit") as classify, \
             patch("desktop_apps.catalog",return_value=[app]), \
             patch("window_control.desktop_windows",return_value=[]), \
             patch("window_control.current_target",return_value=page), \
             patch("desktop_browser._new_tab") as launch, \
             patch("live_desktop._choose_window",side_effect=AssertionError("Do not click through a browser")):
            result=self.run_steps()
        self.assertEqual(result["state"],"done",result)
        self.assertIn("example.com",result["answer"])
        self.assertEqual(classify.call_args.args[2],prompt)
        launch.assert_called_once_with(app,"firefox",host="example.com")
        self.assertFalse(self.propose.called or self.sent)

    def test_site_ambiguity_cannot_fall_through_to_desktop_input(self):
        for prompt,intent in (("I changed my mind, leave example.org closed.","negated"),
                              ("Bring up example.org in Chrome, then subscribe.","multiple"),
                              ("Can example.org be opened with Firefox?","advice"),
                              ("Could you bring example.org up in Edge?",None)):
            self.submit(**self.entire(prompt=prompt))
            with patch("task_planning.website",return_value=intent), \
                 patch("window_control.desktop_windows",return_value=[]), patch("desktop_browser._new_tab") as tab:
                result=self.run_steps()
            self.assertEqual(result["state"],"failed",result)
            self.assertFalse(tab.called or self.propose.called or self.sent or self.capture.called)

    def test_website_does_not_expand_guide_or_window_authority(self):
        prompt = "Open Firefox and go to example.org"
        frame = prior.window_control.Frame((800,600),b"screen",method="desktop")
        with patch("desktop_browser._new_tab") as launch, patch("live_desktop._desktop_frame",return_value=frame):
            self.submit(**self.entire(desktopGuide=True, prompt=prompt))
            self.assertEqual(self.run_steps()["state"], "done")
            self.submit(prompt=prompt, window=self.pc("desktop_windows")["windows"][0]["id"])
            result = self.run_steps(dict(action="key", key="enter", explanation="Submit the form."))
            self.assertEqual(result["state"], "failed")
            self.assertIn("submission", result["error"])
            launch.assert_not_called()
        self.assertFalse(self.sent)

    def test_live_search_uses_verified_browser_path_before_window_choice(self):
        text="Open Firefox and search Google for YouTube"
        self.submit(**self.entire(prompt=text))
        with patch("desktop_apps.catalog",return_value=[]), \
             patch("window_control.desktop_windows",return_value=[]), \
             patch("desktop_browser.browser_search",return_value="Verified search results") as search:
            result=self.run_steps()
        self.assertEqual(result["state"],"done",result)
        self.assertEqual(search.call_args.args[1],text)
        self.assertFalse(self.propose.called or self.sent)

    def test_open_named_application_before_interpreting_next_step(self):
        import desktop_apps
        self.submit(**self.entire(prompt="Open Editor and click the box"))
        def select(nav,text):
            if text=="Open Editor":
                nav.select(prior.EDITOR)
                return "Editor is in front."
        with patch("desktop_apps.catalog",return_value=[desktop_apps.App("Editor","Editor.exe")]), \
             patch("window_control.desktop_windows",side_effect=[[],[prior.EDITOR]]), \
             patch("desktop_navigation.Navigator.simple",select), \
             patch("live_desktop._choose_window",side_effect=AssertionError("App already selected")):
            result=self.run_steps(prior.CLICK,prior.DONE)
        self.assertEqual(result["state"],"done",result)
        self.assertEqual(self.sent,[prior.CLICK])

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
             patch("live_desktop._edit_matches",side_effect=[True,True,False,False,False]) as match:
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


class ActivationTests(unittest.TestCase):
    def setUp(self):
        self.api=self.enterContext(patch("window_control.native")).return_value
        self.api.active_root_handle.return_value=2
        self.api.window_snapshot.return_value.minimized=False
        self.target=self.enterContext(patch("window_control.target",return_value=prior.EDITOR))
        self.enterContext(patch("window_control.time.sleep"))
        self.enterContext(patch("window_control.time.monotonic",side_effect=[0,.5,.6,1,3.5]))
        self.resolve=self.enterContext(patch("window_control._focus_window"))
        self.focus=Mock()

    def activate(self):
        return prior.window_control.activate(prior.EDITOR,lambda:None,lambda fn:fn())

    def test_accessibility_focus_requires_observed_foreground(self):
        self.resolve.side_effect=lambda hwnd,request:request(self.focus)
        with self.assertRaisesRegex(ValueError,"Windows did not bring"):
            self.activate()
        self.focus.assert_called_once()

    def test_focus_retry_revalidates_window(self):
        def resolve(hwnd,request):
            self.target.return_value=prior.OTHER
            request(self.focus)
        self.resolve.side_effect=resolve
        with self.assertRaisesRegex(ValueError,"changed"):
            self.activate()
        self.focus.assert_not_called()

    def test_successful_focus_retry_rechecks_native_identity(self):
        self.resolve.side_effect=lambda hwnd,request:request(self.focus)
        self.focus.side_effect=lambda:setattr(self.api.active_root_handle,"return_value",1)
        self.assertEqual(self.activate(),prior.EDITOR)
        self.focus.assert_called_once()
        self.assertEqual(self.target.call_count,3)

    def test_activation_accepts_title_changes_on_the_same_window(self):
        from dataclasses import replace

        renamed = replace(prior.EDITOR, title="Ready")
        self.target.return_value = renamed
        self.api._user32.SetForegroundWindow.side_effect = lambda _: setattr(self.api.active_root_handle, "return_value", 1)
        self.assertEqual(self.activate(), renamed)

    def test_activation_aborts_when_an_unexpected_window_takes_foreground(self):
        self.api._user32.SetForegroundWindow.side_effect = lambda _: setattr(self.api.active_root_handle, "return_value", 3)
        with self.assertRaisesRegex(ValueError, "foreground window changed"):
            self.activate()
        self.resolve.assert_not_called()


class CatalogTests(unittest.TestCase):
    def test_focused_editor_rejects_a_second_click_even_at_a_new_point(self):
        from desktop_model import propose
        from desktop_plan import InvalidDecision
        with patch("desktop_model.generate",return_value='{"action":"click","x":26,"y":50,"explanation":"Focus"}'):
            with self.assertRaisesRegex(InvalidDecision,"already has focus"):
                propose(None,"model","Type some text","screen",["Click"],lambda:False,focused_edit=True)
        with patch("desktop_model.generate",return_value='{"action":"type","text":"Example","explanation":"Type"}'):
            action=propose(None,"model","Type Example","screen",["Click"],lambda:False,focused_edit=True)
            self.assertEqual(action["text"],"Example")

    def test_taskbar_guide_translates_the_primary_monitor_to_virtual_coordinates(self):
        from PIL import Image
        from noca_win.native import NativeDisplay, NativeRect, NativeScreenGeometry
        layout=NativeScreenGeometry(NativeRect(-500,0,1001,501),
            (NativeDisplay("left",NativeRect(-500,0,500,501),1,False),
             NativeDisplay("primary",NativeRect(0,0,501,501),1,True)))
        with patch("window_control.native") as native, patch("live_desktop.ImageGrab.grab") as grab:
            native.return_value.screen_geometry.return_value=layout
            grab.side_effect=lambda **kw:Image.new("RGB",(1001,501))
            frame=live._desktop_frame(lambda:None,"Show the taskbar clock")
            self.assertEqual(frame.size,(501,501))
            marker=frame.project(dict(x=500,y=1000))
            self.assertEqual(marker,dict(x=750,y=1000))
            overview=live._desktop_frame(lambda:None,"Compare all screens")
            self.assertEqual(overview.size,(1001,501))
            self.assertEqual(overview.project(marker),marker)

    def test_guide_retries_only_one_malformed_reply(self):
        with patch("desktop_plan.generate",side_effect=["bad",'{"action":"done","explanation":"Unsure"}']) as generate:
            self.assertEqual(live.locate(None,"m","p","frame",lambda:False)["action"],"done")
            self.assertEqual(generate.call_count,2)
        with patch("desktop_plan.generate",return_value="bad") as generate:
            with self.assertRaises(live.desktop_plan.InvalidDecision):
                live.locate(None,"m","p","frame",lambda:False)
            self.assertEqual(generate.call_count,2)

    def test_app_aliases_do_not_treat_quoted_text_as_a_target(self):
        from dataclasses import replace
        note=replace(prior.EDITOR,app="notepad.exe")
        paint=replace(prior.OTHER,app="mspaint.exe")
        self.assertEqual(live._named("Type “Notepad” in Paint",[note,paint]),[paint])
        self.assertEqual(live._named("Click Paint then switch to Notepad",[note,paint]),[note,paint])
        self.assertEqual(live._named("Type 'Paint' into Notepad's editor",[note,paint]),[note])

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
