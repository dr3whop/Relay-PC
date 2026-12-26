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
    props=[],
    shots=[
        dict(camera="Wide establishing shot, slow push in", action="Waves crash over the sleeping harbor wall."),
        dict(camera="Close-up, slow dolly in", action="Ada turns toward the light at the harbor entrance."),
        dict(camera="Tight detail shot, shallow focus", action="A brass compass needle spins on Lee's palm."),
        dict(camera="Low angle tracking shot", action="ADA runs across the rain-slick deck toward the bow."),
        dict(camera="Wide shot, slow pull back", action="Ada and Lee watch the lighthouse go dark.")])

_DIRECTION = dict(
    _DRAFT, leadSetting="On the deck of a fishing boat at dawn",
    shots=[*_DRAFT["shots"][:4],
           dict(camera="Wide shot, slow pull back", action="The lighthouse goes dark above the rising waves.")],
    narration=["A winter storm cuts the harbor off from the sea.",
               "Ada and Lee have one chance to get home.",
               "The only light they can follow just went out."],
    mood="adventure", music="Driving percussion and surging strings, building to a sudden stop.")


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

    def test_interrupted_partial_plan_retries_once_without_publishing(self):
        unloaded = _GenerationError("model was unloaded", partial=True)
        result = self.plan(unloaded, self.reply)
        self.assertEqual(result["title"], _DRAFT["title"])
        self.assertEqual(self.studio.generate.call_count, 2)
        self.assertTrue(all("response_format" in call.kwargs for call in self.studio.generate.call_args_list))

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

    def direct(self, *drafts):
        self.studio.generate.side_effect = [(dict(content=json.dumps(draft)), "stop") for draft in drafts]
        return movie_plan.direct(self.core, self.job, lambda: False)

    def test_director_binds_recurring_look_and_setting_and_separates_audio(self):
        result = self.direct(_DIRECTION)
        self.assertEqual(result["cast"], [[], ["Ada"], ["Lee"], ["Ada"], []])
        self.assertEqual(movie_plan.validate_direction(json.loads(json.dumps(result))), result)
        for i, shot in enumerate(result["plan"]["shots"]):
            self.assertEqual(_DIRECTION["leadSetting"] in shot, i in (1, 3))
            self.assertEqual(shot.count("red coat"), int(i in (1, 3)))
            self.assertEqual(shot.count("white beard"), int(i == 2))
            self.assertNotIn(result["music"], shot)
            self.assertTrue(all(line not in shot for line in result["narration"]))
        for key in ("narration", "mood", "music"):
            self.assertEqual(result[key], _DIRECTION[key])
        self.assertEqual(movie_plan.storyboard(movie_plan.formatted(result["plan"])), result["plan"])
        args, options = self.studio.generate.call_args
        self.assertEqual(args[1][-1], {"role": "user", "content": self.job["prompt"]})
        self.assertEqual(args[2], [])
        schema = options["response_format"]["json_schema"]["schema"]
        self.assertCountEqual(schema["required"], _DIRECTION)
        self.assertEqual(schema["properties"]["narration"]["maxItems"], 3)
        self.assertEqual((self.studio.fast, self.studio.budget), (False, 3000))

    def test_director_keeps_a_story_without_people_cast_free(self):
        shots = [dict(camera=row["camera"], action=action)
                 for row, action in zip(_DRAFT["shots"], [
                     "A storm rolls across the bay toward the harbor.",
                     "A red buoy disappears beneath the swell.",
                     "Lightning strikes an empty pier beyond the breakwater.",
                     "The buoy bobs to the surface covered in seaweed.",
                     "A beam of light shines through the mist."])]
        result = self.direct(dict(_DIRECTION, shots=shots, cast=[]))
        self.assertEqual(result["cast"], [[], [], [], [], []])

    def test_recurring_props_keep_their_material_in_isolated_shots(self):
        shots = [
            dict(camera="Tight detail shot, shallow focus", action="Rain strikes a blue paper boat on the wet curb."),
            dict(camera="Low angle tracking shot", action="The boat spins downstream past pebbles and grass."),
            dict(camera="Wide shot, slow pull back", action="Rain spatters on the reeds beside an empty pond."),
            dict(camera="Close-up, slow dolly in", action="A current turns the boat toward the deeper pool."),
            dict(camera="Wide establishing shot, slow push in", action="The boat comes to rest beside a floating leaf."),
        ]
        draft = dict(_DIRECTION, title="Blue Boat", premise="A paper boat drifts to a pond.", cast=[],
                     leadSetting="", shots=shots, props=[dict(name="paper boat", look="a palm-sized folded blue paper boat")])
        result = self.direct(draft)
        self.assertEqual(result["cast"], [[], [], [], [], []])
        for index in (0, 1, 3, 4):
            self.assertIn("paper boat is a palm-sized folded blue paper boat.", result["plan"]["shots"][index])
        self.assertNotIn("paper boat", result["plan"]["shots"][2])

    def test_older_drafts_without_props_still_compile(self):
        previous = {key: value for key, value in _DRAFT.items() if key != "props"}
        self.assertEqual(movie_plan.compile_plan(previous), movie_plan.compile_plan(_DRAFT))

    def test_silent_cast_free_movie_accepts_empty_lead_setting_and_keeps_shot_locations(self):
        self.job["context"] = {"mediaStudio": {"include_music": False, "include_narration": False}}
        draft = dict(_DIRECTION, leadSetting="", cast=[], shots=[
            dict(camera=row["camera"], action=action)
            for row, action in zip(_DRAFT["shots"], [
                "A red paper boat trembles beside a rainwashed curb.",
                "The boat tips over the curb into the narrow gutter.",
                "The boat darts across a fast ribbon of brown stream water.",
                "Ripples carry the boat between two reeds at the pond entrance.",
                "The red boat slows in the still center of the wide pond.",
            ])
        ])
        draft.pop("narration")
        draft.pop("music")
        result = self.direct(draft)
        self.assertEqual(result["cast"], [[], [], [], [], []])
        self.assertEqual((result["narration"], result["music"]), ([], ""))
        self.assertIn("narrow gutter", result["plan"]["shots"][1])
        self.assertIn("pond entrance", result["plan"]["shots"][3])
        self.assertNotIn("narration", self.studio.generate.call_args.kwargs["response_format"]["json_schema"]["schema"]["required"])

    def test_narrated_movie_without_score_never_asks_for_music(self):
        self.job["context"] = {"mediaStudio": {"include_music": False, "include_narration": True}}
        draft = dict(_DIRECTION)
        draft.pop("music")
        result = self.direct(draft)
        self.assertEqual(result["narration"], draft["narration"])
        self.assertEqual(result["music"], "")
        self.assertNotIn("music", self.studio.generate.call_args.kwargs["response_format"]["json_schema"]["schema"]["required"])

    def test_director_retries_an_inconsistent_scene_before_rendering(self):
        conflict = deepcopy(_DIRECTION)
        conflict["shots"][3]["action"] = "Lee raises a lantern and looks toward the harbor."
        self.assertEqual(self.direct(conflict, _DIRECTION)["cast"][3], ["Ada"])
        self.assertEqual(self.studio.generate.call_count, 2)
        self.assertIn("shots 2 and 4", self.studio.generate.call_args.args[1][0]["content"])
        for changes in [dict(leadSetting="Title card"), dict(shots=_DRAFT["shots"]), dict(voice="untrusted")]:
            invalid = dict(_DIRECTION, **changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.direct(invalid, invalid)
        self.assertEqual((self.studio.fast, self.studio.budget), (False, 3000))

    def test_resume_rechecks_identity_script_and_music(self):
        result = self.direct(_DIRECTION)
        lines = result["narration"]
        for changes in [dict(cast=[[], ["Ada"], [], ["Lee"], []]),
                        dict(cast=[[], [], ["Lee"], [], []]),
                        dict(cast=[[], ["Ada", "Lee"], ["Lee"], ["Ada"], []]),
                        dict(narration=lines[:2]), dict(narration=[lines[0]]*3),
                        dict(narration=["[pause] " + lines[0], *lines[1:]]),
                        dict(narration=[*lines[:2], "Too many words " * 6]),
                        dict(mood="waltz"), dict(music="https://example.org/track"), dict(extra=False)]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                movie_plan.validate_direction(dict(result, **changes))
