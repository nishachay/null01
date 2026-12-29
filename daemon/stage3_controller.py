"""
Stage 3 — Full 2D + Diagonals + Roll-Lock controller (EV_ABS).

Uses the production tangent-sphere projection from brainrom/lg-magic (airmouse.md):
  1. Fixed forward pointing unit vector p (toward fingers, R[0]).
  2. Live gravity "up" unit vector u (from 6-DoF GravityTracker).
  3. Instantaneous laser-tip velocity: v = omega x p.
       -> Twisting/rolling around p gives EXACT ZERO (omega x p == 0).
  4. Gravity-leveled screen basis:
       r = unit(p x u)   [screen RIGHT]
       s = r x p         [screen UP]
  5. Screen velocities:
       wx = dot(v, r),   wy = -dot(v, s)
  6. Radial (isotropic 2D) deadzone + AutoGain-style ballistic curve + speed cap
     sent straight to kernel EV_ABS (zero libinput accel, zero desync).
"""
import math
from typing import Optional

from .filters import OneEuroFilter


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(v) -> float:
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def _unit(v) -> tuple[float, float, float]:
    n = _norm(v)
    if n < 1e-8:
        return (0.0, 0.0, 1.0)
    return (v[0] / n, v[1] / n, v[2] / n)


def decompose_lg_magic_rates(
    gyro_dps,
    g_body,
    R: Optional[list] = None,
) -> tuple[float, float, float]:
    """
    Production brainrom/lg-magic tangent-sphere projection:
      v = omega x p, projected onto gravity-leveled cursor basis (r, s).

    Returns (screen_right_dps, screen_down_dps, roll_dps):
      - Turn fingers RIGHT   -> +screen_right_dps, 0 screen_down_dps
      - Lift fingers UP      -> 0 screen_right_dps, -screen_down_dps
      - Roll wrist around p  -> 0, 0, +roll_dps
    """
    u = _unit(g_body)
    if R is not None and len(R) == 3:
        p = _unit((float(R[0][0]), float(R[0][1]), float(R[0][2])))
    else:
        p = (1.0, 0.0, 0.0) if abs(u[0]) < 0.85 else (0.0, 1.0, 0.0)

    # Guard against pointing straight vertically (p parallel to gravity u)
    r_raw = _cross(p, u)
    if _norm(r_raw) < 1e-4:
        fallback = (0.0, 1.0, 0.0) if abs(p[1]) < 0.8 else (0.0, 0.0, 1.0)
        r_raw = _cross(p, fallback)
    r = _unit(r_raw)
    s = _unit(_cross(r, p))

    v = _cross(gyro_dps, p)
    right_dps = _dot(v, r)
    down_dps = -_dot(v, s)
    roll_dps = _dot(gyro_dps, p)
    return right_dps, down_dps, roll_dps


def decompose_roll_locked_rates(
    gyro_dps,
    g_body,
    R: Optional[list] = None,
) -> tuple[float, float, float]:
    """Backwards-compatible alias calling the lg-magic omega x p projection."""
    return decompose_lg_magic_rates(gyro_dps, g_body, R)


class _PosProxy:
    """Tiny compatibility holder so tests/callers inspecting pos_px keep working."""

    def __init__(self, span: int):
        self.span = max(100, int(span))
        self.max_px = float(self.span - 1)
        self.pos_px = self.max_px / 2.0

    def pos_norm(self) -> float:
        return max(0.0, min(1.0, self.pos_px / max(1.0, self.max_px)))


class Stage3Controller:
    def __init__(
        self,
        screen_w: int = 1366,
        screen_h: int = 768,
        fcmin: float = 2.2,
        beta: float = 0.06,
        deadzone_dps: float = 2.5,
    ):
        self.screen_w = max(100, int(screen_w))
        self.screen_h = max(100, int(screen_h))
        self.ptr_x = _PosProxy(self.screen_w)
        self.ptr_y = _PosProxy(self.screen_h)
        self.fx = OneEuroFilter(fcmin=fcmin, beta=beta, dcutoff=1.0)
        self.fy = OneEuroFilter(fcmin=fcmin, beta=beta, dcutoff=1.0)
        self.deadzone_dps = max(0.5, float(deadzone_dps))
        self.display_x = self.ptr_x.pos_px
        self.display_y = self.ptr_y.pos_px
        self.last_roll_rate = 0.0

    def reset(self, fx: float = 0.5, fy: float = 0.5) -> None:
        self.fx.reset()
        self.fy.reset()
        self.ptr_x.pos_px = max(0.0, min(self.ptr_x.max_px, float(fx) * self.ptr_x.max_px))
        self.ptr_y.pos_px = max(0.0, min(self.ptr_y.max_px, float(fy) * self.ptr_y.max_px))
        self.display_x = self.ptr_x.pos_px
        self.display_y = self.ptr_y.pos_px
        self.last_roll_rate = 0.0

    def step(
        self,
        gyro_dps,
        g_body,
        R: Optional[list],
        dt_s: float,
        px_per_deg_x: float = 100.0,
        px_per_deg_y: float = 100.0,
        sign_x: int = 1,
        sign_y: int = 1,
        range_deg_x: float = 42.0,
        range_deg_y: float = 14.7,
        stationary: bool = False,
        curve_mode: str = "variable",
        max_px_per_s: float = 1600.0,
    ) -> dict:
        dt = max(0.002, min(0.08, float(dt_s)))
        right_dps, down_dps, roll_dps = decompose_lg_magic_rates(gyro_dps, g_body, R)

        if stationary:
            self.last_roll_rate = 0.0
            return {
                "x": self.ptr_x.pos_px,
                "y": self.ptr_y.pos_px,
                "dx": 0,
                "dy": 0,
                "sim_x": self.ptr_x.pos_norm(),
                "sim_y": self.ptr_y.pos_norm(),
                "rate_x": 0.0,
                "rate_y": 0.0,
                "roll_rate": 0.0,
            }

        self.last_roll_rate = round(roll_dps, 1)
        sx = -1.0 if float(sign_x) < 0 else 1.0
        sy = -1.0 if float(sign_y) < 0 else 1.0

        # Smooth both screen axes equally with matched 1€ filters
        wx = self.fx.filter(right_dps * sx, dt)
        wy = self.fy.filter(down_dps * sy, dt)

        # RADIAL (isotropic 2D) deadzone + transfer function + speed cap
        r = math.hypot(wx, wy)
        if r <= self.deadzone_dps:
            return {
                "x": self.ptr_x.pos_px,
                "y": self.ptr_y.pos_px,
                "dx": 0,
                "dy": 0,
                "sim_x": self.ptr_x.pos_norm(),
                "sim_y": self.ptr_y.pos_norm(),
                "rate_x": 0.0,
                "rate_y": 0.0,
                "roll_rate": self.last_roll_rate,
            }

        eff_r = r - self.deadzone_dps
        ux = wx / r
        uy = wy / r
        spd_mult = max(0.15, (float(px_per_deg_x) + float(px_per_deg_y)) / 200.0)

        if curve_mode == "linear":
            # Exact brainrom/lg-magic constant baseline: 1200 px/rad = 20.9 px/deg
            gain = 20.9 * spd_mult
        else:
            # Smooth radial variable C-D gain (AutoGain / player-space gyro model):
            #   Slow creep (<= 10 deg/s) -> ~15 px/deg (20 px icon = 1.3 deg wide!)
            #   Brisk move (>= 65 deg/s) -> ~70 px/deg (fast full-screen traversal)
            t = max(0.0, min(1.0, (eff_r - 8.0) / 57.0))
            s_curve = t * t * (3.0 - 2.0 * t)  # smoothstep: zero kink!
            gain = (15.0 + 55.0 * s_curve) * spd_mult

        step_r = eff_r * dt * gain
        if max_px_per_s > 0.0:
            step_r = min(step_r, float(max_px_per_s) * dt)

        new_x = max(0.0, min(self.ptr_x.max_px, self.ptr_x.pos_px + ux * step_r))
        new_y = max(0.0, min(self.ptr_y.max_px, self.ptr_y.pos_px + uy * step_r))
        dx_px = int(round(new_x - self.ptr_x.pos_px))
        dy_px = int(round(new_y - self.ptr_y.pos_px))
        self.ptr_x.pos_px = new_x
        self.ptr_y.pos_px = new_y

        return {
            "x": new_x,
            "y": new_y,
            "dx": dx_px,
            "dy": dy_px,
            "sim_x": self.ptr_x.pos_norm(),
            "sim_y": self.ptr_y.pos_norm(),
            "rate_x": round(wx, 1),
            "rate_y": round(wy, 1),
            "roll_rate": self.last_roll_rate,
        }

    def glide(self, dt_s: float, deadband_px: float = 2.0) -> Optional[tuple[int, int]]:
        """Smooth 120 Hz exponential glide for both X and Y with zero tremor."""
        ex = self.ptr_x.pos_px - self.display_x
        ey = self.ptr_y.pos_px - self.display_y
        if math.hypot(ex, ey) < deadband_px:
            return None
        alpha = min(1.0, dt_s / 0.018)
        self.display_x += ex * alpha
        self.display_y += ey * alpha
        if math.hypot(self.ptr_x.pos_px - self.display_x, self.ptr_y.pos_px - self.display_y) < 1.5:
            self.display_x = self.ptr_x.pos_px
            self.display_y = self.ptr_y.pos_px
        return (
            max(0, min(self.screen_w - 1, int(round(self.display_x)))),
            max(0, min(self.screen_h - 1, int(round(self.display_y)))),
        )
