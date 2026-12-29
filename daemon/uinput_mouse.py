"""Linux /dev/uinput virtual mouse wrapper (full libinput mouse + hi-res scroll)."""
import time

from evdev import UInput, ecodes as e

HI_RES_UNITS_PER_NOTCH = 120


class VirtualMouse:
    """
    Ubuntu libinput ignores virtual uinput devices missing REL_X/REL_Y or
    BTN_LEFT/BTN_RIGHT (ID_INPUT_MOUSE=1). Always declare full mouse capabilities
    plus REL_WHEEL_HI_RES (1/120 notch units) for smooth Wayland scrolling.
    """

    def __init__(self, name: str = "SilentBand Virtual Mouse"):
        self.name = name
        self._hires_accum = 0
        rel_caps = [e.REL_X, e.REL_Y, e.REL_WHEEL]
        if hasattr(e, "REL_WHEEL_HI_RES"):
            rel_caps.append(e.REL_WHEEL_HI_RES)
        self.ui = UInput(
            {
                e.EV_REL: rel_caps,
                e.EV_KEY: [e.BTN_LEFT, e.BTN_RIGHT],
            },
            name=name,
        )

    def move_x(self, dx: int) -> None:
        if self.ui is not None and dx != 0:
            self.ui.write(e.EV_REL, e.REL_X, int(dx))
            self.ui.syn()

    def scroll(self, steps: int) -> None:
        if self.ui is not None and int(steps) != 0:
            s = int(steps)
            self.ui.write(e.EV_REL, e.REL_WHEEL, s)
            if hasattr(e, "REL_WHEEL_HI_RES"):
                self.ui.write(e.EV_REL, e.REL_WHEEL_HI_RES, s * HI_RES_UNITS_PER_NOTCH)
            self.ui.syn()

    def scroll_hires(self, units: int) -> None:
        """
        Emit smooth high-resolution scroll units (120 units = 1 full wheel notch).
        Also emits whole REL_WHEEL detents whenever accumulated units cross +/-120
        for full compatibility with both Wayland and XWayland apps.
        """
        if self.ui is None or int(units) == 0:
            return
        u = int(units)
        # Clear leftover opposite-direction debt immediately so reversing UP <-> DOWN feels instant!
        if self._hires_accum != 0 and ((u > 0) != (self._hires_accum > 0)):
            self._hires_accum = 0
        if hasattr(e, "REL_WHEEL_HI_RES"):
            self.ui.write(e.EV_REL, e.REL_WHEEL_HI_RES, u)
        self._hires_accum += u
        notches = int(self._hires_accum / HI_RES_UNITS_PER_NOTCH)
        if notches != 0:
            self._hires_accum -= notches * HI_RES_UNITS_PER_NOTCH
            self.ui.write(e.EV_REL, e.REL_WHEEL, notches)
        self.ui.syn()

    def reset_scroll_accum(self) -> None:
        self._hires_accum = 0

    def center_x(self, screen_w: int = 1366) -> None:
        """
        Home horizontal cursor position via left-edge bump + half-width move.
        Exact 1:1 when Ubuntu libinput accel-profile is 'flat'.
        """
        if self.ui is None:
            return
        # Slam to left screen edge (x = 0)
        rem = int(screen_w) + 100
        while rem > 0:
            step = min(120, rem)
            self.ui.write(e.EV_REL, e.REL_X, -step)
            self.ui.syn()
            rem -= step
            time.sleep(0.002)
        # Move exact half-width right (x = screen_w // 2)
        target = int(screen_w) // 2
        while target > 0:
            step = min(120, target)
            self.ui.write(e.EV_REL, e.REL_X, step)
            self.ui.syn()
            target -= step
            time.sleep(0.002)

    def close(self) -> None:
        if self.ui is not None:
            self.ui.close()
            self.ui = None
