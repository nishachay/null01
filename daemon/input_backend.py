"""Cross-platform input, scroll, clipboard, and paste-key backends for Null 01.

- Linux:   /dev/uinput via evdev (verified on Ubuntu/Debian Wayland & X11)
- macOS:   CoreGraphics / Quartz events + pbcopy (experimental; requires Accessibility permission)
- Windows: Win32 SendInput via stdlib ctypes + clip.exe (experimental; zero extra dependencies)
"""
from __future__ import annotations

import asyncio
import ctypes
import shutil
import subprocess
import sys
import threading
import time
from typing import Callable

HI_RES_UNITS_PER_NOTCH = 120


def detect_platform(plat: str | None = None) -> str:
    p = (plat or sys.platform).lower()
    if p.startswith("linux"):
        return "linux"
    if p in ("darwin", "macos", "osx"):
        return "macos"
    if p in ("win32", "cygwin", "msys") or p.startswith("win"):
        return "windows"
    return "linux"


def _schedule_non_blocking(timers: list[threading.Timer], delay_s: float, fn: Callable[[], None]) -> None:
    try:
        loop = asyncio.get_running_loop()
        loop.call_later(max(0.0, float(delay_s)), fn)
        return
    except RuntimeError:
        pass
    t = threading.Timer(max(0.0, float(delay_s)), fn)
    t.daemon = True
    timers.append(t)
    t.start()


# ---------------------------------------------------------------------------
# macOS (Quartz / CoreGraphics) — experimental
# ---------------------------------------------------------------------------

def _load_quartz():
    import Quartz  # type: ignore[import-not-found]
    return Quartz


class MacOSMouse:
    """Relative mouse & smooth scroll backend using CoreGraphics (Quartz)."""

    def __init__(self, name: str = "Null 01 Virtual Mouse"):
        self.name = name
        self._hires_accum = 0
        self._q = _load_quartz()

    def _current_pos(self) -> tuple[float, float]:
        ev = self._q.CGEventCreate(None)
        pt = self._q.CGEventGetLocation(ev)
        return float(pt.x), float(pt.y)

    def move_x(self, dx: int) -> None:
        if dx == 0:
            return
        x, y = self._current_pos()
        ev = self._q.CGEventCreateMouseEvent(None, self._q.kCGEventMouseMoved, (x + float(dx), y), 0)
        self._q.CGEventPost(self._q.kCGHIDEventTap, ev)

    def scroll(self, steps: int) -> None:
        s = int(steps)
        if s == 0:
            return
        ev = self._q.CGEventCreateScrollWheelEvent(None, self._q.kCGScrollEventUnitLine, 1, s)
        self._q.CGEventPost(self._q.kCGHIDEventTap, ev)

    def scroll_hires(self, units: int) -> None:
        u = int(units)
        if u == 0:
            return
        # Map 120 hi-res units (~1 detent) to ~18 smooth pixel scroll steps
        px = max(-120, min(120, int(round(u * 18.0 / HI_RES_UNITS_PER_NOTCH))))
        if px == 0:
            px = 1 if u > 0 else -1
        ev = self._q.CGEventCreateScrollWheelEvent(None, self._q.kCGScrollEventUnitPixel, 1, px)
        self._q.CGEventPost(self._q.kCGHIDEventTap, ev)

    def reset_scroll_accum(self) -> None:
        self._hires_accum = 0

    def center_x(self, screen_w: int = 1366) -> None:
        _, y = self._current_pos()
        ev = self._q.CGEventCreateMouseEvent(None, self._q.kCGEventMouseMoved, (float(screen_w) / 2.0, y), 0)
        self._q.CGEventPost(self._q.kCGHIDEventTap, ev)

    def close(self) -> None:
        pass


class MacOSPointer:
    """Absolute pointer & click backend using CoreGraphics (Quartz)."""

    def __init__(self, screen_w: int = 1366, screen_h: int = 768, name: str = "Null 01 Absolute Pointer"):
        self.screen_w = max(100, int(screen_w))
        self.screen_h = max(100, int(screen_h))
        self.name = name
        self._q = _load_quartz()
        self.last_x = self.screen_w // 2
        self.last_y = self.screen_h // 2
        self._timers: list[threading.Timer] = []

    def move_to(self, x: int, y: int | None = None) -> None:
        cx = max(0, min(self.screen_w - 1, int(x)))
        cy = self.last_y if y is None else max(0, min(self.screen_h - 1, int(y)))
        if cx == self.last_x and cy == self.last_y:
            return
        ev = self._q.CGEventCreateMouseEvent(None, self._q.kCGEventMouseMoved, (float(cx), float(cy)), 0)
        self._q.CGEventPost(self._q.kCGHIDEventTap, ev)
        self.last_x = cx
        self.last_y = cy

    def center_x(self) -> None:
        self.move_to(self.screen_w // 2)

    def _mouse_button(self, down_type, up_type, btn, hold_s: float, non_blocking: bool) -> None:
        pos = (float(self.last_x), float(self.last_y))
        self._q.CGEventPost(self._q.kCGHIDEventTap, self._q.CGEventCreateMouseEvent(None, down_type, pos, btn))

        def _up() -> None:
            self._q.CGEventPost(self._q.kCGHIDEventTap, self._q.CGEventCreateMouseEvent(None, up_type, pos, btn))

        if non_blocking:
            _schedule_non_blocking(self._timers, hold_s, _up)
            return
        time.sleep(hold_s)
        _up()

    def click_left(self, hold_s: float = 0.045, non_blocking: bool = False) -> None:
        self._mouse_button(self._q.kCGEventLeftMouseDown, self._q.kCGEventLeftMouseUp, self._q.kCGMouseButtonLeft, hold_s, non_blocking)

    def click_right(self, hold_s: float = 0.045, non_blocking: bool = False) -> None:
        self._mouse_button(self._q.kCGEventRightMouseDown, self._q.kCGEventRightMouseUp, self._q.kCGMouseButtonRight, hold_s, non_blocking)

    def double_click(self, gap_s: float = 0.06, hold_s: float = 0.045, non_blocking: bool = False) -> None:
        if non_blocking:
            self.click_left(hold_s=hold_s, non_blocking=True)
            _schedule_non_blocking(self._timers, hold_s + gap_s, lambda: self.click_left(hold_s=hold_s, non_blocking=True))
            return
        self.click_left(hold_s=hold_s, non_blocking=False)
        time.sleep(gap_s)
        self.click_left(hold_s=hold_s, non_blocking=False)

    def close(self) -> None:
        for t in self._timers:
            t.cancel()
        self._timers.clear()


class MacOSPasteKey:
    """Cmd+V paste and Return submit via CoreGraphics."""

    def __init__(self) -> None:
        self._q = None

    def _ensure(self):
        if self._q is None:
            self._q = _load_quartz()
        return self._q

    def send_paste(self) -> bool:
        try:
            q = self._ensure()
            # macOS virtual key code 9 = 'v'
            down = q.CGEventCreateKeyboardEvent(None, 9, True)
            q.CGEventSetFlags(down, q.kCGEventFlagMaskCommand)
            up = q.CGEventCreateKeyboardEvent(None, 9, False)
            q.CGEventSetFlags(up, q.kCGEventFlagMaskCommand)
            q.CGEventPost(q.kCGHIDEventTap, down)
            time.sleep(0.020)
            q.CGEventPost(q.kCGHIDEventTap, up)
            return True
        except Exception:
            return False

    def send_enter(self) -> bool:
        try:
            q = self._ensure()
            # macOS virtual key code 36 = Return
            q.CGEventPost(q.kCGHIDEventTap, q.CGEventCreateKeyboardEvent(None, 36, True))
            time.sleep(0.020)
            q.CGEventPost(q.kCGHIDEventTap, q.CGEventCreateKeyboardEvent(None, 36, False))
            return True
        except Exception:
            return False

    def close(self) -> None:
        pass


# ---------------------------------------------------------------------------
# Windows (Win32 SendInput via stdlib ctypes — zero extra dependencies)
# ---------------------------------------------------------------------------

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000
KEYEVENTF_KEYUP = 0x0002
VK_CONTROL = 0x11
VK_RETURN = 0x0D
VK_V = 0x56

_ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUT_UNION)]


def _win32_send_mouse(dx: int = 0, dy: int = 0, mouse_data: int = 0, flags: int = 0) -> None:
    inp = _INPUT(type=INPUT_MOUSE, u=_INPUT_UNION(mi=_MOUSEINPUT(dx=dx, dy=dy, mouseData=mouse_data & 0xFFFFFFFF, dwFlags=flags, time=0, dwExtraInfo=0)))
    ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))  # type: ignore[attr-defined]


def _win32_send_key(vk: int, key_up: bool = False) -> None:
    flags = KEYEVENTF_KEYUP if key_up else 0
    inp = _INPUT(type=INPUT_KEYBOARD, u=_INPUT_UNION(ki=_KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)))
    ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))  # type: ignore[attr-defined]


class WindowsMouse:
    """Relative mouse & smooth wheel backend using Win32 SendInput."""

    def __init__(self, name: str = "Null 01 Virtual Mouse"):
        self.name = name

    def move_x(self, dx: int) -> None:
        if dx != 0:
            _win32_send_mouse(dx=int(dx), flags=MOUSEEVENTF_MOVE)

    def scroll(self, steps: int) -> None:
        if int(steps) != 0:
            _win32_send_mouse(mouse_data=int(steps) * HI_RES_UNITS_PER_NOTCH, flags=MOUSEEVENTF_WHEEL)

    def scroll_hires(self, units: int) -> None:
        if int(units) != 0:
            _win32_send_mouse(mouse_data=int(units), flags=MOUSEEVENTF_WHEEL)

    def reset_scroll_accum(self) -> None:
        pass

    def center_x(self, screen_w: int = 1366) -> None:
        _win32_send_mouse(dx=32767, dy=32767, flags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE)

    def close(self) -> None:
        pass


class WindowsPointer:
    """Absolute pointer & click backend using Win32 SendInput."""

    def __init__(self, screen_w: int = 1366, screen_h: int = 768, name: str = "Null 01 Absolute Pointer"):
        self.screen_w = max(100, int(screen_w))
        self.screen_h = max(100, int(screen_h))
        self.name = name
        self.last_x = self.screen_w // 2
        self.last_y = self.screen_h // 2
        self._timers: list[threading.Timer] = []

    def move_to(self, x: int, y: int | None = None) -> None:
        cx = max(0, min(self.screen_w - 1, int(x)))
        cy = self.last_y if y is None else max(0, min(self.screen_h - 1, int(y)))
        if cx == self.last_x and cy == self.last_y:
            return
        nx = int(round(cx * 65535.0 / max(1, self.screen_w - 1)))
        ny = int(round(cy * 65535.0 / max(1, self.screen_h - 1)))
        _win32_send_mouse(dx=nx, dy=ny, flags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE)
        self.last_x = cx
        self.last_y = cy

    def center_x(self) -> None:
        self.move_to(self.screen_w // 2)

    def _click(self, down_flag: int, up_flag: int, hold_s: float, non_blocking: bool) -> None:
        _win32_send_mouse(flags=down_flag)
        if non_blocking:
            _schedule_non_blocking(self._timers, hold_s, lambda: _win32_send_mouse(flags=up_flag))
            return
        time.sleep(hold_s)
        _win32_send_mouse(flags=up_flag)

    def click_left(self, hold_s: float = 0.045, non_blocking: bool = False) -> None:
        self._click(MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, hold_s, non_blocking)

    def click_right(self, hold_s: float = 0.045, non_blocking: bool = False) -> None:
        self._click(MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, hold_s, non_blocking)

    def double_click(self, gap_s: float = 0.06, hold_s: float = 0.045, non_blocking: bool = False) -> None:
        if non_blocking:
            self.click_left(hold_s=hold_s, non_blocking=True)
            _schedule_non_blocking(self._timers, hold_s + gap_s, lambda: self.click_left(hold_s=hold_s, non_blocking=True))
            return
        self.click_left(hold_s=hold_s, non_blocking=False)
        time.sleep(gap_s)
        self.click_left(hold_s=hold_s, non_blocking=False)

    def close(self) -> None:
        for t in self._timers:
            t.cancel()
        self._timers.clear()


class WindowsPasteKey:
    """Ctrl+V paste and Enter submit via Win32 SendInput."""

    def send_paste(self) -> bool:
        try:
            _win32_send_key(VK_CONTROL, False)
            time.sleep(0.015)
            _win32_send_key(VK_V, False)
            time.sleep(0.025)
            _win32_send_key(VK_V, True)
            time.sleep(0.010)
            _win32_send_key(VK_CONTROL, True)
            return True
        except Exception:
            return False

    def send_enter(self) -> bool:
        try:
            _win32_send_key(VK_RETURN, False)
            time.sleep(0.020)
            _win32_send_key(VK_RETURN, True)
            return True
        except Exception:
            return False

    def close(self) -> None:
        pass


# ---------------------------------------------------------------------------
# Factory & clipboard helpers
# ---------------------------------------------------------------------------

def create_relative_mouse(name: str = "Null 01 Virtual Mouse", plat: str | None = None):
    target = detect_platform(plat)
    if target == "macos":
        return MacOSMouse(name=name)
    if target == "windows":
        return WindowsMouse(name=name)
    from daemon.uinput_mouse import VirtualMouse
    return VirtualMouse(name=name)


def create_absolute_pointer(screen_w: int = 1366, screen_h: int = 768, name: str = "Null 01 Absolute Pointer", plat: str | None = None):
    target = detect_platform(plat)
    if target == "macos":
        return MacOSPointer(screen_w=screen_w, screen_h=screen_h, name=name)
    if target == "windows":
        return WindowsPointer(screen_w=screen_w, screen_h=screen_h, name=name)
    from daemon.uinput_abs import AbsolutePointer
    return AbsolutePointer(screen_w=screen_w, screen_h=screen_h, name=name)


def create_paste_key(plat: str | None = None):
    target = detect_platform(plat)
    if target == "macos":
        return MacOSPasteKey()
    if target == "windows":
        return WindowsPasteKey()
    from daemon.daktil_voice import _UInputPasteKey
    return _UInputPasteKey()


def _pipe_to_cmd(cmd: list[str], data: bytes, timeout: float = 1.5) -> bool:
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        assert proc.stdin is not None
        proc.stdin.write(data)
        proc.stdin.close()
        proc.wait(timeout=timeout)
        return proc.returncode == 0
    except Exception:
        return False


def copy_to_clipboard(text: str, plat: str | None = None) -> bool:
    """Copy UTF-8 text to the OS clipboard without blocking."""
    target = detect_platform(plat)
    if target == "macos" and shutil.which("pbcopy"):
        return _pipe_to_cmd(["pbcopy"], text.encode("utf-8"))
    if target == "windows" and shutil.which("clip"):
        return _pipe_to_cmd(["clip"], text.encode("utf-16le"))
    if shutil.which("wl-copy"):
        if _pipe_to_cmd(["wl-copy"], text.encode("utf-8")):
            return True
    if shutil.which("xclip"):
        return _pipe_to_cmd(["xclip", "-selection", "clipboard"], text.encode("utf-8"))
    return False
