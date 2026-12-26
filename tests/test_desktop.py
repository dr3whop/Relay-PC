"""Desktop permissions and state transitions. No physical input or desktop capture."""
from io import BytesIO
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

from PIL import Image

import desktop
from tests import test_relay
import window_control as w


TARGET = w.Target(234, 56, 78, "Editor.exe", "New note")
CLICK = dict(action="click", x=345, y=456, explanation="Focus the field")


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.app = test_relay.HTTPTests()
        self.addCleanup(self.app.doCleanups)
        self.app.setUp()
        self.r = self.app.r
        self.windows = self.enterContext(patch("window_control.list_windows", return_value=[TARGET]))
        self.capture = self.enterContext(patch("window_control.capture", return_value=w.Frame((640, 480), b"frame")))
        self.native = self.enterContext(patch("window_control.native"))
        self.native.return_value.window_snapshot.return_value = TARGET
        self.enterContext(patch("window_control.target", side_effect=lambda item:item))
        self.enterContext(patch("desktop.select_vision", return_value="vision"))
        self.propose = self.enterContext(patch("desktop_model.propose", return_value=CLICK.copy()))
        self.apply = self.enterContext(patch("window_control.apply_step"))
        self.window = self.pc("desktop_windows")["windows"][0]["id"]
        self.body = dict(mode="desktop", prompt="Add a note", window=self.window)

    def pc(self, route, **data):
        status, result = self.app.post(route, data, self.app.pc)
        self.assertEqual(status, 200, result)
        return result

    def start(self):
        job = self.pc("submit", **self.body)
        self.jid = job["id"]
        self.topic = job["topic"]
        self.r.process_one()
        return self.last()["plan"]

    def last(self):
        return self.pc("thread", topic=self.topic)["messages"][-1]

    def test_one_corrected_click_per_review_no_frame_in_database(self):
        self.r.persist("model", "")
        self.pc("memory", value="unrelated note")
        p = self.start()
        self.assertEqual(p["point"], [345,456])
        self.assertTrue(p["preview"].startswith("data:image/jpeg;base64,"))
        self.assertNotIn("unrelated note", str(self.propose.call_args))
        self.assertTrue(self.r.pc_only(self.topic))
        self.assertEqual(self.r.job(self.jid)["plan"], {"kind":"desktop"})
        self.assertNotIn("reviewId", json.dumps(self.r.job(self.jid)))
        self.apply.assert_not_called()
        req = dict(id=self.jid,action="approve",reviewId=p["reviewId"],point=[170,330])
        for invalid in [{"reviewId":"outdated"}, {"point":[-1,2]}, {"point":[True,300]},
                        {"point":[500,1001]}, {"allowChat":True}, {"point":None}]:
            self.assertEqual(self.app.post("action",req | invalid,self.app.pc)[0],400)
        self.pc("action", **req)
        self.assertEqual(self.app.post("action",req,self.app.pc)[0],400)
        self.apply.assert_not_called()
        self.propose.return_value = dict(action="done",explanation="The note is ready")
        self.r.process_one()
        self.apply.assert_called_once()
        self.assertEqual(self.apply.call_args.args[2], CLICK | dict(x=170,y=330))
        self.assertEqual(self.propose.call_args.args[4], ["Click at (170, 330)"])
        self.assertEqual(self.last()["state"],"done")
        self.assertIsNone(self.last()["plan"])
        self.assertNotIn(self.jid,self.r.desktop.tasks)

    def test_no_schedule_or_linked_or_file_context(self):
        for invalid in [dict(window=234),dict(files=["a.txt"]),dict(targets=["private"]),
                        dict(links=["secret"]),dict(due=1),dict(option="launch")]:
            self.assertEqual(self.app.post("submit",self.body|invalid,self.app.pc)[0],400)
        self.start()
        self.assertEqual(self.app.post("submit",self.body,self.app.pc)[0],400)
        self.pc("action",action="decline",id=self.jid)
        self.assertEqual(self.last()["state"],"cancelled")
        self.assertNotIn(self.jid,self.r.desktop.tasks)
        self.apply.assert_not_called()

    def test_phone_has_no_window_access_and_other_pc_cannot_reuse_review(self):
        p = self.start()
        origin, user = "https://relay.unit.ts.net","owner@test.invalid"
        pin = self.pc("pair",origin=origin)["code"]
        phone = self.app.post("login",{"code":pin},origin=origin,user=user)[1]["token"]
        approve = dict(id=self.jid,action="approve",reviewId=p["reviewId"],point=p["point"])
        for path,body in [("desktop_windows",{}),("submit",self.body),("progress",{"id":self.jid}),
                          ("thread",{"topic":self.topic}),("action",approve)]:
            self.assertEqual(self.app.post(path,body,phone,origin,user)[0],400)
        self.assertEqual(self.app.post("home",{},phone,origin,user)[1]["items"],[])
        self.windows.assert_called_once()
        other = self.app.post("login",{"code":self.r.pin})[1]["token"]
        self.assertEqual(self.app.post("action",approve,other)[0],400)
        self.assertEqual(self.app.post("thread",{"topic":self.topic},other)[1]["messages"][0]["plan"],
                         {"kind":"desktop"})
        self.apply.assert_not_called()

    def test_logout_stops_approved_action_before_dispatch(self):
        p = self.start()
        self.pc("action",action="approve",id=self.jid,reviewId=p["reviewId"],point=p["point"])
        self.pc("logout")
        self.r.process_one()
        self.assertFalse(self.r.desktop.tasks)
        self.assertEqual(self.r.job(self.jid)["state"], "failed")
        self.apply.assert_not_called()

    def test_expired_review_loses_screenshot_and_approval(self):
        p = self.start()
        self.r.desktop.tasks[self.jid].expires = 0
        self.r.process_one()
        self.assertNotIn(self.jid,self.r.desktop.tasks)
        self.assertIsNone(self.last()["plan"])
        self.assertEqual(self.app.post("action",dict(action="approve",id=self.jid,
                         reviewId=p["reviewId"],point=p["point"]),self.app.pc)[0],400)
        self.apply.assert_not_called()

    def test_read_only_task_cannot_be_approved(self):
        self.propose.return_value = dict(action="done",explanation="Two rows are visible.")
        self.assertIsNone(self.start())
        self.assertEqual(self.last()["answer"],"Two rows are visible.")
        self.assertFalse(self.r.desktop.tasks)
        self.apply.assert_not_called()

    def test_restart_never_executes_queued_input(self):
        p = self.start()
        self.pc("action",action="approve",id=self.jid,reviewId=p["reviewId"],point=p["point"])
        restarted = test_relay.Relay(self.r.desk.root)
        self.addCleanup(restarted.close)
        self.assertFalse(restarted.process_one())
        self.assertEqual(restarted.job(self.jid)["state"],"failed")
        self.apply.assert_not_called()


class WindowTests(unittest.TestCase):
    def test_window_identity_and_restrictions(self):
        base=dict(surface_handle=234,pid=56,process_generation=78,visible=True,minimized=False,
                  transient=False,title="New note",app_name="Editor.exe")
        self.assertEqual(w.target(SimpleNamespace(**base)),TARGET)
        for change in (dict(app_name="CMD.exe"),dict(minimized=True),dict(visible=False),
                       dict(process_generation=None),dict(title="Relay · Local assistant")):
            self.assertIsNone(w.target(SimpleNamespace(**(base|change))))
        other=w.target(SimpleNamespace(**(base|dict(process_generation=79))))
        self.assertFalse(TARGET.matches(other))

    def test_capture_diff_blocks_changed_click_target_or_resized_window(self):
        def frame(color):
            image=Image.new("RGB",(800,600),"white")
            image.paste(color,(264,264,289,289))
            buf=BytesIO()
            image.save(buf,format="JPEG")
            return w.Frame(image.size,buf.getvalue())
        first=frame("white")
        w.check_preview(first,first,CLICK)
        with self.assertRaises(ValueError):
            w.check_preview(first,frame("black"),CLICK)
        with self.assertRaises(ValueError):
            w.check_preview(first,w.Frame((801,600),first.jpeg),CLICK)

    def test_focus_or_cover_blocks_input_and_short_send_is_never_retried(self):
        api=Mock()
        api.active_root_handle.return_value=TARGET.handle
        frame=w.Frame((640,480),b"test",199)
        device=self.enterContext(patch("noca_win.inputs.WindowsInput")).return_value
        self.enterContext(patch("window_control.native",return_value=api))
        self.enterContext(patch("window_control.verify"))
        self.enterContext(patch("window_control.capture",return_value=frame))
        self.enterContext(patch("window_control.client_rect",return_value=(0,0,640,480)))
        self.enterContext(patch("window_control.check_preview"))
        self.enterContext(patch("window_control.focused_control",return_value=200))
        self.enterContext(patch("window_control.time.sleep"))
        api._user32.GetAsyncKeyState.return_value=0
        def run(action):
            w.apply_step(TARGET,frame,action,Mock(),Mock(),lambda f:f())
        api.window_at_point.return_value=(98,"other")
        with self.assertRaisesRegex(ValueError,"covered"):
            run(CLICK)
        api.focus_root_handle.return_value=TARGET.handle
        with self.assertRaisesRegex(ValueError,"focus"):
            run(dict(action="type",text="Example"))
        device.submit_batch.assert_not_called()
        api.window_at_point.return_value=(TARGET.handle,"editor")
        device.submit_batch.return_value=2
        with self.assertRaisesRegex(ValueError,"incomplete"):
            run(CLICK)
        device.submit_batch.assert_called_once()
