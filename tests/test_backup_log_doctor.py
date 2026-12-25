import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from backup_packager import REDACTED, create_backup, restore_backup, verify_backup
from log_doctor import _decode_log, diagnose_log, parse_tracebacks


class BackupTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.source = self.root / "state"
        self.source.mkdir()
        self.backups = self.root / "backups"

    def write_state(self, name, text):
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def archive_with(self, contents, *, manifest=None, special=None):
        path = self.root / "crafted.zip"
        files = {
            name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for name, data in contents.items()
        }
        with zipfile.ZipFile(path, "w") as archive:
            for name, data in contents.items():
                member = special if special and name == special.filename else zipfile.ZipInfo(name)
                member.filename = name  # Preserve raw backslashes even on Windows.
                archive.writestr(member, data)
            archive.writestr("manifest.json", json.dumps(
                manifest if manifest is not None else {"version": 1, "files": files}
            ))
        return path

    def test_sanitizes_nested_config_and_selects_only_state(self):
        config = {
            "apiKey": "synthetic-api-value",
            "pairing_pin": 1234,
            "profile": [{"accessToken": "synthetic-access-value", "max_tokens": 32}],
            "headers": [{"name": "Authorization", "value": "synthetic-header-value"}],
            "url": "https://user:synthetic-user-pass@example.invalid/?pin=synthetic-query",
            "title": "Relay",
        }
        source = self.write_state("config/settings.json", json.dumps(config))
        self.write_state("config/api_token.json", '"synthetic-token-file"')
        self.write_state("prompts/example.txt", "Keep my prompt.")
        self.write_state("schedules.json", '{"daily": true}')
        self.write_state(".venv/config.json", '{"private": 1}')
        self.write_state("data/models/config.json", '{"private": 2}')
        self.write_state("data/checkpoints/example.safetensors", "not a real model")
        self.write_state("data/.env", "RELAY_TOKEN=synthetic-private")
        self.write_state("logs/settings.json", '{"private": 3}')
        archive_path = create_backup(self.source, self.backups)
        self.assertRegex(archive_path.name, r"^Relay-\d{8}T\d{12}Z-[a-f0-9]{8}\.zip$")
        manifest = verify_backup(archive_path)
        self.assertEqual(set(manifest["files"]), {
            "config/settings.json", "config/api_token.json", "prompts/example.txt", "schedules.json",
        })
        with zipfile.ZipFile(archive_path) as archive:
            snapshot = json.loads(archive.read("config/settings.json"))
            self.assertEqual(snapshot["apiKey"], REDACTED)
            self.assertEqual(snapshot["pairing_pin"], REDACTED)
            self.assertEqual(snapshot["profile"], [{"accessToken": REDACTED, "max_tokens": 32}])
            self.assertEqual(snapshot["headers"], [{"name": "Authorization", "value": REDACTED}])
            self.assertEqual(snapshot["url"], f"https://{REDACTED}@example.invalid/?pin={REDACTED}")
            self.assertEqual(snapshot["title"], "Relay")
            self.assertEqual(json.loads(archive.read("config/api_token.json")), REDACTED)
            for name, fields in manifest["files"].items():
                data = archive.read(name)
                self.assertNotIn(b"synthetic-", data)
                self.assertEqual(fields, {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        self.assertEqual(json.loads(source.read_text(encoding="utf-8")), config)

    def test_backs_up_committed_wal_and_chroma_segments(self):
        database = self.source / "memory.sqlite"
        conn = sqlite3.connect(database)
        self.addCleanup(conn.close)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE memory (entry TEXT)")
        conn.execute("INSERT INTO memory VALUES ('committed WAL')")
        conn.commit()
        chroma = sqlite3.connect(self.source / "chroma.sqlite3")
        self.addCleanup(chroma.close)
        chroma.execute("CREATE TABLE collections (name TEXT)")
        chroma.commit()
        segment = "19b8d404-f832-4e6a-8c15-78c0e0653c23"
        self.write_state(f"{segment}/index_metadata.json", '{"dimensions": 10}')
        self.write_state(f"{segment}/header.bin", "fake index header")
        archive = create_backup(self.source, self.backups)
        target = self.root / "restored"
        restore_backup(archive, target, dry_run=False)
        self.assertTrue((target / segment / "index_metadata.json").is_file())
        self.assertTrue((target / segment / "header.bin").is_file())
        self.assertTrue((target / "chroma.sqlite3").is_file())
        self.assertNotIn("memory.sqlite-wal", verify_backup(archive)["files"])
        restored = sqlite3.connect(target / "memory.sqlite")
        try:
            self.assertEqual(restored.execute("SELECT entry FROM memory").fetchall(), [("committed WAL",)])
        finally:
            restored.close()

    def test_dry_run_apply_and_conflict_detection(self):
        self.write_state("prompts/entry.txt", "hello")
        self.write_state("settings.json", '{"pin": 9382}')
        archive = create_backup(self.source, self.backups)
        target = self.root / "missing" / "profile"
        plan = restore_backup(archive, target)
        self.assertTrue(plan["dry_run"])
        self.assertEqual(set(plan["create"]), {"prompts/entry.txt", "settings.json"})
        self.assertFalse(target.parent.exists())
        applied = restore_backup(archive, target, dry_run=False)
        self.assertFalse(applied["dry_run"])
        self.assertEqual(json.loads((target / "settings.json").read_bytes()), {"pin": REDACTED})
        self.assertEqual(set(restore_backup(archive, target)["unchanged"]), set(plan["create"]))
        (target / "settings.json").write_text("keep existing", encoding="utf-8")
        (target / "prompts/entry.txt").unlink()
        self.assertEqual(restore_backup(archive, target)["conflicts"], ["settings.json"])
        with self.assertRaises(FileExistsError):
            restore_backup(archive, target, dry_run=False)
        self.assertEqual((target / "settings.json").read_text(encoding="utf-8"), "keep existing")
        self.assertFalse((target / "prompts/entry.txt").exists())

    def test_rejects_changed_payload_and_unlisted_members(self):
        name = "settings.json"
        baseline = {"size": 2, "sha256": hashlib.sha256(b"{}").hexdigest()}
        manifest = {"version": 1, "files": {name: baseline}}
        archive = self.archive_with({name: b"[]"}, manifest=manifest)
        target = self.root / "invalid-target"
        with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
            restore_backup(archive, target, dry_run=False)
        self.assertFalse(target.exists())
        archive = self.archive_with({name: b"{}", "extra.json": b"{}"}, manifest=manifest)
        with self.assertRaisesRegex(ValueError, "do not match"):
            verify_backup(archive)

    def test_rejects_unsafe_windows_and_posix_paths(self):
        for name in ("../escape", "C:/escape", "/absolute", "nested\\escape",
                     "a/NUL.txt", "a/file:stream", "a/end. ", "a//file"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, "Non-portable"):
                    verify_backup(self.archive_with({name: b"data"}))

    def test_rejects_link_case_collision_and_prefix_collision(self):
        for names in (("Config/a.json", "config/b.json"), ("config", "config/item.json")):
            with self.subTest(names=names), self.assertRaisesRegex(ValueError, "[Cc]ollision"):
                verify_backup(self.archive_with(dict.fromkeys(names, b"test")))
        link = zipfile.ZipInfo("link")
        link.create_system = 3
        link.external_attr = stat.S_IFLNK << 16
        with self.assertRaisesRegex(ValueError, "non-file"):
            verify_backup(self.archive_with({"link": b"outside"}, special=link))

    def test_duplicate_members_are_rejected(self):
        archive = self.archive_with({"settings.json": b"{}"})
        with self.assertWarns(UserWarning), zipfile.ZipFile(archive, "a") as pending:
            pending.writestr("settings.json", "{}")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            verify_backup(archive)

    def test_refuses_to_copy_malformed_config(self):
        self.write_state("settings.json", '{"api_key": "synthetic"')
        with self.assertRaisesRegex(ValueError, "Invalid JSON in settings.json"):
            create_backup(self.source, self.backups)
        self.assertEqual(list(self.backups.iterdir()), [])

    def test_skips_source_link_and_refuses_link_in_restore_destination(self):
        actual = self.write_state("config/settings.json", "{}")
        link = self.source / "config/prompt_link.json"
        try:
            link.symlink_to(actual)
        except OSError as error:
            self.skipTest(f"Current account cannot create symlinks: {error}")
        archive = create_backup(self.source, self.backups)
        self.assertEqual(set(verify_backup(archive)["files"]), {"config/settings.json"})
        target = self.root / "linked-target"
        target.mkdir()
        (target / "config").symlink_to(actual.parent, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "link or junction"):
            restore_backup(archive, target)


class LogDoctorTests(unittest.TestCase):
    def setUp(self):
        self.packages = {}

        def distribution(name):
            if name not in self.packages:
                raise metadata.PackageNotFoundError(name)
            return self.packages[name]

        patcher = patch("log_doctor.metadata.distribution", side_effect=distribution)
        self.addCleanup(patcher.stop)
        self.distribution = patcher.start()

    def test_parses_chained_traceback_and_frames(self):
        log = (
            "ComfyUI startup\n"
            "Traceback (most recent call last):\n"
            '  File "C:\\ComfyUI\\custom_nodes\\node.py", line 42, in load\n'
            "    import pywhispercpp\n"
            "\x1b[31mModuleNotFoundError: No module named 'pywhispercpp'\x1b[0m\n"
            "The above exception was the direct cause of the following exception:\n"
            "Traceback (most recent call last):\n"
            '  File "run.py", line 5, in <module>\n'
            "RuntimeError: custom node startup failed\n"
        )
        traces = parse_tracebacks(log)
        self.assertEqual([trace.exception_type for trace in traces], ["ModuleNotFoundError", "RuntimeError"])
        frame = traces[0].frames[0]
        self.assertTrue(frame.path.endswith("\\node.py"))
        self.assertEqual((frame.line, frame.function), (42, "load"))
        diagnosis = diagnose_log(log)
        self.assertEqual(diagnosis.python_executable, sys.executable)
        finding = diagnosis.findings[0]
        self.assertEqual(finding.kind, "missing_package")
        self.assertEqual(finding.packages, {"pywhispercpp": None})
        self.assertEqual(finding.commands, [[sys.executable, "-m", "pip", "install", "pywhispercpp"]])

    def test_installed_import_is_distinguished_from_unknown_module(self):
        self.packages["faster-whisper"] = type("Dist", (), {"version": "1.2.0"})()
        findings = diagnose_log(
            "ModuleNotFoundError: No module named 'faster_whisper.audio'\n"
            "ImportError: No module named 'custom_comfy_node'\n"
        ).findings
        self.assertEqual([item.kind for item in findings], ["import_mismatch", "unresolved_module"])
        self.assertEqual(findings[0].packages, {"faster-whisper": "1.2.0"})
        self.assertTrue(all("install" not in command for item in findings for command in item.commands))

    def test_missing_and_visible_dlls_are_distinguished(self):
        self.packages["torch"] = type("Dist", (), {"version": "2.6.0+cu124", "files": []})()
        with tempfile.TemporaryDirectory() as directory:
            existing = Path(directory) / "torch_cuda.dll"
            existing.write_bytes(b"not loaded")
            with patch.dict(os.environ, {"PATH": directory}):
                finding = diagnose_log(
                    "OSError: [WinError 126] Error loading torch_cuda.dll; "
                    "could not load cublas64_987.dll\n"
                ).findings[0]
        self.assertEqual(finding.kind, "dll_load_failure")
        self.assertEqual(finding.packages, {"torch": "2.6.0+cu124"})
        self.assertEqual(finding.dlls, {"torch_cuda.dll": [str(existing)], "cublas64_987.dll": []})
        self.assertIn(["nvidia-smi"], finding.commands)
        self.assertIn(["where.exe", "cublas64_987.dll"], finding.commands)

    def test_vc_runtime_and_distribution_metadata_locations(self):
        with tempfile.TemporaryDirectory() as directory:
            dll = Path(directory) / "ctranslate2.dll"
            dll.write_bytes(b"not loaded")
            self.packages["ctranslate2"] = type("Dist", (), {
                "version": "4.6.0",
                "files": [Path("lib/ctranslate2.dll")],
                "locate_file": lambda *_args: dll,
            })()
            finding = diagnose_log(
                "ImportError: DLL load failed while importing ctranslate2._ext: "
                "ctranslate2.dll needs vcruntime140_987.dll\n"
            ).findings[0]
            self.assertEqual(finding.dlls["ctranslate2.dll"], [str(dll)])
            self.assertEqual(finding.dlls["vcruntime140_987.dll"], [])
        commands = [command for command in finding.commands if command[0] == "winget"]
        self.assertEqual(len(commands), 1)
        self.assertTrue(commands[0][-1].startswith("Microsoft.VCRedist.2015+."))

    def test_comfyui_dependency_mismatch_and_cuda_failure(self):
        self.packages["torch"] = type("Dist", (), {"version": "2.4.0", "files": []})()
        findings = diagnose_log(
            "custom-node 1.0 requires torch>=2.5,<2.7, but you have torch 2.4.0\n"
            "AssertionError: Torch not compiled with CUDA enabled\n"
            "torch.OutOfMemoryError: CUDA out of memory. Tried to allocate\n"
        ).findings
        self.assertEqual([item.kind for item in findings], [
            "version_mismatch", "cuda_runtime", "cuda_out_of_memory",
        ])
        self.assertEqual(findings[0].packages, {"torch": "2.4.0"})
        self.assertIn([sys.executable, "-m", "pip", "install", "torch>=2.5,<2.7"], findings[0].commands)
        self.assertTrue(all("install" not in cmd for cmd in findings[1].commands))
        self.assertIn(["nvidia-smi"], findings[1].commands)

    def test_windows_event_export_retains_faulting_module(self):
        log = "Faulting module name: torch_cpu.dll, version: 2.5.0\nException code: 0xc0000005"
        findings = diagnose_log(_decode_log(log.encode("utf-16"))).findings
        self.assertEqual(findings[0].kind, "windows_native_crash")
        self.assertIn("torch_cpu.dll", findings[0].dlls)
        self.assertIn("0xc0000005", findings[0].evidence)

    def test_partial_traceback_and_unknown_log(self):
        partial = 'Traceback (most recent call last):\n  File "app.py", line 2, in run'
        self.assertIsNone(parse_tracebacks(partial)[0].exception_type)
        self.assertEqual(diagnose_log(partial).findings[0].kind, "python_exception")
        finding = diagnose_log("Server started normally").findings[0]
        self.assertEqual(finding.kind, "unclassified")
        self.assertFalse(finding.commands)
        self.distribution.assert_not_called()


if __name__ == "__main__":
    unittest.main()
