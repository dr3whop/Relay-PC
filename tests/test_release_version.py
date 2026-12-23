"""Synthetic, stopped profiles only. No server, provider, shell or real user data."""
from contextlib import closing
from hashlib import sha256
import os
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock

import profile_preflight as preflight
import projects
import relay


FUTURE = projects.VERSION + 1


def inventory(root):
    return {p.relative_to(root).as_posix(): None if p.is_dir() else
            (p.stat().st_mtime_ns, sha256(p.read_bytes()).digest()) for p in root.rglob("*")}


def create(folder, version, wal=False):
    folder.mkdir()
    path = folder/"relay.sqlite3"
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        if wal:
            db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE notes(id TEXT PRIMARY KEY, value TEXT)")
        db.execute("INSERT INTO notes VALUES('one','preserved')")
        db.execute("CREATE TABLE prefs(k TEXT PRIMARY KEY, v TEXT)")
        db.execute("INSERT INTO prefs VALUES('model','initial')")
        db.execute(f"PRAGMA user_version={version}")
    return path


class ProfileVersionTests(TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.base/"Relay #1 % check"
        self.enterContext(mock.patch.dict(os.environ, RELAY_OFFLINE="1", RELAY_NO_BROWSER="1"))

    def open(self):
        return relay.Relay(self.root, SimpleNamespace(port=1234))

    def wal_snapshot(self, version, shared=False):
        original = create(self.base/"fixture", 0, wal=True)
        with closing(sqlite3.connect(original, isolation_level=None)) as db:
            db.execute("PRAGMA wal_autocheckpoint=0")
            db.execute("BEGIN IMMEDIATE")
            db.execute(f"PRAGMA user_version={version}")
            db.execute("UPDATE prefs SET v='committed'")
            db.commit()
            self.root.mkdir()
            for suffix in (("", "-wal", "-shm") if shared else ("", "-wal")):
                shutil.copyfile(str(original)+suffix, self.root/(original.name+suffix))
        # The base file alone has the old version. Only SQLite reading the
        # committed WAL can discover the requested version and preference.
        self.assertEqual((self.root/original.name).read_bytes()[60:64], b"\0\0\0\0")
        self.assertGreater((self.root/"relay.sqlite3-wal").stat().st_size, 32)

    def refused(self, message):
        before = inventory(self.root)
        with mock.patch.object(relay, "Desk", side_effect=AssertionError("Desk ran before validation")), \
             self.assertRaisesRegex(ValueError, message):
            self.open()
        self.assertEqual(inventory(self.root), before)

    def test_absent_profile_stays_absent_until_real_initialization_then_reopens(self):
        with preflight.read_profile(self.root) as db:
            self.assertIsNone(db)
        self.assertFalse(self.root.exists())
        with closing(self.open()) as app:
            app.persist("model", "synthetic")
        with closing(self.open()) as app:
            self.assertEqual(app.pref("model"), "synthetic")
            self.assertEqual(app.db.execute("PRAGMA user_version").fetchone()[0], projects.VERSION)

    def test_future_schema_is_rejected_before_any_file_directory_or_schema_change(self):
        create(self.root, FUTURE)
        self.refused("newer Relay")

    def test_clean_wal_future_schema_creates_no_sidecar_or_private_mirror(self):
        create(self.root, FUTURE, wal=True)
        self.assertEqual(set(inventory(self.root)), {"relay.sqlite3"})
        with mock.patch.object(preflight.tempfile, "TemporaryDirectory", side_effect=AssertionError("Unneeded copy")):
            self.refused("newer Relay")

    def test_committed_future_version_in_wal_rejected_without_creating_shared_memory(self):
        self.wal_snapshot(FUTURE)
        self.refused("newer Relay")

    def test_existing_shared_memory_is_not_rebuilt_or_changed_on_version_rejection(self):
        self.wal_snapshot(FUTURE, shared=True)
        self.refused("newer Relay")

    def test_query_only_probe_sees_committed_wal_and_legacy_profile_migrates(self):
        self.wal_snapshot(0)
        before = inventory(self.root)
        with preflight.read_profile(self.root) as db:
            self.assertEqual(db.execute("SELECT v FROM prefs WHERE k='model'").fetchone(), ("committed",))
            self.assertEqual(db.execute("PRAGMA query_only").fetchone(), (1,))
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM prefs")
        self.assertEqual(inventory(self.root), before)
        with closing(self.open()) as app:
            self.assertEqual(app.one("SELECT v FROM prefs WHERE k='model'"), {"v":"committed"})
            self.assertEqual(app.one("SELECT value,project FROM notes"), {"value":"preserved","project":"legacy"})
            self.assertEqual(app.db.execute("PRAGMA user_version").fetchone()[0], projects.VERSION)

    def test_hot_rollback_journal_is_resolved_only_inside_the_private_mirror(self):
        source = self.base/"fixture"
        source.mkdir()
        path = source/"relay.sqlite3"
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.executescript(f"""PRAGMA page_size=1024; PRAGMA cache_size=5;
                PRAGMA journal_mode=DELETE; PRAGMA synchronous=FULL; PRAGMA user_version={FUTURE};
                CREATE TABLE marker(value BLOB); INSERT INTO marker VALUES('stable');""")
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE marker SET value='unsafe'")
            db.executemany("INSERT INTO marker VALUES(zeroblob(1000))", [()]*80)
            shutil.copytree(source, self.root)
            db.rollback()
        self.assertIn(b"unsafe", (self.root/path.name).read_bytes())
        self.assertTrue((self.root/"relay.sqlite3-journal").is_file())
        before = inventory(self.root)
        with preflight.read_profile(self.root) as db:
            self.assertEqual(db.execute("SELECT value FROM marker").fetchall(), [("stable",)])
        self.assertEqual(inventory(self.root), before)
        self.refused("newer Relay")

    def test_invalid_versions_malformed_databases_and_orphan_journals_do_not_initialize(self):
        path = create(self.root, -1)
        self.refused("incomplete or unreadable")
        path.write_bytes(b"not sqlite")
        self.refused("incomplete or unreadable")
        path.unlink()
        (self.root/"relay.sqlite3-wal").write_bytes(b"orphan")
        self.refused("incomplete or unreadable")

    def test_changing_journal_is_detected_and_mirror_removed(self):
        self.wal_snapshot(0)
        copy = preflight._mirror

        def racing(source, target, identity):
            copy(source, target, identity)
            if source.name.endswith("-wal"):
                with source.open("ab") as stream:
                    stream.write(b"new frame")

        with mock.patch.object(preflight, "_mirror", side_effect=racing), self.assertRaisesRegex(ValueError, "changed"):
            self.open()
        self.assertEqual(set(inventory(self.root)), {"relay.sqlite3", "relay.sqlite3-wal"})

    def test_live_connection_rechecks_version_before_ddl_and_closes_on_failure(self):
        path = create(self.root, FUTURE)
        before = path.read_bytes()
        with mock.patch.object(preflight, "check_profile", return_value=preflight.files(self.root)), \
             mock.patch.object(preflight, "supported_version", wraps=preflight.supported_version) as verify, \
             self.assertRaisesRegex(ValueError, "newer Relay"):
            self.open()
        with self.assertRaises(sqlite3.ProgrammingError):
            verify.call_args.args[0].execute("SELECT 1")
        self.assertEqual(path.read_bytes(), before)

    def test_failed_project_migration_rolls_back_project_changes_and_allows_retry(self):
        path = create(self.root, 0)
        with mock.patch.object(projects.operations, "migrate", side_effect=RuntimeError("interrupted")) as fault, \
             self.assertRaisesRegex(RuntimeError, "interrupted"):
            self.open()
        with self.assertRaises(sqlite3.ProgrammingError):
            fault.call_args.args[0].execute("SELECT 1")
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT * FROM notes").fetchall(), [("one", "preserved")])
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='artifacts'").fetchone())
        with closing(self.open()) as app:
            self.assertEqual(app.one("SELECT value,project FROM notes"), {"value":"preserved","project":"legacy"})
