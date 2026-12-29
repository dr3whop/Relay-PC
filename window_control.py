"""Window-scoped Windows observation and reviewed input using NOCA's Win32 primitives."""
from __future__ import annotations

import ctypes
from contextlib import nullcontext
from ctypes import wintypes
from dataclasses import dataclass
from io import BytesIO
import json
from pathlib import Path
import struct
import subprocess
import sys
import time
from uuid import UUID


_BLOCKED = {
    "cmd.exe", "conhost.exe", "powershell.exe", "powershell_ise.exe", "pwsh.exe",
    "windowsterminal.exe", "openconsole.exe", "mintty.exe", "wsl.exe", "regedit.exe",
    "credentialuibroker.exe", "consent.exe", "logonui.exe", "lockapp.exe",
    "shellexperiencehost.exe", "startmenuexperiencehost.exe", "searchhost.exe",
    "keepass.exe", "keepassxc.exe", "1password.exe", "bitwarden.exe",
}
_CHANGED = "The selected window changed. Check the app and choose its window again."
_STALE = "The window changed since the preview. No input sent. Check the app and send a new request."


class PreviewChanged(ValueError):
    """The proposal is stale before input. A fresh observation is required."""


class TitleChanged(PreviewChanged):
    """The same foreground window has navigated. Reobserve before planning any input."""


class CaptureError(ValueError):
    """No usable image was obtained from the selected window."""


@dataclass(frozen=True)
class Target:
    handle: int
    pid: int
    generation: int
    app: str
    title: str

    @property
    def name(self):
        return f"{self.title[:140]} · {self.app}"

    def matches(self, other):
        return (other is not None and
                (self.handle, self.pid, self.generation, self.app) ==
                (other.handle, other.pid, other.generation, other.app))


def target(root, *, minimized=False, dialogs=False):
    if not (root and root.visible and (minimized or not root.minimized)
            and (not root.transient or (dialogs and getattr(root.kind, "value", None) == "dialog"))
            and root.surface_handle and root.pid and root.process_generation
            and root.title and root.title.strip() and root.app_name):
        return None
    if (root.app_name.lower() in _BLOCKED or "relay · local assistant" in root.title.lower()
            or root.title in ("Program Manager", "Windows Input Experience", "Relay command bar", "Relay Spotlight")):
        return None
    return Target(root.surface_handle, root.pid, root.process_generation,
                  root.app_name, root.title)


def command_bar_context(api, selected):
    """Keep one selection read bound to the window that preceded the command bar."""
    from noca_win.uia import read_window_context

    def guard():
        current = target(api.window_snapshot(selected.handle))
        if current != selected or api.active_root_handle() != selected.handle:
            raise OSError("The original window changed.")

    return read_window_context(selected, guard)


def native():
    if sys.platform != "win32":
        raise ValueError("Desktop requires Windows.")
    from noca_win.native import CtypesWindowsApi
    api = CtypesWindowsApi()
    if api.ensure_dpi_awareness() == "unaware" or not api.session_snapshot().interactive:
        raise ValueError("Open Relay on an unlocked Windows desktop with normal display access.")
    return api


def list_windows():
    return [item for root in native().enumerate_windows() if (item := target(root))][:100]


def desktop_windows():
    """Include minimized windows and application dialogs for whole-desktop navigation."""
    api = native()
    return [t for root in api.enumerate_windows()
            if (t := target(root, minimized=True, dialogs=True))][:160]


def _focus_window(hwnd, request):
    """Ask UI Automation to focus the same top-level window. Never simulate a keystroke."""
    # Resolve the element outside the input lock. Recheck identity and cancellation
    # inside request immediately before calling IUIAutomationElement::SetFocus.
    ole = ctypes.OleDLL("ole32")
    ole.CoUninitialize.restype = None
    clsid = UUID("FF48DBA4-60EF-4201-AA87-54103EEF594E").bytes_le
    iid = UUID("30CBE57D-D9D0-452A-AB13-7AC5AC4825EE").bytes_le
    ptr = ctypes.c_void_p
    def method(obj, index, result, *args):
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ptr))).contents
        return ctypes.WINFUNCTYPE(result, ptr, *args)(table[index])
    client, element = ptr(), ptr()
    ole.CoInitializeEx(None, 0)
    try:
        ole.CoCreateInstance(clsid, None, 1, iid, ctypes.byref(client))
        try:
            resolve = method(client, 6, ctypes.HRESULT, wintypes.HWND, ctypes.POINTER(ptr))
            resolve(client, hwnd, ctypes.byref(element))
            if not element:
                return
            try:
                focus = method(element, 3, ctypes.HRESULT)
                request(lambda: focus(element))
            finally:
                method(element, 2, ctypes.c_ulong)(element)
        finally:
            method(client, 2, ctypes.c_ulong)(client)
    finally:
        ole.CoUninitialize()


def activate(selected, guard, commit):
    """Restore and focus an enumerated target. Do not send input to force focus."""
    api = native()
    hwnd = wintypes.HWND(selected.handle)

    def validated():
        root = api.window_snapshot(selected.handle)
        if not api.session_snapshot().interactive or not selected.matches(target(root, minimized=True, dialogs=True)):
            raise ValueError("The window changed before Relay could switch to it.")
        return root

    def request():
        root = validated()
        if api.active_root_handle() not in (foreground, selected.handle):
            raise ValueError("The foreground window changed. Desktop stopped without sending input.")
        if root.minimized:
            api._user32.ShowWindowAsync(hwnd, 9)  # SW_RESTORE
        api._user32.SetForegroundWindow(hwnd)

    def retry(focus):
        def checked():
            guard()
            if not validated().minimized and api.active_root_handle() == foreground:
                focus()
        commit(checked)

    guard()
    foreground = api.active_root_handle()
    if foreground != selected.handle:
        commit(request)
    started = time.monotonic()
    attempted = False
    while time.monotonic() - started < 3:
        guard()
        active = api.active_root_handle()
        if active and active not in (foreground, selected.handle):
            raise ValueError("The foreground window changed. Desktop stopped without sending input.")
        if active == selected.handle:
            root = api.window_snapshot(selected.handle)
            current = target(root, minimized=True, dialogs=True)
            if not selected.matches(current):
                raise ValueError("The window changed before Relay could switch to it.")
            if not root.minimized:
                return current
        elif not attempted and active == foreground and time.monotonic() - started >= .32:
            attempted = True
            try:
                _focus_window(hwnd, retry)
            except OSError:
                pass  # A provider may refuse focus. Only the observed foreground counts.
        time.sleep(.08)
    raise ValueError("Windows did not bring the requested app to the front. Desktop stopped without sending input.")


def current_target():
    api = native()
    return target(api.window_snapshot(api.active_root_handle() or 0), dialogs=True)


def verify(api, selected):
    if not api.session_snapshot().interactive:
        raise ValueError(_CHANGED)
    current = target(api.window_snapshot(selected.handle), dialogs=True)
    if current != selected:
        if selected.matches(current) and api.active_root_handle() == selected.handle:
            raise TitleChanged("The window title changed. Check the window before continuing.")
        raise ValueError(_CHANGED)


def focused_control(api, handle):
    """Check the receiving native control, including Win32 password edits."""
    from noca_win.native import _GuiThreadInfo
    info = _GuiThreadInfo()
    info.cbSize = ctypes.sizeof(info)
    thread = api._user32.GetWindowThreadProcessId(wintypes.HWND(handle), None)
    if not thread or not api._user32.GetGUIThreadInfo(thread, ctypes.byref(info)) or not info.hwndFocus:
        return None
    control = wintypes.HWND(info.hwndFocus)
    name = api._window_class(control).casefold()
    if (name == "edit" or "richedit" in name) and api._user32.GetWindowLongW(control, -16) & 0x20:
        raise ValueError("Desktop cannot type into a password field.")
    return info.hwndFocus


def client_rect(api, handle):
    rect, origin = wintypes.RECT(), wintypes.POINT()
    hwnd = wintypes.HWND(handle)
    if not (api._user32.GetClientRect(hwnd, ctypes.byref(rect)) and
            api._user32.ClientToScreen(hwnd, ctypes.byref(origin))):
        raise ValueError(_CHANGED)
    w, h = rect.right, rect.bottom
    if min(w, h) < 32 or max(w, h) > 16384 or w * h > 32_000_000:
        raise ValueError("Resize the app window before using Desktop.")
    return origin.x, origin.y, w, h


def _print_window(api, selected, width, height):
    """Print only this HWND's client area. Never fall back to capturing the desktop."""
    from PIL import Image
    from noca_win.native import _BitmapInfo, _BitmapInfoHeader
    hwnd = wintypes.HWND(selected.handle)
    user, gdi = api._user32, api._gdi32
    user.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    dc = user.GetDC(hwnd)
    if not dc:
        raise ValueError(_CHANGED)
    memory = bitmap = old = None
    try:
        memory = gdi.CreateCompatibleDC(dc)
        bitmap = gdi.CreateCompatibleBitmap(dc, width, height)
        if not memory or not bitmap:
            raise ValueError(_CHANGED)
        old = gdi.SelectObject(memory, bitmap)
        if not old or not user.PrintWindow(hwnd, memory, 3):  # PW_CLIENTONLY | PW_RENDERFULLCONTENT
            raise ValueError(_CHANGED)
        gdi.SelectObject(memory, old)
        old = None
        info = _BitmapInfo()
        header = info.bmiHeader
        header.biSize = ctypes.sizeof(_BitmapInfoHeader)
        header.biWidth, header.biHeight = width, -height
        header.biPlanes, header.biBitCount = 1, 32
        pixels = ctypes.create_string_buffer(width * height * 4)
        if gdi.GetDIBits(memory, bitmap, 0, height, pixels, ctypes.byref(info), 0) != height:
            raise ValueError(_CHANGED)
        return Image.frombytes("RGB", (width, height), pixels.raw, "raw", "BGRX")
    finally:
        if old:
            gdi.SelectObject(memory, old)
        if bitmap:
            gdi.DeleteObject(bitmap)
        if memory:
            gdi.DeleteDC(memory)
        user.ReleaseDC(hwnd, dc)


def print_client(selected, method):
    from PIL import Image

    api = native()
    verify(api, selected)
    _, _, width, height = client_rect(api, selected.handle)
    if method == "graphics":
        from window_capture_fallback import capture_client
        image = capture_client(api, selected, width, height)
    else:
        image = _print_window(api, selected, width, height)
    verify(api, selected)
    if image.size != (width, height) or client_rect(api, selected.handle)[2:] != image.size:
        raise CaptureError("The window was resized.")
    image.thumbnail((1600, 1200), Image.Resampling.LANCZOS)
    if max(hi - lo for lo, hi in image.getextrema()) < 8:
        raise CaptureError("Empty window capture.")
    sys.stdout.buffer.write(struct.pack("<II", width, height))
    image.save(sys.stdout.buffer, "JPEG", quality=90, subsampling=0)


@dataclass
class Frame:
    size: tuple[int, int]
    jpeg: bytes
    focus: int | None = None
    controls: tuple = ()
    method: str = "print"
    attempts: int = 1


def control_centers(api, handle):
    """Supply geometric hints only. No field contents, clipboard or accessibility text."""
    from noca_win.native import _Rect
    x, y, width, height = client_rect(api, handle)
    user = api._user32
    items = []
    visited = 0
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    @callback
    def collect(child, _):
        nonlocal visited
        visited += 1
        if visited > 256 or len(items) >= 48:
            return False
        hwnd = wintypes.HWND(child)
        rect = _Rect()
        if not (user.IsWindowVisible(hwnd) and user.IsWindowEnabled(hwnd)
                and user.GetWindowRect(hwnd, ctypes.byref(rect))):
            return True
        cx = (rect.left + rect.right) / 2 - x
        cy = (rect.top + rect.bottom) / 2 - y
        w, h = rect.right - rect.left, rect.bottom - rect.top
        if not (0 <= cx < width and 0 <= cy < height and w >= 10 and h >= 10 and w*h < width*height*.90):
            return True
        cls = api._window_class(hwnd).lower()
        if cls in ("static", "scrollbar", "tooltips_class32"):
            return True
        kind = "field" if "edit" in cls else "button" if "button" in cls else "control"
        point = (kind, round(1000*cx/width), round(1000*cy/height))
        if point not in items:
            items.append(point)
        return True

    user.EnumChildWindows(wintypes.HWND(handle), collect, 0)
    return tuple(items)


def _read_client(selected, method):
    # Bound each native call in its own short-lived process. No frames or raw
    # window titles are written to disk or included in diagnostic messages.
    label = "Windows Graphics Capture" if method == "graphics" else "PrintWindow"
    try:
        child = subprocess.run(
            [sys.executable, "-E", "-s", str(Path(__file__).resolve()), method],
            input=json.dumps(vars(selected)).encode(), stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise CaptureError(label + " timed out") from None
    except (OSError, subprocess.SubprocessError):
        raise CaptureError(label + " helper could not start") from None
    if child.returncode:
        reason = {21:"returned an empty or resized image", 22:"lost the original window",
                  23:"could not capture this window"}.get(child.returncode, "helper failed")
        raise CaptureError(f"{label} {reason}")
    raw = child.stdout
    if len(raw) < 12 or raw[8:10] != b"\xff\xd8" or raw[-2:] != b"\xff\xd9":
        raise CaptureError(label + " returned an incomplete image")
    return struct.unpack("<II", raw[:8]), raw[8:]


def capture(selected, *, guard=None, stage=None, preferred="print", reader=None):
    """Retry observation only. Never replay a submitted action to recover a screenshot."""
    api = native()
    methods = ("graphics","print","graphics","print") if preferred=="graphics" else (
        "print","print","graphics","print")
    errors = []
    for index, method in enumerate(methods):
        if guard:
            guard()
        verify(api, selected)
        if index:
            if stage:
                stage(f"Retrying window capture {index+1}/{len(methods)} · " +
                      ("Windows Graphics Capture" if method=="graphics" else "PrintWindow"))
            for _ in range(2**index):
                time.sleep(.1)
                if guard:
                    guard()
            verify(api, selected)
        focus = focused_control(api, selected.handle)
        try:
            size, jpeg = (reader or _read_client)(selected, method)
            if guard:
                guard()
            verify(api, selected)
            if size != client_rect(api, selected.handle)[2:]:
                raise CaptureError("window size changed")
            return Frame(size, jpeg, focus, control_centers(api, selected.handle), method, index+1)
        except CaptureError as exc:
            if guard:
                guard()
            verify(api, selected)
            errors.append(str(exc))
    details = ". ".join(dict.fromkeys(errors))
    raise CaptureError(f"Could not read {selected.app} after {len(errors)} attempts. {details}. "
                       "Check the window before continuing.")


def point_for(action, width, height):
    return round(action["x"] * (width - 1) / 1000), round(action["y"] * (height - 1) / 1000)


def check_preview(before, now, action):
    from PIL import Image, ImageChops

    if before.size != now.size:
        raise PreviewChanged(_STALE)
    with Image.open(BytesIO(before.jpeg)) as old, Image.open(BytesIO(now.jpeg)) as new:
        if old.size != new.size:
            raise PreviewChanged(_STALE)
        # Permit a blinking caret and small changes in inactive-window styling.
        diff = ImageChops.difference(old, new).convert("L")
        def changed(area, fraction):
            return sum(area.histogram()[38:]) > area.width * area.height * fraction
        if changed(diff, .015):
            raise PreviewChanged(_STALE)
        if "x" in action:
            x, y = point_for(action, *old.size)
            if changed(diff.crop((x - 28, y - 28, x + 29, y + 29)), .035):
                raise PreviewChanged(_STALE)


def records(device, action, position):
    from noca_win.inputs import MouseButton
    kind = action["action"]
    if kind == "type":
        units = struct.iter_unpack("<H", action["text"].encode("utf-16-le"))
        return tuple(device.text_record(n, up=up) for n, in units for up in (False, True))
    if kind == "key":
        if action["key"] in ("ctrl+t","ctrl+l"):
            key = action["key"][-1]
            return tuple(device.key_record(k, up=up) for k,up in
                         (("ctrl",False),(key,False),(key,True),("ctrl",True)))
        return tuple(device.key_record(action["key"], up=up) for up in (False, True))
    if kind in ("click", "double_click", "scroll"):
        move = device.move_record(*position)
        if kind == "scroll":
            return move, device.wheel_record(action["amount"], horizontal=False)
        pair = tuple(device.button_record(MouseButton.LEFT, up=up) for up in (False, True))
        return (move,) + pair * (2 if kind == "double_click" else 1)
    raise ValueError("Unknown Desktop action.")


def apply_step(selected, frame, action, stage, guard, commit, *, activate=True, game=None):
    """Activate once. Never pull focus back from the user during an automatic run."""
    from noca_win.inputs import WindowsInput
    api = native()
    hwnd = selected.handle
    verify(api, selected)
    guard()
    if api.active_root_handle() != hwnd:
        if not activate:
            raise ValueError("Desktop stopped because you switched windows. No further input sent.")
        api._user32.SetForegroundWindow(wintypes.HWND(hwnd))
    deadline = time.monotonic() + 15
    while api.active_root_handle() != hwnd:
        guard()
        left = deadline - time.monotonic()
        if left <= 0:
            raise ValueError("The selected window did not come to the front. No input sent.")
        stage(f"Switch to {selected.name} · {int(left)+1}s left")
        time.sleep(.1)
    if game is None:
        stage("Checking the selected window before input")
        time.sleep(.2)
        guard()
        current = capture(selected, guard=guard, stage=stage, preferred=frame.method)
    else:
        if (activate or selected != game.selected or selected.app.casefold()!="firefox.exe"
                or action.get("action")!="key" or action.get("key") not in ("left","right","up","down")):
            raise ValueError("This game only allows arrow keys in the selected Firefox window.")
        current = game.confirm(frame)
        guard()
    rect = client_rect(api, hwnd)
    position = None
    if "x" in action:
        x, y = point_for(action, *rect[2:])
        position = rect[0] + x, rect[1] + y

    def check_target():
        verify(api, selected)
        if api.active_root_handle() != hwnd:
            raise ValueError(_STALE)
        if any(api._user32.GetAsyncKeyState(k) & 0x8000 for k in (1, 2, 4, 16, 17, 18, 27, 91, 92)):
            raise ValueError("Release the mouse and modifier keys. No input sent.")
        focus = focused_control(api, hwnd)
        if position is not None:
            if api.window_at_point(*position)[0] != hwnd:
                raise ValueError("The target is covered or off screen. No input sent.")
        else:
            if not focus or api.focus_root_handle() != hwnd:
                raise ValueError("Keyboard focus changed. No input sent.")
            if frame.focus and focus != frame.focus:
                raise PreviewChanged("Keyboard focus changed. No input sent.")

    try:
        check_preview(frame, current, action)
    except PreviewChanged:
        # A stale image must never mask a lost target, cancellation or password field.
        guard()
        check_target()
        raise
    anchor = nullcontext()
    if position is not None and action["action"] in ("click", "double_click"):
        from noca_win.uia import pointer_target

        check_target()
        anchor = pointer_target(position, selected.pid)
    with anchor as element:
        if element:
            point, still_matches = element
            # Keep precise caret or drag-handle placement when the provider's suggested point is far away.
            if (max(abs(point[0]-position[0]), abs(point[1]-position[1])) <= 8
                    and api.window_at_point(*point)[0] == hwnd and still_matches(point)):
                position = point
        device = WindowsInput()
        batch = records(device, action, position)
        if position is not None and batch and batch[0] is None:
            raise ValueError("The requested point is off screen. Move or maximize the window and try again. No input sent.")
        if not batch or None in batch:
            raise ValueError("Windows could not prepare the requested input.")

        def send():
            if element and not still_matches(position):
                raise PreviewChanged("The accessible control changed. No input sent.")
            if client_rect(api, hwnd) != rect or rect[2:] != frame.size:
                raise PreviewChanged(_STALE)
            check_target()
            if device.submit_batch(batch) != len(batch):
                raise ValueError("Windows accepted incomplete input. Check the app before continuing.")

        commit(send)


if __name__ == "__main__":
    try:
        print_client(Target(**json.loads(sys.stdin.buffer.read())), sys.argv[1])
    except CaptureError:
        sys.exit(21)
    except TitleChanged:
        sys.exit(22)
    except (ValueError, OSError, ImportError):
        sys.exit(23)
