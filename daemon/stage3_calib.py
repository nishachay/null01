"""
Guided 3-step Stage 3 2D Calibrator (works at ANY pod mount angle or posture).

Steps:
  1/3 NEUTRAL (3 s) : Hold comfortable rest pose -> locks live g_rest (Earth UP).
  2/3 LEFT    (4 s) : Turn hand LEFT, then return -> locks true LEFT sign (sign_x).
  3/3 UP      (4 s) : Lift hand UP, then return   -> locks exact pitch axis (PCA + Gram-Schmidt),
                                                     true forward pointing axis p (R[0]),
                                                     and true UP sign (sign_y) under omega x p!

Guarantees:
  - Proper right-handed R (det(R) == +1, R @ R.T == I).
  - Exact verified (sign_x, sign_y) under brainrom/lg-magic omega x p projection.
  - Zero guessed axes, zero hardcoded mount angles, zero stale Stage 1/2 R drift.
"""
import math
from typing import Optional

import numpy as np

from .functional_calib import _unit, build_orthonormal_basis, principal_gyro_axis
from .stage3_controller import decompose_lg_magic_rates


class Stage3Calibrator:
    PHASES = ("neutral", "left", "up")
    DURATIONS = {"neutral": 6.0, "left": 6.0, "up": 6.0}
    PROMPTS = {
        "neutral": "1/3: Hold relaxed CENTER pose (6 s)",
        "left": "2/3: Turn hand gently LEFT, then back (6 s)",
        "up": "3/3: Lift hand gently UP, then back (6 s)",
    }

    def __init__(self, snap_cardinal: bool = False):
        self.snap_cardinal = bool(snap_cardinal)
        self.active = False
        self.phase_idx = 0
        self.phase_started = 0.0
        self.progress = 0.0
        self.prompt = ""
        self.result: Optional[dict] = None
        self.gyro_data: dict[str, list] = {"neutral": [], "left": [], "up": []}
        self.grav_data: dict[str, list] = {"neutral": [], "left": [], "up": []}

    def start(self, now: float) -> None:
        self.active = True
        self.phase_idx = 0
        self.phase_started = now
        self.progress = 0.0
        self.result = None
        self.gyro_data = {"neutral": [], "left": [], "up": []}
        self.grav_data = {"neutral": [], "left": [], "up": []}
        self.prompt = self.PROMPTS["neutral"]

    def cancel(self) -> None:
        self.active = False
        self.progress = 0.0
        self.prompt = ""

    def push(self, now: float, gyro_debiased, g_body) -> Optional[dict]:
        if not self.active:
            return None
        phase = self.PHASES[self.phase_idx]
        self.gyro_data[phase].append([float(gyro_debiased[0]), float(gyro_debiased[1]), float(gyro_debiased[2])])
        self.grav_data[phase].append([float(g_body[0]), float(g_body[1]), float(g_body[2])])

        dur = self.DURATIONS[phase]
        elapsed = now - self.phase_started
        self.progress = max(0.0, min(1.0, elapsed / dur))
        self.prompt = self.PROMPTS[phase]

        if elapsed < dur:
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

    @staticmethod
    def _peak_direction(samples: np.ndarray, axis_check_fn) -> float:
        """
        Return the signed response of the initial intentional movement stroke
        (the FIRST strong burst >= 15 deg/s or >= 50% of peak), ignoring the return stroke!
        """
        vals = np.array([axis_check_fn(s) for s in samples], dtype=np.float64)
        if len(vals) == 0:
            return 0.0
        peak = float(np.max(np.abs(vals)))
        if peak < 6.0:
            return 0.0
        thresh = max(8.0, 0.45 * peak)
        # First contiguous burst represents the intentional LEFT or UP stroke
        active_vals = []
        started = False
        for v in vals:
            if abs(v) >= thresh:
                started = True
                active_vals.append(v)
            elif started:
                break
        if not active_vals:
            return float(np.mean(vals[np.abs(vals) >= thresh]))
        return float(np.mean(active_vals))

    def _solve(self) -> dict:
        neut_g = np.asarray(self.grav_data["neutral"], dtype=np.float64)
        left_w = np.asarray(self.gyro_data["left"], dtype=np.float64)
        up_w = np.asarray(self.gyro_data["up"], dtype=np.float64)
        up_g = np.asarray(self.grav_data["up"], dtype=np.float64)

        if len(neut_g) < 4 or len(left_w) < 6 or len(up_w) < 6:
            return {"ok": False, "message": "Not enough samples. Press C and hold steady."}

        # 1. Exact resting gravity (Earth UP)
        g_rest = _unit(np.mean(neut_g[len(neut_g) // 3 :], axis=0))

        # 2. Dominant pitch hinge axis via PCA of UP/DOWN sweep
        w_pitch, explained = principal_gyro_axis(up_w, up_w)
        if explained < 0.55:
            return {
                "ok": False,
                "message": f"Unclear UP tilt (PCA {explained*100:.0f}%). Press C and lift cleanly straight UP.",
            }

        # 3. Validate UP motion amplitude
        up_peak = float(np.max(np.linalg.norm(up_w, axis=1)))
        if up_peak < 10.0:
            return {"ok": False, "message": "Too little UP motion. Press C and lift slightly more."}

        left_peak = float(np.max(np.linalg.norm(left_w, axis=1)))
        if left_peak < 10.0:
            return {"ok": False, "message": "Too little LEFT turn. Press C and turn slightly more."}

        # 4. Build guaranteed proper right-handed basis R (det == +1).
        #    When snap_cardinal=True (physical PCB shell mounted along wrist/hand),
        #    lock p (R[0]) to the nearest cardinal PCB axis (±X, ±Y, ±Z) so human
        #    wobble during calibration never bakes a 45° diagonal into straight moves.
        R_raw = build_orthonormal_basis(g_rest, w_pitch)
        if self.snap_cardinal:
            k_max = int(np.argmax(np.abs(R_raw[0])))
            p_card = np.zeros(3, dtype=np.float64)
            p_card[k_max] = 1.0 if R_raw[0, k_max] >= 0 else -1.0
            u_z_raw = g_rest - float(np.dot(g_rest, p_card)) * p_card
            if float(np.linalg.norm(u_z_raw)) < 1e-4:
                R = R_raw
            else:
                u_z = _unit(u_z_raw)
                u_y = _unit(np.cross(u_z, p_card))
                R = np.vstack([p_card, u_y, u_z])
                if float(np.linalg.det(R)) < 0:
                    R[1] = -R[1]
        else:
            R = R_raw
        R_list = [[round(float(x), 6) for x in row] for row in R]

        # 5. Measure exact signs directly under lg-magic omega x p!
        #    Step 2/3 was LEFT -> must produce NEGATIVE screen_right_dps (moves X left).
        #    Step 3/3 was UP   -> must produce NEGATIVE screen_down_dps  (moves Y up).
        mean_left_rx = self._peak_direction(
            left_w, lambda w: decompose_lg_magic_rates(w, g_rest, R_list)[0]
        )
        mean_up_ry = self._peak_direction(
            up_w, lambda w: decompose_lg_magic_rates(w, g_rest, R_list)[1]
        )
        if abs(mean_left_rx) < 3.0:
            return {"ok": False, "message": "LEFT turn too weak on screen X. Press C again."}
        if abs(mean_up_ry) < 3.0:
            return {"ok": False, "message": "UP lift too weak on screen Y. Press C again."}

        # Desired: LEFT stroke -> negative rate_x; UP stroke -> negative rate_y
        sign_x = 1 if mean_left_rx < 0 else -1
        sign_y = 1 if mean_up_ry < 0 else -1

        # If sign_y flipped, p (R[0]) was pointing backward toward the elbow!
        # Flip BOTH R[0] and R[1] together to preserve det(R) == +1 so p points toward fingers!
        if sign_y < 0:
            R[0] = -R[0]
            R[1] = -R[1]
            R_list = [[round(float(x), 6) for x in row] for row in R]
            # Re-evaluate signs cleanly after orienting p forward
            mean_left_rx = self._peak_direction(
                left_w, lambda w: decompose_lg_magic_rates(w, g_rest, R_list)[0]
            )
            mean_up_ry = self._peak_direction(
                up_w, lambda w: decompose_lg_magic_rates(w, g_rest, R_list)[1]
            )
            sign_x = 1 if mean_left_rx < 0 else -1
            sign_y = 1 if mean_up_ry < 0 else -1

        # Verify pure UP gravity tilt consistency if available
        if len(up_g) >= 4:
            # Informational only: log range in degrees
            dots = [max(-1.0, min(1.0, float(np.dot(_unit(g), g_rest)))) for g in up_g]
            max_lift_deg = round(max(math.degrees(math.acos(d)) for d in dots), 1)
        else:
            max_lift_deg = 0.0

        return {
            "ok": True,
            "R": R_list,
            "det": round(float(np.linalg.det(R)), 6),
            "pca_explained": round(explained, 3),
            "sign_x": int(sign_x),
            "sign_y": int(sign_y),
            "max_lift_deg": max_lift_deg,
            "message": (
                f"2D LOCKED! Lift {max_lift_deg:.1f}° (PCA {explained*100:.0f}%) "
                f"| signs ({sign_x:+d}, {sign_y:+d})"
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
