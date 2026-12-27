"""Catalog tests. No real catalog, registrations, input or program launches."""
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock, skipUnless
import sys

import desktop_apps as apps
from window_control import Target


def example_binary(path, subsystem=2):
    # Header fixture only, with no executable instructions.
    path.parent.mkdir(parents=True, exist_ok=True)
    data = bytearray(256)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 60, 128)
    data[128:132] = b"PE\0\0"
    struct.pack_into("<H", data, 128 + 24, 0x20B)
    struct.pack_into("<H", data, 128 + 24 + 68, subsystem)
    path.write_bytes(data)
    return path


class AppTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve(strict=True)
        self.folder = self.root / "Program Files"
        self.exe = example_binary(self.folder / "Editor" / "Editor.exe")
        self.editor = apps.App("Editor", str(self.exe))
        self.packaged = apps.App("Example", app_id="Example.Note_abcdefghijklm!App")
        self.start = self.enterContext(mock.patch("desktop_apps.subprocess.Popen"))
        self.activate = self.enterContext(mock.patch("desktop_apps._activate", return_value=55))
        self.enterContext(mock.patch("desktop_apps.sys", SimpleNamespace(platform="win32")))
        self.enterContext(mock.patch("desktop_apps._installed", ()))
        self.enterContext(mock.patch("desktop_apps._expires", 0.))

    def test_only_current_catalog_entries_launch_without_arguments(self):
        self.start.return_value.pid = 24
        with mock.patch("desktop_apps._discover", return_value=[self.editor, self.packaged]) as discover:
            self.assertEqual(apps.launch(self.editor), 24)
            self.assertEqual(apps.launch(self.packaged), 55)
            unsafe = [str(self.exe), apps.App("Editor", "cmd.exe"),
                      apps.App("Editor", str(self.exe)+" /other"),
                      apps.App("Example", app_id="shell:AppsFolder\\something")]
            apps.catalog().extend(unsafe)
            for candidate in unsafe:
                with self.assertRaises(ValueError):
                    apps.launch(candidate)
            self.assertEqual(discover.call_count, 1)
        self.start.assert_called_once()
        self.assertEqual(self.start.call_args.args, ([str(self.exe)],))
        self.assertFalse(self.start.call_args.kwargs.get("shell"))
        self.assertEqual(self.start.call_args.kwargs["cwd"], self.exe.parent)
        self.activate.assert_called_once_with(self.packaged.app_id)

    def test_matches_executable_or_registered_identity_not_window_title(self):
        target = Target(123, 34, 5, "EDITOR.EXE", "A different title")
        self.assertTrue(apps.matches(self.editor, target))
        self.assertFalse(apps.matches(self.editor, Target(23, 45, 6, "TextEditor.exe", "Editor")))
        with mock.patch("desktop_apps._process_app_id", return_value=self.packaged.app_id) as identity:
            self.assertTrue(apps.matches(self.packaged, target))
            identity.return_value += "x"
            self.assertFalse(apps.matches(self.packaged, target))
        self.assertTrue(apps.matches(apps.App("Calculator", "calc.exe", aliases=("calculatorapp.exe",)),
                                     Target(23, 45, 6, "CalculatorApp.exe", "Standard")))

    def test_hosted_window_requires_the_requested_registered_child(self):
        clock = apps.App("Clock", app_id="Microsoft.WindowsAlarms_8wekyb3d8bbwe!App")
        frame = Target(123, 34, 5, "ApplicationFrameHost.exe", "Clock")
        with mock.patch("desktop_apps._hosted_app", return_value=False) as hosted:
            self.assertFalse(apps.matches(clock, frame))
            hosted.assert_called_once_with(frame, clock.app_id)
            hosted.return_value = True
            self.assertTrue(apps.matches(clock, frame))
            hosted.reset_mock()
            self.assertFalse(apps.matches(apps.App("Clock", "clock.exe"), frame))
            hosted.assert_not_called()

    def test_discovery_filters_synthetic_registered_apps_and_prevents_duplicates(self):
        rows = [dict(name=self.packaged.name, path="", id=self.packaged.app_id)] * 2
        for name in ("Admin Tools", "Terminal", "Windows PowerShell", "Password Manager",
                     "Install updates", "Setup", "Uninstaller", "System Shell", "Bad\nName"):
            rows.append(dict(name=name, path="", id="Valid.Id_abcdefghijklm!App"))
        for invalid in ("", "../run.cmd", "Example.Note_abcdefghijklm!App --arg",
                        "shell:appsFolder", "Vendor.WindowsTerminal_abcdefghijklm!App"):
            rows.append(dict(name="Rejected", path="", id=invalid))
        with mock.patch.dict("os.environ",{"SystemRoot":str(self.root),"ProgramFiles":str(self.folder)},clear=True), \
                mock.patch("desktop_apps._list", return_value=rows):
            self.assertEqual(apps.catalog(), [self.packaged])
        self.start.assert_not_called()
        self.activate.assert_not_called()

    @skipUnless(sys.platform == "win32", "Windows paths")
    def test_windows_desktop_apps_require_installed_gui_binary(self):
        roots = [self.folder]
        self.assertEqual(apps._installed_exe(str(self.exe), roots), self.exe)
        for path in (example_binary(self.folder / "ConsoleTool.exe", 3),
                     example_binary(self.folder / "wscript.exe"), example_binary(self.folder / "RemoveTool.exe"),
                     example_binary(self.root / "Downloads" / "Name.exe"), self.folder / "missing.exe",
                     str(self.exe)+" --argument", "https://example.com", r"\\share\apps\Editor.exe",
                     r"C:\test.bat", r"shell:AppsFolder", "local-name.exe"):
            self.assertIsNone(apps._installed_exe(str(path), roots))

    def test_catalog_failure_keeps_inbox_programs_and_does_not_expose_stderr(self):
        with mock.patch.dict("os.environ", {"SystemRoot":str(self.root)}, clear=True), \
                mock.patch("desktop_apps.subprocess.run", side_effect=OSError("private detail")):
            exe = example_binary(self.root / apps._SYSTEM["Notepad"][0])
            self.assertEqual(apps.catalog(), [apps.App("Notepad", str(exe), aliases=("notepad.exe",))])
        self.start.assert_not_called()
