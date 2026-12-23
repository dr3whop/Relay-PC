"""The local planner and checks never dispatch an action themselves."""
import base64
from io import BytesIO
import json
from unittest import TestCase, mock

from PIL import Image

import desktop_plan as plan
from model import Studio, Stopped
from window_control import Frame


class PlanTests(TestCase):
    def setUp(self):
        self.studio = Studio()
        self.studio.generate = mock.Mock()
        self.request = dict(user_request="Make me available",current_part="Make me available")
        self.stage = mock.Mock()
        self.cancelled = lambda: False
        data = BytesIO()
        Image.new("RGB",(320,200),"white").save(data,"JPEG")
        self.frame = Frame((320,200),data.getvalue(),controls=(("button",500,500),))

    def test_model_can_reason_for_plan_then_reverts_to_original_settings(self):
        settings = []
        def produce(model,messages,tools,progress,cancelled):
            settings.append((self.studio.fast,self.studio.budget))
            self.assertEqual(tools,[])
            if len(settings)==1:
                return {"content":"partial"}, "length"
            return {"content":'{"goals":["Choose Ready"]}'}, "stop"
        self.studio.generate.side_effect=produce
        self.assertEqual(plan.plan(self.studio,"local",self.request,self.cancelled,self.stage),["Choose Ready"])
        self.assertEqual(settings,[(False,1536),(True,512)])
        self.assertEqual((self.studio.fast,self.studio.budget),(True,4096))

    def test_malformed_plan_has_no_execution_authority_and_stop_is_final(self):
        for invalid in ['{"goals":["One"],"action":"click"}','{"goals":["One"],"goals":["Two"]}',
                        '{"goals":[null]}','{"goals":"one"}']:
            self.studio.generate.return_value=({"content":invalid},"stop")
            self.assertEqual(plan.plan(self.studio,"local",self.request,self.cancelled,self.stage),[])
        self.studio.generate.reset_mock()
        self.studio.generate.side_effect=Stopped()
        with self.assertRaises(Stopped):
            plan.plan(self.studio,"local",self.request,self.cancelled,self.stage)
        self.studio.generate.assert_called_once()
        self.assertTrue(self.studio.fast)

    def test_target_check_sees_location_without_proposed_rationale_and_leaves_capture_raw(self):
        original = self.frame.jpeg
        action = dict(action="click",x=500,y=500,explanation="Incorrect assertion")
        self.studio.generate.return_value=({"content":'{"status":"adjust","evidence":"Wrong control."}'},"stop")
        self.assertEqual(plan.check_target(self.studio,"vision",self.request,[],self.frame,action,self.cancelled),
                         ("adjust","Wrong control."))
        content=self.studio.generate.call_args.args[1][1]["content"]
        self.assertNotIn("Incorrect assertion",content[1]["text"])
        for image in (content[0]["image_url"]["url"],plan.image_url(self.frame,mark_controls=True)):
            changed=base64.b64decode(image.split(",")[1])
            self.assertNotEqual(changed,original)
            with Image.open(BytesIO(changed)) as rendered:
                self.assertEqual(rendered.size,self.frame.size)
        self.assertEqual(self.frame.jpeg,original)
        self.assertEqual(base64.b64decode(plan.image_url(self.frame).split(",")[1]),original)

    def test_incomplete_or_extra_fields_cannot_pass_as_verification(self):
        for result in [dict(status="ok",evidence="yes"),dict(status="complete",evidence=" "),
                       dict(status="complete",evidence="fine",action="key")]:
            self.studio.generate.return_value=({"content":json.dumps(result)},"stop")
            with self.assertRaises(plan.InvalidDecision):
                plan.check_result(self.studio,"vision",self.request,[],"image","Done",self.cancelled)
