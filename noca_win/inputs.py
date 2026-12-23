# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
# Modified for Relay from NVIDIA/NOCA v0.0.1. Retained Windows batch
# construction and submission only. Inlined MouseButton from contracts/scalars.py
# and renamed _WindowsSendInputBackend to WindowsInput.
"""Win32 SendInput primitives. The caller owns authorization and input cleanup."""

from __future__ import annotations

import ctypes
import platform
from enum import Enum


class MouseButton(str, Enum):
    LEFT = "left"
    RIGHT = "right"
    MIDDLE = "middle"


_INPUT_MOUSE = 0
_INPUT_KEYBOARD = 1
_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004
_KEYEVENTF_SCANCODE = 0x0008
_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_MIDDLEDOWN = 0x0020
_MOUSEEVENTF_MIDDLEUP = 0x0040
_MOUSEEVENTF_WHEEL = 0x0800
_MOUSEEVENTF_HWHEEL = 0x1000
_MOUSEEVENTF_VIRTUALDESK = 0x4000
_MOUSEEVENTF_ABSOLUTE = 0x8000
_WHEEL_DELTA = 120
_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79


class _KeyBdInput(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class _MouseInput(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class _HardwareInput(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_uint16),
        ("wParamH", ctypes.c_uint16),
    ]


class _InputUnion(ctypes.Union):
    _fields_ = [
        ("ki", _KeyBdInput),
        ("mi", _MouseInput),
        ("hi", _HardwareInput),
    ]


class _Input(ctypes.Structure):
    _anonymous_ = ("value",)
    _fields_ = [("type", ctypes.c_uint32), ("value", _InputUnion)]


_WINDOWS_VK_CODES = {
    "enter": 0x0D,
    "return": 0x0D,
    "space": 0x20,
    "tab": 0x09,
    "backspace": 0x08,
    "delete": 0x2E,
    "esc": 0x1B,
    "escape": 0x1B,
    "shift": 0x10,
    "ctrl": 0xA2,
    "control": 0xA2,
    "alt": 0xA4,
    "win": 0x5B,
    "command": 0x5B,
    "cmd": 0x5B,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "insert": 0x2D,
    "capslock": 0x14,
    "numlock": 0x90,
    **{f"f{index}": 0x6F + index for index in range(1, 13)},
}


_WINDOWS_EXTENDED_KEYS = {
    "command",
    "cmd",
    "delete",
    "down",
    "end",
    "home",
    "insert",
    "left",
    "pagedown",
    "pageup",
    "right",
    "up",
    "win",
}


class WindowsInput:
    """Build records without side effects. Only submit_batch sends events."""

    def __init__(self, *, user32=None, send_input=None) -> None:
        if user32 is None:
            if platform.system() != "Windows":
                raise RuntimeError("SendInput is available only on Windows")
            user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32 = user32
        self._send_input = send_input or getattr(user32, "SendInput")
        try:
            self._send_input.argtypes = [
                ctypes.c_uint,
                ctypes.POINTER(_Input),
                ctypes.c_int,
            ]
            self._send_input.restype = ctypes.c_uint
        except (AttributeError, TypeError):
            pass

    def probe(self) -> bool:
        return (
            callable(self._send_input)
            and callable(getattr(self._user32, "MapVirtualKeyW", None))
            and callable(getattr(self._user32, "GetSystemMetrics", None))
        )

    @staticmethod
    def _virtual_key(key: str) -> int | None:
        normalized = key.lower()
        if normalized in _WINDOWS_VK_CODES:
            return _WINDOWS_VK_CODES[normalized]
        if len(key) == 1 and key.isascii() and key.isalnum():
            return ord(key.upper())
        return None

    def _scan_code(self, key: str) -> int | None:
        virtual_key = self._virtual_key(key)
        if virtual_key is None:
            return None
        scan_code = int(self._user32.MapVirtualKeyW(virtual_key, 0))
        return scan_code or None

    def submit_batch(self, records: tuple[_Input, ...]) -> int:
        if not records:
            return 0
        record_array = (_Input * len(records))(*records)
        return int(
            self._send_input(
                len(records),
                record_array,
                ctypes.sizeof(_Input),
            )
        )

    @staticmethod
    def _absolute_coordinate(offset: int, extent: int) -> int:
        if extent <= 1:
            return 0
        span = extent - 1
        return (offset * 65_535 + span // 2) // span

    def move_record(self, x: int, y: int) -> _Input | None:
        left = int(self._user32.GetSystemMetrics(_SM_XVIRTUALSCREEN))
        top = int(self._user32.GetSystemMetrics(_SM_YVIRTUALSCREEN))
        width = int(self._user32.GetSystemMetrics(_SM_CXVIRTUALSCREEN))
        height = int(self._user32.GetSystemMetrics(_SM_CYVIRTUALSCREEN))
        if width <= 0 or height <= 0:
            return None
        if not (
            left <= x < left + width
            and top <= y < top + height
        ):
            return None
        absolute_x = self._absolute_coordinate(x - left, width)
        absolute_y = self._absolute_coordinate(y - top, height)
        return _Input(
            type=_INPUT_MOUSE,
            mi=_MouseInput(
                absolute_x,
                absolute_y,
                0,
                _MOUSEEVENTF_MOVE
                | _MOUSEEVENTF_VIRTUALDESK
                | _MOUSEEVENTF_ABSOLUTE,
                0,
                None,
            ),
        )

    @staticmethod
    def _button_flag(button: MouseButton, *, up: bool) -> int:
        flags = {
            (MouseButton.LEFT, False): _MOUSEEVENTF_LEFTDOWN,
            (MouseButton.LEFT, True): _MOUSEEVENTF_LEFTUP,
            (MouseButton.RIGHT, False): _MOUSEEVENTF_RIGHTDOWN,
            (MouseButton.RIGHT, True): _MOUSEEVENTF_RIGHTUP,
            (MouseButton.MIDDLE, False): _MOUSEEVENTF_MIDDLEDOWN,
            (MouseButton.MIDDLE, True): _MOUSEEVENTF_MIDDLEUP,
        }
        return flags[(button, up)]

    def button_record(self, button: MouseButton, *, up: bool) -> _Input:
        return _Input(
            type=_INPUT_MOUSE,
            mi=_MouseInput(
                0,
                0,
                0,
                self._button_flag(button, up=up),
                0,
                None,
            ),
        )

    def wheel_record(self, amount: int, *, horizontal: bool) -> _Input:
        delta = int(amount) * _WHEEL_DELTA
        return _Input(
            type=_INPUT_MOUSE,
            mi=_MouseInput(
                0,
                0,
                ctypes.c_uint32(delta).value,
                _MOUSEEVENTF_HWHEEL if horizontal else _MOUSEEVENTF_WHEEL,
                0,
                None,
            ),
        )

    def key_record(self, key: str, *, up: bool) -> _Input | None:
        scan_code = self._scan_code(key)
        if scan_code is None:
            return None
        flags = _KEYEVENTF_SCANCODE
        if key.lower() in _WINDOWS_EXTENDED_KEYS:
            flags |= _KEYEVENTF_EXTENDEDKEY
        if up:
            flags |= _KEYEVENTF_KEYUP
        return _Input(
            type=_INPUT_KEYBOARD,
            ki=_KeyBdInput(0, scan_code, flags, 0, None),
        )

    def text_record(self, utf16_unit: int, *, up: bool) -> _Input:
        flags = _KEYEVENTF_UNICODE | (_KEYEVENTF_KEYUP if up else 0)
        return _Input(
            type=_INPUT_KEYBOARD,
            ki=_KeyBdInput(0, utf16_unit, flags, 0, None),
        )
