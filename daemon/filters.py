"""Signal filters and 6-DoF gravity orientation tracker."""
import math


class OneEuroFilter:
    """Adaptive low-pass filter: heavy smoothing when slow, minimal lag when fast."""

    def __init__(self, fcmin: float = 1.8, beta: float = 0.025, dcutoff: float = 1.0):
        self.fcmin = fcmin
        self.beta = beta
        self.dcutoff = dcutoff
        self.x_prev = None
        self.dx_prev = 0.0

    @staticmethod
    def _alpha(cutoff: float, dt: float) -> float:
        tau = 1.0 / (2.0 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / max(dt, 1e-4))

    def filter(self, x: float, dt: float = 0.032) -> float:
        dt = max(0.002, min(0.08, dt))
        if self.x_prev is None:
            self.x_prev = x
            return x
        dx = (x - self.x_prev) / dt
        a_d = self._alpha(self.dcutoff, dt)
        dx_hat = a_d * dx + (1.0 - a_d) * self.dx_prev
        cutoff = self.fcmin + self.beta * abs(dx_hat)
        a = self._alpha(cutoff, dt)
        x_hat = a * x + (1.0 - a) * self.x_prev
        self.x_prev = x_hat
        self.dx_prev = dx_hat
        return x_hat

    def reset(self) -> None:
        self.x_prev = None
        self.dx_prev = 0.0


class GravityTracker:
    """
    Lightweight 6-DoF Madgwick quaternion tracker.
    Tracks Earth-vertical gravity vector in the sensor frame so horizontal
    yaw_dps = dot(gyro_debiased, gravity_unit) remains aligned with Left/Right
    even when the hand is rolled or pitched.
    """

    def __init__(self, beta: float = 0.08):
        self.q = [1.0, 0.0, 0.0, 0.0]
        self.beta = beta

    def init_from_accel(self, ax: float, ay: float, az: float) -> None:
        norm = math.sqrt(ax * ax + ay * ay + az * az)
        if norm < 1e-6:
            return
        ax, ay, az = ax / norm, ay / norm, az / norm
        dot = az
        if dot < -0.9999:
            self.q = [0.0, 1.0, 0.0, 0.0]
            return
        qw, qx, qy, qz = 1.0 + dot, ay, -ax, 0.0
        n = math.sqrt(qw * qw + qx * qx + qy * qy + qz * qz)
        self.q = [qw / n, qx / n, qy / n, qz / n]

    def update(
        self,
        gx_dps: float,
        gy_dps: float,
        gz_dps: float,
        ax: float,
        ay: float,
        az: float,
        dt: float,
        still: bool = False,
    ) -> None:
        dt = max(0.002, min(0.08, dt))
        anorm = math.sqrt(ax * ax + ay * ay + az * az)
        # brainrom/lg-magic exact gravity magnitude gate: reject |mag - 1 g| > 0.15 g
        accel_valid = 0.85 <= anorm <= 1.15
        if still and accel_valid:
            # lg-magic rule: while still, replace gravity estimate directly with accel
            # so any bad startup sample or fast-motion lag repairs immediately.
            self.init_from_accel(ax, ay, az)
            return

        gx = math.radians(gx_dps)
        gy = math.radians(gy_dps)
        gz = math.radians(gz_dps)
        q0, q1, q2, q3 = self.q

        qDot1 = 0.5 * (-q1 * gx - q2 * gy - q3 * gz)
        qDot2 = 0.5 * (q0 * gx + q2 * gz - q3 * gy)
        qDot3 = 0.5 * (q0 * gy - q1 * gz + q3 * gx)
        qDot4 = 0.5 * (q0 * gz + q1 * gy - q2 * gx)

        if accel_valid:
            ax, ay, az = ax / anorm, ay / anorm, az / anorm
            _2q0, _2q1, _2q2, _2q3 = 2.0 * q0, 2.0 * q1, 2.0 * q2, 2.0 * q3
            _4q0, _4q1, _4q2 = 4.0 * q0, 4.0 * q1, 4.0 * q2
            _8q1, _8q2 = 8.0 * q1, 8.0 * q2
            q0q0, q1q1, q2q2, q3q3 = q0 * q0, q1 * q1, q2 * q2, q3 * q3

            s0 = _4q0 * q2q2 + _2q2 * ax + _4q0 * q1q1 - _2q1 * ay
            s1 = (
                _4q1 * q3q3
                - _2q3 * ax
                + 4.0 * q0q0 * q1
                - _2q0 * ay
                - _4q1
                + _8q1 * q1q1
                + _8q1 * q2q2
                + _4q1 * az
            )
            s2 = (
                4.0 * q0q0 * q2
                + _2q0 * ax
                + _4q2 * q3q3
                - _2q3 * ay
                - _4q2
                + _8q2 * q1q1
                + _8q2 * q2q2
                + _4q2 * az
            )
            s3 = 4.0 * q1q1 * q3 - _2q1 * ax + 4.0 * q2q2 * q3 - _2q2 * ay
            sn = math.sqrt(s0 * s0 + s1 * s1 + s2 * s2 + s3 * s3)
            if sn > 1e-9:
                qDot1 -= self.beta * (s0 / sn)
                qDot2 -= self.beta * (s1 / sn)
                qDot3 -= self.beta * (s2 / sn)
                qDot4 -= self.beta * (s3 / sn)

        q0 += qDot1 * dt
        q1 += qDot2 * dt
        q2 += qDot3 * dt
        q3 += qDot4 * dt
        qn = math.sqrt(q0 * q0 + q1 * q1 + q2 * q2 + q3 * q3)
        self.q = [q0 / qn, q1 / qn, q2 / qn, q3 / qn]

    def gravity_body(self) -> tuple[float, float, float]:
        q0, q1, q2, q3 = self.q
        ux = 2.0 * (q1 * q3 - q0 * q2)
        uy = 2.0 * (q0 * q1 + q2 * q3)
        uz = q0 * q0 - q1 * q1 - q2 * q2 + q3 * q3
        return ux, uy, uz

    def yaw_dps(self, gx_dps: float, gy_dps: float, gz_dps: float) -> float:
        ux, uy, uz = self.gravity_body()
        return gx_dps * ux + gy_dps * uy + gz_dps * uz


def vqf_available() -> bool:
    try:
        import vqf  # noqa: F401
        return True
    except Exception:
        return False


class VQFTracker:
    """
    6-DoF VQF (Versatile Quaternion-based Filter) gravity orientation tracker.
    Drop-in alternative to GravityTracker for live A/B comparison.
    """

    def __init__(self, dt_init: float = 0.015):
        import numpy as np
        from vqf import VQF

        self._np = np
        self._vqf_cls = VQF
        self._ts = max(0.005, min(0.05, float(dt_init)))
        self._dt_ema = self._ts
        self._dt_mismatch = 0
        self._vqf = VQF(gyrTs=self._ts)
        self._q_cache = [1.0, 0.0, 0.0, 0.0]

    @property
    def q(self) -> list[float]:
        return list(self._q_cache)

    @q.setter
    def q(self, val) -> None:
        # VQF maintains its own quaternion filter state; cache only for compatibility.
        if val is not None and len(val) == 4:
            self._q_cache = [float(v) for v in val]

    def init_from_accel(self, ax: float, ay: float, az: float) -> None:
        norm = math.sqrt(ax * ax + ay * ay + az * az)
        if norm < 1e-6:
            return
        self._vqf.resetState()
        # Prime static gravity alignment quickly without snapping later during motion
        acc_ms2 = self._np.array([ax / norm * 9.80665, ay / norm * 9.80665, az / norm * 9.80665], dtype=self._np.float64)
        gyr0 = self._np.zeros(3, dtype=self._np.float64)
        for _ in range(15):
            self._vqf.update(gyr0, acc_ms2)
        w, x, y, z = self._vqf.getQuat6D()
        self._q_cache = [float(w), float(x), float(y), float(z)]

    def update(
        self,
        gx_dps: float,
        gy_dps: float,
        gz_dps: float,
        ax: float,
        ay: float,
        az: float,
        dt: float,
        still: bool = False,
    ) -> None:
        del still  # VQF handles rest detection internally with smooth filtering
        if not all(math.isfinite(v) for v in (gx_dps, gy_dps, gz_dps, ax, ay, az, dt)):
            return
        dt = max(0.002, min(0.08, float(dt)))
        self._dt_ema = 0.90 * self._dt_ema + 0.10 * dt
        # Adapt sample period smoothly if BLE negotiates 33 Hz (earbuds) vs 67 Hz (standalone),
        # preserving BOTH the current gravity tilt and gyro bias estimate (zero jump!).
        if abs(self._dt_ema - self._ts) / max(self._ts, 1e-4) > 0.25:
            self._dt_mismatch += 1
            if self._dt_mismatch >= 12:
                ux, uy, uz = self.gravity_body()
                bias_est, _ = self._vqf.getBiasEstimate()
                self._ts = max(0.005, min(0.05, self._dt_ema))
                new_vqf = self._vqf_cls(gyrTs=self._ts)
                # Prime tilt to exact previous gravity vector so orientation never snaps to flat!
                g_ms2 = self._np.array([ux * 9.80665, uy * 9.80665, uz * 9.80665], dtype=self._np.float64)
                gyr0 = self._np.zeros(3, dtype=self._np.float64)
                for _ in range(15):
                    new_vqf.update(gyr0, g_ms2)
                new_vqf.setBiasEstimate(bias_est, 0.5)
                self._vqf = new_vqf
                self._dt_mismatch = 0
        else:
            self._dt_mismatch = 0

        gyr_rad = self._np.array(
            [math.radians(gx_dps), math.radians(gy_dps), math.radians(gz_dps)],
            dtype=self._np.float64,
        )
        acc_ms2 = self._np.array([ax * 9.80665, ay * 9.80665, az * 9.80665], dtype=self._np.float64)
        self._vqf.update(gyr_rad, acc_ms2)
        w, x, y, z = self._vqf.getQuat6D()
        self._q_cache = [float(w), float(x), float(y), float(z)]

    def gravity_body(self) -> tuple[float, float, float]:
        q0, q1, q2, q3 = self._q_cache
        ux = 2.0 * (q1 * q3 - q0 * q2)
        uy = 2.0 * (q0 * q1 + q2 * q3)
        uz = q0 * q0 - q1 * q1 - q2 * q2 + q3 * q3
        return ux, uy, uz

    def yaw_dps(self, gx_dps: float, gy_dps: float, gz_dps: float) -> float:
        ux, uy, uz = self.gravity_body()
        return gx_dps * ux + gy_dps * uy + gz_dps * uz


def create_gravity_tracker(kind: str = "madgwick", beta: float = 0.08):
    if str(kind or "madgwick").strip().lower() == "vqf" and vqf_available():
        return VQFTracker()
    return GravityTracker(beta=beta)
