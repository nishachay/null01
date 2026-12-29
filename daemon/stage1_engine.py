"""
Pure Stage 1 (Left & Right Only) IMU -> REL_X engine.
Zero BLE/evdev I/O so it can be unit-tested deterministically and reused later.
"""
import math
import struct
from typing import Optional

from .calibration import AxisVerifier, VarianceGatedCalibrator, ZUPTBiasTracker
from .filters import GravityTracker, OneEuroFilter

PKT_FMT = "<IhhhhhhHH"
PKT_SIZE = 20

DEFAULT_STAGE1_CFG = {
    "stage": 2,              # 1 = L/R only, 2 = U/D only
    "px_per_deg": 28.0,      # Stage 1 horizontal speed (px/deg)
    "px_per_deg_y": 100.0,   # Stage 2 vertical speed (locked default matching Stage 1)
    "deadzone": 1.5,         # deg/s above ZUPT resting noise
    "sign": -1,              # Verified back-of-hand: LEFT -> +gz, RIGHT -> -gz
    "sign_y": -1,            # Verified on live hardware: fingers UP -> screen TOP (y -> 0)
    "rest_y_bottom": True,   # True: desk rest = BOTTOM, lift UP -> TOP (zero wrist strain)
    "axis_mode": "world_yaw",  # world_yaw | gx | gy | gz
    "os_mouse": True,
    "response_curve": "linear",  # linear | gentle
    "interp_120hz": True,    # Sub-frame 120 Hz pacing to remove 33 Hz flicker
    "control_mode": "angle",  # angle (laser-pointer 1:1 w/ 3D hand) | velocity (mouse)
}


class Stage1Engine:
    def __init__(self, cfg: Optional[dict] = None):
        self.cfg = dict(DEFAULT_STAGE1_CFG)
        self.tracker = GravityTracker(beta=0.08)
        self.euro = OneEuroFilter(fcmin=1.8, beta=0.025, dcutoff=1.0)
        self.calibrator = VarianceGatedCalibrator()
        self.zupt = ZUPTBiasTracker()
        self.verifier = AxisVerifier()
        if cfg:
            self.update_cfg(cfg)

        self.bias = [0.0, 0.0, 0.0]
        self.cal_state = "calibrating"  # calibrating | locked
        self.rem_x = 0.0
        self.last_ts_ms: Optional[int] = None
        self.sim_x = 0.5
        self.heading_deg = 0.0
        self.gain_left: Optional[float] = None
        self.gain_right: Optional[float] = None
        self.status_msg = "Hold hand STILL for 1.0s..."
        self.last_output = self._empty_telemetry()

    def set_asymmetric_gains(self, gain_left: Optional[float], gain_right: Optional[float]) -> None:
        self.gain_left = float(gain_left) if gain_left else None
        self.gain_right = float(gain_right) if gain_right else None

    def _empty_telemetry(self) -> dict:
        return {
            "connected": False,
            "status": self.status_msg,
            "hz": 0,
            "dt_ms": 0.0,
            "cal_state": self.cal_state,
            "calibrating": self.cal_state != "locked",
            "cal_progress": 0.0,
            "cal_spread": 0.0,
            "cal_reason": self.calibrator.reason,
            "zupt_active": False,
            "zupt_still_s": 0.0,
            "bias": [0.0, 0.0, 0.0],
            "gx": 0.0,
            "gy": 0.0,
            "gz": 0.0,
            "raw_gx": 0.0,
            "raw_gy": 0.0,
            "raw_gz": 0.0,
            "yaw": 0.0,
            "active": 0.0,
            "dx": 0,
            "dy": 0,
            "rate_x": 0.0,
            "rate_y": 0.0,
            "sim_x": 0.5,
            "sim_y": 0.5,
            "heading_deg": 0.0,
            "g_body": [0.0, 0.0, 1.0],
            "axis_verify": self.verifier.state(),
        }

    def update_cfg(self, upd: dict) -> dict:
        allowed = (
            "stage",
            "px_per_deg",
            "px_per_deg_y",
            "deadzone",
            "sign",
            "sign_y",
            "rest_y_bottom",
            "axis_mode",
            "os_mouse",
            "response_curve",
            "interp_120hz",
            "control_mode",
        )
        for k in allowed:
            if k in upd:
                self.cfg[k] = upd[k]
        # Sanitize critical numeric/enum fields
        st_raw = int(self.cfg.get("stage", 2))
        self.cfg["stage"] = st_raw if st_raw in (1, 2, 3) else 2
        self.cfg["px_per_deg"] = max(5.0, min(150.0, float(self.cfg["px_per_deg"])))
        self.cfg["px_per_deg_y"] = max(5.0, min(150.0, float(self.cfg["px_per_deg_y"])))
        self.cfg["deadzone"] = max(0.0, min(8.0, float(self.cfg["deadzone"])))
        self.cfg["sign"] = -1 if float(self.cfg["sign"]) < 0 else 1
        self.cfg["sign_y"] = -1 if float(self.cfg["sign_y"]) < 0 else 1
        self.cfg["rest_y_bottom"] = bool(self.cfg.get("rest_y_bottom", True))
        if self.cfg["axis_mode"] not in ("world_yaw", "gx", "gy", "gz"):
            self.cfg["axis_mode"] = "world_yaw"
        self.cfg["os_mouse"] = bool(self.cfg["os_mouse"])
        self.cfg["interp_120hz"] = bool(self.cfg["interp_120hz"])
        if self.cfg["control_mode"] not in ("angle", "velocity"):
            self.cfg["control_mode"] = "angle"
        if self.cfg["response_curve"] not in ("linear", "gentle", "variable"):
            self.cfg["response_curve"] = "linear"
        self.euro.reset()
        self.rem_x = 0.0
        return dict(self.cfg)

    def start_rezero(self) -> None:
        self.cal_state = "calibrating"
        self.calibrator.reset()
        self.zupt.reset()
        self.euro.reset()
        self.verifier.cancel()
        self.rem_x = 0.0
        self.heading_deg = 0.0
        self.status_msg = "Hold hand STILL for 1.0s..."
        self.last_output.update({
            "cal_state": "calibrating",
            "calibrating": True,
            "cal_progress": 0.0,
            "cal_reason": self.calibrator.reason,
            "status": self.status_msg,
            "zupt_active": False,
            "dx": 0,
            "active": 0.0,
            "heading_deg": 0.0,
        })

    def center_dot(self) -> None:
        self.sim_x = 0.5
        self.rem_x = 0.0
        self.heading_deg = 0.0
        self.last_output["sim_x"] = 0.5
        self.last_output["heading_deg"] = 0.0

    def start_axis_verify(self, now: float) -> None:
        if self.cal_state == "locked":
            self.verifier.start(now)
            self.last_output["axis_verify"] = self.verifier.state()

    def cancel_axis_verify(self) -> None:
        self.verifier.cancel()
        self.last_output["axis_verify"] = self.verifier.state()

    def on_disconnect(self, status: str) -> None:
        self.last_ts_ms = None
        self.status_msg = status
        self.last_output["connected"] = False
        self.last_output["status"] = status
        self.last_output["hz"] = 0
        self.last_output["dx"] = 0
        self.last_output["dy"] = 0
        self.last_output["rate_x"] = 0.0
        self.last_output["rate_y"] = 0.0

    def process_bytes(self, data: bytes, now: float, hz: int = 0) -> Optional[tuple[int, dict]]:
        if len(data) != PKT_SIZE:
            return None
        ts_ms, ax_r, ay_r, az_r, gx_r, gy_r, gz_r, _a2, _fl = struct.unpack(PKT_FMT, data)
        return self.process_sample(
            ts_ms=ts_ms,
            ax=ax_r / 1000.0,
            ay=ay_r / 1000.0,
            az=az_r / 1000.0,
            gx_raw=gx_r / 10.0,
            gy_raw=gy_r / 10.0,
            gz_raw=gz_r / 10.0,
            now=now,
            hz=hz,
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
        now: float,
        hz: int = 0,
    ) -> tuple[int, dict]:
        if self.last_ts_ms is None:
            dt = 0.032
        else:
            delta_ms = (ts_ms - self.last_ts_ms) & 0xFFFFFFFF
            dt = max(0.002, min(0.08, delta_ms / 1000.0))
        self.last_ts_ms = ts_ms

        # Phase 1: Variance-gated initial calibration (never locks on a moving hand)
        if self.cal_state == "calibrating":
            result = self.calibrator.push(now, ax, ay, az, gx_raw, gy_raw, gz_raw)
            if result is not None:
                bias, (amx, amy, amz) = result
                self.bias = bias
                self.tracker.init_from_accel(amx, amy, amz)
                self.zupt.reset()
                self.euro.reset()
                self.rem_x = 0.0
                self.cal_state = "locked"
                self.status_msg = "Resting Bias Locked"
            else:
                self.status_msg = self.calibrator.reason

            self.last_output = {
                "connected": True,
                "status": self.status_msg,
                "hz": hz,
                "dt_ms": round(dt * 1000.0, 1),
                "cal_state": self.cal_state,
                "calibrating": self.cal_state != "locked",
                "cal_progress": round(self.calibrator.progress, 2),
                "cal_spread": round(self.calibrator.spread_dps, 2),
                "cal_reason": self.calibrator.reason,
                "zupt_active": False,
                "zupt_still_s": 0.0,
                "bias": [round(b, 2) for b in self.bias],
                "gx": round(gx_raw - self.bias[0], 1) if self.cal_state == "locked" else 0.0,
                "gy": round(gy_raw - self.bias[1], 1) if self.cal_state == "locked" else 0.0,
                "gz": round(gz_raw - self.bias[2], 1) if self.cal_state == "locked" else 0.0,
                "raw_gx": round(gx_raw, 1),
                "raw_gy": round(gy_raw, 1),
                "raw_gz": round(gz_raw, 1),
                "yaw": 0.0,
                "active": 0.0,
                "dx": 0,
                "dy": 0,
                "rate_x": 0.0,
                "rate_y": 0.0,
                "sim_x": self.sim_x,
                "sim_y": self.last_output.get("sim_y", 0.5),
                "heading_deg": round(self.heading_deg, 1),
                "g_body": [round(v, 3) for v in self.tracker.gravity_body()],
                "axis_verify": self.verifier.state(),
            }
            return 0, self.last_output

        # Phase 2: Continuous runtime ZUPT stationary bias tracking
        zupt_active = self.zupt.update(now, self.bias, gx_raw, gy_raw, gz_raw, ax, ay, az)

        gx = gx_raw - self.bias[0]
        gy = gy_raw - self.bias[1]
        gz = gz_raw - self.bias[2]

        self.tracker.update(gx, gy, gz, ax, ay, az, dt, still=zupt_active)
        yaw = self.tracker.yaw_dps(gx, gy, gz)
        g_body = self.tracker.gravity_body()

        # Optional guided axis verification (freezes OS cursor while measuring)
        if self.verifier.active:
            verify_res = self.verifier.push(now, dt, gx, gy, gz, yaw)
            if verify_res and verify_res.get("ok"):
                self.cfg["sign"] = verify_res["recommended_sign"]
                self.euro.reset()
                self.rem_x = 0.0
            self.last_output = {
                "connected": True,
                "status": "Verifying L/R axis...",
                "hz": hz,
                "dt_ms": round(dt * 1000.0, 1),
                "cal_state": self.cal_state,
                "calibrating": False,
                "cal_progress": 1.0,
                "cal_spread": round(self.calibrator.spread_dps, 2),
                "cal_reason": "Resting Bias Locked",
                "zupt_active": zupt_active,
                "zupt_still_s": round(self.zupt.still_duration_s, 2),
                "bias": [round(b, 2) for b in self.bias],
                "gx": round(gx, 1),
                "gy": round(gy, 1),
                "gz": round(gz, 1),
                "raw_gx": round(gx_raw, 1),
                "raw_gy": round(gy_raw, 1),
                "raw_gz": round(gz_raw, 1),
                "yaw": round(yaw, 1),
                "active": 0.0,
                "dx": 0,
                "dy": 0,
                "rate_x": 0.0,
                "rate_y": 0.0,
                "sim_x": self.sim_x,
                "sim_y": self.last_output.get("sim_y", 0.5),
                "heading_deg": round(self.heading_deg, 1),
                "g_body": [round(v, 3) for v in g_body],
                "axis_verify": self.verifier.state(),
            }
            return 0, self.last_output

        mode = self.cfg["axis_mode"]
        raw_axis = yaw if mode == "world_yaw" else {"gx": gx, "gy": gy, "gz": gz}[mode]
        sign = float(self.cfg["sign"])
        filt = self.euro.filter(raw_axis * sign, dt)

        dz = float(self.cfg["deadzone"])
        gain = float(self.cfg["px_per_deg"])

        dx_int = 0
        if zupt_active:
            # Hold dead-still during confirmed ZUPT rest and bleed sub-pixel remainder
            self.rem_x = 0.0
            filt_out = 0.0
        else:
            filt_out = filt
            if abs(filt) > dz:
                eff = abs(filt) - dz
                # Track relative heading angle for the 3D hand preview
                self.heading_deg = max(-85.0, min(85.0, self.heading_deg + math.copysign(eff * dt, filt)))
                if self.cfg["response_curve"] == "gentle":
                    scale = max(0.65, min(1.65, (eff / 35.0) ** 0.18))
                else:
                    scale = 1.0
                # Use measured per-direction gain from hand_map when available
                active_gain = gain
                if filt < 0 and self.gain_left is not None:
                    active_gain = self.gain_left
                elif filt > 0 and self.gain_right is not None:
                    active_gain = self.gain_right
                dx_f = math.copysign(eff * dt * active_gain * scale, filt)
                self.rem_x += dx_f
                dx_int = int(round(self.rem_x))
                self.rem_x -= dx_int

        self.sim_x = max(0.02, min(0.98, self.sim_x + (dx_int / 1400.0)))
        self.status_msg = "Resting Bias Locked" if zupt_active else "Tracking (Live)"

        self.last_output = {
            "connected": True,
            "status": self.status_msg,
            "hz": hz,
            "dt_ms": round(dt * 1000.0, 1),
            "cal_state": self.cal_state,
            "calibrating": False,
            "cal_progress": 1.0,
            "cal_spread": round(self.calibrator.spread_dps, 2),
            "cal_reason": "Resting Bias Locked",
            "zupt_active": zupt_active,
            "zupt_still_s": round(self.zupt.still_duration_s, 2),
            "bias": [round(b, 2) for b in self.bias],
            "gx": round(gx, 1),
            "gy": round(gy, 1),
            "gz": round(gz, 1),
            "raw_gx": round(gx_raw, 1),
            "raw_gy": round(gy_raw, 1),
            "raw_gz": round(gz_raw, 1),
            "yaw": round(yaw, 1),
            "active": round(filt_out, 1),
            "dx": dx_int,
            "sim_x": self.sim_x,
            "heading_deg": round(self.heading_deg, 1),
            "g_body": [round(v, 3) for v in g_body],
            "axis_verify": self.verifier.state(),
        }
        return dx_int, self.last_output
