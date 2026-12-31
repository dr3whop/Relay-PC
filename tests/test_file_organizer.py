import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from file_organizer import (
    _move_file,
    plan_folder_organization,
    preview_duplicate_cleanup,
    requested_size_threshold,
    scan_directory_health,
    undo_folder_organization,
)


class FileOrganizerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def write(self, relative_path, content=b"data"):
        path = self.root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def directory_link(self, link, target):
        if os.name == "nt":
            result = subprocess.run(
                ["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
                capture_output=True, check=False,
            )
            if result.returncode:
                self.skipTest("Could not create a test junction")
        else:
            link.symlink_to(target, target_is_directory=True)
        self.addCleanup(lambda: link.rmdir() if os.name == "nt" else link.unlink())

    def test_recursive_scan_uses_content_and_thresholds(self):
        first = self.write("report.txt", b"123456")
        duplicate = self.write("nested/copy.pdf", b"123456")
        different = self.write("nested/different.txt", b"654321")
        self.write("small.txt", b"7")
        timestamp = int(time.time()) - 10 * 86400
        os.utime(first, (timestamp, timestamp))
        os.utime(different, (timestamp + 1, timestamp + 1))

        with patch("file_organizer.time.time", return_value=timestamp + 5 * 86400):
            report = scan_directory_health(self.root, large_bytes=6, stale_days=5)

        self.assertEqual({str(first), str(duplicate), str(different)},
                         {entry["path"] for entry in report["large_files"]})
        self.assertEqual([], report["stale_files"])
        with patch("file_organizer.time.time", return_value=timestamp + 5 * 86400 + 0.5):
            report = scan_directory_health(self.root, large_bytes=6, stale_days=5)
        self.assertEqual([str(first)], [entry["path"] for entry in report["stale_files"]])
        self.assertEqual(
            [{"sha256": hashlib.sha256(b"123456").hexdigest(), "size_bytes": 6,
              "paths": sorted([str(first), str(duplicate)])}],
            report["duplicate_groups"],
        )
        self.assertEqual([], report["errors"])

    def test_scan_reports_hash_failures_and_continues(self):
        first = self.write("a.txt", b"one")
        second = self.write("b.txt", b"one")
        third = self.write("c.txt", b"one")
        digest = hashlib.sha256(b"one").hexdigest()
        with patch("file_organizer._sha256", side_effect=[PermissionError("Denied"), digest, digest]):
            report = scan_directory_health(self.root)
        self.assertEqual([{"path": str(first), "error": "Denied"}], report["errors"])
        self.assertEqual([str(second), str(third)], report["duplicate_groups"][0]["paths"])

    def test_requested_size_preserves_units_and_boundary(self):
        self.assertEqual(1048576, requested_size_threshold("at least 1 MiB"))
        self.assertEqual(1048577, requested_size_threshold("larger than 1 MiB"))
        self.assertEqual(1500000, requested_size_threshold("files at least 1.5 MB"))
        self.assertIsNone(requested_size_threshold("find duplicates"))
        for request in ("under 1 MiB", "between 1 and 2 MiB and 300 bytes", "at least -2 KiB"):
            with self.subTest(request=request), self.assertRaises(ValueError):
                requested_size_threshold(request)

    def test_duplicate_preview_keeps_named_original_even_if_it_sorts_last(self):
        original = self.write("z original.txt", b"keep")
        copy = self.write("a copy.txt", b"keep")
        distinct = self.write("different.txt", b"else")
        large = self.write("large.bin", b"x" * 20)
        nested = self.write("nested/ignored.txt", b"keep")
        result = preview_duplicate_cleanup(self.root, original.name)
        self.assertEqual(str(original), result["keep_file"])
        self.assertEqual([{"path": str(copy), "size_bytes": 4}], result["duplicate_candidates"])
        self.assertEqual(4, result["potential_reclaim_bytes"])
        self.assertEqual({"path": str(large), "size_bytes": 20}, result["largest_other_file"])
        self.assertTrue(result["dry_run"])
        self.assertFalse(result["moves"] or result["completed_moves"] or result["errors"])
        self.assertEqual(b"keep", original.read_bytes())
        self.assertEqual(b"keep", copy.read_bytes())
        self.assertEqual(b"else", distinct.read_bytes())
        self.assertEqual(b"keep", nested.read_bytes())
        self.assertFalse((self.root / "Documents").exists())

    def test_scan_validates_arguments(self):
        with self.assertRaises(ValueError):
            scan_directory_health(self.root, large_bytes=-1)
        with self.assertRaises(ValueError):
            scan_directory_health(self.root, stale_days=float("nan"))
        with self.assertRaises(FileNotFoundError):
            scan_directory_health(self.root / "missing")
        with self.assertRaises(ValueError):
            scan_directory_health(self.write("file.txt"))

    def test_default_preview_and_apply_with_json_round_trip_undo(self):
        image = self.write("Photo.JPG", b"picture")
        document = self.write("notes.txt", b"notes")
        self.write(".hidden.txt")
        self.write("subfolder/existing.txt")
        self.write("unrecognized.exe")
        self.write("copy.zip", b"notes")
        preview = plan_folder_organization(self.root)

        self.assertTrue(preview["dry_run"])
        self.assertEqual([], preview["completed_moves"])
        self.assertEqual([], preview["errors"])
        self.assertEqual({"Photo.JPG", "notes.txt", "copy.zip"},
                         {Path(move["source"]).name for move in preview["moves"]})
        self.assertTrue(image.is_file())
        self.assertTrue(document.is_file())
        self.assertFalse((self.root / "Images").exists())
        with self.assertRaises(TypeError):
            plan_folder_organization(self.root, apply="false")

        receipt = plan_folder_organization(self.root, apply=True)
        self.assertFalse(receipt["dry_run"])
        self.assertEqual(preview["moves"], receipt["completed_moves"])
        self.assertEqual(b"picture", (self.root / "Images" / image.name).read_bytes())
        self.assertEqual(b"notes", (self.root / "Documents" / document.name).read_bytes())
        self.assertEqual([], plan_folder_organization(self.root)["moves"])
        self.assertTrue((self.root / "subfolder" / "existing.txt").is_file())

        undone = undo_folder_organization(json.loads(json.dumps(receipt)))
        self.assertEqual([], undone["errors"])
        self.assertEqual(3, len(undone["restored_files"]))
        self.assertEqual(b"picture", image.read_bytes())
        self.assertEqual(b"notes", document.read_bytes())
        self.assertFalse((self.root / "Images" / image.name).exists())

    def test_apply_preserves_preexisting_destination(self):
        original = self.write("notes.txt", b"original")
        occupied = self.write("Documents/notes.txt", b"occupied")
        receipt = plan_folder_organization(self.root, apply=True)
        self.assertEqual([], receipt["completed_moves"])
        self.assertEqual(str(original), receipt["skipped"][0]["path"])
        self.assertEqual(b"original", original.read_bytes())
        self.assertEqual(b"occupied", occupied.read_bytes())

    def test_apply_never_replaces_destination_created_after_preview(self):
        original = self.write("notes.txt", b"original")
        occupied = self.root / "Documents" / "notes.txt"
        def occupy_then_move(source, destination, identity):
            destination.write_bytes(b"arrived")
            _move_file(source, destination, identity)

        with patch("file_organizer._move_file", side_effect=occupy_then_move):
            receipt = plan_folder_organization(self.root, apply=True)
        self.assertEqual([], receipt["completed_moves"])
        self.assertEqual(1, len(receipt["errors"]))
        self.assertEqual(b"original", original.read_bytes())
        self.assertEqual(b"arrived", occupied.read_bytes())

    def test_partial_failure_records_completed_files_for_undo(self):
        first = self.write("first.txt")
        blocked = self.write("second.mp3")
        self.write("Audio", b"occupied")
        result = plan_folder_organization(self.root, apply=True)
        self.assertEqual([str(first)], [move["source"] for move in result["completed_moves"]])
        self.assertEqual([str(blocked)], [entry["path"] for entry in result["errors"]])
        self.assertEqual([str(first)], undo_folder_organization(result)["restored_files"])
        self.assertTrue(blocked.is_file())

    def test_undo_checks_destination_and_rejects_modified_files(self):
        original = self.write("notes.txt", b"original")
        receipt = plan_folder_organization(self.root, apply=True)
        moved = self.root / "Documents" / "notes.txt"
        original.write_bytes(b"new")
        self.assertEqual(1, len(undo_folder_organization(receipt)["errors"]))
        self.assertEqual(b"new", original.read_bytes())
        original.unlink()
        moved.write_bytes(b"modified file")
        self.assertEqual(1, len(undo_folder_organization(receipt)["errors"]))
        self.assertFalse(original.exists())
        self.assertEqual(b"modified file", moved.read_bytes())

    def test_rejects_system_roots_and_repository_descendants(self):
        source = self.write("input.txt")
        self.write("repo/.git", b"gitdir: elsewhere")
        self.write("repo/nested/input.txt")
        for protected in (Path(self.root.anchor), Path.home(), self.root / "repo",
                          self.root / "repo" / "nested"):
            with self.subTest(protected=protected):
                with self.assertRaises(ValueError):
                    plan_folder_organization(protected, apply=True)
        system = Path(os.environ["SystemRoot"]) if os.name == "nt" else Path("/usr")
        with self.assertRaises(ValueError):
            plan_folder_organization(system, apply=True)
        self.write("Documents/.git", b"gitdir: elsewhere")
        receipt = plan_folder_organization(self.root, apply=True)
        self.assertEqual([], receipt["completed_moves"])
        self.assertEqual(1, len(receipt["errors"]))
        self.assertTrue(source.is_file())

    def test_links_and_junctions_are_neither_traversed_nor_used_as_destinations(self):
        source = self.write("notes.txt")
        with tempfile.TemporaryDirectory() as other:
            outside = Path(other)
            (outside / "duplicate.txt").write_bytes(source.read_bytes())
            category = self.root / "Documents"
            self.directory_link(category, outside)
            result = scan_directory_health(self.root)
            self.assertEqual([], result["duplicate_groups"])
            with self.assertRaises(ValueError):
                scan_directory_health(category)
            with self.assertRaises(ValueError):
                plan_folder_organization(category, apply=True)
            receipt = plan_folder_organization(self.root, apply=True)
            self.assertEqual([], receipt["completed_moves"])
            self.assertEqual(1, len(receipt["errors"]))
            self.assertTrue(source.is_file())
            self.assertFalse((outside / source.name).exists())


if __name__ == "__main__":
    unittest.main()
