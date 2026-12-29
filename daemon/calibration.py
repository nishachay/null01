"""
Variance-gated startup gyro calibration, continuous runtime ZUPT bias tracking,
and guided horizontal axis verification.
"""
from collections import deque
import math
from typing import Optional


def _mean_std_ptp(values) -> tuple[float, float, float]:
    n = len(values)
    if n == 0:
        return 0.0, 0.0, 0.0
    m = sum(values) / n
    var = sum((v - m) * (v - m) for v in values) / n
    return m, math.sqrt(var), max(values) - min(values)


class VarianceGatedCalibrator:
    """
    Waits until the user's hand is genuinely still over a rolling window
    (default 1.0 s) before locking the initial gyro bias and gravity vector.
    Prevents baking movement into bias (the -30.5 deg/s startup drift bug).
    """

    def __init__(
        self,
        window_s: float = 1.0,
        min_span_s: float = 0.85,
        min_samples: int = 18,
        max_gyro_std_dps: float = 1.5,
        max_gyro_ptp_dps: float = 4.5,
        max_gyro_abs_dps: float = 40.0,
        max_accel_std_g: float = 0.08,
    ):
        self.window_s = window_s
        self.min_span_s = min_span_s
        self.min_samples = min_samples
        self.max_gyro_std_dps = max_gyro_std_dps
        self.max_gyro_ptp_dps = max_gyro_ptp_dps
        self.max_gyro_abs_dps = max_gyro_abs_dps
        self.max_accel_std_g = max_accel_std_g
        self.samples: deque = deque()
        self.spread_dps: float = 0.0
        self.progress: float = 0.0
        self.reason: str = "Hold hand still for 1.0s..."
        self.still_since: Optional[float] = None

    def reset(self) -> None:
        self.samples.clear()
        self.spread_dps = 0.0
        self.progress = 0.0
        self.reason = "Hold hand still for 1.0s..."
        self.still_since = None

    def push(
        self,
        t: float,
        ax: float,
        ay: float,
        az: float,
        gx: float,
        gy: float,
        gz: float,
    ) -> Optional[tuple[list[float], tuple[float, float, float]]]:
        """
        Add a raw IMU sample. Returns (gyro_bias[3], accel_mean[3]) once a
        verified still window is captured, otherwise None.
        """
        self.samples.append((t, ax, ay, az, gx, gy, gz))
        cutoff = t - self.window_s
        while self.samples and self.samples[0][0] < cutoff:
            self.samples.popleft()

        if len(self.samples) < self.min_samples:
            span = (self.samples[-1][0] - self.samples[0][0]) if len(self.samples) > 1 else 0.0
            self.progress = max(0.0, min(0.95, span / self.min_span_s))
            self.reason = f"Gathering samples... ({len(self.samples)}/{self.min_samples})"
            return None

        span = self.samples[-1][0] - self.samples[0][0]
        gxs = [s[4] for s in self.samples]
        gys = [s[5] for s in self.samples]
        gzs = [s[6] for s in self.samples]
        axs = [s[1] for s in self.samples]
        ays = [s[2] for s in self.samples]
        azs = [s[3] for s in self.samples]

        mgx, sgx, pgx = _mean_std_ptp(gxs)
        mgy, sgy, pgy = _mean_std_ptp(gys)
        mgz, sgz, pgz = _mean_std_ptp(gzs)
        max_std = max(sgx, sgy, sgz)
        max_ptp = max(pgx, pgy, pgz)
        max_abs = max(abs(mgx), abs(mgy), abs(mgz))

        max_a, sax, _ = _mean_std_ptp(axs)
        may, say, _ = _mean_std_ptp(ays)
        maz, saz, _ = _mean_std_ptp(azs)
        max_a_std = max(sax, say, saz)
        a_norm = math.sqrt(max_a * max_a + may * may + maz * maz)

        self.spread_dps = max_std

        if max_std >= self.max_gyro_std_dps or max_ptp >= self.max_gyro_ptp_dps:
            self.still_since = None
            self.progress = 0.0
            self.reason = f"Waiting for still hand (jitter {max_std:.1f} deg/s, need < {self.max_gyro_std_dps:.1f})"
            return None

        if max_abs >= self.max_gyro_abs_dps:
            self.still_since = None
            self.progress = 0.0
            self.reason = f"Hand rotating steadily ({max_abs:.1f} deg/s) — pause still"
            return None

        if not (0.75 <= a_norm <= 1.25) or max_a_std >= self.max_accel_std_g:
            self.still_since = None
            self.progress = 0.0
            self.reason = "Waiting for steady gravity reading..."
            return None

        if self.still_since is None:
            self.still_since = self.samples[0][0]

        self.progress = max(0.0, min(1.0, span / self.min_span_s))
        if span < self.min_span_s:
            self.reason = f"Hold still... {span:.1f}/{self.min_span_s:.1f}s"
            return None

        self.progress = 1.0
        self.reason = "Resting Bias Locked"
        return [mgx, mgy, mgz], (max_a, may, maz)


class ZUPTBiasTracker:
    """
    Continuous runtime Zero-Velocity Update (ZUPT) gyro bias tracker.
    Whenever raw (gx, gy, gz) stay within < mean_dev_dps of their rolling 0.5s
    mean for >= hold_s (0.4s), smoothly tracks gyro bias with:
        bias = (1 - alpha) * bias + alpha * raw
    Also includes a dead-still self-healing guard: if the hand is rock-still
    for >= recovery_hold_s (0.8s) with a large residual bias (> 2.5 deg/s),
    bias converges rapidly so a bad offset can never pin the cursor.
    """

    def __init__(
        self,
        window_s: float = 0.5,
        mean_dev_dps: float = 2.0,
        max_ptp_dps: float = 3.5,
        hold_s: float = 0.4,
        alpha: float = 0.02,
        normal_band_dps: float = 6.0,
        recovery_hold_s: float = 0.8,
        recovery_dev_dps: float = 1.2,
        recovery_accel_std_g: float = 0.035,
        recovery_alpha: float = 0.18,
    ):
        self.window_s = window_s
        self.mean_dev_dps = mean_dev_dps
        self.max_ptp_dps = max_ptp_dps
        self.hold_s = hold_s
        self.alpha = alpha
        self.normal_band_dps = normal_band_dps
        self.recovery_hold_s = recovery_hold_s
        self.recovery_dev_dps = recovery_dev_dps
        self.recovery_accel_std_g = recovery_accel_std_g
        self.recovery_alpha = recovery_alpha
        self.samples: deque = deque()
        self.stationary_since: Optional[float] = None
        self.is_stationary: bool = False
        self.still_duration_s: float = 0.0

    def reset(self) -> None:
        self.samples.clear()
        self.stationary_since = None
        self.is_stationary = False
        self.still_duration_s = 0.0

    def update(
        self,
        t: float,
        bias: list[float],
        gx: float,
        gy: float,
        gz: float,
        ax: float,
        ay: float,
        az: float,
    ) -> bool:
        """
        Update bias in-place if the sensor is stationary.
        Returns True when ZUPT is actively locking/updating resting bias.
        """
        self.samples.append((t, gx, gy, gz, ax, ay, az))
        cutoff = t - self.window_s
        while self.samples and self.samples[0][0] < cutoff:
            self.samples.popleft()

        if len(self.samples) < 8:
            self.stationary_since = None
            self.is_stationary = False
            self.still_duration_s = 0.0
            return False

        gxs = [s[1] for s in self.samples]
        gys = [s[2] for s in self.samples]
        gzs = [s[3] for s in self.samples]
        mgx, _, pgx = _mean_std_ptp(gxs)
        mgy, _, pgy = _mean_std_ptp(gys)
        mgz, _, pgz = _mean_std_ptp(gzs)

        dev_from_mean = max(abs(gx - mgx), abs(gy - mgy), abs(gz - mgz))
        max_ptp = max(pgx, pgy, pgz)

        if dev_from_mean >= self.mean_dev_dps or max_ptp >= self.max_ptp_dps:
            self.stationary_since = None
            self.is_stationary = False
            self.still_duration_s = 0.0
            return False

        if self.stationary_since is None:
            self.stationary_since = t
        self.still_duration_s = t - self.stationary_since

        # Residual relative to current bias estimate
        max_residual = max(abs(mgx - bias[0]), abs(mgy - bias[1]), abs(mgz - bias[2]))

        # Self-healing recovery when truly dead-still (also finishes cleanly past 6 deg/s)
        if (
            self.still_duration_s >= self.recovery_hold_s
            and max_residual > 0.5
            and dev_from_mean < self.recovery_dev_dps
        ):
            axs = [s[4] for s in self.samples]
            ays = [s[5] for s in self.samples]
            azs = [s[6] for s in self.samples]
            _, sax, _ = _mean_std_ptp(axs)
            _, say, _ = _mean_std_ptp(ays)
            _, saz, _ = _mean_std_ptp(azs)
            if max(sax, say, saz) < self.recovery_accel_std_g:
                a = self.recovery_alpha
                bias[0] = (1.0 - a) * bias[0] + a * gx
                bias[1] = (1.0 - a) * bias[1] + a * gy
                bias[2] = (1.0 - a) * bias[2] + a * gz
                self.is_stationary = True
                return True

        # Standard smooth tracking when near current bias
        if self.still_duration_s >= self.hold_s and max_residual <= self.normal_band_dps:
            a = self.alpha
            bias[0] = (1.0 - a) * bias[0] + a * gx
            bias[1] = (1.0 - a) * bias[1] + a * gy
            bias[2] = (1.0 - a) * bias[2] + a * gz
            self.is_stationary = True
            return True

        self.is_stationary = False
        return False


class AxisVerifier:
    """
    Guided 1-step Stage 1 axis verifier:
    User pivots wrist LEFT once; measures dominant gyro axis and recommends
    horizontal sign so pivoting LEFT produces negative REL_X.
    """

    def __init__(self, timeout_s: float = 4.5, peak_thresh_dps: float = 20.0):
        self.timeout_s = timeout_s
        self.peak_thresh_dps = peak_thresh_dps
        self.active = False
        self.started_at = 0.0
        self.samples: list[tuple[float, float, float, float, float]] = []
        self.result: Optional[dict] = None
        self.prompt = ""

    def start(self, now: float) -> None:
        self.active = True
        self.started_at = now
        self.samples.clear()
        self.result = None
        self.prompt = "Pivot your wrist smoothly LEFT once (keep forearm rested)..."

    def cancel(self) -> None:
        self.active = False
        self.prompt = ""

    def push(
        self,
        now: float,
        dt: float,
        gx: float,
        gy: float,
        gz: float,
        yaw: float,
    ) -> Optional[dict]:
        if not self.active:
            return None

        self.samples.append((dt, gx, gy, gz, yaw))
        elapsed = now - self.started_at

        # Check for completed LEFT pivot (saw peak > threshold, then dropped back < 10)
        yaw_peaks = [s[4] for s in self.samples if abs(s[4]) >= self.peak_thresh_dps]
        settled = len(yaw_peaks) >= 2 and abs(yaw) < 10.0 and elapsed > 0.7
        if not settled and elapsed < self.timeout_s:
            if yaw_peaks:
                self.prompt = "Pivot detected — returning to rest..."
            return None

        self.active = False
        energy = {
            "gx": sum(abs(s[1]) * s[0] for s in self.samples),
            "gy": sum(abs(s[2]) * s[0] for s in self.samples),
            "gz": sum(abs(s[3]) * s[0] for s in self.samples),
        }
        dom_axis = max(energy, key=energy.get)
        dom_energy = energy[dom_axis]
        yaw_energy = sum(abs(s[4]) * s[0] for s in self.samples)

        if max(dom_energy, yaw_energy) < 6.0:
            self.result = {
                "ok": False,
                "message": "Too little rotation detected — pivot from the wrist (don't slide sideways).",
            }
            self.prompt = self.result["message"]
            return self.result

        # Find first strong excursion on world_yaw to determine LEFT polarity
        first_yaw = next((s[4] for s in self.samples if abs(s[4]) >= self.peak_thresh_dps), None)
        if first_yaw is None:
            first_yaw = max((s[4] for s in self.samples), key=abs)

        # Pivoting LEFT must give negative active speed -> sign = -sign(first_yaw)
        rec_sign = -1 if first_yaw > 0 else 1
        self.result = {
            "ok": True,
            "dominant_axis": dom_axis,
            "first_yaw_peak": round(first_yaw, 1),
            "recommended_sign": rec_sign,
            "axis_energy": {k: round(v, 1) for k, v in energy.items()},
            "message": f"Locked! Dominant axis: {dom_axis}, LEFT pivot yaw: {first_yaw:+.1f} deg/s -> sign set to {rec_sign:+d}.",
        }
        self.prompt = self.result["message"]
        return self.result

    def state(self) -> dict:
        return {
            "active": self.active,
            "prompt": self.prompt,
            "result": self.result,
        }
