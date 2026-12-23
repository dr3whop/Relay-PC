"""Transient, non-interactive guidance for an explicitly selected Windows target."""
from contextlib import contextmanager, ExitStack
import ctypes as C
from ctypes import wintypes as W
from queue import Empty, SimpleQueue
import sys
import threading
import time

from PIL import Image, ImageDraw, ImageFont

import window_control as windows


_UNAVAILABLE = "Live Desktop could not keep the Windows guide active. Use reviewed steps."
_TAKEOVER = "You took control. Desktop stopped. Check the window before continuing."
_COVERED = "Uncover the selected window before requesting a guide."
_LABELS = {"click": "Clicking", "double_click": "Double-clicking", "scroll": "Scrolling",
           "key": "Pressing a key", "type": "Typing", "point": "Guide"}


def _cue(action=None, guide=False):
    """Copy only a built-in label and target geometry into the listener."""
    if action is None and not guide:
        return "Reading", None
    kind = action.get("action") if action else None
    if kind in ("click", "double_click", "scroll", "point"):
        point = action.get("x"), action.get("y")
        if all(type(v) is int and 0 <= v <= 1000 for v in point):
            return ("Guide" if guide else _LABELS[kind]), point
    elif kind in ("key", "type") and not guide:
        return _LABELS[kind], None
    raise ValueError("No valid Desktop point was available.")


def _sprites(rect, cue, dpi):
    """Four slim edges, a compact badge and an optional ring. No screen-sized buffer."""
    x, y, width, height = rect
    label, point = cue
    scale = min(3, max(1, dpi / 96))
    edge = round(2 * scale)
    accent = "#45e0c7"
    horizontal = Image.new("RGBA", (width, edge), accent)
    vertical = Image.new("RGBA", (edge, height), accent)
    images = [(x, y, horizontal), (x, y + height - edge, horizontal),
              (x, y, vertical), (x + width - edge, y, vertical)]
    font_size = round(14 * scale)
    try:
        font = ImageFont.truetype("seguisb.ttf", font_size)
    except OSError:
        font = ImageFont.load_default(size=font_size)
    text = f"Relay   /   {label}     ·     Ctrl+Shift+F8 to stop"
    h = round(34 * scale)
    w = round(font.getlength(text) + 46 * scale)
    pill = Image.new("RGBA", (w, h))
    pen = ImageDraw.Draw(pill)
    pen.rounded_rectangle((0, 0, w - 1, h - 1), radius=h // 2,
                          fill="#102435", outline=accent, width=max(1, round(scale)))
    pen.ellipse((h * .38, h * .38, h * .62, h * .62), fill=accent)
    pen.text((h * .87, h // 2), text, anchor="lm", font=font, fill="white")
    top = y + 3 * edge
    if point is not None:
        px, py = windows.point_for(dict(zip(("x", "y"), point)), width, height)
        radius = round(20 * scale)
        if py < h + radius + 6 * edge:
            top = y + height - h - 3 * edge
            if top <= y + py + radius:
                top = y + height + edge
    images.append((x + max(0, (width - w) // 2), top, pill))
    if point is not None:
        diameter = radius * 2
        ring = Image.new("RGBA", (diameter + 1, diameter + 1))
        pen = ImageDraw.Draw(ring)
        pen.ellipse((0, 0, diameter, diameter), outline="#102435", width=3 * edge)
        pen.ellipse((edge, edge, diameter - edge, diameter - edge), outline=accent, width=edge)
        images.append((x + px - radius, y + py - radius, ring))
    return images


def _physical(device, message, flags):
    if device == "key":
        return message in (0x100, 0x104) and not flags & 0x10  # LLKHF_INJECTED
    # Motion, wheel, and button-down. Ignore releases when the request starts.
    return message in (0x200, 0x201, 0x204, 0x207, 0x20a, 0x20b, 0x20e) and not flags & 1


def _require(result):
    if not result:
        raise OSError(_UNAVAILABLE)
    return result


def _bind(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.argtypes, fn.restype = args, result
    return fn


def _arm(stack, user, activity):
    """Read only the Windows injection flag. Never inspect key values or coordinates."""
    LRESULT = C.c_ssize_t
    callback = C.WINFUNCTYPE(LRESULT, C.c_int, W.WPARAM, W.LPARAM)
    register = _bind(user, "SetWindowsHookExW", W.HANDLE, C.c_int, callback, W.HMODULE, W.DWORD)
    release = _bind(user, "UnhookWindowsHookEx", W.BOOL, W.HANDLE)
    forward = _bind(user, "CallNextHookEx", LRESULT, W.HANDLE, C.c_int, W.WPARAM, W.LPARAM)
    module = _bind(C.WinDLL("kernel32"), "GetModuleHandleW", W.HMODULE, W.LPCWSTR)(None)

    def observe(kind, offset):
        @callback
        def handle(code, message, event):
            if code == 0:
                try:
                    if not event or _physical(kind, message, W.DWORD.from_address(event + offset).value):
                        activity.set()
                except Exception:
                    activity.set()
            return forward(None, code, message, event)
        return handle

    # Offsets of flags in KBDLLHOOKSTRUCT and MSLLHOOKSTRUCT on Win32 and Win64.
    for kind, hook, offset in (("key", 13, 8), ("mouse", 14, 12)):
        handler = observe(kind, offset)
        token = _require(register(hook, handler, module, 0))
        # Keep each Python callback alive until its native registration is gone.
        stack.callback(lambda token=token, keep=handler: _require(release(token)))


class _Windows:
    def __init__(self, target, stack):
        self.target = target
        self.api = windows.native()
        self.user = u = C.WinDLL("user32", use_last_error=True)
        self.gdi = g = self.api._gdi32
        ptr = C.c_void_p
        _bind(u, "CreateWindowExW", W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD,
              C.c_int, C.c_int, C.c_int, C.c_int, W.HWND, W.HMENU, W.HINSTANCE, ptr)
        _bind(u, "DestroyWindow", W.BOOL, W.HWND)
        _bind(u, "IsWindowVisible", W.BOOL, W.HWND)
        _bind(u, "ShowWindow", W.BOOL, W.HWND, C.c_int)
        _bind(u, "UpdateLayeredWindow", W.BOOL, W.HWND, W.HDC, ptr, ptr, W.HDC, ptr,
              W.DWORD, ptr, W.DWORD)
        _bind(u, "PeekMessageW", W.BOOL, ptr, W.HWND, W.UINT, W.UINT, W.UINT)
        _bind(u, "DispatchMessageW", C.c_ssize_t, ptr)
        _bind(u, "MsgWaitForMultipleObjectsEx", W.DWORD, W.DWORD, ptr, W.DWORD, W.DWORD, W.DWORD)
        _bind(g, "CreateDIBSection", W.HBITMAP, W.HDC, ptr, W.UINT, ptr, W.HANDLE, W.DWORD)
        self.parts = []
        self.visible = 0
        self.current = None
        self.next_check = 0
        # WS_EX_NOACTIVATE | LAYERED | TOOLWINDOW | TRANSPARENT | TOPMOST.
        for _ in range(6):
            hwnd = _require(u.CreateWindowExW(0x080800A8, "STATIC", "", 0x80000000,
                                              0, 0, 1, 1, None, None, None, None))
            stack.callback(u.DestroyWindow, hwnd)
            self.parts.append(hwnd)

    def _paint(self, hwnd, x, y, image):
        from noca_win.native import _BitmapInfo
        g = self.gdi
        info = _BitmapInfo()
        header = info.bmiHeader
        header.biSize = C.sizeof(header)
        header.biWidth, header.biHeight = image.width, -image.height
        header.biPlanes, header.biBitCount = 1, 32
        bits = C.c_void_p()
        with ExitStack() as resources:
            dc = _require(g.CreateCompatibleDC(None))
            resources.callback(g.DeleteDC, dc)
            bitmap = _require(g.CreateDIBSection(dc, C.byref(info), 0, C.byref(bits), None, 0))
            resources.callback(g.DeleteObject, bitmap)
            data = image.tobytes("raw", "BGRa")  # premultiplied alpha
            C.memmove(_require(bits.value), data, len(data))
            old = _require(g.SelectObject(dc, bitmap))
            resources.callback(g.SelectObject, dc, old)
            blend = (C.c_ubyte * 4)(0, 0, 255, 1)
            _require(self.user.UpdateLayeredWindow(
                hwnd, None, C.byref(W.POINT(x, y)), C.byref(W.SIZE(*image.size)), dc,
                C.byref(W.POINT()), 0, C.byref(blend), 2))
            self.user.ShowWindow(hwnd, 8)  # SW_SHOWNA
            _require(self.user.IsWindowVisible(hwnd))

    def _geometry(self, cue):
        hwnd = W.HWND(self.target.handle)
        user = self.api._user32
        pid = W.DWORD()
        if not (user.IsWindowVisible(hwnd) and not user.IsIconic(hwnd)
                and user.GetWindowThreadProcessId(hwnd, C.byref(pid)) and pid.value == self.target.pid):
            raise OSError(_UNAVAILABLE)
        rect = windows.client_rect(self.api, self.target.handle)
        if cue[1] is not None:
            px, py = windows.point_for(dict(zip(("x", "y"), cue[1])), *rect[2:])
            if self.api.window_at_point(rect[0] + px, rect[1] + py)[0] != self.target.handle:
                if cue[0] == "Guide":
                    raise ValueError(_COVERED)
                # The target can still be behind Relay before first activation.
                # Never mark a proposed input over a different program.
                cue = ("Reading", None)
        return rect, cue, user.GetDpiForWindow(hwnd)

    def draw(self, cue):
        self.current = cue
        self.next_check = time.monotonic() + .10
        geometry = self._geometry(cue)
        if self.visible and self.geometry == geometry:
            return
        self.geometry = geometry
        sprites = _sprites(*geometry)
        for hwnd, part in zip(self.parts, sprites):
            self._paint(hwnd, *part)
        for hwnd in self.parts[len(sprites):]:
            self.user.ShowWindow(hwnd, 0)
        self.visible = len(sprites)

    def pump(self):
        msg = W.MSG()
        while self.user.PeekMessageW(C.byref(msg), None, 0, 0, 1):
            if msg.message == 0x12:  # WM_QUIT
                raise OSError(_UNAVAILABLE)
            self.user.DispatchMessageW(C.byref(msg))
        if not all(self.user.IsWindowVisible(h) for h in self.parts[:self.visible]):
            raise OSError(_UNAVAILABLE)
        if self.current and time.monotonic() >= self.next_check:
            self.draw(self.current)

    def wait(self):
        # Wake immediately for native messages rather than delaying every
        # keystroke of a larger SendInput batch by a polling interval.
        if self.user.MsgWaitForMultipleObjectsEx(0, None, 10, 0x04ff, 4) == 0xffffffff:
            raise OSError(_UNAVAILABLE)


@contextmanager
def _display(target, activity):
    with ExitStack() as stack:
        display = _Windows(target, stack)
        _arm(stack, display.user, activity)
        yield display


class _Watch:
    def __init__(self):
        self.activity = threading.Event()
        self.closing = threading.Event()
        self.failed = threading.Event()
        self.updates = SimpleQueue()
        self.beat = time.monotonic()
        self.reason = _UNAVAILABLE

    def check(self):
        if self.activity.is_set():
            raise ValueError(_TAKEOVER)
        if self.failed.is_set() or self.closing.is_set() or time.monotonic() - self.beat > .75:
            raise ValueError(self.reason)

    def show(self, action=None, guide=False):
        self.check()
        drawn = threading.Event()
        self.updates.put((_cue(action, guide), drawn))
        while not drawn.wait(.02):
            self.check()
        self.check()

    def listen(self, target, stop):
        armed = False
        try:
            with _display(target, self.activity) as display:
                while not self.closing.is_set():
                    display.pump()
                    self.check()
                    self.beat = time.monotonic()
                    try:
                        cue, drawn = self.updates.get_nowait()
                    except Empty:
                        display.wait()
                        continue
                    display.draw(cue)
                    armed = True
                    drawn.set()
        except Exception as exc:
            if isinstance(exc, ValueError) and str(exc) == _COVERED:
                self.reason = _COVERED
            self.failed.set()
        finally:
            if not self.closing.is_set():
                self.failed.set()
                if armed:
                    stop()


@contextmanager
def watch(target, stop):
    """Arm takeover before any live step and release native handles on every exit."""
    if sys.platform != "win32":
        raise ValueError("Live Desktop requires Windows.")
    monitor = _Watch()
    thread = threading.Thread(target=monitor.listen, args=(target, stop),
                              name="Relay live guidance", daemon=True)
    try:
        thread.start()
    except RuntimeError:
        raise ValueError(_UNAVAILABLE) from None
    try:
        monitor.show()
        yield monitor
    finally:
        monitor.closing.set()
        thread.join(timeout=1)
