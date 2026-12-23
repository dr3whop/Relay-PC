"""PC-only schedules for independent text answers and verified print-log copies.

Call tick before selecting a queued job. Validate an occurrence at worker entry,
after a GPU wait, in the workbook publication guard and before saving an answer.
An occurrence is never steered or retried as another job. Stop ends one run.
Pause and Cancel also stop the current run, leaving its job and any output intact.
"""
import ctypes as c
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets
import time

from desk import check, safe_name
import project_spaces
import projects
import role_registry
import workbook


GRACE = 60
MAX_SCHEDULES = 12
_STALE = "This schedule changed or is unavailable. Refresh the schedule list."
_ZONE = "Check the Windows time zone and create a schedule in the current zone."
_SOURCE = "The original Personal print log or workbook access changed. Create a new schedule."
_MODEL = "The Chat model changed. Restore it or create a new schedule."
_SPACE = "The PC sign-in or selected project changed. Check Personal before resuming."
_ACTIVE = "('queued','running','applying','review')"
_COPY = "Calculate the differences and save a verified workbook copy."


class _SystemTime(c.Structure):
    _fields_ = [(name, c.c_ushort) for name in
                ("year", "month", "weekday", "day", "hour", "minute", "second", "ms")]


class _ZoneInfo(c.Structure):
    _fields_ = [("bias", c.c_int32), ("standardName", c.c_wchar * 32),
                ("standardDate", _SystemTime), ("standardBias", c.c_int32),
                ("daylightName", c.c_wchar * 32), ("daylightDate", _SystemTime),
                ("daylightBias", c.c_int32)]


class _DynamicZone(_ZoneInfo):
    _fields_ = [("key", c.c_wchar * 128), ("disabled", c.c_ubyte)]


class _WindowsZone:
    """Ask Windows for the year's rules, including non-hour transitions.

    Round-trip both candidate offsets. A gap maps to no instant, a fold to the
    earlier UTC instant only. Never use the host's *current* offset for a date.
    """
    def __init__(self):
        check(hasattr(c, "WinDLL"), _ZONE)
        self.api = c.WinDLL("kernel32")
        self.info = _DynamicZone()
        result = self.api.GetDynamicTimeZoneInformation(c.byref(self.info))
        check(result in (0, 1, 2) and self.info.key, _ZONE)
        self.name = self.info.key + (" (Windows, DST off)" if self.info.disabled else " (Windows)")

    def local(self, stamp):
        dt = datetime.fromtimestamp(stamp, UTC)
        utc = _SystemTime(dt.year, dt.month, 0, dt.day, dt.hour, dt.minute, dt.second, 0)
        out = _SystemTime()
        check(self.api.SystemTimeToTzSpecificLocalTimeEx(
            c.byref(self.info), c.byref(utc), c.byref(out)), _ZONE)
        return datetime(out.year, out.month, out.day, out.hour, out.minute, out.second)

    def resolve(self, wall):
        rules = _ZoneInfo()
        check(self.api.GetTimeZoneInformationForYear(
            c.c_ushort(wall.year), c.byref(self.info), c.byref(rules)), _ZONE)
        biases = {rules.bias + rules.standardBias}
        if rules.daylightDate.month and not self.info.disabled:
            biases.add(rules.bias + rules.daylightBias)
        naive = int(wall.replace(tzinfo=UTC).timestamp())
        for bias in sorted(biases):
            stamp = naive + bias * 60
            if self.local(stamp) == wall:
                return stamp
        return None


def _slot(zone, row, now, direction):
    """First future or latest due valid wall date. Never walk a missed backlog."""
    hour, minute = map(int, row["at"].split(":"))
    day = zone.local(now).replace(hour=hour, minute=minute, second=0)
    for _ in range(15):  # Even a weekly slot can fall in a missing hour.
        if (row["cadence"] == "daily" or
                row["cadence"] == "weekdays" and day.weekday() < 5 or
                row["cadence"] == "weekly" and day.weekday() == row["weekday"]):
            stamp = zone.resolve(day)
            if stamp is not None and (stamp > now) == (direction == 1):
                offset = (int(day.replace(tzinfo=UTC).timestamp()) - stamp) // 60
                h, m = divmod(abs(offset), 60)
                label = f"{day:%Y-%m-%d %H:%M} UTC{'+' if offset >= 0 else '-'}{h:02}:{m:02}"
                return stamp, label
        day += timedelta(days=direction)
    raise ValueError(_ZONE)


def migrate(db):
    """Run in projects.migrate. Deleting a chat cannot erase its claimed day."""
    db.execute("""CREATE TABLE IF NOT EXISTS recurrences (
        id TEXT PRIMARY KEY, actor TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
        offline INTEGER NOT NULL, version INTEGER NOT NULL,
        request_id TEXT NOT NULL, request_hash TEXT NOT NULL,
        kind TEXT NOT NULL, prompt TEXT NOT NULL, model TEXT NOT NULL, spec TEXT NOT NULL,
        timezone TEXT NOT NULL, cadence TEXT NOT NULL, weekday INTEGER, at TEXT NOT NULL,
        missed TEXT NOT NULL, next INTEGER NOT NULL, label TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'active', revision INTEGER NOT NULL DEFAULT 1,
        reason TEXT NOT NULL DEFAULT '', UNIQUE(actor,request_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS recurrence_days (
        schedule TEXT NOT NULL REFERENCES recurrences(id) ON DELETE CASCADE,
        day TEXT NOT NULL, due INTEGER NOT NULL, outcome TEXT NOT NULL,
        job TEXT UNIQUE, binding TEXT, PRIMARY KEY(schedule,day))""")


def _identity(core, session):
    check(isinstance(session, dict) and session.get("_space", "owner") == projects.OWNER,
          "Manage schedules from Personal on your signed-in PC.")
    version = session.get("_version", 0)
    project_spaces.require_current(core, session, projects.OWNER, version)
    return session["id"], version


def _workbook(core, actor, source, expected=None):
    name = safe_name(source, {".csv", ".xlsx"})
    grant = core.one("SELECT enabled,revision FROM workbook_grant WHERE project='owner'")
    check(grant.get("enabled") == 1, "Enable verified workbook copies in Local settings.")
    artifact = core.one("""SELECT id,revision,sha256 FROM artifacts
                           WHERE normalized=? AND project='owner' AND name=?""", name.casefold(), name)
    check(artifact and artifact.get("sha256"), "Upload the print log to Personal first.")
    spec = dict(source=name, actor=actor, project="owner", open=False, revision=grant["revision"],
                sha256=artifact.pop("sha256"), artifact=artifact)
    check(expected is None or spec == expected, _SOURCE)
    raw = projects.read(core, name, projects.OWNER)
    check(sha256(raw).hexdigest() == spec["sha256"], _SOURCE)
    if expected is None:
        workbook.compute_differences(workbook.inspect_log(raw, Path(name).suffix.lower()))
    return spec


def _authorize(core, row, zone):
    check(row["state"] == "active" and row["offline"] == int(core.offline), _STALE)
    try:
        project_spaces.require_current(core, {"id":row["actor"]}, projects.OWNER, row["version"])
    except ValueError:
        raise ValueError(_SPACE) from None
    check(row["timezone"] == zone.name, _ZONE)
    if row["kind"] == "workbook":
        spec = json.loads(row["spec"])
        try:
            _workbook(core, row["actor"], spec["source"], spec)
        except (ValueError, OSError):
            raise ValueError(_SOURCE) from None
    else:
        check(row["kind"] == "chat" and row["model"] and core.pref("model") == row["model"], _MODEL)


def _create(core, actor, version, data, zone, now):
    fields = {"op", "requestId", "at", "cadence", "missed", "kind"}
    cadence, kind = data.get("cadence"), data.get("kind")
    check(kind in ("chat", "workbook"), "Choose Chat or a verified workbook copy.")
    fields.add("prompt" if kind == "chat" else "source")
    check(cadence in ("daily", "weekdays", "weekly"), "Choose daily, weekdays or weekly.")
    if cadence == "weekly":
        fields.add("weekday")
        check(type(data.get("weekday")) is int and 0 <= data["weekday"] <= 6,
              "Choose a weekday from Monday to Sunday.")
    check(set(data) == fields and data["missed"] in ("skip", "latest"),
          "Choose the schedule and how to handle missed runs.")
    check(isinstance(data["at"], str) and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", data["at"]),
          "Choose a local 24-hour time in HH:MM.")
    check(isinstance(data.get("requestId"), str), "Provide a request identifier.")
    if kind == "chat":
        prompt = data["prompt"]
        check(isinstance(prompt, str) and len(prompt) <= 4000 and prompt.strip()
              and not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", prompt),
              "Use a text request of up to 4,000 characters.")
    else:
        prompt = _COPY
        safe_name(data["source"], {".csv", ".xlsx"})
    request, digest = projects.request_key(data)
    prior = core.one("SELECT * FROM recurrences WHERE actor=? AND request_id=?", actor, request)
    if prior:
        check(prior["request_hash"] == digest and prior["offline"] == int(core.offline)
              and prior["version"] == version and prior["state"] != "cancelled", _STALE)
        return
    count = core.one("""SELECT count(*) total, count(*) FILTER (WHERE state!='cancelled') n
                        FROM recurrences WHERE actor=?""", actor)
    check(count["total"] < 64 and count["n"] < MAX_SCHEDULES,
          "Keep up to 12 current schedules and 64 creations per PC sign-in.")
    model, spec = "", {}
    if kind == "chat":
        model = core.pref("model")
        check(model, "Choose a Chat model first.")
    else:
        spec = _workbook(core, actor, data["source"])
    stamp, label = _slot(zone, data, now, 1)
    core.sql("""INSERT INTO recurrences(id,actor,offline,version,request_id,request_hash,
                kind,prompt,model,spec,timezone,cadence,weekday,at,missed,next,label)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
             secrets.token_hex(12), actor, int(core.offline), version, request, digest,
             kind, prompt, model, json.dumps(spec), zone.name, cadence, data.get("weekday"),
             data["at"], data["missed"], stamp, label)


def _stop(core, sid, state, reason=""):
    core.sql("""UPDATE recurrences SET state=?,reason=?,revision=revision+1 WHERE id=?""",
             state, reason, sid)
    if state == "cancelled":
        # Keep only a tombstone for idempotent request rejection.
        core.sql("UPDATE recurrences SET prompt='',model='',spec='{}' WHERE id=?", sid)
    for job in core.many(f"""SELECT j.id FROM recurrence_days d JOIN jobs j ON j.id=d.job
                            WHERE d.schedule=? AND j.state IN {_ACTIVE}""", sid):
        core.cancel_task(job["id"])


def revoke(core, actor):
    """Immediately interrupt scheduled work before deleting a PC session on logout."""
    with core.lock:
        for row in core.many("SELECT id FROM recurrences WHERE actor=? AND state='active'", actor):
            _stop(core, row["id"], "cancelled")


def _view(core, actor, zone):
    schedules = []
    for row in core.many("""SELECT * FROM recurrences WHERE actor=? AND offline=?
                            AND state!='cancelled' ORDER BY next,id""", actor, int(core.offline)):
        item = {k:row[k] for k in ("id", "revision", "kind", "at", "cadence", "weekday", "missed",
                                    "timezone", "state", "reason", "prompt", "model")}
        if row["kind"] == "workbook":
            item.update(prompt="", source=json.loads(row["spec"])["source"])
        else:
            item["source"] = ""
        active = row["state"] == "active"
        last = core.one("""SELECT d.day,d.due,j.id,
                           CASE WHEN d.job IS NULL THEN d.outcome ELSE coalesce(j.state,'deleted') END state
                           FROM recurrence_days d LEFT JOIN jobs j ON j.id=d.job
                           WHERE d.schedule=? ORDER BY d.day DESC LIMIT 1""", row["id"])
        item.update(next=row["next"] if active else None, nextLocal=row["label"] if active else "",
                    last=last or None)
        schedules.append(item)
    return dict(timezone=zone.name if zone else "Unavailable", graceSeconds=GRACE, schedules=schedules)


def dispatch(core, session, data):
    """Authenticated Personal route. Never accept project, actor, payload or zone overrides."""
    with core.lock, core.db:
        if data != {"op":"list"}:
            core.sql("BEGIN IMMEDIATE")
        actor, version = _identity(core, session)
        check(type(data) is dict, _STALE)
        op = data.get("op")
        try:
            zone = _WindowsZone()
        except (OSError, ValueError):
            check(op in ("list", "pause", "cancel"), _ZONE)
            zone = None
        if op == "create":
            _create(core, actor, version, data, zone, time.time())
        elif op in ("pause", "resume", "cancel"):
            check(set(data) == {"op", "id", "revision"} and type(data["revision"]) is int
                  and isinstance(data["id"], str) and re.fullmatch("[a-f0-9]{24}", data["id"]), _STALE)
            row = core.one("SELECT * FROM recurrences WHERE id=? AND actor=? AND offline=?",
                           data["id"], actor, int(core.offline))
            check(row and row["revision"] == data["revision"] and row["state"] != "cancelled", _STALE)
            if op == "resume":
                check(row["state"] == "paused", _STALE)
                _authorize(core, dict(row, state="active", version=version), zone)
                stamp, label = _slot(zone, row, time.time(), 1)
                core.sql("""UPDATE recurrences SET state='active',reason='',revision=revision+1,
                            version=?,next=?,label=? WHERE id=?""", version, stamp, label, row["id"])
            else:
                check(op == "cancel" or row["state"] == "active", _STALE)
                _stop(core, row["id"], "paused" if op == "pause" else "cancelled")
        else:
            check(data == {"op":"list"}, _STALE)
        return _view(core, actor, zone)


def _binding(job):
    values = [job[k] for k in ("id", "actor", "project", "origin", "topic", "mode", "option",
                                "due", "prompt", "files", "model", "context")]
    return sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def _enqueue(core, row, day, due, now):
    """Dedicated typed insert, never nest Relay.submit's transaction or inherit draft grants."""
    jid = secrets.token_hex(12)
    meta = dict(owner=row["actor"], memoryOff=True, links=[], fast=core.pref("response_speed") != "default",
                roleMap=role_registry.bind(core), offline=bool(core.offline),
                recurrence=dict(id=row["id"], day=day, revision=row["revision"]))
    files = []
    if row["kind"] == "workbook":
        meta["workbook"] = json.loads(row["spec"])
        files = [meta["workbook"]["source"]]
    core.sql("INSERT INTO pc_topics(topic) VALUES(?)", jid)
    core.sql("""INSERT INTO jobs(id,topic,prompt,files,mode,option,created,due,state,model,modified,
                context,project,origin,actor) VALUES(?,?,?,?,'chat','',?,?,'queued',?,?,?,'owner','desktop',?)""",
             jid, jid, row["prompt"], json.dumps(files), now, due, row["model"], now,
             json.dumps(meta), row["actor"])
    core.sql("""INSERT INTO recurrence_days(schedule,day,due,outcome,job,binding)
                VALUES(?,?,?,'claimed',?,?)""", row["id"], day, due, jid, _binding(core.job(jid)))
    return jid


def _advance(core, row, now):
    sid = row["id"]
    try:
        zone = _WindowsZone()
        _authorize(core, row, zone)
        due, local = _slot(zone, row, now, -1)
        stamp, label = _slot(zone, row, now, 1)
        check(due >= row["next"], _ZONE)
    except (ValueError, OSError) as error:
        reason = str(error) if str(error) in (_SPACE, _SOURCE, _MODEL) else _ZONE
        _stop(core, sid, "paused", reason)
        return None
    core.sql("UPDATE recurrences SET next=?,label=? WHERE id=?", stamp, label, sid)
    day = local[:10]
    if core.one("SELECT 1 FROM recurrence_days WHERE schedule=? AND day=?", sid, day):
        return None
    # A task that never started before a newer occurrence is now obsolete.
    active = core.many(f"""SELECT j.id,j.state FROM recurrence_days d JOIN jobs j ON d.job=j.id
                           WHERE d.schedule=? AND j.state IN {_ACTIVE}""", sid)
    for job in active:
        if job["state"] == "queued":
            core.cancel_task(job["id"])
    if row["missed"] == "skip" and now >= due + GRACE:
        reason = "missed"
    elif any(j["state"] != "queued" for j in active) or core.one(
            f"SELECT count(*) n FROM jobs WHERE state IN {_ACTIVE} AND project IN ('owner','legacy')")["n"] >= 60:
        reason = "busy"
    else:
        return _enqueue(core, row, day, due, now)
    core.sql("INSERT INTO recurrence_days(schedule,day,due,outcome) VALUES(?,?,?,?)", sid, day, due, reason)
    return None


def tick(core):
    """Worker wake. No clock conversion, write lock or file reads when nothing is due."""
    queued = []
    if core.stopping.is_set():
        return []
    rows = core.many("""SELECT id FROM recurrences WHERE offline=? AND state='active' AND next<=?
                        ORDER BY next,id""", int(core.offline), time.time())
    for item in rows:
        # Let Stop and permission changes through between separate schedules.
        with core.lock, core.db:
            if core.stopping.is_set():
                break
            now = time.time()
            core.sql("BEGIN IMMEDIATE")
            row = core.one("""SELECT * FROM recurrences WHERE id=? AND offline=?
                              AND state='active' AND next<=?""", item["id"], int(core.offline), now)
            if row:
                jid = _advance(core, row, now)
                if jid:
                    queued.append(jid)
    return queued


def validate(core, job, *, starting=False):
    """Guard all execution paths. Check missed policy again for work queued before sleep."""
    marker = job["context"].get("recurrence")
    with core.lock:
        claim = core.one("SELECT * FROM recurrence_days WHERE job=?", job["id"])
        if marker is None and not claim:
            return
        check(claim and isinstance(marker, dict) and marker.get("id") == claim["schedule"]
              and marker.get("day") == claim["day"] and _binding(job) == claim["binding"], _STALE)
        latest = core.job(job["id"])
        check(latest["state"] in ("queued", "running") and _binding(latest) == claim["binding"], _STALE)
        row = core.one("SELECT * FROM recurrences WHERE id=?", claim["schedule"])
        check(row and row["revision"] == marker.get("revision") and row["actor"] == job["actor"], _STALE)
        _authorize(core, row, _WindowsZone())
        if starting or latest["state"] == "queued":
            now = time.time()
            check(claim["due"] <= now < row["next"]
                  and (row["missed"] == "latest" or now < claim["due"] + GRACE),
                  "This occurrence expired. Relay will wait for the next scheduled time.")
