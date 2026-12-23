"""Authenticated in-process bridge checks. No browser or native APIs."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from tempfile import TemporaryDirectory
import time
from unittest import TestCase, mock

import form_control
import local_form as bridge
from model import Stopped
from relay import Relay
from window_control import Target


COMMAND = "Fill local print form: Part=Parts tray; Planned_g=240; Used_g=306"


class BridgeTests(TestCase):
    def setUp(self):
        self.windows = self.enterContext(mock.patch.object(bridge, "windows"))
        self.core = Relay(self.enterContext(TemporaryDirectory()), studio=mock.Mock())
        self.addCleanup(self.core.close)
        self.session = self.sign_in()
        self.actor = self.session["id"]
        self.claim = self.call("open")["claim"]
        info = self.call("register", claim=self.claim)
        self.page = info["page"]
        self.window = Target(11, 22, 33, "firefox.exe", info["title"] + " — Mozilla Firefox")
        self.windows.desktop_windows.return_value = [self.window]
        self.windows.current_target.return_value = self.window
        def activate(target, guard, commit):
            guard()
            return commit(lambda: target)
        self.windows.activate.side_effect = activate
        self.values = dict.fromkeys(form_control.FIELDS, "")
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.addCleanup(self.pool.shutdown)
        self.addCleanup(lambda: setattr(self.core, "running", None))

    def sign_in(self):
        return self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])

    def call(self, op, **body):
        if op not in ("open", "register"):
            body.setdefault("page", self.page)
        return self.core.dispatch("local_form", dict(op=op, **body), "desktop", self.session)

    def start(self, **changes):
        payload = dict(mode="desktop", prompt=COMMAND, desktopScope="entire", desktopAuto=True)
        jid = self.core.submit(payload | changes, self.session)["id"]
        self.job = self.core.job(jid)
        self.core.running = jid
        self.core.update(jid, state="running")
        def guard():
            if self.core.running != jid:
                raise Stopped()
        def commit(apply):
            with self.core.lock:
                guard()
                return apply()
        self.worker = self.pool.submit(bridge.execute, self.core, self.job, guard=guard, commit=commit,
                                       stage=mock.Mock(), log=mock.Mock())

    def ready(self):
        end = time.monotonic() + 2
        while time.monotonic() < end:
            if self.worker.done():
                self.fail(self.worker.result())
            data = self.call("poll")
            if data["state"] == "read":
                return data["token"]
            time.sleep(.005)
        self.fail("Practice tab never became ready")

    def read(self, token, **changes):
        fields = [dict(name=name, value=value, kind="text", visible=True, editable=True)
                  for name, value in self.values.items()]
        view = dict(fields=fields, visible=True, focused=True, canSubmit=False, submitted=False)
        return self.call("read", token=token, **(view | changes))

    def test_registered_page_requires_a_one_time_claim_and_same_actor(self):
        self.assertEqual(self.call("poll"), {"state": "idle"})
        with self.assertRaises(ValueError):
            self.call("register", claim=self.claim)
        with self.assertRaises(ValueError):
            self.call("poll", page="c" * 32)
        with self.assertRaises(ValueError):
            bridge.dispatch(self.core, self.sign_in(), dict(op="poll", page=self.page))
        self.core.offline = True
        with self.assertRaises(ValueError):
            self.call("open")
        self.assertFalse(self.windows.mock_calls)

    def test_session_expiry_and_project_change_fail_closed(self):
        self.core.sql("INSERT INTO project_selections VALUES(?, 'owner', 2)", self.actor)
        with self.assertRaises(ValueError):
            self.call("poll")
        self.session["_version"] = 2
        with self.assertRaises(ValueError):
            self.call("poll")
        self.core.sql("DELETE FROM sessions")
        with self.assertRaises(ValueError):
            self.call("open")
        self.assertFalse(self.windows.mock_calls)

    def test_switch_and_verified_readback_with_real_job_receipt(self):
        self.start()
        token = self.ready()
        for expected in form_control.FIELDS:
            permission = self.read(token)
            self.assertEqual(permission["state"], "permit")
            self.assertNotIn("change", permission)
            edit = self.call("permit", token=permission["token"])
            self.assertEqual(edit["change"]["name"], expected)
            self.values[expected] = edit["change"]["value"]
            token = edit["token"]
            self.assertFalse(self.worker.done())
        self.assertEqual(self.read(token), {"state": "verified"})
        self.assertIn("Nothing was submitted", self.worker.result(1))
        self.assertEqual(self.values, dict(Part="Parts tray", Planned_g="240", Used_g="306"))
        self.assertEqual(self.core.one("SELECT state FROM print_form_operations")["state"], "verified")
        self.windows.activate.assert_called_once()
        self.assertEqual(self.windows.current_target.call_count, 8)
        self.assertFalse(self.core.studio.mock_calls)

    @mock.patch("relay.emergency_stop")
    def test_real_queue_routes_form_without_model_or_gpu(self, emergency):
        jid = self.core.submit(dict(mode="desktop", prompt=COMMAND, desktopScope="entire",
                                    desktopAuto=True), self.session)["id"]
        self.worker = self.pool.submit(self.core.process_one)
        token = self.ready()
        for name in form_control.FIELDS:
            permission = self.read(token)
            edit = self.call("permit", token=permission["token"])
            self.assertEqual(edit["change"]["name"], name)
            self.values[name] = edit["change"]["value"]
            token = edit["token"]
        self.assertEqual(self.read(token), {"state": "verified"})
        self.worker.result(2)
        result = self.core.job(jid)
        self.assertEqual(result["state"], "done", result["error"])
        self.assertIn("Nothing was submitted", result["answer"])
        emergency.assert_called_once()
        self.assertFalse(self.core.studio.mock_calls)

    def test_no_native_contact_for_nonform_task(self):
        self.start(prompt="Open Firefox and click submit")
        with self.assertRaises(ValueError):
            self.worker.result(1)
        self.assertFalse(self.windows.mock_calls)

    def test_no_native_contact_without_existing_automatic_access(self):
        token = self.core.desktop.offer(self.actor, [self.window])["windows"][0]["id"]
        self.start(desktopScope="window", desktopAuto=False, window=token)
        with self.assertRaises(ValueError):
            self.worker.result(1)
        self.assertFalse(self.windows.mock_calls)

    def test_selected_window_only_does_not_enumerate_other_apps(self):
        token = self.core.desktop.offer(self.actor, [self.window])["windows"][0]["id"]
        self.start(desktopScope="window", window=token)
        self.ready()
        self.windows.desktop_windows.assert_not_called()
        self.call("stop")
        with self.assertRaises(Stopped):
            self.worker.result(1)
        self.assertEqual(self.core.job(self.job["id"])["state"], "cancelled")

    def test_ambiguous_browser_target_cannot_activate(self):
        self.windows.desktop_windows.return_value.append(replace(self.window, handle=44))
        self.start()
        with self.assertRaises(ValueError):
            self.worker.result(1)
        self.windows.activate.assert_not_called()

    def test_stale_window_between_read_and_permit_rejects_mutation(self):
        self.start()
        pending = self.read(self.ready())
        self.windows.current_target.return_value = replace(self.window, generation=99)
        with self.assertRaises(ValueError):
            self.call("permit", token=pending["token"])
        with self.assertRaises(ValueError):
            self.worker.result(1)
        self.assertEqual(self.core.one("SELECT state FROM print_form_operations")["state"], "pending")

    def test_expired_permit_does_not_wait_or_dispatch_after_timeout(self):
        self.start()
        permission = self.read(self.ready())
        with self.core.lock:
            self.core.local_forms[self.actor].flight.deadline = time.monotonic() - 1
        with self.assertRaises(ValueError):
            self.call("permit", token=permission["token"])
        with self.assertRaises(ValueError):
            self.worker.result(1)
        self.assertIsNone(self.core.local_forms[self.actor].flight)

    def test_stop_between_read_and_permit_and_late_response(self):
        self.start()
        pending = self.read(self.ready())
        self.call("stop")
        with self.assertRaises(Stopped):
            self.worker.result(1)
        with self.assertRaises(ValueError):
            self.call("permit", token=pending["token"])
        self.assertIsNone(self.core.desktop.status(self.actor, self.job["topic"]))

    def test_foreground_mismatch_or_false_focus_prevents_dispatch(self):
        self.start()
        token = self.ready()
        with self.assertRaises(ValueError):
            self.read(token, focused=False)
        with self.assertRaises(ValueError):
            self.worker.result(1)
        self.assertEqual(self.core.one("SELECT state FROM print_form_operations")["state"], "prepared")

    def test_disconnected_tab_does_not_revoke_whole_desktop_as_user_stop(self):
        self.start()
        self.ready()
        self.call("close")
        with self.assertRaises(ValueError):
            self.worker.result(1)
        self.assertTrue(self.core.desktop.status(self.actor, self.job["topic"])["auto"])

    def test_forged_completion_and_stale_observation_token_never_verify(self):
        self.start()
        token = self.ready()
        self.read(token)
        with self.assertRaises(ValueError):
            self.call("permit", token=token)
        with self.assertRaises(ValueError):
            self.worker.result(1)
        with self.assertRaises(ValueError):
            self.call("verified", token=token)
        self.assertEqual(self.core.one("SELECT state FROM print_form_operations")["state"], "pending")
