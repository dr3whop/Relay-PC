"""Restart Relay against a temporary database. No Windows input, screenshots or models."""
from contextlib import nullcontext
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from relay import Relay
from tests.test_entire_desktop import EDITOR, ENTIRE


SAVED = ENTIRE | dict(desktopRemember=True)
REMEMBER = dict(op="remember", desktopScope="entire", desktopAuto=True)


class RememberDesktopTests(TestCase):
    def setUp(self):
        self.folder = self.enterContext(TemporaryDirectory())
        self.stop = self.enterContext(patch("relay.emergency_stop", return_value=nullcontext()))
        self.run = self.enterContext(patch("desktop.Task.run", autospec=True, return_value="Done."))
        self.enterContext(patch("window_control.list_windows", return_value=[EDITOR]))
        self.r = Relay(self.folder, studio=object())
        self.addCleanup(lambda: self.r.close())
        self.token = self.r.login("desktop", self.r.pin)["token"]
        self.owner = self.r.auth("desktop", self.token)["id"]

    def restart(self):
        self.r.close()
        self.r = Relay(self.folder, studio=object())

    def pc(self, route, body, token=None):
        session = self.r.auth("desktop", token or self.token)
        self.assertTrue(session)
        return self.r.dispatch(route, body, "desktop", session)

    def complete(self, request=SAVED):
        job = self.pc("submit", request)
        self.assertTrue(self.r.process_one())
        self.assertEqual(self.r.job(job["id"])["state"], "done")
        return job["topic"]

    def grant(self, topic, token=None):
        return self.pc("thread", dict(topic=topic), token)["desktopAccess"]

    def followup(self, topic):
        grant = self.grant(topic)
        self.assertIsNotNone(grant)
        self.assertIs(grant.get("remembered"), True)
        self.assertEqual(grant["scope"], "entire")
        self.assertIs(grant["auto"], True)
        return ENTIRE | dict(topic=topic, window=grant["id"], desktopAuto="continue")

    def window(self):
        token = self.pc("desktop_windows", {})["windows"][0]["id"]
        return dict(mode="desktop", prompt="Type a note", window=token, desktopAuto=True)

    def test_only_explicitly_saved_chat_restores_and_rotates_its_token(self):
        topic = self.complete()
        other = self.complete(ENTIRE)
        self.assertNotIn("remembered", self.grant(other))
        old = self.followup(topic)
        self.restart()
        self.assertIsNone(self.grant(other))
        current = self.followup(topic)
        self.assertNotEqual(current["window"], old["window"])
        for invalid in (old, current | dict(topic=other)):
            with self.assertRaises(ValueError):
                self.pc("submit", invalid)
        self.assertEqual(self.complete(current), topic)
        self.restart()
        self.assertNotEqual(self.followup(topic)["window"], current["window"])

    def test_save_completed_chat_after_upgrade_without_running_it_again(self):
        topic = self.complete(ENTIRE)
        self.restart()
        self.assertIsNone(self.grant(topic))
        self.pc("desktop_access", REMEMBER | dict(topic=topic))
        self.followup(topic)
        self.restart()
        self.followup(topic)
        self.assertFalse(self.r.process_one())
        self.assertEqual(len(self.pc("thread", dict(topic=topic))["messages"]), 1)
        self.run.assert_called_once()

    def test_remember_requires_explicit_idle_entire_desktop_request(self):
        job = self.pc("submit", ENTIRE)
        request = REMEMBER | dict(topic=job["topic"])
        with self.assertRaises(ValueError):
            self.pc("desktop_access", request)
        self.r.process_one()
        for changes in (dict(desktopAuto=False), dict(desktopAuto=1), dict(desktopScope="window"),
                        dict(window=self.window()["window"]), dict(topic="nonexistent")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.pc("desktop_access", request | changes)
        self.restart()
        self.assertIsNone(self.grant(job["topic"]))

    def test_window_and_non_boolean_options_cannot_create_saved_access(self):
        with self.assertRaises(ValueError):
            self.pc("submit", self.window() | dict(desktopRemember=True))
        for invalid in (1, "true", [], {}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.pc("submit", ENTIRE | dict(desktopRemember=invalid))
        self.assertFalse(self.r.desktop.grants)
        self.assertFalse(self.r.process_one())

    def test_interrupted_request_is_never_replayed(self):
        topic = self.complete()
        job = self.pc("submit", self.followup(topic))
        self.restart()
        self.assertFalse(self.r.process_one())
        self.assertEqual(self.r.job(job["id"])["state"], "failed")
        self.followup(topic)
        self.run.assert_called_once()

    def test_failed_run_keeps_full_grant_but_discards_target_and_actions(self):
        def failed(task, *args):
            task.choice.target = EDITOR
            task.history.append("Click")
            raise ValueError("Window capture failed")

        other = self.r.login("desktop", self.r.pin)["token"]
        for request in (SAVED, ENTIRE):
            with self.subTest(saved=request is SAVED):
                self.run.side_effect = failed
                job = self.pc("submit", request)
                topic = job["topic"]
                grant = self.grant(topic)
                self.assertTrue(self.r.process_one())
                self.assertEqual(self.r.job(job["id"])["state"], "failed")
                self.assertEqual(self.grant(topic), grant)
                self.assertIsNone(self.grant(topic, other))
                self.assertNotIn(job["id"], self.r.desktop.tasks)
                self.assertFalse(self.r.process_one())
                followup = ENTIRE | dict(topic=topic, window=grant["id"], desktopAuto="continue")
                self.run.side_effect = None
                self.assertEqual(self.complete(followup), topic)
                task = self.run.call_args.args[0]
                self.assertIsNone(task.choice.target)
                self.assertFalse(task.history)
                self.assertTrue(task.automatic)

    def test_failed_followup_keeps_saved_access_after_restart_without_replay(self):
        topic = self.complete()
        self.run.side_effect = TimeoutError()
        job = self.pc("submit", self.followup(topic))
        self.assertTrue(self.r.process_one())
        self.restart()
        self.assertEqual(self.r.job(job["id"])["state"], "failed")
        self.assertFalse(self.r.process_one())
        self.assertEqual(self.run.call_count, 2)
        self.run.side_effect = None
        self.assertEqual(self.complete(self.followup(topic)), topic)

    def test_failed_queue_preserves_existing_grant_but_rolls_back_new_permission(self):
        topic = self.complete()
        followup = self.followup(topic)
        self.r.sql("""CREATE TEMP TRIGGER reject_jobs BEFORE INSERT ON jobs
                      BEGIN SELECT RAISE(ABORT, 'queue unavailable'); END""")
        for request in (followup, SAVED):
            with self.assertRaises(sqlite3.IntegrityError):
                self.pc("submit", request)
        self.assertFalse(self.r.desktop.tasks)
        self.assertEqual(self.followup(topic), followup)
        self.assertEqual(set(self.r.desktop.grants), {(self.owner, topic)})

    def test_session_expiry_during_failure_revokes_full_access(self):
        def fail_after_expiry(*args):
            self.r.sql("UPDATE sessions SET expires=0 WHERE id=?", self.owner)
            raise ValueError("PC sign-in expired")
        self.run.side_effect = fail_after_expiry
        job = self.pc("submit", SAVED)
        self.assertTrue(self.r.process_one())
        self.assertEqual(self.r.job(job["id"])["state"], "failed")
        self.assertIsNone(self.r.desktop.status(self.owner, job["topic"]))

    def test_saved_access_does_not_transfer_to_another_pc_login_or_phone(self):
        topic = self.complete()
        other = self.r.login("desktop", self.r.pin)["token"]
        origin = "https://relay.demo.ts.net"
        scope = origin + "|example"
        code = self.pc("pair", dict(origin=origin))["code"]
        phone = self.r.login(scope, code)["token"]
        self.restart()
        followup = self.followup(topic)
        self.assertIsNone(self.grant(topic, other))
        with self.assertRaises(ValueError):
            self.pc("submit", followup, other)
        session = self.r.auth(scope, phone)
        self.assertTrue(session)
        for route, body in (("thread", dict(topic=topic)), ("submit", followup),
                            ("desktop_access", REMEMBER | dict(topic=topic))):
            with self.subTest(route=route), self.assertRaises(ValueError):
                self.r.dispatch(route, body, scope, session)
        self.assertEqual(self.followup(topic), followup)

    def test_revoking_stopping_or_narrowing_removes_access_across_restarts(self):
        for action in ("revoke", "cancel", "hotkey", "window"):
            with self.subTest(action=action):
                topic = self.complete()
                self.restart()
                followup = self.followup(topic)
                if action == "revoke":
                    self.pc("desktop_access", dict(op="revoke", topic=topic))
                elif action == "window":
                    self.complete(self.window() | dict(topic=topic))
                else:
                    job = self.pc("submit", followup)
                    if action == "cancel":
                        self.pc("action", dict(action="cancel", id=job["id"]))
                    else:
                        self.run.side_effect = lambda *args: self.stop.call_args.args[0]()
                        self.r.process_one()
                        self.run.side_effect = None
                    self.assertEqual(self.r.job(job["id"])["state"], "cancelled")
                self.restart()
                self.assertIsNone(self.grant(topic))
                with self.assertRaises(ValueError):
                    self.pc("submit", followup)

    def test_deleting_chat_removes_only_its_saved_access(self):
        removed, kept = self.complete(), self.complete()
        self.pc("remove_topic", dict(topic=removed))
        self.restart()
        self.assertIsNone(self.r.desktop.status(self.owner, removed))
        self.followup(kept)

    def test_logout_clears_saved_access(self):
        topic = self.complete()
        self.pc("logout", {})
        self.restart()
        self.assertFalse(self.r.auth("desktop", self.token))
        self.assertIsNone(self.r.desktop.status(self.owner, topic))

    def test_expired_session_cannot_restore_saved_access(self):
        topic = self.complete()
        self.r.sql("UPDATE sessions SET expires=0 WHERE id=?", self.owner)
        self.restart()
        self.assertFalse(self.r.auth("desktop", self.token))
        self.assertIsNone(self.r.desktop.status(self.owner, topic))
