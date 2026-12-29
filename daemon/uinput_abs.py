"""
Clean Linux /dev/uinput ABSOLUTE mouse pointer (EV_ABS, QEMU usb-tablet style).

Verified on Ubuntu Wayland via udevadm:
  ID_INPUT=1, ID_INPUT_MOUSE=1
  - Sends exact pixel coordinates (0..screen_w-1, 0..screen_h-1) directly.
  - libinput applies ZERO pointer acceleration to EV_ABS devices.
  - Server-to-cursor desync is impossible.
  - Physical mouse and laptop touchpad settings stay 100% untouched.
  - Supports non-blocking click release so asyncio BLE callbacks never stall.
"""
from __future__ import annotations

import asyncio
import threading
import time
from typing import Callable

from evdev import AbsInfo, UInput, ecodes as e


class AbsolutePointer:
    def __init__(
        self,
        screen_w: int = 1366,
        screen_h: int = 768,
        name: str = "SilentBand Absolute Pointer",
    ):
        self.screen_w = max(100, int(screen_w))
        self.screen_h = max(100, int(screen_h))
        self.name = name
        self.ui = UInput(
            {
                e.EV_ABS: [
                    (e.ABS_X, AbsInfo(value=self.screen_w // 2, min=0, max=self.screen_w - 1, fuzz=0, flat=0, resolution=0)),
                    (e.ABS_Y, AbsInfo(value=self.screen_h // 2, min=0, max=self.screen_h - 1, fuzz=0, flat=0, resolution=0)),
                ],
                e.EV_KEY: [e.BTN_LEFT, e.BTN_RIGHT],
            },
            name=name,
        )
        self.last_x = self.screen_w // 2
        self.last_y = self.screen_h // 2
        self._timers: list[threading.Timer] = []
        self._async_handles: list = []
        self._btn_left_down = False
        self._btn_right_down = False

    def _schedule(self, delay_s: float, fn: Callable[[], None]) -> None:
        """Schedule a non-blocking callback on the active asyncio loop (or Timer fallback)."""
        try:
            loop = asyncio.get_running_loop()
            h = loop.call_later(max(0.0, float(delay_s)), fn)
            self._async_handles.append(h)
            if len(self._async_handles) > 16:
                self._async_handles = [x for x in self._async_handles if not x.cancelled()]
            return
        except RuntimeError:
            pass
        t = threading.Timer(max(0.0, float(delay_s)), fn)
        t.daemon = True
        self._timers.append(t)
        t.start()

    def move_to(self, x: int, y: int | None = None) -> None:
        if self.ui is None:
            return
        cx = max(0, min(self.screen_w - 1, int(x)))
        cy = self.last_y if y is None else max(0, min(self.screen_h - 1, int(y)))
        if cx == self.last_x and cy == self.last_y:
            return
        self.ui.write(e.EV_ABS, e.ABS_X, cx)
        if y is not None:
            self.ui.write(e.EV_ABS, e.ABS_Y, cy)
        self.ui.syn()
        self.last_x = cx
        self.last_y = cy

    def center_x(self) -> None:
        self.move_to(self.screen_w // 2)

    def _emit_key(self, code: int, value: int) -> None:
        if self.ui is None:
            return
        if code == e.BTN_LEFT:
            self._btn_left_down = bool(value)
        elif code == e.BTN_RIGHT:
            self._btn_right_down = bool(value)
        self.ui.write(e.EV_KEY, code, int(value))
        self.ui.syn()

    def click_left(self, hold_s: float = 0.045, non_blocking: bool = False) -> None:
        if self.ui is None:
            return
        self._emit_key(e.BTN_LEFT, 1)
        if non_blocking:
            self._schedule(hold_s, lambda: self._emit_key(e.BTN_LEFT, 0))
            return
        time.sleep(hold_s)
        self._emit_key(e.BTN_LEFT, 0)

    def click_right(self, hold_s: float = 0.045, non_blocking: bool = False) -> None:
        if self.ui is None:
            return
        self._emit_key(e.BTN_RIGHT, 1)
        if non_blocking:
            self._schedule(hold_s, lambda: self._emit_key(e.BTN_RIGHT, 0))
            return
        time.sleep(hold_s)
        self._emit_key(e.BTN_RIGHT, 0)

    def double_click(self, gap_s: float = 0.06, hold_s: float = 0.045, non_blocking: bool = False) -> None:
        if self.ui is None:
            return
        if non_blocking:
            self.click_left(hold_s=hold_s, non_blocking=True)
            self._schedule(hold_s + gap_s, lambda: self.click_left(hold_s=hold_s, non_blocking=True))
            return
        self.click_left(hold_s=hold_s, non_blocking=False)
        time.sleep(gap_s)
        self.click_left(hold_s=hold_s, non_blocking=False)

    def close(self) -> None:
        for t in self._timers:
            t.cancel()
        self._timers.clear()
        for h in getattr(self, "_async_handles", []):
            try:
                h.cancel()
            except Exception:
                pass
        if hasattr(self, "_async_handles"):
            self._async_handles.clear()
        if self.ui is not None:
            # Never leave mouse buttons stuck down in Wayland on restart/exit!
            if getattr(self, "_btn_left_down", False):
                self._emit_key(e.BTN_LEFT, 0)
            if getattr(self, "_btn_right_down", False):
                self._emit_key(e.BTN_RIGHT, 0)
            self.ui.close()
            self.ui = None
