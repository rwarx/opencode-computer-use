"""DPI-correct mouse via SendInput with VIRTUALDESK|ABSOLUTE.

Why not PyAutoGUI: PyAutoGUI breaks on mixed-DPI multi-monitor setups
(asweigart/pyautogui#413, pywinauto#1281) because it assumes uniform scaling.
We compute absolute units from the real virtual-desktop rect ourselves.
"""
from __future__ import annotations

import ctypes
import math
from ctypes import wintypes

from . import safety
from .config import Settings, log
from .coords import VirtualDesktop
from .monitors import get_monitor, get_virtual_desktop, list_monitors, monitor_at_point

user32 = ctypes.windll.user32
user32.SendInput.argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.GetPhysicalCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetPhysicalCursorPos.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.restype = wintypes.BOOL

INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_MOVE_NOCOALESCE = 0x2000
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000
WHEEL_DELTA = 120


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG))]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("mi", MOUSEINPUT)]


BUTTONS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}
_held_buttons: dict[str, None] = {}
_RELEASE_FLAGS = MOUSEEVENTF_LEFTUP | MOUSEEVENTF_RIGHTUP | MOUSEEVENTF_MIDDLEUP


def _send(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> None:
    with safety.dispatch_lock:
        # Only pure button-up events bypass stop/policy; never a move + release.
        if not flags or flags & ~_RELEASE_FLAGS:
            safety.check_input_allowed("mouse")
        inp = INPUT(type=INPUT_MOUSE,
                    mi=MOUSEINPUT(dx=dx, dy=dy, mouseData=data, dwFlags=flags,
                                  time=0, dwExtraInfo=None))
        n = user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        if n != 1:
            raise RuntimeError(f"SendInput failed (sent {n}) err={ctypes.GetLastError()}")
        for button, (down, up) in BUTTONS.items():
            if flags & down:
                _held_buttons[button] = None
            if flags & up:
                _held_buttons.pop(button, None)


def release_all() -> None:
    """Best-effort button-up only, without querying or moving the cursor."""
    with safety.dispatch_lock:
        for button in reversed(list(_held_buttons)):
            try:
                _send(BUTTONS[button][1])
            except Exception as exc:
                log.warning(f"Mouse release failed: {exc}")


def _check_point(vx: int, vy: int) -> None:
    """Reject unsafe fallback coordinates rather than clicking an unrelated edge."""
    monitors = list_monitors()
    if Settings.single_monitor_mode():
        locked = get_monitor(monitors, Settings.locked_monitor())
        if not locked.contains_point(vx, vy):
            raise ValueError(f"point ({vx},{vy}) is outside locked monitor {locked.id}")
    elif monitor_at_point(monitors, vx, vy) is None:
        raise ValueError(f"point ({vx},{vy}) is outside the available monitors")


def to_absolute(vx: int, vy: int, vdesk: VirtualDesktop | None = None) -> tuple[int, int]:
    from .coords import virtual_to_abs
    vdesk = vdesk or get_virtual_desktop()
    return virtual_to_abs(vx, vy, vdesk)


@safety.input_action("mouse")
def move_to(vx: int, vy: int) -> None:
    _check_point(vx, vy)
    ax, ay = to_absolute(vx, vy)
    _send(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, ax, ay)
    log.info(f"Mouse move x={vx} y={vy}")


@safety.input_action("mouse")
def click_at(vx: int, vy: int, button: str = "left") -> None:
    button = button.lower()
    if button not in BUTTONS:
        raise ValueError(f"button must be one of {sorted(BUTTONS)}")
    _check_point(vx, vy)
    down, up = BUTTONS[button]
    ax, ay = to_absolute(vx, vy)
    base = MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
    _send(MOUSEEVENTF_MOVE | base, ax, ay)
    safety.wait(0.02, "mouse")
    _send(down | base, ax, ay)
    safety.wait(0.03, "mouse")
    _send(up)
    log.info(f"Mouse click x={vx} y={vy} button={button}")


@safety.input_action("mouse")
def double_click_at(vx: int, vy: int, button: str = "left") -> None:
    click_at(vx, vy, button)
    safety.wait(0.08, "mouse")
    click_at(vx, vy, button)
    log.info(f"Mouse double-click x={vx} y={vy} button={button}")


@safety.input_action("mouse")
def button_down(button: str = "left") -> None:
    button = button.lower()
    if button not in BUTTONS:
        raise ValueError(f"button must be one of {sorted(BUTTONS)}")
    pos = position()
    _check_point(*pos)
    # Do not move a human-positioned cursor or clamp it to a different monitor.
    _send(BUTTONS[button][0])
    log.info(f"Mouse down button={button}")


def button_up(button: str = "left") -> None:
    button = button.lower()
    if button not in BUTTONS:
        raise ValueError(f"button must be one of {sorted(BUTTONS)}")
    _send(BUTTONS[button][1])
    log.info(f"Mouse up button={button}")


@safety.input_action("mouse")
def drag(from_x: int, from_y: int, to_x: int, to_y: int, button: str = "left",
         steps: int = 12, step_delay: float = 0.008) -> None:
    button = button.lower()
    if button not in BUTTONS:
        raise ValueError(f"button must be one of {sorted(BUTTONS)}")
    if not math.isfinite(step_delay) or not 0 <= step_delay <= 60:
        raise ValueError("step_delay must be finite and between 0 and 60 seconds")
    if not isinstance(steps, int) or not 1 <= steps <= 10000:
        raise ValueError("steps must be an integer between 1 and 10000")
    _check_point(from_x, from_y)
    _check_point(to_x, to_y)
    down, up = BUTTONS[button]
    base = MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
    vdesk = get_virtual_desktop()
    ax0, ay0 = to_absolute(from_x, from_y, vdesk)
    _send(MOUSEEVENTF_MOVE | base, ax0, ay0)
    safety.wait(0.03, "mouse")
    _send(down | base, ax0, ay0)
    safety.wait(0.05, "mouse")
    for i in range(1, steps + 1):
        safety.check_input_allowed("mouse")
        ix = from_x + (to_x - from_x) * i // steps
        iy = from_y + (to_y - from_y) * i // steps
        _check_point(ix, iy)
        ax, ay = to_absolute(ix, iy, vdesk)
        _send(MOUSEEVENTF_MOVE | base, ax, ay)
        safety.wait(step_delay, "mouse")
    _send(up)
    log.info(f"Mouse drag ({from_x},{from_y})->({to_x},{to_y}) button={button}")


@safety.input_action("mouse")
def scroll_at(vx: int, vy: int, clicks: int, horizontal: bool = False) -> None:
    """clicks>0 = up/right, clicks<0 = down/left. 1 click = one WHEEL_DELTA notch."""
    _check_point(vx, vy)
    ax, ay = to_absolute(vx, vy)
    base = MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
    _send(MOUSEEVENTF_MOVE | base, ax, ay)
    safety.wait(0.02, "mouse")
    flags = (MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL) | base
    direction = 1 if clicks >= 0 else -1
    for _ in range(abs(clicks)):
        _send(flags, ax, ay, WHEEL_DELTA * direction)
        safety.wait(0.02, "mouse")
    log.info(f"Mouse scroll x={vx} y={vy} clicks={clicks} horizontal={horizontal}")


def position() -> tuple[int, int]:
    pt = wintypes.POINT()
    # Physical pos = DPI-correct (unlike GetCursorPos on scaled processes).
    if not user32.GetPhysicalCursorPos(ctypes.byref(pt)):
        if not user32.GetCursorPos(ctypes.byref(pt)):
            raise RuntimeError("GetPhysicalCursorPos/GetCursorPos failed")
    return int(pt.x), int(pt.y)
