"""
Stage 2 (Up & Down Only) vertical controller.

Supports TWO clean modes:
  1. Calibrated 3D Gravity-Axis projection (works at ANY pod mounting angle on
     the wrist or back of hand — zero gx/gy guessing, zero yaw drift!).
     User holds comfortable UP (2 s) and comfortable DOWN (2 s):
       - g_rest = resting gravity unit vector
       - u_vert = normalize(g_up - g_down)
       - Screen Y maps dot(g_now - g_rest, u_vert) directly from TOP (0) to BOTTOM (H-1).
  2. Fallback Euler pitch angle mode (before U/D calibration is captured).
"""
import math
from typing import Optional

from .filters import OneEuroFilter
from .signal_pipeline import SignalCleaner


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(a, b) -> tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _norm(v) -> float:
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def _unit(v) -> tuple[float, float, float]:
    n = _norm(v)
    if n < 1e-6:
        return (0.0, 0.0, 1.0)
    return (v[0] / n, v[1] / n, v[2] / n)


def _mean_vec(vecs) -> tuple[float, float, float]:
    n = len(vecs)
    if n == 0:
        return (0.0, 0.0, 1.0)
    return _unit((
        sum(v[0] for v in vecs) / n,
        sum(v[1] for v in vecs) / n,
        sum(v[2] for v in vecs) / n,
    ))


class VerticalCalibrator:
    """2-step comfortable UP/DOWN gravity-vector calibrator (4 seconds total)."""

    PHASES = ("up", "down")
    PROMPTS = {
        "up": "U/D 1/2: Hold comfortable UP tilt (2 s)",
        "down": "U/D 2/2: Hold comfortable DOWN tilt (2 s)",
    }

    def __init__(self, phase_s: float = 2.0):
        self.phase_s = phase_s
        self.active = False
        self.phase_idx = 0
        self.phase_started = 0.0
        self.progress = 0.0
        self.prompt = ""
        self.result: Optional[dict] = None
        self.g_rest: tuple[float, float, float] = (0.0, 0.0, 1.0)
        self.data: dict[str, list] = {"up": [], "down": []}

    def start(self, now: float, g_rest) -> None:
        self.active = True
        self.phase_idx = 0
        self.phase_started = now
        self.progress = 0.0
        self.result = None
        self.g_rest = _unit(g_rest)
        self.data = {"up": [], "down": []}
        self.prompt = self.PROMPTS["up"]

    def cancel(self) -> None:
        self.active = False
        self.progress = 0.0
        self.prompt = ""

    def push(self, now: float, g_body) -> Optional[dict]:
        if not self.active:
            return None
        phase = self.PHASES[self.phase_idx]
        self.data[phase].append(_unit(g_body))
        elapsed = now - self.phase_started
        self.progress = max(0.0, min(1.0, elapsed / self.phase_s))
        self.prompt = self.PROMPTS[phase]

        if elapsed < self.phase_s:
            return None

        if self.phase_idx == 0:
            self.phase_idx = 1
            self.phase_started = now
            self.progress = 0.0
            self.prompt = self.PROMPTS["down"]
            return None

        self.active = False
        self.progress = 1.0
        # Use last 60% of each hold so transition motion is excluded
        up_s = self.data["up"][len(self.data["up"]) // 3 :] or self.data["up"]
        dn_s = self.data["down"][len(self.data["down"]) // 3 :] or self.data["down"]
        g_up = _mean_vec(up_s)
        g_dn = _mean_vec(dn_s)
        diff = _sub(g_up, g_dn)
        if _norm(diff) < 0.06:
            self.result = {"ok": False, "message": "Too little tilt detected. Press U and tilt slightly more."}
            self.prompt = self.result["message"]
            return self.result

        u_vert = _unit(diff)
        # Signed projections relative to resting gravity vector
        up_proj = _dot(_sub(g_up, self.g_rest), u_vert)
        dn_proj = _dot(_sub(g_dn, self.g_rest), u_vert)
        deg_total = math.degrees(math.acos(max(-1.0, min(1.0, _dot(g_up, g_dn)))))
        self.result = {
            "ok": True,
            "g_rest": [round(v, 5) for v in self.g_rest],
            "u_vert": [round(v, 5) for v in u_vert],
            "up_proj": round(up_proj, 5),
            "dn_proj": round(dn_proj, 5),
            "range_deg": round(deg_total, 1),
            "message": f"U/D READY! Full range = {deg_total:.1f}° (zero strain).",
        }
        self.prompt = self.result["message"]
        return self.result

    def state(self) -> dict:
        return {
            "active": self.active,
            "phase": self.PHASES[self.phase_idx] if self.active else None,
            "progress": round(self.progress, 2),
            "prompt": self.prompt,
            "result": self.result,
        }


class VerticalController:
    def __init__(self, screen_h: int = 768, fcmin: float = 0.65, beta: float = 0.015):
        self.screen_h = max(100, int(screen_h))
        self.half_h = self.screen_h / 2.0
        self.filter = OneEuroFilter(fcmin=fcmin, beta=beta, dcutoff=1.0)
        self.cleaner = SignalCleaner(
            span_px=float(self.screen_h),
            fcmin=fcmin,
            beta=0.08,
            max_screens_per_s=5.5,
            enter_lock_px=4.0,
            exit_lock_px=9.0,
        )
        self.pitch_offset = 0.0
        self.target_y = self.half_h
        self.display_y = self.half_h
        self.last_eff_pitch = 0.0
        # Optional calibrated 3D gravity axis (legacy ud_cal or functional R matrix)
        self.g_cal: Optional[dict] = None
        self.func_cal: Optional[dict] = None

    def set_func_cal(self, cal: Optional[dict]) -> None:
        if cal and cal.get("ok") and "R" in cal:
            self.func_cal = dict(cal)
        else:
            self.func_cal = None
        self.filter.reset()

    def set_gravity_cal(self, cal: Optional[dict]) -> None:
        if cal and cal.get("ok") and "u_vert" in cal and "g_rest" in cal:
            self.g_cal = dict(cal)
        else:
            self.g_cal = None
        self.filter.reset()

    def reset(self) -> None:
        self.filter.reset()
        self.cleaner.reset(0.5)
        self.pitch_offset = 0.0
        self.target_y = self.half_h
        self.display_y = self.half_h
        self.last_eff_pitch = 0.0

    def recenter_gravity(self, g_now) -> None:
        if self.func_cal is not None:
            R = self.func_cal["R"]
            g = _unit(g_now)
            gx = R[0][0] * g[0] + R[0][1] * g[1] + R[0][2] * g[2]
            gy = R[1][0] * g[0] + R[1][1] * g[1] + R[1][2] * g[2]
            gz = R[2][0] * g[0] + R[2][1] * g[1] + R[2][2] * g[2]
            self.func_cal["p_mid_deg"] = math.degrees(math.atan2(-gx, math.hypot(gy, gz)))
        if self.g_cal is not None:
            self.g_cal["g_rest"] = list(_unit(g_now))
        self.filter.reset()
        self.cleaner.reset(1.0)
        self.target_y = self.half_h
        self.display_y = self.half_h

    def step_functional(
        self,
        g_body,
        dt_s: float,
        sign_y: int = 1,
        gain_scale: float = 1.0,
        rest_at_bottom: bool = True,
        stationary: bool = False,
    ) -> tuple[float, int, float]:
        """
        Map gravity vector in the Gram-Schmidt orthonormal hand frame R straight to [0..H-1].
        When rest_at_bottom=True (desk-supported ergonomics):
          - Resting flat on desk (rel <= 0) -> BOTTOM (y = H-1, zero effort!)
          - Lifting gently halfway          -> CENTER (y = H/2)
          - Lifting gently full comfort     -> TOP    (y = 0)
        """
        fc = self.func_cal
        if fc is None:
            return self.half_h, 0, 0.0
        R = fc["R"]
        g = _unit(g_body)
        gx = R[0][0] * g[0] + R[0][1] * g[1] + R[0][2] * g[2]
        gy = R[1][0] * g[0] + R[1][1] * g[1] + R[1][2] * g[2]
        gz = R[2][0] * g[0] + R[2][1] * g[1] + R[2][2] * g[2]
        pitch_deg = math.degrees(math.atan2(-gx, math.hypot(gy, gz)))
        half_deg = max(3.0, float(fc.get("half_deg", 8.0)) / max(0.3, min(3.0, float(gain_scale))))
        full_deg = 2.0 * half_deg
        p_ref = float(fc.get("p_mid_deg", 0.0))

        # Apply physical sign so positive lift always increases lift_deg
        s = -1.0 if int(sign_y) < 0 else 1.0
        if rest_at_bottom:
            lift = (pitch_deg - p_ref) * s
            # Floor-clamp auto-recenter when resting lower than previous desk floor
            if lift < -0.5:
                fc["p_mid_deg"] = pitch_deg
                lift = 0.0
            elif lift > full_deg:
                lift = full_deg
            # Map [floor_deadband .. full_deg] smoothly onto [0.0 .. 1.0].
            # A soft cloth strap on skin shifts ~1.5 deg after lifting; this guarantees
            # returning anywhere near desk rest lands cleanly at exact BOTTOM (y = H-1).
            floor_dz = min(1.8, 0.22 * full_deg)
            if lift <= floor_dz:
                norm = 0.0
            else:
                lin = min(1.0, (lift - floor_dz) / max(1.0, full_deg - floor_dz))
                # Progressive curve (slope 0.6x near bottom, 1.3x near top):
                # keeps BOTTOM steady and makes CENTER -> TOP effortless!
                norm = lin ** 1.35
            raw_target_y = (1.0 - norm) * float(self.screen_h - 1)
            rel = round(lift, 1)
        else:
            rel_raw = (pitch_deg - p_ref) * s
            if rel_raw < -half_deg:
                fc["p_mid_deg"] = pitch_deg + s * half_deg
                rel_raw = -half_deg
            elif rel_raw > half_deg:
                fc["p_mid_deg"] = pitch_deg - s * half_deg
                rel_raw = half_deg
            norm = max(-1.0, min(1.0, rel_raw / half_deg))
            if abs(norm) < 0.10:
                norm = 0.0
            raw_target_y = self.half_h - norm * self.half_h
            rel = round(rel_raw, 1)

        raw_norm = max(0.0, min(1.0, raw_target_y / max(1.0, float(self.screen_h - 1))))
        clean_norm = self.cleaner.update(raw_norm, dt_s, stationary=stationary)
        filt_y = clean_norm * float(self.screen_h - 1)
        dy_px = int(round(filt_y - self.target_y))
        self.target_y = filt_y
        self.last_eff_pitch = rel
        return filt_y, dy_px, rel

    def step_gravity(
        self,
        g_body,
        dt_s: float,
        sign_y: int = 1,
        gain_scale: float = 1.0,
    ) -> tuple[float, int, float]:
        """Map 3D gravity vector straight to [0..H-1] using calibrated u_vert."""
        gc = self.g_cal
        if gc is None:
            return self.half_h, 0, 0.0
        g_now = _unit(g_body)
        g_rest = gc["g_rest"]
        u_vert = gc["u_vert"]
        proj = _dot(_sub(g_now, g_rest), u_vert)
        up_p = max(0.03, abs(float(gc.get("up_proj", 0.15))))
        dn_p = max(0.03, abs(float(gc.get("dn_proj", -0.15))))
        scale = max(0.3, min(3.0, float(gain_scale)))
        # Tiny center deadband (~6% of calibrated half range)
        if proj >= 0:
            norm = min(1.0, (proj * scale) / up_p)
            if norm < 0.06:
                norm = 0.0
            # Positive projection = toward calibrated UP (y = 0)
            raw_target_y = self.half_h - norm * self.half_h
        else:
            norm = min(1.0, (abs(proj) * scale) / dn_p)
            if norm < 0.06:
                norm = 0.0
            raw_target_y = self.half_h + norm * self.half_h

        # Optional sign flip if user presses F
        if int(sign_y) < 0:
            raw_target_y = (self.screen_h - 1) - raw_target_y
        raw_target_y = max(0.0, min(float(self.screen_h - 1), raw_target_y))

        filt_y = self.filter.filter(raw_target_y, dt_s)
        dy_px = int(round(filt_y - self.target_y))
        self.target_y = filt_y
        approx_deg = round(math.degrees(math.asin(max(-1.0, min(1.0, proj)))), 1)
        self.last_eff_pitch = approx_deg
        return filt_y, dy_px, approx_deg

    def step(
        self,
        raw_pitch_deg: float,
        dt_s: float,
        px_per_deg_y: float = 56.0,
        sign_y: int = -1,
        angle_deadband_deg: float = 0.6,
    ) -> tuple[float, int, float]:
        """Fallback Euler pitch angle -> screen Y."""
        spd = max(10.0, float(px_per_deg_y))
        s = -1.0 if float(sign_y) < 0 else 1.0
        half_deg = max(4.0, min(60.0, self.half_h / spd))

        eff = float(raw_pitch_deg) - self.pitch_offset
        if eff < -half_deg:
            self.pitch_offset = float(raw_pitch_deg) + half_deg
            eff = -half_deg
        elif eff > half_deg:
            self.pitch_offset = float(raw_pitch_deg) - half_deg
            eff = half_deg
        self.last_eff_pitch = eff

        if abs(eff) < angle_deadband_deg:
            raw_target_y = self.half_h
        else:
            raw_target_y = self.half_h + (eff * s / half_deg) * self.half_h
        raw_target_y = max(0.0, min(float(self.screen_h - 1), raw_target_y))

        filt_y = self.filter.filter(raw_target_y, dt_s)
        dy_px = int(round(filt_y - self.target_y))
        self.target_y = filt_y
        return filt_y, dy_px, round(eff, 1)

    def glide(self, dt_s: float, deadband_px: float = 5.0) -> Optional[int]:
        """Smooth 120 Hz exponential glide toward target_y with tremor deadband."""
        err = self.target_y - self.display_y
        if abs(err) < deadband_px:
            return None
        alpha = min(1.0, dt_s / 0.018)
        self.display_y += err * alpha
        if abs(self.target_y - self.display_y) < 1.5:
            self.display_y = self.target_y
        return max(0, min(self.screen_h - 1, int(round(self.display_y))))

    def sim_y(self) -> float:
        return max(0.0, min(1.0, self.target_y / max(1.0, float(self.screen_h))))
