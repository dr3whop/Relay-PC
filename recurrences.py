"""PC-only schedules for independent text answers and verified print-log copies.

Call tick before selecting a queued job. Validate an occurrence at worker entry,
after a GPU wait, in the workbook publication guard and before saving an answer.
An occurrence is never steered or retried as another job. Stop ends one run.
Pause and Cancel also stop the current run, leaving its job and any output intact.
"""
import ctypes as c
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from http.client import HTTPException
import json
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from desk import check, safe_name
import learning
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
_OVERNIGHT = "Enable Personal memory and Improve Relay in the Standard profile."
_SPACE = "The PC sign-in or selected project changed. Check Personal before resuming."
_ACTIVE = "('queued','running','applying','review')"
_COPY = "Calculate the differences and save a verified workbook copy."
_ALWAYS = {"type": "always"}
_HISTORY = {
    "baseline": "Saved the first observation for comparison.",
    "unchanged": "The watched target stayed the same.",
    "changed": "The watched target changed.",
    "print_finished": "The identified print finished.",
    "check_failed": "Could not check the watched target. Relay kept the previous observation.",
    "missed": "The scheduled start window passed.",
    "busy": "The queue was full or an earlier run was still active.",
    "no_issues": "No recurring issues were ready for review.",
    "interrupted": "Relay stopped before the overnight scan finished.",
    "queued": "Waiting for the scheduled task to start.",
    "running": "The scheduled task is running.",
    "review": "The scheduled task is awaiting review.",
    "applying": "The scheduled task is saving its result.",
    "done": "The scheduled task completed.",
    "failed": "The scheduled task failed.",
    "cancelled": "The scheduled task stopped.",
    "deleted": "The scheduled task's chat was removed.",
}
_MAX_ENTRIES = 4096
_MAX_RESPONSE = 2 * 1024 * 1024
_HTTP_TIMEOUT = 3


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
    for table, additions in (
        ("recurrences", {"condition": """TEXT NOT NULL DEFAULT '{"type":"always"}'""",
                         "notify_only_on_change": "INTEGER NOT NULL DEFAULT 0", "observation": "TEXT"}),
        ("recurrence_days", {"checked_at": "REAL"}),
    ):
        columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
        for name, definition in additions.items():
            if name not in columns:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")


def _condition(data, offline):
    condition = data.get("condition", _ALWAYS)
    check(type(condition) is dict, "Choose a schedule condition.")
    kind = condition.get("type")
    quiet = data.get("notify_only_on_change", kind != "always")
    check(type(quiet) is bool, "Choose whether to notify only on changes.")
    if kind == "always":
        check(set(condition) == {"type"} and not quiet, "Choose a watched target for change notifications.")
        return condition, quiet
    check(kind in ("file_changed", "url_changed") and set(condition) == {"type", "target"},
          "Choose a schedule condition and target.")
    target = condition["target"]
    check(isinstance(target, str) and 0 < len(target) <= 2048
          and not re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", target), "Enter a valid watch target.")
    if kind == "file_changed":
        path = Path(target)
        check(path.is_absolute() and not target.startswith(("\\\\", "//")) and ".." not in path.parts
              and all(":" not in part for part in path.parts[1:]), "Enter an absolute local file or folder path.")
    else:
        check(not offline, "URL checks are available in the Standard profile.")
        try:
            url = urlsplit(target)
            url.port
            valid = url.scheme in ("http", "https") and url.hostname and url.username is None
        except ValueError:
            valid = False
        check(valid and not any(ch.isspace() for ch in target),
              "Enter an HTTP or HTTPS URL without credentials.")
    return condition, quiet


def _file_observation(target):
    path = Path(target)
    # Don't follow junctions or symbolic links, including in the selected path.
    def metadata(entry):
        info = entry.lstat()
        check(not stat.S_ISLNK(info.st_mode)
              and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
              "The watch path contains a link.")
        return info

    try:
        for parent in reversed(path.parents):
            metadata(parent)
        root = metadata(path)
    except FileNotFoundError:
        return "missing"
    entries = []
    pending = [(path, root)]
    while pending:
        entry, info = pending.pop()
        check(len(entries) + len(pending) < _MAX_ENTRIES, "The watched folder is too large.")
        check(stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode), "Use a regular file or folder.")
        entries.append((str(entry.relative_to(path)), info.st_mode, info.st_size,
                        info.st_mtime_ns, info.st_ino))
        if stat.S_ISDIR(info.st_mode):
            for child in entry.iterdir():
                check(len(entries) + len(pending) < _MAX_ENTRIES, "The watched folder is too large.")
                pending.append((child, metadata(child)))
    return sha256(json.dumps(sorted(entries)).encode()).hexdigest()


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _url_observation(target):
    digest = sha256()
    size = 0
    deadline = time.monotonic() + _HTTP_TIMEOUT
    opener = build_opener(_NoRedirect())
    request = Request(target, headers={"User-Agent": "Relay-PC schedule check"})
    with opener.open(request, timeout=_HTTP_TIMEOUT) as response:
        while chunk := response.read1(64 * 1024):
            size += len(chunk)
            check(size <= _MAX_RESPONSE and time.monotonic() <= deadline, "The URL check exceeded its limit.")
            digest.update(chunk)
    return digest.hexdigest()


def _observe(condition):
    try:
        if condition["type"] == "file_changed":
            return _file_observation(condition["target"])
        return _url_observation(condition["target"])
    except (OSError, HTTPException, ValueError):
        return None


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
    elif row["kind"] != "check":
        check(row["kind"] in ("chat", "overnight") and row["model"] and core.pref("model") == row["model"], _MODEL)
        if row["kind"] == "overnight":
            check(not core.offline and core.improvements and learning.improvement_enabled(core), _OVERNIGHT)


def _create(core, actor, version, data, zone, now, *, watch=None):
    fields = {"op", "requestId", "at", "cadence", "missed", "kind"}
    cadence, kind = data.get("cadence"), data.get("kind")
    check(kind in ("chat", "workbook", "check", "overnight"), "Choose a supported schedule task.")
    if kind in ("chat", "workbook"):
        fields.add("prompt" if kind == "chat" else "source")
    check(cadence in ("daily", "weekdays", "weekly"), "Choose daily, weekdays or weekly.")
    if cadence == "weekly":
        fields.add("weekday")
        check(type(data.get("weekday")) is int and 0 <= data["weekday"] <= 6,
              "Choose a weekday from Monday to Sunday.")
    check(set(data) - {"condition", "notify_only_on_change"} == fields and data["missed"] in ("skip", "latest"),
          "Choose the schedule and how to handle missed runs.")
    condition, quiet = _condition(data, core.offline) if watch is None else (
        {"type":watch["event"],"target":watch["target"] or "Current print"},True)
    check(kind != "check" or condition != _ALWAYS, "Choose a target for the check.")
    if kind == "overnight":
        check(condition == _ALWAYS and not quiet and data["missed"] == "skip",
              "Overnight scans run at the chosen time and skip missed runs.")
    check(isinstance(data["at"], str) and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", data["at"]),
          "Choose a local 24-hour time in HH:MM.")
    check(isinstance(data.get("requestId"), str), "Provide a request identifier.")
    if kind == "chat":
        prompt = data["prompt"]
        check(isinstance(prompt, str) and len(prompt) <= 4000 and prompt.strip()
              and not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", prompt),
              "Use a text request of up to 4,000 characters.")
    elif kind == "workbook":
        prompt = _COPY
        safe_name(data["source"], {".csv", ".xlsx"})
    else:
        prompt = ""
    binding = data if watch is None else dict(data, watch={k:watch[k] for k in
                             ("source","event","target","repeat","days","quietStart","quietEnd")})
    request, digest = projects.request_key(binding)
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
    if kind in ("chat", "overnight"):
        model = core.pref("model")
        check(model, "Choose a Chat model first.")
        if kind == "overnight":
            check(not core.offline and core.improvements and learning.improvement_enabled(core), _OVERNIGHT)
    elif kind == "workbook":
        spec = _workbook(core, actor, data["source"])
    stamp, label = _slot(zone, data, now, 1)
    observation = None
    if watch is not None:
        spec = {"watch":dict(watch)}
        observation = spec["watch"].pop("initial",None)
        stamp,label = int(now)+1,zone.local(int(now)+1).strftime("%Y-%m-%d %H:%M:%S")
    core.sql("""INSERT INTO recurrences(id,actor,offline,version,request_id,request_hash,
                kind,prompt,model,spec,timezone,cadence,weekday,at,missed,next,label,
                condition,notify_only_on_change,observation)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
             secrets.token_hex(12), actor, int(core.offline), version, request, digest,
             kind, prompt, model, json.dumps(spec), zone.name, cadence, data.get("weekday"),
             data["at"], data["missed"], stamp, label, json.dumps(condition), int(quiet), observation)


def create_watch(core, actor, version, policy, zone, now):
    """Create one approved recurring-engine watch per Chat draft."""
    request_id=sha256(("watch:"+policy["source"]).encode()).hexdigest()[:32]
    prior=core.one("SELECT at FROM recurrences WHERE actor=? AND request_id=?",actor,request_id)
    at=prior.get("at") or zone.local(now).strftime("%H:%M")
    data=dict(op="create",requestId=request_id,at=at,cadence="daily",missed="latest",kind="check")
    _create(core,actor,version,data,zone,now,watch=policy)
    row=core.one("SELECT id,state FROM recurrences WHERE actor=? AND request_id=?",actor,request_id)
    return {"id":row["id"],"state":row["state"]}


def _stop(core, sid, state, reason=""):
    if core.improvements:
        core.improvements.cancel_overnight(sid)
    core.sql("""UPDATE recurrences SET state=?,reason=?,revision=revision+1 WHERE id=?""",
             state, reason, sid)
    if state == "cancelled":
        # Keep only a tombstone for idempotent request rejection.
        core.sql("""UPDATE recurrences SET prompt='',model='',spec='{}',condition=?,observation=NULL
                    WHERE id=?""", json.dumps(_ALWAYS), sid)
    for job in core.many(f"""SELECT j.id FROM recurrence_days d JOIN jobs j ON j.id=d.job
                            WHERE d.schedule=? AND j.state IN {_ACTIVE}""", sid):
        core.cancel_task(job["id"])


def revoke(core, actor):
    """Immediately interrupt scheduled work before deleting a PC session on logout."""
    with core.lock:
        for row in core.many("SELECT id FROM recurrences WHERE actor=? AND state='active'", actor):
            _stop(core, row["id"], "cancelled")


def today_rows(core, session):
    """Read bounded Personal schedule times under the existing actor and zone rules."""
    actor, _ = _identity(core, session)
    try:
        _WindowsZone()
    except (OSError, ValueError):
        return None
    return {"schedules":core.many("""SELECT id,kind,state,next FROM recurrences
                                    WHERE actor=? AND offline=? AND state='active'
                                    ORDER BY next,id LIMIT 32""", actor, int(core.offline))}


def today_watch_notices(core, session, now):
    actor,_=_identity(core,session)
    return core.many("""SELECT d.outcome FROM recurrence_days d
                       JOIN recurrences r ON d.schedule=r.id
                       WHERE r.actor=? AND r.offline=? AND json_type(r.spec,'$.watch')='object'
                         AND d.outcome IN ('changed','print_finished') AND d.checked_at>=?
                       ORDER BY d.checked_at DESC LIMIT 8""",actor,int(core.offline),now-86400)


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
        watch = json.loads(row["spec"]).get("watch") if row["kind"]=="check" else None
        if watch:
            item["watch"] = {k:watch[k] for k in ("repeat","expires","quietStart","quietEnd")}
        history = core.many("""SELECT d.day,d.due,j.id,d.outcome,
                               coalesce(j.modified,d.checked_at,d.due) AS timestamp,
                               CASE WHEN d.job IS NULL THEN d.outcome ELSE coalesce(j.state,'deleted') END state
                               FROM recurrence_days d LEFT JOIN jobs j ON j.id=d.job
                               WHERE d.schedule=? ORDER BY d.day DESC LIMIT 12""", row["id"])
        for run in history:
            if row["kind"] == "overnight":
                if run["state"] == "running" and getattr(core.improvements, "overnight_run", None) != (row["id"], run["day"]):
                    run["state"] = "interrupted"
                overnight_summary = {
                    "review": "Verified a patch. Open Memory → Improve Relay to review it.",
                    "busy": "The PC was busy or a patch was already waiting for review.",
                }.get(run["state"])
                if overnight_summary:
                    run["summary"] = overnight_summary
                    continue
            run["summary"] = _HISTORY.get(run["state"], "Scheduled task status updated.")
        item.update(next=row["next"] if active else None, nextLocal=row["label"] if active else "",
                    condition=json.loads(row["condition"]), notify_only_on_change=bool(row["notify_only_on_change"]),
                    last=history[0] if history else None, history=history)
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
                from assistant_watch_plan import CLOSED, EXPIRED
                check(row["reason"] not in (CLOSED,EXPIRED), "Create a new watch after this one finishes.")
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
    core.sql("""INSERT INTO recurrence_days(schedule,day,due,outcome,job,binding,checked_at)
                VALUES(?,?,?,'claimed',?,?,?)""", row["id"], day, due, jid, _binding(core.job(jid)), now)
    return jid


def _overnight(core, row, day, due, now):
    sid = row["id"]

    def finished(outcome):
        with core.db:
            core.sql("""UPDATE recurrence_days SET outcome=?,checked_at=?
                        WHERE schedule=? AND day=? AND outcome='running'""", outcome, time.time(), sid, day)

    missed = now >= due + GRACE
    core.sql("""INSERT INTO recurrence_days(schedule,day,due,outcome,checked_at)
                VALUES(?,?,?,?,?)""", sid, day, due, "missed" if missed else "running", now)
    if missed:
        return
    # Commit the claim while holding the core lock, before starting the model.
    core.db.commit()
    actor = {"id": row["actor"], "_version": row["version"]}
    outcome = core.improvements.overnight(actor, row["model"], (sid, day), finished)
    if outcome != "running":
        finished(outcome)


def _advance_watch(core,row,now,observation,watch):
    from assistant_watch_plan import CLOSED, EXPIRED, INTERVALS, quiet

    sid=row["id"]
    try:
        zone=_WindowsZone()
        _authorize(core,row,zone)
    except (ValueError,OSError):
        _stop(core,sid,"paused",_SPACE)
        return None
    if now>=watch["expires"]:
        _stop(core,sid,"paused",EXPIRED)
        return None
    stamp=int(now)+INTERVALS[watch["event"]]
    core.sql("UPDATE recurrences SET next=?,label=? WHERE id=?",stamp,
             zone.local(stamp).strftime("%Y-%m-%d %H:%M:%S"),sid)
    if watch["event"]=="print_finished":
        if observation=="finished":
            watch["pending"]="print_finished"
    elif observation is not None:
        if row["observation"] is not None and observation!=row["observation"]:
            watch["pending"]="changed"
        _remember(core,sid,observation)
    if "pending" in watch and not quiet(watch,zone,now):
        outcome=watch.pop("pending")
        core.sql("""INSERT OR IGNORE INTO recurrence_days(schedule,day,due,outcome,checked_at)
                    VALUES(?,?,?,?,?)""",sid,f"event-{int(now)}",int(now),outcome,now)
        core.sql("""DELETE FROM recurrence_days WHERE schedule=? AND day NOT IN (
                        SELECT day FROM recurrence_days WHERE schedule=?
                        ORDER BY due DESC,day DESC LIMIT 64)""",sid,sid)
        if not watch["repeat"]:
            _stop(core,sid,"paused",CLOSED)
    core.sql("UPDATE recurrences SET spec=? WHERE id=?",json.dumps({"watch":watch}),sid)
    return None


def _advance(core, row, now, observation):
    watch=json.loads(row["spec"]).get("watch") if row["kind"]=="check" else None
    if watch:
        return _advance_watch(core,row,now,observation,watch)
    sid = row["id"]
    try:
        zone = _WindowsZone()
        _authorize(core, row, zone)
        due, local = _slot(zone, row, now, -1)
        stamp, label = _slot(zone, row, now, 1)
        check(due >= row["next"], _ZONE)
    except (ValueError, OSError) as error:
        reason = str(error) if str(error) in (_SPACE, _SOURCE, _MODEL, _OVERNIGHT) else _ZONE
        _stop(core, sid, "paused", reason)
        return None
    core.sql("UPDATE recurrences SET next=?,label=? WHERE id=?", stamp, label, sid)
    day = local[:10]
    if core.one("SELECT 1 FROM recurrence_days WHERE schedule=? AND day=?", sid, day):
        return None
    if row["kind"] == "overnight":
        _overnight(core, row, day, due, now)
        return None
    # A task that never started before a newer occurrence is now obsolete.
    active = core.many(f"""SELECT j.id,j.state FROM recurrence_days d JOIN jobs j ON d.job=j.id
                           WHERE d.schedule=? AND j.state IN {_ACTIVE}""", sid)
    for job in active:
        if job["state"] == "queued":
            core.cancel_task(job["id"])
    if row["missed"] == "skip" and now >= due + GRACE:
        reason = "missed"
    elif observation is None and json.loads(row["condition"]) != _ALWAYS:
        reason = "check_failed"
    elif observation is not None and row["observation"] is None:
        _remember(core, sid, observation)
        reason = "baseline"
    elif observation is not None and observation == row["observation"]:
        reason = "unchanged"
    elif row["kind"] == "check":
        _remember(core, sid, observation)
        reason = "changed"
    elif any(j["state"] != "queued" for j in active) or core.one(
            f"SELECT count(*) n FROM jobs WHERE state IN {_ACTIVE} AND project IN ('owner','legacy')")["n"] >= 60:
        reason = "busy"
    else:
        if observation is not None:
            _remember(core, sid, observation)
        return _enqueue(core, row, day, due, now)
    core.sql("""INSERT INTO recurrence_days(schedule,day,due,outcome,checked_at)
                VALUES(?,?,?,?,?)""", sid, day, due, reason, now)
    return None


def _remember(core, sid, observation):
    core.sql("UPDATE recurrences SET observation=? WHERE id=?", observation, sid)


def _probe_due(core, row, now):
    condition = json.loads(row["condition"])
    if condition == _ALWAYS:
        return None
    try:
        zone = _WindowsZone()
        _authorize(core, row, zone)
        watch=json.loads(row["spec"]).get("watch") if row["kind"]=="check" else None
        if watch:
            from assistant_watch_plan import observe
            return observe(core,row,watch) if now<watch["expires"] else None
        due, _ = _slot(zone, row, now, -1)
        if due < row["next"] or (row["missed"] == "skip" and now >= due + GRACE):
            return None
    except (ValueError, OSError):
        return None
    return _observe(condition)


def watch_reflexes(core):
    """Check enabled folder and service watches away from scheduled jobs."""
    from event_reflexes import poll

    while not core.stopping.is_set():
        try:
            poll(core)
        except (ValueError, OSError, sqlite3.Error):
            # An unavailable observation cannot enqueue or apply an action.
            pass
        core.stopping.wait(10)


def watch_prints(core):
    """Poll printer status away from the job worker and stop with Relay."""
    from bambu_printer_bridge import BambuPrinterBridge, BambuPrinterError
    from orchestrator import bridge_settings
    from event_reflexes import settings as reflex_settings
    from reflex_engine import connection as scene_connection
    from episodic_memory import record_printer
    from tool_provisioner import enabled

    previous = None
    active_print = None
    while not core.stopping.is_set():
        with core.lock:
            if core.stopping.is_set():
                return
            settings = bridge_settings(core, "bambu_printer_bridge") if "maker" in enabled(core) else {}
            quick_watch = reflex_settings(core)["printer"]
        if settings != previous:
            core.print_watchdog.reset()
            with core.lock:
                core.reflexes.devices.print_state = ""
                core.reflexes.devices.print_job = None
                core.reflexes.devices.cooldown = None
                core.reflexes.print_alerts.clear()
            previous = settings
            active_print = None
        if not all(settings.get(field) for field in ("ip", "serial", "access_code")):
            core.print_watchdog.reset("not configured")
        else:
            try:
                snapshot = BambuPrinterBridge(**settings, timeout=5).get_status()
            except (BambuPrinterError, ValueError, OSError):
                core.print_watchdog.reset("unavailable")
                active_print = None
            else:
                with core.lock:
                    if core.stopping.is_set():
                        return
                    if "maker" in enabled(core) and bridge_settings(core, "bambu_printer_bridge") == settings:
                        core.print_watchdog.observe(snapshot)
                        config = reflex_settings(core)
                        core.reflexes.observe_print(config, snapshot, core.print_watchdog.view()["alerts"],
                                                    options=scene_connection(core) if config["finish_scene"] else None,
                                                    printer=settings)
                        state = snapshot.get("print_state")
                        if state in {"FINISH", "FAILED"} and active_print:
                            try:
                                record_printer(core, active_print, snapshot)
                            except (ValueError, OSError, sqlite3.Error):
                                pass
                        if state == "RUNNING":
                            active_print = snapshot
                        elif state != "PAUSE":
                            active_print = None
        core.stopping.wait(5 if quick_watch else 30)


def tick(core):
    """Worker wake. No clock conversion, write lock or file reads when nothing is due."""
    queued = []
    if core.stopping.is_set():
        return []
    rows = core.many("""SELECT * FROM recurrences WHERE offline=? AND state='active' AND next<=?
                        ORDER BY kind='overnight',next,id""", int(core.offline), time.time())
    for item in rows:
        if core.stopping.is_set():
            break
        now = time.time()
        # Probe outside the write transaction. Pause, revoke and competing ticks can proceed.
        observation = _probe_due(core, item, now)
        with core.lock, core.db:
            if core.stopping.is_set():
                break
            now = time.time()
            core.sql("BEGIN IMMEDIATE")
            row = core.one("""SELECT * FROM recurrences WHERE id=? AND offline=?
                              AND state='active' AND next=? AND revision=? AND next<=?""",
                           item["id"], int(core.offline), item["next"], item["revision"], now)
            if row:
                jid = _advance(core, row, now, observation)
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
