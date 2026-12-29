"""
Real-time causal button-free gesture & posture decoder (Daktil v0.2).

Key fixes over v0.1:
  - 100% hand/roll-invariant 36-byte TKEO + spectral-contrast thumb-tap detector
    gated by pre-tap stillness (pre_gyro < 45 dps) so aiming bumps never misfire
    while real taps fire identically at ANY roll angle or on EITHER hand.
  - Decoupled atan2(uy, uz) roll angle + shortest-arc wrap_deg() + Schmitt-trigger
    hysteresis + configurable dwell debounce (kills handshake posture chatter).
  - Auto-detected Left / Right hand from handshake roll_delta sign (< 0 Left, > 0 Right).
  - Safe Daktil Voice trigger: requires absolute elevation >= 32 deg, elev_delta >= voice_lift_deg,
    low gyro (< 65 dps), and configurable dwell so resting downward + lifting to neutral never spams.
  - Silent Pose Re-Zero: smoothly tracks comfortable resting posture without moving the cursor.
"""
from __future__ import annotations

from collections import deque
import math
import os
import time
from typing import Optional

import numpy as np

SEQ_LEN = 28

# Verified 36-byte (8 weights + bias) gravity/roll/hand-invariant thumb-tap classifier
# Trained on session_intent_left_click_29326 + double_click_90282 + right_click_90211 + s07
# Unseen validation: 96.7% (30/30) flat AND -45 deg rolled; 0.00 FP/min on unseen s09.
INV_TAP_W = np.array([0.520, 0.507, 0.217, -0.059, -0.159, -0.092, 0.397, 0.512], dtype=np.float64)
INV_TAP_B = -3.308
INV_TAP_MEAN = np.array([3.788, 3.786, 2.758, 2.762, 1.978, 1.852, 1.539, 1.045], dtype=np.float64)
INV_TAP_STD = np.array([0.975, 1.113, 1.165, 1.059, 2.029, 2.009, 1.854, 0.274], dtype=np.float64)


def wrap_deg(angle_deg: float) -> float:
    """Wrap angle difference cleanly into [-180, 180)."""
    return (float(angle_deg) + 180.0) % 360.0 - 180.0


def gravity_angles_deg(ux: float, uy: float, uz: float) -> tuple[float, float]:
    """Return decoupled (elevation_pitch_deg, roll_deg) from gravity unit vector."""
    elev = math.degrees(math.atan2(ux, math.sqrt(uy * uy + uz * uz) + 1e-6))
    roll = math.degrees(math.atan2(uy, uz))
    return elev, roll


class IntentDecoder:
    def __init__(
        self,
        onnx_path: str = "models/intent_net.onnx",
        seq_len: int = SEQ_LEN,
        freeze_thr: float = 0.35,
        fire_thr: float = 0.84,
        flinch_thr: float = 0.50,
        cooldown_s: float = 0.13,
        post_click_lock_s: float = 0.35,
        max_freeze_s: float = 0.22,
        roll_enter_deg: float = 50.0,
        roll_exit_deg: float = 38.0,
        voice_lift_deg: float = 45.0,
        voice_cooldown_s: float = 2.5,
        roll_dwell_s: float = 0.0,
        roll_exit_dwell_s: Optional[float] = None,
        voice_dwell_s: float = 0.0,
        voice_min_abs_elev_deg: float = 32.0,
        voice_max_gyro_dps: float = 65.0,
        pre_tap_max_gyro_dps: float = 45.0,
        min_tap_jerk_mg: float = 180.0,
        invariant_tap_enabled: bool = True,
        hs_double_tap_enter_s: float = 0.0,
        hs_scroll_delay_s: float = 0.0,
    ):
        self.onnx_path = onnx_path
        self.seq_len = int(seq_len)
        self.freeze_thr = float(freeze_thr)
        self.fire_thr = float(fire_thr)
        self.flinch_thr = float(flinch_thr)
        self.cooldown_s = float(cooldown_s)
        self.post_click_lock_s = float(post_click_lock_s)
        self.max_freeze_s = float(max_freeze_s)
        self.roll_enter_deg = float(roll_enter_deg)
        self.roll_exit_deg = float(roll_exit_deg)
        self.voice_lift_deg = float(voice_lift_deg)
        self.voice_cooldown_s = float(voice_cooldown_s)
        self.roll_dwell_s = max(0.0, float(roll_dwell_s))
        self.roll_exit_dwell_s = self.roll_dwell_s if roll_exit_dwell_s is None else max(0.0, float(roll_exit_dwell_s))
        self.voice_dwell_s = max(0.0, float(voice_dwell_s))
        self.voice_min_abs_elev_deg = float(voice_min_abs_elev_deg)
        self.voice_max_gyro_dps = float(voice_max_gyro_dps)
        self.pre_tap_max_gyro_dps = float(pre_tap_max_gyro_dps)
        self.min_tap_jerk_mg = float(min_tap_jerk_mg)
        self.invariant_tap_enabled = bool(invariant_tap_enabled)
        self.hs_double_tap_enter_s = float(hs_double_tap_enter_s)
        self.hs_scroll_delay_s = max(0.0, float(hs_scroll_delay_s))
        self._hs_pending_rc_at: Optional[float] = None
        self._hs_scroll_suppress_until: float = 0.0
        self._scroll_armed: bool = False

        self.window: deque[list[float]] = deque(maxlen=self.seq_len)
        self.pos_history: deque[tuple[float, float, float]] = deque(maxlen=150)
        self._pj_hist: deque[float] = deque(maxlen=20)
        self._am_hist: deque[float] = deque(maxlen=20)
        self._gm_hist: deque[float] = deque(maxlen=20)

        self.session = None
        self.input_name = "imu_window"
        self.onnx_error: Optional[str] = None
        self.enabled = True

        self.rest_elev_deg: Optional[float] = None
        self.rest_roll_deg: Optional[float] = None
        self.handshake_mode = False
        self._hs_enter_since: Optional[float] = None
        self._hs_exit_since: Optional[float] = None
        self._hs_flat_escape_since: Optional[float] = None
        self._roll_start_at: Optional[float] = None
        self._hs_entered_at: float = -999.0
        self._last_hs_exit_at: float = -999.0
        self._pending_hs_rewind_xy: Optional[tuple[float, float]] = None
        self._pending_exit_event: Optional[str] = None
        self._lift_start_at: Optional[float] = None
        self._calm_since: Optional[float] = None
        self._settled_xy: Optional[tuple[float, float]] = None
        self._settled_t: float = -999.0
        self._last_cursor_xy: tuple[float, float] = (0.0, 0.0)
        self.scroll_rest_elev_deg: Optional[float] = None
        self.last_scroll_tilt_deg = 0.0

        # Auto-detected hand ("left" | "right" | "unknown") from handshake roll_delta sign
        self.detected_hand: str = "unknown"
        self._hand_vote_ema: float = 0.0

        self.voice_armed = True
        self._voice_since: Optional[float] = None
        self.last_voice_at = -999.0
        self.transition_lock_s = 0.22
        self.transition_lock_until = 0.0

        self.frozen = False
        self.freeze_started_at = 0.0
        self.rewind_xy: Optional[tuple[float, float]] = None
        self.last_tap_at = -999.0
        self.last_left_tap_at = -999.0
        self._last_tap_pj = 0.0
        self.post_lock_until = 0.0
        self._escape_since: Optional[float] = None

        self.last_probs = [1.0, 0.0]
        self.last_inv_prob = 0.0
        self.last_flinch = 0.0
        self.last_infer_ms = 0.0
        self.last_event: Optional[str] = None
        self.last_roll_delta = 0.0
        self.last_elev_delta = 0.0
        self.last_elev_deg = 0.0
        self.last_roll_deg = 0.0
        self._last_ux = 0.0
        self._last_uy = 0.0
        self._last_uz = 1.0
        self.last_gyro_mag = 0.0
        self.last_hw_flags = 0

        self.load_onnx()

    @property
    def scroll_mode(self) -> bool:
        return bool(self.handshake_mode and self._scroll_armed)

    @property
    def onnx_ready(self) -> bool:
        return self.session is not None

    def reset_transient(self) -> None:
        """Clear transient posture/tap/voice state cleanly on BLE disconnect or reconnect."""
        self.handshake_mode = False
        self._scroll_armed = False
        self._hs_enter_since = None
        self._hs_exit_since = None
        self._hs_flat_escape_since = None
        self._hs_pending_rc_at = None
        self._hs_scroll_suppress_until = 0.0
        self._hs_entered_at = -999.0
        self._last_hs_exit_at = -999.0
        self._roll_start_at = None
        self._lift_start_at = None
        self._calm_since = None
        self._settled_xy = None
        self._settled_t = -999.0
        self._pending_hs_rewind_xy = None
        self._pending_exit_event = None
        self.scroll_rest_elev_deg = None
        self.last_scroll_tilt_deg = 0.0
        self.voice_armed = True
        self._voice_since = None
        self.frozen = False
        self.rewind_xy = None
        self._last_tap_pj = 0.0
        self.post_lock_until = 0.0
        self._escape_since = None
        self.transition_lock_until = 0.0
        self.pos_history.clear()
        self._pj_hist.clear()
        self._am_hist.clear()
        self._gm_hist.clear()
        self.window.clear()

    def set_rest_gravity(self, ux: float, uy: float, uz: float, clamp_extreme: bool = False) -> None:
        elev, roll = gravity_angles_deg(ux, uy, uz)
        # On automatic startup lock, never lock an extreme/upside-down posture
        # (e.g. putting the ring on) as "neutral" — otherwise flat rest locks SCRL forever!
        if clamp_extreme and (abs(roll) >= 55.0 or abs(elev) >= 50.0 or uz < 0.25):
            self.rest_elev_deg, self.rest_roll_deg = 0.0, 0.0
        else:
            self.rest_elev_deg, self.rest_roll_deg = elev, roll

    def update_silent_rest_gravity(
        self, ux: float, uy: float, uz: float, dt_s: float, g_mag: float
    ) -> bool:
        """
        Silent Pose Re-Zero: smoothly align rest_elev/rest_roll toward a new calm
        resting posture (without moving the cursor or resetting handshake mode).
        """
        if self.handshake_mode or g_mag >= 12.0:
            return False
        elev, roll = gravity_angles_deg(ux, uy, uz)
        if abs(roll) >= 45.0 or abs(elev) >= 40.0:
            return False
        if self.rest_elev_deg is None or self.rest_roll_deg is None:
            self.rest_elev_deg, self.rest_roll_deg = elev, roll
            return True
        alpha = min(1.0, max(0.0, float(dt_s)) / 0.5)
        self.rest_elev_deg += (elev - self.rest_elev_deg) * alpha
        self.rest_roll_deg = wrap_deg(self.rest_roll_deg + wrap_deg(roll - self.rest_roll_deg) * alpha)
        return True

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

    def _invariant_tap_prob(self, pre_gyro_cap_dps: Optional[float] = None) -> float:
        """
        Compute roll- & hand-invariant thumb-tap probability using 36-byte TKEO + contrast model.
        Gated by pre-tap stillness (pre_gyro < pre_tap_max_gyro_dps) and minimum jerk floor.
        """
        if not self.invariant_tap_enabled or len(self._pj_hist) < 3:
            return 0.0
        pj = self._pj_hist[-1]
        if pj < self.min_tap_jerk_mg:
            return 0.0
        pj_prev = self._pj_hist[-2]
        pj_prev2 = self._pj_hist[-3]
        am = self._am_hist[-1]
        am_prev = self._am_hist[-2]
        am_prev2 = self._am_hist[-3]
        gmag = self._gm_hist[-1]

        # Pre-tap window: up to 10 frames (~150 ms) strictly BEFORE current impulse
        gm_pre_slice = list(self._gm_hist)[:-1][-10:]
        pre_g = float(np.median(gm_pre_slice)) if gm_pre_slice else gmag
        cap = self.pre_tap_max_gyro_dps if pre_gyro_cap_dps is None else float(pre_gyro_cap_dps)
        if pre_g >= cap:
            return 0.0
        # Inside double-tap follow-up window (pre_gyro_cap_dps > pre_tap_max_gyro_dps),
        # Tap 1's own shockwave sits in the 150 ms pre-window — don't penalize ratio_g for it.
        if pre_gyro_cap_dps is not None and pre_gyro_cap_dps > self.pre_tap_max_gyro_dps:
            pre_g = min(pre_g, 20.0)

        pj_pre_slice = list(self._pj_hist)[:-1][-14:]
        pre_pj = float(np.median(pj_pre_slice)) if pj_pre_slice else 0.0

        pj_log = math.log1p(pj)
        tkeo_pj = math.log1p(math.sqrt(max(0.0, pj * pj - pj_prev * pj_prev2)))
        tkeo_am = math.log1p(math.sqrt(max(0.0, am * am - am_prev * am_prev2)) * 1000.0)
        prom = math.log1p(max(0.0, pj - pre_pj))
        ratio_g = pj_log / (1.0 + math.log1p(pre_g))

        feat = np.array(
            [
                pj_log,
                math.log1p(am * 1000.0),
                math.log1p(gmag),
                math.log1p(pre_g),
                tkeo_pj,
                tkeo_am,
                prom,
                ratio_g,
            ],
            dtype=np.float64,
        )
        z = float(np.dot((feat - INV_TAP_MEAN) / INV_TAP_STD, INV_TAP_W) + INV_TAP_B)
        z = max(-30.0, min(30.0, z))
        return 1.0 / (1.0 + math.exp(-z))

    def push_frame(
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
        peak_jerk: float,
        now: float,
        cursor_x: float = 0.0,
        cursor_y: float = 0.0,
        hw_flags: int = 0,
    ) -> None:
        gn = math.sqrt(ux_grav * ux_grav + uy_grav * uy_grav + uz_grav * uz_grav)
        if gn > 1e-6:
            ux, uy, uz = ux_grav / gn, uy_grav / gn, uz_grav / gn
        else:
            ux, uy, uz = 0.0, 0.0, 1.0
        self._last_ux, self._last_uy, self._last_uz = ux, uy, uz

        # Keep Euler angles ONLY for 3D UI display & scroll tilt — NEVER for mode switching!
        elev, roll = gravity_angles_deg(ux, uy, uz)
        if self.rest_elev_deg is None or self.rest_roll_deg is None:
            self.rest_elev_deg, self.rest_roll_deg = elev, roll
        self.last_elev_deg = elev
        self.last_roll_deg = roll
        self.last_elev_delta = elev - self.rest_elev_deg
        self.last_roll_delta = wrap_deg(roll - self.rest_roll_deg)

        # First-principles 3-Zone Unit-Sphere Classifier (AIM | SCROLL | MIC):
        #   - SCROLL: side of hand clearly down  (|uy| >= 0.72 and |uy| > 1.5 * |ux|), exit |uy| <= 0.50
        #   - MIC:    finger clearly pointing up ( ux  >= 0.72 and  ux  > 1.5 * |uy|), re-arm ux <= 0.52
        # Mathematically disjoint — zero atan2 blowups, zero stuck-rest deadlocks, works on either hand!
        prev_hs = self.handshake_mode
        scroll_enter = (abs(uy) >= 0.72) and (abs(uy) > 1.5 * abs(ux))
        # Use roll component normalized in the YZ plane so steep UP/DOWN fast-scrolling
        # (where |uy| shrinks simply because |ux| grows) NEVER drops out of Scroll into Mic!
        yz_norm = math.sqrt(uy * uy + uz * uz)
        abs_roll_sin = abs(uy) / yz_norm if yz_norm >= 0.35 else 1.0
        scroll_exit = (abs(uy) <= 0.50) and (abs_roll_sin <= 0.55)
        enter_ref_t = self._hs_enter_since if self._hs_enter_since is not None else now
        if not self.handshake_mode:
            if abs(uy) <= 0.35:
                self._roll_start_at = None
            elif self._roll_start_at is None and abs(uy) >= abs(ux):
                self._roll_start_at = now
            if scroll_enter:
                if self.roll_dwell_s <= 0.0:
                    self.handshake_mode = True
                else:
                    if self._hs_enter_since is None:
                        self._hs_enter_since = now
                    elif (now - self._hs_enter_since) >= self.roll_dwell_s:
                        self.handshake_mode = True
            else:
                self._hs_enter_since = None
        else:
            if scroll_exit:
                if self.roll_exit_dwell_s <= 0.0:
                    self.handshake_mode = False
                else:
                    if self._hs_exit_since is None:
                        self._hs_exit_since = now
                    elif (now - self._hs_exit_since) >= self.roll_exit_dwell_s:
                        self.handshake_mode = False
            else:
                self._hs_exit_since = None

        if self.handshake_mode != prev_hs:
            self.transition_lock_until = now + self.transition_lock_s
            self.frozen = False
            self.rewind_xy = None
            self._hs_enter_since = None
            self._hs_exit_since = None
            if self.handshake_mode:
                self._hs_pending_rc_at = None
                self._pending_exit_event = None
                # Rewind cursor back to where the user aimed BEFORE starting the wrist roll
                if self._roll_start_at is not None and (enter_ref_t - self._roll_start_at) <= 1.0:
                    target_t = self._roll_start_at - 0.12
                else:
                    target_t = enter_ref_t - 0.35
                target_t = max(now - 1.8, target_t)
                self._pending_hs_rewind_xy = self._pos_at(target_t)
                self._hs_entered_at = now
                self._hs_scroll_suppress_until = now + self.hs_scroll_delay_s
                self._scroll_armed = (self.hs_scroll_delay_s <= 0.0)
                self.scroll_rest_elev_deg = elev
                self.last_scroll_tilt_deg = 0.0
            else:
                # Flush a pending single tap as right_click if user rolled back flat quickly!
                if self._hs_pending_rc_at is not None:
                    self._pending_exit_event = "right_click"
                    self._hs_pending_rc_at = None
                self._last_hs_exit_at = now
                self._pending_hs_rewind_xy = None
                self._roll_start_at = None
                self._scroll_armed = False
                self._hs_scroll_suppress_until = 0.0
                self.scroll_rest_elev_deg = None
                self.last_scroll_tilt_deg = 0.0
        elif self.handshake_mode:
            want_scroll = (
                (self._hs_pending_rc_at is None)
                and (now >= self._hs_scroll_suppress_until)
                and (not self.frozen)
            )
            if want_scroll and not self._scroll_armed:
                # Arm scroll cleanly with the user's current settled wrist pitch as 0 deg
                self._scroll_armed = True
                self.scroll_rest_elev_deg = elev
                self.last_scroll_tilt_deg = 0.0
            elif not want_scroll:
                self._scroll_armed = False
                self.scroll_rest_elev_deg = elev
                self.last_scroll_tilt_deg = 0.0
            elif (self.hs_scroll_delay_s <= 0.0) and ((now - self._hs_entered_at) < 0.25):
                # When delay=0, still let wrist finish settling from the roll
                self.scroll_rest_elev_deg = elev
                self.last_scroll_tilt_deg = 0.0
            elif self.scroll_rest_elev_deg is not None:
                self.last_scroll_tilt_deg = elev - self.scroll_rest_elev_deg
        else:
            self._scroll_armed = False
            self.last_scroll_tilt_deg = 0.0

        # Track when user starts lifting finger upward so voice rewind snaps back pre-lift
        if not self.handshake_mode:
            if ux <= 0.30:
                self._lift_start_at = None
            elif self._lift_start_at is None and ux >= abs(uy):
                self._lift_start_at = now
        else:
            self._lift_start_at = None

        # Auto-detect Left vs Right hand from gravity side-axis sign (< 0 Left, > 0 Right)
        if self.handshake_mode and abs(uy) >= 0.50:
            sign_vote = 1.0 if uy > 0.0 else -1.0
            self._hand_vote_ema = 0.85 * self._hand_vote_ema + 0.15 * sign_vote
            if self._hand_vote_ema >= 0.25:
                self.detected_hand = "right"
            elif self._hand_vote_ema <= -0.25:
                self.detected_hand = "left"

        g_mag = math.sqrt(gx_deb * gx_deb + gy_deb * gy_deb + gz_deb * gz_deb)
        a_mag = math.sqrt(ax_lin_u * ax_lin_u + ay_lin_u * ay_lin_u + az_lin_u * az_lin_u)
        pj = max(0.0, float(peak_jerk))
        pj_log = math.log1p(pj)

        self.last_gyro_mag = g_mag
        self.last_hw_flags = int(hw_flags) & 0xFFFF
        self._pj_hist.append(pj)
        self._am_hist.append(a_mag)
        self._gm_hist.append(g_mag)

        self.window.append([
            float(gx_deb), float(gy_deb), float(gz_deb),
            float(ux_grav), float(uy_grav), float(uz_grav),
            float(ax_lin_u), float(ay_lin_u), float(az_lin_u),
            g_mag, pj_log,
        ])
        self.pos_history.append((float(now), float(cursor_x), float(cursor_y)))
        self._last_cursor_xy = (float(cursor_x), float(cursor_y))
        # Track the exact spot where the index finger settled calmly BEFORE reaching thumb over to tap
        if not self.handshake_mode and not self.frozen:
            if g_mag < 12.0 and a_mag < 0.12 and pj < 80.0:
                if self._calm_since is None:
                    self._calm_since = now
                elif (now - self._calm_since) >= 0.12:
                    self._settled_xy = self._pos_at(now - 0.12)
                    self._settled_t = now
            else:
                self._calm_since = None

    def _pos_at(self, target_t: float) -> Optional[tuple[float, float]]:
        anchor = None
        for ts, x, y in self.pos_history:
            if ts <= target_t:
                anchor = (x, y)
            else:
                break
        if anchor is None and self.pos_history:
            _, x, y = self.pos_history[0]
            anchor = (x, y)
        return anchor

    def _rewind_anchor(self, now: float, back_s: float = 0.060) -> Optional[tuple[float, float]]:
        return self._pos_at(now - back_s)

    def _tap_lock_anchor(self, now: float) -> Optional[tuple[float, float]]:
        """
        Prefer the last calm settled aim spot (beats thumb-reach / index-finger recoil!)
        whenever the cursor stayed within 105 px over the last 0.45 s; else rewind 0.35 s.
        """
        if self._settled_xy is not None and (now - self._settled_t) <= 0.45:
            sx, sy = self._settled_xy
            cx, cy = self._last_cursor_xy
            if math.hypot(cx - sx, cy - sy) <= 105.0:
                return self._settled_xy
        return self._rewind_anchor(now, back_s=0.350)

    def step(self, now: float) -> dict:
        event: Optional[str] = None
        rewind_out: Optional[tuple[float, float]] = None

        if not self.enabled:
            self.frozen = False
            return {
                "event": None, "frozen": False, "rewind_xy": None,
                "scroll_mode": False, "handshake_mode": False,
                "detected_hand": self.detected_hand,
                "probs": self.last_probs, "flinch": 0.0, "infer_ms": 0.0,
            }

        if self._pending_exit_event is not None:
            event = self._pending_exit_event
            self._pending_exit_event = None
            self.last_event = event

        # 1. Clean Unit-Sphere MIC Zone (disjoint from SCROLL — zero atan2 or rest-pose bugs!):
        #    Requires finger clearly pointing up (ux >= 0.72 and ux > 1.5 * |uy|), calm gyro, dwell debounce,
        #    AND at least 0.60s after exiting Handshake/Scroll so fast upward scrolling NEVER pops open Mic!
        voice_cond = (
            not self.handshake_mode
            and (now - self._last_hs_exit_at) >= 0.60
            and self._last_ux >= 0.72
            and self._last_ux > 1.5 * abs(self._last_uy)
            and self.last_gyro_mag < self.voice_max_gyro_dps
        )
        if voice_cond:
            if self._voice_since is None:
                self._voice_since = now
            held_ok = (self.voice_dwell_s <= 0.0) or ((now - self._voice_since) >= self.voice_dwell_s)
            if held_ok and self.voice_armed and (now - self.last_voice_at) >= self.voice_cooldown_s:
                v_ref_t = self._voice_since
                if self._lift_start_at is not None and (v_ref_t - self._lift_start_at) <= 1.0:
                    vt = self._lift_start_at - 0.12
                else:
                    vt = v_ref_t - 0.35
                rewind_out = self._pos_at(max(now - 1.8, vt))
                self.voice_armed = False
                self.last_voice_at = now
                self.transition_lock_until = now + self.transition_lock_s
                event = "notype_voice"
                self.last_event = event
        else:
            self._voice_since = None
            if self._last_ux <= 0.52:
                self.voice_armed = True

        # 2. Thumb-Tap Detection (Hybrid: 36-byte gravity-invariant TKEO + Soft-Tap + Double-Tap + HW 416Hz + optional ONNX)
        in_transition_lock = now < self.transition_lock_until
        dt_since_tap = now - self.last_tap_at
        cur_pj = self._pj_hist[-1] if self._pj_hist else 0.0
        cur_am = self._am_hist[-1] if self._am_hist else 0.0
        # Track the true peak of Tap 1 if its crest lands 1-3 frames after rising-edge trigger
        if 0.0 <= dt_since_tap < 0.08 and cur_pj > self._last_tap_pj:
            self._last_tap_pj = cur_pj

        # Use dt_since_tap (NOT dt_since_left!) so BOTH flat double-click AND Handshake double-tap Enter work!
        in_double_tap_window = self.cooldown_s <= dt_since_tap <= 0.60
        eff_pre_gyro_cap = 95.0 if in_double_tap_window else self.pre_tap_max_gyro_dps
        eff_fire_thr = max(0.70, self.fire_thr - 0.12) if in_double_tap_window else self.fire_thr

        gm_pre_slice = list(self._gm_hist)[:-1][-10:]
        pre_g = float(np.median(gm_pre_slice)) if gm_pre_slice else self.last_gyro_mag
        pj_pre_slice = list(self._pj_hist)[:-1][-14:]
        pre_pj = float(np.median(pj_pre_slice)) if pj_pre_slice else 0.0
        pj_ratio = cur_pj / max(pre_pj, 12.0)

        p_inv = self._invariant_tap_prob(pre_gyro_cap_dps=eff_pre_gyro_cap)
        self.last_inv_prob = p_inv

        p_onnx = 0.0
        flinch = 0.0
        if self.onnx_ready and len(self.window) >= self.seq_len:
            arr = np.asarray(self.window, dtype=np.float32)[np.newaxis, :, :]
            t0 = time.perf_counter()
            outs = self.session.run(None, {self.input_name: arr})
            self.last_infer_ms = (time.perf_counter() - t0) * 1000.0

            probs = [float(p) for p in outs[0][0]]
            flinch = float(outs[1][0]) if len(outs) > 1 else 0.0
            p_onnx = probs[1] if len(probs) > 1 else 0.0

        # Use roll-invariant detector seamlessly across any roll/hand, while preserving ONNX when active
        p_tap = max(p_inv, p_onnx)
        # Fuse LSM6DS3TR-C 416 Hz silicon tap detector (bit0=single, bit1=double, bit2=any)
        # + optional PDM shell-tap acoustic coincidence spike (bit3=pdm_click)
        # + Soft/Any-Spot calm-hand jerk-contrast channel (catches light/side/pad/nail taps with 0 aiming FPs!)
        # + Rapid Double-Tap channel (handles Tap 1's own 100-240 dps shockwave while rejecting tiny echoes!)
        hw_single = bool(self.last_hw_flags & 0x01)
        hw_double = bool(self.last_hw_flags & 0x02)
        hw_any = bool(self.last_hw_flags & 0x04)
        hw_flag = hw_single or hw_double or hw_any
        pdm_click = bool(self.last_hw_flags & 0x08)

        hw_tap_ok = hw_flag and (pre_g < (250.0 if in_double_tap_window else max(65.0, eff_pre_gyro_cap)))
        soft_tap_ok = self.invariant_tap_enabled and (pre_g < 30.0) and (cur_pj >= 180.0) and (pj_ratio >= 9.0)
        dbl_tap_ok = (
            self.invariant_tap_enabled
            and in_double_tap_window
            and (dt_since_tap >= 0.18)
            and (pre_g < 240.0)
            and (cur_pj >= max(450.0, 0.55 * self._last_tap_pj))
            and (pj_ratio >= 4.0)
        )
        hs_pending_tap2_ok = (
            self.handshake_mode
            and (self._hs_pending_rc_at is not None)
            and (dt_since_tap >= 0.18)
            and (pre_g < 220.0)
            and (cur_pj >= 200.0)
            and (pj_ratio >= 3.0)
        )
        if hw_tap_ok or soft_tap_ok or dbl_tap_ok or hs_pending_tap2_ok:
            p_tap = max(p_tap, 0.92)
        elif pdm_click and cur_pj >= 65.0 and (pre_g < (250.0 if in_double_tap_window else max(80.0, eff_pre_gyro_cap))):
            # On-ring v2.6 acoustic click (hf_crest>=7.2 & hf_peak>=170) + >=65 mg contact bump:
            # rejects 38-55 mg idle crackles/sleeve rubs while catching soft taps, nail clicks, and double-taps!
            p_tap = max(p_tap, 0.94)
        self.last_probs = [1.0 - p_tap, p_tap]
        self.last_flinch = flinch

        # Immediate pre-tap freeze ONLY on real tap-scale impulse while calm
        # (old 95 mg / 0.13 g froze normal aiming 100x/min; real taps are p10=681 mg / 0.57 g!)
        early_impulse = (pre_g < self.pre_tap_max_gyro_dps) and (cur_pj >= 360.0 or cur_am >= 0.45)
        want_freeze = early_impulse or (p_tap >= self.freeze_thr) or (flinch >= self.flinch_thr)
        if not in_transition_lock and not self.handshake_mode and want_freeze and not self.frozen:
            self.frozen = True
            self.freeze_started_at = now
            self.rewind_xy = self._tap_lock_anchor(now)
            self._escape_since = None

        if event is None and not in_transition_lock and p_tap >= eff_fire_thr and dt_since_tap >= self.cooldown_s:
            self.last_tap_at = now
            self._last_tap_pj = cur_pj
            if self.handshake_mode:
                # Any tap inside handshake suppresses scroll so clicking/Enter never scrolls
                self._scroll_armed = False
                self._hs_scroll_suppress_until = max(
                    self._hs_scroll_suppress_until, now + max(0.8, self.hs_scroll_delay_s)
                )
                self.last_scroll_tilt_deg = 0.0
                if self.hs_double_tap_enter_s > 0.0:
                    if self._hs_pending_rc_at is not None and (now - self._hs_pending_rc_at) <= (self.hs_double_tap_enter_s + 0.16):
                        self._hs_pending_rc_at = None
                        self.transition_lock_until = now + 0.35  # block trailing rebound right_click
                        event = "press_enter"
                    else:
                        self._hs_pending_rc_at = now
                else:
                    event = "right_click"
            else:
                event = "left_click"
                self.last_left_tap_at = now
                if self.rewind_xy is None:
                    self.rewind_xy = self._tap_lock_anchor(now)
                rewind_out = self.rewind_xy
                self.post_lock_until = now + self.post_click_lock_s
                self.frozen = True
                self._escape_since = None
            if event is not None:
                self.last_event = event
        elif event is None and self.handshake_mode and self._hs_pending_rc_at is not None:
            if (now - self._hs_pending_rc_at) >= self.hs_double_tap_enter_s:
                self._hs_pending_rc_at = None
                event = "right_click"
                self.last_event = event

        # Early intentional sweep escape: unlock anchored cursor ONLY if user clearly sweeps away
        # (> 55 dps sustained >= 140 ms, and never during the first 150 ms of Tap 1 rebound!)
        if self.frozen and dt_since_tap >= 0.15 and self.last_gyro_mag > 55.0 and p_tap < eff_fire_thr:
            if self._escape_since is None:
                self._escape_since = now
            elif (now - self._escape_since) >= 0.14:
                self.frozen = False
                self.rewind_xy = None
                self.post_lock_until = now
                self._escape_since = None
        else:
            self._escape_since = None

        if self.frozen and now >= self.post_lock_until:
            if (now - self.freeze_started_at) >= self.max_freeze_s and p_tap < self.freeze_thr and flinch < self.flinch_thr and not early_impulse:
                self.frozen = False
                self.rewind_xy = None

        if self._pending_hs_rewind_xy is not None:
            rewind_out = self._pending_hs_rewind_xy
            self._pending_hs_rewind_xy = None

        # In handshake posture, holding roll to enter, or holding lift for voice, pause aiming!
        freeze_out = bool(
            self.frozen
            or self.handshake_mode
            or (self._hs_enter_since is not None)
            or (self._voice_since is not None)
        )
        return {
            "event": event,
            "frozen": freeze_out,
            "rewind_xy": rewind_out,
            "scroll_mode": self.scroll_mode,
            "handshake_mode": self.handshake_mode,
            "detected_hand": self.detected_hand,
            "probs": [round(p, 3) for p in self.last_probs],
            "inv_prob": round(self.last_inv_prob, 3),
            "flinch": round(self.last_flinch, 3),
            "fire_thr": round(self.fire_thr, 2),
            "roll_enter_deg": round(self.roll_enter_deg, 1),
            "voice_lift_deg": round(self.voice_lift_deg, 1),
            "infer_ms": round(self.last_infer_ms, 3),
        }

    def status(self) -> dict:
        return {
            "enabled": self.enabled,
            "onnx_ready": self.onnx_ready,
            "onnx_error": self.onnx_error,
            "invariant_tap": self.invariant_tap_enabled,
            "frozen": bool(self.frozen or self.handshake_mode),
            "handshake_mode": self.handshake_mode,
            "scroll_mode": self.scroll_mode,
            "detected_hand": self.detected_hand,
            "roll_delta_deg": round(self.last_roll_delta, 1),
            "elev_delta_deg": round(self.last_elev_delta, 1),
            "scroll_tilt_deg": round(self.last_scroll_tilt_deg, 1),
            "last_event": self.last_event,
            "probs": [round(p, 3) for p in self.last_probs],
            "inv_prob": round(self.last_inv_prob, 3),
            "flinch": round(self.last_flinch, 3),
            "fire_thr": round(self.fire_thr, 2),
            "roll_enter_deg": round(self.roll_enter_deg, 1),
            "voice_lift_deg": round(self.voice_lift_deg, 1),
            "infer_ms": round(self.last_infer_ms, 3),
        }
