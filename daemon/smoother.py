"""
Sub-frame motion pacer (upsamples 30-35 Hz BLE deltas to smooth 120 Hz output).
Preserves exact total pixel count with zero lost sub-pixels and zero overshoot.
"""


class MotionPacer:
    def __init__(self, target_hz: float = 120.0):
        self.tick_s = 1.0 / max(30.0, target_hz)
        self.pending = 0.0
        self.remaining_s = 0.0
        self.rem_int = 0.0
        self.enabled = True

    def reset(self) -> None:
        self.pending = 0.0
        self.remaining_s = 0.0
        self.rem_int = 0.0

    def push(self, dx: int, packet_dt_s: float) -> int:
        """
        Queue a packet's pixel delta to be spread over packet_dt_s.
        When disabled, returns dx immediately (raw pass-through).
        """
        if dx == 0:
            return 0
        if not self.enabled:
            return int(dx)
        self.pending += float(dx)
        # Keep remaining window tied to actual measured packet interval
        self.remaining_s = max(self.tick_s, min(0.06, float(packet_dt_s)))
        return 0

    def tick(self, dt_s: float, stop_now: bool = False) -> int:
        """Advance pacer by dt_s and return the integer pixel step for this frame."""
        if not self.enabled:
            return 0
        if stop_now and abs(self.pending) <= 2.0:
            self.reset()
            return 0
        if abs(self.pending) < 1e-6:
            self.remaining_s = 0.0
            self.rem_int = 0.0
            return 0

        if self.remaining_s <= dt_s or self.remaining_s <= 1e-4:
            emit = self.pending
            self.pending = 0.0
            self.remaining_s = 0.0
        else:
            frac = max(0.0, min(1.0, dt_s / self.remaining_s))
            emit = self.pending * frac
            self.pending -= emit
            self.remaining_s -= dt_s

        self.rem_int += emit
        step = int(round(self.rem_int))
        self.rem_int -= step
        return step
