"""One HWND via Windows.Graphics.Capture in Relay's bounded capture subprocess.

Use the Windows SDK COM ABI directly so the fallback needs no extra runtime.
No monitor capture, screen DC, persistent session or border suppression.
"""
import atexit
from contextlib import ExitStack
import ctypes as c
from ctypes import wintypes
import time
from uuid import UUID

from PIL import Image


_PTR, _UINT, _HR = c.c_void_p, c.c_uint32, c.c_int32
_BGRA8 = 87  # DXGI_FORMAT_B8G8R8A8_UNORM
_INTEROP = "3628e81b-3cac-4c60-b7f4-23ce0e0c3356"
_ITEM = "79c3f95b-31f7-4ec2-a464-632ef5d30760"
_POOL_STATICS2 = "589b103f-6bbc-5df5-a991-02e28b3b66d5"
_SESSION2 = "2c39ae40-7d2e-5044-804e-8b6799d4cf9e"
_CLOSABLE = "30d5a829-7fa4-4026-83bb-d75bae4ea99e"
_DXGI_DEVICE = "54ec77fa-1377-44e6-8c32-88fd5f44c84c"
_DXGI_ACCESS = "a9b3d012-3df2-4ee3-b8d1-8695f457d3c1"
_TEXTURE2D = "6f15aaf2-d208-4e89-9ab4-489535d34f9c"


class _Size(c.Structure):
    _fields_ = [("width", c.c_int32), ("height", c.c_int32)]


class _Mapped(c.Structure):
    _fields_ = [("data", _PTR), ("pitch", _UINT), ("depth", _UINT)]


def _iid(value):
    return c.byref((c.c_ubyte * 16).from_buffer_copy(UUID(value).bytes_le))


def _checked(hr):
    if hr < 0:
        raise ValueError(f"Windows Graphics Capture failed (0x{hr & 0xffffffff:08x}).")


def _call(obj, slot, *args, result=_HR):
    """COM slots include IUnknown (3) and, for WinRT interfaces, IInspectable (3)."""
    table = c.cast(obj, c.POINTER(c.POINTER(_PTR)))[0]
    types = [_UINT if isinstance(arg, int) else _Size if isinstance(arg, _Size) else _PTR for arg in args]
    value = c.WINFUNCTYPE(result, _PTR, *types)(table[slot])(obj, *args)
    if result is _HR:
        _checked(value)


def _own(stack, obj):
    if not obj:
        raise ValueError("Windows did not supply the requested capture surface.")
    stack.callback(_call, obj, 2, result=_UINT)  # IUnknown::Release
    return obj


def _interface(stack, obj, slot, *args, close=False):
    out = _PTR()
    _call(obj, slot, *args, c.byref(out))
    _own(stack, out)
    if close:
        closer = _interface(stack, out, 0, _iid(_CLOSABLE))
        stack.callback(_call, closer, 6)
    return out


def _factory(stack, runtime, name, interface):
    name = "Windows.Graphics.Capture." + name
    string, out = _PTR(), _PTR()
    _checked(runtime.WindowsCreateString(c.c_wchar_p(name), len(name), c.byref(string)))
    try:
        _checked(runtime.RoGetActivationFactory(string, _iid(interface), c.byref(out)))
    finally:
        runtime.WindowsDeleteString(string)
    return _own(stack, out)


def _client_origin(api, hwnd, width, height, size):
    """Accept only an exact frame extent and a client area wholly inside it."""
    rect, point = wintypes.RECT(), wintypes.POINT()
    user = api._user32
    if (not user.GetClientRect(hwnd, c.byref(rect)) or (rect.right, rect.bottom) != (width, height)
            or not user.ClientToScreen(hwnd, c.byref(point))):
        raise ValueError("Window size changed during graphics capture.")
    if (width, height) == (size.width, size.height):
        return 0, 0
    bounds = api._window_bounds(hwnd)
    if bounds and (bounds.width, bounds.height) == (size.width, size.height):
        left, top = bounds.x, bounds.y
    else:
        from noca_win.native import _Rect
        whole = _Rect()
        if not user.GetWindowRect(hwnd, c.byref(whole)) or (
                whole.right-whole.left, whole.bottom-whole.top) != (size.width, size.height):
            raise ValueError("Window frame changed during graphics capture.")
        left, top = whole.left, whole.top
    x, y = point.x-left, point.y-top
    if not (0 <= x <= size.width-width and 0 <= y <= size.height-height):
        raise ValueError("The captured client area was outside the window.")
    return x, y


def _pixels(mapped, width, height):
    if not mapped.data or not width*4 <= mapped.pitch <= 131072:
        raise ValueError("Windows returned an invalid graphics surface.")
    # Only read the actual pixels, excluding any GPU row alignment padding.
    rows = [c.string_at(mapped.data + row*mapped.pitch, width*4) for row in range(height)]
    return Image.frombytes("RGB", (width, height), b"".join(rows), "raw", "BGRX")


def _read_frame(stack, device, context, frame, size, origin, width, height):
    actual = _Size()
    _call(frame, 8, c.byref(actual))  # ContentSize
    if (actual.width, actual.height) != (size.width, size.height):
        raise ValueError("Window size changed during graphics capture.")
    surface = _interface(stack, frame, 6)
    access = _interface(stack, surface, 0, _iid(_DXGI_ACCESS))
    texture = _interface(stack, access, 3, _iid(_TEXTURE2D))
    desc = (_UINT * 11)()  # D3D11_TEXTURE2D_DESC
    _call(texture, 10, c.byref(desc), result=None)  # GetDesc
    if desc[0] < size.width or desc[1] < size.height or desc[4] != _BGRA8 or desc[5] != 1:
        raise ValueError("Windows returned an incompatible graphics texture.")
    # A staging texture restricted to the client area, D3D11_CPU_ACCESS_READ.
    desc[:] = (width, height, 1, 1, _BGRA8, 1, 0, 3, 0, 0x20000, 0)
    staging = _interface(stack, device, 5, c.byref(desc), None)  # CreateTexture2D
    x, y = origin
    box = (_UINT * 6)(x, y, 0, x+width, y+height, 1)
    _call(context, 46, staging, 0, 0, 0, 0, texture, 0, c.byref(box), result=None)  # CopySubresourceRegion
    mapped = _Mapped()
    _call(context, 14, staging, 0, 1, 0, c.byref(mapped))  # Map for reading
    try:
        return _pixels(mapped, width, height)
    finally:
        _call(context, 15, staging, 0, result=None)  # Unmap


def _capture(api, hwnd, width, height):
    runtime, d3d = c.WinDLL("combase"), c.WinDLL("d3d11")
    with ExitStack() as stack:
        _checked(runtime.RoInitialize(1))  # RO_INIT_MULTITHREADED
        # This helper runs once on the capture child's main thread. Let WinRT's
        # free-threaded frame callbacks drain while the child encodes its JPEG.
        # Tearing down the last COM apartment inside Close can crash that worker.
        atexit.register(runtime.RoUninitialize)
        factory = _factory(stack, runtime, "GraphicsCaptureItem", _INTEROP)
        item = _interface(stack, factory, 3, hwnd, _iid(_ITEM))  # CreateForWindow
        size = _Size()
        _call(item, 7, c.byref(size))
        if min(size.width,size.height) < 1 or max(size.width,size.height) > 16384 or size.width*size.height > 36_000_000:
            raise ValueError("Invalid capture frame size.")
        origin = _client_origin(api, hwnd, width, height, size)
        device, context, winrt_device = _PTR(), _PTR(), _PTR()
        # D3D_DRIVER_TYPE_HARDWARE, D3D11_CREATE_DEVICE_BGRA_SUPPORT, D3D11_SDK_VERSION
        _checked(d3d.D3D11CreateDevice(None, 1, None, 32, None, 0, 7,
                                       c.byref(device), None, c.byref(context)))
        _own(stack, device)
        _own(stack, context)
        dxgi = _interface(stack, device, 0, _iid(_DXGI_DEVICE))
        _checked(d3d.CreateDirect3D11DeviceFromDXGIDevice(dxgi, c.byref(winrt_device)))
        _own(stack, winrt_device)
        statics = _factory(stack, runtime, "Direct3D11CaptureFramePool", _POOL_STATICS2)
        pool = _interface(stack, statics, 6, winrt_device, _BGRA8, 1, size, close=True)  # CreateFreeThreaded
        session = _interface(stack, pool, 10, item, close=True)
        try:
            session2 = _interface(stack, session, 0, _iid(_SESSION2))
            _call(session2, 7, 0)  # Hide cursor if supported. Keep the OS capture indicator.
        except ValueError:
            pass
        _call(session, 6)  # StartCapture
        deadline = time.monotonic() + 1.5
        frame = _PTR()
        while not frame:
            _call(pool, 7, c.byref(frame))  # TryGetNextFrame
            if not frame:
                if time.monotonic() >= deadline:
                    raise ValueError("Windows did not deliver a frame in time.")
                time.sleep(.03)
        _own(stack, frame)
        closer = _interface(stack, frame, 0, _iid(_CLOSABLE))
        stack.callback(_call, closer, 6)
        image = _read_frame(stack, device, context, frame, size, origin, width, height)
        if _client_origin(api, hwnd, width, height, size) != origin:
            raise ValueError("The window client area changed during capture.")
        return image


def capture_client(api, selected, width, height):
    """The caller verifies the selected window identity before and after capture."""
    if (not selected.handle or min(width, height) < 32 or max(width, height) > 16384
            or width*height > 32_000_000):
        raise ValueError("Invalid capture window or client dimensions.")
    try:
        image = _capture(api, wintypes.HWND(selected.handle), width, height)
    except (OSError, AttributeError, c.ArgumentError) as exc:
        raise ValueError("Windows Graphics Capture is unavailable for this window.") from exc
    if max(hi-lo for lo, hi in image.getextrema()) < 8:
        raise ValueError("Windows Graphics Capture returned a blank window.")
    return image
