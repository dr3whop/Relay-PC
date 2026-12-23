"""Local model selection history. No runtime calls, model changes or preference writes.

Call migrate inside projects.migrate. Synchronize current after settings writes
and bind inside the job insert transaction. Only the server may pass a local
catalog to observe. Reported metadata identifies a configuration, never a test
result or a guarantee about the files currently installed.
"""
import json
import re
import secrets
import time

from desk import check


ROLES = {"chat":"model", "tools":"agent_model", "vision":"vision_model", "reasoning":"reasoning_model"}


def migrate(db):
    """Only schema changes. Read existing role preferences lazily under the Relay lock."""
    db.execute("""CREATE TABLE IF NOT EXISTS role_configurations (
        id TEXT PRIMARY KEY, profile TEXT NOT NULL, model TEXT NOT NULL,
        reported TEXT NOT NULL, created REAL NOT NULL)""")
    db.execute("""CREATE INDEX IF NOT EXISTS configurations_by_model
                  ON role_configurations(profile,model)""")
    db.execute("""CREATE TABLE IF NOT EXISTS role_revisions (
        profile TEXT NOT NULL, revision INTEGER NOT NULL, roles TEXT NOT NULL,
        PRIMARY KEY(profile,revision))""")


def _profile(core):
    return "offline" if core.offline else "online"


def _reported(rows, model):
    """Retain only allowlisted fields from an unambiguous model key or loaded alias."""
    matches = []
    for row in rows:
        if not isinstance(row, dict) or row.get("type") != "llm":
            continue
        key = row.get("key")
        if not isinstance(key, str) or not key or not key.isprintable() or len(key) > 256:
            continue
        instances = row.get("loaded_instances")
        loaded = [item for item in instances if isinstance(item, dict) and isinstance(item.get("id"), str)
                  and item["id"]] if isinstance(instances, list) else []
        exact = [item for item in loaded if item["id"] == model]
        if key != model and not exact:
            continue
        if len(exact) > 1:
            return {}
        info = {}
        if re.fullmatch(r"[\w][\w./-]{0,190}", key) and ".." not in key:
            info["key"] = key
        caps = row.get("capabilities")
        if isinstance(caps, dict):
            for name in ("vision", "trained_for_tool_use", "reasoning"):
                if type(caps.get(name)) is bool:
                    info[name] = caps[name]
        # Multiple loaded instances can have different settings. Never guess which one.
        instance = exact[0] if exact else loaded[0] if len(loaded) == 1 else {}
        config = instance.get("config")
        if isinstance(config, dict):
            for name in ("context_length", "parallel"):
                value = config.get(name)
                if type(value) is int and 0 < value < 2**31:
                    info[name] = value
        engine = instance.get("engine")
        quant = row.get("quantization")
        labels = dict(format=row.get("format"), quantization=quant.get("name") if isinstance(quant, dict) else quant,
                      engine=engine.get("name") if isinstance(engine, dict) else engine,
                      version=engine.get("version") if isinstance(engine, dict) else None)
        for name, value in labels.items():
            if isinstance(value, str) and re.fullmatch(r"[\w.+-]{1,64}", value):
                info[name] = value
        matches.append(info)
    return matches[0] if len(matches) == 1 else {}


def _configuration(core, profile, model, rows, now):
    old = core.one("""SELECT id,reported FROM role_configurations
                      WHERE profile=? AND model=? ORDER BY rowid DESC LIMIT 1""", profile, model)
    reported = _reported(rows, model) if rows is not None else None
    if old and (reported is None or json.loads(old["reported"]) == reported):
        return old["id"], json.loads(old["reported"])
    identifier = secrets.token_hex(12)
    core.sql("INSERT INTO role_configurations VALUES(?,?,?,?,?)",
             identifier, profile, model, json.dumps(reported or {}, sort_keys=True), now)
    return identifier, reported or {}


def _latest(core, profile):
    row = core.one("SELECT revision,roles FROM role_revisions WHERE profile=? ORDER BY revision DESC LIMIT 1",
                   profile)
    return (row["revision"], json.loads(row["roles"])) if row else (0, {})


def _capture(core, rows):
    profile, now = _profile(core), time.time()
    revision, prior = _latest(core, profile)
    # Use the same keys as model_choices, including previous.offline.<role>.
    # An absent rollback differs from an explicit return to Automatic ("").
    prefix = "offline." if core.offline else ""
    selected, previous = {}, {}
    for role, pref in ROLES.items():
        key = prefix + pref
        selected[role] = core.one("SELECT v FROM prefs WHERE k=?", key).get("v", "")
        previous[role] = core.one("SELECT v FROM prefs WHERE k=?", "previous." + key).get("v")
    configs = {name:_configuration(core, profile, name, rows, now)
               for name in dict.fromkeys(selected.values()) if name}
    chat = selected["chat"]
    vision_capable = bool(chat and configs[chat][1].get("vision") is True)

    roles = {}
    for role, choice in selected.items():
        old = prior.get(role, {})
        effective = choice
        if not choice and (role in ("tools", "reasoning") or (role == "vision" and vision_capable)):
            effective = chat
        config_id, reported = configs.get(effective, (None, {}))
        previous_id = None
        before = previous[role]
        if before is not None:
            if before == old.get("selected"):
                previous_id = old["configId"]
            elif before == old.get("previous"):
                previous_id = old["previousConfigId"]
            elif before:
                previous_id, _ = _configuration(core, profile, before, None, now)
        item = dict(selected=choice, auto=not choice and role != "chat", effective=effective or None,
                    resolved=bool(effective), configId=config_id, reported=reported,
                    previous=before, previousConfigId=previous_id)
        if all(old.get(k) == v for k, v in item.items()):
            roles[role] = old
        else:
            roles[role] = dict(item, revision=old.get("revision", 0) + 1, changedAt=now)
    if roles != prior:
        revision += 1
        core.sql("INSERT INTO role_revisions VALUES(?,?,?)", profile, revision, json.dumps(roles, sort_keys=True))
    return dict(profile=profile, revision=revision, roles=roles)


def _sync(core, rows):
    with core.lock:
        # Preserve an outer submit/configure transaction, or commit atomically
        # when Settings reads the map for the first time after an upgrade.
        core.sql("SAVEPOINT capture_roles")
        try:
            return _capture(core, rows)
        except BaseException:
            core.sql("ROLLBACK TO capture_roles")
            raise
        finally:
            core.sql("RELEASE capture_roles")


def current(core):
    """Expose this profile's active roles and one previous selection per role."""
    return _sync(core, None)


def observe(core, rows):
    """Supply a complete, trusted local catalog. Never accept request JSON here."""
    check(isinstance(rows, list), "Expected a local model catalog.")
    return _sync(core, rows)


def bind(core):
    """Snapshot policy for the queued job without rollback history or runtime details."""
    result = current(core)
    for item in result["roles"].values():
        for field in ("previous", "previousConfigId", "reported", "changedAt"):
            item.pop(field)
    return result


def at(core, revision):
    """Recover the immutable profile revision, without consulting live settings."""
    with core.lock:
        profile = _profile(core)
        check(type(revision) is int and 0 < revision < 2**63, "Choose a model revision.")
        row = core.one("SELECT roles FROM role_revisions WHERE profile=? AND revision=?", profile, revision)
        check(row, "This model revision is unavailable.")
        return dict(profile=profile, revision=revision, roles=json.loads(row["roles"]))
