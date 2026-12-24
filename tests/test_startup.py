"""The launcher can select a fixed preset without interpreting preference text."""
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import bootstrap


class SavedPresetTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, LOCALAPPDATA=root))
        self.path = Path(root) / "RelayPC" / "relay.sqlite3"

    def test_missing_profile_or_unreadable_data_does_not_create_a_database(self):
        self.assertEqual(bootstrap.startup_preset(), bootstrap.LEGACY)
        self.assertFalse(self.path.parent.exists())
        self.path.parent.mkdir()
        self.path.write_bytes(b"unreadable")
        self.assertEqual(bootstrap.startup_preset(), bootstrap.MANUAL)
        self.assertEqual(self.path.read_bytes(), b"unreadable")
        with mock.patch.dict(os.environ, LOCALAPPDATA=""):
            self.assertEqual(bootstrap.startup_preset(), bootstrap.MANUAL)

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
            self.assertEqual(bootstrap.startup_preset(), bootstrap.COMPACT)
            self.assertEqual(snapshot(),before)
        before=snapshot()
        self.assertEqual(bootstrap.startup_preset(), bootstrap.COMPACT)
        self.assertEqual(snapshot(),before)

    def test_only_exact_chat_preference_selects_compact(self):
        self.path.parent.mkdir()
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("CREATE TABLE prefs (k TEXT PRIMARY KEY, v TEXT)")
            db.execute("INSERT INTO prefs VALUES('offline.model', 'qwen3.5-9b')")
            self.assertEqual(bootstrap.startup_preset(), bootstrap.LEGACY)
            for value, expected in (
                ("qwen3.5-9b", bootstrap.COMPACT),
                ("qwen4-35b-a3b-uncensored-heretic-v3", bootstrap.LEGACY),
                ("ora", bootstrap.MANUAL),
                ("qwen3.5-9b & echo unexpected", bootstrap.MANUAL),
                ("qwen4-35b-a3b-uncensored-heretic-v3-alt", bootstrap.MANUAL),
                ("", bootstrap.MANUAL),
            ):
                db.execute("INSERT OR REPLACE INTO prefs VALUES('model', ?)", (value,))
                self.assertEqual(bootstrap.startup_preset(), expected, value)
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 0)

    def test_windows_shortcut_uses_fixed_presets_and_skips_custom_models(self):
        if os.name != "nt":
            self.skipTest("Requires the Windows batch launcher")
        root = self.path.parent.parent
        self.path.parent.mkdir()
        for name in ("bootstrap.py", "profile_preflight.py"):
            shutil.copyfile(bootstrap.ROOT / name, root / name)
        # Only the profile reader and batch launcher are real. The probes,
        # LM Studio and Start.cmd cannot contact or launch an actual service.
        (root / "phone_check.py").write_text(
            "import sys\nsys.exit(0 if '--before-model' in sys.argv else 1)\n")
        (root / "fake_lms.py").write_text(
            "import sys\nprint('helper', *sys.argv[1:])\n")
        (root / "Start.cmd").write_text("@echo relay stub %*\n@exit /b 0\n")
        launch = root / "Start with Qwen.cmd"
        template = (bootstrap.ROOT / launch.name).read_text()
        template = template.replace('\n"%LMS%" ', '\n"%LMS%" -E -s -B fake_lms.py ')
        # For the fresh-checkout branch, resolve python.exe to the test
        # interpreter even if Windows also has a Store alias or another py.
        path = os.pathsep.join((str(Path(sys.executable).parent), str(Path(os.environ["SystemRoot"]) / "System32")))
        env = dict(os.environ, USERPROFILE=str(root), RELAY_NO_BROWSER="1", RELAY_OFFLINE="0", PATH=path)

        def run(*args, venv=True):
            script = template.replace(r".venv\Scripts\python.exe", sys.executable) if venv else template
            script = script.replace(r"%USERPROFILE%\.lmstudio\bin\lms.exe", sys.executable)
            launch.write_text(script)
            result = subprocess.run([str(launch), *args], cwd=root, env=env, input="\n",
                                    text=True, capture_output=True, timeout=15,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("relay stub", result.stdout)
            return result.stdout

        self.assertIn('helper load qwen4-35b-a3b-uncensored-heretic-v3 --context-length 32768 '
                      '--gpu 0.28 --parallel 1 --yes', run())
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("CREATE TABLE prefs (k TEXT PRIMARY KEY, v TEXT)")
            db.execute("INSERT INTO prefs VALUES('model', 'qwen3.5-9b')")
            self.assertIn("helper load qwen3.5-9b --context-length 8192 --gpu max --parallel 1 --yes", run())
            for value, venv in (("ora", True), ("ora & echo unexpected", False)):
                db.execute("UPDATE prefs SET v=? WHERE k='model'", (value,))
                output = run(venv=venv)
                self.assertIn("helper server start --bind 127.0.0.1 --port 1234", output)
                self.assertIn("load your saved Chat model in LM Studio", output)
                self.assertNotIn("helper load", output)
                self.assertNotIn("unexpected", output)
        for flag in ("--offline", "--check-offline"):
            output = run(flag)
            self.assertIn("relay stub " + flag, output)
            self.assertNotIn("helper", output)
