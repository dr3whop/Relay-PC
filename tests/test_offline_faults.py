"""Use fake files and the real launcher. No packages or model data are required."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from tools import offline_assets as assets
from tools import offline_faults as faults


class OfflineFaultTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root)))
        self.kit = self.root / "synthetic kit"
        self.kit.mkdir()
        self.wheels = self.kit / "wheelhouse"
        self.wheels.mkdir()
        lock = []
        for line in assets.REQUIREMENTS.read_text("utf-8-sig").splitlines():
            line = line.partition("#")[0].strip()
            if line:
                name, version, _ = assets._DIRECT.fullmatch(line).groups()
                wheel = self.wheels / f"{name.replace('-', '_')}-{version}-py3-none-any.whl"
                wheel.write_bytes(b"synthetic test wheel")
                lock.append(f"{name}=={version} --hash=sha256:{assets._digest(wheel)}")
        (self.kit / assets.LOCK).write_text("\n".join(lock), encoding="utf-8")
        records = {}
        for key in ("license", "runtime", "base", "projection"):
            asset = self.kit / (key + ".bin")
            asset.write_bytes(key.encode())
            records[key] = dict(path=asset.name, sha256=assets._digest(asset))
        records["base"].update(kind="weights", model_id="test")
        records["projection"].update(kind="projector", model_id="test")
        self.metadata = self.kit / "manifest.json"
        self.manifest = dict(schema=1, platform=assets.PLATFORM, python=assets.PYTHON, runtime_version="1",
                             requirements_sha256=assets._digest(assets.REQUIREMENTS),
                             lock_sha256=assets._digest(self.kit / assets.LOCK), assets=records,
                             models={"chat":dict(id="test", weights="base"),
                                     "vision":dict(id="test", weights="base", projector="projection")})
        self.metadata.write_text(json.dumps(self.manifest), encoding="utf-8")

    def snapshot(self):
        return {p.relative_to(self.root): hashlib.sha256(p.read_bytes()).digest()
                for p in self.root.rglob("*") if p.is_file()}

    def test_launch_both_faults_without_changing_a_self_contained_kit(self):
        before = self.snapshot()
        result = faults.rehearse(self.kit)
        self.assertEqual(result, {"missing_wheel":True, "missing_projector":True, "source_verified":True})
        self.assertEqual(self.snapshot(), before)

    def test_shared_projector_stays_in_place_and_keeps_its_hash(self):
        models = self.root / ".lmstudio" / "models"
        models.mkdir(parents=True)
        (self.kit / "projection.bin").rename(models / "projection.bin")
        self.manifest["assets"]["projection"]["location"] = "models"
        self.metadata.write_text(json.dumps(self.manifest), encoding="utf-8")
        before = self.snapshot()
        original = faults._launch
        calls = []

        def observe(app, copy, missing):
            calls.append(missing)
            self.assertNotEqual(copy, self.kit)
            projected = json.loads((copy / "manifest.json").read_text("utf-8"))
            self.assertEqual(projected["assets"]["projection"]["sha256"], assets._digest(models / "projection.bin"))
            self.assertEqual(assets.check_bundle(copy).missing, [missing])
            original(app, copy, missing)

        with mock.patch.object(faults, "_launch", side_effect=observe):
            faults.rehearse(self.kit)
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0].startswith("wheel "))
        self.assertEqual(calls[1], "projection")
        self.assertEqual(self.snapshot(), before)

    def test_bad_original_never_starts_the_rehearsal(self):
        (self.kit / "projection.bin").write_bytes(b"changed")
        with mock.patch.object(subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "Invalid projection"):
                faults.rehearse(self.kit)
            run.assert_not_called()

    def test_error_for_another_reason_never_counts_as_success(self):
        def wrong_error(*args, **kwargs):
            (kwargs["cwd"] / "tools" / "audit.txt").write_text("armed", encoding="ascii")
            return subprocess.CompletedProcess([], 1, "", "Offline setup stopped. Missing something else\n")
        with mock.patch.object(subprocess, "run", side_effect=wrong_error):
            with self.assertRaisesRegex(ValueError, "exactly"):
                faults.rehearse(self.kit)

    def test_guard_rejects_process_and_socket_attempts_in_disposable_launcher(self):
        for attempt in ("import socket; socket.socket()",
                        "import subprocess; subprocess.run([sys.executable, '-V'])"):
            with self.subTest(attempt=attempt), mock.patch.object(faults, "_PROBE", faults._PROBE + attempt):
                with self.assertRaisesRegex(ValueError, "network or process action"):
                    faults.rehearse(self.kit)
