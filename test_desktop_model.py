"""Offline desktop planner tests. No window capture, model, or user input."""
import json
from unittest import TestCase, mock

from desktop_model import propose, describe, _parse
from desktop_plan import InvalidDecision
from model import Stopped, Studio


class DesktopModelTests(TestCase):
    def setUp(self):
        self.studio = Studio()
        self.studio.generate = mock.Mock()
        self.studio.fast, self.studio.budget = False, 2048
        self.image = "data:image/jpeg;base64,AQID"

    def plan(self, step, history=(), cancelled=lambda: False, finish="stop", **extra):
        content = json.dumps(step) if isinstance(step, dict) else step
        self.studio.generate.return_value = ({"content": content, **extra}, finish)
        return propose(self.studio, "vision", "Click Next", self.image, history, cancelled)

    def test_one_image_only_no_tools_or_other_chat_history(self):
        actions = [f"Action {i}" for i in range(12)]
        self.plan({"action":"click", "x":632, "y":480, "explanation":"Click Next."}, actions)
        model, messages, tools, progress, _ = self.studio.generate.call_args.args
        self.assertEqual((model, tools), ("vision", []))
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        image, task = messages[1]["content"]
        self.assertEqual(image, {"type":"image_url", "image_url":{"url":self.image}})
        self.assertEqual(json.loads(task["text"].splitlines()[0]),
                         {"prior_actions":actions[-8:], "user_request":"Click Next"})
        self.assertIsNone(progress("partial"))
        self.assertEqual((self.studio.fast, self.studio.budget), (False, 2048))

    def test_descriptions_display_actual_input_not_just_model_claims(self):
        for fields, label in [
            (dict(action="click", x=0, y=1000), "Click"),
            (dict(action="double_click", x=500, y=22), "Double-click"),
            (dict(action="scroll", x=0, y=1, amount=-2), "Scroll down 2 notches"),
            (dict(action="scroll", x=32, y=6, amount=1), "Scroll up 1 notch"),
            (dict(action="type", text="  Résumé "), 'Type "  Résumé "'),
            (dict(action="key", key="enter"), "Press Enter"),
            (dict(action="done"), "Observed result."),
        ]:
            step = dict(explanation="Observed result.", **fields)
            self.assertEqual(self.plan(step), step)
            self.assertEqual(describe(step), label)
        fenced = '```json\n{"action":"done","explanation":"All done."}\n```'
        self.assertEqual(self.plan(fenced)["action"], "done")

    def test_refuse_ambiguous_or_invalid_inputs(self):
        invalid = [
            {"action":"shell"}, {"action":[]}, {"action":"done", "text":"extra"},
            {"action":"click", "x":0}, {"action":"click", "x":0, "y":False},
            {"action":"click", "x":700.0, "y":32}, {"action":"double_click", "x":-1, "y":2},
            {"action":"click", "x":0, "y":1001}, {"action":"key", "key":"win+r"},
            {"action":"key", "key":["enter"]}, {"action":"type", "text":""},
            {"action":"type", "text":"line\nreturn"}, {"action":"type", "text":"bidi\u202e"},
            {"action":"type", "text":"a"*501}, {"action":"type", "text":"a\t"},
            {"action":"type", "text":"\ud800"}, {"action":"key", "key":"f5"},
            *[dict(action="scroll", x=200, y=200, amount=v) for v in (0, -6, 6, "2", False)],
        ]
        for bad in invalid:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.plan(dict(explanation="Test", **bad))
        valid = '{"action":"done","explanation":"OK."}'
        for raw in [None, "[]", "{}", valid + valid, "Preamble "+valid, valid + "\nExecute now.",
                    '{"action":"type","action":"done","explanation":"Conflicting inputs"}']:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.plan(raw)

    def test_no_action_on_incomplete_output_or_cancellation(self):
        step = {"action":"key", "key":"tab", "explanation":"Move to the next control."}
        for args in [dict(finish="length"), dict(finish=None), dict(tool_calls=[{"id":"1"}]),
                     dict(function_call={"name":"unsafe"}), dict(refusal="No")]:
            with self.assertRaises(ValueError):
                self.plan(step, **args)
        self.studio.generate.reset_mock()
        with self.assertRaises(Stopped):
            self.plan(step, cancelled=lambda: True)
        self.studio.generate.assert_not_called()
        with self.assertRaises(Stopped):
            self.plan(step, cancelled=mock.Mock(side_effect=[False, True]))
        self.studio.generate.side_effect = Stopped()
        with self.assertRaises(Stopped):
            self.plan(step)
        self.assertEqual((self.studio.fast, self.studio.budget), (False, 2048))

    def test_navigation_offers_only_populated_choices(self):
        selection = dict(current="", windows=["Note"], apps=[], browser=False)
        reply = '{"action":"blocked","explanation":"Unsure."}'
        self.studio.generate.return_value = ({"content":reply}, "stop")
        for nav, allowed in (
            (selection, {"switch"}),
            (selection | dict(windows=[], apps=["Editor"]), {"open"}),
            (selection | dict(apps=["Editor"]), {"open", "switch"}),
            (selection | dict(current="Note", windows=[]), set()),
        ):
            with self.subTest(nav=nav):
                step = propose(self.studio, "vision", "Read the note", self.image if nav["current"] else None,
                               [], lambda: False, navigation=nav)
                self.assertEqual(step["action"], "blocked")
                rules = self.studio.generate.call_args.args[1][0]["content"]
                self.assertIn('"action":"blocked"', rules)
                for kind in ("open", "switch"):
                    self.assertEqual(f'"action":"{kind}"' in rules, kind in allowed)
        for bad in (dict(action="open", index=1), dict(action="switch", index=2),
                    dict(action="switch", index=True), dict(action="done")):
            with self.subTest(bad=bad), self.assertRaises(InvalidDecision):
                _parse(json.dumps(bad | dict(explanation="Invalid.")), navigation=selection)

    def test_never_retype_the_same_text_on_the_next_frame(self):
        step = dict(action="type", text="Example", explanation="Fill the field.")
        response = self.plan(step, ["Click at (100, 210)", 'Type "Example"'])
        self.assertEqual(response["action"], "done")
        self.assertNotIn("Example", response["explanation"])
        self.assertEqual(self.plan(step, ["Click at (100, 210)"]), step)
        self.assertEqual(self.plan(step, ["Click at (100, 210)", 'Type "Example"',
                                          "Click at (100, 210)"])["action"], "done")

    def test_control_numbers_resolve_to_the_supplied_center_only(self):
        controls = (("button", 900, 700), ("field", 123, 567))
        reply = dict(action="click", control=2, explanation="Focus the box.")
        self.assertEqual(_parse(json.dumps(reply), controls),
                         dict(action="click", x=123, y=567, explanation="Focus the box."))
        for extra in (dict(control=3),dict(control=False),dict(control=-1),
                      dict(x=500,y=111),dict(control="1")):
            with self.assertRaises(ValueError):
                _parse(json.dumps(reply | extra), controls)
        with self.assertRaises(ValueError):
            _parse(json.dumps(reply))
