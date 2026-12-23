"""Synthetic Git output, disposable SQLite profiles, no launches or real repository changes."""
from contextlib import closing, redirect_stderr
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock
from zipfile import ZipFile

from tools import release_rehearsal as release


COMMIT = "a"*40


def sample():
    files = {name: b"sample\n" for name in release._REQUIRED}
    files["docs/samples/clear.png"] = b"binary\0\n"
    files[".gitignore"] = ("*\n!/web/\n" + "".join("!/"+name+"\n" for name in sorted(files))).encode()
    return files


class ReleaseRehearsalTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.files = sample()

    def fake_checkout(self):
        (self.root/".git").mkdir()
        tree, index, blobs, request = [], [], [], []
        for i, (name, body) in enumerate(sorted(self.files.items())):
            path = self.root/name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(body)
            oid = f"{i+1:040x}"
            tree.append(f"100644 blob {oid} {len(body):7}\t{name}\0".encode())
            index.append(f"100644 {oid} 0\t{name}\0".encode())
            blobs.append(f"{oid} blob {len(body)}\n".encode()+body+b"\n")
            request.append((oid+"\n").encode())
        responses = {"rev-parse": COMMIT.encode()+b"\n", "ls-tree": b"".join(tree),
                     "ls-files": b"".join(index), "cat-file": b"".join(blobs)}

        def read(root, command, *args, stdin=b""):
            self.assertEqual(root, self.root)
            if command == "cat-file":
                self.assertEqual(stdin, b"".join(request))
            return responses[command]

        self.enterContext(mock.patch.object(release, "_git", side_effect=read))
        return responses

    def test_committed_bytes_only_allow_windows_text_eol_and_ignore_untracked_data(self):
        self.fake_checkout()
        (self.root/"relay.py").write_bytes(b"sample\r\n")
        reports = self.root/"local-reports"
        reports.mkdir()
        (reports/"private.txt").write_text("sensitive marker")
        snapshot = release.snapshot(self.root, COMMIT)
        self.assertEqual(snapshot, (COMMIT, self.files))
        self.assertNotIn(b"sensitive marker", release.package(*snapshot))
        (self.root/"relay.py").write_bytes(b"edited\n")
        with self.assertRaisesRegex(ValueError, "working files"):
            release.snapshot(self.root)
        (self.root/"relay.py").write_bytes(b"sample\n")
        (self.root/"docs/samples/clear.png").write_bytes(b"binary\0\r\n")
        with self.assertRaisesRegex(ValueError, "working files"):
            release.snapshot(self.root)

    def test_pinned_commit_staging_tree_mode_size_and_truncated_objects(self):
        out = self.fake_checkout()
        with self.assertRaisesRegex(ValueError, "HEAD"):
            release.snapshot(self.root, "b"*40)
        for key, bad in (
            ("ls-files", b""), ("ls-tree", out["ls-tree"].replace(b"100644", b"120000", 1)),
            ("ls-tree", out["ls-tree"].replace(b"100644 blob", b"160000 commit", 1)),
            ("ls-tree", out["ls-tree"].replace(b"      7\t", b"99999999\t", 1)),
            ("cat-file", out["cat-file"][:-1]), ("cat-file", out["cat-file"]+b"unexpected"),
        ):
            with self.subTest(key=key), mock.patch.dict(out, {key:bad}), self.assertRaises(ValueError):
                release.snapshot(self.root)

    def test_release_allowlist_rejects_private_paths_wildcards_windows_aliases_and_case_collisions(self):
        for name in ("../outside.py", "C:/source.py", "web\\file.js", "web/CON.css", "AUX.cmd",
                     "web/app.js:stream", "relay.py ", "local-reports/log.md", "Files/report.md",
                     ".env", "model.gguf", "relay.sqlite3", "tools/secret.json", "WEB/APP.JS", "web/App.js"):
            inputs = dict(self.files)
            inputs[name] = b"private"
            inputs[".gitignore"] += ("!/"+name+"\n").encode()
            with self.subTest(name=name), self.assertRaises(ValueError):
                release.package(COMMIT, inputs)
        for key, raw in (("extra.py", b"unreviewed"), (".gitignore", b"!/**\n"),
                         (".gitignore", self.files[".gitignore"]+b"!/missing.py\n")):
            with self.assertRaises(ValueError):
                release.package(COMMIT, self.files | {key:raw})
        self.files.pop("Start.cmd")
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            release.package(COMMIT, self.files)

    def test_archive_deterministic_source_metadata_and_exact_extraction(self):
        raw = release.package(COMMIT, self.files)
        self.assertEqual(release.package(COMMIT, dict(reversed(list(self.files.items())))), raw)
        self.assertNotEqual(release.package("b"*40, self.files), raw)
        with ZipFile(io.BytesIO(raw)) as z:
            self.assertIn(COMMIT.encode(), z.comment)
            self.assertEqual(z.namelist(), ["Relay-PC/"+name for name in sorted(self.files)])
            for info in z.infolist():
                self.assertEqual(info.date_time, (1980, 1, 1, 0, 0, 0))
                self.assertEqual(info.external_attr >> 16, 0o100644)
        target = release._install(raw, COMMIT, self.files, self.root)
        self.assertEqual((target/"relay.py").read_bytes(), self.files["relay.py"])
        (target/"relay.py").write_bytes(b"keep existing installation")
        with self.assertRaises(FileExistsError):
            release._install(raw, COMMIT, self.files, self.root)
        self.assertEqual((target/"relay.py").read_bytes(), b"keep existing installation")

    def test_tampered_and_unsafe_zip_rejected_before_creating_any_files(self):
        raw = release.package(COMMIT, self.files)
        bad = io.BytesIO(raw)
        with ZipFile(bad, "a") as z:
            z.writestr("../outside", b"x")
        for payload in (bad.getvalue(), raw[:-1], raw+b"extra", raw.replace(b"sample", b"edited", 1)):
            with self.assertRaisesRegex(ValueError, "does not match"):
                release._install(payload, COMMIT, self.files, self.root)
            self.assertFalse(list(self.root.iterdir()))

    def test_stopped_copy_preserves_all_sidecars_and_rejects_a_changed_backup(self):
        folder = self.root/"profile"
        (folder/"ProjectFiles"/"one").mkdir(parents=True)
        for name in ("relay.sqlite3", "relay.sqlite3-wal", "relay.sqlite3-shm", "ProjectFiles/one/upload.blob"):
            (folder/name).write_bytes(name.encode())
        receipt = release._stopped_copy(folder, self.root/"backup")
        self.assertEqual(len(receipt), 4)
        self.assertEqual(receipt, release._inventory(self.root/"backup"))
        original = shutil.copytree

        def damaged(source, dest, *args, **kw):
            original(source, dest, *args, **kw)
            if dest == self.root/"bad":
                (dest/"relay.sqlite3-wal").write_bytes(b"lost")

        with mock.patch.object(shutil, "copytree", side_effect=damaged), self.assertRaisesRegex(ValueError, "mismatch"):
            release._stopped_copy(folder, self.root/"bad")
        self.assertEqual(receipt, release._inventory(folder))

    def test_real_migrations_reopen_named_upload_restore_legacy_and_preserve_failed_copy(self):
        scratch = self.root/"trial"
        with mock.patch.dict(os.environ, RELAY_OFFLINE="1", RELAY_NO_BROWSER="1"):
            release._exercise(scratch)
        self.assertEqual(release._inventory(scratch/"legacy"), release._inventory(scratch/"rollback"))
        self.assertEqual((scratch/"restored"/"Files"/"same.txt").read_bytes(), b"personal")
        self.assertEqual((scratch/"upgrade"/"Files"/"same.txt").read_bytes(), b"changed after backup")
        blob, = (scratch/"restored"/"ProjectFiles").rglob("*.blob")
        self.assertEqual(blob.read_bytes(), b"project")
        with closing(sqlite3.connect(scratch/"restored"/"relay.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT state FROM jobs WHERE id='paused'").fetchone(), ("failed",))
        with self.assertRaises(FileExistsError):
            release._exercise(scratch)

    def test_isolated_child_discards_secrets_user_paths_and_diagnostic_text(self):
        target = self.root/"Relay-PC"
        target.mkdir()
        result = SimpleNamespace(returncode=0, stdout=b"PASS\n")
        with mock.patch.dict(os.environ, LM_API_TOKEN="private", HTTP_PROXY="private", RELAY_BUNDLE="private"), \
             mock.patch.object(release.subprocess, "run", return_value=result) as run:
            release._probe(target, self.root)
        args, kw = run.call_args
        self.assertEqual(args[0][1:5], ["-I", "-B", "-S", "-c"])
        self.assertEqual(kw["cwd"], self.root/"profiles")
        self.assertEqual(kw["env"]["RELAY_OFFLINE"], "1")
        for key in ("TEMP", "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA"):
            self.assertEqual(Path(kw["env"][key]), self.root/"profiles")
        self.assertNotIn("private", str(kw["env"]))
        self.assertEqual(kw["stderr"], release.subprocess.DEVNULL)
        stage = self.root/"second"
        stage.mkdir()
        result.stdout = b"private\nPASS"
        with mock.patch.object(release.subprocess, "run", return_value=result), self.assertRaises(ValueError) as failure:
            release._probe(target, stage)
        self.assertNotIn("private", str(failure.exception))

    def test_git_plumbing_disables_lazy_fetch_optional_writes_and_inherited_git_redirects(self):
        with mock.patch.dict(os.environ, GIT_DIR="private", GIT_CONFIG_COUNT="5", LM_API_TOKEN="private"), \
             mock.patch.object(shutil, "which", return_value="git"), \
             mock.patch.object(release.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=b"x")) as run:
            self.assertEqual(release._git(self.root, "ls-files", "-z"), b"x")
        args, kw = run.call_args
        self.assertIn("--no-lazy-fetch", args[0])
        self.assertIn("--no-optional-locks", args[0])
        self.assertIn("core.fsmonitor=false", args[0])
        self.assertEqual(kw["env"]["GIT_ALLOW_PROTOCOL"], "")
        self.assertFalse({"GIT_DIR", "GIT_CONFIG_COUNT", "LM_API_TOKEN"} & kw["env"].keys())

    def test_default_discards_keep_is_exclusive_verify_rechecks_before_execution(self):
        self.enterContext(mock.patch.object(release, "snapshot", return_value=(COMMIT, self.files)))
        probe = self.enterContext(mock.patch.object(release, "_probe"))
        result = release.rehearse(self.root)
        self.assertEqual(result["archive"], "discarded")
        self.assertFalse(list(self.root.iterdir()))
        self.assertIn("live_offline_runtime", result["pending"])
        self.assertNotIn(str(self.root), json.dumps(result))
        saved = release.rehearse(self.root, keep=True)
        self.assertEqual(saved["archive"], "kept")
        archive, = (self.root/"local-reports").iterdir()
        self.assertEqual(sha256(archive.read_bytes()).hexdigest(), result["sha256"])
        verified = release.rehearse(self.root, verify=True)
        self.assertEqual(verified["archive"], "verified")
        probe.side_effect = lambda *_: archive.write_bytes(b"x"*saved["bytes"])
        with self.assertRaisesRegex(ValueError, "changed during rehearsal"):
            release.rehearse(self.root, verify=True)
        probe.side_effect = None
        with self.assertRaises(FileExistsError):
            release.rehearse(self.root, keep=True)
        self.assertEqual(archive.read_bytes(), b"x"*saved["bytes"])
        probe.reset_mock()
        with self.assertRaisesRegex(ValueError, "does not match"):
            release.rehearse(self.root, verify=True)
        probe.assert_not_called()
        self.assertEqual(list((self.root/"local-reports").iterdir()), [archive])

    def test_failed_or_changed_source_never_published_and_no_local_diagnostics_printed(self):
        source = COMMIT, self.files
        with mock.patch.object(release, "snapshot", side_effect=[source, ("b"*40, self.files)]), \
             mock.patch.object(release, "_probe"), self.assertRaisesRegex(ValueError, "Source changed"):
            release.rehearse(self.root, keep=True)
        with mock.patch.object(release, "snapshot", return_value=source), \
             mock.patch.object(release, "_probe", side_effect=OSError("private")), self.assertRaises(OSError):
            release.rehearse(self.root, keep=True)
        self.assertFalse(list(self.root.iterdir()))
        output = io.StringIO()
        with mock.patch.object(release, "rehearse", side_effect=OSError("private")), \
             redirect_stderr(output), self.assertRaises(SystemExit) as status:
            release.main([])
        self.assertEqual(status.exception.code, 1)
        self.assertNotIn("private", output.getvalue())
