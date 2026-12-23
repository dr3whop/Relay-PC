"""Temporarily reserve Ctrl+Shift+F8 for one automatic Desktop job."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import sys
import threading


_ID = 1
_WM_HOTKEY = 0x0312
_MODIFIERS = 0x0002 | 0x0004 | 0x4000  # MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT
_VK_F8 = 0x77
_UNAVAILABLE = ("Could not reserve Ctrl+Shift+F8 to stop Desktop. "
                "Free that shortcut or use individual step reviews.")


def _user32():
    api = ctypes.WinDLL("user32", use_last_error=True)
    api.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    api.RegisterHotKey.restype = wintypes.BOOL
    api.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    api.UnregisterHotKey.restype = wintypes.BOOL
    api.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                 wintypes.UINT, wintypes.UINT, wintypes.UINT]
    api.PeekMessageW.restype = wintypes.BOOL
    return api


@contextmanager
def emergency_stop(callback):
    """Arm the shortcut before yielding. Stop the job once if the listener fails."""
    if sys.platform != "win32":
        raise ValueError("The Desktop emergency stop shortcut requires Windows.")
    ready = threading.Event()
    closing = threading.Event()
    registered = False

    def listen():
        nonlocal registered
        try:
            api = _user32()
            msg = wintypes.MSG()
            # NULL registers on this thread. Read only its hotkey notifications.
            registered = bool(api.RegisterHotKey(None, _ID, _MODIFIERS, _VK_F8))
        except Exception:
            return
        finally:
            ready.set()
        if not registered:
            return
        try:
            while not closing.is_set():
                if api.PeekMessageW(ctypes.byref(msg), -1, _WM_HOTKEY, _WM_HOTKEY, 1):
                    if msg.message == _WM_HOTKEY and msg.wParam == _ID:
                        break
                else:
                    closing.wait(.02)
        except Exception:
            # A broken listener must stop the job as well.
            pass
        finally:
            try:
                if not closing.is_set():
                    callback()
            finally:
                api.UnregisterHotKey(None, _ID)

    thread = threading.Thread(target=listen, name="Desktop stop shortcut", daemon=True)
    try:
        thread.start()
    except RuntimeError:
        raise ValueError(_UNAVAILABLE) from None
    try:
        if not ready.wait(3) or not registered:
            raise ValueError(_UNAVAILABLE)
        yield
    finally:
        closing.set()
        thread.join(timeout=1)
