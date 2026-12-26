"""Act with generated screens, scripted model replies and simulated input."""
from io import BytesIO
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

import desktop_plan
import live_desktop
from tests import test_desktop_auto as prior
from tests import test_live_desktop as fixtures
import window_control as windows


def view(index=0, caret=False):
    """A moving white column on a dark client, with an optional tiny caret."""
    data = BytesIO()
    with Image.new("RGB", (640, 480), "#181818") as image:
        draw = ImageDraw.Draw(image)
        x = index * 30
        draw.rectangle((x, 40, x + 24, 440), fill="white")
        if caret:
            draw.line((600, 20, 600, 37), fill="white")
        image.save(data, format="JPEG")
    return windows.Frame((640, 480), data.getvalue(), focus=42)


def click(i):
    return prior.CLICK | dict(x=100 + 40*i)


class LiveRecoveryTests(unittest.TestCase):
    # Use the same disposable HTTP service and Windows fakes without inheriting
    # or running the already registered permission tests a second time.
    pc = fixtures.LiveTests.pc
    dispatch = fixtures.LiveTests.dispatch
    submit = fixtures.LiveTests.submit
    thread = fixtures.LiveTests.thread
    entire = fixtures.LiveTests.entire
    run_steps = fixtures.LiveTests.run_steps

    def setUp(self):
        fixtures.LiveTests.setUp(self)
        self.capture.side_effect = lambda *a, **kw: view(len(self.sent))
        self.plan = self.enterContext(patch("desktop_plan.plan", return_value=["Open section", "Verify details"]))

    def process(self, *results):
        self.propose.side_effect = results
        self.assertTrue(self.r.process_one())
        return self.thread()["messages"][-1]

    def test_complex_request_keeps_plan_advisory_and_checks_original(self):
        prompt = "Click Reports then click October then read the total"
        self.submit(prompt=prompt)
        result = self.run_steps(click(0), click(1), prior.DONE)
        self.assertEqual(result["state"], "done", result)
        self.assertEqual(self.plan.call_count, 1)
        commands = ["Click Reports", "click October", "read the total"]
        self.assertEqual([call.args[2] for call in self.propose.call_args_list], commands)
        for proposal, command in zip(self.propose.call_args_list, commands):
            nav = proposal.kwargs["navigation"]
            self.assertEqual(nav["current_part"], command)
            self.assertEqual(nav["plan"], self.plan.return_value)
            self.assertEqual((nav["windows"], nav["apps"]), ([], []))
        self.assertEqual([call.args[2]["user_request"] for call in self.readback.call_args_list],
                         [*commands[:2], prompt])
        self.assertEqual(self.sent, [click(0), click(1)])
        self.assertTrue(any(e.startswith("Plan · ") for e in result["events"]))

    def test_planner_cannot_authorize_text(self):
        self.plan.return_value = ["Type Example"]
        self.submit(prompt="Click Reports then click October then read the total")
        result = self.run_steps(prior.CLICK, prior.TYPE)
        self.assertEqual(result["state"], "failed")
        self.assertEqual(self.sent, [prior.CLICK])

    def test_short_request_and_guide_skip_planning(self):
        self.submit(prompt="Click Reports")
        self.assertEqual(self.run_steps(prior.CLICK, prior.DONE)["state"], "done")
        self.submit(window=self.pc("desktop_windows")["windows"][0]["id"],
                    desktopGuide=True, prompt="Click Reports then click October then read the total")
        self.assertEqual(self.run_steps()["state"], "done")
        self.plan.assert_not_called()
        self.assertEqual(self.sent, [prior.CLICK])

    def test_invalid_proposal_and_target_recover_from_fresh_screens(self):
        self.capture.side_effect = [view(i) for i in range(4)]
        self.verify.side_effect = [("adjust", "Wrong tab"), ("ok", "Right tab")]
        self.submit(prompt="Click the blue tab")
        result = self.process(desktop_plan.InvalidDecision("bad"), click(0), click(1), prior.DONE)
        self.assertEqual(result["state"], "done", result)
        self.assertEqual(self.sent, [click(1)])
        self.assertEqual(len({c.args[3] for c in self.propose.call_args_list}), 4)
        self.assertIn("Wrong tab", self.propose.call_args_list[2].kwargs["navigation"]["feedback"])
        self.assertNotIn("Wrong tab", str(result["events"]))
        self.assertEqual(sum(e.startswith("Rechecking · ") for e in result["events"]), 2)

    def test_window_proposal_retry_uses_new_inventory(self):
        self.submit(**self.entire(prompt="Click the blue tab"))
        with patch("window_control.desktop_windows", side_effect=[
                [prior.OTHER], [prior.EDITOR], [prior.EDITOR], [prior.EDITOR]]) as inventory:
            result = self.process(desktop_plan.InvalidDecision(),
                                  {"action":"switch", "index":1, "explanation":"Found it"},
                                  click(0), prior.DONE)
        self.assertEqual(result["state"], "done", result)
        self.assertEqual(inventory.call_count, 4)
        first, retry, action, _ = [call.kwargs["navigation"] for call in self.propose.call_args_list]
        self.assertEqual(first["windows"], [prior.OTHER.name])
        self.assertFalse(first["feedback"])
        self.assertEqual(retry["windows"], [prior.EDITOR.name])
        self.assertIn("switch", retry["feedback"])
        self.assertIn("blocked", retry["feedback"])
        self.assertFalse(action["feedback"])
        self.assertEqual(self.sent, [click(0)])

    def test_blocked_window_choice_stops_before_activation(self):
        self.submit(**self.entire(prompt="Click the blue tab"))
        with patch("window_control.desktop_windows", return_value=[prior.EDITOR, prior.OTHER]), \
             patch("window_control.activate") as activate:
            result = self.process({"action":"blocked", "explanation":"Unclear target."}, click(0))
        self.assertEqual(result["state"], "failed")
        self.assertEqual(self.propose.call_count, 1)
        activate.assert_not_called()
        self.assertFalse(self.capture.called or self.sent)

    def test_model_refusal_is_never_a_retry(self):
        self.submit()
        result = self.process(ValueError("Unsupported tool"), click(0))
        self.assertEqual(result["state"], "failed")
        self.assertEqual(self.propose.call_count, 1)
        self.assertFalse(self.sent)

    def test_rejected_target_cannot_be_retried_at_same_pixel(self):
        self.verify.side_effect = [("adjust", "Wrong tab"), ("ok", "Ready")]
        self.submit()
        result = self.run_steps(click(0), click(0) | dict(action="double_click"), prior.DONE)
        self.assertEqual(result["state"], "failed")
        self.verify.assert_called_once()
        self.assertFalse(self.sent)

    def test_invalid_target_check_is_never_treated_as_consent(self):
        self.verify.side_effect = [desktop_plan.InvalidDecision(), ("ok", "Verified")]
        self.submit()
        result = self.run_steps(click(0), click(1), prior.DONE)
        self.assertEqual(result["state"], "done")
        self.assertEqual(self.sent, [click(1)])
        self.assertEqual(self.verify.call_count, 2)

    def test_early_done_cannot_skip_independent_check(self):
        self.readback.side_effect = [("incomplete", "Open details"), ("complete", "Visible")]
        self.submit()
        result = self.run_steps(prior.DONE, click(0), prior.DONE)
        self.assertEqual(result["state"], "done", result)
        self.assertEqual(self.sent, [click(0)])
        self.assertEqual(self.readback.call_count, 2)

    def test_incomplete_result_can_finish_remaining_work_without_replay(self):
        self.readback.side_effect = [("incomplete", "Missing second tab"), ("complete", "Both checked")]
        self.submit()
        result = self.run_steps(click(0), prior.DONE, click(1), prior.DONE)
        self.assertEqual(result["answer"], "Both checked")
        self.assertEqual(self.sent, [click(0), click(1)])
        self.assertIn("Missing second tab", self.propose.call_args_list[2].kwargs["navigation"]["feedback"])

    def test_unclear_verdict_only_rechecks_and_never_repeats_the_action(self):
        self.readback.side_effect = [desktop_plan.InvalidDecision(), ("complete", "Verified once")]
        self.submit()
        result = self.run_steps(click(0), prior.DONE, click(1))
        self.assertEqual(result["answer"], "Verified once")
        self.assertEqual(self.propose.call_count, 2)
        self.assertEqual(self.capture.call_count, 3)
        self.assertEqual(self.sent, [click(0)])

    def test_blocked_readback_stops_immediately(self):
        self.readback.return_value = ("blocked", "Uncertain submission")
        self.submit()
        self.assertEqual(self.run_steps(click(0), prior.DONE, click(1))["state"], "failed")
        self.assertEqual(self.sent, [click(0)])
        self.assertEqual(self.propose.call_count, 2)

    def test_unchanged_result_stops_after_dispatched_click(self):
        self.capture.side_effect = lambda *a, **kw: view(caret=bool(self.sent))
        self.readback.return_value = ("incomplete", "Still missing")
        self.submit()
        self.assertEqual(self.run_steps(click(0), prior.DONE, click(1))["state"], "failed")
        self.assertEqual(self.sent, [click(0)])

    def test_stale_pointer_before_commit_reobserves_and_rechecks(self):
        self.submit()
        def first_stale(*args, **kwargs):
            if self.apply.call_count == 1:
                raise windows.PreviewChanged()
            self.dispatch(*args, **kwargs)
        self.apply.side_effect = first_stale
        result = self.run_steps(click(0), click(1), prior.DONE)
        self.assertEqual(result["state"], "done", result)
        self.assertEqual(self.verify.call_count, 2)
        self.assertEqual(self.sent, [click(1)])

    def test_stale_after_commit_never_replays(self):
        def uncertain(*args, **kwargs):
            self.dispatch(*args, **kwargs)
            raise windows.PreviewChanged()
        self.apply.side_effect = uncertain
        self.submit()
        result = self.run_steps(click(0), click(1), prior.DONE)
        self.assertEqual(result["state"], "failed")
        self.assertEqual(self.sent, [click(0)])
        self.assertEqual(self.propose.call_count, 1)

    def test_title_change_is_never_a_pointer_retry(self):
        self.apply.side_effect = windows.TitleChanged()
        self.submit()
        self.assertEqual(self.run_steps(click(0), click(1))["state"], "failed")
        self.assertEqual(self.propose.call_count, 1)
        self.assertFalse(self.sent)

    def test_takeover_interrupts_recheck_before_the_next_observation(self):
        def takeover(_):
            self.watch.activity.is_set.return_value = True
        self.verify.return_value = ("adjust", "Wrong tab")
        self.submit()
        with patch("live_desktop.time.sleep", side_effect=takeover):
            result = self.run_steps(click(0), click(1))
        self.assertEqual(result["state"], "cancelled")
        self.assertEqual(self.capture.call_count, 1)
        self.assertFalse(self.sent)

    def test_bad_proposals_are_bounded_without_burning_input_quota(self):
        self.submit()
        result = self.process(*([desktop_plan.InvalidDecision()] * 4))
        self.assertEqual(result["state"], "failed")
        self.assertIn("safe rechecks", result["error"])
        self.assertEqual(self.propose.call_count, 3)
        self.assertFalse(self.sent)

    def test_loading_rechecks_cannot_renew_the_overall_retry_limit(self):
        wait = dict(action="wait", explanation="Loading")
        self.submit(prompt="Click through the reports until the total is visible")
        steps = [action for i in range(7) for action in (wait, click(i))]
        result = self.run_steps(*steps)
        self.assertEqual(result["state"], "failed")
        self.assertIn("safe rechecks", result["error"])
        self.assertEqual(len(self.sent), 5)

    def test_delayed_visual_progress_counts_once(self):
        self.capture.side_effect = [view(i) for i in (0, 0, 1, 1, 1, 2, 2)]
        self.readback.side_effect = [("incomplete", "Missing tab"), ("complete", "Reports visible"),
                                     ("complete", "October visible"), ("complete", "Both checked")]
        self.submit(prompt="Click Reports then click October then read the total")
        result = self.run_steps(click(0), dict(action="wait", explanation="Loading"),
                                prior.DONE, click(1), prior.DONE)
        self.assertEqual(result["answer"], "Both checked", result)
        self.assertEqual(self.sent, [click(0), click(1)])

    def test_changing_views_and_evidence_allow_ten_inputs(self):
        steps = [click(i) for i in range(10)]
        self.readback.side_effect = [("incomplete", "Two remaining"), ("complete", "All checked")]
        self.submit()
        result = self.run_steps(*steps, prior.DONE)
        self.assertEqual(result["answer"], "All checked", result)
        self.assertEqual(self.sent, steps)
        self.assertEqual(self.verify.call_count, 10)
        self.assertTrue(self.readback.call_args_list[0].args[2]["progress_checkpoint"])
        self.assertNotIn("progress_checkpoint", self.readback.call_args_list[1].args[2])
        self.assertIn("Two remaining", self.propose.call_args_list[8].kwargs["navigation"]["feedback"])

    def test_checkpoint_completion_never_sends_a_ninth_input(self):
        self.submit()
        result = self.run_steps(*[click(i) for i in range(9)])
        self.assertEqual(result["state"], "done", result)
        self.assertEqual(len(self.sent), 8)
        self.assertEqual(self.propose.call_count, 8)

    def test_changing_views_alone_do_not_permit_unlimited_input(self):
        self.readback.return_value = ("incomplete", "More work")
        self.submit()
        result = self.run_steps(*[click(i) for i in range(17)])
        self.assertEqual(result["state"], "failed")
        self.assertIn("input limit", result["error"])
        self.assertEqual(len(self.sent), live_desktop._LAST_LIMIT)
        self.assertEqual(self.readback.call_count, 3)

    def test_alternating_views_do_not_grant_more_steps(self):
        self.capture.side_effect = lambda *a, **kw: view(len(self.sent) % 2)
        self.submit()
        result = self.run_steps(*[click(i) for i in range(12)])
        self.assertEqual(result["state"], "failed")
        self.assertIn("without visible progress", result["error"])
        self.assertEqual(len(self.sent), 4)

    def test_unchanged_last_screen_blocks_extension(self):
        self.capture.side_effect = lambda *a, **kw: view(min(7, len(self.sent)))
        self.readback.return_value = ("incomplete", "Try again")
        self.submit()
        result = self.run_steps(*[click(i) for i in range(12)])
        self.assertEqual(result["state"], "failed")
        self.assertIn("Too little visible progress", result["error"])
        self.assertEqual(len(self.sent), 8)
