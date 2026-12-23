"""In-memory SQL, temporary directories and fake inference for named-space Chat."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from shutil import copytree
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock

from PIL import Image

from model import run_job
import project_spaces
import space_files as files
from tests.test_project_spaces import Core


def png():
    output = BytesIO()
    Image.new("RGB", (16, 9), "#103e36").save(output, "PNG")
    return output.getvalue()


class SpaceFilesTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.core = Core()
        self.addCleanup(self.core.db.close)
        self.core.desk = SimpleNamespace(root=self.root, files=self.root / "Files")
        self.core.desk.files.mkdir()
        self.personal = self.core.desk.files / "report.txt"
        self.personal.write_bytes(b"Personal marker")
        project_spaces.migrate(self.core.db)
        import assistant_profiles
        assistant_profiles.migrate(self.core.db)
        files.migrate(self.core.db)
        self.session = {"id": "one"}
        self.state = project_spaces.dispatch(self.core, self.session, dict(op="create", name="Maker", version=0))
        self.project = self.state["project"]
        self.args = (self.core, self.session, self.project, self.state["version"])

    def upload(self, name="report.txt", content=b"Maker marker"):
        return files.upload(*self.args, name, content)

    def catalog(self):
        return files.listing(self.core, self.project)

    def path(self, row):
        return self.root / "ProjectFiles" / self.project / (row["id"] + ".blob")

    def job(self, *names):
        return dict(origin="desktop", actor="one", project=self.project, files=list(names), mode="chat",
                    prompt="Describe the attached reference.", model="synthetic", id="job",
                    context=dict(spaceFiles=files.snapshot(*self.args, list(names))))

    def test_same_name_in_two_projects_and_personal_cannot_cross(self):
        first = self.upload()
        item, = self.catalog()
        self.assertEqual(first, self.personal.name)
        self.assertEqual(set(item), {"name", "size", "id", "ts"})
        self.assertEqual(item["size"], len(b"Maker marker"))
        self.assertEqual(self.path(item).read_bytes(), b"Maker marker")
        self.assertEqual([*self.personal.parent.iterdir()], [self.personal])
        second = {"id": "two"}
        new = project_spaces.dispatch(self.core, second, dict(op="create", name="Study", version=0))
        args = (self.core, second, new["project"], new["version"])
        self.assertEqual(files.listing(self.core, new["project"]), [])
        self.assertEqual(files.upload(*args, first, b"Study marker"), first)
        self.assertEqual(files.download(*args, first), b"Study marker")
        with self.assertRaises(ValueError):
            files.download(*args, first, item["id"])
        with self.assertRaises(ValueError):
            files.remove(*args, first, item["id"])
        with self.assertRaises(ValueError):
            files.download(self.core, second, self.project, 1, first)
        files.migrate(self.core.db)
        self.assertEqual(files.read(self.core, self.project, first), b"Maker marker")
        self.assertEqual(self.personal.read_bytes(), b"Personal marker")
        self.assertEqual(self.catalog(), [item])

    def test_invalid_projects_phone_stale_tab_and_expired_session(self):
        name = self.upload()
        job = self.job(name)
        file_id = self.catalog()[0]["id"]
        for project in ("owner", "legacy", "paired-mobile", "space-" + "b" * 24, "../../Files", None):
            self.assertRaises(ValueError, files.listing, self.core, project)
            self.assertRaises(ValueError, files.read, self.core, project, name)
        self.assertRaises(ValueError, files.upload, self.core, {"id": "two"}, "owner", 0, name, b"new")
        self.assertRaises(ValueError, files.download, self.core, {"id": "mobile"}, self.project, 1, name)
        project_spaces.dispatch(self.core, self.session, dict(op="select", project="owner", version=1))
        project_spaces.dispatch(self.core, self.session, dict(op="select", project=self.project, version=2))
        self.assertRaises(ValueError, files.download, *self.args, name)
        self.assertRaises(ValueError, files.snapshot, *self.args, [name])
        self.assertRaises(ValueError, files.remove, *self.args, name, file_id)
        self.assertRaises(ValueError, self.upload)
        self.assertRaises(ValueError, files.SpaceDesk(self.core, job).read, name)
        fresh = (self.core, self.session, self.project, 3)
        self.assertEqual(files.download(*fresh, name), b"Maker marker")
        self.core.sql("UPDATE sessions SET expires=0 WHERE id='one'")
        self.assertRaises(ValueError, files.download, *fresh, name)
        self.assertRaises(ValueError, files.SpaceDesk, self.core, job)
        self.assertTrue(self.path(self.catalog()[0]).is_file())

    def test_duplicate_display_names_never_retarget_old_chat_or_draft_after_deletion(self):
        name = self.upload()
        item, = self.catalog()
        desk = files.SpaceDesk(self.core, self.job(name))
        old = files.stamp(self.core, self.project, name)
        self.assertEqual(self.upload("REPORT.txt", b"Second"), "REPORT (1).txt")
        self.assertRaises(ValueError, files.remove, *self.args, name, None)
        self.assertRaises(ValueError, files.remove, *self.args, name, "x")
        self.assertRaises(ValueError, files.remove, *self.args, name.upper(), item["id"])
        self.assertEqual(files.remove(*self.args, name, item["id"]), {})
        self.assertFalse(self.path(item).exists())
        self.assertFalse(self.core.one("SELECT 1 FROM space_files WHERE id=?", item["id"]))
        self.assertRaises(ValueError, files.stamp, self.core, self.project, name)
        newest = self.upload(name, b"Third")
        self.assertEqual(newest, "report (2).txt")
        self.assertNotEqual(files.stamp(self.core, self.project, newest), old)
        self.assertRaises(ValueError, files.download, *self.args, name)
        self.assertRaises(ValueError, desk.read, name)
        self.assertEqual(files.download(*self.args, newest), b"Third")
        self.assertEqual(self.personal.read_bytes(), b"Personal marker")

    def test_tampered_bytes_fail_even_if_metadata_check_was_fooled(self):
        name = self.upload()
        job = self.job(name)
        row, = self.catalog()
        path = self.path(row)
        path.write_bytes(b"Changed file")
        self.assertEqual(len(b"Changed file"), len(b"Maker marker"))
        self.core.sql("UPDATE space_files SET fingerprint=? WHERE id=?", files._fingerprint(path), row["id"])
        self.assertRaises(ValueError, files.download, *self.args, name)
        self.assertRaises(ValueError, files.read, self.core, self.project, name)
        self.assertRaises(ValueError, files.snapshot, *self.args, [name])
        self.assertRaises(ValueError, files.SpaceDesk(self.core, job).read, name)
        self.assertRaises(ValueError, files.remove, *self.args, name, row["id"])
        self.assertTrue(path.exists())

    def test_copy_restore_revalidates_bytes_before_rebinding_metadata(self):
        name = self.upload()
        other = self.upload("changed.txt")
        item = next(row for row in self.catalog() if row["name"] == name)
        old = files.stamp(self.core, self.project, name)
        before = self.core.one("SELECT fingerprint FROM space_files WHERE id=?", item["id"])
        restored = Path(self.enterContext(TemporaryDirectory()))
        copytree(self.root / "ProjectFiles", restored / "ProjectFiles")
        changed = next(row for row in self.catalog() if row["name"] == other)
        (restored / self.path(changed).relative_to(self.root)).write_bytes(b"Changed file")
        self.core.desk.root = restored
        self.assertEqual(self.catalog(), [item])
        self.assertEqual(files.download(*self.args, name), b"Maker marker")
        self.assertEqual(files.stamp(self.core, self.project, name), old)
        self.assertNotEqual(self.core.one("SELECT fingerprint FROM space_files WHERE id=?", item["id"]), before)
        self.assertRaises(ValueError, files.read, self.core, self.project, other)
        self.assertRaises(ValueError, files.stamp, self.core, self.project, other)

    def test_missing_and_unregistered_files_never_fall_back_to_personal(self):
        name = self.upload()
        item, = self.catalog()
        path = self.path(item)
        path.unlink()
        (path.parent / name).write_bytes(b"Manual unregistered file")
        self.assertEqual(self.catalog(), [])
        self.assertRaises(ValueError, files.download, *self.args, name)
        self.assertRaises(ValueError, files.snapshot, *self.args, [name])
        self.assertEqual(self.personal.read_bytes(), b"Personal marker")

    def test_hard_links_and_reparse_point_ancestors_are_rejected_on_read_write_delete(self):
        name = self.upload()
        item, = self.catalog()
        path = self.path(item)
        alias = self.root / "alias"
        alias.hardlink_to(path)
        self.assertEqual(self.catalog(), [])
        self.assertRaises(ValueError, files.download, *self.args, name)
        self.assertRaises(ValueError, files.remove, *self.args, name, item["id"])
        alias.unlink()
        actual = Path.lstat
        for target in (self.root, path.parent.parent, path.parent, path):
            def reparse(p):
                st = actual(p)
                if p == target:
                    return SimpleNamespace(st_mode=st.st_mode, st_nlink=1, st_file_attributes=1024)
                return st
            with self.subTest(target=target), mock.patch.object(Path, "lstat", reparse):
                self.assertEqual(self.catalog(), [])
                self.assertRaises(ValueError, files.download, *self.args, name)
                self.assertRaises(ValueError, files.remove, *self.args, name, item["id"])
                if target != path:
                    self.assertRaises(ValueError, self.upload, "new.txt", b"new")
        self.assertEqual(path.read_bytes(), b"Maker marker")

    def test_names_and_content_limits_same_as_relay_files(self):
        for name in ("../report.txt", r"..\report.txt", r"C:\dir\report.txt", "CON.txt",
                     "report.txt:stream", "a.exe", "x\u202ey.txt", None):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.upload(name)
        for name, content in (("a.txt", b""), ("bad.png", b"bad"), ("bad.xlsx", b"bad"),
                              ("bad.txt", "not bytes"), ("huge.txt", b"0" * (files.SIZES + 1))):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.upload(name, content)
        clean = self.upload("Session: notes?.txt", b"log")
        self.assertEqual(clean, "Session- notes_.txt")
        self.assertRaises(ValueError, files.read, self.core, self.project, clean.upper())
        with mock.patch.object(files, "_QUOTA", 4):
            self.assertRaises(ValueError, self.upload, "q.txt", b"xx")
        self.assertEqual(len(self.catalog()), 1)

    def test_registration_failure_rolls_back_name_and_removes_only_created_bytes(self):
        first = self.upload()
        parent = self.path(self.catalog()[0]).parent
        self.core.sql("""CREATE TRIGGER fail_registration BEFORE INSERT ON space_files
                         BEGIN SELECT RAISE(ABORT,'synthetic registration error'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.upload("interrupted.txt")
        self.assertEqual(len(list(parent.iterdir())), 1)
        self.assertEqual(self.core.one("SELECT count(*) n FROM space_file_names")["n"], 1)
        self.assertEqual(files.download(*self.args, first), b"Maker marker")
        self.core.sql("DROP TRIGGER fail_registration")
        self.assertEqual(self.upload("interrupted.txt"), "interrupted.txt")
        with mock.patch.object(files.secrets, "token_hex", return_value=self.catalog()[0]["id"]):
            self.assertRaises(FileExistsError, self.upload, "collision.txt")
        self.assertEqual(len(self.catalog()), 2)

    def test_concurrent_uploads_are_exclusive(self):
        def send(i):
            return self.upload(content=str(i).encode())
        with ThreadPoolExecutor(max_workers=3) as pool:
            names = list(pool.map(send, range(3)))
        self.assertEqual(len(set(names)), 3)
        self.assertEqual([files.download(*self.args, n) for n in names], [b"0", b"1", b"2"])

    def test_job_adapter_only_accepts_exact_authorized_chat_attachments(self):
        name = self.upload()
        other = self.upload("other.txt")
        job = self.job(name)
        desk = files.SpaceDesk(self.core, job)
        self.assertEqual(desk.listing(True), [])
        self.assertEqual(desk.listing(), [])
        self.assertEqual(desk.read(name), b"Maker marker")
        self.assertRaises(ValueError, desk.read, other)
        self.assertRaises(ValueError, desk.proposal, "open_app", {"app": "Notepad"})
        for patch in (dict(origin="paired"), dict(mode="agent"), dict(project="owner"),
                      dict(actor="mobile"), dict(files=[other]), dict(context={}),
                      dict(context=dict(job["context"], targets=[{}])), dict(context=dict(job["context"], revision=1))):
            self.assertRaises(ValueError, files.SpaceDesk, self.core, dict(job, **patch))
        self.assertRaises(ValueError, self.job, name, name)
        self.assertRaises(ValueError, self.job, *[str(i) + ".txt" for i in range(5)])
        row = job["context"]["spaceFiles"][0]
        self.assertEqual(row["sha256"], sha256(b"Maker marker").hexdigest())
        row["sha256"] = "0" * 64
        self.assertRaises(ValueError, files.SpaceDesk(self.core, job).read, name)
        self.assertEqual(desk.read(name), b"Maker marker")

    def test_chat_uses_image_and_text_through_normal_model_loop_without_tools(self):
        picture = png()
        name, image = self.upload(), self.upload("screenshot.png", picture)
        self.assertEqual(files.download(*self.args, image), picture)
        job = self.job(name, image)
        fake = mock.Mock()
        fake.generate.return_value = ({"content": "Synthetic reply"}, "stop")
        answer, plan = run_job(fake, files.SpaceDesk(self.core, job), job, [], [],
                               lambda *_: None, lambda *_: None, lambda: False)
        self.assertEqual((answer, plan), ("Synthetic reply", None))
        _, messages, tools = fake.generate.call_args.args[:3]
        self.assertEqual(tools, [])
        body = messages[-1]["content"]
        self.assertIn("Maker marker", body[0]["text"])
        self.assertNotIn("Personal marker", str(messages))
        self.assertNotIn(str(self.root), str(messages))
        self.assertTrue(body[1]["image_url"]["url"].startswith("data:image/png;base64,"))
