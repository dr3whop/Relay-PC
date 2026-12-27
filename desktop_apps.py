"""Discover ordinary installed GUI apps. Only local catalog entries can be launched."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import json
import os
from pathlib import Path, PureWindowsPath
import re
import struct
import subprocess
import sys
import threading
import time
from uuid import UUID

from window_control import Target, _BLOCKED


@dataclass(frozen=True)
class App:
    name: str
    path: str = ""
    app_id: str = ""
    aliases: tuple[str, ...] = ()


_LOCK = threading.Lock()
_expires = 0.
_installed: tuple[App, ...] = ()
_PACKAGE = re.compile(r"[a-zA-Z0-9.-]{3,64}_[a-z0-9]{13}![a-zA-Z0-9.-]{1,64}")
_EXCLUDE = re.compile(
    r"unins|install|setup|repair|update|remove|cleanup|unregister|reset|elevat|"
    r"admin|terminal|command ?(prompt|line)|powershell|console|credential|password|"
    r"keepass|bitwarden|1password|security|antivirus|defender|firewall|"
    r"system tools|control panel|registry|task manager|task scheduler|"
    r"remote desktop|quick assist|remote assistance|winrm|openssh|"
    r"\b(?:settings|services|shell|bash|git bash|wsl|cmd|python|ruby|perl|node|java)\b",
    re.I,
)
_EXCLUDED_EXE = _BLOCKED | {
    "mshta.exe", "wscript.exe", "cscript.exe", "rundll32.exe", "mmc.exe",
    "msiexec.exe", "pythonw.exe", "javaw.exe", "wslg.exe", "control.exe",
    "regedt32.exe", "taskmgr.exe", "msconfig.exe", "wt.exe", "mstsc.exe",
    "putty.exe", "bash.exe", "sh.exe", "runas.exe", "schtasks.exe", "explorer.exe",
}
_OFFICE = {"winword.exe": "Word", "excel.exe": "Excel", "powerpnt.exe": "PowerPoint",
           "outlook.exe": "Outlook", "onenote.exe": "OneNote", "msaccess.exe": "Access"}
_BROWSERS = {
    "msedge.exe": ("Microsoft Edge", "Microsoft/Edge/Application/msedge.exe"),
    "chrome.exe": ("Google Chrome", "Google/Chrome/Application/chrome.exe"),
    "firefox.exe": ("Firefox", "Mozilla Firefox/firefox.exe"),
    "brave.exe": ("Brave", "BraveSoftware/Brave-Browser/Application/brave.exe"),
}
_SYSTEM = {
    "File Explorer": ("explorer.exe", ("explorer.exe",)),
    "Notepad": (r"System32\notepad.exe", ("notepad.exe",)),
    "Calculator": (r"System32\calc.exe", ("calculatorapp.exe", "calculator.exe", "calc.exe")),
    "Paint": (r"System32\mspaint.exe", ("mspaint.exe",)),
    "Snipping Tool": (r"System32\SnippingTool.exe", ("snippingtool.exe",)),
    "Character Map": (r"System32\charmap.exe", ("charmap.exe",)),
}
_CALCULATOR_ID = "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"
_CLOCK_ID = "Microsoft.WindowsAlarms_8wekyb3d8bbwe!App"
_HOSTED_APP_IDS = frozenset({_CALCULATOR_ID, _CLOCK_ID})

# This command is constant. Only metadata from the user's registered AppsFolder
# comes back. Do not read shortcut arguments into Relay, or execute shortcuts.
_LIST = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$folder = (New-Object -ComObject Shell.Application).Namespace('shell:AppsFolder')
$apps = foreach ($item in $folder.Items()) {
    $target = [string]$item.ExtendedProperty('System.Link.TargetParsingPath')
    if ($item.ExtendedProperty('System.Link.Arguments')) { continue }
    if ($target -and $target -notmatch '\.exe$') { continue }
    [pscustomobject]@{ name=[string]$item.Name; path=$target; id=[string]$item.Path }
}
ConvertTo-Json -InputObject @($apps) -Compress
"""


def _list():
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        result = subprocess.run([str(exe), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _LIST],
            cwd=exe.parent, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=8, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        rows = json.loads(result.stdout)
        return rows if isinstance(rows,list) else []
    except (OSError, ValueError, subprocess.SubprocessError):
        return []  # Windows inbox apps are still available without PowerShell.


def _gui(executable):
    """Check the Windows PE subsystem without loading code from the application."""
    try:
        with executable.open("rb") as source:
            if source.read(2) != b"MZ":
                return False
            source.seek(60)
            offset, = struct.unpack("<I", source.read(4))
            source.seek(offset)
            if source.read(4) != b"PE\0\0":
                return False
            source.seek(offset + 24)
            if source.read(2) not in (b"\x0b\x01", b"\x0b\x02"):
                return False
            source.seek(offset + 24 + 68)
            return source.read(2) == b"\x02\0"  # IMAGE_SUBSYSTEM_WINDOWS_GUI
    except (OSError, struct.error):
        return False


def _installed_exe(value, roots):
    # Reject network and device paths before any filesystem access.
    if not re.fullmatch(r'[a-zA-Z]:\\[^<>:"|?*\x00-\x1f]+\.exe', value, re.I):
        return None
    path = Path(value)
    if (path.name.casefold() in _EXCLUDED_EXE or _EXCLUDE.search(path.stem)
            or not any(path.is_relative_to(base) for base in roots)):
        return None
    try:
        if path.resolve(strict=True) != path or not _gui(path):
            return None
    except (OSError, RuntimeError):
        return None
    return path


def _discover():
    system = Path(os.environ["SystemRoot"])
    roots = [Path(os.environ[key]) for key in ("ProgramFiles", "ProgramFiles(x86)") if os.getenv(key)]
    if os.getenv("LOCALAPPDATA"):
        roots.append(Path(os.environ["LOCALAPPDATA"]) / "Programs")
    apps = {}
    for name, (relative, aliases) in _SYSTEM.items():
        exe = system / relative
        if exe.is_file():
            apps[name.casefold()] = App(name, str(exe), aliases=aliases)
    # Browser Start shortcuts may target a particular user profile. Launch
    # the installed browser directly without picking a profile or opening a URL.
    for label, relative in _BROWSERS.values():
        for base in roots:
            exe = _installed_exe(str(base / relative), roots)
            if exe:
                apps[label.casefold()] = App(label, str(exe))
                break
    for row in _list():
        name = row["name"].strip()
        if not name or len(name) > 90 or not name.isprintable() or _EXCLUDE.search(name):
            continue
        if row["path"]:
            exe = _installed_exe(row["path"], roots)
            if not exe:
                continue
            key = exe.name.casefold()
            label = _BROWSERS[key][0] if key in _BROWSERS else _OFFICE.get(key, name)
            app = App(label, str(exe))
        else:
            ident = row["id"]
            if not _PACKAGE.fullmatch(ident) or _EXCLUDE.search(ident):
                continue
            app = App(name, app_id=ident)
        apps.setdefault(app.name.casefold(), app)
    return sorted(apps.values(), key=lambda item:item.name.casefold())


def catalog() -> list[App]:
    global _installed, _expires
    if sys.platform != "win32":
        return []
    with _LOCK:
        if time.monotonic() >= _expires:
            _installed = tuple(_discover())
            _expires = time.monotonic() + 120
        return list(_installed)


def _activate(app_id):
    """Use Windows IApplicationActivationManager, with no command-line arguments."""
    ole = ctypes.OleDLL("ole32")
    ole.CoUninitialize.restype = None
    clsid = UUID("45BA127D-10A8-46EA-8AB7-56EA9078943C").bytes_le
    iid = UUID("2E941141-7F97-4756-BA1D-9DECDE894A3D").bytes_le
    p = ctypes.c_void_p
    manager = p()
    pid = ctypes.c_uint32()
    ole.CoInitializeEx(None, 0)
    try:
        ole.CoCreateInstance(clsid, None, 4, iid, ctypes.byref(manager))  # CLSCTX_LOCAL_SERVER
        methods = ctypes.cast(manager, ctypes.POINTER(ctypes.POINTER(p))).contents
        release = ctypes.WINFUNCTYPE(ctypes.c_ulong, p)(methods[2])
        try:
            activate = ctypes.WINFUNCTYPE(ctypes.HRESULT, p, ctypes.c_wchar_p, ctypes.c_wchar_p,
                                           ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32))(methods[3])
            activate(manager, app_id, None, 0, ctypes.byref(pid))
            return pid.value or None
        finally:
            release(manager)
    finally:
        ole.CoUninitialize()


def launch(app: App) -> int | None:
    """Take an App from catalog(), never a model-provided path, argument or URL."""
    if sys.platform != "win32" or not isinstance(app, App) or app not in catalog():
        raise ValueError("The selected program is no longer available.")
    try:
        if app.app_id:
            return _activate(app.app_id)
        exe = Path(app.path)
        if exe.resolve(strict=True) != exe:
            raise ValueError("The program location changed. Refresh the installed apps.")
        return subprocess.Popen([str(exe)], cwd=exe.parent, close_fds=True,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).pid
    except OSError:
        raise ValueError("Windows could not start that program.") from None


def _process_app_id(pid):
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        size = ctypes.c_uint32(256)
        name = ctypes.create_unicode_buffer(size.value)
        if kernel.GetApplicationUserModelId(ctypes.c_void_p(handle), ctypes.byref(size), name) == 0:
            return name.value
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))
    return None


def _hosted_app(target: Target, app_id: str) -> bool:
    """Verify this specific frame's packaged child without consulting any title."""
    if not target.handle or not target.pid:
        return False  # A null parent would enumerate the whole desktop.
    try:
        user = ctypes.WinDLL("user32")
        callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user.EnumChildWindows.argtypes = (wintypes.HWND, callback, wintypes.LPARAM)
        user.EnumChildWindows.restype = wintypes.BOOL
        user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        user.GetWindowThreadProcessId.restype = wintypes.DWORD
        user.IsChild.argtypes = (wintypes.HWND, wintypes.HWND)
        user.IsChild.restype = wintypes.BOOL

        def owner(hwnd):
            pid = wintypes.DWORD()
            if user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)):
                return pid.value
            return None

        children = []

        @callback
        def collect(hwnd, _):
            children.append(hwnd)
            return len(children) <= 256

        if owner(target.handle) != target.pid:
            return False
        user.EnumChildWindows(target.handle, collect, 0)
        if len(children) > 256:
            return False
        # A frame can own decorations. Its hosted content must resolve to one
        # distinct process. Reject a disappearing child or mixed application.
        hosted = {}
        for child in children:
            pid = owner(child)
            if not pid:
                return False
            if pid != target.pid:
                hosted[pid] = child
        if len(hosted) != 1:
            return False
        pid, child = hosted.popitem()
        return bool(_process_app_id(pid) == app_id and
                    user.IsChild(target.handle, child) and owner(child) == pid and
                    owner(target.handle) == target.pid)
    except (OSError, AttributeError):
        return False


def matches(app: App, target: Target) -> bool:
    if target.app.casefold() == "applicationframehost.exe":
        app_id = app.app_id
        if not app_id and (PureWindowsPath(app.path).name.casefold() == "calc.exe"
                           and "calculatorapp.exe" in app.aliases):
            app_id = _CALCULATOR_ID
        return app_id in _HOSTED_APP_IDS and _hosted_app(target, app_id)
    if app.app_id:
        return bool(target.pid and _process_app_id(target.pid) == app.app_id)
    return target.app.casefold() in (app.aliases or (PureWindowsPath(app.path).name.casefold(),))
