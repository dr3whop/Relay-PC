"""Offline setup checks using only temporary synthetic kit data. No real installer."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

import bootstrap
from tools import offline_assets as assets


class KitTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temp)
        self.bundle = self.root / "test kit"
        self.wheels = self.bundle / "wheelhouse"
        self.wheels.mkdir(parents=True)
        self.wheel = self.wheels / "fake_lib-1.2.3-py3-none-any.whl"
        self.wheel.write_bytes(b"synthetic wheel, never installed")
        self.requirements = self.root / "requirements.txt"
        self.requirements.write_bytes(b"fake-lib>=1.2,<2\n")
        self.meta = dict(schema=1, python=assets.PYTHON, platform=assets.PLATFORM,
                         runtime_version="1.0", requirements_sha256=assets._digest(self.requirements),
                         models={"chat": {"id":"local", "weights":"base"},
                                 "vision":{"id":"local", "weights":"base", "projector":"mmproj"}},
                         assets={})
        for key in ("runtime", "base", "mmproj", "license", "voice"):
            file = self.bundle / (key + ".bin")
            file.write_bytes(key.encode())
            self.meta["assets"][key] = dict(path=file.name, sha256=assets._digest(file))
        self.meta["assets"]["base"].update(kind="weights", model_id="local")
        self.meta["assets"]["mmproj"].update(kind="projector", model_id="local")
        self.lock = f"# synthetic test\nfake-lib==1.2.3 \\\n    --hash=sha256:{assets._digest(self.wheel)}\n"
        self.save()
        self.enterContext(mock.patch.object(bootstrap, "ROOT", self.root))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(mock.patch("socket.socket.connect", side_effect=AssertionError("Network access")))

    def save(self):
        raw = self.lock.encode()
        self.meta["lock_sha256"] = hashlib.sha256(raw).hexdigest()
        (self.bundle / assets.LOCK).write_bytes(raw)
        (self.bundle / "manifest.json").write_text(json.dumps(self.meta), encoding="utf-8")

    def check(self):
        return assets.check_bundle(self.bundle, requirements=self.requirements)

    def test_valid_bundle_uses_one_model_for_both_roles(self):
        inventory = self.check()
        self.assertTrue(inventory.ready, inventory.report())
        self.assertEqual(inventory.pins, {"fake-lib":"1.2.3"})
        self.assertEqual(set(inventory.known), {"wheel fake-lib", *self.meta["assets"]})
        self.assertEqual(inventory.install_lines, [f"fake-lib==1.2.3 --hash=sha256:{assets._digest(self.wheel)}"])

    def test_missing_wheel_and_projector_are_distinct(self):
        self.wheel.unlink()
        self.assertEqual(self.check().missing, ["wheel fake-lib"])
        self.wheel.write_bytes(b"synthetic wheel, never installed")
        (self.bundle / "mmproj.bin").unlink()
        self.assertEqual(self.check().missing, ["mmproj"])

    def test_wrong_role_stale_interpreter_and_runtime_are_rejected(self):
        self.meta["models"]["vision"]["projector"] = "base"
        self.meta.update(platform="wrong", python="0.0.1", runtime_version="")
        self.save()
        result = self.check()
        self.assertFalse(result.ready)
        self.assertIn("runtime", result.invalid)
        self.assertIn("vision projector", result.mismatches)
        self.assertEqual(len(result.mismatches), 3)

    def test_wrong_architecture_and_out_of_range_pin_are_rejected(self):
        self.requirements.write_bytes(b"fake-lib>=2.0,<3\n")
        self.meta["requirements_sha256"] = assets._digest(self.requirements)
        self.save()
        self.wheel.rename(self.wheels / "fake_lib-1.2.3-py3-none-wrong_platform.whl")
        self.assertCountEqual(self.check().mismatches, ["pin fake-lib", "wheel fake-lib"])

    def test_reviewed_web_refresh_does_not_approve_changed_weights(self):
        folder=self.root / "web"
        folder.mkdir()
        app=folder / "app.js"
        app.write_bytes(b"version one")
        self.meta["assets"]["web-app.js"]=dict(location="web",path="app.js",sha256=assets._digest(app))
        self.save()
        with mock.patch.object(assets,"REQUIREMENTS",self.requirements):
            app.write_bytes(b"version two")
            self.assertFalse(self.check().ready)
            self.assertEqual(assets.refresh_web(self.bundle,requirements=self.requirements),["app.js"])
            self.assertTrue(self.check().ready)
            manifest=self.bundle / "manifest.json"
            previous=manifest.read_bytes()
            app.write_bytes(b"version three")
            (self.bundle / "base.bin").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError,"Invalid base"):
                assets.refresh_web(self.bundle,requirements=self.requirements)
            self.assertEqual(manifest.read_bytes(),previous)

    def web_fixture(self):
        self.enterContext(mock.patch.object(assets, "REQUIREMENTS", self.requirements))
        self.web = self.root / "web"
        self.web.mkdir()
        for name in ("index.html", "app.js", "crop.js", "crop.css", "other.js"):
            (self.web / name).write_bytes(name.encode())
        for name in ("app.js", "index.html"):
            self.meta["assets"]["web-" + name] = dict(
                location="web", path=name, sha256=assets._digest(self.web / name))
        self.save()
        self.manifest = self.bundle / "manifest.json"
        self.before = self.manifest.read_bytes()
        (self.web / "index.html").write_bytes(b"new script links")

    def refresh(self, *names, dry_run=False):
        return assets.refresh_web(self.bundle, requirements=self.requirements,
                                  include_web=names, dry_run=dry_run)

    def test_web_include_repeated_cli_dry_run_then_atomic_update_and_repeat(self):
        self.web_fixture()
        args = ["--refresh-web",str(self.bundle),"--include-web","crop.js","--include-web","crop.css"]
        refresh = assets.refresh_web
        def run(root, **kwargs):
            return refresh(root, requirements=self.requirements, **kwargs)
        with mock.patch.object(assets, "refresh_web", side_effect=run), \
                contextlib.redirect_stdout(io.StringIO()) as messages:
            with mock.patch.object(assets, "NamedTemporaryFile", side_effect=AssertionError("Dry run wrote a file")):
                assets.main([*args,"--dry-run"])
            self.assertIn("Would update web files index.html, crop.js, crop.css", messages.getvalue())
            self.assertEqual(self.manifest.read_bytes(), self.before)
            with mock.patch.object(assets.os, "replace", wraps=os.replace) as replace:
                assets.main(args)
                replace.assert_called_once()
                self.assertEqual(replace.call_args.args[0].parent, self.bundle)
                self.assertEqual(replace.call_args.args[1], self.manifest)
        self.assertTrue(self.check().ready)
        updated = self.manifest.read_bytes()
        records = json.loads(updated)["assets"]
        for name in ("index.html","crop.js","crop.css"):
            self.assertEqual(records["web-" + name],
                             dict(path=name, location="web", sha256=assets._digest(self.web / name)))
        self.assertNotIn("web-other.js", records)
        self.assertEqual(records["base"], self.meta["assets"]["base"])
        with mock.patch.object(assets, "NamedTemporaryFile", side_effect=AssertionError("Unexpected rewrite")):
            self.assertEqual(self.refresh("crop.js","crop.css","crop.js"), [])
            self.assertEqual(self.refresh(), [])
        self.assertEqual(self.manifest.read_bytes(), updated)

    def test_web_include_rejects_traversal_network_paths_reserved_names_and_non_scripts(self):
        self.web_fixture()
        for name in ("../crop.js", "dir/crop.js", r"..\crop.js", r"\\host\file.css", "C:/source.js",
                     "https://example.invalid/asset.js", "NUL.js", ".hidden.js", "photo.svg", "index.html",
                     "crop.js:stream.js", "crop.js.", "x"*122+".js"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.refresh("crop.css",name)
            self.assertEqual(self.manifest.read_bytes(), self.before)

    def test_web_include_never_replaces_a_conflicting_key_or_alias(self):
        self.web_fixture()
        with self.assertRaisesRegex(ValueError,"conflicts"):
            self.refresh("crop.js","Crop.js")
        for record in (self.meta["assets"]["base"],
                       dict(location="web",path="other.js",sha256="old")):
            self.meta["assets"]["web-crop.js"] = record
            self.save()
            before = self.manifest.read_bytes()
            with self.assertRaisesRegex(ValueError,"conflicts"):
                self.refresh("crop.css","crop.js")
            self.assertEqual(before, self.manifest.read_bytes())

    def test_web_include_checks_whole_kit_and_all_requested_files_before_write(self):
        self.web_fixture()
        with self.assertRaises(FileNotFoundError):
            self.refresh("crop.css","missing.js")
        self.assertEqual(self.manifest.read_bytes(), self.before)
        self.wheel.unlink()
        for dry_run in (True,False):
            with self.assertRaisesRegex(ValueError,"Missing wheel"):
                self.refresh("crop.css","crop.js",dry_run=dry_run)
            self.assertEqual(self.manifest.read_bytes(), self.before)

    def test_web_include_does_not_lose_concurrent_manifest_or_source_changes(self):
        self.web_fixture()
        expected = set(self.bundle.iterdir())
        check = assets.check_bundle
        for changed in (self.web / "crop.js",self.manifest):
            def concurrent_edit(*args,**kwargs):
                result = check(*args,**kwargs)
                self.assertTrue(result.ready)
                changed.write_bytes(b"concurrent change")
                return result
            with mock.patch.object(assets, "check_bundle", side_effect=concurrent_edit), \
                    self.assertRaisesRegex(ValueError,"changed during verification"):
                self.refresh("crop.js")
            self.assertEqual(self.manifest.read_bytes(),
                             b"concurrent change" if changed==self.manifest else self.before)
            self.assertEqual(set(self.bundle.iterdir()),expected)

    def test_web_include_write_and_replace_errors_leave_no_partial_manifest(self):
        self.web_fixture()
        expected = set(self.bundle.iterdir())
        for method in ("fsync","replace"):
            with self.subTest(method=method), mock.patch.object(assets.os,method,side_effect=OSError), \
                    self.assertRaises(OSError):
                self.refresh("crop.js")
            self.assertEqual(self.manifest.read_bytes(), self.before)
            self.assertEqual(set(self.bundle.iterdir()), expected)

    def test_new_web_files_follow_disconnected_staging_and_pass_reverification(self):
        from tools import disconnected
        self.web_fixture()
        self.refresh("crop.js","crop.css")
        staged = self.root / "isolated"
        staged.mkdir()
        copy = disconnected._copy
        check = assets.check_bundle
        def copy_fixture(source, name, target):
            # Only the synthetic app's requirements and declared kit assets
            # are needed here. Do not stage actual executable modules.
            if source != self.root or name == "requirements.txt":
                copy(source, name, target)
        def verify(root, **kwargs):
            return check(root, requirements=self.requirements, **kwargs)
        with mock.patch.object(disconnected,"ROOT",self.root), \
                mock.patch.object(disconnected,"_copy",side_effect=copy_fixture), \
                mock.patch.object(assets,"check_bundle",side_effect=verify):
            disconnected._stage(self.bundle, staged)
        self.assertEqual({p.name for p in (staged / "web").iterdir()},
                         {"app.js","index.html","crop.js","crop.css"})
        with mock.patch.object(assets,"REQUIREMENTS",staged / "requirements.txt"):
            result = check(staged / "kit", requirements=assets.REQUIREMENTS)
        self.assertTrue(result.ready,result.report())

    def test_tampered_lock_wheel_and_asset_and_stale_requirements(self):
        (self.bundle / assets.LOCK).write_bytes(b"replacement lock")
        self.assertIn(assets.LOCK, self.check().invalid)
        self.save()
        self.wheel.write_bytes(b"changed")
        (self.bundle / "voice.bin").write_bytes(b"changed")
        self.requirements.write_bytes(b"second-package>=1\n")
        result = self.check()
        self.assertIn("wheel fake-lib", result.invalid)
        self.assertIn("voice", result.invalid)
        self.assertIn("requirements.txt", result.mismatches)
        self.assertIn("pin second-package", result.missing)

    def test_pip_options_urls_duplicates_and_missing_hash_fail_even_if_manifest_updated(self):
        for entry in ("-r other.lock", "--extra-index-url https://example.invalid/",
                      "fake-lib @ https://example.invalid/wheel.whl", "other==3.0", self.lock):
            with self.subTest(entry=entry):
                self.lock += entry + "\n"
                self.save()
                self.assertIn(assets.LOCK, self.check().invalid)
                self.lock = self.lock[:-len(entry)-1]

    def test_paths_cannot_escape_bundle_or_point_to_network(self):
        for relative in ("../requirements.txt", "a/../license.bin", "NUL", r"\\server\file", "C:/asset"):
            with self.subTest(relative=relative):
                self.meta["assets"]["base"]["path"] = relative
                self.save()
                self.assertFalse(self.check().ready)

    def test_kit_failure_or_inventory_only_does_not_invoke_pip_or_fall_back(self):
        checker = assets.check_bundle
        with mock.patch.object(bootstrap.os, "chdir"), mock.patch.dict(
                os.environ, RELAY_BUNDLE=str(self.bundle), RELAY_OFFLINE="1"), \
                mock.patch.object(bootstrap,"online_python") as online, \
                mock.patch.object(bootstrap.subprocess,"run") as run, \
                mock.patch.object(bootstrap.subprocess,"call") as call, \
                mock.patch.object(assets,"check_bundle", side_effect=lambda kit: checker(kit,requirements=self.requirements)):
            self.assertEqual(bootstrap.main(["--check-offline"]), 0)
            self.wheel.unlink()
            with self.assertRaisesRegex(SystemExit, "wheel fake-lib"):
                bootstrap.main([])
            online.assert_not_called()
            run.assert_not_called()
            call.assert_not_called()

    def test_default_private_kit_path_is_only_used_in_offline_mode(self):
        with mock.patch.object(bootstrap.os, "chdir"), \
                mock.patch.dict(os.environ, LOCALAPPDATA=str(self.root),RELAY_OFFLINE="0"), \
                mock.patch.object(bootstrap,"offline_python") as check:
            os.environ.pop("RELAY_BUNDLE",None)
            self.assertEqual(bootstrap.main(["--check-offline"]),0)
            self.assertEqual(check.call_args.args[0],self.root / "RelayDevelopment" / "kit")
            self.assertTrue(check.call_args.kwargs["check_only"])

    def test_pip_uses_only_reviewed_lock_and_wheels_on_fresh_install(self):
        env = bootstrap._offline_environment()
        inventory = self.check()
        def runner(args, **kwargs):
            self.assertTrue(kwargs["check"])
            self.assertIs(kwargs["env"], env)
            if "venv" in args:
                Path(args[-1]).mkdir(parents=True)
            if "install" in args:
                self.assertTrue({"--isolated", "--no-index", "--no-deps", "--no-cache-dir",
                                 "--require-hashes", "--only-binary=:all:"}.issubset(args))
                self.assertEqual(args[args.index("--find-links")+1], str(self.wheels))
                self.assertEqual(Path(args[-1]).read_text().splitlines(), inventory.install_lines)
        with mock.patch.object(assets, "check_bundle", return_value=inventory), \
                mock.patch.object(bootstrap, "_installed", side_effect=[False, True]), \
                mock.patch.object(subprocess, "run", side_effect=runner) as run:
            python = bootstrap.offline_python(self.bundle, env)
        self.assertEqual(run.call_count, 3)
        self.assertEqual(run.call_args.args[0][-1], "check")
        self.assertIn(".venv-offline", python.parts)
        self.assertFalse((self.root / ".venv").exists())

    def test_matching_restart_skips_install_and_checks_actual_versions(self):
        inventory = self.check()
        env = bootstrap._offline_environment()
        python = bootstrap.interpreter(self.root / ".venv-offline" / inventory.fingerprint[:24])
        python.parent.mkdir(parents=True)
        python.touch()
        installed = json.dumps([True, assets.PYTHON, assets.PLATFORM, [["fake_lib", "1.2.3"]]])
        with mock.patch.object(assets, "check_bundle", return_value=inventory), \
                mock.patch.object(subprocess, "check_output", return_value=installed), \
                mock.patch.object(subprocess, "run") as run:
            self.assertEqual(bootstrap.offline_python(self.bundle,env), python)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[0][-1], "check")
            self.assertFalse(bootstrap._installed(python, {"fake-lib":"2.0.0"},env))

    def test_pip_error_never_runs_online_or_starts_relay(self):
        inventory = self.check()
        with mock.patch.object(bootstrap.os, "chdir"), \
                mock.patch.dict(os.environ, RELAY_BUNDLE=str(self.bundle), PIP_INDEX_URL="https://example.invalid"), \
                mock.patch.object(assets, "check_bundle", return_value=inventory), \
                mock.patch.object(bootstrap,"online_python") as online, \
                mock.patch.object(bootstrap,"_installed", return_value=False), \
                mock.patch.object(subprocess,"run", side_effect=subprocess.CalledProcessError(1, "pip")), \
                mock.patch.object(subprocess,"call") as call:
            python = bootstrap.interpreter(self.root / ".venv-offline" / inventory.fingerprint[:24])
            python.parent.mkdir(parents=True)
            python.touch()
            env = bootstrap._offline_environment()
            self.assertNotIn("PIP_INDEX_URL", env)
            self.assertEqual(env["PIP_CONFIG_FILE"], os.devnull)
            self.assertEqual(env["RELAY_OFFLINE"], "1")
            with self.assertRaisesRegex(SystemExit, "Offline setup stopped"):
                bootstrap.main(["--offline"])
            online.assert_not_called()
            call.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Requires the Windows batch launcher")
    def test_windows_launcher_stops_on_missing_kit(self):
        env = dict(os.environ, RELAY_BUNDLE=str(self.bundle / "absent"),
                   RELAY_PYTHON=bootstrap.sys.executable)
        # These calls must never launch a real app. Inventory-only mode
        # always exits before setup, even if given an intact bundle.
        launch = Path(__file__).resolve().parents[1] / "Start.cmd"
        run = subprocess.run([str(launch), "--check-offline"], env=env, capture_output=True,
                             timeout=15, text=True)
        self.assertEqual(run.returncode, 1)
        self.assertIn("Missing manifest.json", run.stderr)

    @unittest.skipUnless(os.name == "nt", "Requires the Windows batch launcher")
    def test_windows_inventory_only_accepts_complete_synthetic_kit(self):
        self.meta["requirements_sha256"] = assets._digest(assets.REQUIREMENTS)
        for line in assets.REQUIREMENTS.read_text("utf-8-sig").splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            name, version, _ = assets._DIRECT.fullmatch(line).groups()
            item = self.wheels / f"{name.replace('-', '_')}-{version}-py3-none-any.whl"
            item.write_bytes(b"inventory only")
            self.lock += f"{name}=={version} --hash=sha256:{assets._digest(item)}\n"
        self.save()
        env = dict(os.environ, RELAY_BUNDLE=str(self.bundle), RELAY_PYTHON=bootstrap.sys.executable)
        launch = Path(__file__).resolve().parents[1] / "Start.cmd"
        run = subprocess.run([str(launch), "--check-offline"], env=env, capture_output=True,
                             timeout=15, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("checksums verified", run.stdout)

    def test_existing_online_marker_is_preserved(self):
        folder = self.root / ".venv"
        python = bootstrap.interpreter(folder)
        python.parent.mkdir(parents=True)
        python.touch()
        marker = folder / "relay-dependencies.txt"
        marker.write_text(assets._digest(self.requirements))
        with mock.patch.object(subprocess,"run") as run:
            self.assertEqual(bootstrap.online_python(),python)
            run.assert_not_called()
