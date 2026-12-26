"""Whole-desktop permissions through a temporary Relay API. No Windows actions."""
from contextlib import nullcontext
import json
from unittest import TestCase
from unittest.mock import patch

from tests import test_relay
from window_control import Target


ENTIRE = dict(mode="desktop", prompt="Open an editor", desktopAuto=True, desktopScope="entire")
EDITOR = Target(111, 22, 333, "Example.exe", "Note")


class EntireDesktopTests(TestCase):
    def setUp(self):
        self.app = test_relay.HTTPTests()
        self.addCleanup(self.app.doCleanups)
        self.app.setUp()
        self.relay = self.app.r
        self.stop = self.enterContext(patch("relay.emergency_stop", return_value=nullcontext()))
        self.run = self.enterContext(patch("desktop.Task.run", autospec=True, return_value="Finished."))
        self.windows = self.enterContext(patch("window_control.list_windows", return_value=[EDITOR]))

    def post(self, route, data, *, token=None, expected=200):
        status, result = self.app.post(route, data, token or self.app.pc)
        self.assertEqual(status, expected, (route, result))
        return result

    def thread(self, job, token=None):
        return self.post("thread", {"topic":job["topic"]}, token=token)

    def complete(self, job):
        self.assertTrue(self.relay.process_one())
        self.assertEqual(self.relay.job(job["id"])["state"], "done")

    def continuation(self, job):
        grant = self.thread(job)["desktopAccess"]
        self.assertTrue(grant["id"])
        self.assertEqual(grant, dict(id=grant["id"], scope="entire", name="Entire desktop", auto=True))
        return ENTIRE | dict(topic=job["topic"], desktopAuto="continue", window=grant["id"])

    def window_request(self):
        window = self.post("desktop_windows", {})["windows"][0]
        return dict(mode="desktop", prompt="Edit the note", window=window["id"])

    def test_no_picker_required_and_followup_must_match_the_original_grant(self):
        job = self.post("submit", ENTIRE)
        self.complete(job)
        followup = self.continuation(job)
        self.assertNotIn(followup["window"], json.dumps(self.relay.job(job["id"])))
        self.assertTrue(self.relay.pc_only(job["topic"]))
        for missing in ("topic", "window", "desktopScope", "desktopAuto"):
            request = {k:v for k,v in followup.items() if k != missing}
            self.post("submit", request, expected=400)
        self.post("submit", followup | {"window":"stale"}, expected=400)
        self.complete(self.post("submit", followup))
        self.assertEqual(self.continuation(job), followup)
        self.assertEqual(self.stop.call_count, 2)
        self.windows.assert_not_called()

    def test_ambiguous_or_non_boolean_opt_in_never_enables_entire_desktop(self):
        for value in (False, None, "continue", "true", 1, []):
            self.post("submit", ENTIRE | {"desktopAuto":value}, expected=400)
        for value in ("unknown", True, ["entire"]):
            self.post("submit", ENTIRE | {"desktopScope":value}, expected=400)
        self.assertFalse(self.relay.desktop.grants)
        self.assertFalse(self.relay.many("SELECT id FROM jobs"))

    def test_single_window_token_cannot_be_used_to_continue_across_the_desktop(self):
        request = self.window_request()
        job = self.post("submit", request | {"desktopAuto":True})
        self.complete(job)
        initial = self.thread(job)["desktopAccess"]
        self.assertNotEqual(initial.get("scope"), "entire")
        for permission in ("continue", True):
            self.post("submit", request | dict(topic=job["topic"], desktopScope="entire",
                                               desktopAuto=permission), expected=400)
        self.assertEqual(self.thread(job)["desktopAccess"], initial)
        self.complete(self.post("submit", ENTIRE | dict(topic=job["topic"])))
        followup = self.continuation(job)
        self.assertNotEqual(followup["window"], request["window"])
        self.complete(self.post("submit", request | dict(topic=job["topic"], desktopAuto=True)))
        self.post("submit", followup, expected=400)
        self.assertEqual(self.thread(job)["desktopAccess"], initial)

    def test_review_escalation_requires_live_review_and_preserves_the_corrected_point(self):
        def review(task, *args):
            task.action = dict(action="click", x=10, y=20, explanation="Focus the field.")
            task.review = dict(kind="desktop", reviewId="this-review", point=[10,20])
            return ""
        self.run.side_effect = review
        initial = self.window_request()
        job = self.post("submit", initial)
        self.relay.process_one()
        self.assertEqual(self.thread(job)["messages"][-1]["state"], "review")
        approve = dict(id=job["id"], action="approve", point=[250,500], reviewId="this-review",
                       desktopAuto=True, desktopScope="entire")
        for changed in (dict(reviewId="old"), dict(point=[1001,10]), dict(desktopAuto=False),
                        dict(desktopScope="unknown"), dict(allowChat=True)):
            self.post("action", approve | changed, expected=400)
            self.assertIsNone(self.thread(job).get("desktopAccess"))
        other = self.post("login", dict(code=self.relay.pin))["token"]
        self.post("action", approve, token=other, expected=400)
        self.post("action", approve)
        self.post("action", approve, expected=400)
        self.run.side_effect = None
        self.complete(job)
        self.assertNotEqual(initial["window"], self.continuation(job)["window"])
        task = self.run.call_args.args[0]
        self.assertTrue(task.automatic)
        self.assertEqual([task.action["x"],task.action["y"]], [250,500])
        self.stop.assert_called_once()

    def test_grant_is_private_to_its_pc_session_and_chat(self):
        job = self.post("submit", ENTIRE)
        self.complete(job)
        followup = self.continuation(job)
        second = self.post("submit", ENTIRE)
        self.complete(second)
        self.post("submit", followup | dict(topic=second["topic"]), expected=400)
        other = self.post("login", dict(code=self.relay.pin))["token"]
        self.assertIsNone(self.thread(job, other).get("desktopAccess"))
        self.post("submit", followup, token=other, expected=400)
        origin, user = "https://relay.unit.ts.net", "test@example.invalid"
        code = self.post("pair", dict(origin=origin))["code"]
        phone = self.app.post("login", dict(code=code), origin=origin, user=user)[1]["token"]
        for path, data in [("submit", ENTIRE), ("submit", followup), ("thread", dict(topic=job["topic"])),
                           ("desktop_access", dict(topic=job["topic"], op="revoke"))]:
            self.assertEqual(self.app.post(path, data, phone, origin, user)[0], 400)
        self.assertEqual(self.continuation(job), followup)

    def test_revoke_and_stop_clear_access_and_invalidate_the_previous_token(self):
        for stop in ("revoke", "cancel", "hotkey"):
            with self.subTest(stop=stop):
                job = self.post("submit", ENTIRE)
                followup = self.continuation(job)
                if stop == "hotkey":
                    self.run.side_effect = lambda *args: self.stop.call_args.args[0]()
                    self.relay.process_one()
                elif stop == "revoke":
                    self.post("desktop_access", dict(topic=job["topic"], op="revoke"))
                else:
                    self.post("action", dict(id=job["id"], action="cancel"))
                self.assertEqual(self.relay.job(job["id"])["state"], "cancelled")
                self.assertIsNone(self.thread(job).get("desktopAccess"))
                self.post("submit", followup, expected=400)

    def test_logout_cancels_queued_entire_desktop_task(self):
        job = self.post("submit", ENTIRE)
        followup = self.continuation(job)
        self.post("logout", {})
        self.assertFalse(self.relay.process_one())
        self.run.assert_not_called()
        self.assertFalse(self.relay.desktop.grants)
        self.post("submit", followup, expected=401)

    def test_revocation_at_the_last_guard_prevents_a_late_action(self):
        job = self.post("submit", ENTIRE)
        dispatched = []
        def revoke(task, studio, request, stage, log, cancelled, guard, commit, model_chosen):
            guard()
            self.post("desktop_access", dict(topic=job["topic"], op="revoke"))
            commit(lambda: dispatched.append(True))
        self.run.side_effect = revoke
        self.assertTrue(self.relay.process_one())
        self.assertFalse(dispatched)
        self.assertEqual(self.relay.job(job["id"])["state"], "cancelled")
        self.assertIsNone(self.thread(job).get("desktopAccess"))

    def test_regrant_issues_a_new_token_and_deleting_chat_removes_access(self):
        job = self.post("submit", ENTIRE)
        self.complete(job)
        original = self.continuation(job)
        self.post("desktop_access", dict(topic=job["topic"], op="revoke"))
        self.complete(self.post("submit", ENTIRE | dict(topic=job["topic"])))
        renewed = self.continuation(job)
        self.assertNotEqual(original["window"], renewed["window"])
        self.post("submit", original, expected=400)
        self.post("remove_topic", dict(topic=job["topic"]))
        self.assertFalse(self.relay.desktop.grants)
        self.post("submit", renewed, expected=400)

    def test_restart_discards_grant_and_does_not_resume_the_queue(self):
        job = self.post("submit", ENTIRE)
        followup = self.continuation(job)
        restarted = test_relay.Relay(self.relay.desk.root)
        self.addCleanup(restarted.close)
        self.assertFalse(restarted.process_one())
        self.assertEqual(restarted.job(job["id"])["state"], "failed")
        session = restarted.auth("desktop", self.app.pc)
        thread = restarted.dispatch("thread", dict(topic=job["topic"]), "desktop", session)
        self.assertIsNone(thread.get("desktopAccess"))
        with self.assertRaises(ValueError):
            restarted.submit(followup, session)
        self.run.assert_not_called()
