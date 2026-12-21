"""Win32 API helpers for DPI-aware cursor reading, mouse/keyboard input, and key polling."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import math
import random
import threading
import time

user32 = ctypes.windll.user32
shcore = getattr(ctypes.windll, "shcore", None)

# Virtual-Key codes
VK_LBUTTON = 0x01
VK_RBUTTON = 0x02
VK_MBUTTON = 0x04
VK_ESCAPE = 0x1B
VK_F6 = 0x75
VK_F7 = 0x76
VK_F8 = 0x77
VK_F9 = 0x78
VK_F10 = 0x79

# SendInput constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002

SM_CXSCREEN = 0
SM_CYSCREEN = 1

# Common keyboard Virtual-Key mapping
VK_CODES: dict[str, int] = {
    "Backspace": 0x08,
    "Tab": 0x09,
    "Enter": 0x0D,
    "Shift": 0x10,
    "Ctrl": 0x11,
    "Alt": 0x12,
    "CapsLock": 0x14,
    "Space": 0x20,
    "PageUp": 0x21,
    "PageDown": 0x22,
    "End": 0x23,
    "Home": 0x24,
    "Left": 0x25,
    "Up": 0x26,
    "Right": 0x27,
    "Down": 0x28,
    "Insert": 0x2D,
    "Delete": 0x2E,
    "Win": 0x5B,
    **{str(i): 0x30 + i for i in range(10)},
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{f"F{i}": 0x6F + i for i in range(1, 13)},
    ";": 0xBA,
    "=": 0xBB,
    ",": 0xBC,
    "-": 0xBD,
    ".": 0xBE,
    "/": 0xBF,
    "`": 0xC0,
    "[": 0xDB,
    "\\": 0xDC,
    "]": 0xDD,
    "'": 0xDE,
}
VK_LOWER_MAP: dict[str, int] = {k.lower(): v for k, v in VK_CODES.items()}
VK_TO_NAME: dict[int, str] = {v: k for k, v in VK_CODES.items()}
EXTENDED_VKS: set[int] = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B}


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


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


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


def move_cursor_human(
    x: int,
    y: int,
    duration_ms: int | None = None,
    stop_event: threading.Event | None = None,
) -> bool:
    """Move the cursor smoothly to (x, y) along a curved human-like trajectory.

    Uses a randomized cubic Bezier path with minimum-jerk easing and subtle
    mid-flight micro-jitter. Returns False if interrupted by stop_event.
    """
    x0, y0 = get_cursor_pos()
    dx = x - x0
    dy = y - y0
    dist = math.hypot(dx, dy)
    if dist < 2:
        set_cursor_pos(x, y)
        return True

    if duration_ms is None:
        base_ms = 110.0 + min(dist * 0.28, 480.0)
        duration_ms = int(base_ms * random.uniform(0.85, 1.18))
    duration_s = max(0.05, duration_ms / 1000.0)

    # Perpendicular unit vector for natural arc
    nx, ny = -dy / dist, dx / dist
    arc_mag = min(dist * random.uniform(0.06, 0.18), 75.0)
    sign1 = random.choice((-1.0, 1.0))
    sign2 = sign1 if random.random() < 0.7 else -sign1

    t1 = random.uniform(0.22, 0.40)
    t2 = random.uniform(0.60, 0.80)
    cx1 = x0 + dx * t1 + nx * arc_mag * sign1
    cy1 = y0 + dy * t1 + ny * arc_mag * sign1
    cx2 = x0 + dx * t2 + nx * arc_mag * 0.5 * sign2
    cy2 = y0 + dy * t2 + ny * arc_mag * 0.5 * sign2

    step_s = 0.008  # ~125 Hz smooth motion
    steps = max(8, int(duration_s / step_s))
    start = time.perf_counter()

    for i in range(1, steps + 1):
        if stop_event is not None and stop_event.is_set():
            return False

        t = i / steps
        # Minimum-jerk easing: 10t^3 - 15t^4 + 6t^5
        u = t * t * t * (10.0 + t * (-15.0 + 6.0 * t))
        inv = 1.0 - u

        px = (
            inv * inv * inv * x0
            + 3.0 * inv * inv * u * cx1
            + 3.0 * inv * u * u * cx2
            + u * u * u * x
        )
        py = (
            inv * inv * inv * y0
            + 3.0 * inv * inv * u * cy1
            + 3.0 * inv * u * u * cy2
            + u * u * u * y
        )

        # Subtle micro-tremor that fades to zero at start and end
        if 0.1 < t < 0.9:
            tremor = math.sin(math.pi * t) * 1.2
            px += random.uniform(-tremor, tremor)
            py += random.uniform(-tremor, tremor)

        set_cursor_pos(round(px), round(py))

        target_time = start + (i * duration_s / steps)
        remaining = target_time - time.perf_counter()
        if remaining > 0:
            if stop_event is not None:
                if stop_event.wait(remaining):
                    return False
            else:
                time.sleep(remaining)

    set_cursor_pos(x, y)
    if stop_event is not None and stop_event.is_set():
        return False
    # Brief natural settle before clicking
    settle = random.uniform(0.012, 0.028)
    if stop_event is not None:
        return not stop_event.wait(settle)
    time.sleep(settle)
    return True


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


def click_at(
    x: int | None,
    y: int | None,
    button: str = "Left",
    tap_ms: int = 0,
    stop_event: threading.Event | None = None,
) -> None:
    """Perform a mouse click at (x, y), or at current cursor if x/y is None.

    When tap_ms > 0, holds the button down for tap_ms milliseconds before releasing
    to mimic realistic human finger contact time.
    """
    if x is not None and y is not None:
        set_cursor_pos(x, y)

    down_flag, up_flag = _button_flags(button)
    _send_mouse_flags(down_flag)
    try:
        if tap_ms > 0:
            if stop_event is not None:
                stop_event.wait(tap_ms / 1000.0)
            else:
                time.sleep(tap_ms / 1000.0)
    finally:
        _send_mouse_flags(up_flag)

    if button.lower() == "double left":
        if tap_ms > 0:
            gap_s = random.uniform(0.045, 0.085)
            if stop_event is not None and stop_event.wait(gap_s):
                return
            elif stop_event is None:
                time.sleep(gap_s)
        _send_mouse_flags(down_flag)
        try:
            if tap_ms > 0:
                second_s = random.uniform(0.040, 0.080)
                if stop_event is not None:
                    stop_event.wait(second_s)
                else:
                    time.sleep(second_s)
        finally:
            _send_mouse_flags(up_flag)


def is_key_down(vk_code: int) -> bool:
    """Return True if the given virtual key is currently pressed."""
    return bool(user32.GetAsyncKeyState(vk_code) & 0x8000)


def resolve_vk(key_name: str) -> int:
    """Resolve a key name (e.g. 'Tab', 'Space', 'A') to a Win32 virtual-key code."""
    vk = VK_LOWER_MAP.get(key_name.strip().lower())
    if vk is None:
        raise ValueError(f"Unsupported key name: {key_name!r}")
    return vk


def normalize_key_name(key_name: str) -> str:
    """Return the canonical key name for a supported key."""
    return VK_TO_NAME[resolve_vk(key_name)]


def _send_key_vk(vk_code: int, key_up_flag: bool = False) -> None:
    extra = ctypes.c_ulong(0)
    flags = KEYEVENTF_EXTENDEDKEY if vk_code in EXTENDED_VKS else 0
    if key_up_flag:
        flags |= KEYEVENTF_KEYUP
    scan = user32.MapVirtualKeyW(vk_code, 0)
    inp = INPUT(
        type=INPUT_KEYBOARD,
        union=_INPUT_UNION(
            ki=KEYBDINPUT(
                wVk=vk_code,
                wScan=scan,
                dwFlags=flags,
                time=0,
                dwExtraInfo=ctypes.pointer(extra),
            )
        ),
    )
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def key_down(key_name: str) -> None:
    """Press and hold a keyboard key."""
    _send_key_vk(resolve_vk(key_name), key_up_flag=False)


def key_up(key_name: str) -> None:
    """Release a previously pressed keyboard key."""
    _send_key_vk(resolve_vk(key_name), key_up_flag=True)


def press_key(
    key_name: str,
    tap_ms: int = 0,
    stop_event: threading.Event | None = None,
) -> None:
    """Tap (press and release) a keyboard key with optional realistic hold time."""
    vk = resolve_vk(key_name)
    _send_key_vk(vk, key_up_flag=False)
    try:
        if tap_ms > 0:
            if stop_event is not None:
                stop_event.wait(tap_ms / 1000.0)
            else:
                time.sleep(tap_ms / 1000.0)
    finally:
        _send_key_vk(vk, key_up_flag=True)


def get_foreground_hwnd() -> int:
    """Return the HWND of the currently focused foreground window."""
    return int(user32.GetForegroundWindow())


def is_window_minimized(hwnd: int) -> bool:
    """Return True if the given window handle is minimized (iconic)."""
    return bool(hwnd and user32.IsIconic(hwnd))


def get_window_title(hwnd: int) -> str:
    """Return the title of the given window handle."""
    if not hwnd:
        return ""
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def poll_pressed_keys(exclude_vks: set[int] | None = None) -> dict[int, str]:
    """Return {vk_code: key_name} for all currently pressed tracked keys."""
    excluded = exclude_vks or set()
    pressed: dict[int, str] = {}
    for vk, name in VK_TO_NAME.items():
        if vk not in excluded and is_key_down(vk):
            pressed[vk] = name
    return pressed
