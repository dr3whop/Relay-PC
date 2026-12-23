"""The launcher can select a fixed preset without interpreting preference text."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import bootstrap


class SavedPresetTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, LOCALAPPDATA=root))
        self.path = Path(root) / "RelayPC" / "relay.sqlite3"

    def test_missing_profile_or_unreadable_data_does_not_create_a_database(self):
        self.assertFalse(bootstrap.prefers_compact())
        self.assertFalse(self.path.parent.exists())
        self.path.parent.mkdir()
        self.path.write_bytes(b"unreadable")
        self.assertFalse(bootstrap.prefers_compact())
        self.assertEqual(self.path.read_bytes(), b"unreadable")

    def test_launcher_reads_wal_preference_without_modifying_the_profile(self):
        self.path.parent.mkdir()
        def snapshot():
            return {p.name:p.read_bytes() for p in self.path.parent.iterdir()}
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE prefs (k TEXT PRIMARY KEY, v TEXT)")
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            db.execute("INSERT INTO prefs VALUES('model', 'qwen3.5-9b')")
            before=snapshot()
            self.assertTrue(bootstrap.prefers_compact())
            self.assertEqual(snapshot(),before)
        before=snapshot()
        self.assertTrue(bootstrap.prefers_compact())
        self.assertEqual(snapshot(),before)

    def test_only_exact_chat_preference_selects_compact(self):
        self.path.parent.mkdir()
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("CREATE TABLE prefs (k TEXT PRIMARY KEY, v TEXT)")
            db.execute("INSERT INTO prefs VALUES('offline.model', 'qwen3.5-9b')")
            self.assertFalse(bootstrap.prefers_compact())
            for value in ("other", "qwen3.5-9b", "qwen3.5-9b & echo unexpected"):
                db.execute("INSERT OR REPLACE INTO prefs VALUES('model', ?)", (value,))
                self.assertEqual(bootstrap.prefers_compact(), value == "qwen3.5-9b")
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 0)
