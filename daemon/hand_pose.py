"""
xioTechnologies/Fusion (imufusion) 6-DoF AHRS wrapper + guided 3-step hand mapper.

CRITICAL INVARIANT (from real robotics / xioTechnologies/Fusion):
  The sensor-to-hand rotation matrix R MUST ALWAYS be a proper right-handed
  rotation (det(R) == +1). Negating a single axis (e.g. yaw_sign = -1 on Z)
  flips gravity upside down (roll = ~180 deg) and breaks quaternion fusion.
  Screen horizontal polarity (yaw_sign for REL_X) is applied ONLY after AHRS.
"""
import json
import os
import re
import subprocess
from typing import Optional

import imufusion
import numpy as np


def detect_screen_size() -> tuple[int, int]:
    """Detect primary display width x height on Ubuntu (xrandr fallback 1366x768)."""
    try:
        out = subprocess.check_output(
            ["xrandr", "--current"], stderr=subprocess.DEVNULL, text=True, timeout=2.0
        )
        m = re.search(r"connected primary (\d+)x(\d+)", out)
        if not m:
            m = re.search(r"(\d+)x(\d+)\s+\d+\.\d+\*", out)
        if m:
            return int(m.group(1)), int(m.group(2))
    except Exception:
        pass
    return 1366, 768


# Default is proper right-handed identity (det = +1). No flipped Z axis!
DEFAULT_HAND_MAP = {
    "mapped": False,
    "screen_w": 1366,
    "screen_h": 768,
    "yaw_axis": 2,         # sensor Z (up on flat hand)
    "yaw_axis_sign": 1,    # +Z up (right-handed frame!)
    "yaw_sign": -1,        # screen LEFT/RIGHT polarity (applied AFTER AHRS)
    "pitch_axis": 1,       # sensor Y
    "pitch_sign": 1,
    "roll_axis": 0,        # sensor X
    "roll_sign": 1,
    "max_left_deg": 25.0,
    "max_right_deg": 25.0,
    "rec_px_per_deg": 27.3,
}


def _build_rotation_matrix(hm: dict) -> np.ndarray:
    """
    Build 3x3 sensor->hand matrix and verify proper rotation (det == +1).
    Prefers exact orthonormal Gram-Schmidt matrix hm['R'] when present.
    """
    if "R" in hm and isinstance(hm["R"], list) and len(hm["R"]) == 3:
        R = np.asarray(hm["R"], dtype=np.float64)
        if R.shape == (3, 3):
            det = float(np.linalg.det(R))
            err = float(np.linalg.norm(R @ R.T - np.eye(3)))
            if abs(det - 1.0) < 1e-3 and err < 1e-3:
                return R
    R = np.zeros((3, 3), dtype=np.float64)
    R[0, int(hm["roll_axis"])] = float(hm["roll_sign"])
    R[1, int(hm["pitch_axis"])] = float(hm["pitch_sign"])
    R[2, int(hm["yaw_axis"])] = float(hm.get("yaw_axis_sign", 1))
    det = float(np.linalg.det(R))
    if abs(det - 1.0) > 1e-6:
        return np.eye(3, dtype=np.float64)
    return R


def load_hand_map(path: str) -> dict:
    hm = dict(DEFAULT_HAND_MAP)
    sw, sh = detect_screen_size()
    hm["screen_w"], hm["screen_h"] = sw, sh
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for k in DEFAULT_HAND_MAP:
                if k in data:
                    hm[k] = data[k]
            if "R" in data:
                hm["R"] = data["R"]
            if "func_cal" in data:
                hm["func_cal"] = data["func_cal"]
            if "linear_decoder" in data:
                hm["linear_decoder"] = data["linear_decoder"]
            if "s3_sign_x" in data:
                hm["s3_sign_x"] = data["s3_sign_x"]
            if "s3_sign_y" in data:
                hm["s3_sign_y"] = data["s3_sign_y"]
            hm["screen_w"], hm["screen_h"] = sw, sh
        except Exception:
            pass
    # Validate proper rotation on load
    if abs(float(np.linalg.det(_build_rotation_matrix(hm))) - 1.0) > 1e-6:
        hm["roll_axis"], hm["roll_sign"] = 0, 1
        hm["pitch_axis"], hm["pitch_sign"] = 1, 1
        hm["yaw_axis"], hm["yaw_axis_sign"] = 2, 1
    return hm


def save_hand_map(path: str, hm: dict) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(hm, f, indent=2)


def _quat_mul(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    w1, x1, y1, z1 = a
    w2, x2, y2, z2 = b
    return np.array(
        [
            w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
            w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
            w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
            w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
        ],
        dtype=np.float64,
    )


class HandPoseTracker:
    """
    Wraps imufusion.Ahrs in a guaranteed right-handed (det = +1) NWU frame.
    Stores q_ref on rest/CENTER/RE-ZERO so default hand pose always outputs (0, 0, 0).
    """

    def __init__(self, hand_map: Optional[dict] = None, sample_rate: float = 33.0):
        self.hand_map = dict(DEFAULT_HAND_MAP)
        if hand_map:
            self.hand_map.update(hand_map)
        self.R = _build_rotation_matrix(self.hand_map)
        self.ahrs = imufusion.Ahrs()
        self.settings = imufusion.AhrsSettings()
        self.settings.convention = imufusion.CONVENTION_NWU
        self.settings.gain = 0.5
        self.settings.gyroscope_range = 500.0
        self.settings.acceleration_rejection = 10.0
        self.settings.rejection_timeout = 5.0
        self.settings.sample_rate = sample_rate
        self.ahrs.set_settings(self.settings)
        self.ahrs.skip_startup()
        self.q_ref: Optional[np.ndarray] = None
        self.euler_deg = [0.0, 0.0, 0.0]

    def set_hand_map(self, hand_map: dict) -> None:
        self.hand_map.update(hand_map)
        self.R = _build_rotation_matrix(self.hand_map)
        self.restart()

    def _to_hand_frame(self, vx: float, vy: float, vz: float) -> np.ndarray:
        return (self.R @ np.array([vx, vy, vz], dtype=np.float64)).astype(np.float32)

    def reset_heading(self) -> None:
        self.reset_pose()

    def reset_pose(self) -> None:
        """Capture current orientation as neutral (0, 0, 0) rest pose."""
        q = np.array(self.ahrs.get_quaternion(), dtype=np.float64)
        n = float(np.linalg.norm(q))
        self.q_ref = (q / n) if n > 1e-6 else None
        self.euler_deg = [0.0, 0.0, 0.0]

    def restart(self) -> None:
        self.ahrs.restart()
        self.ahrs.skip_startup()
        self.q_ref = None
        self.euler_deg = [0.0, 0.0, 0.0]

    def update(
        self,
        gx: float,
        gy: float,
        gz: float,
        ax: float,
        ay: float,
        az: float,
        dt: float,
        stationary: bool = False,
    ) -> dict:
        dt = max(0.002, min(0.08, float(dt)))
        # Clamp residual gyro noise to zero during confirmed ZUPT rest
        if stationary:
            gx, gy, gz = 0.0, 0.0, 0.0
        g_h = self._to_hand_frame(gx, gy, gz)
        a_h = self._to_hand_frame(ax, ay, az)
        self.ahrs.set_sample_period(dt)

        # On first sample after reset, snap quaternion straight to measured gravity
        # so the 3D hand never drifts while Fusion slowly pulls toward tilt.
        if self.q_ref is None:
            an = float(np.linalg.norm(a_h))
            if an > 0.5:
                au = a_h / an
                dot = float(au[2])
                if dot > -0.9999:
                    q0 = np.array([1.0 + dot, au[1], -au[0], 0.0], dtype=np.float64)
                    q0 /= float(np.linalg.norm(q0))
                else:
                    q0 = np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float64)
                self.ahrs.set_quaternion(q0.astype(np.float32))
                self.q_ref = q0.copy()
                self.euler_deg = [0.0, 0.0, 0.0]
                return {
                    "roll": 0.0,
                    "pitch": 0.0,
                    "yaw": 0.0,
                    "raw_yaw_deg": 0.0,
                    "raw_pitch_deg": 0.0,
                    "raw_roll_deg": 0.0,
                }

        self.ahrs.update_no_magnetometer(g_h, a_h)

        q_now = np.array(self.ahrs.get_quaternion(), dtype=np.float64)
        n = float(np.linalg.norm(q_now))
        if n > 1e-6:
            q_now = q_now / n
        q_ref_inv = np.array(
            [self.q_ref[0], -self.q_ref[1], -self.q_ref[2], -self.q_ref[3]],
            dtype=np.float64,
        )
        q_rel = _quat_mul(q_ref_inv, q_now).astype(np.float32)
        e = imufusion.quaternion_to_euler(q_rel)

        # Apply screen horizontal polarity ONLY to output yaw (never inside R!)
        yaw_out = float(e[2]) * float(self.hand_map.get("yaw_axis_sign", 1)) * float(
            self.hand_map.get("yaw_sign", -1)
        )
        self.euler_deg = [
            round(float(e[0]), 1),
            round(float(e[1]), 1),
            round(yaw_out, 1),
        ]
        return {
            "roll": self.euler_deg[0],
            "pitch": self.euler_deg[1],
            "yaw": self.euler_deg[2],
            "raw_yaw_deg": yaw_out,
            "raw_pitch_deg": float(e[1]),
            "raw_roll_deg": float(e[0]),
        }


class HandMapper:
    """
    Guided 3-motion mapper (runs while cursor is frozen):
      1. 'left'  (2.5s): turn wrist to comfortable max LEFT, hold briefly
      2. 'right' (2.5s): turn wrist back to comfortable max RIGHT
      3. 'up'    (2.5s): tilt fingers UP once
    Always produces a proper right-handed 3D rotation (det = +1) plus separate
    screen yaw polarity and recommended px_per_deg for screen_w.
    """

    PHASES = ("left", "right", "up")
    PROMPTS = {
        "left": "MAP 1/3: Turn wrist comfortable MAX LEFT and hold (2.5 s)",
        "right": "MAP 2/3: Turn wrist comfortable MAX RIGHT and hold (2.5 s)",
        "up": "MAP 3/3: Tilt fingers UP once (2.5 s)",
    }

    def __init__(self, screen_w: int = 1366, screen_h: int = 768, phase_s: float = 2.5):
        self.screen_w = screen_w
        self.screen_h = screen_h
        self.phase_s = phase_s
        self.active = False
        self.phase_idx = 0
        self.phase_started = 0.0
        self.data: dict[str, list] = {p: [] for p in self.PHASES}
        self.prompt = ""
        self.result: Optional[dict] = None
        self.progress = 0.0

    def start(self, now: float) -> None:
        self.active = True
        self.phase_idx = 0
        self.phase_started = now
        self.data = {p: [] for p in self.PHASES}
        self.result = None
        self.progress = 0.0
        self.prompt = self.PROMPTS["left"]

    def cancel(self) -> None:
        self.active = False
        self.prompt = ""
        self.progress = 0.0

    def push(
        self,
        now: float,
        dt: float,
        gx: float,
        gy: float,
        gz: float,
        ax: float,
        ay: float,
        az: float,
    ) -> Optional[dict]:
        if not self.active:
            return None

        phase = self.PHASES[self.phase_idx]
        self.data[phase].append((dt, gx, gy, gz, ax, ay, az))
        elapsed = now - self.phase_started
        self.progress = max(0.0, min(1.0, elapsed / self.phase_s))
        self.prompt = self.PROMPTS[phase]

        if elapsed < self.phase_s:
            return None

        if self.phase_idx < len(self.PHASES) - 1:
            self.phase_idx += 1
            self.phase_started = now
            self.progress = 0.0
            self.prompt = self.PROMPTS[self.PHASES[self.phase_idx]]
            return None

        self.active = False
        self.progress = 1.0
        self.result = self._solve()
        self.prompt = self.result["message"]
        return self.result

    def _solve(self) -> dict:
        left_s = self.data["left"]
        right_s = self.data["right"]
        up_s = self.data["up"]

        # 1. Dominant yaw axis from left + right motion energy
        lr_energy = [
            sum(abs(s[1 + a]) * s[0] for s in left_s) + sum(abs(s[1 + a]) * s[0] for s in right_s)
            for a in range(3)
        ]
        yaw_axis = max(range(3), key=lambda a: lr_energy[a])
        if lr_energy[yaw_axis] < 10.0:
            return {"ok": False, "message": "Too little LEFT/RIGHT turn. Try again."}

        # Align yaw_axis_sign with real UP gravity direction (so +Z always points UP!)
        all_lr = left_s + right_s
        mean_az = sum(s[4 + yaw_axis] for s in all_lr) / max(1, len(all_lr))
        yaw_axis_sign = 1 if mean_az >= 0 else -1

        # Screen polarity: LEFT turn must give negative cursor movement
        left_ang = sum(s[1 + yaw_axis] * s[0] for s in left_s)
        first_left = next((s[1 + yaw_axis] for s in left_s if abs(s[1 + yaw_axis]) > 15.0), left_ang)
        yaw_sign = -1 if first_left > 0 else 1

        def peak_abs_angle(samples, axis):
            ang = 0.0
            peak = 0.0
            for s in samples:
                ang += s[1 + axis] * s[0]
                if abs(ang) > peak:
                    peak = abs(ang)
            return peak

        max_left = max(10.0, min(75.0, peak_abs_angle(left_s, yaw_axis)))
        sweep_r = peak_abs_angle(right_s, yaw_axis)
        max_right = max(10.0, min(75.0, sweep_r - max_left if sweep_r > max_left * 1.2 else sweep_r))
        total_range = max(20.0, max_left + max_right)
        rec_px_per_deg = round(self.screen_w / total_range, 1)

        # 2. Pitch axis (fingers UP) among remaining two axes
        rem_axes = [a for a in range(3) if a != yaw_axis]
        up_energy = {a: sum(abs(s[1 + a]) * s[0] for s in up_s) for a in rem_axes}
        pitch_axis = max(rem_axes, key=lambda a: up_energy[a])
        first_up = next((s[1 + pitch_axis] for s in up_s if abs(s[1 + pitch_axis]) > 12.0), 0.0)
        pitch_sign = 1 if first_up >= 0 else -1

        # 3. Roll axis = remaining axis; enforce right-handed det(R) = +1
        roll_axis = [a for a in rem_axes if a != pitch_axis][0]

        def basis(axis, sign):
            v = [0, 0, 0]
            v[axis] = sign
            return v

        py = basis(pitch_axis, pitch_sign)
        pz = basis(yaw_axis, yaw_axis_sign)
        cx = py[1] * pz[2] - py[2] * pz[1]
        cy = py[2] * pz[0] - py[0] * pz[2]
        cz = py[0] * pz[1] - py[1] * pz[0]
        roll_sign = 1 if (cx, cy, cz)[roll_axis] >= 0 else -1

        axis_names = ("gx", "gy", "gz")
        hm = {
            "mapped": True,
            "screen_w": self.screen_w,
            "screen_h": self.screen_h,
            "yaw_axis": yaw_axis,
            "yaw_axis_sign": yaw_axis_sign,
            "yaw_sign": yaw_sign,
            "pitch_axis": pitch_axis,
            "pitch_sign": pitch_sign,
            "roll_axis": roll_axis,
            "roll_sign": roll_sign,
            "max_left_deg": round(max_left, 1),
            "max_right_deg": round(max_right, 1),
            "rec_px_per_deg": rec_px_per_deg,
        }
        return {
            "ok": True,
            "hand_map": hm,
            "message": (
                f"MAPPED! yaw={axis_names[yaw_axis]}(sign {yaw_sign:+d}) "
                f"pitch={axis_names[pitch_axis]} "
                f"range={max_left:.0f}L/{max_right:.0f}R deg -> {rec_px_per_deg} px/deg"
            ),
        }

    def state(self) -> dict:
        return {
            "active": self.active,
            "phase": self.PHASES[self.phase_idx] if self.active else None,
            "progress": round(self.progress, 2),
            "prompt": self.prompt,
            "result": self.result,
        }
