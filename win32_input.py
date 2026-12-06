"""Win32 API helpers for DPI-aware cursor reading, mouse clicking, and key polling."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

user32 = ctypes.windll.user32
shcore = getattr(ctypes.windll, "shcore", None)

# Virtual-Key codes
VK_ESCAPE = 0x1B
VK_F6 = 0x75
VK_F7 = 0x76
VK_F8 = 0x77

# SendInput constants
INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_ABSOLUTE = 0x8000

SM_CXSCREEN = 0
SM_CYSCREEN = 1


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]


def enable_dpi_awareness() -> None:
    """Ensure coordinates match physical screen pixels on scaled Windows displays."""
    if shcore is not None:
        try:
            # PROCESS_PER_MONITOR_DPI_AWARE = 2
            shcore.SetProcessDpiAwareness(2)
            return
        except Exception:
            pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


def get_cursor_pos() -> tuple[int, int]:
    """Return the current (x, y) cursor position in screen pixels."""
    pt = POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def set_cursor_pos(x: int, y: int) -> None:
    """Move the cursor to (x, y) in screen pixels."""
    user32.SetCursorPos(int(x), int(y))


def _send_mouse_flags(flags: int) -> None:
    extra = ctypes.c_ulong(0)
    inp = INPUT(
        type=INPUT_MOUSE,
        union=_INPUT_UNION(
            mi=MOUSEINPUT(
                dx=0,
                dy=0,
                mouseData=0,
                dwFlags=flags,
                time=0,
                dwExtraInfo=ctypes.pointer(extra),
            )
        ),
    )
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def _button_flags(button: str) -> tuple[int, int]:
    """Return (down_flag, up_flag) for the given mouse button name."""
    btn = button.lower()
    if btn == "right":
        return MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
    if btn == "middle":
        return MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP
    return MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP


def mouse_down(x: int | None, y: int | None, button: str = "Left") -> None:
    """Press and hold a mouse button at (x, y), or at current cursor if None."""
    if x is not None and y is not None:
        set_cursor_pos(x, y)
    down_flag, _ = _button_flags(button)
    _send_mouse_flags(down_flag)


def mouse_up(button: str = "Left") -> None:
    """Release a previously held mouse button."""
    _, up_flag = _button_flags(button)
    _send_mouse_flags(up_flag)


def click_at(x: int | None, y: int | None, button: str = "Left") -> None:
    """Perform a mouse click at (x, y), or at current cursor if x/y is None.

    Supported buttons: 'Left', 'Right', 'Middle', 'Double Left'.
    """
    if x is not None and y is not None:
        set_cursor_pos(x, y)

    down_flag, up_flag = _button_flags(button)
    _send_mouse_flags(down_flag)
    _send_mouse_flags(up_flag)
    if button.lower() == "double left":
        _send_mouse_flags(down_flag)
        _send_mouse_flags(up_flag)


def is_key_down(vk_code: int) -> bool:
    """Return True if the given virtual key is currently pressed."""
    return bool(user32.GetAsyncKeyState(vk_code) & 0x8000)
