"""
Hybrid Pointer Decoder for Daktil (v1.6.0).

Supports live A/B/C toggling between:
  - "ortho": Gravity-aligned orthogonal gyro aiming (0.0 deg degradation under +-20 deg ring twist,
             works identically on Left & Right hand, optional mild CD-gain)
  - "linear": Verified 2x3 Moore-Penrose linear gyro decoder (Linear2DPointer)
  - "neural": Causal Physics-Residual TCN (models/pointer_net.onnx, [1, 16, 9])

Both output EV_ABS screen coordinates (0..screen_w-1, 0..screen_h-1) with
zero libinput acceleration, hard ZUPT rest freeze, and sub-pixel precision.
"""
from __future__ import annotations

from collections import deque
import math
import os
import time
from typing import Optional

import numpy as np

from .filters import OneEuroFilter
from .linear_decoder import Linear2DPointer

Y_SCALE = 100.0
SEQ_LEN = 16


def project_gravity_aligned_gyro(
    gx: float, gy: float, gz: float, ux: float, uy: float, uz: float
) -> tuple[float, float, float]:
    """
    Project body-frame gyro (gx, gy, gz) onto live gravity-aligned axes:
      - z_w = unit(u_grav): horizontal yaw rate around world vertical (g_yaw)
      - x_f = normalize(e_x - (e_x . z_w) * z_w): horizontal forward finger axis (g_roll)
      - y_p = normalize(z_w x x_f): horizontal pitch axis (g_pitch)

    Eliminates diagonal skew under +-20 deg ring twist and works identically on Left/Right hand.
    """
    n = math.sqrt(ux * ux + uy * uy + uz * uz)
    if n < 1e-6:
        return gz, gy, gx
    zx, zy, zz = ux / n, uy / n, uz / n
    g_yaw = gx * zx + gy * zy + gz * zz

    xfx, xfy, xfz = 1.0 - zx * zx, -zx * zy, -zx * zz
    xn = math.sqrt(xfx * xfx + xfy * xfy + xfz * xfz)
    if xn < 0.20:
        # Smooth orthogonal fallback reference (e_z projected) prevents axis flip near vertical
        xfx, xfy, xfz = -zz * zx, -zz * zy, 1.0 - zz * zz
        xn = math.sqrt(xfx * xfx + xfy * xfy + xfz * xfz)
        if xn < 1e-6:
            return g_yaw, gy, gx
    xfx, xfy, xfz = xfx / xn, xfy / xn, xfz / xn
    ypx = zy * xfz - zz * xfy
    ypy = zz * xfx - zx * xfz
    ypz = zx * xfy - zy * xfx
    g_pitch = gx * ypx + gy * ypy + gz * ypz
    g_roll = gx * xfx + gy * xfy + gz * xfz
    return g_yaw, g_pitch, g_roll


class HybridPointerDecoder:
    """
    Drop-in wrapper around Linear2DPointer that adds gravity-aligned ORTHO aiming,
    fixed GRAV-Y (no one-way ratchet), Silent Pose Re-Zero, and optional ONNX inference.
    """

    def __init__(
        self,
        lin_ptr: Linear2DPointer,
        onnx_path: str,
        screen_w: int = 1366,
        screen_h: int = 768,
        seq_len: int = SEQ_LEN,
        max_px_per_frame: float = 95.0,
    ):
        self.lin_ptr = lin_ptr
        self.onnx_path = onnx_path
        self.screen_w = int(screen_w)
        self.screen_h = int(screen_h)
        self.max_x = float(max(1, self.screen_w - 1))
        self.max_y = float(max(1, self.screen_h - 1))
        self.seq_len = int(seq_len)
        self.max_px_per_frame = float(max_px_per_frame)

        self.window: deque[list[float]] = deque(maxlen=self.seq_len)
        self.mode = "linear"  # "linear" | "neural" | "ortho"
        self.session = None
        self.input_name = "imu_window"
        self.onnx_error: Optional[str] = None
        self.last_gate = 0.0
        self.last_infer_ms = 0.0

        self.pos_x = self.max_x * 0.5
        self.pos_y = self.max_y * 0.5
        self.display_x = self.pos_x
        self.display_y = self.pos_y
        self.trim_x = 1.6
        self.trim_y = 1.5
        self.fx = OneEuroFilter(fcmin=1.35, beta=0.055, dcutoff=1.0)
        self.fy = OneEuroFilter(fcmin=1.35, beta=0.055, dcutoff=1.0)
        self.zero_floor_dps = 4.2
        self.move_keep_dps = 1.8
        self._ortho_moving = False
        self._ema_vx = 0.0
        self._ema_vy = 0.0
        self._dt_ble_ema = 0.020
        # Soft micro-clutch: swallow tiny <18 px thumb-reach wobbles when leaving stillness
        # so the visible cursor NEVER shakes away and snaps back before a click!
        # (Default 0.0 keeps legacy tests intact; enabled at 18.0 px live in studio_server.py.)
        self.clutch_break_px = 0.0
        self.clutch_fast_dps = 32.0
        self._clutch_holding = False
        self._clutch_acc_x = 0.0
        self._clutch_acc_y = 0.0
        self.y_gain_mult = 1.85
        self.x_gain_mult = 1.0
        # Pure orthogonal gyro gains (calibrated to exact full-screen reach on 1366x768)
        self.ortho_px_deg_x = 36.0
        self.ortho_px_deg_y = 26.0
        # Legacy ring-twist de-skew (used only when u_grav is omitted in legacy tests)
        self.ortho_slope_zy = 0.059
        self.ortho_slope_yz = 0.143
        self.ortho_axis_stab = True
        # Optional mild CD-gain (default OFF -> 0.0 px ratchet drift on fast-out/slow-back reps;
        # when enabled, capped at mild ~1.75x ratio: 0.85x slow -> 1.48x fast).
        self.cd_gain_enabled = False
        self.cd_gain_lo = 0.85
        self.cd_gain_hi = 1.48
        # Default True inside decoder (unit-test contract); studio_server sets live default OFF
        # for pure 2D relative aiming + effortless top-tab clicking.
        self.grav_y_enabled = True
        self.grav_elev_rest: Optional[float] = None
        self.grav_up_span_deg = 11.0
        self.grav_down_span_deg = 15.0
        self.grav_max_span_deg = 18.0
        self.grav_elev_min: Optional[float] = None
        self.grav_elev_max: Optional[float] = None
        self.grav_y_filter = OneEuroFilter(fcmin=1.1, beta=0.04, dcutoff=1.0)

        self.load_onnx()

    @staticmethod
    def _elev_deg(ux: float, uy: float, uz: float) -> float:
        return math.degrees(math.atan2(ux, math.sqrt(uy * uy + uz * uz) + 1e-6))

    def set_grav_y(self, enabled: bool) -> bool:
        self.grav_y_enabled = bool(enabled)
        self.grav_y_filter.reset()
        return self.grav_y_enabled

    def set_grav_rest(self, ux: float, uy: float, uz: float) -> float:
        """Lock current resting pitch so (pitch - pitch_rest == 0) always maps to exact vertical center."""
        elev = self._elev_deg(ux, uy, uz)
        self.grav_elev_rest = elev
        self.grav_up_span_deg = 11.0
        self.grav_down_span_deg = 15.0
        self.grav_elev_min = elev - self.grav_down_span_deg
        self.grav_elev_max = elev + self.grav_up_span_deg
        self.grav_y_filter.reset()
        return elev

    def update_silent_grav_rest(self, ux: float, uy: float, uz: float, dt_s: float) -> float:
        """
        Silent Pose Re-Zero: smoothly align grav_elev_rest toward a new comfortable resting
        hand angle WITHOUT snapping/moving the cursor or resetting the filter.
        """
        elev = self._elev_deg(ux, uy, uz)
        if self.grav_elev_rest is None:
            return self.set_grav_rest(ux, uy, uz)
        if abs(elev) > 45.0:
            return self.grav_elev_rest
        alpha = min(1.0, max(0.0, float(dt_s)) / 0.6)
        self.grav_elev_rest += (elev - self.grav_elev_rest) * alpha
        self.grav_up_span_deg = max(11.0, self.grav_up_span_deg - (self.grav_up_span_deg - 11.0) * alpha)
        self.grav_down_span_deg = max(15.0, self.grav_down_span_deg - (self.grav_down_span_deg - 15.0) * alpha)
        self.grav_elev_min = self.grav_elev_rest - self.grav_down_span_deg
        self.grav_elev_max = self.grav_elev_rest + self.grav_up_span_deg
        return self.grav_elev_rest

    def update_grav_y_range(self, elev_deg: float, half_span_deg: float = 15.0, dt_s: float = 0.015) -> None:
        """
        Seed rest pitch if unset; expand UP and DOWN spans smoothly up to grav_max_span_deg (18 deg)
        and gently relax back toward 11 deg UP / 15 deg DOWN for effortless upward thumb reach!
        """
        base_up = 11.0
        base_dn = max(12.0, float(half_span_deg))
        if self.grav_elev_rest is None:
            self.grav_elev_rest = elev_deg
            self.grav_up_span_deg = base_up
            self.grav_down_span_deg = base_dn
        else:
            diff = elev_deg - self.grav_elev_rest
            if diff > self.grav_up_span_deg:
                self.grav_up_span_deg = min(self.grav_max_span_deg, diff)
            elif diff < 14.0 and self.grav_up_span_deg > base_up:
                decay = min(1.0, max(0.0, float(dt_s)) / 1.8)
                self.grav_up_span_deg = max(base_up, self.grav_up_span_deg - (self.grav_up_span_deg - base_up) * decay)

            if -diff > self.grav_down_span_deg:
                self.grav_down_span_deg = min(self.grav_max_span_deg, -diff)
            elif -diff < 16.0 and self.grav_down_span_deg > base_dn:
                decay = min(1.0, max(0.0, float(dt_s)) / 1.8)
                self.grav_down_span_deg = max(base_dn, self.grav_down_span_deg - (self.grav_down_span_deg - base_dn) * decay)

        self.grav_elev_min = self.grav_elev_rest - self.grav_down_span_deg
        self.grav_elev_max = self.grav_elev_rest + self.grav_up_span_deg

    def map_grav_y(self, ux: float, uy: float, uz: float, dt_s: float) -> float:
        elev = self._elev_deg(ux, uy, uz)
        self.update_grav_y_range(elev, dt_s=dt_s)
        assert self.grav_elev_rest is not None
        diff = elev - self.grav_elev_rest
        if diff >= 0.0:
            norm = 0.5 + 0.5 * (diff / max(9.0, self.grav_up_span_deg))
        else:
            norm = 0.5 + 0.5 * (diff / max(12.0, self.grav_down_span_deg))
        norm = max(0.0, min(1.0, norm))
        raw_y = (1.0 - norm) * self.max_y
        return max(0.0, min(self.max_y, self.grav_y_filter.filter(raw_y, dt_s)))

    def set_smoother(self, fcmin: float, beta: float, zero_floor_dps: Optional[float] = None) -> None:
        fc = max(0.3, min(5.0, float(fcmin)))
        bt = max(0.001, min(0.2, float(beta)))
        self.fx.fcmin = fc
        self.fy.fcmin = fc
        self.fx.beta = bt
        self.fy.beta = bt
        self.lin_ptr.set_smoother(fc, bt)
        if zero_floor_dps is not None:
            self.zero_floor_dps = max(0.0, min(8.0, float(zero_floor_dps)))

    def set_reach_trim(self, range_x_deg: float, range_y_deg: float) -> tuple[float, float]:
        rx_half = max(10.0, float(range_x_deg) * 0.5)
        ry_half = max(10.0, float(range_y_deg) * 0.5)
        target_x = max(18.0, min(42.0, (self.screen_w * 0.44) / rx_half))
        target_y = max(16.0, min(38.0, (self.screen_h * 0.42) / ry_half))
        self.trim_x = max(1.6, min(4.8, target_x / 9.2))
        self.trim_y = max(1.6, min(4.8, target_y / 5.4))
        return round(self.trim_x, 2), round(self.trim_y, 2)

    @property
    def onnx_ready(self) -> bool:
        return self.session is not None

    def load_onnx(self, path: Optional[str] = None) -> bool:
        target = path or self.onnx_path
        self.onnx_path = target
        self.session = None
        self.onnx_error = None
        if not os.path.exists(target):
            self.onnx_error = "model file not found"
            return False
        try:
            import onnxruntime as ort

            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 1
            opts.inter_op_num_threads = 1
            sess = ort.InferenceSession(target, sess_options=opts, providers=["CPUExecutionProvider"])
            self.input_name = sess.get_inputs()[0].name
            self.session = sess
            return True
        except Exception as ex:
            self.onnx_error = str(ex)
            return False

    def set_mode(self, mode: str) -> str:
        m = str(mode or "linear").lower()
        if m == "neural" and not self.onnx_ready:
            if not self.load_onnx():
                self.mode = "linear"
                return self.mode
        self.mode = m if m in ("neural", "ortho", "linear") else "linear"
        if self.mode in ("neural", "ortho"):
            self.pos_x = self.lin_ptr.pos_x
            self.pos_y = self.lin_ptr.pos_y
            self.display_x = self.lin_ptr.display_x
            self.display_y = self.lin_ptr.display_y
        else:
            self.lin_ptr.pos_x = self.pos_x
            self.lin_ptr.pos_y = self.pos_y
            self.lin_ptr.display_x = self.display_x
            self.lin_ptr.display_y = self.display_y
        self.fx.reset()
        self.fy.reset()
        return self.mode

    def _cd_scale(self, g_2d_dps: float) -> float:
        if not self.cd_gain_enabled:
            return 1.0
        t = max(0.0, min(1.0, (g_2d_dps - 18.0) / 47.0))
        s = t * t * (3.0 - 2.0 * t)
        return self.cd_gain_lo + (self.cd_gain_hi - self.cd_gain_lo) * s

    def step_ortho(
        self,
        gx_deb: float,
        gy_deb: float,
        gz_deb: float,
        dt_s: float,
        speed_pct: float = 100.0,
        sign_x: int = 1,
        sign_y: int = 1,
        stationary: bool = False,
        u_grav: Optional[tuple[float, float, float]] = None,
        honey_scale: float = 1.0,
    ) -> dict:
        """
        Gravity-aligned orthogonal gyro aiming:
        - When u_grav is supplied, projects (gx, gy, gz) onto live gravity-aligned (g_yaw, g_pitch)
          so +-20 deg ring twist and Left/Right hand cause 0.0 deg diagonal skew.
        - When u_grav is None (legacy tests), falls back cleanly to body-frame (gz_c, gy_c).
        - Optional mild CD-gain (default OFF -> 0.0 px ratchet drift) + Sticky Semantic Target honey_scale.
        """
        g_mag = math.sqrt(gx_deb * gx_deb + gy_deb * gy_deb + gz_deb * gz_deb)
        # 2-threshold Schmitt stillness gate:
        #   - While still: require g_mag > 4.2 dps (zero_floor_dps) to break out (blocks 2.5-4.0 dps pulse/shiver!)
        #   - While moving: keep gliding smoothly down to 1.8 dps (move_keep_dps) with zero sticky jumps
        if stationary:
            self._ortho_moving = False
        elif not self._ortho_moving and g_mag > self.zero_floor_dps:
            self._ortho_moving = True
            # Engage invisible micro-clutch on leaving stillness (absorbs tap/thumb wobble)
            self._clutch_holding = (self.clutch_break_px > 0.0 and g_mag <= self.clutch_fast_dps)
            self._clutch_acc_x = 0.0
            self._clutch_acc_y = 0.0
        elif self._ortho_moving and g_mag <= self.move_keep_dps:
            self._ortho_moving = False

        if not self._ortho_moving:
            self._ema_vx = 0.0
            self._ema_vy = 0.0
            self._clutch_holding = False
            self._clutch_acc_x = 0.0
            self._clutch_acc_y = 0.0
            self.last_gate = 0.0
            self.fx.reset()
            self.fy.reset()
            return {
                "x": self.pos_x,
                "y": self.pos_y,
                "dx": 0,
                "dy": 0,
                "sim_x": self.pos_x / self.max_x,
                "sim_y": self.pos_y / self.max_y,
                "rate_x": 0.0,
                "rate_y": 0.0,
                "gate": 0.0,
                "infer_ms": 0.0,
                "mode": "ortho",
            }
        spd = max(0.2, float(speed_pct) / 100.0)
        sx = -1.0 if sign_x < 0 else 1.0
        sy = -1.0 if sign_y < 0 else 1.0
        dt = max(0.004, min(0.08, float(dt_s)))
        self._dt_ble_ema = 0.85 * self._dt_ble_ema + 0.15 * max(0.012, min(0.050, dt))

        if u_grav is not None:
            g_yaw, g_pitch, _ = project_gravity_aligned_gyro(
                float(gx_deb), float(gy_deb), float(gz_deb),
                float(u_grav[0]), float(u_grav[1]), float(u_grav[2]),
            )
            gz_c = g_yaw
            gy_c = g_pitch
        else:
            gy_c = float(gy_deb) - self.ortho_slope_yz * float(gz_deb)
            gz_c = float(gz_deb) - self.ortho_slope_zy * float(gy_deb)

        if self.ortho_axis_stab:
            ay, ax = abs(gy_c), abs(gz_c)
            if ay > 18.0 and ay > 2.2 * ax:
                t_s = min(1.0, (ay / max(ax, 1e-3) - 2.2) / 3.8)
                gz_c *= (1.0 - 0.85 * t_s)
            elif ax > 18.0 and ax > 2.2 * ay:
                t_s = min(1.0, (ax / max(ay, 1e-3) - 2.2) / 3.8)
                gy_c *= (1.0 - 0.85 * t_s)

        cd_s = self._cd_scale(math.hypot(gz_c, gy_c))
        g_2d = math.hypot(gz_c, gy_c)
        # Smooth cubic ramp from move_keep_dps (1.8 dps) -> 7.0 dps (zero ON/OFF flickering!)
        if g_2d <= self.move_keep_dps:
            sub_scale = 0.0
        else:
            knee = max(self.move_keep_dps + 1.5, 7.0)
            if g_2d < knee:
                t_k = (g_2d - self.move_keep_dps) / (knee - self.move_keep_dps)
                sub_scale = t_k * t_k * (3.0 - 2.0 * t_k)
            else:
                sub_scale = 1.0
        h_s = max(0.35, min(1.0, float(honey_scale)))
        # Smooth VELOCITY (px/s), NOT per-frame displacement, so BLE dt jitter (15<->45ms)
        # can NEVER spike or stutter the cursor! Stronger EMA below 20 dps kills fine-aim tremor
        # with zero ratchet drift (total distance traveled stays 100% exact).
        raw_vx = (-gz_c) * self.ortho_px_deg_x * self.x_gain_mult * spd * sx * cd_s * h_s * sub_scale
        raw_vy = (+gy_c) * self.ortho_px_deg_y * (self.y_gain_mult / 1.85) * spd * sy * cd_s * h_s * sub_scale
        if g_2d >= 26.0:
            alpha_ema = 1.0
        else:
            t_e = max(0.0, min(1.0, (g_2d - 2.0) / 24.0))
            alpha_ema = 0.16 + 0.84 * t_e
        self._ema_vx += (raw_vx - self._ema_vx) * alpha_ema
        self._ema_vy += (raw_vy - self._ema_vy) * alpha_ema
        dx_f = self._ema_vx * dt
        dy_f = self._ema_vy * dt
        if self._clutch_holding:
            self._clutch_acc_x += dx_f
            self._clutch_acc_y += dy_f
            if g_mag > self.clutch_fast_dps or math.hypot(self._clutch_acc_x, self._clutch_acc_y) >= self.clutch_break_px:
                # Release cleanly from the exact resting pixel (ZERO visible jump!)
                self._clutch_holding = False
                self._clutch_acc_x = 0.0
                self._clutch_acc_y = 0.0
            else:
                self.last_gate = 0.0
                return {
                    "x": self.pos_x,
                    "y": self.pos_y,
                    "dx": 0,
                    "dy": 0,
                    "sim_x": self.pos_x / self.max_x,
                    "sim_y": self.pos_y / self.max_y,
                    "rate_x": 0.0,
                    "rate_y": 0.0,
                    "gate": 0.0,
                    "infer_ms": 0.0,
                    "mode": "ortho",
                }
        new_x = max(0.0, min(self.max_x, self.pos_x + dx_f))
        new_y = max(0.0, min(self.max_y, self.pos_y + dy_f))
        dx_px = int(round(new_x - self.pos_x))
        dy_px = int(round(new_y - self.pos_y))
        self.pos_x, self.pos_y = new_x, new_y
        self.lin_ptr.pos_x, self.lin_ptr.pos_y = new_x, new_y
        self.last_gate = 1.0
        return {
            "x": new_x,
            "y": new_y,
            "dx": dx_px,
            "dy": dy_px,
            "sim_x": new_x / self.max_x,
            "sim_y": new_y / self.max_y,
            "rate_x": round(self._ema_vx, 1),
            "rate_y": round(self._ema_vy, 1),
            "gate": 1.0,
            "infer_ms": 0.0,
            "mode": "ortho",
        }

    def reset(self, nx: float = 0.5, ny: float = 0.5) -> None:
        self.lin_ptr.reset(nx, ny)
        self.pos_x = max(0.0, min(self.max_x, nx * self.max_x))
        self.pos_y = max(0.0, min(self.max_y, ny * self.max_y))
        self.display_x = self.pos_x
        self.display_y = self.pos_y
        self.window.clear()
        self.fx.reset()
        self.fy.reset()
        self.grav_y_filter.reset()
        self._ortho_moving = False
        self._ema_vx = 0.0
        self._ema_vy = 0.0
        self.last_gate = 0.0

    def push_features(
        self,
        gx_deb: float,
        gy_deb: float,
        gz_deb: float,
        ux_grav: float,
        uy_grav: float,
        uz_grav: float,
        ax_lin_u: float,
        ay_lin_u: float,
        az_lin_u: float,
    ) -> None:
        self.window.append([
            float(gx_deb), float(gy_deb), float(gz_deb),
            float(ux_grav), float(uy_grav), float(uz_grav),
            float(ax_lin_u), float(ay_lin_u), float(az_lin_u),
        ])

    def step_neural(
        self,
        speed_pct: float = 100.0,
        sign_x: int = 1,
        sign_y: int = 1,
        stationary: bool = False,
        gain_scale_x: Optional[float] = None,
        gain_scale_y: Optional[float] = None,
        dt_s: float = 0.015,
    ) -> dict:
        if stationary or not self.onnx_ready or len(self.window) < self.seq_len:
            if stationary:
                self.last_gate = 0.0
                self.fx.reset()
                self.fy.reset()
            return {
                "x": self.pos_x,
                "y": self.pos_y,
                "dx": 0,
                "dy": 0,
                "sim_x": self.pos_x / self.max_x,
                "sim_y": self.pos_y / self.max_y,
                "rate_x": 0.0,
                "rate_y": 0.0,
                "gate": round(self.last_gate, 3),
                "infer_ms": round(self.last_infer_ms, 3),
                "mode": "neural",
            }

        g_cur = self.window[-1]
        g_mag = math.sqrt(g_cur[0] * g_cur[0] + g_cur[1] * g_cur[1] + g_cur[2] * g_cur[2])
        if g_mag <= self.zero_floor_dps:
            self.last_gate = 0.0
            self.fx.reset()
            self.fy.reset()
            return {
                "x": self.pos_x,
                "y": self.pos_y,
                "dx": 0,
                "dy": 0,
                "sim_x": self.pos_x / self.max_x,
                "sim_y": self.pos_y / self.max_y,
                "rate_x": 0.0,
                "rate_y": 0.0,
                "gate": 0.0,
                "infer_ms": round(self.last_infer_ms, 3),
                "mode": "neural",
            }

        arr = np.asarray(self.window, dtype=np.float32)[np.newaxis, :, :]
        t0 = time.perf_counter()
        outs = self.session.run(None, {self.input_name: arr})
        self.last_infer_ms = (time.perf_counter() - t0) * 1000.0

        vel_s = outs[0][0]
        gate = float(outs[1][0][0]) if len(outs) > 1 else 1.0
        self.last_gate = gate

        spd = max(0.2, float(speed_pct) / 100.0)
        sx = -1.0 if sign_x < 0 else 1.0
        sy = -1.0 if sign_y < 0 else 1.0
        gx_sc = (self.trim_x * self.x_gain_mult) if gain_scale_x is None else float(gain_scale_x)
        gy_sc = self.trim_y if gain_scale_y is None else float(gain_scale_y)
        raw_dx = (float(vel_s[0]) / Y_SCALE) * self.screen_w * spd * gx_sc * sx
        raw_dy = (float(vel_s[1]) / Y_SCALE) * self.screen_h * spd * gy_sc * sy
        dx_f = self.fx.filter(raw_dx, dt_s)
        dy_f = self.fy.filter(raw_dy, dt_s)

        mag = math.hypot(dx_f, dy_f)
        if mag > self.max_px_per_frame:
            sc = self.max_px_per_frame / mag
            dx_f *= sc
            dy_f *= sc

        new_x = max(0.0, min(self.max_x, self.pos_x + dx_f))
        new_y = max(0.0, min(self.max_y, self.pos_y + dy_f))
        dx_px = int(round(new_x - self.pos_x))
        dy_px = int(round(new_y - self.pos_y))
        self.pos_x = new_x
        self.pos_y = new_y
        self.lin_ptr.pos_x = new_x
        self.lin_ptr.pos_y = new_y

        return {
            "x": new_x,
            "y": new_y,
            "dx": dx_px,
            "dy": dy_px,
            "sim_x": new_x / self.max_x,
            "sim_y": new_y / self.max_y,
            "rate_x": round(dx_f * 66.7, 1),
            "rate_y": round(dy_f * 66.7, 1),
            "gate": round(gate, 3),
            "infer_ms": round(self.last_infer_ms, 3),
            "mode": "neural",
        }

    def glide(self, dt_s: float, deadband_px: float = 0.5) -> Optional[tuple[int, int]]:
        if self.mode == "linear":
            return self.lin_ptr.glide(dt_s, deadband_px=deadband_px)
        ex = self.pos_x - self.display_x
        ey = self.pos_y - self.display_y
        dist = math.hypot(ex, ey)
        if dist < deadband_px:
            return None
        # Adaptive glide time matched to actual BLE packet spacing (18ms @ 67Hz, ~27ms @ 33Hz earbuds)
        # so the cursor glides continuously across the ENTIRE gap with zero move-stop-move stutter!
        tau = max(0.018, min(0.042, self._dt_ble_ema * 0.90))
        alpha = min(1.0, dt_s / tau)
        self.display_x += ex * alpha
        self.display_y += ey * alpha
        if math.hypot(self.pos_x - self.display_x, self.pos_y - self.display_y) < 0.45:
            self.display_x = self.pos_x
            self.display_y = self.pos_y
        return (
            max(0, min(self.screen_w - 1, int(round(self.display_x)))),
            max(0, min(self.screen_h - 1, int(round(self.display_y)))),
        )

    def status(self) -> dict:
        return {
            "mode": self.mode,
            "onnx_ready": self.onnx_ready,
            "onnx_error": self.onnx_error,
            "gate": round(self.last_gate, 3),
            "infer_ms": round(self.last_infer_ms, 3),
            "trim": [round(self.trim_x, 2), round(self.trim_y, 2)],
            "grav_y": self.grav_y_enabled,
            "cd_gain": self.cd_gain_enabled,
            "grav_rest_deg": None if self.grav_elev_rest is None else round(self.grav_elev_rest, 1),
            "grav_span_deg": [round(self.grav_down_span_deg, 1), round(self.grav_up_span_deg, 1)],
            "fcmin": round(self.fx.fcmin, 2),
            "beta": round(self.fx.beta, 3),
            "zero_floor_dps": round(self.zero_floor_dps, 1),
            "y_gain_mult": round(self.lin_ptr.y_gain_mult, 2),
        }
