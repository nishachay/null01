"""
Canonical Signal Front-End for Silent Band v1.3.0.

Transforms raw 20-byte BLE packets (<IhhhhhhHH, Firmware v2.2/v2.3) into a
posture- and strap-twist-invariant 11-channel canonical stream:
  [yaw_u, pitch_u, roll_u,
   ux_grav, uy_grav, uz_grav,
   ax_lin_u, ay_lin_u, az_lin_u,
   gyro_mag, peak_jerk]

Pipeline:
  1. Variance-gated initial gyro bias + gravity lock (std < 1.5 deg/s)
  2. Continuous runtime ZUPT (0.0 deg/s resting drift)
  3. Madgwick 6-DoF gravity unit vector u_grav (with +-0.15 g accel gate)
  4. Gravity-subtracted linear acceleration a_lin = a - u_grav
  5. Gram-Schmidt Canonical User Frame R_canon built from u_grav and one
     0.5 s Left -> Right reference stroke (v_lr)
"""
from __future__ import annotations

import math
import struct
from typing import Optional

from .calibration import VarianceGatedCalibrator, ZUPTBiasTracker
from .filters import GravityTracker

PKT_FMT = "<IhhhhhhHH"
PKT_SIZE = 20

CANONICAL_CHANNELS = (
    "yaw_u",
    "pitch_u",
    "roll_u",
    "ux_grav",
    "uy_grav",
    "uz_grav",
    "ax_lin_u",
    "ay_lin_u",
    "az_lin_u",
    "gyro_mag",
    "peak_jerk",
)

Vec3 = tuple[float, float, float]
Mat3 = tuple[Vec3, Vec3, Vec3]


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(v: Vec3) -> float:
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def _normalize(v: Vec3) -> Optional[Vec3]:
    n = _norm(v)
    if n < 1e-9:
        return None
    return (v[0] / n, v[1] / n, v[2] / n)


def unpack_imu_packet(data: bytes) -> Optional[dict]:
    """
    Unpack a 20-byte Silent Band BLE IMU packet (<IhhhhhhHH).
    In Firmware v2.3, uint16 a2_raw holds 416 Hz peak inter-sample accel jerk (milli-g).
    """
    if len(data) != PKT_SIZE:
        return None
    ts_ms, ax_r, ay_r, az_r, gx_r, gy_r, gz_r, a2_raw, flags = struct.unpack(PKT_FMT, data)
    return {
        "ts_ms": int(ts_ms),
        "ax": ax_r / 1000.0,
        "ay": ay_r / 1000.0,
        "az": az_r / 1000.0,
        "gx": gx_r / 10.0,
        "gy": gy_r / 10.0,
        "gz": gz_r / 10.0,
        "peak_jerk": float(a2_raw),
        "flags": int(flags),
    }


def pack_imu_packet(
    ts_ms: int,
    ax_g: float,
    ay_g: float,
    az_g: float,
    gx_dps: float,
    gy_dps: float,
    gz_dps: float,
    peak_jerk_mg: float = 0.0,
    flags: int = 0,
) -> bytes:
    """Pack physical IMU values into the exact 20-byte <IhhhhhhHH BLE struct."""
    def _i16(v: float) -> int:
        return max(-32768, min(32767, int(round(v))))

    jerk_u16 = max(0, min(65535, int(round(peak_jerk_mg))))
    flags_u16 = max(0, min(65535, int(flags)))
    return struct.pack(
        PKT_FMT,
        int(ts_ms) & 0xFFFFFFFF,
        _i16(ax_g * 1000.0),
        _i16(ay_g * 1000.0),
        _i16(az_g * 1000.0),
        _i16(gx_dps * 10.0),
        _i16(gy_dps * 10.0),
        _i16(gz_dps * 10.0),
        jerk_u16,
        flags_u16,
    )


def build_gram_schmidt_frame(
    u_grav: Vec3,
    v_lr: Vec3,
    min_perp: float = 1e-3,
) -> tuple[Mat3, bool]:
    """
    Build a right-handed orthonormal Canonical User Frame R_canon = (X_user, Y_user, Z_world):
      Z_world = normalize(u_grav)
      X_user  = normalize(v_lr - (v_lr . Z_world) * Z_world)
      Y_user  = normalize(Z_world x X_user)

    Returns (R_canon, used_v_lr). If v_lr is nearly parallel to Z_world
    (pure planar yaw with no horizontal projection), falls back deterministically
    to a right-handed orthonormal basis orthogonal to Z_world and returns used_v_lr=False.
    """
    z_w = _normalize(u_grav)
    if z_w is None:
        z_w = (0.0, 0.0, 1.0)

    proj = _dot(v_lr, z_w)
    v_perp = (
        v_lr[0] - proj * z_w[0],
        v_lr[1] - proj * z_w[1],
        v_lr[2] - proj * z_w[2],
    )
    x_u = _normalize(v_perp) if _norm(v_perp) >= min_perp else None
    used_v_lr = x_u is not None
    if x_u is None:
        # Align fallback with verified physical ring L->R axis (-Z) when not parallel to gravity
        # so pitch_u/roll_u do not flip 90 deg between calibrated and uncalibrated sessions.
        ref: Vec3 = (0.0, 0.0, -1.0) if abs(z_w[2]) < 0.9 else (1.0, 0.0, 0.0)
        p = _dot(ref, z_w)
        x_u = _normalize((ref[0] - p * z_w[0], ref[1] - p * z_w[1], ref[2] - p * z_w[2]))
        assert x_u is not None

    y_u = _normalize(_cross(z_w, x_u))
    assert y_u is not None
    # Re-orthogonalize X_user = Y_user x Z_world to eliminate float drift
    x_u = _normalize(_cross(y_u, z_w))
    assert x_u is not None
    return (x_u, y_u, z_w), used_v_lr


def is_orthonormal_right_handed(mat: Mat3, tol: float = 1e-6) -> bool:
    """Verify R @ R^T == I and det(R) == +1 within tolerance."""
    r0, r1, r2 = mat
    if abs(_norm(r0) - 1.0) > tol or abs(_norm(r1) - 1.0) > tol or abs(_norm(r2) - 1.0) > tol:
        return False
    if abs(_dot(r0, r1)) > tol or abs(_dot(r0, r2)) > tol or abs(_dot(r1, r2)) > tol:
        return False
    det = _dot(r0, _cross(r1, r2))
    return abs(det - 1.0) <= tol


def project_canonical(
    r_canon: Mat3,
    g_debiased: Vec3,
    a_lin: Vec3,
    u_grav: Vec3,
    peak_jerk: float,
) -> dict:
    """Project debiased gyro and gravity-subtracted linear accel into R_canon."""
    x_u, y_u, z_w = r_canon
    yaw_u = _dot(z_w, g_debiased)
    pitch_u = _dot(x_u, g_debiased)
    roll_u = _dot(y_u, g_debiased)

    ax_lin_u = _dot(x_u, a_lin)
    ay_lin_u = _dot(y_u, a_lin)
    az_lin_u = _dot(z_w, a_lin)

    gyro_mag = _norm(g_debiased)
    return {
        "yaw_u": yaw_u,
        "pitch_u": pitch_u,
        "roll_u": roll_u,
        "ux_grav": u_grav[0],
        "uy_grav": u_grav[1],
        "uz_grav": u_grav[2],
        "ax_lin_u": ax_lin_u,
        "ay_lin_u": ay_lin_u,
        "az_lin_u": az_lin_u,
        "gyro_mag": gyro_mag,
        "peak_jerk": float(peak_jerk),
    }


class LRStrokeCalibrator:
    """
    Captures one 0.5 s Left -> Right reference stroke and returns the dominant
    integrated gyro vector v_lr used to construct the Gram-Schmidt R_canon frame.
    """

    def __init__(self, min_duration_s: float = 0.5, start_thresh_dps: float = 15.0, min_angle_deg: float = 5.0):
        self.min_duration_s = min_duration_s
        self.start_thresh_dps = start_thresh_dps
        self.min_angle_deg = min_angle_deg
        self.active = False
        self.moving = False
        self.elapsed_s = 0.0
        self.sum_vec = [0.0, 0.0, 0.0]
        self.samples: list[tuple[float, Vec3]] = []
        self.result: Optional[dict] = None

    def start(self) -> None:
        self.active = True
        self.moving = False
        self.elapsed_s = 0.0
        self.sum_vec = [0.0, 0.0, 0.0]
        self.samples.clear()
        self.result = None

    def cancel(self) -> None:
        self.active = False
        self.moving = False

    def push(self, gyro_dps: Vec3, dt_s: float) -> Optional[dict]:
        if not self.active:
            return None
        mag = _norm(gyro_dps)
        if not self.moving:
            if mag >= self.start_thresh_dps:
                self.moving = True
            else:
                return None

        self.elapsed_s += dt_s
        self.samples.append((dt_s, gyro_dps))
        self.sum_vec[0] += gyro_dps[0] * dt_s
        self.sum_vec[1] += gyro_dps[1] * dt_s
        self.sum_vec[2] += gyro_dps[2] * dt_s

        if self.elapsed_s < self.min_duration_s:
            return None

        self.active = False
        self.moving = False
        v_raw: Vec3 = (self.sum_vec[0], self.sum_vec[1], self.sum_vec[2])
        angle_deg = _norm(v_raw)
        v_unit = _normalize(v_raw)
        if v_unit is None or angle_deg < self.min_angle_deg:
            self.result = {
                "ok": False,
                "angle_deg": round(angle_deg, 2),
                "message": "Stroke too small — sweep smoothly Left to Right for 0.5 s.",
            }
            return self.result

        self.result = {
            "ok": True,
            "v_lr": list(v_unit),
            "angle_deg": round(angle_deg, 2),
        }
        return self.result

    def state(self) -> dict:
        return {
            "active": self.active,
            "moving": self.moving,
            "progress": round(min(1.0, self.elapsed_s / max(1e-6, self.min_duration_s)), 2),
            "result": self.result,
        }


class CanonicalSignalFrontend:
    """
    Stateful front-end combining bias locking, continuous ZUPT, Madgwick gravity,
    gravity subtraction, and Gram-Schmidt Canonical User Frame R_canon.
    """

    def __init__(self, madgwick_beta: float = 0.08):
        self.calibrator = VarianceGatedCalibrator()
        # Slightly wider stillness band for index-finger tremor (~2 deg/s) so runtime ZUPT
        # converges cleanly and eliminates residual gyro bias (e.g. -1.9 deg/s gy offset).
        self.zupt = ZUPTBiasTracker(mean_dev_dps=3.0, max_ptp_dps=7.0, hold_s=0.5, recovery_hold_s=0.8)
        self.tracker = GravityTracker(beta=madgwick_beta)
        self.lr_cal = LRStrokeCalibrator()

        self.bias = [0.0, 0.0, 0.0]
        self.cal_state = "calibrating"
        self.last_ts_ms: Optional[int] = None
        self.v_lr: Optional[Vec3] = None
        self.r_canon: Mat3 = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
        self.canon_ready = False
        self.canon_used_v_lr = False

    def reset(self) -> None:
        self.calibrator.reset()
        self.zupt.reset()
        self.lr_cal.cancel()
        self.bias = [0.0, 0.0, 0.0]
        self.cal_state = "calibrating"
        self.last_ts_ms = None
        self.canon_ready = False
        self.canon_used_v_lr = False

    def set_r_canon_from_v_lr(self, v_lr: Vec3, u_grav: Optional[Vec3] = None) -> Mat3:
        g = u_grav if u_grav is not None else self.tracker.gravity_body()
        self.v_lr = v_lr
        self.r_canon, self.canon_used_v_lr = build_gram_schmidt_frame(g, v_lr)
        self.canon_ready = True
        return self.r_canon

    def set_canonical_frame(self, r_canon: Mat3, v_lr: Optional[Vec3] = None) -> None:
        self.r_canon = r_canon
        self.v_lr = v_lr
        self.canon_ready = True
        self.canon_used_v_lr = v_lr is not None

    def start_lr_stroke(self) -> None:
        self.lr_cal.start()

    def process_packet(self, data: bytes, now: float) -> Optional[dict]:
        pkt = unpack_imu_packet(data)
        if pkt is None:
            return None
        return self.process_sample(
            ts_ms=pkt["ts_ms"],
            ax=pkt["ax"],
            ay=pkt["ay"],
            az=pkt["az"],
            gx_raw=pkt["gx"],
            gy_raw=pkt["gy"],
            gz_raw=pkt["gz"],
            peak_jerk=pkt["peak_jerk"],
            flags=pkt["flags"],
            now=now,
        )

    def process_sample(
        self,
        ts_ms: int,
        ax: float,
        ay: float,
        az: float,
        gx_raw: float,
        gy_raw: float,
        gz_raw: float,
        peak_jerk: float,
        flags: int,
        now: float,
    ) -> dict:
        if self.last_ts_ms is None:
            dt = 0.015
        else:
            delta_ms = (ts_ms - self.last_ts_ms) & 0xFFFFFFFF
            dt = max(0.002, min(0.08, delta_ms / 1000.0))
        self.last_ts_ms = ts_ms

        if self.cal_state == "calibrating":
            locked = self.calibrator.push(now, ax, ay, az, gx_raw, gy_raw, gz_raw)
            if locked is not None:
                bias, (amx, amy, amz) = locked
                self.bias = list(bias)
                self.tracker.init_from_accel(amx, amy, amz)
                self.zupt.reset()
                self.cal_state = "locked"
                if self.v_lr is not None:
                    self.set_r_canon_from_v_lr(self.v_lr, self.tracker.gravity_body())
            u_grav = self.tracker.gravity_body()
            return {
                "ts_ms": ts_ms,
                "dt_s": dt,
                "cal_state": self.cal_state,
                "cal_progress": self.calibrator.progress,
                "zupt_active": False,
                "canon_ready": self.canon_ready,
                "ax": ax,
                "ay": ay,
                "az": az,
                "gx": gx_raw,
                "gy": gy_raw,
                "gz": gz_raw,
                "peak_jerk": peak_jerk,
                "flags": flags,
                "yaw_u": 0.0,
                "pitch_u": 0.0,
                "roll_u": 0.0,
                "ux_grav": u_grav[0],
                "uy_grav": u_grav[1],
                "uz_grav": u_grav[2],
                "ax_lin_u": 0.0,
                "ay_lin_u": 0.0,
                "az_lin_u": 0.0,
                "gyro_mag": 0.0,
            }

        zupt_active = self.zupt.update(now, self.bias, gx_raw, gy_raw, gz_raw, ax, ay, az)
        gx = gx_raw - self.bias[0]
        gy = gy_raw - self.bias[1]
        gz = gz_raw - self.bias[2]

        self.tracker.update(gx, gy, gz, ax, ay, az, dt, still=zupt_active)
        u_grav = self.tracker.gravity_body()

        if self.lr_cal.active:
            res = self.lr_cal.push((gx, gy, gz), dt)
            if res and res.get("ok"):
                self.set_r_canon_from_v_lr(tuple(res["v_lr"]), u_grav)

        # Zero debiased gyro during confirmed ZUPT rest (0.0 deg/s resting drift)
        g_eff: Vec3 = (0.0, 0.0, 0.0) if zupt_active else (gx, gy, gz)
        # Gravity-subtracted linear acceleration
        a_lin: Vec3 = (ax - u_grav[0], ay - u_grav[1], az - u_grav[2])

        # Refresh R_canon against live gravity while preserving L->R reference direction
        if self.v_lr is not None and not self.canon_ready:
            self.set_r_canon_from_v_lr(self.v_lr, u_grav)
        elif not self.canon_ready:
            self.r_canon, self.canon_used_v_lr = build_gram_schmidt_frame(u_grav, (0.0, 0.0, -1.0))

        canon = project_canonical(self.r_canon, g_eff, a_lin, u_grav, peak_jerk)
        return {
            "ts_ms": ts_ms,
            "dt_s": dt,
            "cal_state": self.cal_state,
            "cal_progress": 1.0,
            "zupt_active": zupt_active,
            "canon_ready": self.canon_ready,
            "ax": ax,
            "ay": ay,
            "az": az,
            "gx": gx_raw,
            "gy": gy_raw,
            "gz": gz_raw,
            "gx_deb": g_eff[0],
            "gy_deb": g_eff[1],
            "gz_deb": g_eff[2],
            "flags": flags,
            **canon,
        }

    def frame_vector(self, frame: dict, include_jerk: bool = True) -> list[float]:
        """Return canonical 10-ch (pointer_net) or 11-ch (intent_net) feature vector."""
        names = CANONICAL_CHANNELS if include_jerk else CANONICAL_CHANNELS[:-1]
        return [float(frame[k]) for k in names]

    def metadata(self) -> dict:
        return {
            "r_canon": [list(row) for row in self.r_canon],
            "v_lr": list(self.v_lr) if self.v_lr is not None else None,
            "canon_ready": self.canon_ready,
            "canon_used_v_lr": self.canon_used_v_lr,
            "bias": [round(b, 4) for b in self.bias],
        }
