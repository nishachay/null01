"""Regression tests for all P0/P1 forensic fixes in Daktil."""
import math
import sys
import time
import types
import unittest
from unittest.mock import MagicMock

from daemon.intent_decoder import IntentDecoder, gravity_angles_deg
from daemon.linear_decoder import Linear2DPointer
from daemon.magnetic_atspi import MagneticAtspiSnapper
from daemon.pointer_decoder import HybridPointerDecoder, project_gravity_aligned_gyro


def _ensure_evdev_stub():
    """Allow uinput unit tests to run in headless sandboxes without evdev installed."""
    if "evdev" in sys.modules:
        return
    try:
        import evdev  # noqa: F401
        return
    except ImportError:
        stub = types.ModuleType("evdev")
        ec = types.SimpleNamespace(
            EV_ABS=3, EV_REL=2, EV_KEY=1,
            ABS_X=0, ABS_Y=1,
            REL_X=0, REL_Y=1, REL_WHEEL=8, REL_WHEEL_HI_RES=11,
            BTN_LEFT=272, BTN_RIGHT=273,
        )
        stub.ecodes = ec
        stub.AbsInfo = lambda **kw: kw
        stub.UInput = MagicMock
        sys.modules["evdev"] = stub


class TestP0P1Regressions(unittest.TestCase):
    def test_magnetic_atspi_center_coordinates_and_honey_friction_fail_soft(self):
        # Default: pull & honey OFF (cursor never moves on its own), is_hovering ON!
        sn_def = MagneticAtspiSnapper(enabled=True)
        sn_def.set_targets_for_test([(200.0, 100.0, 80.0, 30.0)])
        self.assertTrue(sn_def.is_hovering(165.0, 90.0, pad_px=0.0))
        self.assertEqual(sn_def.pull(185.0, 100.0, speed_px_s=20.0), (0.0, 0.0))
        self.assertEqual(sn_def.honey_scale(200.0, 100.0, speed_px_s=20.0), 1.0)

        sn = MagneticAtspiSnapper(enabled=True, pull_enabled=True, honey_enabled=True)
        sn.set_targets_for_test([(200.0, 100.0, 80.0, 30.0)])
        self.assertTrue(sn.is_hovering(165.0, 90.0, pad_px=0.0))
        self.assertTrue(sn.is_hovering(235.0, 110.0, pad_px=0.0))
        self.assertFalse(sn.is_hovering(250.0, 100.0, pad_px=0.0))
        self.assertLess(sn.honey_scale(200.0, 100.0, speed_px_s=30.0), 0.85)
        self.assertGreaterEqual(sn.honey_scale(200.0, 100.0, speed_px_s=0.0), 0.72)
        self.assertEqual(sn.honey_scale(200.0, 100.0, speed_px_s=400.0), 1.0)
        self.assertEqual(sn.honey_scale(175.0, 100.0, speed_px_s=50.0, vx=-50.0, vy=0.0), 1.0)
        sn.set_targets_for_test([])
        self.assertEqual(sn.honey_scale(200.0, 100.0, speed_px_s=20.0), 1.0)

    def test_pre_click_jerk_freeze_and_fast_double_tap(self):
        dec = IntentDecoder("/tmp/does_not_exist_intent.onnx", invariant_tap_enabled=True)
        dec.set_rest_gravity(0.0, 0.0, 1.0)
        for i in range(15):
            dec.push_frame(1.0, -1.0, 0.5, 0.0, 0.0, 1.0, 0.01, 0.01, 0.01, 30.0, now=i * 0.015, cursor_x=400.0, cursor_y=300.0)
            dec.step(i * 0.015)
        # Gentle aiming acceleration (150 mg jerk) must NOT freeze the cursor!
        dec.push_frame(2.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.04, 0.02, 0.02, 150.0, now=0.225, cursor_x=405.0, cursor_y=302.0)
        gentle = dec.step(0.225)
        self.assertFalse(gentle["frozen"])
        self.assertIsNone(gentle["event"])
        # Real tap-scale early tendon tension (0.48 g accel impulse, low jerk) freezes cursor before tap peak!
        dec.push_frame(2.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.35, 0.25, 0.22, 100.0, now=0.24, cursor_x=410.0, cursor_y=305.0)
        pre = dec.step(0.24)
        self.assertTrue(pre["frozen"])
        self.assertIsNone(pre["event"])
        # Tap 1 fires cleanly
        dec.push_frame(8.0, 10.0, -5.0, 0.0, 0.0, 1.0, 0.35, -0.40, 0.25, 1100.0, now=0.26, cursor_x=412.0, cursor_y=306.0)
        t1 = dec.step(0.26)
        self.assertEqual(t1["event"], "left_click")
        self.assertEqual(t1["rewind_xy"], (400.0, 300.0))
        # Tap 1 rebound frames keep cursor anchored
        for k in range(1, 9):
            ts = 0.26 + k * 0.015
            dec.push_frame(50.0, 20.0, 10.0, 0.0, 0.0, 1.0, 0.05, 0.05, 0.05, 60.0, now=ts, cursor_x=420.0, cursor_y=310.0)
            out_r = dec.step(ts)
            self.assertTrue(out_r["frozen"])
        # Tap 2 arrives 160 ms later (0.42 s) with elevated pre_gyro shockwave -> STILL fires!
        dec.push_frame(12.0, 8.0, -4.0, 0.0, 0.0, 1.0, 0.38, -0.35, 0.22, 1150.0, now=0.42, cursor_x=420.0, cursor_y=310.0)
        t2 = dec.step(0.42)
        self.assertEqual(t2["event"], "left_click")

    def test_hw_silicon_tap_flag_fused_with_stillness_gate(self):
        dec = IntentDecoder("/tmp/does_not_exist_intent.onnx", invariant_tap_enabled=True)
        dec.set_rest_gravity(0.0, 0.0, 1.0)
        # Calm hand + firmware bit0 single-tap flag -> fires left_click even with gentle jerk!
        for i in range(12):
            dec.push_frame(1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.01, 0.0, 0.0, 20.0, now=i * 0.015, hw_flags=0)
            dec.step(i * 0.015)
        dec.push_frame(2.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.05, 0.0, 0.0, 90.0, now=0.22, hw_flags=1)
        out = dec.step(0.22)
        self.assertEqual(out["event"], "left_click")
        # Fast aiming bump (120 dps) + firmware bit0 -> REJECTED!
        dec2 = IntentDecoder("/tmp/does_not_exist_intent.onnx", invariant_tap_enabled=True)
        dec2.set_rest_gravity(0.0, 0.0, 1.0)
        for i in range(12):
            dec2.push_frame(0.0, 0.0, 120.0, 0.0, 0.0, 1.0, 0.05, 0.0, 0.0, 100.0, now=i * 0.015, hw_flags=0)
            dec2.step(i * 0.015)
        dec2.push_frame(0.0, 0.0, 120.0, 0.0, 0.0, 1.0, 0.05, 0.0, 0.0, 100.0, now=0.22, hw_flags=1)
        self.assertIsNone(dec2.step(0.22)["event"])

    def test_crowded_buttons_disable_magnetic_tug_of_war(self):
        from daemon.magnetic_atspi import compute_snap_delta
        pair = [(100.0, 100.0, 30.0, 24.0), (136.0, 100.0, 30.0, 24.0)]
        dx, dy, hit = compute_snap_delta(115.0, 100.0, speed_px_s=20.0, targets=pair, radius_px=20.0)
        self.assertEqual((dx, dy), (0.0, 0.0))
        self.assertIsNone(hit)

    def test_schmitt_stillness_and_low_speed_ema_damping(self):
        lin = Linear2DPointer(1366, 768)
        hyb = HybridPointerDecoder(lin, "/tmp/does_not_exist_sb.onnx", 1366, 768)
        # While still: 3.5 dps pulse/shiver stays DEAD STILL (must exceed 4.2 dps!)
        out0 = hyb.step_ortho(0.0, 0.0, 3.5, dt_s=0.015, u_grav=(0.0, 0.0, 1.0))
        self.assertEqual(out0["dx"], 0)
        self.assertEqual(out0["dy"], 0)
        # Break out at 10 dps -> moves smoothly with low-speed EMA damping
        out1 = hyb.step_ortho(0.0, 0.0, 10.0, dt_s=0.015, u_grav=(0.0, 0.0, 1.0))
        self.assertNotEqual(out1["dx"], 0)
        # Once moving: stays alive down to 2.5 dps (> 1.8 dps keep threshold!)
        out2 = hyb.step_ortho(0.0, 0.0, 2.5, dt_s=0.015, u_grav=(0.0, 0.0, 1.0))
        self.assertTrue(hyb._ortho_moving)
        # Drops back to still below 1.8 dps
        out3 = hyb.step_ortho(0.0, 0.0, 1.2, dt_s=0.015, u_grav=(0.0, 0.0, 1.0))
        self.assertEqual(out3["dx"], 0)
        self.assertFalse(hyb._ortho_moving)
        # BLE dt jitter (15 ms -> 45 ms) must NOT spike velocity!
        hyb.reset()
        r1 = hyb.step_ortho(0.0, 0.0, 30.0, dt_s=0.015, u_grav=(0.0, 0.0, 1.0))["rate_x"]
        r2 = hyb.step_ortho(0.0, 0.0, 30.0, dt_s=0.045, u_grav=(0.0, 0.0, 1.0))["rate_x"]
        self.assertAlmostEqual(r1, r2, places=1)
        # Adaptive glide tracks 33 Hz earbuds cleanly (tau ~ 27 ms > 18 ms)
        hyb._dt_ble_ema = 0.030
        hyb.pos_x = hyb.display_x + 30.0
        pt = hyb.glide(0.0083)
        self.assertIsNotNone(pt)
        self.assertLess(hyb.display_x, hyb.pos_x - 15.0)

    def test_roll_and_hand_invariant_tap_classifier_fires_at_any_roll(self):
        probs = []
        for roll_deg in (5.0, -45.0, 120.0):
            dec = IntentDecoder("/tmp/does_not_exist_intent.onnx", invariant_tap_enabled=True, roll_dwell_s=0.50)
            th = math.radians(roll_deg)
            ux, uy, uz = 0.0, math.sin(th), math.cos(th)
            dec.set_rest_gravity(ux, uy, uz)
            for i in range(15):
                dec.push_frame(1.0, -1.0, 0.5, ux, uy, uz, 0.01, 0.01, 0.01, 35.0, now=i * 0.015)
                dec.step(i * 0.015)
            dec.push_frame(8.0, 10.0, -5.0, ux, uy, uz, 0.35, -0.40, 0.25, 1100.0, now=0.25)
            out = dec.step(0.25)
            probs.append(out["inv_prob"])
            self.assertEqual(out["event"], "left_click")
        self.assertAlmostEqual(probs[0], probs[1], places=6)
        self.assertAlmostEqual(probs[0], probs[2], places=6)

    def test_fast_aiming_bump_rejected_by_pre_gyro_gate(self):
        dec = IntentDecoder("/tmp/does_not_exist_intent.onnx", invariant_tap_enabled=True)
        dec.set_rest_gravity(0.0, 0.0, 1.0)
        for i in range(15):
            dec.push_frame(0.0, 0.0, 120.0, 0.0, 0.0, 1.0, 0.1, 0.1, 0.1, 150.0, now=i * 0.015)
            dec.step(i * 0.015)
        dec.push_frame(0.0, 0.0, 150.0, 0.0, 0.0, 1.0, 0.4, 0.4, 0.4, 1400.0, now=0.25)
        out = dec.step(0.25)
        self.assertIsNone(out["event"])

    def test_decoupled_roll_dwell_debounce_and_auto_hand_detect(self):
        elev, roll = gravity_angles_deg(0.707, 0.0, 0.707)
        self.assertAlmostEqual(elev, 45.0, delta=0.5)
        self.assertAlmostEqual(roll, 0.0, delta=0.5)

        dec = IntentDecoder("/tmp/does_not_exist_intent.onnx", roll_dwell_s=0.20)
        dec.set_rest_gravity(0.0, 0.0, 1.0)
        dec.push_frame(0, 0, 0, 0.0, 0.85, 0.53, 0, 0, 0, 20.0, now=1.00)
        self.assertFalse(dec.handshake_mode)
        dec.push_frame(0, 0, 0, 0.0, 0.85, 0.53, 0, 0, 0, 20.0, now=1.06)
        self.assertFalse(dec.handshake_mode)
        for k in range(1, 12):
            dec.push_frame(0, 0, 0, 0.0, 0.85, 0.53, 0, 0, 0, 20.0, now=1.06 + k * 0.03)
        self.assertTrue(dec.handshake_mode)
        self.assertEqual(dec.detected_hand, "right")

        dec_l = IntentDecoder("/tmp/does_not_exist_intent.onnx", roll_dwell_s=0.10)
        dec_l.set_rest_gravity(0.0, 0.0, 1.0)
        for k in range(10):
            dec_l.push_frame(0, 0, 0, 0.0, -0.85, 0.53, 0, 0, 0, 20.0, now=1.0 + k * 0.03)
        self.assertTrue(dec_l.handshake_mode)
        self.assertEqual(dec_l.detected_hand, "left")

    def test_voice_does_not_spam_when_rest_locked_downward(self):
        dec = IntentDecoder("/tmp/does_not_exist_intent.onnx", voice_dwell_s=0.25)
        th_dn = math.radians(-35.0)
        dec.set_rest_gravity(math.sin(th_dn), 0.0, math.cos(th_dn))
        th_up = math.radians(12.0)
        for k in range(25):
            dec.push_frame(0, 0, 0, math.sin(th_up), 0.0, math.cos(th_up), 0, 0, 0, 20.0, now=1.0 + k * 0.02)
            out = dec.step(1.0 + k * 0.02)
            self.assertIsNone(out["event"])

    def test_voice_blocked_when_rolling_into_scroll(self):
        dec = IntentDecoder("/tmp/does_not_exist_intent.onnx", roll_dwell_s=0.50, voice_dwell_s=0.14)
        dec.set_rest_gravity(0.0, 0.0, 1.0)
        # Diagonal rolled scroll pose (uy=0.65, ux=0.55) -> NEVER fires MIC!
        for k in range(25):
            dec.push_frame(0, 0, 0, 0.55, 0.65, 0.52, 0, 0, 0, 20.0, now=1.0 + k * 0.02)
            out = dec.step(1.0 + k * 0.02)
            self.assertNotEqual(out["event"], "notype_voice")

    def test_high_lift_for_voice_never_enters_scroll(self):
        dec = IntentDecoder("/tmp/does_not_exist_intent.onnx", roll_dwell_s=0.30, voice_dwell_s=0.25)
        dec.set_rest_gravity(0.0, 0.0, 1.0)
        # Steep upward lift (ux=0.95 -> ~72 deg) with tiny sideways wobble that explodes atan2(uy, uz) > 60 deg!
        for k in range(30):
            dec.push_frame(0, 0, 0, 0.95, 0.25, 0.12, 0, 0, 0, 20.0, now=1.0 + k * 0.02)
            dec.step(1.0 + k * 0.02)
            self.assertFalse(dec.handshake_mode)

    def test_three_zone_sphere_disjoint_and_rest_independent(self):
        dec = IntentDecoder("/tmp/does_not_exist_intent.onnx", roll_dwell_s=0.20, voice_dwell_s=0.20)
        # Intentionally poison rest pose upside-down — 3-zone sphere must ignore it completely!
        dec.rest_elev_deg, dec.rest_roll_deg = -70.0, 130.0
        # Flat hand -> AIM (never stuck in scroll or mic!)
        for k in range(20):
            dec.push_frame(0, 0, 0, 0.0, 0.1, 0.99, 0, 0, 0, 20.0, now=1.0 + k * 0.03)
            self.assertIsNone(dec.step(1.0 + k * 0.03)["event"])
            self.assertFalse(dec.handshake_mode)
        # Handshake right (uy=0.92, ux=0.05) -> SCROLL, never MIC
        for k in range(15):
            dec.push_frame(0, 0, 0, 0.05, 0.92, 0.39, 0, 0, 0, 20.0, now=2.0 + k * 0.03)
            self.assertNotEqual(dec.step(2.0 + k * 0.03)["event"], "notype_voice")
        self.assertTrue(dec.handshake_mode)
        # Return flat -> exits SCROLL cleanly
        for k in range(15):
            dec.push_frame(0, 0, 0, 0.0, 0.10, 0.99, 0, 0, 0, 20.0, now=3.0 + k * 0.03)
            dec.step(3.0 + k * 0.03)
        self.assertFalse(dec.handshake_mode)
        # Lift straight up (ux=0.90, uy=0.10) -> MIC fires once, never SCROLL
        evs = []
        for k in range(15):
            dec.push_frame(0, 0, 0, 0.90, 0.10, 0.42, 0, 0, 0, 20.0, now=4.0 + k * 0.03)
            evs.append(dec.step(4.0 + k * 0.03)["event"])
            self.assertFalse(dec.handshake_mode)
        self.assertEqual(evs.count("notype_voice"), 1)

    def test_stuck_handshake_auto_escapes_when_palm_flat_and_extreme_rest_clamped(self):
        dec = IntentDecoder("/tmp/does_not_exist_intent.onnx", roll_dwell_s=0.10)
        # Locking rest on startup while upside-down/extreme must clamp to upright neutral (0, 0)
        dec.set_rest_gravity(-0.78, 0.08, -0.62, clamp_extreme=True)
        self.assertEqual(dec.rest_roll_deg, 0.0)
        self.assertEqual(dec.rest_elev_deg, 0.0)
        # Even if handshake somehow gets stuck with bad rest_roll=119 deg, holding palm flat calmly escapes!
        dec.rest_roll_deg = 119.0
        dec.handshake_mode = True
        for k in range(45):
            dec.push_frame(0, 0, 0, 0.0, 0.12, 0.99, 0, 0, 0, 20.0, now=1.0 + k * 0.04)
            dec.step(1.0 + k * 0.04)
        self.assertFalse(dec.handshake_mode)

    def test_gravity_aligned_ortho_twist_invariance_and_grav_y_ratchet_fix(self):
        g_yaw0, g_pit0, _ = project_gravity_aligned_gyro(0.0, 30.0, -40.0, 0.0, 0.0, 1.0)
        th = math.radians(20.0)
        c, s = math.cos(th), math.sin(th)
        gy2 = c * 30.0 - s * (-40.0)
        gz2 = s * 30.0 + c * (-40.0)
        uy2 = -s * 1.0
        uz2 = c * 1.0
        g_yaw2, g_pit2, _ = project_gravity_aligned_gyro(0.0, gy2, gz2, 0.0, uy2, uz2)
        self.assertAlmostEqual(g_yaw0, g_yaw2, places=5)
        self.assertAlmostEqual(g_pit0, g_pit2, places=5)

        lin = Linear2DPointer(1366, 768)
        hyb = HybridPointerDecoder(lin, "/tmp/does_not_exist_sb.onnx", 1366, 768)
        hyb.set_grav_rest(0.0, 0.0, 1.0)
        self.assertAlmostEqual(hyb.grav_up_span_deg, 11.0, places=2)
        hyb.update_grav_y_range(75.0, dt_s=0.015)
        self.assertLessEqual(hyb.grav_up_span_deg, 18.0)
        for _ in range(260):
            hyb.update_grav_y_range(5.0, dt_s=0.015)
        self.assertLess(hyb.grav_up_span_deg, 13.0)

    def test_non_blocking_click_and_hires_scroll_units(self):
        _ensure_evdev_stub()
        from daemon.uinput_abs import AbsolutePointer
        from daemon.uinput_mouse import VirtualMouse

        ptr = object.__new__(AbsolutePointer)
        ui_mock = MagicMock()
        ptr.ui = ui_mock
        ptr._timers = []
        t0 = time.perf_counter()
        ptr.click_left(hold_s=0.045, non_blocking=True)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(elapsed_ms, 15.0)
        deadline = time.perf_counter() + 0.5
        while ui_mock.write.call_count < 2 and time.perf_counter() < deadline:
            time.sleep(0.01)
        self.assertGreaterEqual(ui_mock.write.call_count, 2)
        ptr.close()

        vm = object.__new__(VirtualMouse)
        vm.ui = MagicMock()
        vm._hires_accum = 0
        vm.scroll_hires(60)
        vm.scroll_hires(60)
        self.assertEqual(vm._hires_accum, 0)
        vm.scroll_hires(-120)
        self.assertEqual(vm._hires_accum, 0)

    def test_v24_hw_flags_bit2_and_bit3(self):
        dec = IntentDecoder("/tmp/does_not_exist_intent.onnx")
        dec.set_rest_gravity(0.0, 0.0, 1.0)
        for i in range(18):
            dec.push_frame(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 20.0, now=1.0 + i * 0.015, hw_flags=0)
            dec.step(1.0 + i * 0.015)

        # bit2 (hw_tap_any=0x04) fires while calm
        dec.push_frame(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 220.0, now=1.30, hw_flags=0x04)
        out = dec.step(1.30)
        self.assertEqual(out["event"], "left_click")

        # bit3 (pdm_click=0x08) requires >= 65 mg contact bump (rejects 38-55 mg idle crackles,
        # catches soft taps & nail clicks!).
        dec2 = IntentDecoder("/tmp/does_not_exist_intent.onnx")
        dec2.set_rest_gravity(0.0, 0.0, 1.0)
        for i in range(18):
            dec2.push_frame(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 20.0, now=1.0 + i * 0.015, hw_flags=0)
            dec2.step(1.0 + i * 0.015)
        dec2.push_frame(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 40.0, now=1.30, hw_flags=0x08)
        self.assertIsNone(dec2.step(1.30)["event"])
        dec2.push_frame(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 80.0, now=1.33, hw_flags=0x08)
        self.assertEqual(dec2.step(1.33)["event"], "left_click")

    def test_vqf_tracker_interface_and_factory(self):
        from daemon.filters import GravityTracker, create_gravity_tracker, vqf_available

        self.assertIsInstance(create_gravity_tracker("madgwick"), GravityTracker)
        trk = create_gravity_tracker("vqf")
        trk.init_from_accel(0.0, 0.0, 1.0)
        for _ in range(10):
            trk.update(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.015, still=True)
        ux, uy, uz = trk.gravity_body()
        norm = math.sqrt(ux * ux + uy * uy + uz * uz)
        self.assertAlmostEqual(norm, 1.0, places=3)
        self.assertGreater(uz, 0.95)
        self.assertAlmostEqual(trk.yaw_dps(0.0, 0.0, 30.0), 30.0, delta=2.0)
        trk.q = [1.0, 0.0, 0.0, 0.0]
        self.assertEqual(len(trk.q), 4)
        if vqf_available():
            self.assertEqual(type(trk).__name__, "VQFTracker")
            # Switching BLE rate (67 Hz -> 33 Hz) while tilted 60 deg must NOT snap back to flat!
            th = math.radians(60.0)
            ax, ay, az = 0.0, math.sin(th), math.cos(th)
            trk.init_from_accel(ax, ay, az)
            for _ in range(15):
                trk.update(0.0, 0.0, 0.0, ax, ay, az, 0.015)
            prev = trk.gravity_body()
            max_jump = 0.0
            for _ in range(30):
                trk.update(0.0, 0.0, 0.0, ax, ay, az, 0.030)
                cur = trk.gravity_body()
                dot = max(-1.0, min(1.0, sum(a * b for a, b in zip(prev, cur))))
                max_jump = max(max_jump, math.degrees(math.acos(dot)))
                prev = cur
            self.assertLess(max_jump, 2.0)

    def test_audit_regressions_right_click_window_vertical_gyro_stuck_btn_and_sync_pos(self):
        # 1. Right-click must NOT open left-click double-tap follow-up window
        dec = IntentDecoder("/tmp/does_not_exist_intent.onnx", invariant_tap_enabled=True)
        dec.set_rest_gravity(0.0, 0.0, 1.0)
        dec.handshake_mode = True
        dec.last_tap_at = 1.00
        # last_left_tap_at remains -999.0 -> must NOT be in double-tap window
        self.assertLess(dec.last_left_tap_at, 0.0)

        # 2. Near-vertical hand must NOT produce NaN or sudden zero in project_gravity_aligned_gyro
        gy_w, gp_w, gr_w = project_gravity_aligned_gyro(10.0, 20.0, 30.0, 0.99, 0.05, 0.05)
        self.assertTrue(all(math.isfinite(v) for v in (gy_w, gp_w, gr_w)))

        # 3. AbsolutePointer.close() must release any button still held down
        _ensure_evdev_stub()
        from daemon.uinput_abs import AbsolutePointer
        ptr = object.__new__(AbsolutePointer)
        ui_mock = MagicMock()
        ptr.ui = ui_mock
        ptr._timers = []
        ptr._async_handles = []
        ptr._btn_left_down = True
        ptr._btn_right_down = False
        ptr.close()
        self.assertGreaterEqual(ui_mock.write.call_count, 1)

    def test_voice_enter_trigger_and_handshake_double_tap_enter(self):
        from daemon.daktil_voice import extract_voice_enter_command

        self.assertEqual(extract_voice_enter_command("best pizza near me send."), ("best pizza near me", True))
        self.assertEqual(extract_voice_enter_command("hello world, press enter!"), ("hello world", True))
        self.assertEqual(extract_voice_enter_command("enter"), ("", True))
        self.assertEqual(extract_voice_enter_command("send"), ("", True))
        self.assertEqual(extract_voice_enter_command("sender email address"), ("sender email address", False))
        # Mid-sentence "enter" / "send" MUST stay untouched; only the final trailing one triggers & strips!
        self.assertEqual(
            extract_voice_enter_command("I am trying to do the enter thing and it worked enter."),
            ("I am trying to do the enter thing and it worked", True),
        )
        self.assertEqual(
            extract_voice_enter_command("I tried to hit enter in the middle of a sentence"),
            ("I tried to hit enter in the middle of a sentence", False),
        )

        # Handshake single tap waits then emits right_click
        dec = IntentDecoder("/tmp/does_not_exist_intent.onnx", hs_double_tap_enter_s=0.30, roll_dwell_s=0.0, cooldown_s=0.13)
        for i in range(15):
            dec.push_frame(0, 0, 0, 0.0, 0.92, 0.39, 0.01, 0.01, 0.01, 20.0, now=i * 0.015)
            dec.step(i * 0.015)
        self.assertTrue(dec.handshake_mode)
        dec.push_frame(5, 5, -3, 0.0, 0.92, 0.39, 0.35, -0.35, 0.25, 1100.0, now=0.50)
        self.assertIsNone(dec.step(0.50)["event"])
        dec.push_frame(0, 0, 0, 0.0, 0.92, 0.39, 0.01, 0.01, 0.01, 20.0, now=0.82)
        self.assertEqual(dec.step(0.82)["event"], "right_click")

        # Handshake double tap emits press_enter (NEVER right_click!)
        dec.push_frame(5, 5, -3, 0.0, 0.92, 0.39, 0.35, -0.35, 0.25, 1100.0, now=1.20)
        self.assertIsNone(dec.step(1.20)["event"])
        for k in range(1, 8):
            dec.push_frame(0, 0, 0, 0.0, 0.92, 0.39, 0.01, 0.01, 0.01, 20.0, now=1.20 + k * 0.02)
            self.assertIsNone(dec.step(1.20 + k * 0.02)["event"])
        dec.push_frame(5, 5, -3, 0.0, 0.92, 0.39, 0.38, -0.35, 0.25, 1150.0, now=1.38)
        self.assertEqual(dec.step(1.38)["event"], "press_enter")

    def test_handshake_roll_rewinds_cursor_and_settles_scroll_zero(self):
        dec = IntentDecoder("/tmp/does_not_exist_intent.onnx", roll_dwell_s=0.50)
        # 1. Aiming flat on target button at (640, 360)
        for k in range(15):
            t = k * 0.02
            dec.push_frame(0, 0, 0, 0.0, 0.05, 0.99, 0.0, 0.0, 0.0, 10.0, now=t, cursor_x=640, cursor_y=360)
            dec.step(t)
        # 2. User starts rolling sideways (0.20..0.44 s): cursor drifts off target to (820, 410)
        for k in range(12):
            t = 0.30 + k * 0.02
            uy = 0.40 + k * 0.03
            uz = math.sqrt(max(0.01, 1.0 - uy * uy))
            dec.push_frame(120, 0, 0, 0.0, uy, uz, 0.0, 0.0, 0.0, 15.0, now=t, cursor_x=640 + k * 15, cursor_y=360 + k * 4)
            dec.step(t)
        # 3. Hand reaches side posture (|uy| >= 0.72) -> freezes immediately during dwell
        rw_seen = None
        for k in range(30):
            t = 0.56 + k * 0.02
            out_step = dec.push_frame(0, 0, 0, 0.08, 0.85, 0.52, 0.0, 0.0, 0.0, 10.0, now=t, cursor_x=860, cursor_y=430)
            out = dec.step(t)
            self.assertTrue(out["frozen"])
            if out["rewind_xy"] is not None:
                rw_seen = out["rewind_xy"]
                break
        self.assertTrue(dec.handshake_mode)
        self.assertIsNotNone(rw_seen)
        # Must snap all the way back to the button at (640, 360), NOT drifted (860, 430)!
        self.assertAlmostEqual(rw_seen[0], 640.0, delta=5.0)
        self.assertAlmostEqual(rw_seen[1], 360.0, delta=5.0)
        # 4. Wrist finishes settling by 15 deg during first 0.25s -> scroll tilt stays 0 deg (zero phantom scroll!)
        t_settle = t + 0.15
        dec.push_frame(0, 0, 0, 0.32, 0.85, 0.42, 0.0, 0.0, 0.0, 10.0, now=t_settle, cursor_x=640, cursor_y=360)
        self.assertAlmostEqual(dec.last_scroll_tilt_deg, 0.0, delta=0.1)

    def test_handshake_waits_1s_before_arming_scroll(self):
        dec = IntentDecoder(
            "/tmp/does_not_exist_intent.onnx",
            roll_dwell_s=0.0,
            hs_double_tap_enter_s=0.30,
            hs_scroll_delay_s=1.0,
            cooldown_s=0.13,
        )
        # Enter handshake at t=1.0 -> scroll must stay OFF for full 1.0s even if wrist tilts!
        dec.push_frame(0, 0, 0, 0.0, 0.90, 0.43, 0.0, 0.0, 0.0, 10.0, now=1.0)
        o0 = dec.step(1.0)
        self.assertTrue(o0["handshake_mode"])
        self.assertFalse(o0["scroll_mode"])

        dec.push_frame(0, 0, 0, 0.40, 0.88, 0.25, 0.0, 0.0, 0.0, 10.0, now=1.6)
        o1 = dec.step(1.6)
        self.assertTrue(o1["handshake_mode"])
        self.assertFalse(o1["scroll_mode"])
        self.assertAlmostEqual(dec.last_scroll_tilt_deg, 0.0, delta=0.1)

        # No tap by t=2.05 -> scroll arms with current angle as 0 deg (no instant jump!)
        dec.push_frame(0, 0, 0, 0.40, 0.88, 0.25, 0.0, 0.0, 0.0, 10.0, now=2.05)
        o2 = dec.step(2.05)
        self.assertTrue(o2["scroll_mode"])
        self.assertAlmostEqual(dec.last_scroll_tilt_deg, 0.0, delta=0.1)

        # Tapping while scrolling disarms scroll immediately and suppresses for 1.0s!
        dec.push_frame(5, 5, -3, 0.40, 0.88, 0.25, 0.35, -0.35, 0.25, 1100.0, now=2.30)
        o3 = dec.step(2.30)
        self.assertFalse(o3["scroll_mode"])
        dec.push_frame(0, 0, 0, 0.40, 0.88, 0.25, 0.0, 0.0, 0.0, 10.0, now=2.62)
        o4 = dec.step(2.62)
        self.assertEqual(o4["event"], "right_click")
        self.assertFalse(o4["scroll_mode"])

    def test_quick_roll_tap_return_flushes_right_click_and_voice_rewinds_pre_lift(self):
        # 1. Roll sideways (0.50s), tap once, return flat (0.18s) -> right_click MUST NOT be lost!
        dec = IntentDecoder(
            "/tmp/does_not_exist_intent.onnx",
            roll_dwell_s=0.10,
            roll_exit_dwell_s=0.10,
            hs_double_tap_enter_s=0.40,
            cooldown_s=0.13,
        )
        for k in range(8):
            t = k * 0.03
            dec.push_frame(0, 0, 0, 0.0, 0.92, 0.39, 0.0, 0.0, 0.0, 10.0, now=t)
            dec.step(t)
        self.assertTrue(dec.handshake_mode)
        # Single tap at t=0.50 starts pending right_click (0.40s window)
        dec.push_frame(5, 5, -3, 0.0, 0.92, 0.39, 0.35, -0.35, 0.25, 1100.0, now=0.50)
        self.assertIsNone(dec.step(0.50)["event"])
        # Immediately flatten hand back (exit happens at ~0.62s, BEFORE 0.90s!)
        evs = []
        for k in range(1, 8):
            t = 0.50 + k * 0.03
            dec.push_frame(0, 0, 0, 0.0, 0.05, 0.99, 0.0, 0.0, 0.0, 10.0, now=t)
            evs.append(dec.step(t)["event"])
        self.assertFalse(dec.handshake_mode)
        self.assertIn("right_click", evs)

        # 2. Voice lift from (320, 240) drifting to (500, 100) during lift -> rewinds back to (320, 240)!
        dec.reset_transient()
        for k in range(10):
            t = k * 0.03
            dec.push_frame(0, 0, 0, 0.05, 0.0, 0.99, 0.0, 0.0, 0.0, 10.0, now=t, cursor_x=320, cursor_y=240)
            dec.step(t)
        for k in range(10):
            t = 0.30 + k * 0.03
            ux = 0.35 + k * 0.04
            uz = math.sqrt(max(0.01, 1.0 - ux * ux))
            dec.push_frame(40, 0, 0, ux, 0.0, uz, 0.0, 0.0, 0.0, 10.0, now=t, cursor_x=320 + k * 18, cursor_y=240 - k * 14)
            dec.step(t)
        rw_voice = None
        for k in range(15):
            t = 0.62 + k * 0.03
            dec.push_frame(0, 0, 0, 0.90, 0.0, 0.43, 0.0, 0.0, 0.0, 10.0, now=t, cursor_x=520, cursor_y=80)
            out = dec.step(t)
            self.assertTrue(out["frozen"])
            if out["event"] == "notype_voice":
                rw_voice = out["rewind_xy"]
                break
        self.assertIsNotNone(rw_voice)
        self.assertAlmostEqual(rw_voice[0], 320.0, delta=5.0)
        self.assertAlmostEqual(rw_voice[1], 240.0, delta=5.0)

    def test_soft_side_tap_and_double_tap_after_rebound_shockwave(self):
        dec = IntentDecoder(
            "/tmp/does_not_exist_intent.onnx",
            invariant_tap_enabled=True,
            roll_dwell_s=0.50,
            roll_exit_dwell_s=0.18,
            hs_double_tap_enter_s=0.30,
            cooldown_s=0.13,
        )
        # Calm baseline on target (~10 mg jerk, ~5 dps gyro)
        for k in range(20):
            t = k * 0.015
            dec.push_frame(3, 2, -2, 0.0, 0.0, 1.0, 0.01, 0.01, 0.01, 10.0, now=t)
            self.assertIsNone(dec.step(t)["event"])
        # Soft side/pad tap (220 mg peak jerk, tiny 0.12g mean accel) MUST fire left_click!
        t_soft = 20 * 0.015
        dec.push_frame(35, 10, -15, 0.0, 0.0, 1.0, 0.08, 0.06, 0.07, 220.0, now=t_soft)
        self.assertEqual(dec.step(t_soft)["event"], "left_click")

        # Hard Tap 1 (1500 mg) followed by gyro shockwave (130 dps), then silicon-confirmed Tap 2 (hw=5)
        for k in range(40):
            t = 1.0 + k * 0.015
            dec.push_frame(2, 2, -1, 0.0, 0.0, 1.0, 0.01, 0.01, 0.01, 10.0, now=t)
            dec.step(t)
        dec.push_frame(80, 60, -40, 0.0, 0.0, 1.0, 0.9, -0.8, 0.5, 1500.0, now=2.00, hw_flags=5)
        self.assertEqual(dec.step(2.00)["event"], "left_click")
        for k in range(1, 14):
            t = 2.00 + k * 0.015
            dec.push_frame(90, 70, -60, 0.0, 0.0, 1.0, 0.2, 0.1, 0.1, 90.0, now=t)
            dec.step(t)
        dec.push_frame(95, 75, -55, 0.0, 0.0, 1.0, 0.9, -0.7, 0.5, 1450.0, now=2.22, hw_flags=5)
        self.assertEqual(dec.step(2.22)["event"], "left_click")

    def test_steep_fast_scroll_up_never_exits_to_mic(self):
        dec = IntentDecoder(
            "/tmp/does_not_exist_intent.onnx",
            roll_dwell_s=0.10,
            roll_exit_dwell_s=0.10,
            voice_dwell_s=0.10,
            hs_scroll_delay_s=0.0,
        )
        # Enter Handshake/Scroll sideways
        for k in range(8):
            t = k * 0.03
            dec.push_frame(0, 0, 0, 0.0, 0.90, 0.43, 0.0, 0.0, 0.0, 10.0, now=t)
            dec.step(t)
        self.assertTrue(dec.handshake_mode)
        self.assertTrue(dec.scroll_mode)
        # Tilt steeply UP for fast scroll (ux=0.86, uy=0.43, uz=0.26 -> |uy| < 0.50, BUT roll is STILL sideways!)
        for k in range(25):
            t = 0.50 + k * 0.03
            dec.push_frame(0, 0, 0, 0.86, 0.43, 0.26, 0.0, 0.0, 0.0, 10.0, now=t)
            out = dec.step(t)
            self.assertTrue(dec.handshake_mode)
            self.assertNotEqual(out["event"], "notype_voice")
        # Return genuinely flat -> exits cleanly, and voice stays locked out for 0.60s!
        for k in range(10):
            t = 1.50 + k * 0.03
            dec.push_frame(0, 0, 0, 0.0, 0.10, 0.99, 0.0, 0.0, 0.0, 10.0, now=t)
            dec.step(t)
        self.assertFalse(dec.handshake_mode)
        for k in range(8):
            t = 1.82 + k * 0.03
            dec.push_frame(0, 0, 0, 0.90, 0.05, 0.43, 0.0, 0.0, 0.0, 10.0, now=t)
            self.assertNotEqual(dec.step(t)["event"], "notype_voice")

    def test_scroll_hires_clears_accum_on_direction_reversal(self):
        from evdev import ecodes as e
        from daemon.uinput_mouse import VirtualMouse

        class _Spy:
            def __init__(self):
                self.ev = []
            def write(self, t, c, v):
                self.ev.append((t, c, v))
            def syn(self):
                pass

        m = object.__new__(VirtualMouse)
        m._hires_accum = 0
        m.ui = _Spy()
        # Build +105 leftover UP debt (just short of +120 detent)
        for _ in range(35):
            m.scroll_hires(3)
        self.assertEqual(m._hires_accum, 105)
        m.ui.ev.clear()
        # Reverse DOWN (-4 x 35 = -140) -> MUST clear +105 debt immediately and emit REL_WHEEL = -1!
        for _ in range(35):
            m.scroll_hires(-4)
        wheels = [v for _, c, v in m.ui.ev if c == e.REL_WHEEL]
        self.assertEqual(wheels, [-1])

    def test_smart_settle_anchor_beats_thumb_reach_recoil(self):
        dec = IntentDecoder("/tmp/does_not_exist_intent.onnx", invariant_tap_enabled=True)
        # 1. Index finger stops calmly on small target at (500, 300) for 0.24s
        for k in range(16):
            t = k * 0.015
            dec.push_frame(3, 2, -2, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 10.0, now=t, cursor_x=500, cursor_y=300)
            dec.step(t)
        # 2. Thumb reaches over -> index finger recoils 32 px to (532, 314), then acoustic tap fires
        t_tap = 0.26
        dec.push_frame(28, 12, -20, 0.0, 0.0, 1.0, 0.05, 0.05, 0.05, 95.0, now=t_tap, cursor_x=532, cursor_y=314, hw_flags=0x08)
        out = dec.step(t_tap)
        self.assertEqual(out["event"], "left_click")
        # MUST snap straight back onto the button at (500, 300)!
        self.assertEqual(out["rewind_xy"], (500.0, 300.0))

    def test_soft_micro_clutch_absorbs_wobble_and_releases_smoothly(self):
        lin = Linear2DPointer(1366, 768)
        hyb = HybridPointerDecoder(lin, "/tmp/does_not_exist_sb.onnx", 1366, 768)
        hyb.clutch_break_px = 18.0
        hyb.pos_x = hyb.display_x = 500.0
        hyb.pos_y = hyb.display_y = 300.0
        # Tiny wobble leaving stillness (10 dps for 3 frames ~ 6 px) -> cursor stays 100% frozen!
        for _ in range(3):
            out = hyb.step_ortho(0.0, 0.0, 10.0, dt_s=0.015, u_grav=(0.0, 0.0, 1.0))
            self.assertEqual(out["dx"], 0)
            self.assertEqual(out["x"], 500.0)
        # Continued deliberate push past 18 px -> releases smoothly from 500.0 with zero jump!
        moved = False
        for _ in range(15):
            out = hyb.step_ortho(0.0, 0.0, 14.0, dt_s=0.015, u_grav=(0.0, 0.0, 1.0))
            if out["dx"] != 0:
                self.assertLess(abs(out["x"] - 500.0), 12.0)
                moved = True
                break
        self.assertTrue(moved)


if __name__ == "__main__":
    unittest.main()
