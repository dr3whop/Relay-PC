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
_GAP = "The proposed point falls between displays."
_KEEP_TARGET = object()
_LABELS = {"click": "Clicking", "double_click": "Double-clicking", "scroll": "Scrolling",
           "key": "Pressing a key", "type": "Typing", "point": "Guide"}


class _SelectedWindowChanged(ValueError):
    """The guide lost the selected window identity."""


def _cue(action=None, guide=False, *, step=None, label="", bounds=None):
    """Copy a short visible control label and validated geometry into the listener."""
    if step is not None and (type(step) is not int or not 1 <= step <= 999):
        raise ValueError("Invalid Desktop step number.")
    if action is None and not guide:
        return "Reading", None
    kind = action.get("action") if action else None
    if kind in ("click", "double_click", "scroll", "point"):
        point = action.get("x"), action.get("y")
        if all(type(v) is int and 0 <= v <= 1000 for v in point):
            if step is None:
                return ("Guide" if guide else _LABELS[kind]), point
            verb = {"click": "Click", "double_click": "Double-click",
                    "scroll": "Scroll", "point": "Look at"}[kind]
            caption = " ".join(label.split())[:42] if isinstance(label, str) and label.isprintable() else ""
            if (not isinstance(bounds, (tuple, list)) or len(bounds) != 4
                    or not all(type(n) is int and 0 <= n <= 1000 for n in bounds)
                    or not (bounds[0] <= point[0] <= bounds[2] and bounds[1] <= point[1] <= bounds[3])):
                bounds = None
            return f"{step}. {verb} {caption or 'here'}", point, guide, tuple(bounds) if bounds else None
    elif kind in ("key", "type") and not guide:
        return (f"{step}. " if step is not None else "") + _LABELS[kind], None
    raise ValueError("No valid Desktop point was available.")


def _highlight(rect, cue, dpi):
    """Use identical screen geometry for rendering and click hit testing."""
    x, y, width, height = rect
    point = cue[1]
    px, py = windows.point_for(dict(zip(("x", "y"), point)), width, height)
    scale = min(3, max(1, dpi / 96))
    if len(cue) > 2 and cue[3]:
        left, top, right, bottom = cue[3]
        start = windows.point_for(dict(x=left, y=top), width, height)
        end = windows.point_for(dict(x=right, y=bottom), width, height)
        w, h = end[0] - start[0] + 1, end[1] - start[1] + 1
        if 12 <= w <= 640 * scale and 12 <= h <= 320 * scale:
            return (x + start[0], y + start[1], w, h), True
    radius = round(20 * scale)
    return (x + px - radius, y + py - radius, 2 * radius + 1, 2 * radius + 1), False


def _sprites(rect, cue, dpi, badge_rect=None):
    """Four slim edges, a compact badge and an optional ring. No screen-sized buffer."""
    x, y, width, height = rect
    label, point = cue[:2]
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
    guide = len(cue) > 2 and cue[2]
    hint = "Esc to dismiss" if guide else "Esc or Ctrl+Shift+F8 to stop"
    text = f"Relay   /   {label}     ·     {hint}"
    h = round(34 * scale)
    w = round(font.getlength(text) + 46 * scale)
    pill = Image.new("RGBA", (w, h))
    pen = ImageDraw.Draw(pill)
    pen.rounded_rectangle((0, 0, w - 1, h - 1), radius=h // 2,
                          fill="#102435", outline=accent, width=max(1, round(scale)))
    pen.ellipse((h * .38, h * .38, h * .62, h * .62), fill=accent)
    pen.text((h * .87, h // 2), text, anchor="lm", font=font, fill="white")
    # The center of the virtual desktop can be in a gap between monitors.
    bx, by, bw, bh = badge_rect or rect
    top = by + 3 * edge
    if point is not None:
        (left, target_top, w_target, h_target), box = _highlight(rect, cue, dpi)
        if top + h + edge > target_top:
            top = by + bh - h - 3 * edge
            if top <= target_top + h_target:
                top = by + bh + edge
    images.append((bx + max(0, (bw - w) // 2), top, pill))
    if point is not None:
        marker = Image.new("RGBA", (w_target, h_target))
        pen = ImageDraw.Draw(marker)
        outline = pen.rounded_rectangle if box else pen.ellipse
        shape = {"radius": 2 * edge} if box else {}
        outline((0, 0, w_target - 1, h_target - 1), outline="#102435", width=3 * edge, **shape)
        outline((edge, edge, w_target - 1 - edge, h_target - 1 - edge),
                outline=accent, width=edge, **shape)
        images.append((left, target_top, marker))
    return images


def _physical(device, message, flags):
    if device == "key":
        return message in (0x100, 0x104) and not flags & 0x10  # LLKHF_INJECTED
    # Only wheel and button-down signal takeover. Motion and releases are harmless.
    return message in (0x201, 0x204, 0x207, 0x20a, 0x20b, 0x20e) and not flags & 1


def _require(result):
    if not result:
        raise OSError(_UNAVAILABLE)
    return result


def _bind(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.argtypes, fn.restype = args, result
    return fn


def _arm(stack, user, activity, dismiss):
    """Read key and click positions only while a dismissible guide is visible."""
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
                        if not event or not dismiss(kind, message, event):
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
        self.desktop_layout = None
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
        self.dismiss_requested = False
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

    def _desktop_geometry(self, cue):
        _require(self.api.session_snapshot().interactive)
        layout = self.api.screen_geometry()
        # Never reinterpret an old proposal after display reconfiguration.
        _require(self.desktop_layout is None or layout == self.desktop_layout)
        self.desktop_layout = layout
        bounds = layout.virtual_bounds
        _require(-32768 <= bounds.x < bounds.right <= 32767
                 and -32768 <= bounds.y < bounds.bottom <= 32767)
        main = _require(next((d for d in layout.displays if d.primary), None))
        if cue[1] is not None:
            dx, dy = windows.point_for(dict(zip(("x", "y"), cue[1])), bounds.width, bounds.height)
            if not any(d.bounds.contains(bounds.x + dx, bounds.y + dy) for d in layout.displays):
                raise ValueError(_GAP)
        badge = main.bounds
        return ((bounds.x, bounds.y, bounds.width, bounds.height), cue, round(96 * main.scale),
                (badge.x, badge.y, badge.width, badge.height))

    def _geometry(self, cue):
        if self.target is None:
            return self._desktop_geometry(cue)
        hwnd = W.HWND(self.target.handle)
        user = self.api._user32
        pid = W.DWORD()
        if not (user.IsWindowVisible(hwnd) and not user.IsIconic(hwnd)
                and user.GetWindowThreadProcessId(hwnd, C.byref(pid))):
            if not user.IsWindow(hwnd):
                raise _SelectedWindowChanged(windows._CHANGED)
            raise OSError(_UNAVAILABLE)
        if pid.value != self.target.pid:
            raise _SelectedWindowChanged(windows._CHANGED)
        rect = windows.client_rect(self.api, self.target.handle)
        if cue[1] is not None:
            px, py = windows.point_for(dict(zip(("x", "y"), cue[1])), *rect[2:])
            if self.api.window_at_point(rect[0] + px, rect[1] + py)[0] != self.target.handle:
                if cue[0] == "Guide" or (len(cue) > 2 and cue[2]):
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

    def guide_input(self, kind, message, event):
        cue = self.current
        if not cue or len(cue) < 3 or not cue[2] or not self.visible:
            return False
        if kind == "key":
            dismiss = W.DWORD.from_address(event).value == 0x1b  # Escape
        elif message == 0x201:  # WM_LBUTTONDOWN
            point = W.POINT.from_address(event)
            rect, cue, dpi = self.geometry[:3]
            (left, top, width, height), _ = _highlight(rect, cue, dpi)
            dismiss = left <= point.x < left + width and top <= point.y < top + height
        else:
            return False
        if dismiss:
            self.dismiss_requested = True
        return dismiss

    def pump(self):
        msg = W.MSG()
        while self.user.PeekMessageW(C.byref(msg), None, 0, 0, 1):
            if msg.message == 0x12:  # WM_QUIT
                raise OSError(_UNAVAILABLE)
            self.user.DispatchMessageW(C.byref(msg))
        if self.dismiss_requested:
            for hwnd in self.parts[:self.visible]:
                self.user.ShowWindow(hwnd, 0)
            self.dismiss_requested = False
            self.current = None
            self.visible = 0
            return True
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
        _arm(stack, display.user, activity, display.guide_input)
        yield display


class _Watch:
    def __init__(self, *, entire=False):
        self.entire = entire
        self.activity = threading.Event()
        self.guide_done = threading.Event()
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

    def show(self, action=None, guide=False, *, step=None, label="", bounds=None):
        self.check()
        cue = _cue(action, guide, step=step, label=label, bounds=bounds)
        self.guide_done.clear()
        self._update(cue)

    def dismissed(self):
        return self.guide_done.is_set()

    def game(self, direction, moves, highest, notice=""):
        self.check()
        if direction not in ("Left","Right","Up","Down","Paused"):
            raise ValueError("Invalid game direction.")
        self._update((notice[:100] or f"2048 · {moves} moves · Top {highest} · {direction}",None))

    def retarget(self, target):
        """Change the visual reference without dropping either takeover listener."""
        self.check()
        if not self.entire:
            raise ValueError("A selected-window guide cannot change its target.")
        self._update(_cue(), target)

    def _update(self, cue, target=_KEEP_TARGET):
        drawn = threading.Event()
        self.updates.put((target, cue, drawn))
        while not drawn.wait(.02):
            self.check()
        self.check()

    def listen(self, target, stop):
        armed = False
        try:
            with _display(target, self.activity) as display:
                while not self.closing.is_set():
                    if display.pump() is True:
                        self.guide_done.set()
                    self.check()
                    self.beat = time.monotonic()
                    try:
                        new_target, cue, drawn = self.updates.get_nowait()
                    except Empty:
                        display.wait()
                        continue
                    if new_target is not _KEEP_TARGET:
                        display.target = new_target
                    display.draw(cue)
                    armed = True
                    drawn.set()
        except Exception as exc:
            if isinstance(exc, _SelectedWindowChanged):
                self.reason = windows._CHANGED
            elif isinstance(exc, ValueError) and str(exc) in (_COVERED, _GAP):
                self.reason = str(exc)
            self.failed.set()
        finally:
            if not self.closing.is_set():
                self.failed.set()
                if armed:
                    stop()


@contextmanager
def watch(target, stop):
    """Arm once for a window or, with None, an authorized entire-desktop job."""
    if sys.platform != "win32":
        raise ValueError("Live Desktop requires Windows.")
    monitor = _Watch(entire=target is None)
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
