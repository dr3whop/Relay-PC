"""Watch previews, approval, dedupe and restart using disposable Relay state."""
import ctypes
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock

import assistant_watch_plan as watches
import recurrences
from relay import Relay
from tests.test_access import ScriptedStudio
from tests.test_recurrences import Clock, utc


class AssistantWatchTests(TestCase):
    def setUp(self):
        self.now = utc("03-02", "13:00")
        self.clock = Clock()
        self.enterContext(mock.patch("time.time", side_effect=lambda: self.now))
        self.enterContext(mock.patch.object(recurrences, "c", SimpleNamespace(
            WinDLL=lambda _: self.clock, byref=ctypes.byref, c_ushort=ctypes.c_ushort)))
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.restart()
        self.token = self.core.login("desktop", self.core.pin)["token"]
        self.actor = self.core.auth("desktop", self.token)

    def restart(self):
        if hasattr(self, "core"):
            self.core.close()
        self.core = Relay(self.folder, ScriptedStudio())
        self.core.persist("model","fixture")
        self.addCleanup(self.core.close)

    def draft(self,event,target="",repeat=False,actor=None,scope="desktop"):
        actor=actor or self.actor
        prompt=f"Watch {target} for the requested change" if target else "Tell me when the current print finishes."
        request=self.core.dispatch("submit",{"prompt":prompt,"mode":"chat"},scope,actor)
        job=self.core.job(request["id"])
        plan={"event":event,"target":target,"repeat":repeat}
        self.assertIn("No watch was started",watches.utility(self.core,job,plan)[0])
        self.core.update(job["id"],state="done",context=json.dumps(dict(
            job["context"],chatUtility={"tool":"watch_draft","arguments":plan})))
        return job["id"]

    def start(self, job, **data):
        options={"days":7,"quietStart":"","quietEnd":""}|data
        return self.core.dispatch("watch-plan",dict(op="enable",id=job,**options),"desktop",self.actor)

    def receipts(self):
        return self.core.many("SELECT outcome FROM recurrence_days ORDER BY day")

    def test_file_preview_confirmation_and_restart_deduplicate_same_event(self):
        name=self.core.upload("watched.txt",b"first","owner")
        job=self.draft("file_changed",name,repeat=True)
        self.assertEqual([],self.core.many("SELECT id FROM recurrences"))
        preview=self.core.dispatch("watch-plan",dict(op="preview",id=job),"desktop",self.actor)
        self.assertTrue(preview["canEnable"])
        receipt=self.start(job)
        self.assertEqual(self.start(job),receipt)
        self.now+=31
        recurrences.tick(self.core)
        self.assertEqual([],self.receipts())
        path=self.core.desk.files/name
        path.write_bytes(b"changed content")
        self.now+=31
        recurrences.tick(self.core)
        self.assertEqual([{"outcome":"changed"}],self.receipts())
        self.restart()
        self.actor=self.core.auth("desktop",self.token)
        self.now+=31
        recurrences.tick(self.core)
        self.assertEqual([{"outcome":"changed"}],self.receipts())
        self.assertEqual(1,len(recurrences.today_watch_notices(self.core,self.actor,self.now)))

    def test_quiet_hours_hold_notice_and_stop_after_first_change(self):
        name=self.core.upload("quiet.txt",b"a","owner")
        job=self.draft("file_changed",name)
        receipt=self.start(job,quietStart="07:00",quietEnd="09:00")
        (self.core.desk.files/name).write_bytes(b"longer")
        self.now+=31
        recurrences.tick(self.core)
        self.assertEqual([],self.receipts())
        self.now=utc("03-02","14:00")
        recurrences.tick(self.core)
        self.assertEqual([{"outcome":"changed"}],self.receipts())
        self.assertEqual("paused",self.core.one("SELECT state FROM recurrences WHERE id=?",receipt["id"])["state"])

    def test_current_print_watch_ignores_unrelated_finishes(self):
        job=self.draft("print_finished")
        printer={"ip":"192.0.2.1","serial":"fixture","access_code":"fixture"}
        with (mock.patch("orchestrator.bridge_settings",return_value=printer),
              mock.patch("tool_provisioner.enabled",return_value={"maker"})):
            self.core.print_watchdog.observe({"print_state":"RUNNING","job_id":"one"})
            self.start(job)
            self.core.print_watchdog.observe({"print_state":"FINISH","job_id":"two"})
            self.now+=12
            recurrences.tick(self.core)
            self.assertEqual([],self.receipts())
            self.core.print_watchdog.observe({"print_state":"FINISH","job_id":"one"})
            self.now+=12
            recurrences.tick(self.core)
            self.now+=12
            recurrences.tick(self.core)
        self.assertEqual([{"outcome":"print_finished"}],self.receipts())

    def test_pairing_and_revocation_do_not_grant_watch_control(self):
        scope="https://watch-review.fixture.ts.net"
        code=self.core.dispatch("pair",{"origin":scope},"desktop",self.actor)["code"]
        phone=self.core.auth(scope,self.core.login(scope,code)["token"])
        job=self.draft("print_finished",actor=phone,scope=scope)
        draft=self.core.dispatch("watch-plan",dict(op="preview",id=job),scope,phone)
        self.assertFalse(draft["canEnable"])
        with self.assertRaisesRegex(ValueError,"on your PC"):
            self.core.dispatch("watch-plan",dict(op="enable",id=job,days=3,quietStart="",quietEnd=""),scope,phone)
        with self.assertRaisesRegex(ValueError,"current chat"):
            self.start(job)
        self.assertEqual([],self.core.many("SELECT id FROM recurrences"))

    def test_expiration_and_cancelled_watch_do_not_probe(self):
        name=self.core.upload("expires.txt",b"first","owner")
        job=self.draft("file_changed",name)
        receipt=self.start(job,days=1)
        self.now+=86431
        with mock.patch("assistant_watch_plan.observe",side_effect=AssertionError("Expired watch probed")):
            recurrences.tick(self.core)
        row=self.core.one("SELECT state,reason FROM recurrences WHERE id=?",receipt["id"])
        self.assertEqual({"state":"paused","reason":watches.EXPIRED},row)

    def test_public_page_watch_only_accepts_literal_https_target(self):
        with self.assertRaises(ValueError):
            watches.describe({"prompt":"Wait on my internal service","files":[]},
                             {"event":"url_changed","target":"http://127.0.0.1:8765"})
