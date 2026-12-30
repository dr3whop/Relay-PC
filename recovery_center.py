"""Reviewed, local-only recovery operations and verified stopped snapshots."""
import json
import os
import re
from pathlib import Path
from secrets import token_hex
import shutil
import sqlite3
import stat
import time
from contextlib import closing
from threading import Lock
from tempfile import TemporaryDirectory

import source_update as source


BLOCKING = ("queued", "running", "applying", "review")
ACTIONS = {
    "backup": ("Back up on restart", "Close the listener and copy the whole profile and matching app. Active work or reviews defer backup."),
    "verify": ("Verify the latest backup", "Check all saved hashes and reopen a disposable copy of the database."),
    "restore": ("Review a stopped restore", "Verify the snapshot and identify newer changes that a stopped restore must preserve."),
    "ora": ("Retry Ora readiness", "Check the local Ora model under a GPU reservation."),
    "media": ("Restart owned media worker", "Restart only the idle automatic ComfyUI process started by Relay."),
}
GIB = 1024 ** 3
DAY = 86400


def app_snapshot(root):
    from scripts.build_windows_installer import runtime_path

    marker = source.plain(root / "relay-installer-payload.json")
    if (root / ".git").exists():
        from tools.release_rehearsal import snapshot
        return snapshot(root, worktree=True, select=runtime_path)
    source.require(marker.is_file(), "Update to a build with a recovery inventory or use a verified Git checkout.")

    manifest = source.read(marker)
    revision, expected = manifest["revision"], manifest["files"]
    source.require(re.fullmatch(r"[a-f0-9]{40}", revision) and {"relay.py", "web/index.html"} <= expected.keys())
    total, files = 0, {}
    for name, digest in expected.items():
        source.require(runtime_path(name))
        file = source.path_in(root, name)
        size = file.stat()
        total += size.st_size
        source.require(stat.S_ISREG(size.st_mode) and size.st_nlink == 1 and total <= 64 * 1024 ** 2)
        raw = file.read_bytes()
        source.require(source.digest(raw) == digest, "An installed app file differs from its verified inventory.")
        files[name] = raw
    files[marker.name] = marker.read_bytes()
    return revision, files


def bytes_used(root):
    total = 0
    for item in source.plain(root).iterdir():
        mode = source.plain(item).lstat()
        if stat.S_ISDIR(mode.st_mode):
            total += bytes_used(item)
        else:
            source.require(stat.S_ISREG(mode.st_mode) and mode.st_nlink == 1)
            total += mode.st_size
    return total


def schema(profile):
    db = source.plain(profile / "relay.sqlite3")
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
        rows = conn.execute("SELECT name, sql FROM sqlite_schema ORDER BY name").fetchall()
    return source.digest(json.dumps(rows).encode())


def verify(slot):
    meta = source.read(source.plain(slot / "manifest.json"))
    profile = slot / "profile"
    source.require(source.inventory(profile) == meta["profile"])
    source.require(source.inventory(slot / "app") == meta["app"])
    with TemporaryDirectory(dir=slot) as tmp:
        copied = Path(tmp) / "profile"
        shutil.copytree(profile, copied)
        source.check_idle(copied)
        source.require(schema(copied) == meta["schema"])
    return meta


class Center:
    def __init__(self, core, root):
        self.core = core
        self.root = root
        self.profile = core.desk.root.resolve()
        self.storage = self.profile.parent / "RelayBackups" / "RecoveryCenter"
        self.lock = Lock()
        self.cached = None
        self.intent = None
        self.handoff = None

    def folder(self):
        source.plain(self.storage.parent)
        folder = source.plain(self.storage)
        source.require(not folder.resolve().is_relative_to(self.root.resolve()))
        return folder

    def settings(self):
        path = source.plain(self.folder() / "policy.json")
        return source.read(path) if path.is_file() else {"days": 0, "quota_gib": 8}

    def latest(self):
        index = source.plain(self.folder() / "latest.json")
        if not index.is_file():
            return None, {}
        data = source.read(index)
        slot = source.path_in(self.folder(), data["slot"])
        source.require(slot.parent == self.folder() and slot.name.startswith("snapshot-"))
        return slot, data

    def idle(self):
        core = self.core
        gpu = core.gpu.status()
        return (not gpu["busy"] and not gpu["waiting"] and core.studio.active is None
                and not core.many("SELECT 1 FROM jobs WHERE state IN (?,?,?,?) LIMIT 1", *BLOCKING))

    def health(self):
        with self.lock:
            checked = int(time.time())
            if self.cached and checked - self.cached["checked"] < 30:
                return self.cached
            import comfy_runtime
            import qwen_runtime
            core = self.core
            ora = "unavailable"
            if not core.offline:
                try:
                    rows = core.studio.loaded_instances()
                    ora = "ready" if set(rows) == {qwen_runtime.ORA} and rows[qwen_runtime.ORA]["model"] == qwen_runtime.ORA else "stopped"
                except (OSError, ValueError, TypeError, KeyError, RuntimeError):
                    ora = "unknown"
            gpu = core.gpu.status()
            _, latest = self.latest()
            import connections
            counts = {}
            for provider in connections.device_cards(core):
                state = provider["status"] if provider["status"] in ("connected", "offline", "error", "needs_setup") else "unknown"
                counts[state] = counts.get(state, 0) + 1
            attempt = source.plain(self.folder() / "attempt.json")
            self.cached = {
                "checked": checked, "listener": "ready", "ora": ora,
                "media": "unavailable" if core.offline else comfy_runtime.worker_status()["state"],
                "gpu": "busy" if gpu["busy"] else "idle", "disk_free_gib": shutil.disk_usage(self.profile).free // GIB,
                "database": "readable" if core.many("SELECT 1 AS ok") else "unknown",
                "phone": "paired" if core.many("SELECT 1 FROM sessions WHERE scope!='desktop' AND expires>? LIMIT 1", checked) else "unknown",
                "providers": counts, "last_attempt": ("failed" if attempt.is_file() and source.read(attempt).get("state") == "failed"
                                                        else "verified" if latest else "unknown"),
                "backup": {key: latest[key] for key in
                    ("created", "seconds", "bytes", "revision", "status") if key in latest},
                "policy": self.settings(),
            }
            return self.cached

    def dispatch(self, scope, session, data, restart_available):
        op = data.get("op", "status")
        if scope != "desktop":
            source.require(op == "status", "Manage recovery on the PC.")
            return {"listener": "ready", "paired": True}
        source.require(self.core.desktop_session(session["id"]), "Manage recovery on the PC.")
        if op == "status":
            return self.health()
        if op in ("refresh", "diagnostics"):
            if op == "refresh":
                with self.lock:
                    self.cached = None
            return self.health()
        if op == "policy":
            days, quota = data.get("days"), data.get("quota_gib")
            source.require(type(days) is int and 0 <= days <= 30 and type(quota) is int and 1 <= quota <= 64,
                           "Choose 0–30 days and a quota of 1–64 GiB.")
            with self.lock:
                self.folder().mkdir(parents=True, exist_ok=True)
                source.record(self.folder() / "policy.json", {"days": days, "quota_gib": quota})
                self.cached = None
            return self.health()
        if op == "review":
            action = data.get("action")
            source.require(isinstance(action, str) and action in ACTIONS, "Choose a recovery action.")
            slot, _ = self.latest()
            token = token_hex(16)
            with self.lock:
                self.intent = (token, session["id"], time.monotonic() + 120, action, slot)
            label, detail = ACTIONS[action]
            return {"token": token, "label": label, "detail": detail}
        source.require(op == "apply", "Choose a recovery action.")
        with self.lock:
            intent = self.intent
            source.require(intent and intent[0] == data.get("token") and intent[1] == session["id"]
                           and time.monotonic() <= intent[2], "Review this recovery action again.")
            self.intent = None
        _, _, _, action, slot = intent
        if action in ("verify", "restore"):
            source.require(slot is not None, "Back up Relay first.")
            meta = verify(slot)
            message = "All source and profile files verified. SQLite reopened cleanly."
            if action == "restore":
                newer = self.core.one("SELECT count(*) AS total FROM jobs WHERE modified > ?", meta["created"])
                message = (f"Backup verified. {newer['total']} job(s) changed after the snapshot. "
                           "Stop Relay and preserve the current profile separately before following the recovery guide.")
            return {"verified": True, "revision": meta["revision"], "message": message}
        core = self.core
        if action in ("ora", "media"):
            source.require(not core.offline, "Local service repair is unavailable in Offline mode.")
            import comfy_runtime
            import qwen_runtime
            with core.lock:
                source.require(self.idle() and not core.stopping.is_set(), "Finish active work and reviews first.")
            kind = "chat" if action == "ora" else "media-repair"
            with core.gpu.reserve("recovery-" + action, kind, cancelled=core.stopping.is_set, timeout=2):
                source.require(core.desktop_session(session["id"]), "Unlock Relay and review the repair again.")
                if action == "ora":
                    qwen_runtime.ensure_resident(core.studio, core.stopping.is_set, lambda *_: None)
                else:
                    def guard():
                        source.require(not core.stopping.is_set() and core.desktop_session(session["id"]),
                                       "Unlock Relay and review the repair again.")
                    comfy_runtime.restart_owned_idle(guard)
            with self.lock:
                self.cached = None
            return {"message": "Ora readiness verified." if action == "ora" else "Owned media worker restarted and verified."}
        with core.lock:
            source.require(restart_available and not core.stopping.is_set(), "Restart is unavailable.")
            source.require(self.idle(), "Finish active work and reviews first.")
            self.handoff = True
            core.stopping.set()
        return {"restart": True}

    def due(self):
        if self.handoff:
            return True
        try:
            days = self.settings()["days"]
            _, latest = self.latest()
            return bool(days and time.time() - latest.get("created", 0) >= days * DAY and self.idle())
        except (ValueError, OSError, sqlite3.Error):
            return False

    def finish(self):
        """Called only by the supervisor after listener and profile close."""
        started = time.monotonic()
        folder = self.folder()
        folder.mkdir(parents=True, exist_ok=True)
        revision, files = app_snapshot(self.root)
        size = bytes_used(self.profile) + sum(map(len, files.values()))
        source.require(bytes_used(folder) + size <= self.settings()["quota_gib"] * GIB,
                       "Recovery quota is full. Older backups are retained.")
        source.require(shutil.disk_usage(folder).free >= 2 * size, "Free disk space before backing up.")
        tag = token_hex(8)
        slot = folder / ("pending-" + tag)
        slot.mkdir()
        monitored = source.preserve(self.profile, slot / "profile")
        source.tree(slot / "app", files)
        source.verify(slot / "app", files)
        manifest = {"revision": revision, "created": int(time.time()), "bytes": size,
                    "schema": schema(slot / "profile"), "profile": monitored,
                    "app": source.inventory(slot / "app")}
        source.record(slot / "manifest.json", manifest)
        source.record(slot / "inventory.json", monitored)
        verify(slot)
        target = folder / ("snapshot-" + tag)
        os.replace(slot, target)
        source.record(folder / "latest.json", {
            **{key: manifest[key] for key in ("revision", "created", "bytes")},
            "slot": target.name, "seconds": round(time.monotonic() - started, 3), "status": "verified",
        })
        source.record(folder / "attempt.json", {"state": "verified", "at": int(time.time())})
        return target

    def finish_safely(self):
        try:
            self.finish()
        except Exception:
            try:
                source.record(self.folder() / "attempt.json", {"state": "failed", "at": int(time.time())})
            except (OSError, ValueError):
                pass
            print("Recovery backup could not be verified. Relay will restart with its existing profile.")
