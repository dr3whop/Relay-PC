"""Synthetic v1 evaluations only. Do not load a real model or private report."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from model_results import recent


def fixture(text="local", vision="eyes", *, legacy=False):
    header = dict(version=1, phase="preloaded", cold="pending")
    models = {text: {}, vision: {}}
    rows = [header, dict(calculator_declined=True)]
    if legacy:
        header.update(models=models)
    else:
        rows.append(dict(environment={"private": "host-marker"}, models=models))
    for route, cases, repeat in [("direct", ("05", "04"), 0),
                                 ("relay", [f"{i:02d}" for i in range(1, 9)], 0),
                                 *(("relay", ("01", "04", "07"), n) for n in (1, 2, 3))]:
        for case in cases:
            rows.append(dict(route=route, case=case, repeat=repeat, state="done",
                             model=vision if case in ("04", "05") else text,
                             signals_match=case != "06" and not repeat,
                             elapsed_s=10 * int(case) + (9, 3, 1, 2)[repeat],
                             peak_device_mib=9999 if route == "direct" else 100 + int(case),
                             answer="private-marker", question="hidden-marker"))
    rows.append(dict(attempted=8, matched=7, pending=0))
    rows.extend(dict(case=case, warm_completed=3, medians={"elapsed_s": 10 * int(case) + 2})
                for case in ("01", "04", "07"))
    return rows


class ModelResultTests(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.models = ["local", "eyes"]

    def save(self, rows, day=1):
        path = self.folder / f"evaluation-202603{day:02d}T120000123456Z.jsonl"
        path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        return path

    def test_only_aggregate_relay_fields_returned(self):
        self.save(fixture())
        self.assertEqual(recent(self.folder, self.models), [
            dict(text="local", vision="eyes", matched=7, peak=108, date="2026-03-01",
                 medians={"01": 12.0, "04": 42.0, "07": 72.0})])
        self.assertEqual(recent(self.folder, ["local", "Eyes"]), [])
        self.assertEqual(recent(self.folder, []), [])

    def test_latest_complete_per_pair_including_older_layout(self):
        self.save(fixture(), 1)
        self.save(fixture()[:-1], 5)
        self.save(fixture(legacy=True), 3)
        rows = fixture(vision="local")
        for trial in rows:
            if "route" in trial:
                trial["peak_device_mib"] = None
        self.save(rows, 4)
        result = recent(self.folder, self.models)
        self.assertEqual([(r["vision"], r["date"], r["peak"]) for r in result],
                         [("local", "2026-03-04", None), ("eyes", "2026-03-03", 108)])

    def test_incomplete_duplicate_mixed_and_invalid_measurements_ignored(self):
        for index, changes in [(0, {"phase": "cold"}), (1, {"calculator_declined": False}),
                               (5, {"case": "02"}), (5, {"model": "eyes"}), (5, {"signals_match": 1}),
                               (6, {"state": "pending"}), (-5, {"repeat": 2}), (-5, {"state": "failed"}),
                               (-5, {"elapsed_s": True}), (-5, {"elapsed_s": float("nan")}),
                               (-5, {"elapsed_s": 3601}), (-5, {"peak_device_mib": -1}),
                               (-4, {"matched": 8}), (-3, {"warm_completed": 2}),
                               (-1, {"medians": {"elapsed_s": 999}})]:
            with self.subTest(index=index, changes=changes):
                rows = fixture()
                rows[index].update(changes)
                self.save(rows)
                self.assertEqual(recent(self.folder, self.models), [])

    def test_unrelated_malformed_oversized_and_invalid_date_are_ignored(self):
        self.save(fixture(), 32)
        self.save(fixture(), 2).rename(self.folder / "evaluation-other.jsonl")
        self.save(fixture(), 3).write_bytes(b"{\xff\n" * 26)
        path = self.save(fixture(), 4)
        path.write_text(path.read_text().replace('"version": 1', '"version": 0, "version": 1'))
        rows = fixture()
        rows[5]["answer"] = "x" * 262144
        self.save(rows, 5)
        self.assertEqual(recent(self.folder, self.models), [])
        self.assertEqual(recent(self.folder / "missing", self.models), [])

    def test_links_skipped_and_scan_bounded(self):
        original = self.save(fixture(), 1)
        # Mock resolution and link type so Windows does not require symlink privileges.
        with mock.patch.object(Path, "resolve", return_value=self.folder / "other"):
            self.assertEqual(recent(self.folder, self.models), [])
        with mock.patch.object(Path, "lstat", return_value=mock.Mock(st_mode=0o120777)):
            self.assertEqual(recent(self.folder, self.models), [])
        with mock.patch("model_results.monotonic", side_effect=[0, 1]):
            self.assertEqual(recent(self.folder, self.models), [])
        self.assertTrue(original.exists())
