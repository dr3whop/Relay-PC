"""Folder-grant checks confined to temporary directories."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from desk import SIZES, make_file
import workspace_files as fs


class WorkspaceFilesTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "Shared"
        self.root.mkdir()
        self.backups = self.base / "Backups"

    def save(self, path, raw, expected=""):
        return fs.commit(str(self.root), path, raw, expected, self.backups)

    def test_grant_requires_absolute_local_directory(self):
        self.assertEqual(fs.directory_root(str(self.root)), str(self.root))
        for bad in (None, 1, False, [str(self.root)], self.root):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                fs.directory_root(bad)
        (self.root / "file").touch()
        for path in ("Shared", self.root.anchor, self.base / "missing", self.root / "file",
                     self.root / "..", r"\\server\share", r"\\?\C:\Users", r"\\.\C:\Users"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                fs.directory_root(str(path))
        if os.name == "nt":
            with mock.patch.object(fs._kernel, "GetDriveTypeW", return_value=4):
                with self.assertRaises(ValueError):
                    fs.directory_root(str(self.root))
            with mock.patch.object(fs._kernel, "GetDriveTypeW", return_value=2):
                self.assertEqual(fs.directory_root(self.root.anchor, allow_drive=True), self.root.anchor)

    def test_invalid_parts_are_never_normalized_or_reinterpreted(self):
        for path in ("../other", "sub/../file", "a//b", "a/./b", r"..\other", "/absolute",
                     r"\Windows", r"C:\file", "F:file", r"\\server\share", "stream:extra",
                     "LPT1", "NUL.foo.txt", "CONOUT$", "a.", "a ", "a\x00b", "a\u202eb", "a?b"):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    self.save(path, b"test")
                with self.assertRaises(ValueError):
                    fs.read(self.root, path)
                with self.assertRaises(ValueError):
                    fs.browse(self.root, path)
        self.assertEqual(list(self.root.iterdir()), [])
        with self.assertRaises(ValueError):
            self.save("missing/new", b"test")
        self.assertFalse((self.root / "missing").exists())

    def test_all_ordinary_extensions_and_relative_subfolders(self):
        (self.root / "Notes").mkdir()
        (self.root / "Zebra").mkdir()
        names = ["a.sql", "no-extension", ".settings", "你好.txt", "x" * 120 + ".patch", "model.bin"]
        for name in names:
            raw = b"\0\x01\xff"
            self.assertEqual(self.save("Notes/" + name, raw), "")
            self.assertEqual(fs.read(self.root, "Notes\\" + name), raw)
        self.save("00.data", b"")
        self.assertEqual([f["name"] for f in fs.browse(self.root)], ["Notes", "Zebra", "00.data"])
        self.assertEqual(fs.browse(self.root, "Notes", search="SQL"), [
            {"name": "a.sql", "directory": False, "path": "Notes/a.sql", "size": 3}])

    def test_validate_new_is_read_only_and_rechecked_at_commit(self):
        folder = self.root / "sub"
        folder.mkdir()
        self.assertEqual(fs.validate_new(self.root, r"sub\new.abc"), "sub/new.abc")
        self.assertEqual(list(folder.iterdir()), [])
        (folder / "new.abc").write_bytes(b"mine")
        for bad in ("sub/new.abc", "sub/../new", "sub", "sub/NUL", "missing/new.abc", ""):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                fs.validate_new(self.root, bad)
        with self.assertRaises(ValueError):
            self.save("sub/new.abc", b"reviewed")
        self.assertEqual((folder / "new.abc").read_bytes(), b"mine")
        if os.name == "nt":
            with fs._folder(self.root, ["sub"]), self.assertRaises(PermissionError):
                folder.rename(self.root / "swapped")

    def test_pagination_has_lookahead(self):
        for i in range(406):
            (self.root / str(i).zfill(3)).touch()
        first = fs.browse(self.root)
        self.assertEqual(len(first), 401)
        self.assertEqual(first[400]["name"], "400")
        second = fs.browse(self.root, offset=400)
        self.assertEqual([x["name"] for x in second], [str(i) for i in range(400, 406)])
        with self.assertRaises(ValueError):
            fs.browse(self.root, offset=-1)

    def test_oversize_files_only_allow_bounded_previews(self):
        with (self.root / "big.raw").open("wb") as large:
            large.seek(SIZES)
            large.write(b"end")
        size = SIZES + 3
        self.assertEqual(fs.browse(self.root)[0]["size"], size)
        self.assertEqual(fs.preview(self.root, "big.raw", 2, SIZES), (b"en", size))
        self.assertEqual(fs.preview(self.root, "big.raw", offset=SIZES + 1), (b"nd", size))
        self.assertEqual(fs.preview(self.root, "big.raw", offset=size + 1), (b"", size))
        self.assertEqual(fs.preview(self.root, "big.raw", 0), (b"", size))
        for opt in ({"offset": -1}, {"limit": SIZES + 1}, {"limit": -1}):
            with self.assertRaises(ValueError):
                fs.preview(self.root, "big.raw", **opt)
        with self.assertRaises(ValueError):
            fs.read(self.root, "big.raw")
        with self.assertRaises(ValueError):
            self.save("new.raw", bytes(SIZES + 1))

    def test_office_documents_require_valid_zip(self):
        with self.assertRaises(ValueError):
            self.save("broken.docx", b"not a document")
        (self.root / "broken.docx").write_bytes(b"bad")
        with self.assertRaises(ValueError):
            fs.read(self.root, "broken.docx")
        doc = make_file("test.docx", "Document")
        self.save("test.docx", doc)
        self.assertEqual(fs.read(self.root, "test.docx"), doc)

    def test_links_cannot_be_read_edited_or_used_as_parents(self):
        outside = self.base / "Outside"
        outside.mkdir()
        original = outside / "original"
        original.write_bytes(b"original")
        os.link(original, self.root / "hard")
        junction = self.root / "junction"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(outside), str(junction))
        else:
            junction.symlink_to(outside, target_is_directory=True)
        self.assertEqual(fs.browse(self.root), [])
        with self.assertRaises(ValueError):
            fs.directory_root(str(junction))
        with self.assertRaises(ValueError):
            fs.browse(self.root, "junction")
        with self.assertRaises(ValueError):
            self.save("junction/new", b"new")
        self.assertFalse((outside / "new").exists())
        for rel in ("hard", "junction/original"):
            with self.assertRaises(ValueError):
                fs.read(self.root, rel)
            with self.assertRaises(ValueError):
                fs.preview(self.root, rel)
            with self.assertRaises(ValueError):
                self.save(rel, b"edit", sha256(b"original").hexdigest())
        self.assertEqual(original.read_bytes(), b"original")

    def test_exact_backup_no_overwrite_and_stale_edit_rejected(self):
        target = self.root / "work.md"
        original = b"\xef\xbb\xbfOriginal\r\n"
        target.write_bytes(original)
        revision = sha256(original).hexdigest()
        with self.assertRaises(ValueError):
            self.save("work.md", b"no review")
        self.assertEqual(target.read_bytes(), original)
        backup = self.save("work.md", b"edited", revision)
        self.assertEqual((self.backups / backup).read_bytes(), original)
        with self.assertRaises(ValueError):
            self.save("work.md", b"stale", revision)
        self.assertEqual(target.read_bytes(), b"edited")
        self.assertEqual(list(self.root.iterdir()), [target])

    def test_failed_backup_and_mid_save_changes_keep_current_file(self):
        target = self.root / "task"
        target.write_bytes(b"before")
        revision = sha256(b"before").hexdigest()
        with mock.patch.object(fs, "_backup", side_effect=OSError("storage full")):
            with self.assertRaises(ValueError):
                self.save("task", b"after", revision)
        self.assertEqual(target.read_bytes(), b"before")
        with mock.patch.object(fs, "_backup", side_effect=lambda *args: target.write_bytes(b"external")):
            with self.assertRaises(ValueError):
                self.save("task", b"after", revision)
        self.assertEqual(target.read_bytes(), b"external")
        self.assertEqual(list(self.root.iterdir()), [target])

    def test_two_approvals_cannot_both_replace_the_same_revision(self):
        self.save("shared", b"initial")
        revision = sha256(b"initial").hexdigest()
        def approve(value):
            try:
                return self.save("shared", value, revision)
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(approve, [b"one", b"two"]))
        self.assertEqual(results.count(None), 1)
        self.assertEqual(len(list(self.backups.iterdir())), 1)
        self.assertIn(fs.read(self.root, "shared"), [b"one", b"two"])
