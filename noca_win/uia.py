"""Bounded Windows UI Automation observations for an already verified window."""
from contextlib import ExitStack, contextmanager
import ctypes
from ctypes import wintypes
from uuid import UUID


_POINTER = ctypes.c_void_p
_OUT = ctypes.POINTER(_POINTER)
_AUTOMATION = UUID('E22AD333-B25F-460C-83D0-0581107395C9').bytes_le
_AUTOMATION_2 = UUID('34723AFF-0C9D-49D0-9896-7AB52DF8CD8A').bytes_le
_TEXT = UUID('32EBA289-3583-42C9-9C59-3B6D9A1E9B6A').bytes_le
_ACTIONS = {50000, 50002, 50003, 50004, 50005, 50007, 50011, 50013, 50019, 50030, 50031}


def _method(obj, index, result, *args):
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(_POINTER))).contents
    return ctypes.WINFUNCTYPE(result, _POINTER, *args)(table[index])


def _call(obj, index, *args):
    function = _method(obj, index, ctypes.HRESULT, *(kind for kind, _ in args))
    if function(obj, *(value for _, value in args)) < 0:
        raise OSError('Windows did not return an accessible control.')


def _release(obj):
    _method(obj, 2, ctypes.c_ulong)(obj)


def _element(stack, obj, index, *args):
    result = _POINTER()
    _call(obj, index, *args, (_OUT, ctypes.byref(result)))
    if result:
        stack.callback(_release, result)
    return result


def _property(obj, index, value):
    _call(obj, index, (ctypes.POINTER(type(value)), ctypes.byref(value)))
    return value.value


@contextmanager
def _client():
    ole = ctypes.OleDLL('ole32')
    ole.CoInitializeEx(None, 0)
    try:
        with ExitStack() as stack:
            client = _POINTER()
            ole.CoCreateInstance(_AUTOMATION, None, 1, _AUTOMATION_2, ctypes.byref(client))
            stack.callback(_release, client)
            _call(client, 61, (wintypes.DWORD, 300))  # UIAutomation2 connection timeout, milliseconds.
            _call(client, 63, (wintypes.DWORD, 300))  # UIAutomation2 transaction timeout, milliseconds.
            yield stack, client
    finally:
        ole.CoUninitialize()


@contextmanager
def pointer_target(point, pid):
    """Yield an accessible point and an identity check, or None for a provider without controls."""
    with ExitStack() as connection:
        try:
            stack, client = connection.enter_context(_client())
            target = _element(stack, client, 7, (wintypes.POINT, wintypes.POINT(*point)))
            if not target or _property(target, 20, ctypes.c_int()) != pid:
                raise OSError('This window has no accessible control at the proposed point.')
            if (_property(target, 21, ctypes.c_int()) not in _ACTIONS
                    or not _property(target, 28, wintypes.BOOL()) or _property(target, 35, wintypes.BOOL())):
                raise OSError('No eligible accessible target.')
            pos, available = wintypes.POINT(), wintypes.BOOL()
            _call(target, 84, (ctypes.POINTER(wintypes.POINT), ctypes.byref(pos)),
                  (ctypes.POINTER(wintypes.BOOL), ctypes.byref(available)))
            if not available.value:
                raise OSError('No accessible clickable point.')
        except (AttributeError, OSError):
            yield None
            return

        def same_at(xy):
            try:
                with ExitStack() as observed:
                    current = _element(observed, client, 7, (wintypes.POINT, wintypes.POINT(*xy)))
                    if not current:
                        return False
                    same = wintypes.BOOL()
                    _call(client, 3, (_POINTER, target), (_POINTER, current),
                          (ctypes.POINTER(wintypes.BOOL), ctypes.byref(same)))
                    return bool(same.value)
            except OSError:
                return False

        yield (pos.x, pos.y), same_at


def selected_text(pid, guard, maximum=1800):
    """Read a bounded, non-password selection from the current approved window."""
    try:
        guard()
        with _client() as (stack, client):
            target = _element(stack, client, 8)
            if (not target or _property(target, 20, ctypes.c_int()) != pid
                    or _property(target, 35, wintypes.BOOL()) or not _property(target, 26, wintypes.BOOL())):
                return ''
            pattern = _element(stack, target, 14, (ctypes.c_int, 10014), (ctypes.c_char_p, _TEXT))
            if not pattern:
                return ''
            selections = _element(stack, pattern, 5)
            if not selections or not _property(selections, 3, ctypes.c_int()):
                return ''
            selected = _element(stack, selections, 4, (ctypes.c_int, 0))
            if not selected:
                return ''
            buffer = _POINTER()
            _call(selected, 12, (ctypes.c_int, maximum), (_OUT, ctypes.byref(buffer)))
            if not buffer:
                return ''
            try:
                guard()
                return ctypes.wstring_at(buffer).strip()
            finally:
                free = ctypes.OleDLL('oleaut32').SysFreeString
                free.argtypes = [_POINTER]
                free.restype = None
                free(buffer)
    except (AttributeError, OSError):
        return ''


def read_window_context(target, guard):
    """Read the approved foreground window title and a bounded selection for draft review."""
    guard()
    text = selected_text(target.pid, guard)
    guard()
    return target.name + ("\n" + text if text else ""), bool(text)
