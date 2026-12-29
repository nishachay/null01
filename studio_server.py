#!/usr/bin/env python3
"""
Silent Band Studio — Stage 1: Left & Right Only (Mudra-Link style local web app)
Zero extra dependencies beyond bleak + evdev. Serves UI on http://127.0.0.1:8765.
"""
import asyncio
import json
import os
import subprocess
import sys
import time
import webbrowser

from bleak import BleakClient, BleakScanner

from daemon.benchmark_log import save_benchmark_run
from daemon.ble_voice import decode_audio_packet
from daemon.daktil_voice import DaktilVoice
from daemon.dataset_recorder import DatasetRecorder, list_recorded_sessions
from daemon.filters import OneEuroFilter, create_gravity_tracker, vqf_available
from daemon.functional_calib import FunctionalCalibrator
from daemon.hand_pose import DEFAULT_HAND_MAP, HandMapper, HandPoseTracker, load_hand_map, save_hand_map
from daemon.intent_decoder import IntentDecoder
from daemon.libinput_helper import get_libinput_status, set_accel_profile
from daemon.magnetic_atspi import MagneticAtspiSnapper
from daemon.pointer_decoder import HybridPointerDecoder
from daemon.signal_frontend import CanonicalSignalFrontend
from daemon.smoother import MotionPacer
from daemon.stage1_engine import DEFAULT_STAGE1_CFG, Stage1Engine
from daemon.linear_decoder import Linear2DPointer, StrokeDecoderCalibrator
from daemon.relative_pointer import RelativeAxisPointer
from daemon.stage3_controller import Stage3Controller
from daemon.input_backend import create_absolute_pointer, create_relative_mouse
from daemon.paths import config_dir, data_dir, resolve_config_file, resolve_data_file
from daemon.vertical_controller import VerticalCalibrator, VerticalController

DEVICE_NAME = "Null 01"
ACCEPTED_DEVICE_NAMES = ("Null 01", "SilentBand")
IMU_UUID = "19b10001-e8f2-537e-4f6c-d104768a1214"
AUDIO_UUID = "19b10002-e8f2-537e-4f6c-d104768a1214"
CTRL_UUID = "19b10003-e8f2-537e-4f6c-d104768a1214"
BAT_UUID = "00002a19-0000-1000-8000-00805f9b34fb"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = resolve_config_file("stage1_config.json", legacy_dir=BASE_DIR)
HAND_MAP_PATH = resolve_data_file("hand_map.json", legacy_fallback=os.path.join(BASE_DIR, "hand_map.json"))
BENCH_DIR = os.path.join(data_dir(), "benchmarks")
DATASETS_DIR = os.path.join(BASE_DIR, "datasets")
POINTER_ONNX_PATH = os.path.join(BASE_DIR, "models", "pointer_net.onnx")
INTENT_ONNX_PATH = os.path.join(BASE_DIR, "models", "intent_net.onnx")
HTML_PATH = os.path.join(BASE_DIR, "index.html")
PAGES_DIR = os.path.join(BASE_DIR, "pages")
APP_DIR = os.path.join(BASE_DIR, "app")
STATIC_ROUTES = {
    # End-user Companion App (default entry point!)
    "/": ("../app/index.html", "text/html; charset=utf-8"),
    "/app": ("../app/index.html", "text/html; charset=utf-8"),
    "/app/": ("../app/index.html", "text/html; charset=utf-8"),
    "/test": ("../app/test.html", "text/html; charset=utf-8"),
    "/test/": ("../app/test.html", "text/html; charset=utf-8"),
    "/build3d": ("../app/build3d.html", "text/html; charset=utf-8"),
    "/build3d/": ("../app/build3d.html", "text/html; charset=utf-8"),
    "/tokens.css": ("../app/tokens.css", "text/css; charset=utf-8"),
    "/app.css": ("../app/app.css", "text/css; charset=utf-8"),
    "/favicon.svg": ("../packaging/null01.svg", "image/svg+xml"),
    "/hand3d.js": ("../app/hand3d.js", "application/javascript; charset=utf-8"),
    "/vendor/three.module.min.js": ("../app/vendor/three.module.min.js", "application/javascript; charset=utf-8"),
    "/vendor/fonts/GeistPixel-Circle.woff2": ("../app/vendor/fonts/GeistPixel-Circle.woff2", "font/woff2"),
    "/vendor/fonts/Geist-Regular.woff2": ("../app/vendor/fonts/Geist-Regular.woff2", "font/woff2"),
    "/vendor/fonts/Geist-Medium.woff2": ("../app/vendor/fonts/Geist-Medium.woff2", "font/woff2"),
    "/vendor/fonts/Geist-SemiBold.woff2": ("../app/vendor/fonts/Geist-SemiBold.woff2", "font/woff2"),
    "/vendor/fonts/Geist-Bold.woff2": ("../app/vendor/fonts/Geist-Bold.woff2", "font/woff2"),
    "/vendor/fonts/GeistPixel-Square.woff2": ("../app/vendor/fonts/GeistPixel-Square.woff2", "font/woff2"),
    "/vendor/fonts/GeistMono-Regular.woff2": ("../app/vendor/fonts/GeistMono-Regular.woff2", "font/woff2"),
    "/vendor/fonts/GeistMono-Medium.woff2": ("../app/vendor/fonts/GeistMono-Medium.woff2", "font/woff2"),
    "/vendor/fonts/GeistMono-SemiBold.woff2": ("../app/vendor/fonts/GeistMono-SemiBold.woff2", "font/woff2"),
    "/vendor/fonts/GeistMono-Bold.woff2": ("../app/vendor/fonts/GeistMono-Bold.woff2", "font/woff2"),
    # Internal developer/test pages (accessible under Dev Tools)
    "/live": ("live.html", "text/html; charset=utf-8"),
    "/pad": ("pad.html", "text/html; charset=utf-8"),
    "/clicks": ("clicks.html", "text/html; charset=utf-8"),
    "/record": ("record.html", "text/html; charset=utf-8"),
    "/setup": ("setup.html", "text/html; charset=utf-8"),
    "/studio.css": ("studio.css", "text/css; charset=utf-8"),
    "/studio.js": ("studio.js", "application/javascript; charset=utf-8"),
    "/index.html": ("../app/index.html", "text/html; charset=utf-8"),
    "/legacy": ("../index.html", "text/html; charset=utf-8"),
}
PORT = 8765
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}", "127.0.0.1", "localhost"}
ALLOWED_ORIGINS = {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"}
MAX_HTTP_BODY_BYTES = 1024 * 1024
USER_PREFS_PATH = resolve_config_file("settings.json")


BEST_WORKING_PREFS = {
    "auto_active_enabled": True,
    "auto_center_enabled": False,
    "auto_center_delay_s": 1.15,
    "auto_center_skip_hover": True,
    "grav_y_enabled": False,
    "snap_enabled": True,
    "fire_thr": 0.86,
    "roll_enter_deg": 55.0,
    "voice_lift_deg": 45.0,
    "motion_filter": "vqf",
}


def load_user_prefs() -> dict:
    try:
        with open(USER_PREFS_PATH, "r", encoding="utf-8") as f:
            raw = json.load(f)
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def save_user_prefs(prefs: dict) -> None:
    try:
        os.makedirs(os.path.dirname(USER_PREFS_PATH), exist_ok=True)
        tmp = f"{USER_PREFS_PATH}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(prefs, f, indent=2)
        os.replace(tmp, USER_PREFS_PATH)
    except Exception:
        pass


def load_cfg() -> dict:
    cfg = dict(DEFAULT_STAGE1_CFG)
    if os.path.exists(CFG_PATH):
        try:
            with open(CFG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            for k in DEFAULT_STAGE1_CFG:
                if k in data:
                    cfg[k] = data[k]
        except Exception:
            pass
    return cfg


def save_cfg(cfg: dict) -> None:
    clean = {k: cfg[k] for k in DEFAULT_STAGE1_CFG if k in cfg}
    os.makedirs(os.path.dirname(CFG_PATH), exist_ok=True)
    tmp = f"{CFG_PATH}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(clean, f, indent=2)
    os.replace(tmp, CFG_PATH)


class StudioApp:
    def __init__(self, open_browser: bool = True):
        self.open_browser = open_browser
        self.engine = Stage1Engine(load_cfg())
        self.hand_map = load_hand_map(HAND_MAP_PATH)
        self._apply_hand_map_gains()
        self.pose = HandPoseTracker(self.hand_map, sample_rate=33.0)
        self.mapper = HandMapper(
            screen_w=self.hand_map["screen_w"],
            screen_h=self.hand_map["screen_h"],
        )
        self.last_pose = {"roll": 0.0, "pitch": 0.0, "yaw": 0.0}
        self._was_locked = False
        self.angle_filter = OneEuroFilter(fcmin=0.9, beta=0.015, dcutoff=1.0)
        self.vert = VerticalController(
            screen_h=int(self.hand_map.get("screen_h", 768)), fcmin=0.65, beta=0.015
        )
        self.rel_y = RelativeAxisPointer(
            screen_span=int(self.hand_map.get("screen_h", 768)),
            fcmin=2.6,
            beta=0.08,
            deadzone_dps=1.8,
        )
        sw_i = int(self.hand_map.get("screen_w", 1366))
        sh_i = int(self.hand_map.get("screen_h", 768))
        self.s3 = Stage3Controller(
            screen_w=sw_i,
            screen_h=sh_i,
            fcmin=2.2,
            beta=0.06,
            deadzone_dps=1.8,
        )
        self.lin_ptr = Linear2DPointer(screen_w=sw_i, screen_h=sh_i)
        saved_dec = self.hand_map.get("linear_decoder")
        if saved_dec and saved_dec.get("ok") and saved_dec.get("M_px"):
            self.lin_ptr.set_matrix(saved_dec["M_px"])
        self.hyb_ptr = HybridPointerDecoder(self.lin_ptr, POINTER_ONNX_PATH, screen_w=sw_i, screen_h=sh_i)
        # Default to ORTHO + pure 2D relative aiming (GRAV-Y OFF so top-tab clicks work relaxed flat!)
        self.hyb_ptr.set_mode("ortho")
        self.hyb_ptr.set_grav_y(False)
        # Silky invisible micro-clutch: absorbs <18 px thumb-reach wobbles while resting on a button
        # so the cursor sits rock-solid (zero shake + zero snap-back!) before clicking.
        self.hyb_ptr.clutch_break_px = 18.0
        if saved_dec and saved_dec.get("ok"):
            self.hyb_ptr.set_reach_trim(
                float(saved_dec.get("range_x_deg", 35.0)),
                float(saved_dec.get("range_y_deg", 35.0)),
            )
        # AT-SPI2 stays ON for is_hovering() (AUTO-CTR hover protection) + gentle honey friction
        # (never pulls cursor on its own; only softens speed slightly when hovering slowly onto a button!).
        self.snapper = MagneticAtspiSnapper(
            screen_w=sw_i, screen_h=sh_i, enabled=True, radius_px=20.0, pull_enabled=False, honey_enabled=True
        )
        self.snapper.start()
        self.intent_dec = IntentDecoder(
            INTENT_ONNX_PATH,
            max_freeze_s=0.16,
            cooldown_s=0.16,
            post_click_lock_s=0.48,
            roll_enter_deg=55.0,
            roll_exit_deg=35.0,
            roll_dwell_s=0.50,
            roll_exit_dwell_s=0.18,
            voice_dwell_s=0.25,
            voice_max_gyro_dps=90.0,
            hs_double_tap_enter_s=0.55,
            hs_scroll_delay_s=1.0,
        )
        self.voice = DaktilVoice()
        self._ble_client = None
        self._ble_loop_ref = None
        self._audio_char_ready = False
        self._voice_gesture_active = False
        self._voice_started_at = 0.0
        self._voice_drop_since: Optional[float] = None
        self._voice_settle_until = 0.0
        self._last_scroll_t = 0.0
        self._scroll_last_move_t = 0.0
        self._hs_scroll_lock_until = 0.0
        self._prev_scroll_mode = False
        self._last_click_at = -999.0
        # AUTO-ACTIVE: auto-enable cursor & clicks instantly on wake using cached resting bias!
        self.auto_active_enabled = True
        self._auto_active_pending = True
        self._last_good_bias: Optional[list[float]] = None
        # Split AUTO-CTR: (a) Silent Pose Re-Zero ALWAYS ON (re-centers hand reach without moving cursor);
        # (b) Cursor-to-Center defaults OFF so relaxing on a top tab or button NEVER yanks you away!
        self.silent_rezero_enabled = True
        self._silent_rezero_since: Optional[float] = None
        self.auto_center_enabled = False
        self.auto_center_delay_s = 1.15
        self.auto_center_skip_hover = True
        self._ac_still_since: Optional[float] = None
        self._ac_spike_since: Optional[float] = None
        self._ac_moved_away = False
        self._ac_active = False
        self._last_horiz_t = 0.0
        self.last_g_body = [0.0, 0.0, 1.0]
        self.motion_filter = "madgwick"
        self.s3_cal = StrokeDecoderCalibrator(screen_w=sw_i, screen_h=sh_i)
        self.ud_cal = FunctionalCalibrator(phase_s=6.0)
        if self.hand_map.get("func_cal"):
            self.vert.set_func_cal(self.hand_map["func_cal"])
        elif self.hand_map.get("ud_cal"):
            self.vert.set_gravity_cal(self.hand_map["ud_cal"])
        self.tracked_x = float(self.hand_map.get("screen_w", 1366)) / 2.0
        self.pacer = MotionPacer(target_hz=120.0)
        self.pacer.enabled = bool(self.engine.cfg.get("interp_120hz", True))
        self.mouse = None
        self.abs_ptr = None
        self.yaw_offset = 0.0
        self.target_x = float(self.hand_map.get("screen_w", 1366)) / 2.0
        self.display_x = self.target_x
        self.pkt_times: list[float] = []
        self.last_verify_seq = 0
        self.last_verify_result = None
        self.libinput = get_libinput_status()
        self.last_libinput_check = time.monotonic()
        self.battery_pct = None
        self.frontend = CanonicalSignalFrontend()
        self.last_canon_frame = None
        # Index-finger ring has ~1.8-2.5 deg/s physiological tremor when held still
        # (vs < 1.0 deg/s flat on desk). Keep startup gate usable AND widen runtime
        # ZUPT tracking so resting bias self-heals rapidly to exact chip zero!
        for _cal in (self.engine.calibrator, self.frontend.calibrator):
            _cal.max_gyro_std_dps = 3.5
            _cal.max_gyro_ptp_dps = 14.0
        for _z in (self.engine.zupt, self.frontend.zupt):
            _z.mean_dev_dps = 3.0
            _z.max_ptp_dps = 7.0
            _z.hold_s = 0.45
            _z.recovery_hold_s = 0.7
            _z.recovery_dev_dps = 2.5
            _z.recovery_accel_std_g = 0.06
        self.recorder = DatasetRecorder(DATASETS_DIR)
        # Restore persisted user preferences after all subsystems are initialized
        self._apply_saved_prefs()

    @property
    def cfg(self) -> dict:
        return self.engine.cfg

    def _apply_hand_map_gains(self, base_speed: float = 0.0) -> None:
        hm = self.hand_map
        if hm.get("mapped"):
            half_w = float(hm.get("screen_w", 1366)) / 2.0
            ml = max(8.0, float(hm.get("max_left_deg", 25.0)))
            mr = max(8.0, float(hm.get("max_right_deg", 25.0)))
            gl, gr = half_w / ml, half_w / mr
            if base_speed > 0.0:
                avg = (gl + gr) / 2.0
                if avg > 1e-6:
                    scale = base_speed / avg
                    gl, gr = gl * scale, gr * scale
            self.engine.set_asymmetric_gains(gl, gr)
        else:
            self.engine.set_asymmetric_gains(None, None)

    def init_uinput(self) -> None:
        self.mouse = create_relative_mouse(name="Null 01 Virtual Mouse")
        self.abs_ptr = create_absolute_pointer(
            screen_w=int(self.hand_map.get("screen_w", 1366)),
            screen_h=int(self.hand_map.get("screen_h", 768)),
            name="Null 01 Absolute Pointer",
        )

    def on_packet(self, _, data: bytearray) -> None:
        now = time.monotonic()
        self.pkt_times.append(now)
        while self.pkt_times and now - self.pkt_times[0] > 1.0:
            self.pkt_times.pop(0)

        res = self.engine.process_bytes(bytes(data), now=now, hz=len(self.pkt_times))
        if res is None:
            return
        dx_int, telem = res

        # Feed v1.3.0 Canonical Signal Front-End & 6-Family Parquet Recorder
        canon_frame = self.frontend.process_packet(bytes(data), now=now)
        # Keep engine and frontend bias locks unified (prevent split-brain freeze on reconnect)
        if self.engine.cal_state == "locked" and self.frontend.cal_state != "locked":
            self.frontend.bias = list(self.engine.bias)
            eg = self.engine.tracker.gravity_body()
            self.frontend.tracker.init_from_accel(float(eg[0]), float(eg[1]), float(eg[2]))
            self.frontend.tracker.q = list(self.engine.tracker.q)
            self.frontend.cal_state = "locked"
            self.frontend.zupt.reset()
        elif self.frontend.cal_state == "locked" and self.engine.cal_state != "locked":
            self.engine.bias = list(self.frontend.bias)
            fg = self.frontend.tracker.gravity_body()
            self.engine.tracker.init_from_accel(float(fg[0]), float(fg[1]), float(fg[2]))
            self.engine.tracker.q = list(self.frontend.tracker.q)
            self.engine.cal_state = "locked"
            self.engine.zupt.reset()
            self.engine.status_msg = "Resting Bias Locked"
            telem["cal_state"] = "locked"
            telem["calibrating"] = False
            telem["status"] = "Resting Bias Locked"
        if canon_frame is not None:
            self.last_canon_frame = canon_frame
            if canon_frame.get("cal_state") == "locked":
                self.hyb_ptr.push_features(
                    canon_frame.get("gx_deb", 0.0),
                    canon_frame.get("gy_deb", 0.0),
                    canon_frame.get("gz_deb", 0.0),
                    canon_frame.get("ux_grav", 0.0),
                    canon_frame.get("uy_grav", 0.0),
                    canon_frame.get("uz_grav", 1.0),
                    canon_frame.get("ax_lin_u", 0.0),
                    canon_frame.get("ay_lin_u", 0.0),
                    canon_frame.get("az_lin_u", 0.0),
                )
                self.intent_dec.push_frame(
                    canon_frame.get("gx_deb", 0.0),
                    canon_frame.get("gy_deb", 0.0),
                    canon_frame.get("gz_deb", 0.0),
                    canon_frame.get("ux_grav", 0.0),
                    canon_frame.get("uy_grav", 0.0),
                    canon_frame.get("uz_grav", 1.0),
                    canon_frame.get("ax_lin_u", 0.0),
                    canon_frame.get("ay_lin_u", 0.0),
                    canon_frame.get("az_lin_u", 0.0),
                    canon_frame.get("peak_jerk", 0.0),
                    now=now,
                    cursor_x=self.hyb_ptr.pos_x,
                    cursor_y=self.hyb_ptr.pos_y,
                    hw_flags=int(canon_frame.get("flags", 0)),
                )
            if self.recorder.active:
                self.recorder.push_frame(canon_frame)

        # Update real Fusion AHRS hand pose from debiased gyro + raw accel
        is_locked = telem.get("cal_state") == "locked"
        if is_locked and not self._was_locked:
            # Capture fresh neutral rest pose as soon as Step 2 finishes
            try:
                b = [float(x) for x in self.engine.bias]
                if len(b) == 3 and all(abs(x) < 10.0 for x in b):
                    self._last_good_bias = b
                    self._save_prefs()
            except Exception:
                pass
            self.pose.restart()
            self.angle_filter.reset()
            self.vert.reset()
            self.yaw_offset = 0.0
            self.tracked_x = float(self.hand_map.get("screen_w", 1366)) / 2.0
            self.last_g_body = list(self.engine.tracker.gravity_body())
            self.hyb_ptr.set_grav_rest(float(self.last_g_body[0]), float(self.last_g_body[1]), float(self.last_g_body[2]))
            self.intent_dec.set_rest_gravity(float(self.last_g_body[0]), float(self.last_g_body[1]), float(self.last_g_body[2]), clamp_extreme=True)
            if self.auto_active_enabled and self._auto_active_pending and int(self.engine.cfg.get("stage", 2)) == 3:
                self._auto_active_pending = False
                sw_a = int(self.hand_map.get("screen_w", 1366))
                sh_a = int(self.hand_map.get("screen_h", 768))
                self.hyb_ptr.reset(0.5, 0.5)
                self.lin_ptr.reset(0.5, 0.5)
                if self.abs_ptr is not None:
                    self.abs_ptr.move_to(sw_a // 2, sh_a // 2)
                self.engine.update_cfg({"os_mouse": True})
                print("[AUTO-ACTIVE] Bias locked — cursor & clicks active", flush=True)
        self._was_locked = is_locked
        if is_locked and len(data) == 20:
            import struct
            _, ax_r, ay_r, az_r, _, _, _, _, _ = struct.unpack("<IhhhhhhHH", data)
            ax, ay, az = ax_r / 1000.0, ay_r / 1000.0, az_r / 1000.0
            dt_s = max(0.004, min(0.08, telem.get("dt_ms", 30.0) / 1000.0))
            gx_d, gy_d, gz_d = telem["gx"], telem["gy"], telem["gz"]
            if self.mapper.active:
                self.pacer.reset()
                mres = self.mapper.push(now, dt_s, gx_d, gy_d, gz_d, ax, ay, az)
                if mres and mres.get("ok"):
                    self.hand_map = mres["hand_map"]
                    save_hand_map(HAND_MAP_PATH, self.hand_map)
                    self._apply_hand_map_gains()
                    self.pose.set_hand_map(self.hand_map)
                    self.pose.restart()
                    self.angle_filter.reset()
                    self.vert.reset()
                    self.yaw_offset = 0.0
                    self.tracked_x = float(self.hand_map.get("screen_w", 1366)) / 2.0
                    self.engine.update_cfg({
                        "sign": self.hand_map["yaw_sign"],
                        "px_per_deg": max(15.0, min(80.0, self.hand_map["rec_px_per_deg"])),
                    })
                    save_cfg(self.engine.cfg)
                return
            self.last_pose = self.pose.update(
                gx_d, gy_d, gz_d, ax, ay, az, dt_s, stationary=bool(telem.get("zupt_active"))
            )

            # Use FULL-PRECISION gravity vector straight from tracker (no 0.001g UI rounding staircase!)
            self.last_g_body = list(self.engine.tracker.gravity_body())

            # STAGE 3 — PRODUCTION 2x3 LINEAR GYRO DECODER (BCI / Meta-band model, EV_ABS)
            if int(self.engine.cfg.get("stage", 2)) == 3:
                if self.s3_cal.active:
                    s3res = self.s3_cal.push(now, (gx_d, gy_d, gz_d), dt_s)
                    if s3res and s3res.get("ok"):
                        self.hand_map["linear_decoder"] = s3res
                        self.hand_map["s3_sign_x"] = 1
                        self.hand_map["s3_sign_y"] = 1
                        save_hand_map(HAND_MAP_PATH, self.hand_map)
                        self.lin_ptr.set_matrix(s3res["M_px"])
                        self.lin_ptr.reset(0.5, 0.5)
                        self.hyb_ptr.set_reach_trim(
                            float(s3res.get("range_x_deg", 35.0)),
                            float(s3res.get("range_y_deg", 35.0)),
                        )
                        # Auto-update personal ring-twist de-skew from fresh 4-stroke calibration
                        mp = s3res.get("M_px")
                        if mp and len(mp) == 2 and len(mp[0]) == 3 and abs(float(mp[0][2])) > 1e-3:
                            self.hyb_ptr.ortho_slope_zy = max(-0.35, min(0.35, float(mp[0][1]) / float(mp[0][2])))
                        if mp and len(mp) == 2 and len(mp[1]) == 3 and abs(float(mp[1][1])) > 1e-3:
                            self.hyb_ptr.ortho_slope_yz = max(-0.35, min(0.35, float(mp[1][2]) / float(mp[1][1])))
                        # Auto-lock Canonical User Frame R_canon from the exact same L->R pair
                        vr = self.s3_cal.strokes.get("right")
                        vl = self.s3_cal.strokes.get("left")
                        if vr and vl:
                            v_lr = (float(vr[0] - vl[0]), float(vr[1] - vl[1]), float(vr[2] - vl[2]))
                            self.frontend.set_r_canon_from_v_lr(v_lr)
                        self.engine.last_output["sim_x"] = 0.5
                        self.engine.last_output["sim_y"] = 0.5
                        if self.engine.cfg.get("os_mouse", True) and self.abs_ptr is not None:
                            sw = int(self.hand_map.get("screen_w", 1366))
                            sh = int(self.hand_map.get("screen_h", 768))
                            self.abs_ptr.move_to(sw // 2, sh // 2)
                    return
                curve_mode = "variable" if self.engine.cfg.get("response_curve") == "variable" else "linear"
                spd = 0.5 * (float(self.engine.cfg.get("px_per_deg", 100.0)) + float(self.engine.cfg.get("px_per_deg_y", 100.0)))
                # Milestone 4: causal button-free clicks, pre-click flinch freeze, scroll toggle, Notype trigger
                int_out = self.intent_dec.step(now)
                if self.engine.cfg.get("os_mouse", False):
                    rw = int_out.get("rewind_xy")
                    ev_name = int_out.get("event")
                    # Tap-to-cancel while listening by gesture (after 0.45s lift grace so lift motion never cancels!)
                    if (
                        self._voice_gesture_active
                        and ev_name in ("left_click", "double_click", "right_click")
                        and (now - self._voice_started_at) >= 0.45
                    ):
                        self.voice.cancel()
                        self._voice_gesture_active = False
                        self._voice_drop_since = None
                        self._voice_settle_until = now + 0.55
                        self.intent_dec.last_event = "voice_cancel"
                        print("[NULL01 VOICE] tap while listening -> cancelled & discarded", flush=True)
                        ev_name = None
                        rw = None
                    # Never fire accidental clicks/Enter (or click rewinds) while speaking or lowering hand from voice!
                    in_voice_lock = self._voice_gesture_active or (now < self._voice_settle_until)
                    if ev_name in ("left_click", "right_click", "double_click", "press_enter") and in_voice_lock:
                        ev_name = None
                        rw = None
                    if rw is not None and self.abs_ptr is not None:
                        rx, ry = int(round(rw[0])), int(round(rw[1]))
                        self.hyb_ptr.pos_x = self.hyb_ptr.display_x = float(rx)
                        self.hyb_ptr.pos_y = self.hyb_ptr.display_y = float(ry)
                        self.lin_ptr.pos_x = self.lin_ptr.display_x = float(rx)
                        self.lin_ptr.pos_y = self.lin_ptr.display_y = float(ry)
                        self.abs_ptr.move_to(rx, ry)
                    if ev_name == "left_click" and self.abs_ptr is not None:
                        self.abs_ptr.click_left(hold_s=0.030, non_blocking=True)
                        self._last_click_at = now
                        print(f"[INTENT CLICK] left_click at ({self.abs_ptr.last_x}, {self.abs_ptr.last_y})", flush=True)
                    elif ev_name == "right_click" and self.abs_ptr is not None:
                        self.abs_ptr.click_right(hold_s=0.045, non_blocking=True)
                        self._last_click_at = now
                        self._hs_scroll_lock_until = now + 0.45
                        print(f"[INTENT CLICK] right_click at ({self.abs_ptr.last_x}, {self.abs_ptr.last_y})", flush=True)
                    elif ev_name == "double_click" and self.abs_ptr is not None:
                        self.abs_ptr.double_click(non_blocking=True)
                        self._last_click_at = now
                        print(f"[INTENT CLICK] double_click at ({self.abs_ptr.last_x}, {self.abs_ptr.last_y})", flush=True)
                    elif ev_name == "press_enter":
                        self.voice.press_enter()
                        self._last_click_at = now
                        self._hs_scroll_lock_until = now + 0.45
                        print("[INTENT KEY] press_enter (handshake double-tap)", flush=True)
                    elif ev_name == "notype_voice":
                        if not self.voice.status().get("recording"):
                            # Pre-lift cursor rewind already applied above via intent_dec; fallback if missing
                            if rw is None and self.abs_ptr is not None:
                                vrw = self.intent_dec._rewind_anchor(now, back_s=0.35)
                                if vrw is not None:
                                    rx, ry = int(round(vrw[0])), int(round(vrw[1]))
                                    self.hyb_ptr.pos_x = self.hyb_ptr.display_x = float(rx)
                                    self.hyb_ptr.pos_y = self.hyb_ptr.display_y = float(ry)
                                    self.lin_ptr.pos_x = self.lin_ptr.display_x = float(rx)
                                    self.lin_ptr.pos_y = self.lin_ptr.display_y = float(ry)
                                    self.abs_ptr.move_to(rx, ry)
                            st_v = self.voice.start(auto_silence=False)
                            if st_v.get("state") == "listening":
                                self._voice_gesture_active = True
                                self._voice_started_at = now
                                self._voice_drop_since = None
                            print(f"[DAKTIL VOICE] lift start -> {st_v.get('state')} (has_key={st_v.get('has_key')})", flush=True)
                # Hold-to-speak: lowering your finger back flat immediately stops mic & pastes!
                # (Keyboard V / Settings Test button never set _voice_gesture_active, so they stay toggle-mode.)
                if self._voice_gesture_active:
                    if not self.voice.status().get("recording"):
                        self._voice_gesture_active = False
                        self._voice_drop_since = None
                        self._voice_settle_until = now + 0.35
                    elif self.intent_dec.voice_armed:
                        if self._voice_drop_since is None:
                            self._voice_drop_since = now
                        elif (now - self._voice_drop_since) >= 0.12:
                            self.voice.stop()
                            self._voice_gesture_active = False
                            self._voice_drop_since = None
                            self._voice_settle_until = now + 0.35
                            print("[DAKTIL VOICE] lowered hand -> stop & transcribe", flush=True)
                    else:
                        self._voice_drop_since = None

                # Freeze cursor completely while speaking by gesture (and for 0.35s while lowering hand back flat)
                voice_freeze = self._voice_gesture_active or (now < self._voice_settle_until)
                # Symmetric endless REL_WHEEL_HI_RES scrolling UP & DOWN in Handshake posture.
                # IntentDecoder only arms scroll_mode after 1.0s with NO tap (and disarms on any tap).
                # Also mute scroll if ring sits dead-still sideways on a desk for >= 4.0 s!
                g_mag_cur = (gx_d * gx_d + gy_d * gy_d + gz_d * gz_d) ** 0.5
                if g_mag_cur >= 2.0 or (self.intent_dec.scroll_mode and not self._prev_scroll_mode):
                    self._scroll_last_move_t = now
                desk_still_scroll = (now - self._scroll_last_move_t) >= 4.0
                scroll_tap_lock = (
                    (self.intent_dec._hs_pending_rc_at is not None)
                    or (now < self._hs_scroll_lock_until)
                    or bool(self.intent_dec.frozen)
                    or desk_still_scroll
                )
                if self.intent_dec.scroll_mode and not scroll_tap_lock:
                    if self.engine.cfg.get("os_mouse", False) and self.mouse is not None:
                        tilt = float(self.intent_dec.last_scroll_tilt_deg)
                        abs_t = abs(tilt)
                        if abs_t >= 8.0:
                            # 8 deg -> 180 units/s (1.5 notches/s, instant response!), 30 deg+ -> 1600 units/s
                            norm = min(1.0, (abs_t - 8.0) / 22.0)
                            rate_u_s = 180.0 + 1420.0 * (norm ** 1.15)
                            units = max(1, int(round(rate_u_s * dt_s)))
                            s_dir = 1 if tilt > 0 else -1
                            self.mouse.scroll_hires(units * s_dir)
                            self._last_scroll_t = now
                elif self._prev_scroll_mode and self.mouse is not None:
                    self.mouse.reset_scroll_accum()
                if bool(self.intent_dec.scroll_mode) != self._prev_scroll_mode and self._audio_char_ready:
                    cl = self._ble_client
                    lp = self._ble_loop_ref
                    if cl is not None and lp is not None and cl.is_connected:
                        cmd = 0x03 if self.intent_dec.scroll_mode else 0x04
                        try:
                            asyncio.run_coroutine_threadsafe(
                                cl.write_gatt_char(CTRL_UUID, bytes([cmd]), response=False), lp
                            )
                        except Exception:
                            pass
                self._prev_scroll_mode = bool(self.intent_dec.scroll_mode)

                # Let hybrid pointer manage its own smooth 2-threshold Schmitt gate (4.2 / 1.8 dps)
                # without zupt_active hard-cutting slow micro-aiming!
                g_mag_cur = (gx_d * gx_d + gy_d * gy_d + gz_d * gz_d) ** 0.5
                is_still_eff = bool(int_out.get("frozen")) or voice_freeze
                est_spd_px_s = g_mag_cur * self.hyb_ptr.ortho_px_deg_x
                # Estimate cursor velocity direction for directional button-escape gating
                sx_e = -1.0 if int(self.hand_map.get("s3_sign_x", 1)) < 0 else 1.0
                sy_e = -1.0 if int(self.hand_map.get("s3_sign_y", 1)) < 0 else 1.0
                est_vx = (-gz_d) * self.hyb_ptr.ortho_px_deg_x * sx_e
                est_vy = (+gy_d) * self.hyb_ptr.ortho_px_deg_y * sy_e
                honey_s = self.snapper.honey_scale(
                    self.hyb_ptr.pos_x, self.hyb_ptr.pos_y, speed_px_s=est_spd_px_s, vx=est_vx, vy=est_vy
                )
                if self.hyb_ptr.mode == "ortho":
                    out = self.hyb_ptr.step_ortho(
                        gx_deb=gx_d,
                        gy_deb=gy_d,
                        gz_deb=gz_d,
                        dt_s=dt_s,
                        speed_pct=spd,
                        sign_x=int(self.hand_map.get("s3_sign_x", 1)),
                        sign_y=int(self.hand_map.get("s3_sign_y", 1)),
                        stationary=is_still_eff,
                        u_grav=(float(self.last_g_body[0]), float(self.last_g_body[1]), float(self.last_g_body[2])),
                        honey_scale=honey_s,
                    )
                elif self.hyb_ptr.mode == "neural" and self.hyb_ptr.onnx_ready:
                    out = self.hyb_ptr.step_neural(
                        speed_pct=spd,
                        sign_x=int(self.hand_map.get("s3_sign_x", 1)),
                        sign_y=int(self.hand_map.get("s3_sign_y", 1)),
                        stationary=is_still_eff,
                        dt_s=dt_s,
                    )
                else:
                    out = self.lin_ptr.step(
                        gyro_dps=(gx_d, gy_d, gz_d),
                        dt_s=dt_s,
                        speed_pct=spd,
                        sign_x=int(self.hand_map.get("s3_sign_x", 1)),
                        sign_y=int(self.hand_map.get("s3_sign_y", 1)),
                        stationary=is_still_eff,
                        curve_mode=curve_mode,
                    )
                # Zero-drift GRAV-Y (default OFF, live toggle [Y]):
                is_frozen = bool(int_out.get("frozen")) or voice_freeze
                if self.hyb_ptr.grav_y_enabled and not self._ac_active and not is_frozen:
                    gb = self.last_g_body
                    gy_px = self.hyb_ptr.map_grav_y(float(gb[0]), float(gb[1]), float(gb[2]), dt_s)
                    if int(self.hand_map.get("s3_sign_y", 1)) < 0:
                        gy_px = float(self.hand_map.get("screen_h", 768) - 1) - gy_px
                    gz_c = gz_d - self.hyb_ptr.ortho_slope_zy * gy_d
                    gy_c = gy_d - self.hyb_ptr.ortho_slope_yz * gz_d
                    ax_h, ay_h = abs(gz_c), abs(gy_c)
                    if self.hyb_ptr.ortho_axis_stab and ax_h > 18.0 and ax_h > 2.0 * ay_h:
                        t_h = min(1.0, (ax_h / max(ay_h, 1e-3) - 2.0) / 3.0)
                        alpha_y = 1.0 - 0.94 * t_h
                        self._last_horiz_t = now
                    elif self.hyb_ptr.ortho_axis_stab and (now - self._last_horiz_t) < 0.14 and ay_h < 22.0:
                        # Prevent vertical snap right as finger slows to reverse at left/right edge
                        alpha_y = 0.08
                    else:
                        alpha_y = 1.0
                    prev_y = float(out["y"])
                    gy_px = prev_y + (gy_px - prev_y) * alpha_y
                    sh_s = float(max(1, int(self.hand_map.get("screen_h", 768)) - 1))
                    out["y"] = gy_px
                    out["sim_y"] = gy_px / sh_s
                    self.lin_ptr.pos_y = gy_px
                    self.hyb_ptr.pos_y = gy_px
                # Gentle AT-SPI2 magnetic UI snapping (ONLY when slowing down to land!)
                sw_s = int(self.hand_map.get("screen_w", 1366))
                sh_s = int(self.hand_map.get("screen_h", 768))
                cx_s = float(sw_s - 1) * 0.5
                cy_s = float(sh_s - 1) * 0.5
                spd_px_s = (float(out.get("rate_x", 0.0)) ** 2 + float(out.get("rate_y", 0.0)) ** 2) ** 0.5
                if not bool(telem.get("zupt_active")) and not self._ac_active and not is_frozen:
                    sdx, sdy = self.snapper.pull(
                        float(out["x"]), float(out["y"]),
                        speed_px_s=spd_px_s, dt_s=dt_s,
                        vx=float(out.get("rate_x", 0.0)), vy=float(out.get("rate_y", 0.0)),
                    )
                    if abs(sdx) > 0.01 or abs(sdy) > 0.01:
                        nx = max(0.0, min(float(sw_s - 1), float(out["x"]) + sdx))
                        ny = max(0.0, min(float(sh_s - 1), float(out["y"]) + sdy))
                        out["x"], out["y"] = nx, ny
                        out["sim_x"] = nx / max(1.0, float(sw_s - 1))
                        out["sim_y"] = ny / max(1.0, float(sh_s - 1))
                        self.lin_ptr.pos_x, self.lin_ptr.pos_y = nx, ny
                        self.hyb_ptr.pos_x, self.hyb_ptr.pos_y = nx, ny

                # AUTO-CENTER: once finger rests steadily for delay_s, smoothly glide back to screen center.
                # Human-lenient hysteresis (enter <= 8.5 dps, cancel > 16 dps sustained >= 250 ms OR flick > 32 dps)
                # so normal bare-finger shaking, pulse, or brief shivers NEVER reset the countdown!
                dist_ctr = ((float(out["x"]) - cx_s) ** 2 + (float(out["y"]) - cy_s) ** 2) ** 0.5
                ac_enter_dps = max(8.5, self.hyb_ptr.zero_floor_dps * 3.5)
                ac_cancel_dps = max(16.0, ac_enter_dps * 1.85)
                ac_flick_dps = max(32.0, ac_cancel_dps * 2.0)
                cancel_now = False
                if g_mag_cur > ac_flick_dps:
                    cancel_now = True
                    self._ac_spike_since = None
                elif g_mag_cur > ac_cancel_dps:
                    if self._ac_spike_since is None:
                        self._ac_spike_since = now
                    elif (now - self._ac_spike_since) >= 0.25:
                        cancel_now = True
                else:
                    self._ac_spike_since = None

                # (a) Silent Pose Re-Zero (always ON): re-centers hand neutral posture WITHOUT moving cursor
                if self.silent_rezero_enabled and not self.intent_dec.handshake_mode and g_mag_cur <= ac_enter_dps:
                    if self._silent_rezero_since is None:
                        self._silent_rezero_since = now
                    elif (now - self._silent_rezero_since) >= 0.8:
                        gb_s = self.last_g_body
                        self.hyb_ptr.update_silent_grav_rest(float(gb_s[0]), float(gb_s[1]), float(gb_s[2]), dt_s)
                        self.intent_dec.update_silent_rest_gravity(float(gb_s[0]), float(gb_s[1]), float(gb_s[2]), dt_s, g_mag_cur)
                else:
                    self._silent_rezero_since = None

                # (b) Smart Cursor-to-Center: never yanks off hovered buttons or right after clicking
                post_click_cool = (now - self._last_click_at) < 1.2
                if cancel_now or post_click_cool:
                    self._ac_still_since = None
                    self._ac_active = False
                    if dist_ctr > 40.0:
                        self._ac_moved_away = True
                elif self.auto_center_enabled and not is_frozen:
                    if dist_ctr > 40.0:
                        self._ac_moved_away = True
                    if self._ac_still_since is None and (bool(telem.get("zupt_active")) or g_mag_cur <= ac_enter_dps):
                        self._ac_still_since = now
                    hover_skip = self.auto_center_skip_hover and self.snapper.is_hovering(float(out["x"]), float(out["y"]))
                    still_elapsed = (now - self._ac_still_since) if self._ac_still_since is not None else 0.0
                    if (
                        self._ac_moved_away
                        and not hover_skip
                        and spd_px_s <= 40.0
                        and self._ac_still_since is not None
                        and still_elapsed >= self.auto_center_delay_s
                    ):
                        self._ac_active = True
                        alpha = min(1.0, dt_s / 0.14)
                        nx = float(out["x"]) + (cx_s - float(out["x"])) * alpha
                        ny = float(out["y"]) + (cy_s - float(out["y"])) * alpha
                        if ((nx - cx_s) ** 2 + (ny - cy_s) ** 2) ** 0.5 <= 2.5:
                            nx, ny = cx_s, cy_s
                            self._ac_moved_away = False
                            self._ac_active = False
                            self._ac_still_since = None
                            self._ac_spike_since = None
                            # Silently align rest gravity pitch to current comfortable resting hand angle
                            gb_r = self.last_g_body
                            self.hyb_ptr.set_grav_rest(float(gb_r[0]), float(gb_r[1]), float(gb_r[2]))
                        out["x"], out["y"] = nx, ny
                        out["sim_x"] = nx / max(1.0, float(sw_s - 1))
                        out["sim_y"] = ny / max(1.0, float(sh_s - 1))
                        self.lin_ptr.pos_x, self.lin_ptr.pos_y = nx, ny
                        self.hyb_ptr.pos_x, self.hyb_ptr.pos_y = nx, ny
                else:
                    self._ac_still_since = None
                    self._ac_spike_since = None
                    self._ac_active = False

                self.engine.last_output["sim_x"] = out["sim_x"]
                self.engine.last_output["sim_y"] = out["sim_y"]
                self.engine.last_output["dx"] = out["dx"]
                self.engine.last_output["dy"] = out["dy"]
                self.engine.last_output["rate_x"] = out["rate_x"]
                self.engine.last_output["rate_y"] = out["rate_y"]
                self.engine.last_output["roll_rate"] = 0.0
                self.engine.last_output["eff_pitch"] = out["rate_y"]
                if not bool(self.engine.cfg.get("interp_120hz", True)):
                    self.lin_ptr.display_x = out["x"]
                    self.lin_ptr.display_y = out["y"]
                    self.hyb_ptr.display_x = out["x"]
                    self.hyb_ptr.display_y = out["y"]
                    if self.engine.cfg.get("os_mouse", True) and self.abs_ptr is not None:
                        self.abs_ptr.move_to(int(round(out["x"])), int(round(out["y"])))
                return

            # STAGE 2 — UP & DOWN ONLY (EV_ABS, X locked at center)
            if int(self.engine.cfg.get("stage", 2)) == 2:
                if self.ud_cal.active:
                    ures = self.ud_cal.push(now, (gx_d, gy_d, gz_d), self.last_g_body)
                    if ures and ures.get("ok"):
                        self.vert.set_func_cal(ures)
                        self.hand_map["R"] = ures["R"]
                        self.hand_map["func_cal"] = ures
                        save_hand_map(HAND_MAP_PATH, self.hand_map)
                        self.pose.set_hand_map(self.hand_map)
                        # Preserve user's chosen vertical speed (never reset px_per_deg_y!)
                        self.rel_y.reset(1.0)
                        self.vert.target_y = self.rel_y.pos_px
                        self.engine.update_cfg({"sign_y": 1, "rest_y_bottom": True})
                        save_cfg(self.engine.cfg)
                    return
                sw = int(self.hand_map.get("screen_w", 1366))
                cx = sw // 2
                # Commercial relative gyro-rate mode (Mudra Link / LG Magic model) over EV_ABS:
                # Zero floor bug, zero strap-slip bug, zero posture shift bug!
                if "R" in self.hand_map and len(self.hand_map["R"]) == 3:
                    ry = self.hand_map["R"][1]
                    rate_y = ry[0] * gx_d + ry[1] * gy_d + ry[2] * gz_d
                else:
                    p_axis = int(self.hand_map.get("pitch_axis", 1))
                    rate_y = (gx_d, gy_d, gz_d)[p_axis] * float(self.hand_map.get("pitch_sign", 1))
                # Screen Y increases DOWN; flip sign so natural UP moves toward y=0
                cal_range = float((self.hand_map.get("func_cal") or {}).get("range_deg", 0.0))
                pos_y, dy_px, filt_rate = self.rel_y.step(
                    rate_dps=-rate_y,
                    dt_s=dt_s,
                    px_per_deg=float(self.engine.cfg.get("px_per_deg_y", 100.0)),
                    sign=int(self.engine.cfg.get("sign_y", 1)),
                    stationary=bool(telem.get("zupt_active")),
                    range_deg=cal_range,
                )
                self.vert.target_y = pos_y
                self.last_pose["pitch"] = round(filt_rate, 1)
                self.engine.last_output["sim_y"] = self.rel_y.pos_norm()
                self.engine.last_output["dy"] = dy_px
                self.engine.last_output["eff_pitch"] = round(filt_rate, 1)
                self.engine.last_output["dx"] = 0
                if not bool(self.engine.cfg.get("interp_120hz", True)):
                    self.vert.display_y = pos_y
                    if self.engine.cfg.get("os_mouse", True) and self.abs_ptr is not None:
                        self.abs_ptr.move_to(cx, int(round(pos_y)))
                return

            # TRUE ABSOLUTE MODE (EV_ABS): send exact pixel X straight to kernel uinput.
            # Includes hands-free EDGE-CLAMP AUTO-RECENTER (like Wii / Switch / LG Magic):
            #   - Stopping on a button keeps the cursor dead-still (never jumps away).
            #   - Turning past LEFT or RIGHT screen edge shifts yaw_offset so your
            #     natural hand rest position self-centers automatically with NO button.
            if self.engine.cfg.get("control_mode", "angle") == "angle":
                sw = float(self.hand_map.get("screen_w", 1366))
                half_w = sw / 2.0
                base_ml = max(8.0, float(self.hand_map.get("max_left_deg", 24.0)))
                base_mr = max(8.0, float(self.hand_map.get("max_right_deg", 18.0)))
                rec_spd = max(10.0, float(self.hand_map.get("rec_px_per_deg", sw / (base_ml + base_mr))))
                cur_spd = max(10.0, float(self.engine.cfg.get("px_per_deg", rec_spd)))
                range_scale = rec_spd / cur_spd
                ml = max(6.0, min(60.0, base_ml * range_scale))
                mr = max(6.0, min(60.0, base_mr * range_scale))
                raw_yaw = float(self.last_pose.get("yaw", 0.0))
                yaw_deg = raw_yaw - self.yaw_offset
                if yaw_deg < -ml:
                    self.yaw_offset = raw_yaw + ml
                    yaw_deg = -ml
                elif yaw_deg > mr:
                    self.yaw_offset = raw_yaw - mr
                    yaw_deg = mr
                self.last_pose["yaw"] = round(yaw_deg, 1)
                if abs(yaw_deg) < 0.8:
                    raw_target_x = half_w
                elif yaw_deg < 0:
                    raw_target_x = half_w + (yaw_deg / ml) * half_w
                else:
                    raw_target_x = half_w + (yaw_deg / mr) * half_w
                filt_x = self.angle_filter.filter(raw_target_x, dt_s)
                dx_abs = int(round(filt_x - self.target_x))
                self.target_x = filt_x
                self.engine.sim_x = max(0.0, min(1.0, filt_x / max(1.0, sw)))
                self.engine.last_output["sim_x"] = self.engine.sim_x
                self.engine.last_output["dx"] = dx_abs
                if not bool(self.engine.cfg.get("interp_120hz", True)):
                    self.display_x = filt_x
                    if self.engine.cfg.get("os_mouse", True) and self.abs_ptr is not None:
                        self.abs_ptr.move_to(int(round(filt_x)))
                return

        # Persist recommended sign when guided axis verification succeeds
        vr = telem.get("axis_verify", {}).get("result")
        if vr is not None and vr is not self.last_verify_result:
            self.last_verify_result = vr
            if vr.get("ok"):
                save_cfg(self.engine.cfg)

        if dx_int != 0 and self.engine.cfg.get("os_mouse", True) and self.mouse is not None:
            dt_s = max(0.008, telem.get("dt_ms", 30.0) / 1000.0)
            imm = self.pacer.push(dx_int, dt_s)
            if imm != 0:
                self.mouse.move_x(imm)
        elif telem.get("zupt_active"):
            self.pacer.reset()

    async def pacer_loop(self) -> None:
        last_t = time.monotonic()
        tick_s = self.pacer.tick_s
        while True:
            await asyncio.sleep(tick_s)
            now = time.monotonic()
            dt_s = max(0.002, min(0.05, now - last_t))
            last_t = now
            connected = bool(self.engine.last_output.get("connected"))
            if not connected or self.mapper.active or self.ud_cal.active or self.s3_cal.active:
                continue
            if int(self.engine.cfg.get("stage", 2)) == 3:
                if self.engine.cfg.get("interp_120hz", True) and self.engine.cfg.get("os_mouse", True) and not (
                    self.intent_dec.frozen
                    or self.intent_dec.handshake_mode
                    or self.intent_dec._hs_enter_since is not None
                    or self.intent_dec._voice_since is not None
                    or self._voice_gesture_active
                    or now < self._voice_settle_until
                ):
                    pt = self.hyb_ptr.glide(dt_s, deadband_px=0.5)
                    if pt is not None and self.abs_ptr is not None:
                        self.abs_ptr.move_to(pt[0], pt[1])
                continue
            if int(self.engine.cfg.get("stage", 2)) == 2:
                if self.engine.cfg.get("interp_120hz", True) and self.engine.cfg.get("os_mouse", True):
                    gy = self.vert.glide(dt_s, deadband_px=2.0)
                    if gy is not None and self.abs_ptr is not None:
                        cx = int(self.hand_map.get("screen_w", 1366)) // 2
                        self.abs_ptr.move_to(cx, gy)
                continue
            if self.engine.cfg.get("control_mode", "angle") == "angle":
                if self.engine.cfg.get("interp_120hz", True) and self.engine.cfg.get("os_mouse", True):
                    # Smooth exponential glide at 120 Hz + 3 px tremor deadband (zero shiver)
                    err = self.target_x - self.display_x
                    if abs(err) < 3.0:
                        continue
                    alpha = min(1.0, dt_s / 0.025)
                    self.display_x += err * alpha
                    if abs(self.target_x - self.display_x) < 1.5:
                        self.display_x = self.target_x
                    if self.abs_ptr is not None:
                        self.abs_ptr.move_to(int(round(self.display_x)))
                continue
            stop_now = bool(self.engine.last_output.get("zupt_active"))
            step = self.pacer.tick(dt_s, stop_now=stop_now)
            if step != 0 and self.engine.cfg.get("os_mouse", True) and self.mouse is not None:
                self.mouse.move_x(step)

    def _current_telemetry(self) -> dict:
        payload = dict(self.engine.last_output)
        payload["libinput"] = self.libinput
        payload["cfg"] = dict(self.engine.cfg)
        payload["pose"] = dict(self.last_pose)
        payload["hand_map"] = dict(self.hand_map)
        payload["mapper"] = self.mapper.state()
        payload["ud_cal"] = self.ud_cal.state()
        payload["s3_cal"] = self.s3_cal.state()
        payload["decoder_ready"] = self.lin_ptr.M_px is not None
        payload["battery_pct"] = self.battery_pct
        payload["motion_filter"] = self.motion_filter
        payload["vqf_available"] = vqf_available()
        payload["pointer_ai"] = self.hyb_ptr.status()
        payload["intent"] = self.intent_dec.status()
        payload["voice"] = self.voice.status()
        payload["snap"] = self.snapper.status()
        ac_prog = 0.0
        if self.auto_center_enabled and self._ac_still_since is not None and self._ac_moved_away:
            ac_prog = max(0.0, min(1.0, (time.monotonic() - self._ac_still_since) / max(0.1, self.auto_center_delay_s)))
        payload["auto_center"] = {
            "enabled": self.auto_center_enabled,
            "silent_rezero": self.silent_rezero_enabled,
            "delay_s": round(self.auto_center_delay_s, 2),
            "skip_hover": self.auto_center_skip_hover,
            "active": self._ac_active,
            "progress": round(ac_prog, 2),
        }
        cf = self.last_canon_frame or {}
        payload["frontend"] = {
            "cal_state": self.frontend.cal_state,
            "canon_ready": self.frontend.canon_ready,
            "canon_used_v_lr": self.frontend.canon_used_v_lr,
            "lr_cal": self.frontend.lr_cal.state(),
            "yaw_u": round(float(cf.get("yaw_u", 0.0)), 1),
            "pitch_u": round(float(cf.get("pitch_u", 0.0)), 1),
            "roll_u": round(float(cf.get("roll_u", 0.0)), 1),
            "gyro_mag": round(float(cf.get("gyro_mag", 0.0)), 1),
            "peak_jerk": round(float(cf.get("peak_jerk", 0.0)), 1),
        }
        payload["recorder"] = self.recorder.status()
        return payload

    def _apply_saved_prefs(self) -> None:
        p = load_user_prefs()
        if not p:
            return
        if "auto_active_enabled" in p:
            self.auto_active_enabled = bool(p["auto_active_enabled"])
        if "auto_center_enabled" in p:
            self.auto_center_enabled = bool(p["auto_center_enabled"])
        if "auto_center_delay_s" in p:
            self.auto_center_delay_s = max(0.5, min(4.0, float(p["auto_center_delay_s"])))
        if "auto_center_skip_hover" in p:
            self.auto_center_skip_hover = bool(p["auto_center_skip_hover"])
        if "grav_y_enabled" in p:
            self.hyb_ptr.set_grav_y(bool(p["grav_y_enabled"]))
        if "snap_enabled" in p:
            self.snapper.set_config(enabled=bool(p["snap_enabled"]))
        if "fire_thr" in p:
            self.intent_dec.fire_thr = max(0.45, min(0.99, float(p["fire_thr"])))
        if "roll_enter_deg" in p:
            re_d = max(30.0, min(75.0, float(p["roll_enter_deg"])))
            self.intent_dec.roll_enter_deg = re_d
            self.intent_dec.roll_exit_deg = max(20.0, re_d - 15.0)
        if "voice_lift_deg" in p:
            self.intent_dec.voice_lift_deg = max(30.0, min(70.0, float(p["voice_lift_deg"])))
        if "motion_filter" in p:
            self.set_motion_filter(str(p["motion_filter"]), save=False)
        lb = p.get("last_good_bias")
        if isinstance(lb, list) and len(lb) == 3:
            try:
                vals = [float(x) for x in lb]
                if all(abs(x) < 10.0 for x in vals):
                    self._last_good_bias = vals
            except Exception:
                pass

    def set_motion_filter(self, kind: str, save: bool = True) -> str:
        name = "vqf" if str(kind or "").strip().lower() == "vqf" and vqf_available() else "madgwick"
        self.motion_filter = name
        raw_gb = getattr(self, "last_g_body", None)
        gb = raw_gb if raw_gb and len(raw_gb) == 3 else [0.0, 0.0, 1.0]
        eng_t = create_gravity_tracker(name, beta=0.08)
        fr_t = create_gravity_tracker(name, beta=0.08)
        eng_t.init_from_accel(float(gb[0]), float(gb[1]), float(gb[2]))
        fr_t.init_from_accel(float(gb[0]), float(gb[1]), float(gb[2]))
        self.engine.tracker = eng_t
        self.frontend.tracker = fr_t
        if save:
            self._save_prefs()
        return name

    def reset_best_settings(self) -> dict:
        p = BEST_WORKING_PREFS
        self.auto_active_enabled = bool(p["auto_active_enabled"])
        self.auto_center_enabled = bool(p["auto_center_enabled"])
        self.auto_center_delay_s = float(p["auto_center_delay_s"])
        self.auto_center_skip_hover = bool(p["auto_center_skip_hover"])
        self.hyb_ptr.set_grav_y(bool(p["grav_y_enabled"]))
        self.snapper.set_config(enabled=bool(p["snap_enabled"]))
        self.intent_dec.fire_thr = float(p["fire_thr"])
        re_d = float(p["roll_enter_deg"])
        self.intent_dec.roll_enter_deg = re_d
        self.intent_dec.roll_exit_deg = max(20.0, re_d - 15.0)
        self.intent_dec.voice_lift_deg = float(p["voice_lift_deg"])
        self.set_motion_filter(str(p["motion_filter"]), save=False)

        # Reset ALL calibration data (hand_map.json + in-memory decoder, pose, bias)
        sw = int(self.hand_map.get("screen_w", 1366))
        sh = int(self.hand_map.get("screen_h", 768))
        fresh_hm = dict(DEFAULT_HAND_MAP)
        fresh_hm["screen_w"] = sw
        fresh_hm["screen_h"] = sh
        fresh_hm["s3_sign_x"] = 1
        fresh_hm["s3_sign_y"] = 1
        self.hand_map = fresh_hm
        save_hand_map(HAND_MAP_PATH, self.hand_map)
        self.lin_ptr.M_px = None
        self.lin_ptr.reset(0.5, 0.5)
        self.s3_cal.cancel()
        self.s3_cal.result = None
        self.s3_cal.strokes = {}
        self.ud_cal.cancel()
        self.mapper.cancel()
        if hasattr(self.vert, "func_cal"):
            self.vert.func_cal = None
        self.vert.reset()
        self._last_good_bias = None
        self._apply_hand_map_gains()
        self.frontend.reset()
        self.pacer.reset()
        self.engine.center_dot()

        # Reset Voice toggles to default while preserving the saved Groq API key
        voice_st = self.voice.update_config({"auto_paste": True, "cleanup_enabled": True})

        # Preserve Launch at login so resetting calibration/tuning never breaks background auto-connect
        as_dir = os.path.join(os.path.expanduser("~"), ".config", "autostart")
        as_on = os.path.exists(os.path.join(as_dir, "null01.desktop")) or os.path.exists(os.path.join(as_dir, "daktil.desktop"))

        # Restore neutral engine gains while keeping current os_mouse active/paused state
        cur_os = bool(self.engine.cfg.get("os_mouse", False))
        new_cfg = dict(DEFAULT_STAGE1_CFG)
        new_cfg["stage"] = 3
        new_cfg["os_mouse"] = cur_os
        self.engine.cfg.update(new_cfg)
        save_cfg(self.engine.cfg)
        self._save_prefs()
        return {
            "ok": True,
            "prefs": {**p, "motion_filter": self.motion_filter},
            "s3_sign_x": 1,
            "s3_sign_y": 1,
            "autostart": as_on,
            "calibration_reset": True,
            "voice": voice_st,
        }

    def _save_prefs(self) -> None:
        save_user_prefs({
            "auto_active_enabled": bool(self.auto_active_enabled),
            "auto_center_enabled": bool(self.auto_center_enabled),
            "auto_center_delay_s": round(float(self.auto_center_delay_s), 2),
            "auto_center_skip_hover": bool(self.auto_center_skip_hover),
            "grav_y_enabled": bool(self.hyb_ptr.grav_y_enabled),
            "snap_enabled": bool(self.snapper.enabled),
            "fire_thr": round(float(self.intent_dec.fire_thr), 2),
            "roll_enter_deg": round(float(self.intent_dec.roll_enter_deg), 1),
            "voice_lift_deg": round(float(self.intent_dec.voice_lift_deg), 1),
            "motion_filter": self.motion_filter,
            "last_good_bias": [round(x, 4) for x in self._last_good_bias] if self._last_good_bias else None,
        })

    async def ble_loop(self) -> None:
        state_dir = data_dir()
        dev_cache = resolve_data_file("device.json")

        def _load_last_addr() -> str | None:
            try:
                with open(dev_cache, "r", encoding="utf-8") as f:
                    addr = str(json.load(f).get("address", "")).strip().upper()
                    return addr or None
            except Exception:
                return None

        def _save_last_addr(addr: str) -> None:
            try:
                os.makedirs(state_dir, exist_ok=True)
                with open(dev_cache, "w", encoding="utf-8") as f:
                    json.dump({"address": addr.upper()}, f)
            except Exception:
                pass

        def _find_connected_ring(last_addr: str | None):
            """Return a BlueZ BLEDevice if a bonded v2.9+ HID ring is already OS-connected."""
            try:
                res = subprocess.run(
                    ["bluetoothctl", "devices", "Connected"],
                    capture_output=True, text=True, timeout=1.0,
                )
                if res.returncode != 0:
                    return None
                from bleak.backends.device import BLEDevice

                for line in (res.stdout or "").splitlines():
                    parts = line.split(None, 2)
                    if len(parts) < 2 or parts[0] != "Device":
                        continue
                    addr = parts[1].upper()
                    name = parts[2].strip() if len(parts) >= 3 else ""
                    if (name in ACCEPTED_DEVICE_NAMES) or (last_addr and addr == last_addr):
                        dbus_path = f"/org/bluez/hci0/dev_{addr.replace(':', '_')}"
                        return BLEDevice(addr, name or DEVICE_NAME, details={"path": dbus_path, "props": {}})
            except Exception:
                pass
            return None

        bt_ver_cache: list[int | None] = [None]

        def _bt_is_v5_plus() -> bool:
            """Return True if local BlueZ adapter reports Bluetooth 5.0+ (HCI version >= 0x09)."""
            if bt_ver_cache[0] is not None:
                return bt_ver_cache[0] >= 9
            ver = 0
            try:
                res = subprocess.run(
                    ["bluetoothctl", "show"],
                    capture_output=True, text=True, timeout=1.0,
                )
                for line in (res.stdout or "").splitlines():
                    s = line.strip()
                    if s.startswith("Version:"):
                        # Example: "Version: 0x08 (8)" or "Version: 0x0c (12)"
                        tok = s.split()[1]
                        ver = int(tok, 16) if tok.startswith("0x") else int(tok)
                        break
            except Exception:
                ver = 0
            bt_ver_cache[0] = ver
            return ver >= 9

        def _has_other_bt_connected(ignore_addr: str | None) -> bool:
            """Return True if another Bluetooth device (e.g. A2DP earbuds) is connected."""
            try:
                res = subprocess.run(
                    ["bluetoothctl", "devices", "Connected"],
                    capture_output=True, text=True, timeout=1.0,
                )
                if res.returncode != 0:
                    return False
                ign = (ignore_addr or "").upper()
                for line in (res.stdout or "").splitlines():
                    parts = line.split()
                    if len(parts) >= 2 and parts[0] == "Device":
                        if not ign or parts[1].upper() != ign:
                            return True
            except Exception:
                pass
            return False

        misses = 0
        while True:
            try:
                last_addr = _load_last_addr()
                # Fast path: attach immediately if the bonded HID ring is already OS-connected
                dev = _find_connected_ring(last_addr)
                if dev is None:
                    self.engine.on_disconnect(f"Scanning for '{DEVICE_NAME}'...")
                    found_ev = asyncio.Event()
                    found_dev = {"dev": None}

                    def _on_adv(d, _ad) -> None:
                        if found_ev.is_set():
                            return
                        if (d.name in ACCEPTED_DEVICE_NAMES) or (last_addr and d.address.upper() == last_addr):
                            found_dev["dev"] = d
                            found_ev.set()

                    # Listen almost continuously when no earbuds/other BT devices are connected so
                    # wake-to-active feels instant; on BT 5.0+ keep a snappy earbud-safe cycle,
                    # and throttle more gently only on older BT 4.x shared-radio adapters.
                    earbuds_on = misses >= 2 and _has_other_bt_connected(last_addr)
                    if earbuds_on:
                        scan_s, pause_s = (2.5, 1.0) if _bt_is_v5_plus() else (2.5, 4.0)
                    else:
                        scan_s, pause_s = 6.0, 0.2

                    # Event-driven BlueZ scan: wakes the exact millisecond an adv packet arrives
                    async with BleakScanner(detection_callback=_on_adv):
                        try:
                            await asyncio.wait_for(found_ev.wait(), timeout=scan_s)
                        except asyncio.TimeoutError:
                            pass

                    dev = found_dev["dev"]
                    if not dev:
                        misses += 1
                        msg = (
                            "Ring off — waiting quietly (earbud-safe scan)"
                            if earbuds_on
                            else "Ring off — fast listening for wake..."
                        )
                        self.engine.on_disconnect(msg)
                        await asyncio.sleep(pause_s)
                        continue

                misses = 0
                # Scanner is cleanly stopped before connect (avoids BlueZ scan+connect stall)
                self.engine.on_disconnect(f"Connecting to {dev.address}...")
                disc_ev = asyncio.Event()

                def _on_disc(_client) -> None:
                    disc_ev.set()

                async with BleakClient(dev, disconnected_callback=_on_disc, timeout=8.0) as client:
                    _save_last_addr(dev.address)
                    self.ud_cal.cancel()
                    self.s3_cal.cancel()
                    self.mapper.cancel()
                    if self.auto_active_enabled and self._last_good_bias is not None and int(self.engine.cfg.get("stage", 2)) == 3:
                        # Instant Active on wake: reuse known ring resting bias & let runtime ZUPT fine-tune!
                        self.engine.bias = list(self._last_good_bias)
                        self.engine.cal_state = "locked"
                        self.engine.status_msg = "Instant Active (live bias tracking)"
                        self.engine.zupt.reset()
                        self.frontend.bias = list(self._last_good_bias)
                        self.frontend.cal_state = "locked"
                        self.frontend.zupt.reset()
                        self._was_locked = False
                        self._auto_active_pending = False
                        self.engine.update_cfg({"os_mouse": True})
                        print(f"[AUTO-ACTIVE] Instant wake (bias={self._last_good_bias})", flush=True)
                    else:
                        self.engine.start_rezero()
                        self.frontend.reset()
                        self._was_locked = False
                        self._auto_active_pending = bool(self.auto_active_enabled)
                    self._ble_client = client
                    self._ble_loop_ref = asyncio.get_running_loop()
                    self._audio_char_ready = False
                    await client.start_notify(IMU_UUID, self.on_packet)
                    # Claim Companion mode on v2.9+ dual-mode BLE HID firmware (no-op on v2.8.x)
                    try:
                        await client.write_gatt_char(CTRL_UUID, bytes([0x06]), response=False)
                    except Exception:
                        pass
                    try:
                        raw_b = await client.read_gatt_char(BAT_UUID)
                        if raw_b:
                            self.battery_pct = int(raw_b[0])
                    except Exception:
                        pass

                    # Subscribe to Firmware v2.5 on-ring PDM microphone (IMA-ADPCM 64 kbps) if present
                    def _on_audio(_sender, raw_data: bytearray) -> None:
                        _seq, pcm = decode_audio_packet(bytes(raw_data))
                        if pcm:
                            self.voice.push_ring_pcm(pcm)

                    def _send_ring_ctrl(cmd_byte: int) -> None:
                        cl = self._ble_client
                        lp = self._ble_loop_ref
                        if cl is None or lp is None or not cl.is_connected:
                            print(f"[RING CTRL] skipped 0x{cmd_byte:02x} (not connected)", flush=True)
                            return
                        fut = asyncio.run_coroutine_threadsafe(
                            cl.write_gatt_char(CTRL_UUID, bytes([cmd_byte]), response=False), lp
                        )
                        def _chk(f):
                            try:
                                f.result()
                            except Exception as e:
                                print(f"[RING CTRL ERR] cmd=0x{cmd_byte:02x}: {e}", flush=True)
                        fut.add_done_callback(_chk)

                    try:
                        await client.start_notify(AUDIO_UUID, _on_audio)
                        self._audio_char_ready = True
                        self.voice.set_ring_mic_hooks(
                            True,
                            start_cb=lambda: _send_ring_ctrl(0x02),
                            stop_cb=lambda: _send_ring_ctrl(0x00),
                        )
                        print("[RING MIC] v2.5 PDM audio characteristic ready (ring_pdm active!)", flush=True)
                    except Exception as _aex:
                        self._audio_char_ready = False
                        self.voice.set_ring_mic_hooks(False, None, None)
                        print(f"[RING MIC] unavailable (falling back to host mic): {_aex}", flush=True)

                    # Sleep on disconnect event, waking every 15s only to refresh battery %
                    while client.is_connected and not disc_ev.is_set():
                        try:
                            await asyncio.wait_for(disc_ev.wait(), timeout=15.0)
                        except asyncio.TimeoutError:
                            if client.is_connected:
                                try:
                                    raw_b = await client.read_gatt_char(BAT_UUID)
                                    if raw_b:
                                        self.battery_pct = int(raw_b[0])
                                except Exception:
                                    pass
            except Exception as ex:
                self.engine.on_disconnect(f"BLE retry: {ex}")
                await asyncio.sleep(0.45)
            finally:
                # Always reset transient gesture/mic/mouse state on ANY disconnect or error
                self._audio_char_ready = False
                self._ble_client = None
                self._prev_scroll_mode = False
                self._hs_scroll_lock_until = 0.0
                if self._voice_gesture_active:
                    self.voice.cancel()
                self._voice_gesture_active = False
                self._voice_drop_since = None
                self.intent_dec.reset_transient()
                self.voice.set_ring_mic_hooks(False, None, None)
                if self.engine.cfg.get("os_mouse"):
                    self.engine.update_cfg({"os_mouse": False})
                if self.engine.last_output.get("connected"):
                    self.engine.on_disconnect("Disconnected — reconnecting...")
                await asyncio.sleep(0.15)

    @staticmethod
    async def _send_json(writer: asyncio.StreamWriter, obj: dict, status: str = "200 OK") -> None:
        payload = json.dumps(obj).encode("utf-8")
        writer.write(
            f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode("utf-8")
            + payload
        )
        await writer.drain()
        writer.close()

    async def handle_http(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            req_line = await asyncio.wait_for(reader.readline(), timeout=5.0)
            if not req_line:
                writer.close()
                return
            parts = req_line.decode("utf-8", errors="ignore").strip().split(" ")
            if len(parts) < 2:
                writer.close()
                return
            method, path = parts[0], parts[1].split("?", 1)[0]
            headers = {}
            while True:
                line = await reader.readline()
                if not line or line in (b"\r\n", b"\n"):
                    break
                k, _, v = line.decode("utf-8", errors="ignore").partition(":")
                headers[k.strip().lower()] = v.strip()

            host_hdr = headers.get("host", "").lower()
            if host_hdr and host_hdr not in ALLOWED_HOSTS:
                await self._send_json(writer, {"ok": False, "error": "Forbidden host"}, status="403 Forbidden")
                return
            origin_hdr = headers.get("origin", "").lower()
            fetch_site = headers.get("sec-fetch-site", "").lower()
            if method not in ("GET", "HEAD", "OPTIONS"):
                if (origin_hdr and origin_hdr not in ALLOWED_ORIGINS) or fetch_site == "cross-site":
                    await self._send_json(writer, {"ok": False, "error": "Cross-origin request rejected"}, status="403 Forbidden")
                    return

            body = b""
            cl = int(headers.get("content-length", "0") or 0)
            if cl < 0 or cl > MAX_HTTP_BODY_BYTES:
                await self._send_json(writer, {"ok": False, "error": "Payload too large"}, status="413 Payload Too Large")
                return
            if cl > 0:
                body = await reader.readexactly(cl)

            if path in STATIC_ROUTES:
                rel_file, ctype = STATIC_ROUTES[path]
                fpath = os.path.normpath(os.path.join(PAGES_DIR, rel_file))
                with open(fpath, "rb") as f:
                    data_bytes = f.read()
                writer.write(
                    f"HTTP/1.1 200 OK\r\nContent-Type: {ctype}\r\n".encode("utf-8")
                    + b"Cache-Control: no-store, max-age=0\r\n"
                    + f"Content-Length: {len(data_bytes)}\r\nConnection: close\r\n\r\n".encode("utf-8")
                    + data_bytes
                )
                await writer.drain()
                writer.close()
                return

            if path == "/api/state":
                await self._send_json(
                    writer,
                    {"telemetry": self._current_telemetry(), "cfg": dict(self.cfg), "libinput": self.libinput},
                )
                return

            if path == "/api/config" and method == "POST":
                upd = json.loads(body.decode("utf-8"))
                cfg = self.engine.update_cfg(upd)
                if "px_per_deg" in upd:
                    self._apply_hand_map_gains(base_speed=float(cfg["px_per_deg"]))
                self.pacer.enabled = bool(cfg.get("interp_120hz", True))
                if not self.pacer.enabled:
                    self.pacer.reset()
                save_cfg(cfg)
                await self._send_json(writer, {"ok": True, "cfg": cfg})
                return

            if path == "/api/rezero" and method == "POST":
                self.pacer.reset()
                self.mapper.cancel()
                self.ud_cal.cancel()
                self.s3_cal.cancel()
                self.pose.restart()
                self.engine.start_rezero()
                self.frontend.reset()
                self.engine.center_dot()
                await self._send_json(writer, {"ok": True})
                return

            if path == "/api/center" and method == "POST":
                self.pacer.reset()
                self.pose.reset_pose()
                self.angle_filter.reset()
                sw = int(self.hand_map.get("screen_w", 1366))
                sh = int(self.hand_map.get("screen_h", 768))
                self.vert.reset()
                self.rel_y.reset(0.5)
                self.s3.reset(0.5, 0.5)
                self.hyb_ptr.reset(0.5, 0.5)
                gb_c = self.last_g_body
                self.hyb_ptr.set_grav_rest(float(gb_c[0]), float(gb_c[1]), float(gb_c[2]))
                self.intent_dec.set_rest_gravity(float(gb_c[0]), float(gb_c[1]), float(gb_c[2]))
                self._ac_still_since = None
                self._ac_moved_away = False
                self._ac_active = False
                self.yaw_offset = 0.0
                mid = float(sw) / 2.0
                self.tracked_x = mid
                self.target_x = mid
                self.display_x = mid
                self.engine.center_dot()
                self.engine.last_output["sim_y"] = 0.5
                if self.engine.cfg.get("os_mouse", True):
                    if int(self.engine.cfg.get("stage", 2)) in (2, 3) and self.abs_ptr is not None:
                        self.abs_ptr.move_to(sw // 2, sh // 2)
                    elif self.engine.cfg.get("control_mode", "angle") == "angle" and self.abs_ptr is not None:
                        self.abs_ptr.center_x()
                    elif self.mouse is not None:
                        self.mouse.center_x(sw)
                await self._send_json(writer, {"ok": True})
                return

            if path == "/api/map-s3" and method == "POST":
                self.pacer.reset()
                if self.engine.cal_state != "locked":
                    await self._send_json(writer, {"ok": False, "error": "Hold still for a second, then try again."})
                    return
                self.s3_cal.start(time.monotonic())
                await self._send_json(writer, {"ok": True, "s3_cal": self.s3_cal.state()})
                return

            if path == "/api/map-s3/cancel" and method == "POST":
                self.s3_cal.cancel()
                await self._send_json(writer, {"ok": True, "s3_cal": self.s3_cal.state()})
                return

            if path == "/api/flip-s3-x" and method == "POST":
                self.hand_map["s3_sign_x"] = -int(self.hand_map.get("s3_sign_x", 1))
                save_hand_map(HAND_MAP_PATH, self.hand_map)
                await self._send_json(writer, {"ok": True, "s3_sign_x": self.hand_map["s3_sign_x"]})
                return

            if path == "/api/flip-s3-y" and method == "POST":
                self.hand_map["s3_sign_y"] = -int(self.hand_map.get("s3_sign_y", 1))
                save_hand_map(HAND_MAP_PATH, self.hand_map)
                await self._send_json(writer, {"ok": True, "s3_sign_y": self.hand_map["s3_sign_y"]})
                return

            if path == "/api/reset-settings" and method == "POST":
                res = self.reset_best_settings()
                await self._send_json(writer, res)
                return

            if path == "/api/map-ud" and method == "POST":
                self.pacer.reset()
                if self.engine.cal_state != "locked":
                    await self._send_json(writer, {"ok": False, "error": "Hold still to lock zero first"})
                    return
                self.ud_cal.start(time.monotonic(), self.last_g_body)
                await self._send_json(writer, {"ok": True, "ud_cal": self.ud_cal.state()})
                return

            if path == "/api/map-hand" and method == "POST":
                self.pacer.reset()
                self.mapper.start(time.monotonic())
                await self._send_json(writer, {"ok": True, "mapper": self.mapper.state()})
                return

            if path == "/api/cancel-map" and method == "POST":
                self.mapper.cancel()
                self.ud_cal.cancel()
                self.s3_cal.cancel()
                await self._send_json(writer, {"ok": True})
                return

            if path == "/api/verify-axis" and method == "POST":
                self.engine.start_axis_verify(time.monotonic())
                await self._send_json(writer, {"ok": True, "axis_verify": self.engine.verifier.state()})
                return

            if path == "/api/cancel-verify" and method == "POST":
                self.engine.cancel_axis_verify()
                await self._send_json(writer, {"ok": True})
                return

            if path == "/api/save-benchmark" and method == "POST":
                upd = json.loads(body.decode("utf-8"))
                res = save_benchmark_run(
                    out_dir=BENCH_DIR,
                    tag=str(upd.get("tag", "run")),
                    summary=upd.get("summary") or {},
                    decoder=self.hand_map.get("linear_decoder"),
                    samples=upd.get("samples") or [],
                )
                await self._send_json(writer, res)
                return

            if path == "/api/pointer/mode" and method == "POST":
                upd = json.loads(body.decode("utf-8")) if body else {}
                req_mode = str(upd.get("mode", "linear"))
                active_mode = self.hyb_ptr.set_mode(req_mode)
                await self._send_json(writer, {"ok": True, "pointer_ai": self.hyb_ptr.status(), "mode": active_mode})
                return

            if path == "/api/pointer/reload" and method == "POST":
                ok = self.hyb_ptr.load_onnx(POINTER_ONNX_PATH)
                await self._send_json(writer, {"ok": ok, "pointer_ai": self.hyb_ptr.status()})
                return

            if path == "/api/intent/toggle" and method == "POST":
                upd = json.loads(body.decode("utf-8")) if body else {}
                self.intent_dec.enabled = bool(upd.get("enabled", not self.intent_dec.enabled))
                await self._send_json(writer, {"ok": True, "intent": self.intent_dec.status()})
                return

            if path == "/api/intent/reload" and method == "POST":
                ok = self.intent_dec.load_onnx(INTENT_ONNX_PATH)
                await self._send_json(writer, {"ok": ok, "intent": self.intent_dec.status()})
                return

            if path == "/api/intent/tune" and method == "POST":
                upd = json.loads(body.decode("utf-8")) if body else {}
                if "fire_thr" in upd:
                    self.intent_dec.fire_thr = max(0.45, min(0.99, float(upd["fire_thr"])))
                if "roll_enter_deg" in upd:
                    re_d = max(30.0, min(75.0, float(upd["roll_enter_deg"])))
                    self.intent_dec.roll_enter_deg = re_d
                    self.intent_dec.roll_exit_deg = max(20.0, re_d - 12.0)
                if "voice_lift_deg" in upd:
                    self.intent_dec.voice_lift_deg = max(30.0, min(70.0, float(upd["voice_lift_deg"])))
                self._save_prefs()
                await self._send_json(writer, {"ok": True, "intent": self.intent_dec.status()})
                return

            if path == "/api/pointer/tune" and method == "POST":
                upd = json.loads(body.decode("utf-8")) if body else {}
                if "fcmin" in upd or "beta" in upd or "zero_floor_dps" in upd:
                    self.hyb_ptr.set_smoother(
                        fcmin=float(upd.get("fcmin", self.hyb_ptr.fx.fcmin)),
                        beta=float(upd.get("beta", self.hyb_ptr.fx.beta)),
                        zero_floor_dps=upd.get("zero_floor_dps"),
                    )
                if "y_gain_mult" in upd:
                    yg = max(0.8, min(3.5, float(upd["y_gain_mult"])))
                    self.lin_ptr.y_gain_mult = yg
                    self.hyb_ptr.y_gain_mult = yg
                if "x_gain_mult" in upd:
                    xg = max(0.5, min(3.0, float(upd["x_gain_mult"])))
                    self.lin_ptr.x_gain_mult = xg
                    self.hyb_ptr.x_gain_mult = xg
                await self._send_json(writer, {"ok": True, "pointer_ai": self.hyb_ptr.status()})
                return

            if path == "/api/pointer/grav-y" and method == "POST":
                upd = json.loads(body.decode("utf-8")) if body else {}
                en = self.hyb_ptr.set_grav_y(bool(upd.get("enabled", not self.hyb_ptr.grav_y_enabled)))
                gb_g = self.last_g_body
                self.hyb_ptr.set_grav_rest(float(gb_g[0]), float(gb_g[1]), float(gb_g[2]))
                self._save_prefs()
                await self._send_json(writer, {"ok": True, "grav_y": en, "pointer_ai": self.hyb_ptr.status()})
                return

            if path == "/api/pointer/filter" and method == "POST":
                upd = json.loads(body.decode("utf-8")) if body else {}
                name = self.set_motion_filter(str(upd.get("filter", "madgwick")), save=True)
                await self._send_json(writer, {"ok": True, "motion_filter": name, "vqf_available": vqf_available()})
                return

            if path == "/api/pointer/auto-center" and method == "POST":
                upd = json.loads(body.decode("utf-8")) if body else {}
                if "enabled" in upd:
                    self.auto_center_enabled = bool(upd["enabled"])
                if "delay_s" in upd:
                    self.auto_center_delay_s = max(0.5, min(4.0, float(upd["delay_s"])))
                if "skip_hover" in upd:
                    self.auto_center_skip_hover = bool(upd["skip_hover"])
                if not self.auto_center_enabled:
                    self._ac_active = False
                    self._ac_still_since = None
                self._save_prefs()
                await self._send_json(writer, {
                    "ok": True,
                    "auto_center": {
                        "enabled": self.auto_center_enabled,
                        "delay_s": round(self.auto_center_delay_s, 2),
                        "skip_hover": self.auto_center_skip_hover,
                        "active": self._ac_active,
                    },
                })
                return

            if path == "/api/snap" and method == "POST":
                upd = json.loads(body.decode("utf-8")) if body else {}
                st = self.snapper.set_config(
                    enabled=upd.get("enabled"),
                    radius_px=upd.get("radius_px"),
                    pull_enabled=upd.get("pull_enabled"),
                    honey_enabled=upd.get("honey_enabled"),
                )
                self._save_prefs()
                await self._send_json(writer, {"ok": True, "snap": st})
                return

            if path == "/api/frontend/lr-stroke" and method == "POST":
                if self.engine.cal_state == "locked" and self.frontend.cal_state != "locked":
                    self.frontend.bias = list(self.engine.bias)
                    self.frontend.tracker.q = list(self.engine.tracker.q)
                    self.frontend.cal_state = "locked"
                if self.frontend.cal_state != "locked":
                    await self._send_json(writer, {"ok": False, "error": "Hold finger still for 1.0 s first"})
                    return
                self.frontend.start_lr_stroke()
                await self._send_json(writer, {"ok": True, "lr_cal": self.frontend.lr_cal.state()})
                return

            if path == "/api/frontend/reset" and method == "POST":
                self.frontend.reset()
                await self._send_json(writer, {"ok": True})
                return

            if path == "/api/dataset/sessions":
                await self._send_json(writer, {"ok": True, "sessions": list_recorded_sessions(DATASETS_DIR)})
                return

            if path == "/api/dataset/start" and method == "POST":
                upd = json.loads(body.decode("utf-8")) if body else {}
                st = self.recorder.start(
                    session_id=str(upd.get("session_id", "s01")),
                    rewear_id=str(upd.get("rewear_id", "r01")),
                    placement=str(upd.get("placement", "index_finger_proximal")),
                    posture=str(upd.get("posture", "seated_upright")),
                    screen_w=int(self.hand_map.get("screen_w", 1366)),
                    screen_h=int(self.hand_map.get("screen_h", 768)),
                    firmware_version=str(upd.get("firmware_version", "v2.3")),
                )
                print(f"[REC START] {st['session_id']} | connected={self.engine.last_output.get('connected')} hz={self.engine.last_output.get('hz')}", flush=True)
                await self._send_json(writer, {"ok": True, "recorder": st})
                return

            if path == "/api/dataset/gt" and method == "POST":
                upd = json.loads(body.decode("utf-8")) if body else {}
                self.recorder.set_ground_truth(
                    target_x=upd.get("target_x"),
                    target_y=upd.get("target_y"),
                    target_vx=upd.get("target_vx"),
                    target_vy=upd.get("target_vy"),
                    drill_type=upd.get("drill_type"),
                    intent_label=upd.get("intent_label"),
                    is_teleport=upd.get("is_teleport"),
                    cursor_x=self.engine.last_output.get("sim_x"),
                    cursor_y=self.engine.last_output.get("sim_y"),
                )
                await self._send_json(writer, {"ok": True})
                return

            if path == "/api/dataset/stop" and method == "POST":
                res = self.recorder.stop_and_save(frontend_meta=self.frontend.metadata())
                print(f"[REC STOP] {self.recorder.session_id} -> {res}", flush=True)
                await self._send_json(writer, res)
                return

            if path == "/api/dataset/cancel" and method == "POST":
                self.recorder.cancel()
                await self._send_json(writer, {"ok": True})
                return

            if path == "/api/libinput" and method == "POST":
                upd = json.loads(body.decode("utf-8"))
                res = set_accel_profile(str(upd.get("accel_profile", "flat")))
                self.libinput = get_libinput_status()
                await self._send_json(writer, {**res, "libinput": self.libinput})
                return

            if path == "/api/voice/status":
                await self._send_json(writer, {"ok": True, "voice": self.voice.status()})
                return

            if path == "/api/voice/config":
                if method == "POST":
                    upd = json.loads(body.decode("utf-8")) if body else {}
                    st = self.voice.update_config(upd)
                    await self._send_json(writer, {"ok": True, "voice": st})
                else:
                    await self._send_json(writer, {"ok": True, "voice": self.voice.status()})
                return

            if path == "/api/voice/toggle" and method == "POST":
                await self._send_json(writer, {"ok": True, "voice": self.voice.toggle()})
                return

            if path == "/api/voice/stop" and method == "POST":
                await self._send_json(writer, {"ok": True, "voice": self.voice.stop()})
                return

            if path == "/api/voice/cancel" and method == "POST":
                await self._send_json(writer, {"ok": True, "voice": self.voice.cancel()})
                return

            if path == "/api/auto-active":
                if method == "POST":
                    upd = json.loads(body.decode("utf-8")) if body else {}
                    self.auto_active_enabled = bool(upd.get("enabled", not self.auto_active_enabled))
                    self._save_prefs()
                await self._send_json(writer, {"ok": True, "enabled": self.auto_active_enabled})
                return

            if path == "/api/autostart":
                as_dir = os.path.join(os.path.expanduser("~"), ".config", "autostart")
                as_file = os.path.join(as_dir, "null01.desktop")
                old_as_file = os.path.join(as_dir, "daktil.desktop")
                if method == "POST":
                    upd = json.loads(body.decode("utf-8")) if body else {}
                    en = bool(upd.get("enabled", not (os.path.exists(as_file) or os.path.exists(old_as_file))))
                    if en:
                        os.makedirs(as_dir, exist_ok=True)
                        launcher = os.path.join(os.path.expanduser("~"), ".local", "bin", "null01")
                        if not os.path.exists(launcher):
                            launcher = os.path.join(os.path.expanduser("~"), ".local", "bin", "daktil")
                        with open(as_file, "w", encoding="utf-8") as f:
                            f.write(
                                "[Desktop Entry]\n"
                                "Type=Application\n"
                                "Name=Null 01\n"
                                "Comment=Smart ring for cursor, clicks, scroll, and dictation on Linux\n"
                                f"Exec={launcher} --tray\n"
                                "Icon=null01\n"
                                "StartupWMClass=null01\n"
                                "Terminal=false\n"
                                "X-GNOME-Autostart-enabled=true\n"
                            )
                        if os.path.exists(old_as_file):
                            os.remove(old_as_file)
                    else:
                        for p in (as_file, old_as_file):
                            if os.path.exists(p):
                                os.remove(p)
                await self._send_json(writer, {"ok": True, "enabled": os.path.exists(as_file) or os.path.exists(old_as_file)})
                return

            if path == "/api/stream":
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                    b"Cache-Control: no-cache\r\nConnection: keep-alive\r\n\r\n"
                )
                await writer.drain()
                try:
                    while True:
                        msg = f"data: {json.dumps(self._current_telemetry())}\n\n".encode("utf-8")
                        writer.write(msg)
                        await writer.drain()
                        await asyncio.sleep(0.033)
                except Exception:
                    pass
                writer.close()
                return

            writer.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            await writer.drain()
            writer.close()
        except Exception as ex:
            print(f"[HTTP ERROR] {ex}", flush=True)
            try:
                writer.close()
            except Exception:
                pass

    async def run(self) -> None:
        self.init_uinput()
        server = await asyncio.start_server(self.handle_http, "127.0.0.1", PORT)
        url = f"http://127.0.0.1:{PORT}"
        print(f"\nNull 01 (Stage {self.engine.cfg.get('stage', 2)}) running at {url}")
        print(f"Screen: {self.hand_map['screen_w']}x{self.hand_map['screen_h']} | Hand mapped: {self.hand_map['mapped']}")
        print(f"Config: {self.cfg}")
        print(f"Ubuntu libinput mouse accel-profile: {self.libinput.get('accel_profile')}")
        print("Press Ctrl+C here to stop.\n", flush=True)
        if self.open_browser:
            try:
                subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                webbrowser.open(url)
        ble_task = asyncio.create_task(self.ble_loop())
        pacer_task = asyncio.create_task(self.pacer_loop())
        try:
            async with server:
                await asyncio.gather(server.serve_forever(), ble_task, pacer_task)
        finally:
            ble_task.cancel()
            pacer_task.cancel()
            self.voice.close()
            if self.mouse is not None:
                self.mouse.close()
            if self.abs_ptr is not None:
                self.abs_ptr.close()


if __name__ == "__main__":
    no_browser = "--no-browser" in sys.argv
    app = StudioApp(open_browser=not no_browser)
    try:
        asyncio.run(app.run())
    except KeyboardInterrupt:
        print("\nNull 01 stopped.")
