"""The launcher can select a fixed preset without interpreting preference text."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
from unittest import TestCase, mock

import bootstrap
import desktop_stop
from qwen_runtime import NINE, ORA


def model(key, **extra):
    return dict(modelKey=key, type="llm", format="gguf", deviceIdentifier=None, **extra)


class WhisperWheelRepairTests(TestCase):
    def test_healthy_wheel_does_not_trigger_pip(self):
        with (mock.patch.object(bootstrap, "_missing_whisper_files", return_value=[]),
              mock.patch.object(bootstrap.subprocess, "run") as run):
            bootstrap._repair_windows_whisper(Path("python.exe"))
        run.assert_not_called()

    def test_manifest_detects_dll_that_is_gone(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            site_packages = root / "Lib" / "site-packages"
            metadata = site_packages / "pywhispercpp-1.5.1.dist-info"
            metadata.mkdir(parents=True)
            (metadata / "METADATA").write_text("Name: pywhispercpp\nVersion: 1.5.1\n")
            (metadata / "RECORD").write_text("ggml-cpu.dll,,\nwhisper.dll,,\n")
            (site_packages / "whisper.dll").touch()
            self.assertEqual(bootstrap._missing_whisper_files(root / "Scripts" / "python.exe"),
                             ["ggml-cpu.dll"])

    def test_missing_native_library_repairs_only_whisper_and_verifies_import(self):
        with (mock.patch.object(bootstrap, "_missing_whisper_files", return_value=["ggml-cpu.dll"]),
              mock.patch.object(bootstrap.subprocess, "run") as run):
            bootstrap._repair_windows_whisper(Path("python.exe"))
        repair, verify = [entry.args[0] for entry in run.call_args_list]
        self.assertIn("--force-reinstall", repair)
        self.assertIn("--no-deps", repair)
        self.assertTrue(repair[-1].startswith("pywhispercpp"))
        self.assertEqual(verify[-1], "from pywhispercpp.model import Model")


class LauncherHealthTests(TestCase):
    def test_lm_studio_probe_has_a_short_timeout_and_closes_its_connection(self):
        with mock.patch.object(socket, "create_connection") as connect:
            self.assertTrue(desktop_stop.lm_studio_reachable())
            connect.assert_called_once_with(("127.0.0.1", 1234), timeout=0.25)
            connect.return_value.__exit__.assert_called_once()
            connect.side_effect = TimeoutError
            self.assertFalse(desktop_stop.lm_studio_reachable())

    def test_lm_studio_start_requires_a_reachable_server(self):
        with (mock.patch.object(desktop_stop.subprocess, "run") as run,
              mock.patch.object(desktop_stop.time, "sleep"),
              mock.patch.object(desktop_stop, "lm_studio_reachable", side_effect=[False, True])):
            self.assertTrue(desktop_stop.start_lm_studio_server(["lms.exe"]))
            run.assert_called_once_with(
                ["lms.exe", "server", "start", "--bind", "127.0.0.1", "--port", "1234"],
                check=True, timeout=5,
            )
        with (mock.patch.object(desktop_stop.subprocess, "run",
                                side_effect=subprocess.TimeoutExpired(["lms.exe"], 5)),
              mock.patch.object(desktop_stop, "lm_studio_reachable", return_value=False)):
            self.assertFalse(desktop_stop.start_lm_studio_server(["lms.exe"]))

    def test_relay_port_probe_waits_for_its_owner_to_release_it(self):
        with socket.socket() as owner:
            owner.bind(("127.0.0.1", 0))
            owner.listen()
            port = owner.getsockname()[1]
            with mock.patch.object(desktop_stop.time, "sleep") as sleep:
                self.assertFalse(desktop_stop.relay_port_available(port))
                self.assertEqual(sleep.call_count, 3)
                self.assertEqual(owner.getsockname()[1], port)
            with mock.patch.object(desktop_stop.time, "sleep", side_effect=lambda _: owner.close()) as sleep:
                self.assertTrue(desktop_stop.relay_port_available(port))
                sleep.assert_called_once()
        self.assertTrue(desktop_stop.relay_port_available(port))

    def test_stop_releases_hooks_on_the_listener_thread_before_returning(self):
        calls = []
        api = mock.Mock()
        api.RegisterHotKey.side_effect = lambda *args: calls.append(("register", threading.get_ident())) or True
        api.UnregisterHotKey.side_effect = lambda *args: calls.append(("unregister", threading.get_ident()))
        api.PeekMessageW.return_value = False
        api.MsgWaitForMultipleObjectsEx.side_effect = lambda *args: threading.Event().wait(0.01)
        callback = mock.Mock()

        @contextmanager
        def escape_hook(*args):
            calls.append(("hook", threading.get_ident()))
            try:
                yield
            finally:
                calls.append(("unhook", threading.get_ident()))

        with (mock.patch.object(desktop_stop.sys, "platform", "win32"),
              mock.patch.object(desktop_stop, "_user32", return_value=api),
              mock.patch.object(desktop_stop, "_escape_hook", escape_hook)):
            with desktop_stop.emergency_stop(callback):
                self.assertEqual([name for name, _ in calls], ["register", "hook"])
        self.assertEqual([name for name, _ in calls], ["register", "hook", "unhook", "unregister"])
        self.assertEqual(len({thread_id for _, thread_id in calls}), 1)
        self.assertNotEqual(calls[0][1], threading.get_ident())
        callback.assert_not_called()

    def test_check_keeps_running_when_lm_studio_is_closed(self):
        if os.name != "nt":
            self.skipTest("Requires the Windows batch launcher")
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "tools").mkdir()
            (root / "tools" / "patch_report.py").write_text("print('report stub')\n")
            (root / "desktop_stop.py").write_text("def lm_studio_reachable(): return False\n")
            launch = root / "Check.cmd"
            launch.write_text((bootstrap.ROOT / launch.name).read_text().replace(
                r".venv\Scripts\python.exe", sys.executable))
            result = subprocess.run([str(launch), "--no-pause"], cwd=root, text=True,
                                    capture_output=True, timeout=5,
                                    env=dict(os.environ, RELAY_OFFLINE="0"))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("open LM Studio", result.stdout)
            self.assertIn("report stub", result.stdout)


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
                ("qwen4-35b-a3b-ora", bootstrap.ORA_PRESET),
                ("qwen4-35b-a3b-ora-extra", bootstrap.MANUAL),
                ("qwen4-35b-a3b-ora & echo unexpected", bootstrap.MANUAL),
                ("qwen4-35b-a3b-uncensored-heretic-v3", bootstrap.LEGACY),
                ("ora", bootstrap.MANUAL),
                ("qwen3.5-9b & echo unexpected", bootstrap.MANUAL),
                ("qwen4-35b-a3b-uncensored-heretic-v3-alt", bootstrap.MANUAL),
                ("", bootstrap.MANUAL),
            ):
                db.execute("INSERT OR REPLACE INTO prefs VALUES('model', ?)", (value,))
                self.assertEqual(bootstrap.startup_preset(), expected, value)
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 0)

    def simulate_ora(self, replies, expected, loads):
        responses = []
        for item in replies:
            if isinstance(item, BaseException):
                responses.append(item)
            elif isinstance(item, int):
                responses.append(subprocess.CompletedProcess([], item))
            else:
                responses.append(subprocess.CompletedProcess([], 0, stdout=json.dumps(item).encode()))
        with mock.patch.dict(os.environ, RELAY_OFFLINE="0"), mock.patch("builtins.print") as output, \
                mock.patch("bootstrap.subprocess.run", side_effect=responses) as run:
            self.assertEqual(bootstrap.preload_ora(["stub.exe"]), expected)
        self.assertEqual(run.call_count, len(replies))
        calls = [call.args[0] for call in run.call_args_list]
        self.assertEqual(calls[:2], [["stub.exe","ls","--json"],["stub.exe","ps","--json"]][:len(calls)])
        self.assertEqual([cmd for cmd in calls if cmd[1]=="load"], [
            ["stub.exe","load",key,"--context-length","8192","--gpu","max","--parallel","1","--yes"]
            for key in loads])
        self.assertTrue(all(cmd[1] in ("ls","ps","load") for cmd in calls))
        return " ".join(c.args[0] for c in output.call_args_list)

    def test_ora_loads_once_or_uses_the_local_9b(self):
        installed = [model(ORA), model(NINE)]
        ora, nine = [model(ORA, identifier=ORA)], [model(NINE, identifier=NINE)]
        self.simulate_ora([installed, ora], 0, [])
        self.simulate_ora([installed, [], 0, ora], 0, [ORA])
        for replies, loads in (
                ([installed, nine], []),
                ([[model(ORA+"-extra"), model(NINE)], [], 0, nine], [NINE]),
                ([installed, [], 1, [], 0, nine], [ORA,NINE]),
                ([installed, [], 1, nine], [ORA])):
            with self.subTest(loads=loads):
                self.assertIn("9B fallback", self.simulate_ora(replies, 0, loads))

    def test_ora_stops_on_ambiguous_busy_or_uncertain_state(self):
        installed = [model(ORA), model(NINE)]
        other = [model("other", identifier="other")]
        for replies, loads in (
                ([[], []], []),
                ([installed, other], []),
                ([installed, [model("other", identifier=ORA)]], []),
                ([installed, [model(ORA, identifier=ORA+"-extra")]], []),
                ([installed, [model(NINE, identifier=NINE), *other]], []),
                ([installed, {"models":[]}], []),
                ([installed + [model(ORA)], []], []),
                ([[dict(model(ORA), deviceIdentifier="remote"), model(NINE)], []], []),
                ([installed, [], 1, other], [ORA]),
                ([installed, [], 0, []], [ORA]),
                ([installed, [], 130, []], [ORA]),
                ([installed, [], subprocess.TimeoutExpired("load", 180)], [ORA]),
                ([installed, [], 1, subprocess.CalledProcessError(1,"ps")], [ORA]),
                ([installed, [], 1, [], 1, []], [ORA,NINE])):
            with self.subTest(replies=replies):
                self.simulate_ora(replies, 1, loads)
        with mock.patch.dict(os.environ, RELAY_OFFLINE="1"), mock.patch("bootstrap.subprocess.run") as run:
            self.assertEqual(bootstrap.preload_ora(["stub.exe"]), 1)
            run.assert_not_called()

    def test_windows_shortcut_uses_fixed_presets_and_skips_custom_models(self):
        if os.name != "nt":
            self.skipTest("Requires the Windows batch launcher")
        root = self.path.parent.parent
        self.path.parent.mkdir()
        for name in ("bootstrap.py", "profile_preflight.py", "qwen_runtime.py"):
            shutil.copyfile(bootstrap.ROOT / name, root / name)
        # Only the profile reader and batch launcher are real. The probes,
        # LM Studio and Start.cmd cannot contact or launch an actual service.
        (root / "phone_check.py").write_text(
            "import sys\nsys.exit(0 if '--before-model' in sys.argv else 1)\n")
        (root / "desktop_stop.py").write_text(
            "import os, subprocess\n"
            "def lm_studio_reachable(): return os.getenv('STUB_LMS') == 'ready'\n"
            "def start_lm_studio_server(command):\n"
            "    if os.getenv('STUB_LMS') == 'closed': return False\n"
            "    return subprocess.call([*command, 'server', 'start', '--bind', "
            "'127.0.0.1', '--port', '1234']) == 0\n")
        (root / "fake_lms.py").write_text(
            "import json, sys\nfrom pathlib import Path\n"
            "from qwen_runtime import ORA\n"
            "loaded = Path('stub-ora-loaded')\n"
            "if sys.argv[1] in ('ls','ps'):\n"
            "    row = dict(type='llm', format='gguf', modelKey=ORA, identifier=ORA)\n"
            "    print(json.dumps([row] if sys.argv[1]=='ls' or loaded.exists() else []))\n"
            "else:\n"
            "    if sys.argv[1:3]==['load',ORA]: loaded.touch()\n"
            "    print('helper', *sys.argv[1:])\n")
        (root / "Start.cmd").write_text("@echo relay stub %*\n@exit /b 0\n")
        launch = root / "Start with Qwen.cmd"
        template = (bootstrap.ROOT / launch.name).read_text()
        template = template.replace('\n"%LMS%" ', '\n"%LMS%" -E -s -B fake_lms.py ')
        template = template.replace(' "%LMS%"\n', ' "%LMS%" -E -s -B fake_lms.py\n')
        # For the fresh-checkout branch, resolve python.exe to the test
        # interpreter even if Windows also has a Store alias or another py.
        path = os.pathsep.join((str(Path(sys.executable).parent), str(Path(os.environ["SystemRoot"]) / "System32")))
        env = dict(os.environ, USERPROFILE=str(root), RELAY_NO_BROWSER="1", RELAY_OFFLINE="0", PATH=path)

        def run(*args, venv=True, server="starting"):
            script = template.replace(r".venv\Scripts\python.exe", sys.executable) if venv else template
            script = script.replace(r"%USERPROFILE%\.lmstudio\bin\lms.exe", sys.executable)
            launch.write_text(script)
            result = subprocess.run([str(launch), *args], cwd=root, env=dict(env, STUB_LMS=server), input="\n",
                                    text=True, capture_output=True, timeout=15,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(result.returncode, int(server == "closed"), result.stdout + result.stderr)
            if server == "closed":
                self.assertNotIn("relay stub", result.stdout)
                return result.stdout
            self.assertIn("relay stub", result.stdout)
            return result.stdout

        self.assertIn('helper load qwen4-35b-a3b-uncensored-heretic-v3 --context-length 32768 '
                      '--gpu 0.28 --parallel 1 --yes', run())
        self.assertNotIn("helper server start", run(server="ready"))
        self.assertIn("Open LM Studio and start its local server", run(server="closed"))
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("CREATE TABLE prefs (k TEXT PRIMARY KEY, v TEXT)")
            db.execute("INSERT INTO prefs VALUES('model', 'qwen3.5-9b')")
            self.assertIn("helper load qwen3.5-9b --context-length 8192 --gpu max --parallel 1 --yes", run())
            db.execute("UPDATE prefs SET v=? WHERE k='model'", (ORA,))
            self.assertIn("helper load qwen4-35b-a3b-ora --context-length 8192 --gpu max --parallel 1 --yes", run())
            self.assertNotIn("helper load", run())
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
