import json
import unittest

from assistant_center import build_today


class AssistantCenterTests(unittest.TestCase):
    def test_prioritizes_review_then_running_then_queue_and_bounded_recent(self):
        home = {"pc": True, "items": [
            {"id": "a", "state": "queued", "mode": "chat", "modified": 9},
            {"id": "b", "state": "review", "prompt": "Verify result", "modified": 1},
            {"id": "c", "state": "running", "modified": 3},
            {"id": "d", "state": "done", "modified": 5},
            {"id": "e", "state": "failed", "modified": 6},
        ]}
        center = build_today(home, limit=2)
        self.assertEqual([x["id"] for x in center["active"]], ["b", "c"])
        self.assertEqual([x["id"] for x in center["recent"]], ["e", "d"])
        self.assertEqual(center["counts"]["active"], 3)
        self.assertNotIn("Verify result", json.dumps(center))

    def test_paired_scope_omits_prompt_and_untrusted_fields_even_if_passed(self):
        home = {"pc": False, "token": "secret-one", "items": [
            {"id": "a", "state": "running", "prompt": "secret-two", "mode": "chat",
             "files": ["secret-three"], "answer": "secret-four"}],
            "reflexNotices": [{"label": "File arrived", "message": "secret-five", "action": "move"}],
            "printWatchdog": {"alerts": [{"message": "secret-six", "code": 111}]}}
        schedules = {"schedules": [{"id": "secret-seven", "state": "active", "next": 12,
                                    "prompt": "secret-eight"}]}
        center = build_today(home, schedules=schedules)
        self.assertNotIn("secret-", json.dumps(center))
        self.assertEqual(center["active"][0]["title"], "Chat task")
        self.assertFalse(center["availability"]["schedules"])

    def test_schedule_availability_and_sorting_with_inactive_and_invalid_rows(self):
        schedules = {"schedules": [
            {"id": "b", "state": "active", "kind": "check", "next": 10, "prompt": "not included"},
            {"id": "a", "state": "active", "kind": "chat", "next": 5},
            {"id": "c", "state": "paused", "next": 1},
            {"id": "d", "state": "active", "next": float("nan")},
        ]}
        center = build_today({"pc": True}, schedules=schedules)
        self.assertEqual([r["id"] for r in center["upcoming"]], ["a", "b"])
        self.assertNotIn("not included", json.dumps(center))
        self.assertTrue(center["availability"]["schedules"])
        self.assertFalse(build_today({"pc": True})["availability"]["schedules"])
        self.assertTrue(build_today({"pc": True}, schedules={"schedules": []})["availability"]["schedules"])

    def test_missing_printer_not_no_alerts(self):
        self.assertFalse(build_today({"pc": True})["availability"]["printer"])
        snapshot = build_today({"pc": True, "printWatchdog": {"alerts": []}})
        self.assertTrue(snapshot["availability"]["printer"])
        self.assertEqual(snapshot["printer_alerts"], [])

    def test_malformed_rows_and_nonfinite_dates_do_not_break_projection(self):
        center = build_today({"pc": True, "items": [None,
            {"id": "a", "state": [], "modified": 1},
            {"id": "b", "state": "queued", "mode": [], "due": 10**1000, "modified": True}]})
        self.assertEqual(center["active"], [{"id": "b", "state": "queued", "title": "Relay task",
                                              "due": None, "modified": None}])
        json.dumps(center, allow_nan=False)

    def test_limits_and_wrong_input(self):
        for limit in (0, 33, True, 2.5):
            with self.assertRaises(ValueError):
                build_today({"pc": True}, limit=limit)
        with self.assertRaises(TypeError):
            build_today(None)

    def test_printer_age_and_untrusted_labels(self):
        scoped={"pc":True,"printWatchdog":{"state":"RUNNING","checked_at":100,"alerts":[]},
                "reflexNotices":[{"label":"private device","message":"private path"}]}
        result=build_today(scoped,now=111)
        self.assertEqual(result["printer_status"],"running")
        self.assertEqual(build_today(scoped,now=131)["printer_status"],"stale")
        self.assertNotIn("private",json.dumps(result))


class TodayRouteTests(unittest.TestCase):
    def test_session_revalidation_and_project_separation(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        from starlette.testclient import TestClient
        import relay

        with TemporaryDirectory() as folder:
            core=relay.Relay(folder)
            try:
                core.persist("model", "fixture")
                with TestClient(relay.make_app(core), base_url=relay.LOCAL, client=("127.0.0.1", 5000)) as api:
                    pc={"Origin":relay.LOCAL,"X-Relay":"1"}
                    token=api.post("/api/login",headers=pc,json={"code":core.pin}).json()["token"]
                    pc["Authorization"]="Bearer "+token
                    phone={"Origin":"https://today.fixture.ts.net","X-Relay":"1","Tailscale-User-Login":"today@example.test"}
                    code=api.post("/api/pair",headers=pc,json={"origin":phone["Origin"]}).json()["code"]
                    phone["Authorization"]="Bearer "+api.post("/api/login",headers=phone,json={"code":code}).json()["token"]
                    owner=api.post("/api/submit",headers=pc,json={"mode":"chat","prompt":"Private owner marker"}).json()
                    mobile=api.post("/api/submit",headers=phone,json={"mode":"chat","prompt":"Private mobile marker"}).json()
                    with patch.object(core,"home",side_effect=AssertionError("Today must not load home providers")):
                        a=api.post("/api/assistant-center",headers=pc,json={}).json()
                        b=api.post("/api/assistant-center",headers=phone,json={}).json()
                    self.assertEqual([row["id"] for row in a["active"]],[owner["id"]])
                    self.assertEqual([row["id"] for row in b["active"]],[mobile["id"]])
                    self.assertFalse(b["availability"]["schedules"])
                    self.assertNotIn("Private",json.dumps([a,b]))
                    named=api.post("/api/spaces",headers=pc,json={"op":"create","version":0,"name":"Workshop"}).json()
                    self.assertEqual(api.post("/api/assistant-center",headers=pc,json={}).status_code,400)
                    named_headers=pc|{"X-Relay-Project":named["project"],"X-Relay-Version":str(named["version"])}
                    result=api.post("/api/assistant-center",headers=named_headers,json={}).json()
                    self.assertEqual(result["active"],[])
                    self.assertFalse(result["availability"]["schedules"])
                    core.sql("DELETE FROM sessions WHERE scope!='desktop'")
                    self.assertEqual(api.post("/api/assistant-center",headers=phone,json={}).status_code,401)
            finally:
                core.close()
