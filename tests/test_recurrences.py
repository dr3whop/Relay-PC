"""Disposable SQLite and synthetic Windows time, with no real clock or model changes."""
from concurrent.futures import ThreadPoolExecutor
import ctypes
from datetime import datetime, timedelta, UTC
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock

import operations
import project_spaces
import recurrences as schedules
from relay import Relay
from tests.test_access import ScriptedStudio
import workbook


LOG = b"Part,Planned_g,Used_g\nA,100,129\nB,240,306\n"


def utc(day, at):
    return datetime.fromisoformat(f"2026-{day}T{at}").replace(tzinfo=UTC).timestamp()


class Clock:
    """Simulate the three kernel32 functions without touching the host time zone."""
    name = "Synthetic Eastern"
    daylight = 60
    disabled = False

    def GetDynamicTimeZoneInformation(self, info):
        info._obj.key = self.name
        info._obj.disabled = self.disabled
        return 1

    def GetTimeZoneInformationForYear(self, year, info, rules):
        rules._obj.bias = 300
        rules._obj.daylightBias = -self.daylight
        rules._obj.daylightDate.month = 3
        return 1

    def SystemTimeToTzSpecificLocalTimeEx(self, info, value, output):
        w = value._obj
        dt = datetime(w.year, w.month, w.day, w.hour, w.minute, w.second)
        summer = datetime(2026, 3, 8, 7) <= dt < datetime(2026, 11, 1, 6)
        dt += timedelta(minutes=-300 + (self.daylight if summer and not self.disabled else 0))
        for k in ("year", "month", "day", "hour", "minute", "second"):
            setattr(output._obj, k, getattr(dt, k))
        return 1


class RecurrenceTests(TestCase):
    def setUp(self):
        self.now = utc("03-02", "13:00")
        self.clock = Clock()
        self.enterContext(mock.patch("time.time", side_effect=lambda:self.now))
        self.enterContext(mock.patch.object(schedules, "c", SimpleNamespace(
            WinDLL=lambda _:self.clock, byref=ctypes.byref, c_ushort=ctypes.c_ushort)))
        self.launch = self.enterContext(mock.patch("operations.launch_workbook",
                                                  side_effect=AssertionError("No app launches")))
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.studio = ScriptedStudio()
        self.restart()
        self.core.persist("model", "fixture")
        self.pc = self.login()
        self.chat = dict(op="create", requestId="a"*32, kind="chat", prompt="Plan a study break.",
                         at="09:00", cadence="daily", missed="latest")
        self.copy = dict(op="create", requestId="b"*32, kind="workbook", source="log.csv",
                         at="09:00", cadence="daily", missed="latest")

    def restart(self):
        if hasattr(self, "core"):
            self.core.close()
        self.core = Relay(self.folder, self.studio)
        self.addCleanup(self.core.close)
        schedules.migrate(self.core.db)
        schedules.migrate(self.core.db)

    def login(self):
        return self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])

    def send(self, data=None, session=None):
        return schedules.dispatch(self.core, self.pc if session is None else session,
                                  {"op":"list"} if data is None else data)["schedules"]

    def change(self, op, row):
        return self.send(dict(op=op, id=row["id"], revision=row["revision"]))

    def tick(self, day, at):
        self.now = utc(day, at)
        return schedules.tick(self.core)

    def run_copy(self, job):
        def guard():
            schedules.validate(self.core, job)
            self.core.check_workbook(job)
        self.core.update(job["id"], state="running")
        return operations.execute(self.core, job, guard, mock.Mock(), mock.Mock())

    def test_overnight_is_opt_in_and_claims_only_the_scheduled_minute(self):
        controller = self.core.improvements = mock.Mock(overnight=mock.Mock(return_value="running"))
        data = dict(op="create", requestId="c"*32, kind="overnight", at="02:00",
                    cadence="daily", missed="skip")
        with self.assertRaisesRegex(ValueError, "skip missed"):
            self.send(dict(data, missed="latest"))
        self.tick("03-03", "07:00")
        controller.overnight.assert_not_called()
        row, = self.send(data)
        self.tick("03-04", "07:02")
        self.assertEqual(self.send()[0]["last"]["state"], "missed")
        controller.overnight.assert_not_called()
        self.tick("03-05", "07:00")
        self.tick("03-05", "07:00")
        controller.overnight.assert_called_once()
        actor, model, run, finished = controller.overnight.call_args.args
        self.assertEqual((actor["id"], model, run), (self.pc["id"], "fixture", (row["id"], "2026-03-05")))
        self.assertEqual(self.core.many("SELECT id FROM jobs"), [])
        finished("review")
        self.assertIn("Improve Relay", self.send()[0]["last"]["summary"])
        self.change("pause", self.send()[0])
        controller.cancel_overnight.assert_called_once_with(row["id"])

    def test_idempotent_creation_and_versioned_controls(self):
        first, = self.send(self.chat)
        self.assertEqual(first["nextLocal"], "2026-03-02 09:00 UTC-05:00")
        self.assertEqual(first["timezone"], "Synthetic Eastern (Windows)")
        self.assertEqual(self.send(self.chat), [first])
        with self.assertRaises(ValueError):
            self.send(dict(self.chat, prompt="Changed"))
        paused, = self.change("pause", first)
        self.assertIsNone(paused["next"])
        with self.assertRaises(ValueError):
            self.change("resume", first)
        self.assertEqual(self.tick("03-04", "15:30"), [])
        resumed, = self.change("resume", paused)
        self.assertEqual(resumed["next"], utc("03-05", "14:00"))
        self.assertEqual(self.change("cancel", resumed), [])
        with self.assertRaises(ValueError):
            self.send(self.chat)
        self.assertEqual(self.core.one("SELECT prompt FROM recurrences")["prompt"], "")

    def test_typed_only_and_bounded(self):
        invalid = [dict(kind="agent"), dict(cadence="hourly"), dict(cadence="weekly"),
                   dict(cadence="weekly", weekday=True), dict(weekday=3), dict(missed="all"),
                   dict(prompt=""), dict(prompt="\0"), dict(prompt="x"*4001),
                   dict(at="24:00"), dict(at="9:00"), dict(at="09:60"), dict(requestId=None),
                   dict(requestId="x"*32), dict(topic="old"), dict(files=["log.csv"]),
                   dict(owner="pc"), dict(offline=False), dict(timezone="UTC"), dict(tools=True),
                   dict(targets=[]), dict(context={"workbook":{}}), dict(mode="agent")]
        for fields in invalid:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.send(self.chat | fields)
        self.assertEqual(self.send(), [])
        for i in range(schedules.MAX_SCHEDULES):
            self.send(dict(self.chat, requestId=f"{i:032x}"))
        with self.assertRaises(ValueError):
            self.send(self.chat)

    def test_sleep_restart_and_newest_only_even_after_a_week(self):
        self.send(self.chat)
        self.now = utc("03-11", "17:00")
        self.restart()
        jid, = schedules.tick(self.core)
        self.assertEqual(self.core.job(jid)["due"], utc("03-11", "13:00"))
        self.assertEqual(self.send()[0]["nextLocal"], "2026-03-12 09:00 UTC-04:00")
        self.restart()
        self.assertEqual(schedules.tick(self.core), [])
        schedules.validate(self.core, self.core.job(jid))
        newer, = self.tick("03-13", "14:00")
        self.assertNotEqual(jid, newer)
        self.assertEqual(self.core.job(jid)["state"], "cancelled")
        self.assertEqual(len(self.core.many("SELECT * FROM recurrence_days")), 2)

    def test_file_change_queues_chat_once_and_persists_quiet_history_across_restart(self):
        target = self.folder / "watched.txt"
        target.write_text("first", encoding="utf-8")
        self.send(dict(self.chat, condition={"type": "file_changed", "target": str(target)}))
        self.assertEqual(self.tick("03-02", "14:00"), [])
        self.restart()
        self.assertEqual(self.tick("03-03", "14:00"), [])
        row, = self.send()
        self.assertTrue(row["notify_only_on_change"])
        self.assertEqual(row["last"]["timestamp"], utc("03-03", "14:00"))
        self.assertEqual(row["last"]["summary"], "The watched target stayed the same.")
        self.assertEqual([run["state"] for run in row["history"]], ["unchanged", "baseline"])
        self.assertEqual(self.core.many("SELECT id FROM jobs"), [])
        target.write_text("a different size", encoding="utf-8")
        jid, = self.tick("03-04", "14:00")
        self.assertEqual(schedules.tick(self.core), [])
        self.now += 5
        self.core.update(jid, state="done")
        row, = self.send()
        self.assertEqual((row["last"]["state"], row["last"]["id"], row["last"]["timestamp"]),
                         ("done", jid, self.now))

    def test_folder_watch_tracks_nested_changes_and_deletion_without_a_job(self):
        target = self.folder / "reports"
        nested = target / "daily"
        nested.mkdir(parents=True)
        self.core.persist("model", "")
        request = dict(self.chat, kind="check", condition={"type": "file_changed", "target": str(target)})
        del request["prompt"]
        self.send(request)
        self.assertEqual(self.tick("03-02", "14:00"), [])
        report = nested / "status.txt"
        report.write_text("ready", encoding="utf-8")
        self.assertEqual(self.tick("03-03", "14:00"), [])
        report.unlink()
        self.assertEqual(self.tick("03-04", "14:00"), [])
        self.assertEqual([run["state"] for run in self.send()[0]["history"]],
                         ["changed", "changed", "baseline"])
        self.assertEqual(self.core.many("SELECT id FROM jobs"), [])

    def test_url_failure_preserves_baseline_and_unchanged_never_enqueues(self):
        target = "https://api.github.com/repos/example/project/commits/main"
        condition = {"type": "url_changed", "target": target}
        self.send(dict(self.chat, condition=condition, notify_only_on_change=False))
        with mock.patch.object(schedules, "_url_observation", side_effect=["one", OSError(), "one", "two"]) as probe:
            for day in ("03-02", "03-03", "03-04"):
                self.assertEqual(self.tick(day, "14:00"), [])
            row, = self.send()
            self.assertFalse(row["notify_only_on_change"])
            self.assertEqual([run["state"] for run in row["history"]],
                             ["unchanged", "check_failed", "baseline"])
            self.assertEqual(self.core.many("SELECT id FROM jobs"), [])
            self.assertEqual(len(self.tick("03-05", "14:00")), 1)
            self.assertEqual(probe.call_args_list, [mock.call(target)] * 4)

    def test_watch_input_and_http_read_are_bounded(self):
        for condition in ({"type": "file_changed", "target": "relative.txt"},
                          {"type": "url_changed", "target": "file:///local.txt"},
                          {"type": "url_changed", "target": "https://user:pass@example.org"}):
            with self.subTest(condition=condition), self.assertRaises(ValueError):
                self.send(dict(self.chat, condition=condition))
        target = "https://example.org/status"
        condition = {"type": "url_changed", "target": target}
        with self.assertRaisesRegex(ValueError, "Standard profile"):
            schedules._condition({"condition": condition}, offline=True)
        response = mock.MagicMock()
        response.__enter__.return_value = response
        response.read1.side_effect = [b"ready", b"", b"too long"]
        with mock.patch.object(schedules, "build_opener") as opener:
            opener.return_value.open.return_value = response
            self.assertEqual(schedules._observe(condition), sha256(b"ready").hexdigest())
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual((request.get_method(), request.full_url), ("GET", target))
            with mock.patch.object(schedules, "_MAX_RESPONSE", 3):
                self.assertIsNone(schedules._observe(condition))

    def test_pause_during_watch_discards_the_observation(self):
        condition = {"type": "url_changed", "target": "https://example.org/status"}
        row, = self.send(dict(self.chat, condition=condition))

        def pause(_):
            self.change("pause", row)
            return "stale"

        with mock.patch.object(schedules, "_observe", side_effect=pause):
            self.assertEqual(self.tick("03-02", "14:00"), [])
        paused, = self.send()
        self.assertEqual(paused["state"], "paused")
        self.assertIsNone(paused["last"])
        self.assertIsNone(self.core.one("SELECT observation FROM recurrences")["observation"])

    def test_skip_policy_only_allows_start_during_due_minute(self):
        self.send(dict(self.chat, missed="skip"))
        self.assertEqual(self.tick("03-03", "14:01"), [])
        self.assertEqual(self.send()[0]["last"]["state"], "missed")
        jid, = self.tick("03-04", "14:00:59")
        job = self.core.job(jid)
        schedules.validate(self.core, job, starting=True)
        self.now += 1
        self.restart()
        with self.assertRaisesRegex(ValueError, "expired"):
            schedules.validate(self.core, job)
        self.core.update(jid, state="running")
        with self.assertRaisesRegex(ValueError, "expired"):
            schedules.validate(self.core, job, starting=True)

    def test_missing_hour_is_skipped_for_weekly_and_nonhour_changes(self):
        self.clock.daylight = 30
        row, = self.send(dict(self.chat, cadence="weekly", weekday=6, at="02:15"))
        self.assertEqual(row["nextLocal"], "2026-03-15 02:15 UTC-04:30")
        self.assertEqual(self.tick("03-08", "08:30"), [])
        self.assertEqual(len(self.tick("03-15", "06:45")), 1)

    def test_weekdays_skip_weekend_and_preserve_wall_time_across_dst(self):
        self.now = utc("03-06", "14:00")
        row, = self.send(dict(self.chat, cadence="weekdays"))
        self.assertEqual(row["nextLocal"], "2026-03-09 09:00 UTC-04:00")
        self.assertEqual(self.tick("03-08", "13:00"), [])
        self.assertEqual(len(self.tick("03-09", "13:00")), 1)

    def test_overlap_claims_first_instant_once_even_after_clock_rollback(self):
        self.now = utc("10-31", "17:00")
        self.pc = self.login()
        row, = self.send(dict(self.chat, at="01:30"))
        self.assertEqual(row["next"], utc("11-01", "05:30"))
        jid, = self.tick("11-01", "05:30")
        self.core.cancel_task(jid)
        self.core.sql("DELETE FROM jobs WHERE id=?", jid)
        self.assertEqual(self.send()[0]["last"]["state"], "deleted")
        paused, = self.change("pause", row)
        self.now = utc("11-01", "04:30")
        self.change("resume", paused)
        self.restart()
        self.assertEqual(self.tick("11-01", "05:30"), [])
        self.assertEqual(self.tick("11-01", "06:30"), [])
        self.assertEqual(self.send()[0]["nextLocal"], "2026-11-02 01:30 UTC-05:00")

    def test_zone_changes_fail_closed_and_unavailable_clock_allows_cancellation(self):
        self.send(self.chat)
        self.clock.disabled = True
        self.assertEqual(self.tick("03-02", "14:00"), [])
        row, = self.send()
        self.assertEqual(row["state"], "paused")
        with self.assertRaises(ValueError):
            self.change("resume", row)
        self.clock.name = ""
        self.assertEqual(self.change("cancel", row), [])
        with self.assertRaises(ValueError):
            self.send(dict(self.chat, requestId="c"*32))

    def test_actor_project_profile_and_revision_scope(self):
        row, = self.send(self.chat)
        second = self.login()
        self.assertEqual(self.send(session=second), [])
        with self.assertRaises(ValueError):
            self.send(dict(op="pause", id=row["id"], revision=row["revision"]), second)
        self.core.sql("INSERT INTO sessions VALUES('phone','x','paired',?,?)", self.now, self.now+5000)
        for client in ({"id":"phone"}, {}, self.pc | {"_space":"other"}, self.pc | {"_version":3}):
            with self.assertRaises(ValueError):
                self.send(self.chat, client)
        self.core.offline = True
        self.assertEqual(self.send(), [])
        self.assertEqual(self.tick("03-02", "14:00"), [])
        self.core.offline = False
        project_spaces.dispatch(self.core, self.pc, dict(op="create", name="Study", version=0))
        self.assertEqual(schedules.tick(self.core), [])
        project_spaces.dispatch(self.core, self.pc, dict(op="select", project="owner", version=1))
        self.pc["_version"] = 2
        paused, = self.send()
        self.assertEqual(paused["state"], "paused")
        self.assertEqual(self.change("resume", paused)[0]["next"], utc("03-03", "14:00"))

    def test_expired_sign_in_never_executes_even_after_restart(self):
        self.send(self.chat)
        jid, = self.tick("03-02", "14:00")
        job = self.core.job(jid)
        self.core.sql("UPDATE sessions SET expires=?", self.now)
        with self.assertRaises(ValueError):
            schedules.validate(self.core, job)
        self.restart()
        with self.assertRaises(ValueError):
            schedules.validate(self.core, job)
        self.assertEqual(self.send(session=self.login()), [])
        self.assertEqual(self.tick("03-03", "14:00"), [])

    def test_logout_interrupts_running_and_queued_work_only_for_that_actor(self):
        other = self.login()
        self.send(self.chat)
        self.send(dict(self.chat, requestId="c"*32))
        self.send(self.chat, other)
        queued = self.tick("03-02", "14:00")
        own = [jid for jid in queued if self.core.job(jid)["actor"] == self.pc["id"]]
        self.core.running = own[0]
        self.core.update(own[0], state="running")
        schedules.revoke(self.core, self.pc["id"])
        self.assertIsNone(self.core.running)
        self.assertEqual([self.core.job(j)["state"] for j in own], ["cancelled", "cancelled"])
        untouched, = set(queued) - set(own)
        schedules.validate(self.core, self.core.job(untouched))
        self.assertEqual(len(self.send(session=other)), 1)

    def test_offline_profile_jobs_remain_bound_to_the_original_model(self):
        self.core.offline = True
        with self.assertRaisesRegex(ValueError, "Chat model"):
            self.send(self.chat)
        self.core.persist("model", "offline-fixture")
        self.send(self.chat)
        jid, = self.tick("03-02", "14:00")
        job = self.core.job(jid)
        self.assertTrue(job["context"]["offline"])
        self.assertEqual(job["context"]["roleMap"]["profile"], "offline")
        self.assertEqual(job["model"], "offline-fixture")
        schedules.validate(self.core, job)
        self.core.offline = False
        self.assertEqual(self.send(), [])
        with self.assertRaises(ValueError):
            schedules.validate(self.core, job)
        self.assertFalse(self.core.process_one())

    def test_queue_and_ledger_commit_together_under_contention(self):
        self.send(self.chat)
        self.core.sql("""CREATE TRIGGER fail_claim BEFORE INSERT ON recurrence_days
                         BEGIN SELECT RAISE(ABORT,'fault'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.tick("03-02", "14:00")
        self.assertFalse(self.core.one("SELECT * FROM jobs"))
        self.assertFalse(self.core.one("SELECT * FROM pc_topics"))
        self.assertEqual(self.send()[0]["next"], self.now)
        self.core.sql("DROP TRIGGER fail_claim")
        with ThreadPoolExecutor(max_workers=4) as pool:
            arrivals = list(pool.map(schedules.tick, [self.core]*8))
        self.assertEqual(sum(map(len, arrivals)), 1)
        self.assertEqual(len(self.core.many("SELECT * FROM jobs")), 1)

    def test_chat_worker_receives_only_the_typed_text_with_no_tools(self):
        self.send(self.chat)
        self.core.sql("INSERT INTO notes(id,value,project) VALUES('n','private note','owner')")
        jid, = self.tick("03-02", "14:00")
        job = self.core.job(jid)
        self.assertTrue(self.core.pc_only(jid))
        self.assertTrue(job["context"]["memoryOff"])
        self.assertEqual(job["files"], [])
        self.assertEqual(job["topic"], jid)
        self.assertEqual(job["context"]["roleMap"]["profile"], "online")
        self.assertIsNone(self.core.work_for(job, lambda:False))
        schedules.validate(self.core, job)
        self.studio.steps.append("Try a short walk.")
        self.assertTrue(self.core.process_one())
        messages, tools = self.studio.requests[0]
        self.assertFalse(tools)
        self.assertNotIn("private note", str(messages))
        self.assertEqual(messages[-1]["content"], self.chat["prompt"])
        self.assertEqual(self.core.job(jid)["state"], "done")

    def test_unexpected_tool_call_cannot_become_an_action(self):
        self.send(dict(self.chat, prompt="Open a program and write a file."))
        jid, = self.tick("03-02", "14:00")
        self.studio.steps.append(("write_file", dict(name="never.txt", content="never")))
        self.assertTrue(self.core.process_one())
        job = self.core.job(jid)
        self.assertEqual(job["state"], "failed")
        self.assertIn("outside an active Agent step", job["error"])
        self.assertIsNone(job["plan"])
        self.assertFalse(list(self.core.desk.files.iterdir()))

    def test_full_queue_records_one_busy_outcome_without_preempting_user_work(self):
        self.send(self.chat)
        with self.core.lock, self.core.db:
            self.core.sql("BEGIN")
            self.core.db.executemany("""INSERT INTO jobs(id,topic,state,project)
                                        VALUES(?,?,'queued','owner')""", [(str(i),str(i)) for i in range(60)])
        self.assertEqual(self.tick("03-02", "14:00"), [])
        self.assertEqual(self.send()[0]["last"]["state"], "busy")
        self.assertEqual(self.core.one("SELECT count(*) n FROM jobs WHERE state='queued'")["n"], 60)
        self.core.cancel_task("0")
        self.assertEqual(schedules.tick(self.core), [])
        self.assertEqual(len(self.tick("03-03", "14:00")), 1)

    def test_invalidated_model_mutation_and_busy_prevent_additional_work(self):
        self.send(self.chat)
        jid, = self.tick("03-02", "14:00")
        job = self.core.job(jid)
        for mutation in (dict(mode="agent"), dict(prompt="changed"), dict(files=["file.csv"]), dict(context={})):
            with self.assertRaises(ValueError):
                schedules.validate(self.core, job | mutation)
        self.core.update(jid, state="running")
        self.assertEqual(self.tick("03-03", "14:00"), [])
        self.assertEqual(self.send()[0]["last"]["state"], "busy")
        self.core.persist("model", "different")
        with self.assertRaises(ValueError):
            schedules.validate(self.core, job)
        self.assertEqual(self.tick("03-04", "14:00"), [])
        self.assertEqual(self.core.job(jid)["state"], "cancelled")
        self.assertEqual(self.send()[0]["state"], "paused")

    def test_workbook_creation_never_inherits_other_access_or_unknown_artifacts(self):
        for fields in (dict(source="../log.csv"), dict(source="x.bat"), dict(open=True), dict(prompt="extra")):
            with self.assertRaises(ValueError):
                self.send(self.copy | fields)
        self.core.upload("log.csv", LOG, "paired-other")
        with mock.patch("projects.read", side_effect=AssertionError("Cross-project read")):
            with self.assertRaises(ValueError):
                self.send(self.copy)
        bad = self.core.upload("bad.csv", b"untrusted header\n", "owner")
        with self.assertRaises(ValueError):
            self.send(dict(self.copy, source=bad))
        self.core.upload("sample.csv", LOG, "owner")
        self.core.sql("UPDATE workbook_grant SET enabled=0")
        with self.assertRaises(ValueError):
            self.send(dict(self.copy, source="sample.csv"))
        self.assertFalse(self.send())

    def test_delay_does_not_end_the_manual_worker(self):
        import sqlite3
        task = self.core.submit({"prompt":"Manual message"},self.pc)
        self.studio.steps.append("Manual response")
        with mock.patch.object(schedules,"tick",side_effect=sqlite3.OperationalError("locked")):
            self.assertTrue(self.core.process_one())
        self.assertEqual(self.core.job(task["id"])["state"],"done")
        view = lambda: self.core.dispatch("recurrences",dict(op="list"),"desktop",self.pc)
        self.assertTrue(view()["delayed"])
        self.assertFalse(self.core.process_one())
        self.assertNotIn("delayed", view())

    def test_worker_wakes_after_closed_app_and_publishes_only_one_late_report(self):
        self.core.upload("log.csv", LOG, "owner")
        self.core.dispatch("recurrences", self.copy, "desktop", self.pc)
        self.now = utc("03-04","15:00")
        self.restart()
        self.assertTrue(self.core.process_one())
        job, = self.core.many("SELECT state,output,id FROM jobs")
        self.assertEqual(job["state"], "done", self.core.job(job["id"])["error"])
        self.assertTrue(self.core.thread_data(job["id"],self.pc)[0]["recurring"])
        self.restart()
        self.assertFalse(self.core.process_one())
        self.assertEqual(len(list(self.core.desk.files.glob("*.xlsx"))), 1)
        self.assertEqual(len(self.core.many("SELECT * FROM recurrence_days")),1)
        self.launch.assert_not_called()
        self.assertFalse(self.studio.requests)

    def test_verified_operations_reopen_receipt_and_publish_one_copy_per_day(self):
        self.core.upload("log.csv", LOG, "owner")
        self.send(self.copy)
        jid, = self.tick("03-02", "14:00")
        self.restart()
        job = self.core.job(jid)
        self.assertFalse(job["context"]["workbook"]["open"])
        _, first = self.run_copy(job)
        self.assertEqual(self.run_copy(job)[1], first)
        self.core.update(jid, state="done")
        self.assertEqual(schedules.tick(self.core), [])
        later, = self.tick("03-03", "14:00")
        _, second = self.run_copy(self.core.job(later))
        self.assertNotEqual(first, second)
        self.assertEqual(len(list(self.core.desk.files.glob("*.xlsx"))), 2)
        self.assertEqual((self.core.desk.files/"log.csv").read_bytes(), LOG)
        self.launch.assert_not_called()
        self.assertFalse(self.studio.requests)

    def test_grant_revocation_and_changed_source_block_queued_and_future_copies(self):
        self.core.upload("log.csv", LOG, "owner")
        self.send(self.copy)
        jid, = self.tick("03-02", "14:00")
        self.restart()
        job = self.core.job(jid)
        path = self.core.desk.files / "log.csv"
        path.write_bytes(LOG.replace(b"129", b"130"))
        with self.assertRaises(ValueError):
            self.run_copy(job)
        path.write_bytes(LOG)
        self.core.sql("UPDATE workbook_grant SET revision=revision+1")
        with self.assertRaises(ValueError):
            self.run_copy(job)
        self.assertEqual(self.tick("03-03", "14:00"), [])
        row, = self.send()
        self.assertEqual(row["state"], "paused")
        with self.assertRaises(ValueError):
            self.change("resume", row)
        self.assertFalse(list(self.core.desk.files.glob("*.xlsx")))

    def test_pause_then_resume_does_not_revive_queued_job(self):
        self.core.upload("log.csv", LOG, "owner")
        row, = self.send(self.copy)
        jid, = self.tick("03-02", "14:00")
        job = self.core.job(jid)
        paused, = self.change("pause", row)
        self.assertEqual(self.core.job(jid)["state"], "cancelled")
        self.change("resume", paused)
        with self.assertRaises(ValueError):
            schedules.validate(self.core, job)
        self.assertFalse(schedules.tick(self.core))

    def test_cancellation_during_staging_prevents_publication(self):
        self.core.upload("log.csv", LOG, "owner")
        row, = self.send(self.copy)
        jid, = self.tick("03-02", "14:00")
        verify = workbook.verify_copy

        def cancel_after_check(*args):
            verify(*args)
            self.change("cancel", row)

        self.core.running = jid
        with mock.patch.object(workbook, "verify_copy", side_effect=cancel_after_check):
            with self.assertRaises(ValueError):
                self.run_copy(self.core.job(jid))
        self.assertIsNone(self.core.running)
        self.assertEqual(self.core.job(jid)["state"], "cancelled")
        self.assertEqual([p.name for p in self.core.desk.files.iterdir()], ["log.csv"])
        self.assertEqual(self.tick("03-03", "14:00"), [])
