"""Manage local launcher readiness and desktop stop listeners."""
from contextlib import contextmanager, ExitStack
import ctypes
from ctypes import wintypes
import errno
import socket
import subprocess
import sys
import threading
import time


_ID = 1
_WM_HOTKEY = 0x0312
_MODIFIERS = 0x0002 | 0x0004 | 0x4000  # MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT
_VK_F8 = 0x77
_VK_ESCAPE = 0x1b
_ESC_UNAVAILABLE = "Could not listen for Escape. Check the Windows desktop and try again."
_UNAVAILABLE = ("Could not reserve Ctrl+Shift+F8 to stop Desktop. "
                "Free that shortcut or use individual step reviews.")


def lm_studio_reachable():
    """Check the local TCP port without loading a model or reading HTTP."""
    try:
        with socket.create_connection(("127.0.0.1", 1234), timeout=0.25):
            return True
    except OSError:
        return False


def start_lm_studio_server(command):
    """Bound the CLI startup and confirm the server actually opened its port."""
    try:
        subprocess.run([*command, "server", "start", "--bind", "127.0.0.1", "--port", "1234"],
                       check=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        # The GUI or another launcher might have opened the port in the meantime.
        return lm_studio_reachable()
    for attempt in range(4):
        if lm_studio_reachable():
            return True
        if attempt < 3:
            time.sleep(0.15)
    return False


def relay_port_available(port=8765):
    """Give a closing Relay listener a brief chance to release its socket."""
    for attempt in range(4):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                if sys.platform == "win32":
                    listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                listener.bind(("127.0.0.1", port))
                return True
        except OSError as error:
            # Windows can report access denied for another exclusive socket.
            if getattr(error, "winerror", error.errno) not in (
                10013, 10048, errno.EACCES, errno.EADDRINUSE
            ):
                return False
            if attempt < 3:
                time.sleep(0.2)
    return False


def _user32():
    api = ctypes.WinDLL("user32", use_last_error=True)
    api.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    api.RegisterHotKey.restype = wintypes.BOOL
    api.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    api.UnregisterHotKey.restype = wintypes.BOOL
    api.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                 wintypes.UINT, wintypes.UINT, wintypes.UINT]
    api.PeekMessageW.restype = wintypes.BOOL
    api.MsgWaitForMultipleObjectsEx.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE),
                                               wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
    api.MsgWaitForMultipleObjectsEx.restype = wintypes.DWORD
    return api


def _escape_filter(trigger, forward):
    """Signal once on physical Esc down. Always pass the event to Windows."""
    def handle(code, message, event):
        if code == 0 and message in (0x0100, 0x0104):  # WM_KEYDOWN, WM_SYSKEYDOWN
            try:
                # KBDLLHOOKSTRUCT: flags at byte 8, virtual key at byte 0.
                # Never store keys, translate text or run a job callback in a hook.
                if not event:
                    trigger.set()
                elif not wintypes.DWORD.from_address(event + 8).value & 0x12:
                    if wintypes.DWORD.from_address(event).value == _VK_ESCAPE:
                        trigger.set()
            except Exception:
                trigger.set()
        return forward(None, code, message, event)
    return handle


@contextmanager
def _escape_hook(api, trigger):
    """One transient nonexclusive hook. Overlapping session and job hooks can chain."""
    result = ctypes.c_ssize_t
    handler = ctypes.WINFUNCTYPE(result, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel.GetModuleHandleW.restype = wintypes.HMODULE
    api.SetWindowsHookExW.argtypes = [ctypes.c_int, handler, wintypes.HMODULE, wintypes.DWORD]
    api.SetWindowsHookExW.restype = wintypes.HANDLE
    api.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    api.CallNextHookEx.restype = result
    api.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
    api.UnhookWindowsHookEx.restype = wintypes.BOOL
    observe = handler(_escape_filter(trigger, api.CallNextHookEx))
    token = api.SetWindowsHookExW(13, observe, kernel.GetModuleHandleW(None), 0)
    if not token:
        raise OSError(_ESC_UNAVAILABLE)
    try:
        yield
    finally:
        # Keep 'observe' alive on this stack until removal on the owning thread.
        api.UnhookWindowsHookEx(token)


@contextmanager
def _watch(callback, *, shortcut):
    if sys.platform != "win32":
        raise ValueError("The Desktop emergency stop shortcut requires Windows.")
    ready = threading.Event()
    closing = threading.Event()
    released = threading.Event()
    trigger = threading.Event()
    armed = False
    error = _UNAVAILABLE if shortcut else _ESC_UNAVAILABLE

    def listen():
        nonlocal armed, error
        try:
            with ExitStack() as stack:
                api = _user32()
                msg = wintypes.MSG()
                if shortcut:
                    if not api.RegisterHotKey(None, _ID, _MODIFIERS, _VK_F8):
                        return
                    stack.callback(api.UnregisterHotKey, None, _ID)
                error = _ESC_UNAVAILABLE
                stack.enter_context(_escape_hook(api, trigger))
                armed = True
                ready.set()
                while not closing.is_set() and not trigger.is_set():
                    # PeekMessage dispatches synchronous low-level hooks. Wait for
                    # native events instead of adding a sleep to every keystroke.
                    if api.PeekMessageW(ctypes.byref(msg), -1, _WM_HOTKEY, _WM_HOTKEY, 1):
                        if shortcut and msg.message == _WM_HOTKEY and msg.wParam == _ID:
                            break
                    elif not trigger.is_set():
                        if api.MsgWaitForMultipleObjectsEx(0, None, 15, 0x04ff, 4) == 0xffffffff:
                            raise OSError(_ESC_UNAVAILABLE)
        except Exception:
            # Fail closed if setup fails or a running listener breaks.
            pass
        finally:
            # ExitStack has removed the hook and hotkey on their owning thread.
            # A stop callback can still be waiting for the caller's Relay lock.
            released.set()
            ready.set()
            if armed and not closing.is_set():
                callback()

    thread = threading.Thread(target=listen, name="Relay Escape listener", daemon=True)
    try:
        thread.start()
    except RuntimeError:
        raise ValueError(error) from None
    try:
        if not ready.wait(3) or not armed:
            raise ValueError(error)
        yield
    finally:
        closing.set()
        if threading.current_thread() is not thread:
            released.wait(timeout=1)


def emergency_stop(callback):
    """Arm both Escape and the backup shortcut for one automatic Desktop task."""
    return _watch(callback, shortcut=True)


def escape_stop(callback):
    """Keep Escape available throughout a standalone conversation, including idle time."""
    return _watch(callback, shortcut=False)
