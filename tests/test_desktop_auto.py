"""Exercise chat-scoped Desktop access via the loopback API using synthetic windows."""
from contextlib import nullcontext
import json
import time
from unittest import TestCase
from unittest.mock import ANY, Mock, patch

from tests import test_relay
import window_control


EDITOR = window_control.Target(1, 20, 300, "Editor.exe", "Note")
OTHER = window_control.Target(2, 20, 300, "Editor.exe", "Other note")
CLICK = dict(action="click", x=100, y=150, explanation="Focus the requested field.")
TYPE = dict(action="type", text="Example", explanation="Enter the requested text.")
DONE = dict(action="done", explanation="The note is ready.")


class DesktopAutoTests(TestCase):
    def setUp(self):
        self.app = test_relay.HTTPTests()
        self.addCleanup(self.app.doCleanups)
        self.app.setUp()
        self.r = self.app.r
        self.sent = []
        self.clock = self.enterContext(patch("desktop.time", Mock(wraps=time)))
        self.clock.sleep.return_value = None
        self.stop_key = self.enterContext(patch("relay.emergency_stop", return_value=nullcontext()))
        self.enterContext(patch("window_control.list_windows", return_value=[EDITOR, OTHER]))
        self.enterContext(patch("window_control.target", side_effect=lambda target: target))
        self.api = self.enterContext(patch("window_control.native")).return_value
        self.api.window_snapshot.side_effect = {1: EDITOR, 2: OTHER}.get
        self.api.active_root_handle.return_value = EDITOR.handle
        self.capture = self.enterContext(patch("window_control.capture", side_effect=lambda target, **kwargs:
            window_control.Frame((640, 480), f"test frame {len(self.sent)}".encode())))
        self.enterContext(patch("desktop.select_vision", return_value="vision"))
        self.propose = self.enterContext(patch("desktop_model.propose"))
        self.apply = self.enterContext(patch("window_control.apply_step", side_effect=self.dispatch))
        self.window, self.other = self.pc("desktop_windows")["windows"]
        self.body = dict(mode="desktop", prompt="Add a note", window=self.window["id"])

    def dispatch(self, target, frame, action, stage, guard, commit, *, activate=True):
        guard()
        commit(lambda: self.sent.append(action.copy()))

    def pc(self, route, **data):
        status, result = self.app.post(route, data, self.app.pc)
        self.assertEqual(status, 200, result)
        return result

    def denied(self, route, data, token=None):
        status, result = self.app.post(route, data, token or self.app.pc)
        self.assertEqual(status, 400, result)

    def submit(self, **extra):
        job = self.pc("submit", **(self.body | extra))
        self.jid, self.topic = job["id"], job["topic"]

    def thread(self):
        return self.pc("thread", topic=self.topic)

    def run_steps(self, *actions):
        self.propose.side_effect = [step.copy() for step in actions]
        self.assertTrue(self.r.process_one())
        return self.thread()["messages"][-1]

    def test_runs_past_eight_actions_and_reuses_grant_after_manual_ttl(self):
        self.submit(desktopAuto=True)
        steps = [CLICK | {"x": 100 + i * 40} for i in range(10)] + [TYPE]
        result = self.run_steps(*steps, DONE)
        self.assertEqual(result["state"], "done", result)
        self.assertEqual(result["answer"], DONE["explanation"])
        self.assertIsNone(result["plan"])
        self.assertEqual(self.sent, steps)
        self.assertTrue(self.apply.call_args_list[0].kwargs.get("activate", True))
        self.assertFalse(any(c.kwargs.get("activate", True) for c in self.apply.call_args_list[1:]))
        self.assertNotIn(self.window["id"], json.dumps(self.r.job(self.jid)))
        self.clock.monotonic.return_value = time.monotonic() + 3600
        self.assertEqual(self.thread()["desktopAccess"], self.window | {"auto": True})
        self.submit(topic=self.topic, desktopAuto="continue")
        self.assertEqual(self.run_steps(CLICK, DONE)["state"], "done")
        self.assertEqual(self.sent, steps + [CLICK])

    def test_enabling_at_review_preserves_corrected_target_and_checks_review_id(self):
        self.submit()
        review = self.run_steps(CLICK)["plan"]
        request = dict(id=self.jid, action="approve", point=[310, 125], desktopAuto=True)
        self.denied("action", request)
        self.denied("action", request | {"reviewId": "outdated"})
        self.assertIsNone(self.thread().get("desktopAccess"))
        self.assertFalse(self.sent)
        self.pc("action", **request, reviewId=review["reviewId"])
        self.denied("action", request | {"reviewId": review["reviewId"]})
        self.assertEqual(self.run_steps(TYPE, DONE)["state"], "done")
        self.assertEqual(self.sent, [CLICK | {"x": 310, "y": 125}, TYPE])
        self.assertTrue(self.thread()["desktopAccess"]["auto"])

    def test_revoke_disables_continuation_and_new_window_requires_review(self):
        self.submit(desktopAuto=True)
        self.run_steps(DONE)
        followup = self.body | dict(topic=self.topic, desktopAuto="continue")
        self.denied("submit", followup | {"window": self.other["id"]})
        self.denied("submit", self.body | {"desktopAuto": "continue"})
        self.pc("desktop_access", topic=self.topic, op="revoke")
        self.assertIsNone(self.thread().get("desktopAccess"))
        self.denied("submit", followup)
        self.submit(topic=self.topic, window=self.other["id"])
        self.assertEqual(self.run_steps(CLICK)["state"], "review")
        self.assertFalse(self.sent)

    def test_switching_windows_does_not_transfer_or_retain_access(self):
        for invalid in (1, "yes", "continue", {"enabled": True}):
            self.denied("submit", self.body | {"desktopAuto": invalid})
        self.submit(desktopAuto=True)
        self.run_steps(DONE)
        self.submit(topic=self.topic, window=self.other["id"])
        self.assertEqual(self.run_steps(CLICK)["state"], "review")
        self.pc("action", action="decline", id=self.jid)
        self.assertIsNone(self.thread().get("desktopAccess"))
        self.denied("submit", self.body | dict(topic=self.topic, desktopAuto="continue"))
        self.assertFalse(self.sent)

    def test_unchanged_screen_stops_repeated_scroll_but_changing_pages_continue(self):
        scroll = dict(action="scroll", x=300, y=400, amount=-2, explanation="Read the rest.")
        self.submit(desktopAuto=True)
        result = self.run_steps(*([scroll] * 4), DONE)
        self.assertEqual(result["answer"], DONE["explanation"])
        self.assertEqual(self.sent, [scroll] * 4)
        self.submit(topic=self.topic, desktopAuto="continue")
        self.capture.side_effect = None
        self.capture.return_value = window_control.Frame((640, 480), b"final page")
        result = self.run_steps(*([scroll] * 10), DONE)
        self.assertNotEqual(result["answer"], DONE["explanation"])
        self.assertLess(len(self.sent), 14)

    def test_other_pc_session_and_phone_cannot_borrow_grant(self):
        self.submit(desktopAuto=True)
        self.run_steps(DONE)
        followup = self.body | dict(topic=self.topic, desktopAuto="continue")
        other = self.pc("login", code=self.r.pin)["token"]
        self.assertIsNone(self.app.post("thread", {"topic": self.topic}, other)[1].get("desktopAccess"))
        self.denied("submit", followup, other)
        self.denied("submit", followup | {"desktopAuto": True}, other)
        origin, user = "https://relay.unit.ts.net", "test@example.invalid"
        code = self.pc("pair", origin=origin)["code"]
        phone = self.app.post("login", {"code": code}, origin=origin, user=user)[1]["token"]
        for path, data in [("thread", {"topic": self.topic}), ("submit", followup),
                           ("submit", followup | {"desktopAuto": True}),
                           ("desktop_access", dict(topic=self.topic, op="revoke"))]:
            self.assertEqual(self.app.post(path, data, phone, origin, user)[0], 400)
        self.assertEqual(self.thread()["desktopAccess"]["id"], self.window["id"])
        self.assertFalse(self.sent)

    def test_stop_between_validation_and_commit_blocks_input_and_revokes(self):
        self.submit(desktopAuto=True)
        def stop_before_send(target, frame, action, stage, guard, commit, **kwargs):
            guard()
            self.pc("action", action="cancel", id=self.jid)
            commit(lambda: self.sent.append(action))
        self.apply.side_effect = stop_before_send
        self.assertEqual(self.run_steps(CLICK, DONE)["state"], "cancelled")
        self.assertFalse(self.sent)
        self.assertIsNone(self.thread().get("desktopAccess"))
        self.denied("submit", self.body | dict(topic=self.topic, desktopAuto="continue"))

    def test_emergency_stop_during_model_request_discards_late_response(self):
        self.submit(desktopAuto=True)
        def plan(*args):
            if not self.sent:
                return CLICK.copy()
            self.stop_key.call_args.args[0]()
            return TYPE.copy()
        self.propose.side_effect = plan
        self.r.process_one()
        self.assertEqual(self.thread()["messages"][-1]["state"], "cancelled")
        self.assertEqual(self.sent, [CLICK])
        self.assertIsNone(self.thread().get("desktopAccess"))

    def test_revoking_the_chat_while_running_blocks_input(self):
        self.submit(desktopAuto=True)
        def revoke(*args):
            self.pc("desktop_access", topic=self.topic, op="revoke")
            return CLICK.copy()
        self.propose.side_effect = revoke
        self.r.process_one()
        self.assertEqual(self.thread()["messages"][-1]["state"], "cancelled")
        self.assertIsNone(self.thread().get("desktopAccess"))
        self.apply.assert_not_called()

    def test_unavailable_stop_key_fails_closed_and_manual_mode_still_works(self):
        self.stop_key.side_effect = ValueError("Shortcut in use")
        self.submit(desktopAuto=True)
        self.assertEqual(self.run_steps(CLICK, DONE)["state"], "failed")
        self.assertIsNone(self.thread().get("desktopAccess"))
        self.apply.assert_not_called()
        self.submit(topic=self.topic, window=self.other["id"])
        self.assertEqual(self.run_steps(CLICK)["state"], "review")

    def test_logout_before_dispatch_invalidates_auto_task(self):
        self.submit(desktopAuto=True)
        self.pc("logout")
        self.r.process_one()
        self.assertIn(self.r.job(self.jid)["state"], ("failed", "cancelled"))
        self.capture.assert_not_called()
        self.apply.assert_not_called()

    def test_session_expiry_while_planning_blocks_the_next_input(self):
        self.submit(desktopAuto=True)
        def expire(*args):
            self.r.sql("UPDATE sessions SET expires=0")
            return CLICK.copy()
        self.propose.side_effect = expire
        self.r.process_one()
        self.assertIn(self.r.job(self.jid)["state"], ("cancelled", "failed"))
        self.assertFalse(self.sent)
        self.apply.assert_not_called()

    def test_replaced_window_cannot_receive_the_next_step(self):
        self.submit(desktopAuto=True)
        self.api.window_snapshot.side_effect = None
        self.api.window_snapshot.return_value = OTHER
        self.assertEqual(self.run_steps(CLICK, TYPE, DONE)["state"], "failed")
        self.assertEqual(self.sent, [CLICK])
        self.assertIsNone(self.thread().get("desktopAccess"))
        self.capture.assert_called_once_with(EDITOR, guard=ANY, stage=ANY)

    def test_restart_cannot_recover_an_automatic_grant(self):
        self.submit(desktopAuto=True)
        self.run_steps(DONE)
        restarted = test_relay.Relay(self.r.desk.root)
        self.addCleanup(restarted.close)
        session = restarted.auth("desktop", self.app.pc)
        thread = restarted.dispatch("thread", {"topic": self.topic}, "desktop", session)
        self.assertIsNone(thread.get("desktopAccess"))
        with self.assertRaises(ValueError):
            restarted.submit(self.body | dict(topic=self.topic, desktopAuto="continue"), session)
