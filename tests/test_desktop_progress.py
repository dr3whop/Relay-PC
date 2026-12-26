"""Desktop checkpoints use simulated captures and a scripted local model only."""
from unittest import TestCase, mock
from contextlib import nullcontext
import json
from types import SimpleNamespace

import desktop_navigation
import desktop_plan
from desktop_sequences import verify_focus
import operations
from tests import test_desktop_navigation as fixtures
from model import Stopped


PROMPT = "Set the board to Ready"
READY = dict(status="complete", evidence="Board reads Ready.")
PENDING = dict(status="incomplete", evidence="Confirmation is still pending.")
DONE = dict(action="done", explanation="Ready.")


def click(x):
    return dict(action="click", x=x, y=400, explanation="Choose Ready.")


def four():
    return [click(x) for x in (100, 300, 500, 700)]


class StepRecoveryTests(TestCase):
    def test_stop_between_focus_checks_interrupts_retry(self):
        guard = mock.Mock()
        foreground = mock.Mock(return_value=1)

        def stop():
            guard.side_effect = Stopped()

        with self.assertRaises(Stopped):
            verify_focus(2, foreground, guard, stop, "Window never focused.")
        foreground.assert_called_once()

    def test_workbook_retries_save_and_readback_without_republishing(self):
        prepared = {"source": "print.csv", "state": "prepared", "want_open": False,
                    "output": "differences.xlsx"}
        saved = dict(prepared, state="saved")
        core = mock.MagicMock()
        job = {"id": "job", "context": {"workbook": {}}}
        report = SimpleNamespace(used=3, planned=2, total=1)
        with mock.patch.object(operations, "_reserve", return_value=prepared), \
             mock.patch.object(operations, "_source", return_value=b"source"), \
             mock.patch.object(operations, "_receipt", side_effect=[prepared, prepared, saved, saved]), \
             mock.patch.object(operations, "_stage", side_effect=[PermissionError(), True]) as publish, \
             mock.patch.object(operations, "_output", side_effect=[PermissionError(), b"saved"]) as read, \
             mock.patch.object(operations.files, "_folder", return_value=nullcontext("files")), \
             mock.patch.object(operations.workbook, "inspect_log", return_value=[{}]), \
             mock.patch.object(operations.workbook, "compute_differences", return_value=report), \
             mock.patch.object(operations.workbook, "verify_copy") as verify:
            _, output = operations.execute(core, job, mock.Mock(), mock.Mock(), mock.Mock())
        self.assertEqual(output, saved["output"])
        self.assertEqual(publish.call_count, 2)
        self.assertEqual(read.call_count, 2)
        verify.assert_called_once_with(b"saved", report)


class ProgressTests(TestCase):
    setUp = fixtures.NavigationTests.setUp
    board = fixtures.NavigationTests.board
    execute = fixtures.NavigationTests.execute

    def counted(self, counter, prompt="Check all 10 numbered items", verdict=READY):
        self.studio.generate.reset_mock()
        self.studio.generate.side_effect = [({"content":json.dumps(item)},"stop")
                                            for item in (verdict,counter)]
        return desktop_plan.check_result(self.studio,"vision",{"user_request":prompt},
                                         ["Click on tile 8"], "screen", "All ten done", lambda:False)

    def test_blind_counter_rejects_premature_completion_without_echoing_the_goal(self):
        status, detail = self.counted(dict(label="Checked",current=8,total=10))
        self.assertEqual(status,"incomplete")
        self.assertIn("8 of 10",detail)
        user = self.studio.generate.call_args.args[1][1]["content"]
        self.assertEqual(user, [{"type":"image_url","image_url":{"url":"screen"}},
                                {"type":"text","text":"{}"}])
        self.assertEqual(self.counted(dict(label="Selected:",current=10,total=10),
                                      prompt="Select all 10 rows")[0],"complete")

    def test_unrelated_counters_do_not_override_result_or_trigger_unrequested_work(self):
        for counter in ({},dict(label="Page",current=2,total=10),
                        dict(label="Progress",current=3,total=5)):
            self.assertEqual(self.counted(counter)[0],"complete")
        self.assertEqual(self.counted({},prompt="Read the number checked")[0],"complete")
        self.studio.generate.assert_called_once()
        self.assertEqual(self.counted({},verdict=dict(status="blocked",evidence="Sign in"))[0],"blocked")
        self.studio.generate.assert_called_once()

    def test_malformed_progress_counts_never_trigger_additional_work(self):
        for counter in (dict(label="Checked",current=True,total=10),
                        dict(label="Checked",current=11,total=10),
                        dict(label="Checked",current=0,total=10,action="click")):
            with self.assertRaises(desktop_plan.InvalidDecision):
                self.counted(counter)
        self.win.apply_step.assert_not_called()

    def test_visible_numbered_pages_can_advance_four_times_at_the_same_position(self):
        from tests.test_live_recovery import view
        self.win.capture.side_effect = [view(i) for i in range(5)]
        self.board(click(500), click(500), click(500),
                   dict(previous=2,current=3,total=5), click(500),
                   dict(previous=3,current=4,total=5), READY)
        self.assertEqual(self.execute("Use Next to read the last page"), READY["evidence"])
        self.assertEqual(self.win.apply_step.call_count,4)
        self.assertEqual(self.check_target.call_count,4)
        self.assertIn("Verified page 4 of 5", str(self.log.call_args_list))
        pair = self.studio.generate.call_args_list[5].args[1][1]["content"]
        self.assertEqual([item["type"] for item in pair], ["image_url","image_url","text"])
        self.assertNotEqual(pair[0],pair[1])

    def test_form_skips_and_final_page_fail_the_pagination_check(self):
        from tests.test_live_recovery import view
        earlier, now = view(0), view(1)
        for item in ({}, dict(previous=2,current=4,total=6), dict(previous=2,current=3,total=3),
                     dict(previous=2,current=2,total=5), dict(previous=True,current=2,total=4),
                     dict(previous=2,current=3,total=5,submit=True)):
            self.studio.generate.return_value = ({"content":json.dumps(item)},"stop")
            self.assertIsNone(desktop_plan.page_advance(self.studio,"vision",{},earlier,now,
                                                         click(500),lambda:False))

    @mock.patch.object(desktop_plan,"page_advance")
    def test_page_proof_must_follow_the_previous_count_in_the_same_window(self, verify):
        progress = desktop_navigation.Progress()
        before, current = (fixtures.Frame((100,100), data) for data in (b"page3",b"page4"))
        action = click(500)
        progress.record(progress.signature(fixtures.NOTE,before,action),before,action,(3,5))
        def check(prompt="Use Next to read the last page", target=fixtures.NOTE):
            return progress.pagination(self.studio,"vision",{"current_part":prompt},
                                       progress.signature(target,current,action),current,action,lambda:False)
        self.assertIsNone(check("Submit the form"))
        self.assertIsNone(check(target=fixtures.NUMBER))
        verify.assert_not_called()
        verify.side_effect = [(3,4,6),(2,3,5),(3,4,5)]
        self.assertIsNone(check())
        self.assertIsNone(check())
        self.assertEqual(check(),(4,5))

    def test_checkpoint_finishes_without_operator_claim_or_extra_input(self):
        self.board(*four(), READY)
        self.assertEqual(self.execute(PROMPT), READY["evidence"])
        self.assertEqual(self.win.apply_step.call_count, 4)
        self.assertEqual(self.win.capture.call_count, 5)
        self.assertIn("progress_checkpoint", str(self.studio.generate.call_args_list[-1]))
        self.assertEqual(self.check_target.call_args.args[2]["observed_app"], fixtures.NOTE.app)

    def test_incomplete_checkpoint_returns_evidence_then_observes_again(self):
        self.board(*four(), PENDING, click(900), DONE, READY)
        self.assertEqual(self.execute(PROMPT), READY["evidence"])
        self.assertEqual(self.win.apply_step.call_count, 5)
        self.assertEqual(self.win.capture.call_count, 8)
        self.assertIn(PENDING["evidence"], str(self.studio.generate.call_args_list[7]))
        self.assertIn("Progress check", str(self.log.call_args_list))

    def test_repeated_click_with_jitter_checks_first(self):
        self.board(click(100), click(103) | dict(explanation="Now submit."), READY)
        self.assertEqual(self.execute(PROMPT), READY["evidence"])
        self.win.apply_step.assert_called_once()
        self.check_target.assert_called_once()

    def test_repeated_typing_after_screen_change_checks_result_before_more_work(self):
        enter = dict(action="type", text="Ready", explanation="Set the status.")
        self.board(enter, enter, READY)
        self.win.capture.side_effect = [fixtures.Frame((100,100), data)
                                        for data in (b"blank", b"filled", b"cursor")]
        self.assertEqual(self.execute(PROMPT), READY["evidence"])
        self.win.apply_step.assert_called_once()
        self.assertIn("progress_checkpoint", str(self.studio.generate.call_args_list[-1]))

    def test_repeated_action_with_incomplete_result_replans_only_missing_work(self):
        self.board(click(100), click(100), PENDING, dict(goals=["Confirm the change"]),
                   click(700), DONE, READY)
        self.assertEqual(self.execute(PROMPT), READY["evidence"])
        self.assertEqual([item.args[2]["x"] for item in self.win.apply_step.call_args_list], [100,700])
        self.assertIn(PENDING["evidence"], str(self.studio.generate.call_args_list[5]))
        self.assertIn("Confirm the change", str(self.studio.generate.call_args_list[6]))

    def test_blocked_checkpoint_never_authorizes_another_step(self):
        self.board(*four(), dict(status="blocked", evidence="Permission required."), click(900))
        with self.assertRaisesRegex(ValueError, "Permission required"):
            self.execute(PROMPT)
        self.assertEqual(self.win.apply_step.call_count, 4)

    def test_missing_checkpoint_evidence_requires_another_check_before_acting(self):
        self.board(*four(), dict(status="complete"), READY)
        self.assertEqual(self.execute(PROMPT), READY["evidence"])
        self.assertEqual(self.win.apply_step.call_count, 4)
        self.assertEqual(self.win.capture.call_count, 6)

    def test_stop_during_checkpoint_discards_answer(self):
        self.board(*four(), READY)
        def cancel(*args, **kwargs):
            self.guard.side_effect = Stopped()
            return "complete", "Ready."
        with mock.patch.object(desktop_plan, "check_result", side_effect=cancel):
            with self.assertRaises(Stopped):
                self.execute(PROMPT)
        self.assertEqual(self.win.apply_step.call_count, 4)

    def test_repeated_evidence_stops_even_if_new_inputs_are_available(self):
        self.board(*four(), PENDING, *(click(x) for x in (120,320,520,720)),
                   PENDING, *(click(x) for x in (140,340,540,740)),
                   dict(status="incomplete", evidence="Confirmation IS still   pending."), click(900))
        with self.assertRaisesRegex(ValueError, "could not confirm"):
            self.execute(PROMPT)
        self.assertEqual(self.win.apply_step.call_count, 12)

    def run_reasoner(self):
        job = dict(prompt=PROMPT, model="local", context={
            "desktop_planner":"planner", "roleMap":{"roles":{"reasoning":{"selected":"strong"}}}})
        return self.task.run(self.studio, job, mock.Mock(), self.log, lambda: False,
                             self.guard, self.commit, mock.Mock())

    @mock.patch("second_opinion._loaded", return_value="strong-instance")
    def test_only_revision_uses_explicitly_selected_loaded_reasoner(self, loaded):
        self.board(DONE, PENDING, dict(goals=["Verify Ready"]), DONE, READY)
        self.assertEqual(self.run_reasoner(), READY["evidence"])
        loaded.assert_called_once_with(self.studio, "strong")
        self.assertEqual([c.args[0] for c in self.studio.generate.call_args_list],
                         ["planner","planner","vision","vision","strong-instance","vision","vision"])

    @mock.patch("second_opinion._loaded", side_effect=ValueError("not loaded"))
    def test_unavailable_reasoner_keeps_existing_planner(self, loaded):
        self.board(DONE, PENDING, dict(goals=["Verify Ready"]), DONE, READY)
        self.assertEqual(self.run_reasoner(), READY["evidence"])
        self.assertEqual(self.studio.generate.call_args_list[4].args[0], "planner")
        self.assertIn("unavailable", str(self.log.call_args_list))

    @mock.patch("second_opinion._loaded")
    def test_no_reasoner_lookup_on_first_success(self, loaded):
        self.board(DONE, READY)
        self.assertEqual(self.run_reasoner(), READY["evidence"])
        loaded.assert_not_called()

    def test_duplicate_goals_rejected_and_recovery_order_reversible(self):
        practice = mock.Mock()
        practice.preferred.return_value = "concise"
        modes = []
        def generate(*args):
            modes.append(self.studio.fast)
            if len(modes)==1:
                return {"content":'{"goals":["Select Ready","select  ready"]}'}, "stop"
            return {"content":'{"goals":["Verify Ready"]}'}, "stop"
        self.studio.generate.side_effect = generate
        self.assertEqual(desktop_plan.plan(self.studio,"local",{},lambda:False,mock.Mock(),
                                           practice=practice), ["Verify Ready"])
        practice.recovered.assert_called_once_with("plan","regular")
        self.assertEqual(modes,[True,False])
        self.assertEqual((self.studio.fast,self.studio.budget),(True,2048))
