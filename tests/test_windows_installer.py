"""Installer manifest checks and an opt-in real Windows install/uninstall smoke."""
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from unittest import TestCase, mock
from urllib.request import ProxyHandler, build_opener
from zipfile import ZipFile, ZipInfo

import bootstrap
from scripts import build_windows_installer as installer


def archive(extra=(), *, omit=()):
    raw = BytesIO()
    with ZipFile(raw, "w") as zipfile:
        for name in sorted((installer.REQUIRED | {installer.RECIPE}) - set(omit)):
            zipfile.writestr(name, f"fixture {name}")
        for name, data in extra:
            zipfile.writestr(name, data)
    return raw.getvalue()


class WindowsInstallerTests(TestCase):
    def test_runtime_manifest_keeps_required_launchers_and_excludes_unreviewed_output(self):
        included = ("web/app.js", "docs/samples/print-log.xlsx", "noca_win/worker.cs")
        excluded = (".git/config", ".venv/Scripts/python.exe", "win-build.exe", "dist/Relay-Setup.exe",
                    "build/test.py", "tools/check.whl", "tools/installer-runtime/local.py", "local-reports/report.md", "private.db", "web/.env",
                    "web/secrets/debug.js", "docs/STATUS.md", "docs/RELEASE_CANDIDATE.md",
                    ".github/workflows/windows-installer.yml", "tests/test_windows_installer.py")
        extension = [(name, b"fixture") for name in included + excluded]
        with TemporaryDirectory() as stage:
            folder = Path(stage)
            manifest = installer.stage_archive(archive(extension), folder)
            self.assertTrue(installer.REQUIRED <= manifest["files"].keys())
            self.assertTrue(set(included) <= manifest["files"].keys())
            self.assertTrue(set(excluded).isdisjoint(manifest["files"]))
            self.assertTrue((folder / "payload" / "Phone.cmd").is_file())
            self.assertTrue((folder / installer.RECIPE).is_file())
            self.assertEqual(manifest["files"]["web/app.js"], sha256(b"fixture").hexdigest())

    def test_runtime_path_rejects_traversal_absolute_paths_and_windows_reserved_characters(self):
        for name in ("../app.py", "/relay.py", "web/../README.md", "web//app.js",
                     "web/app.js:secrets", "C:/Windows/app.py", "web/payload\\escape.js",
                     "web/{app}/setup.js", "web/a\nb.js"):
            with self.subTest(name=name):
                self.assertFalse(installer.runtime_path(name))

    def test_archive_rejects_symlinks_and_case_insensitive_duplicates(self):
        link = ZipInfo("web/decoy.js")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for items in ([(link, "/outside")], [("web/FILE.js", b"a"), ("web/file.js", b"b")]):
            with self.subTest(items=items), self.assertRaisesRegex(ValueError, "Non-regular or duplicate"):
                installer.stage_archive(archive(items))

    def test_required_file_cannot_disappear_silently(self):
        with self.assertRaisesRegex(ValueError, "Phone.cmd"):
            installer.stage_archive(archive(omit=("Phone.cmd",)))

    def test_archive_uses_lf_even_when_the_checkout_enables_autocrlf(self):
        environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        with TemporaryDirectory() as directory, mock.patch.dict(os.environ, environment, clear=True):
            root = Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "config", "core.autocrlf", "true"], cwd=root, check=True)
            (root / "Start.cmd").write_bytes(b"@echo off\n")
            subprocess.run(["git", "-c", "core.autocrlf=false", "add", "--", "Start.cmd"],
                           cwd=root, check=True)
            subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "user.name=Relay fixture",
                            "-c", "user.email=fixture@example.invalid",
                            "commit", "-qm", "Fixture"], cwd=root, check=True)
            self.assertEqual((root / "Start.cmd").read_bytes(), b"@echo off\n")
            with ZipFile(BytesIO(installer.reviewed_archive("HEAD", root))) as archive_file:
                self.assertEqual(archive_file.read("Start.cmd"), b"@echo off\n")

    def test_builder_runs_inno_and_writes_checksum_and_payload_manifest(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            compiler = root / "ISCC.exe"
            compiler.touch()
            image = b"MZ" + b"\0" * 100_000

            def compile_inno(command, *, cwd, check):
                self.assertTrue(Path(command[0]).samefile(compiler))
                self.assertTrue((cwd / "payload" / "Start Relay.cmd").is_file())
                self.assertIn(f"/DRelayVersion={installer.VERSION}", command)
                self.assertNotIn("dist", cwd.parts)
                (cwd / installer.ASSET).write_bytes(image)

            with (mock.patch.object(installer, "IS_WINDOWS", True),
                  mock.patch.object(installer, "reviewed_archive", return_value=archive()),
                  mock.patch.object(installer.subprocess, "run", side_effect=compile_inno)):
                output = root / "dist"
                result, digest = installer.build("HEAD", compiler, output, root=root)
            self.assertEqual(result.read_bytes(), image)
            self.assertEqual(digest, sha256(image).hexdigest())
            self.assertEqual((output / f"{installer.ASSET}.sha256").read_text(),
                             f"{digest}  {installer.ASSET}\n")
            self.assertTrue((output / installer.MANIFEST).is_file())


    def test_pinned_runtime_download_validates_ranges_and_the_final_checksum(self):
        raw = b"AB" * (512 * 1024) + b"tail"

        class Response(BytesIO):
            status = 206

        def urlopen(request, timeout):
            start, end = map(int, request.headers["Range"].removeprefix("bytes=").split("-"))
            response = Response(raw[start:end+1])
            response.headers = {"Content-Range": f"bytes {start}-{end}/{len(raw)}"}
            return response

        with (mock.patch.object(installer, "PYTHON_BYTES", len(raw)),
              mock.patch.object(installer, "PYTHON_SHA256", sha256(raw).hexdigest()),
              mock.patch.object(installer, "urlopen", side_effect=urlopen)):
            self.assertEqual(installer._download_python(), raw)

    def test_offline_payload_rejects_traversal_and_missing_wheels(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            cache = root / "cache"
            cache.mkdir()
            archive_file = cache / installer.PYTHON_ZIP
            with ZipFile(archive_file, "w") as archive:
                archive.writestr("../escaped.exe", b"bad")
            with mock.patch.object(installer, "PYTHON_SHA256", sha256(archive_file.read_bytes()).hexdigest()):
                with self.assertRaisesRegex(ValueError, "invalid entry"):
                    installer.stage_offline(cache, root / "unsafe")
            with ZipFile(archive_file, "w") as archive:
                archive.writestr("python.exe", b"runtime")
            with mock.patch.object(installer, "PYTHON_SHA256", sha256(archive_file.read_bytes()).hexdigest()):
                with self.assertRaisesRegex(ValueError, "wheel cache"):
                    installer.stage_offline(cache, root / "missing")

    def test_offline_payload_has_verified_runtime_and_only_wheels(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            cache = root / "cache"
            wheels = cache / "wheels"
            wheels.mkdir(parents=True)
            archive_file = cache / installer.PYTHON_ZIP
            with ZipFile(archive_file, "w") as archive:
                archive.writestr("python.exe", b"MZ runtime fixture")
            wheel = "fixture-1.0-py3-none-any.whl"
            (wheels / wheel).write_bytes(b"wheel data")
            with self.assertRaisesRegex(ValueError, "checksum"):
                installer.stage_offline(cache, root / "wrong-hash")
            with mock.patch.object(installer, "PYTHON_SHA256", sha256(archive_file.read_bytes()).hexdigest()):
                metrics = installer.stage_offline(cache, root / "stage")
                self.assertEqual(metrics["wheels"], {wheel: sha256(b"wheel data").hexdigest()})
                self.assertTrue((root / "stage" / "payload" / "installer-runtime" / "python.exe").is_file())
                (wheels / "secrets.txt").write_text("Excluded fixture", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "regular Python wheels"):
                    installer.stage_offline(cache, root / "untrusted")

    def test_offline_bootstrap_installs_only_from_verified_local_wheels(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            wheelhouse = root / "installer-wheels"
            wheelhouse.mkdir()
            (root / "requirements.txt").write_text("fixture>=1", encoding="utf-8")
            python = bootstrap.interpreter(root / ".venv")
            python.parent.mkdir(parents=True)
            python.touch()
            with (mock.patch.object(bootstrap, "ROOT", root), mock.patch.object(bootstrap.subprocess, "run") as run,
                  mock.patch.object(bootstrap, "_repair_windows_whisper")):
                self.assertEqual(bootstrap.online_python(wheelhouse=wheelhouse), python)
            run.assert_called_once()
            command = run.call_args.args[0]
            self.assertIn("--no-index", command)
            self.assertEqual(command[command.index("--find-links")+1], str(wheelhouse))
            self.assertTrue((root / ".venv" / "relay-dependencies.txt").is_file())


SMOKE_SERVER = """
import os, socket, sys
from pathlib import Path
import relay, uvicorn
with socket.socket() as listener:
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]
    relay.PORT = port
    relay.LOCAL = f"http://127.0.0.1:{port}"
    core = relay.Relay(Path(sys.argv[1]) / "private-profile")
    try:
        (Path(sys.argv[1]) / "port.txt").write_text(str(port), encoding="ascii")
        uvicorn.Server(uvicorn.Config(relay.make_app(core), access_log=False,
                                      log_level="warning")).run(sockets=[listener])
    finally:
        core.close()
"""
SHORTCUTS = {
    "Relay": "Start Relay.cmd",
    "Start Relay with Qwen": "Start with Qwen.cmd",
    "Pair Phone": "Phone.cmd",
}


def _check_shortcuts(app, env):
    script = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$links=New-Object -ComObject WScript.Shell
$rows=foreach($where in @('Desktop','Start Menu')){
  foreach($key in @('Relay','Start Relay with Qwen','Pair Phone')){
    $path=Join-Path $env:RELAY_SMOKE_APP "InstallerSmoke\$where\$key.lnk"
    if (!(Test-Path -LiteralPath $path -PathType Leaf)){throw "Missing shortcut: $key"}
    $link=$links.CreateShortcut($path)
    [pscustomobject]@{name=$key; target=$link.TargetPath; directory=$link.WorkingDirectory}
  }
}
ConvertTo-Json -Compress -InputObject @($rows)
"""
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
                            env=env | {"RELAY_SMOKE_APP": str(app)}, capture_output=True, timeout=30,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError("Could not inspect the installed shortcuts. " +
                           result.stderr.decode("utf-8", "replace").strip())
    rows = json.loads(result.stdout)
    if len(rows) != 6:
        raise RuntimeError("The installer did not create six shortcuts.")
    for row in rows:
        # Windows can return a long path for a link installed through a DOS short alias.
        if (not Path(row["target"]).samefile(app / SHORTCUTS[row["name"]])
                or not Path(row["directory"]).samefile(app)):
            raise RuntimeError(f"Invalid shortcut: {row['name']}")


def smoke(exe, *, offline=False):
    if os.name != "nt":
        raise SystemExit("Installer smoke needs Windows.")
    start = time.perf_counter()
    expected = sha256(exe.read_bytes()).hexdigest()
    if exe.with_name(exe.name + ".sha256").read_text().split() != [expected, exe.name]:
        raise SystemExit("Installer checksum does not match.")
    with TemporaryDirectory(prefix="relay-installer-smoke-") as folder:
        temp = Path(folder)
        app = temp / "Relay App"
        env = os.environ.copy()
        env.pop("RELAY_INSTALLER_PYTHON", None)
        env.update(RELAY_NO_BROWSER="1", RELAY_NO_TRAY="1", PIP_NO_INPUT="1", PYTHONUTF8="1")
        env.pop("RELAY_OFFLINE", None)
        if offline:
            systems = Path(os.environ["SystemRoot"]) / "System32"
            env.update(PATH=str(systems), RELAY_SMOKE_BUNDLED_ONLY="1", PIP_NO_INDEX="1",
                       HTTP_PROXY="http://127.0.0.1:9", HTTPS_PROXY="http://127.0.0.1:9",
                       NO_PROXY="127.0.0.1,localhost")
        flags = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
        uninstaller = app / "unins000.exe"
        try:
            subprocess.run([str(exe.resolve()), *flags, "/RELAYSMOKE", "/TASKS=desktop",
                            f"/DIR={app}", f"/LOG={temp / 'setup.log'}"], env=env, check=True,
                           timeout=600, creationflags=subprocess.CREATE_NO_WINDOW)
            if not (app / ".relay-installed").is_file():
                raise RuntimeError("Setup did not finish provisioning the Python environment.")
            for name in (".git", "local-reports", "dist", "build", "RelayPC"):
                if (app / name).exists():
                    raise RuntimeError(f"Setup shipped an excluded entry: {name}")
            _check_shortcuts(app, env)
            python = app / ".venv" / "Scripts" / "python.exe"
            if offline:
                subprocess.run([str(python), "-I", "-B", "-c",
                                "from pathlib import Path; import sys, tkinter; "
                                "assert Path(sys.base_prefix).samefile(sys.argv[1]); assert tkinter.TkVersion",
                                str(app / "installer-runtime")], env=env, timeout=30, check=True)
            with (temp / "relay.log").open("w+b") as log, subprocess.Popen(
                    [str(python), "-E", "-s", "-B", "-c", SMOKE_SERVER, str(temp)],
                    cwd=app, env=env, stdout=log, stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW) as child:
                try:
                    deadline = time.monotonic() + 30
                    opener = build_opener(ProxyHandler({}))
                    while child.poll() is None and time.monotonic() < deadline:
                        try:
                            port = int((temp / "port.txt").read_text("ascii"))
                            with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=1) as reply:
                                if reply.status == 200:
                                    break
                        except (OSError, ValueError):
                            pass
                        time.sleep(.25)
                    else:
                        log.seek(0)
                        raise RuntimeError("Installed Relay health probe failed.\n" +
                                           log.read().decode("utf-8", "replace")[-2500:])
                finally:
                    child.terminate()
                    child.wait(timeout=15)
        except (RuntimeError, OSError, subprocess.SubprocessError):
            log = temp / "setup.log"
            if log.is_file():
                print(log.read_text(encoding="utf-8-sig", errors="replace")[-4000:], file=sys.stderr)
            raise
        finally:
            if uninstaller.is_file():
                subprocess.run([str(uninstaller), *flags], check=True, timeout=90,
                               creationflags=subprocess.CREATE_NO_WINDOW)
        leftovers = [name for name in ("Start Relay.cmd", ".venv", "installer-runtime", "installer-wheels")
                     if (app / name).exists()]
        if list((app / "InstallerSmoke").rglob("*.lnk")):
            leftovers.append("shortcuts")
        if leftovers:
            raise RuntimeError("The uninstaller left generated files behind: " + ", ".join(leftovers))
    label = "Offline" if offline else "Online fallback"
    print(f"{label} install, six shortcuts, runtime health, uninstall and temp cleanup passed "
          f"in {time.perf_counter()-start:.1f}s. Installer: {exe.stat().st_size:,} bytes. SHA-256 {expected}")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in {"--smoke", "--offline-smoke"}:
        raise SystemExit("Use python -m tests.test_windows_installer --offline-smoke <installer.exe>.")
    smoke(Path(sys.argv[2]), offline=sys.argv[1] == "--offline-smoke")
