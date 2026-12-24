"""Synthetic film plans only. No LM Studio or ComfyUI server is needed."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest import TestCase, mock

import movie_plan
from model import Stopped, Studio, _GenerationError


_DRAFT = dict(
    title="Last Crossing", premise="Two sailors race to reach port before a winter storm.",
    style="35mm film, natural light and muted colors.",
    cast=[dict(name="Ada", look="a young sailor with short black hair and a red coat"),
          dict(name="Lee", look="a retired captain with a white beard and navy cap")],
    shots=[
        dict(camera="Wide establishing shot, slow push in", action="Waves crash over the sleeping harbor wall."),
        dict(camera="Close-up, slow dolly in", action="Ada turns toward the light at the harbor entrance."),
        dict(camera="Tight detail shot, shallow focus", action="A brass compass needle spins on Lee's palm."),
        dict(camera="Low angle tracking shot", action="ADA runs across the rain-slick deck toward the bow."),
        dict(camera="Wide shot, slow pull back", action="Ada and Lee watch the lighthouse go dark.")])


class MoviePlanTests(TestCase):
    def setUp(self):
        self.studio = Studio()
        self.studio.fast, self.studio.budget = False, 3000
        self.studio.generate = mock.Mock()
        self.core = SimpleNamespace(studio=self.studio)
        self.job = dict(model="local", prompt="Make a film from this maritime adventure.")
        self.reply = dict(content=json.dumps(_DRAFT)), "stop"

    def plan(self, *steps, stopped=lambda: False):
        self.studio.generate.side_effect = steps
        return movie_plan.plan(self.core, self.job, stopped)

    def test_shots_are_independent_with_consistent_appearance_and_style(self):
        plan = self.plan(self.reply)
        self.assertEqual(set(plan), {"title", "premise", "shots"})
        self.assertEqual(movie_plan.validate(plan), plan)
        self.assertEqual(len(plan["shots"]), 5)
        for i, shot in enumerate(plan["shots"]):
            self.assertEqual("red coat" in shot, i in (1, 3, 4))
            self.assertEqual("white beard" in shot, i in (2, 4))
            self.assertIn(_DRAFT["style"], shot)
            self.assertNotIn(plan["title"], shot)
            self.assertNotIn(self.job["prompt"], shot)
        args, kwargs = self.studio.generate.call_args
        self.assertEqual(args[0], self.job["model"])
        self.assertEqual(args[1][-1], {"role": "user", "content": self.job["prompt"]})
        self.assertEqual(args[2], [])
        schema = kwargs["response_format"]["json_schema"]["schema"]
        self.assertEqual(schema["properties"]["shots"]["minItems"], 5)
        self.assertEqual((self.studio.fast, self.studio.budget), (False, 3000))

    def test_unfilmable_draft_is_corrected_once(self):
        for step in [({"content": "{"}, "stop"), ({"content": json.dumps(_DRAFT)}, "length"),
                     ({"content": "", "tool_calls": [{}]}, "stop")]:
            self.studio.generate.reset_mock()
            self.assertEqual(self.plan(step, self.reply)["title"], _DRAFT["title"])
            self.assertEqual(self.studio.generate.call_count, 2)
        with self.assertRaisesRegex(ValueError, "five distinct shots"):
            self.plan(({"content": "bad"}, "stop"), ({"content": "still bad"}, "stop"))
        self.assertEqual((self.studio.fast, self.studio.budget), (False, 3000))

    def test_rejected_response_format_retries_plain_json_only(self):
        self.plan(_GenerationError("invalid response_format"), self.reply)
        self.assertFalse(self.studio.generate.call_args.kwargs)
        for error in [_GenerationError("out of memory"), _GenerationError("json_schema", partial=True)]:
            self.studio.generate.reset_mock()
            with self.assertRaises(_GenerationError):
                self.plan(error)
            self.studio.generate.assert_called_once()

    def test_stop_before_or_after_inference(self):
        with self.assertRaises(Stopped):
            self.plan(stopped=lambda: True)
        self.studio.generate.assert_not_called()
        with self.assertRaises(Stopped):
            self.plan(self.reply, stopped=mock.Mock(side_effect=[False, True]))
        self.studio.generate.assert_called_once()
        self.assertEqual((self.studio.fast, self.studio.budget), (False, 3000))

    def test_enforce_cast_bindings_and_unique_actions(self):
        for cast in [[dict(name="Eve", look="an absent character")],
                     [*_DRAFT["cast"], dict(name="ada", look="a different sailor")]]:
            with self.assertRaises(ValueError):
                movie_plan.compile_plan(dict(_DRAFT, cast=cast))
        draft = deepcopy(_DRAFT)
        draft["shots"][0]["action"] = draft["shots"][1]["action"].upper()
        with self.assertRaises(ValueError):
            movie_plan.compile_plan(draft)

    def test_explicit_plans_reject_extra_fields_missing_shots_and_screenplay_text(self):
        plan = movie_plan.compile_plan(_DRAFT)
        shots = plan["shots"]
        for changes in [dict(path="untrusted"), dict(shots=shots[:4]), dict(shots=[shots[0]]*5),
                        dict(title="too\nlong"), dict(title="a"*81), dict(premise=None)]:
            with self.assertRaises(ValueError):
                movie_plan.validate(dict(plan, **changes))
        for cue in [" CUT TO: ANOTHER LOCATION", ' She says "Look out!"', " Title card.",
                    " https://example.org", " VOICE-OVER", " Montage of scenes.", "\u202e"]:
            with self.assertRaises(ValueError):
                movie_plan.validate(dict(plan, shots=[shots[0]+cue, *shots[1:]]))

    def test_empty_model_stops_before_inference(self):
        self.job["model"] = ""
        with self.assertRaisesRegex(ValueError, "chat model"):
            self.plan()
        self.studio.generate.assert_not_called()
