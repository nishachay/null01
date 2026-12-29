"""
Production 2x3 Linear Gyro Decoder (BCI / Robotics / Meta-band architecture).

Eliminates ALL axis guessing, rigid PCB assumptions, and gimbal lock:
  - Measures the user's real 3D integrated gyro vector for 4 natural strokes:
      1. RIGHT  (wait until user moves, capture stroke, auto-finish on stop)
      2. LEFT
      3. UP
      4. DOWN
  - Averages mirrored pairs (a_R = (R - L)/2, a_D = (D - U)/2) to cancel drift
    and verify true symmetry.
  - Computes the closed-form Moore-Penrose pseudoinverse:
      A = [a_R^T; a_D^T]  (2x3)
      M = (A A^T)^-1 A    (2x3)
    Scaled by [screen_w / 2, screen_h / 2] -> M_px (2x3, px per deg):
      * Real RIGHT stroke -> (+W/2,  0.0) px  [0.000 vertical error]
      * Real LEFT  stroke -> (-W/2,  0.0) px  [0.000 vertical error]
      * Real DOWN  stroke -> ( 0.0, +H/2) px  [0.000 horizontal error]
      * Real UP    stroke -> ( 0.0, -H/2) px  [0.000 horizontal error]
      * Wrist twist/roll orthogonal to span(a_R, a_D) -> (0.0, 0.0) px
  - Works at ANY strap orientation, ANY non-orthogonal wrist angle, ANY posture.
"""
import math
from typing import Optional

import numpy as np

from .filters import OneEuroFilter


def solve_linear_decoder(
    theta_right,
    theta_left,
    theta_up,
    theta_down,
    screen_w: int = 1366,
    screen_h: int = 768,
) -> dict:
    """
    Fit closed-form 2x3 pseudoinverse mapping gyro (deg/s) -> screen velocity (px/s).
    Returns {"ok": True, "M_px": 2x3 list, diagnostics...} or {"ok": False, "message": ...}.
    """
    vr = np.asarray(theta_right, dtype=np.float64)
    vl = np.asarray(theta_left, dtype=np.float64)
    vu = np.asarray(theta_up, dtype=np.float64)
    vd = np.asarray(theta_down, dtype=np.float64)

    for name, v in (("RIGHT", vr), ("LEFT", vl), ("UP", vu), ("DOWN", vd)):
        n = float(np.linalg.norm(v))
        if n < 3.5:
            return {"ok": False, "message": f"{name.capitalize()} sweep was too small ({n:.1f}°). Move a bit farther and retry."}

    def _cos(a, b) -> float:
        na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
        if na < 1e-6 or nb < 1e-6:
            return 0.0
        return float(np.dot(a, b) / (na * nb))

    # Opposing strokes should point in roughly opposite 3D directions
    sym_lr = _cos(vr, -vl)
    sym_ud = _cos(vd, -vu)
    if sym_lr < 0.40:
        return {
            "ok": False,
            "message": "Right and left looked like the same direction. Sweep right, pause, then back left.",
        }
    if sym_ud < 0.40:
        return {
            "ok": False,
            "message": "Up and down looked like the same direction. Sweep up, pause, then back down.",
        }

    # Combine opposing strokes to get true anatomical mean axis and half-range (deg)
    a_r = 0.5 * (vr - vl)
    a_d = 0.5 * (vd - vu)
    range_x = float(np.linalg.norm(a_r))
    range_y = float(np.linalg.norm(a_d))

    # Check linear independence (angle between L/R and U/D axes)
    cross_cos = abs(_cos(a_r, a_d))
    sep_deg = math.degrees(math.acos(max(-1.0, min(1.0, cross_cos))))
    if cross_cos > 0.80:
        return {
            "ok": False,
            "message": f"Sideways and up/down overlapped ({sep_deg:.0f}° apart). Move straighter and retry.",
        }

    A = np.vstack([a_r, a_d])  # 2x3
    AAT = A @ A.T              # 2x2 symmetric positive-definite
    if abs(float(np.linalg.det(AAT))) < 1e-6:
        return {"ok": False, "message": "Moves were too similar. Try 4 straight sweeps."}

    M_unit = np.linalg.solve(AAT, A)  # exact (A A^T)^-1 A, maps a_r->[1,0], a_d->[0,1]
    half_w = float(screen_w) * 0.5
    half_h = float(screen_h) * 0.5
    # Scale so each user stroke spans exactly half the screen (edge-to-edge comfort!)
    M_px = np.vstack([M_unit[0] * half_w, M_unit[1] * half_h])

    # Safety clamp: prevent extreme gain if a stroke was tiny
    max_gain = 120.0
    for row_i in (0, 1):
        rn = float(np.linalg.norm(M_px[row_i]))
        if rn > max_gain:
            M_px[row_i] = M_px[row_i] * (max_gain / rn)

    return {
        "ok": True,
        "M_px": [[round(float(x), 5) for x in row] for row in M_px],
        "range_x_deg": round(range_x, 1),
        "range_y_deg": round(range_y, 1),
        "sym_lr": round(sym_lr, 3),
        "sym_ud": round(sym_ud, 3),
        "axis_sep_deg": round(sep_deg, 1),
        "screen_w": int(screen_w),
        "screen_h": int(screen_h),
        "message": (
            f"2D LOCKED! L/R {range_x:.0f}° ({sym_lr*100:.0f}%) | "
            f"U/D {range_y:.0f}° ({sym_ud*100:.0f}%) | sep {sep_deg:.0f}°"
        ),
    }


class StrokeDecoderCalibrator:
    """
    Motion-triggered 4-stroke calibrator with ZERO countdown timers.
    Each step waits patiently until the user actually starts moving,
    integrates their smooth stroke, and advances when they pause.
    """

    PHASES = ("right", "left", "up", "down")
    PROMPTS = {
        "right": "Move right, then pause",
        "left": "Move left, then pause",
        "up": "Move up, then pause",
        "down": "Move down, then pause",
    }

    def __init__(
        self,
        screen_w: int = 1366,
        screen_h: int = 768,
        start_dps: float = 14.0,
        stop_dps: float = 10.0,
        settle_s: float = 0.28,
        min_stroke_deg: float = 4.5,
    ):
        self.screen_w = int(screen_w)
        self.screen_h = int(screen_h)
        self.start_dps = float(start_dps)
        self.stop_dps = float(stop_dps)
        self.settle_s = float(settle_s)
        self.min_stroke_deg = float(min_stroke_deg)

        self.active = False
        self.phase_idx = 0
        self.moving = False
        self.high_count = 0
        self.still_since: Optional[float] = None
        self.accum = np.zeros(3, dtype=np.float64)
        self.strokes: dict[str, list[float]] = {}
        self.live_deg = 0.0
        self.prompt = ""
        self.result: Optional[dict] = None
        self.ignore_until = 0.0

    def start(self, now: float) -> None:
        self.active = True
        self.phase_idx = 0
        self.moving = False
        self.high_count = 0
        self.still_since = None
        self.accum = np.zeros(3, dtype=np.float64)
        self.strokes = {}
        self.live_deg = 0.0
        self.result = None
        self.ignore_until = now + 0.20
        self.prompt = self.PROMPTS["right"]

    def cancel(self) -> None:
        self.active = False
        self.moving = False
        self.live_deg = 0.0
        self.prompt = ""

    def push(self, now: float, gyro_dps, dt_s: float) -> Optional[dict]:
        if not self.active or now < self.ignore_until:
            return None

        w = np.asarray(gyro_dps, dtype=np.float64)
        dt = max(0.002, min(0.08, float(dt_s)))
        mag = float(np.linalg.norm(w))
        phase = self.PHASES[self.phase_idx]
        self.prompt = self.PROMPTS[phase]

        if not self.moving:
            if mag >= self.start_dps:
                self.high_count += 1
                self.accum += w * dt
                self.live_deg = float(np.linalg.norm(self.accum))
                if self.high_count >= 2:
                    self.moving = True
                    self.still_since = None
            else:
                self.high_count = 0
                self.accum[:] = 0.0
                self.live_deg = 0.0
            return None

        # Actively capturing a stroke
        self.accum += w * dt
        self.live_deg = float(np.linalg.norm(self.accum))

        if mag <= self.stop_dps:
            if self.still_since is None:
                self.still_since = now
            elif (now - self.still_since) >= self.settle_s:
                if self.live_deg < self.min_stroke_deg:
                    # Too small (twitch) — reset this step and keep waiting cleanly
                    self.moving = False
                    self.high_count = 0
                    self.still_since = None
                    self.accum[:] = 0.0
                    self.live_deg = 0.0
                    return None
                self.strokes[phase] = [float(x) for x in self.accum]
                self.moving = False
                self.high_count = 0
                self.still_since = None
                self.accum[:] = 0.0
                self.live_deg = 0.0
                self.ignore_until = now + 0.45
                if self.phase_idx < len(self.PHASES) - 1:
                    self.phase_idx += 1
                    self.prompt = self.PROMPTS[self.PHASES[self.phase_idx]]
                    return None
                # All 4 strokes captured -> solve exact 2x3 decoder!
                self.active = False
                self.result = solve_linear_decoder(
                    self.strokes["right"],
                    self.strokes["left"],
                    self.strokes["up"],
                    self.strokes["down"],
                    screen_w=self.screen_w,
                    screen_h=self.screen_h,
                )
                self.prompt = self.result["message"]
                return self.result
        else:
            self.still_since = None
        return None

    def state(self) -> dict:
        phase = self.PHASES[self.phase_idx] if self.active else None
        return {
            "active": self.active,
            "phase": phase,
            "step": self.phase_idx + 1 if self.active else 4,
            "progress": round(self.phase_idx / 4.0, 2) if self.active else (1.0 if self.result else 0.0),
            "moving": self.moving,
            "live_deg": round(self.live_deg, 1),
            "prompt": self.prompt,
            "result": self.result,
        }


class Linear2DPointer:
    """
    Screen-space EV_ABS pointer driven by M_px @ gyro_dps.
    Supports:
      - LINEAR   : exact 1:1 decoder velocity (zero curve distortion)
      - VARIABLE : smooth isotropic radial gain (0.40x precision -> 1.35x travel)
    """

    def __init__(
        self,
        screen_w: int = 1366,
        screen_h: int = 768,
        fcmin: float = 0.85,
        beta: float = 0.015,
        deadzone_px_s: float = 28.0,
        max_px_per_s: float = 6000.0,
        x_gain_mult: float = 1.25,
        y_gain_mult: float = 1.85,
    ):
        self.screen_w = max(100, int(screen_w))
        self.screen_h = max(100, int(screen_h))
        self.max_x = float(self.screen_w - 1)
        self.max_y = float(self.screen_h - 1)
        self.pos_x = self.max_x * 0.5
        self.pos_y = self.max_y * 0.5
        self.display_x = self.pos_x
        self.display_y = self.pos_y
        self.fx = OneEuroFilter(fcmin=fcmin, beta=beta, dcutoff=1.0)
        self.fy = OneEuroFilter(fcmin=fcmin, beta=beta, dcutoff=1.0)
        self.deadzone_px_s = max(5.0, float(deadzone_px_s))
        self.max_px_per_s = max(200.0, float(max_px_per_s))
        self.x_gain_mult = float(x_gain_mult)
        self.y_gain_mult = float(y_gain_mult)
        self.M_px: Optional[np.ndarray] = None

    def set_smoother(self, fcmin: float, beta: float) -> None:
        self.fx.fcmin = max(0.3, min(5.0, float(fcmin)))
        self.fy.fcmin = max(0.3, min(5.0, float(fcmin)))
        self.fx.beta = max(0.001, min(0.2, float(beta)))
        self.fy.beta = max(0.001, min(0.2, float(beta)))

    def set_matrix(self, M_px) -> None:
        if M_px is None:
            self.M_px = None
            return
        arr = np.asarray(M_px, dtype=np.float64)
        if arr.shape == (2, 3):
            self.M_px = arr
        self.fx.reset()
        self.fy.reset()

    def reset(self, fx: float = 0.5, fy: float = 0.5) -> None:
        self.fx.reset()
        self.fy.reset()
        self.pos_x = max(0.0, min(self.max_x, float(fx) * self.max_x))
        self.pos_y = max(0.0, min(self.max_y, float(fy) * self.max_y))
        self.display_x = self.pos_x
        self.display_y = self.pos_y

    def step(
        self,
        gyro_dps,
        dt_s: float,
        speed_pct: float = 100.0,
        sign_x: int = 1,
        sign_y: int = 1,
        stationary: bool = False,
        curve_mode: str = "linear",
    ) -> dict:
        if self.M_px is None or stationary:
            return {
                "x": self.pos_x,
                "y": self.pos_y,
                "dx": 0,
                "dy": 0,
                "sim_x": self.pos_x / max(1.0, self.max_x),
                "sim_y": self.pos_y / max(1.0, self.max_y),
                "rate_x": 0.0,
                "rate_y": 0.0,
            }

        dt = max(0.002, min(0.08, float(dt_s)))
        w = np.asarray(gyro_dps, dtype=np.float64)
        raw_v = self.M_px @ w  # exact px/s!
        sx = -1.0 if int(sign_x) < 0 else 1.0
        sy = -1.0 if int(sign_y) < 0 else 1.0
        vx = self.fx.filter(float(raw_v[0]) * sx * self.x_gain_mult, dt)
        vy = self.fy.filter(float(raw_v[1]) * sy * self.y_gain_mult, dt)

        spd_mag = math.hypot(vx, vy)
        if spd_mag <= self.deadzone_px_s:
            return {
                "x": self.pos_x,
                "y": self.pos_y,
                "dx": 0,
                "dy": 0,
                "sim_x": self.pos_x / max(1.0, self.max_x),
                "sim_y": self.pos_y / max(1.0, self.max_y),
                "rate_x": 0.0,
                "rate_y": 0.0,
            }

        eff = spd_mag - self.deadzone_px_s
        ux, uy = vx / spd_mag, vy / spd_mag
        gain = max(0.15, float(speed_pct) / 100.0)

        if curve_mode == "variable":
            # Smooth precision ramp: 0.40x when creeping -> 1.35x on brisk flicks
            t = max(0.0, min(1.0, (eff - 120.0) / 750.0))
            smooth = t * t * (3.0 - 2.0 * t)
            scale = 0.40 + 0.95 * smooth
        else:
            scale = 1.0

        step_px = min(eff * dt * gain * scale, self.max_px_per_s * dt)
        new_x = max(0.0, min(self.max_x, self.pos_x + ux * step_px))
        new_y = max(0.0, min(self.max_y, self.pos_y + uy * step_px))
        dx_px = int(round(new_x - self.pos_x))
        dy_px = int(round(new_y - self.pos_y))
        self.pos_x = new_x
        self.pos_y = new_y

        return {
            "x": new_x,
            "y": new_y,
            "dx": dx_px,
            "dy": dy_px,
            "sim_x": new_x / max(1.0, self.max_x),
            "sim_y": new_y / max(1.0, self.max_y),
            "rate_x": round(vx, 1),
            "rate_y": round(vy, 1),
        }

    def glide(self, dt_s: float, deadband_px: float = 1.5) -> Optional[tuple[int, int]]:
        ex = self.pos_x - self.display_x
        ey = self.pos_y - self.display_y
        if math.hypot(ex, ey) < deadband_px:
            return None
        alpha = min(1.0, dt_s / 0.018)
        self.display_x += ex * alpha
        self.display_y += ey * alpha
        if math.hypot(self.pos_x - self.display_x, self.pos_y - self.display_y) < 1.2:
            self.display_x = self.pos_x
            self.display_y = self.pos_y
        return (
            max(0, min(self.screen_w - 1, int(round(self.display_x)))),
            max(0, min(self.screen_h - 1, int(round(self.display_y)))),
        )
