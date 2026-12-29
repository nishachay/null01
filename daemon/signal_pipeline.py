"""
Production 5-stage signal cleaner for normalized [0..1] IMU pointer channels.

Fixes verified from live SilentBand Stage 2 telemetry audit:
  - Eliminates 1-packet BLE/tap spikes via 3-sample median pre-filter.
  - Eliminates boundary chatter/reversals via Schmitt-trigger hysteresis deadband.
  - Eliminates teleport jumps via physically-bounded slew-rate limiting.
  - Preserves resolution-independent feel by filtering in normalized [0..1] space.
"""
from collections import deque

from .filters import OneEuroFilter


class MedianSpikeFilter:
    """3-sample rolling median filter: rejects single-sample impulses cleanly."""

    def __init__(self, size: int = 3):
        self.buf: deque[float] = deque(maxlen=max(3, size | 1))

    def reset(self) -> None:
        self.buf.clear()

    def filter(self, x: float) -> float:
        self.buf.append(float(x))
        s = sorted(self.buf)
        return s[len(s) // 2]


class SignalCleaner:
    """
    Combines:
      1. 3-sample median spike rejection
      2. Speed-adaptive 1-Euro low-pass filter (on normalized [0..1])
      3. Slew-rate clamp (max_vel_norm per second, prevents teleport spikes)
      4. Schmitt-trigger hysteresis (enter_px / exit_px, kills reversal chatter)
      5. ZUPT stationary hold (literal 0 px jitter at rest)
    """

    def __init__(
        self,
        span_px: float = 768.0,
        fcmin: float = 0.65,
        beta: float = 0.015,
        dcutoff: float = 1.0,
        max_screens_per_s: float = 2.6,
        enter_lock_px: float = 4.0,
        exit_lock_px: float = 9.0,
    ):
        self.span_px = max(100.0, float(span_px))
        self.median = MedianSpikeFilter(3)
        self.euro = OneEuroFilter(fcmin=fcmin, beta=beta, dcutoff=dcutoff)
        self.max_vel_norm = max(0.5, float(max_screens_per_s))
        self.enter_lock_norm = max(0.0, float(enter_lock_px) / self.span_px)
        self.exit_lock_norm = max(self.enter_lock_norm, float(exit_lock_px) / self.span_px)
        self.last_norm = 0.5
        self.out_norm = 0.5
        self.locked = True

    def reset(self, value_norm: float = 0.5) -> None:
        v = max(0.0, min(1.0, float(value_norm)))
        self.median.reset()
        self.euro.reset()
        self.last_norm = v
        self.out_norm = v
        self.locked = True

    def update(self, raw_norm: float, dt_s: float, stationary: bool = False) -> float:
        """
        Clean one normalized input sample [0..1].
        Returns cleaned normalized position [0..1].
        """
        dt = max(0.002, min(0.08, float(dt_s)))
        if stationary:
            # Hold rock-solid at settled output during confirmed ZUPT rest
            self.locked = True
            return self.out_norm

        clamped = max(0.0, min(1.0, float(raw_norm)))
        # 1. Spike rejection
        med = self.median.filter(clamped)
        # 2. Adaptive 1-Euro low-pass filter
        sm = self.euro.filter(med, dt)
        # 3. Slew-rate limit (prevents single-frame 140+ px jumps)
        max_step = self.max_vel_norm * dt
        delta = sm - self.last_norm
        if delta > max_step:
            sm = self.last_norm + max_step
        elif delta < -max_step:
            sm = self.last_norm - max_step
        self.last_norm = max(0.0, min(1.0, sm))

        # 4. Schmitt-trigger hysteresis (kills chatter around deadband boundary)
        err = abs(self.last_norm - self.out_norm)
        if self.locked:
            if err >= self.exit_lock_norm:
                self.locked = False
                self.out_norm = self.last_norm
        else:
            if err <= self.enter_lock_norm:
                self.locked = True
            else:
                self.out_norm = self.last_norm
        return self.out_norm
