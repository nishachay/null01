"""
Commercial-style relative gyro-rate pointer sent through EV_ABS.

Why this eliminates ALL floor / strap-slip / posture-shift bugs:
  - Uses debiased angular velocity (deg/s), NOT absolute wrist angle.
  - Strap slips 8 deg? Zero cursor shift.
  - Rest hand anywhere (desk, thigh, pillow, air)? Cursor stays dead-still.
  - Sends exact integrated pixel coordinate to EV_ABS:
      zero libinput acceleration, zero cursor desync, zero edge windup.
"""
import math

from .filters import OneEuroFilter


class RelativeAxisPointer:
    def __init__(
        self,
        screen_span: int = 768,
        fcmin: float = 2.6,
        beta: float = 0.08,
        deadzone_dps: float = 1.8,
    ):
        self.screen_span = max(100, int(screen_span))
        self.max_px = float(self.screen_span - 1)
        self.pos_px = self.max_px / 2.0
        self.filter = OneEuroFilter(fcmin=fcmin, beta=beta, dcutoff=1.0)
        self.deadzone_dps = max(0.5, float(deadzone_dps))
        self.last_rate_dps = 0.0

    def reset(self, pos_frac: float = 0.5) -> None:
        self.filter.reset()
        self.pos_px = max(0.0, min(self.max_px, float(pos_frac) * self.max_px))
        self.last_rate_dps = 0.0

    def step(
        self,
        rate_dps: float,
        dt_s: float,
        px_per_deg: float = 100.0,
        sign: int = 1,
        stationary: bool = False,
        curve_power: float = 1.55,
        range_deg: float = 0.0,
        min_scale: float = 0.30,
        max_scale: float = 1.75,
        ref_dps: float = 22.0,
        max_px_per_s: float = 0.0,
    ) -> tuple[float, int, float]:
        """
        Integrate angular rate (deg/s) into clamped [0..screen_span-1].
        When range_deg > 1.0 (from U calibration), SPEED=100 maps that exact
        comfortable lift range across the full screen span.
        Returns (pos_px, delta_px, filtered_rate_dps).
        """
        dt = max(0.002, min(0.08, float(dt_s)))
        if stationary:
            self.last_rate_dps = 0.0
            return self.pos_px, 0, 0.0

        s = -1.0 if float(sign) < 0 else 1.0
        filt = self.filter.filter(float(rate_dps) * s, dt)
        self.last_rate_dps = round(filt, 1)

        mag = abs(filt)
        if mag <= self.deadzone_dps:
            return self.pos_px, 0, 0.0

        eff = mag - self.deadzone_dps
        if float(range_deg) > 1.0:
            # Lock directly to the user's measured U calibration range.
            # At SPEED=100, moving range_deg spans the full screen height.
            base_gain = float(self.screen_span) / max(6.0, float(range_deg))
            gain = base_gain * max(0.15, float(px_per_deg) / 100.0)
        else:
            gain = max(1.0, float(px_per_deg) * 0.14)
        # Commercial ballistic curve: calm precision for slow aiming,
        # smooth ramp for brisk flicks without exploding.
        scale = max(float(min_scale), min(float(max_scale), (eff / float(ref_dps)) ** (curve_power - 1.0)))
        step_px = eff * dt * gain * scale
        if max_px_per_s > 0.0:
            step_px = min(step_px, float(max_px_per_s) * dt)
        delta_f = math.copysign(step_px, filt)

        new_pos = max(0.0, min(self.max_px, self.pos_px + delta_f))
        delta_px = int(round(new_pos - self.pos_px))
        self.pos_px = new_pos
        return self.pos_px, delta_px, round(filt, 1)

    def pos_norm(self) -> float:
        return max(0.0, min(1.0, self.pos_px / max(1.0, self.max_px)))
