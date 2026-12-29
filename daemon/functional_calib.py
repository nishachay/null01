"""
Textbook Sensor-to-Body Functional Calibration (Gram-Schmidt + Gyro PCA).

References:
  - OpenIMUs / OpenSim OpenSense functional calibration (MDPI Sensors)
  - Auto-Calibrating Flexion-Extension Axis Estimator using PCA (IMU gyro)
  - VectorNav / xioTechnologies/Fusion proper right-handed rotation (det(R) == +1)

Pipeline (3 short effortless steps, works at ANY wrist/hand mount angle):
  1. Static rest (1.2 s) -> u_z = unit(mean_accel) (true Earth-UP in sensor frame)
  2. Gentle UP nod (2.0 s) + DOWN nod (2.0 s):
       - Dominant rotation axis w_pitch = principal eigenvector of gyro covariance
       - Sign of w_pitch aligned with UP phase mean angular rate
       - Gram-Schmidt: u_y = unit(w_pitch - (w_pitch . u_z) * u_z)
       - Cross product: u_x = cross(u_y, u_z)
       - R = rows([u_x, u_y, u_z]) -> guaranteed R @ R.T == I and det(R) == +1!
  3. Mid-centered gravity range for effortless UP/DOWN (never both negative!).
"""
import math
from typing import Optional

import numpy as np


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    if n < 1e-8:
        return np.array([0.0, 0.0, 1.0], dtype=np.float64)
    return v / n


def build_orthonormal_basis(
    g_rest: np.ndarray,
    w_up_axis: np.ndarray,
) -> np.ndarray:
    """
    Construct guaranteed right-handed orthonormal 3x3 sensor->hand matrix R:
      Row 0 (u_x): Forward (toward fingers / roll axis)
      Row 1 (u_y): Left    (pitch hinge axis, positive = fingers tilt UP)
      Row 2 (u_z): Up      (gravity opposite / yaw axis)
    Invariant: R @ R.T == I and det(R) == +1.
    """
    u_z = _unit(np.asarray(g_rest, dtype=np.float64))
    w = np.asarray(w_up_axis, dtype=np.float64)
    # Remove gravity-parallel component (Gram-Schmidt)
    y_raw = w - float(np.dot(w, u_z)) * u_z
    if float(np.linalg.norm(y_raw)) < 1e-4:
        # Degenerate fallback: pick world-orthogonal axis
        ref = np.array([1.0, 0.0, 0.0]) if abs(u_z[0]) < 0.8 else np.array([0.0, 1.0, 0.0])
        y_raw = ref - float(np.dot(ref, u_z)) * u_z
    u_y = _unit(y_raw)
    u_x = _unit(np.cross(u_y, u_z))
    R = np.vstack([u_x, u_y, u_z])
    # Guarantee det == +1 (numerical safeguard)
    if float(np.linalg.det(R)) < 0:
        R[0] = -R[0]
    return R


def principal_gyro_axis(gyro_samples: np.ndarray, up_gyro_samples: np.ndarray) -> tuple[np.ndarray, float]:
    """
    Compute dominant rotation axis via PCA (top eigenvector of G^T @ G).
    Sign is resolved so UP-phase angular rate has NEGATIVE dot product with u_y
    in NWU frame (+Y left -> right-hand thumb left -> fingers curl DOWN for +rate,
    so fingers tilting UP is negative rotation around +Y_left!).
    Returns (axis_unit, explained_ratio).
    """
    G = np.asarray(gyro_samples, dtype=np.float64)
    if len(G) < 6:
        return np.array([0.0, 1.0, 0.0], dtype=np.float64), 0.0
    # Use uncentered second-moment matrix so pure back-and-forth axis dominates cleanly
    cov = G.T @ G
    eigvals, eigvecs = np.linalg.eigh(cov)
    idx = int(np.argmax(eigvals))
    axis = _unit(eigvecs[:, idx])
    total = float(np.sum(eigvals))
    explained = float(eigvals[idx]) / total if total > 1e-8 else 0.0

    # Resolve sign from UP phase mean gyro:
    # In NWU (X=forward, Y=left, Z=up):
    #   tilting fingers UP rotates X -> +Z, which is NEGATIVE rotation around +Y_left.
    #   So we orient axis = u_y such that dot(mean_up_gyro, u_y) < 0.
    up_G = np.asarray(up_gyro_samples, dtype=np.float64)
    if len(up_G) > 0:
        # Take the strongest active half of UP movement (ignore hold tail at ~0 deg/s)
        mags = np.linalg.norm(up_G, axis=1)
        thresh = max(8.0, float(np.percentile(mags, 60)))
        active = up_G[mags >= thresh]
        ref = np.mean(active, axis=0) if len(active) > 0 else np.mean(up_G, axis=0)
        if float(np.dot(ref, axis)) > 0:
            axis = -axis
    return axis, explained


class FunctionalCalibrator:
    """
    2-phase effortless functional calibrator for ANY wrist/hand mount angle:
      Phase 'up'   (2.0 s): gently tilt hand UP and hold
      Phase 'down' (2.0 s): gently tilt hand DOWN and hold
    Uses static rest gravity (g_rest) + gyro PCA + Gram-Schmidt to produce:
      - Exact proper right-handed 3x3 rotation matrix R (det = +1)
      - Exact mid-centered gravity range (half_sin) for zero-strain UP/DOWN
    """

    PHASES = ("bottom", "up", "down")
    PROMPTS = {
        "bottom": "U/D 1/3: Relax hand at BOTTOM on desk (6 s)",
        "up": "U/D 2/3: Lift hand gently to comfortable TOP (6 s)",
        "down": "U/D 3/3: Relax hand back to BOTTOM on desk (6 s)",
    }

    def __init__(self, phase_s: float = 6.0):
        self.phase_s = phase_s
        self.active = False
        self.phase_idx = 0
        self.phase_started = 0.0
        self.progress = 0.0
        self.prompt = ""
        self.result: Optional[dict] = None
        self.g_rest = np.array([0.0, 0.0, 1.0], dtype=np.float64)
        self.gyro_data: dict[str, list] = {"bottom": [], "up": [], "down": []}
        self.grav_data: dict[str, list] = {"bottom": [], "up": [], "down": []}

    def start(self, now: float, g_rest) -> None:
        self.active = True
        self.phase_idx = 0
        self.phase_started = now
        self.progress = 0.0
        self.result = None
        self.g_rest = _unit(np.asarray(g_rest, dtype=np.float64))
        self.gyro_data = {"bottom": [], "up": [], "down": []}
        self.grav_data = {"bottom": [], "up": [], "down": []}
        self.prompt = self.PROMPTS["bottom"]

    def cancel(self) -> None:
        self.active = False
        self.progress = 0.0
        self.prompt = ""

    def push(self, now: float, gyro_debiased, g_body) -> Optional[dict]:
        if not self.active:
            return None
        phase = self.PHASES[self.phase_idx]
        self.gyro_data[phase].append(list(gyro_debiased))
        self.grav_data[phase].append(list(g_body))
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
        btm_a = np.asarray(self.grav_data.get("bottom", []), dtype=np.float64)
        up_g = np.asarray(self.gyro_data["up"], dtype=np.float64)
        dn_g = np.asarray(self.gyro_data["down"], dtype=np.float64)
        all_g = np.vstack([up_g, dn_g]) if len(up_g) and len(dn_g) else up_g

        # Use real settled BOTTOM gravity as g_rest (works in ANY posture!)
        if len(btm_a) >= 4:
            self.g_rest = _unit(np.mean(btm_a[len(btm_a) // 3 :], axis=0))

        # 1. Dominant anatomical flexion-extension axis via gyro PCA
        w_pitch, explained = principal_gyro_axis(all_g, up_g)

        # 2. Validate hold gravity separation (last 55% of each hold = settled pose)
        up_a = np.asarray(self.grav_data["up"], dtype=np.float64)
        dn_a = np.asarray(self.grav_data["down"], dtype=np.float64)
        g_up = _unit(np.mean(up_a[len(up_a) // 2 :], axis=0))
        g_dn = _unit(np.mean(dn_a[len(dn_a) // 2 :], axis=0))
        # Use whichever of BOTTOM or DOWN is lowest reference
        ref_dn = self.g_rest if len(btm_a) >= 4 else g_dn
        total_deg = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(g_up, ref_dn))))))

        if total_deg < 4.5:
            return {
                "ok": False,
                "message": f"Only {total_deg:.1f}° lift detected (need >= 4.5°). Lift slightly higher during step 2.",
            }

        # Cross-check sign using static gravity tilt (guarantees UP maps to +pitch/TOP!)
        R = build_orthonormal_basis(ref_dn, w_pitch)
        up_in_hand = R @ g_up
        dn_in_hand = R @ ref_dn
        if float(up_in_hand[0] - dn_in_hand[0]) > 0:
            # Flip X and Y together to keep det(R) == +1!
            R[0] = -R[0]
            R[1] = -R[1]
            up_in_hand = R @ g_up
            dn_in_hand = R @ ref_dn

        def hand_pitch_deg(gh):
            return math.degrees(math.atan2(-float(gh[0]), math.hypot(float(gh[1]), float(gh[2]))))

        p_up = hand_pitch_deg(up_in_hand)
        p_dn = hand_pitch_deg(dn_in_hand)
        # In BOTTOM-first mode, anchor p_mid_deg directly at BOTTOM floor!
        p_floor = min(p_dn, p_up) if p_dn <= p_up else p_dn
        half_deg = max(2.5, 0.5 * abs(p_up - p_dn))

        return {
            "ok": True,
            "R": [[round(float(x), 6) for x in row] for row in R],
            "det": round(float(np.linalg.det(R)), 6),
            "pca_explained": round(explained, 3),
            "p_mid_deg": round(p_floor, 2),
            "half_deg": round(half_deg, 2),
            "range_deg": round(abs(p_up - p_dn), 1),
            "message": (
                f"READY (BOTTOM=0°)! Lift range = {abs(p_up - p_dn):.1f}° "
                f"(PCA {explained*100:.0f}%)"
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
