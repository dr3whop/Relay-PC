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


class RelayServeTests(TestCase):
    def test_online_start_allows_one_cold_managed_route(self):
        import relay

        for offline in (False, True):
            with self.subTest(offline=offline):
                core = mock.Mock(offline=offline, pin="fixture", improvements=None)
                with (mock.patch.object(relay.sys, "argv", ["relay.py", "--live-preview"]),
                      mock.patch.dict(os.environ, {"RELAY_NO_BROWSER": "1"}),
                      mock.patch.object(relay, "startup_home"),
                      mock.patch.object(relay, "listen_for_relay"),
                      mock.patch.object(relay, "Relay", return_value=core),
                      mock.patch.object(relay, "make_app"),
                      mock.patch.object(relay, "uvicorn"),
                      mock.patch("builtins.print")):
                    relay.serve()
                self.assertEqual(core.studio.manage_ora, not offline)
                self.assertEqual(core.studio.ora_cold_route, not offline)
                core.start.assert_called_once()
                core.close.assert_called_once()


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
            (root / "tests").mkdir()
            (root / "tests" / "__init__.py").touch()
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

    def simulate_ora(self, replies, expected, loads, unloads=()):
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
        self.assertEqual(calls[0], ["stub.exe","ps","--json"])
        self.assertEqual([cmd for cmd in calls if cmd[1]=="load"], [
            ["stub.exe","load",key,"--context-length","8192","--gpu","0.18","--parallel","1","--yes"]
            for key in loads])
        self.assertEqual([cmd for cmd in calls if cmd[1]=="unload"],
                         [["stub.exe", "unload", name] for name in unloads])
        self.assertTrue(all(cmd[1] in ("ls","ps","load","unload") for cmd in calls))
        return " ".join(c.args[0] for c in output.call_args_list)

    def test_startup_loads_ora_once_and_never_loads_9b(self):
        installed = [model(ORA), model(NINE)]
        ora = [model(ORA, identifier=ORA, status="idle")]
        nine = [model(NINE, identifier=NINE, status="idle")]
        self.simulate_ora([ora], 0, [])
        self.simulate_ora([ora + nine, 0, ora], 0, [], [NINE])
        self.simulate_ora([[], installed, 0, ora], 0, [ORA])
        self.simulate_ora([[], [model(NINE)]], 1, [])
        self.simulate_ora([nine, installed, 0, 0, ora], 0, [ORA], [NINE])
        self.simulate_ora([nine, [model(NINE)]], 1, [])
        self.simulate_ora([ora + nine, 0, ora + nine], 1, [], [NINE])

    def test_ora_stops_on_ambiguous_busy_or_uncertain_state(self):
        installed = [model(ORA), model(NINE)]
        other = [model("other", identifier="other")]
        for replies, loads in (
                ([[], []], []),
                ([other, installed], []),
                ([[model("other", identifier=ORA)]], []),
                ([[model(ORA, identifier=ORA+"-extra")]], []),
                ([{"models":[]}], []),
                ([[], installed + [model(ORA)]], []),
                ([[], [dict(model(ORA), deviceIdentifier="remote")]], []),
                ([[], installed, 0, []], [ORA]),
                ([[], installed, 0, other], [ORA]),
                ([[], installed, subprocess.TimeoutExpired("load", 180)], [ORA]),
                ([[], installed, subprocess.CalledProcessError(1,"load")], [ORA])):
            with self.subTest(replies=replies):
                self.simulate_ora(replies, 1, loads)
        with mock.patch.dict(os.environ, RELAY_OFFLINE="1"), mock.patch("bootstrap.subprocess.run") as run:
            self.assertEqual(bootstrap.preload_ora(["stub.exe"]), 1)
            run.assert_not_called()

    def test_windows_shortcut_starts_only_ora_and_keeps_offline_launch(self):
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

        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("CREATE TABLE prefs (k TEXT PRIMARY KEY, v TEXT)")
            db.execute("INSERT INTO prefs VALUES('model', 'qwen3.5-9b')")
            output = run()
            self.assertIn(f"helper load {ORA} --context-length 8192 --gpu 0.18 --parallel 1 --yes", output)
            self.assertNotIn("qwen3.5-9b", output)
            self.assertNotIn("helper load", run(server="ready"))
            self.assertIn("Open LM Studio and start its local server", run(server="closed"))
        for flag in ("--offline", "--check-offline"):
            output = run(flag)
            self.assertIn("relay stub " + flag, output)
            self.assertNotIn("helper", output)
