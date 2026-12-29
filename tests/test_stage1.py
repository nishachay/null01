"""Deterministic unit tests for Stage 1 calibration, ZUPT, and L/R aiming."""
import math
import unittest

from daemon.hand_pose import HandMapper, HandPoseTracker
from daemon.smoother import MotionPacer
from daemon.stage1_engine import DEFAULT_STAGE1_CFG, Stage1Engine


def _feed(engine, duration_s, gx, gy, gz, ax=0.0, ay=0.0, az=1.0, hz=31, t0=0.0):
    dt = 1.0 / hz
    n = int(round(duration_s * hz))
    dxs = []
    last_out = None
    for i in range(n):
        t = t0 + (i + 1) * dt
        ts_ms = int(round(t * 1000.0))
        dx, out = engine.process_sample(ts_ms, ax, ay, az, gx, gy, gz, now=t, hz=hz)
        dxs.append(dx)
        last_out = out
    return dxs, last_out, t0 + n * dt


class TestStage1Engine(unittest.TestCase):
    def test_defaults_match_handoff(self):
        self.assertEqual(DEFAULT_STAGE1_CFG["sign"], -1)
        self.assertGreaterEqual(DEFAULT_STAGE1_CFG["px_per_deg"], 21.0)
        self.assertLessEqual(DEFAULT_STAGE1_CFG["px_per_deg"], 35.0)
        self.assertEqual(DEFAULT_STAGE1_CFG["response_curve"], "linear")

    def test_init_with_custom_cfg(self):
        eng = Stage1Engine({"px_per_deg": 24, "deadzone": 1.2, "sign": -1})
        self.assertEqual(eng.cfg["px_per_deg"], 24.0)
        self.assertEqual(eng.cfg["deadzone"], 1.2)
        self.assertEqual(eng.cfg["sign"], -1)

    def test_variance_gate_rejects_moving_hand_at_connect(self):
        eng = Stage1Engine()
        # Simulate user swinging hand while picking up phone (Video 1 root cause)
        t = 0.0
        dt = 1.0 / 31.0
        for i in range(45):
            t += dt
            gz = 30.5 * math.sin(i * 0.45)  # high variance
            dx, out = eng.process_sample(int(t * 1000), 0.0, 0.0, 1.0, 0.0, 0.0, gz, now=t, hz=31)
            self.assertEqual(dx, 0)
            self.assertEqual(out["cal_state"], "calibrating")

        # Also reject constant steady rotation > 40 deg/s
        dxs, out, t = _feed(eng, 1.2, gx=0.0, gy=0.0, gz=55.0, t0=t)
        self.assertEqual(out["cal_state"], "calibrating")
        self.assertEqual(sum(abs(d) for d in dxs), 0)

        # Now hold still with realistic chip offset (-2.1 deg/s) -> should lock cleanly
        dxs, out, t = _feed(eng, 1.2, gx=0.4, gy=-0.7, gz=-2.1, t0=t)
        self.assertEqual(out["cal_state"], "locked")
        self.assertAlmostEqual(eng.bias[2], -2.1, places=1)
        self.assertEqual(sum(abs(d) for d in dxs), 0)

    def test_zero_resting_drift_for_30s(self):
        eng = Stage1Engine()
        t = 0.0
        _, out, t = _feed(eng, 1.2, gx=0.5, gy=-0.3, gz=-3.2, t0=t)
        self.assertEqual(out["cal_state"], "locked")

        # Rest still for 30s with tiny realistic gyro noise (+-0.6 deg/s)
        dt = 1.0 / 31.0
        total_px = 0
        for i in range(30 * 31):
            t += dt
            noise_x = 0.4 * math.sin(i * 0.7)
            noise_y = 0.3 * math.cos(i * 0.5)
            noise_z = 0.6 * math.sin(i * 1.1)
            dx, out = eng.process_sample(
                int(t * 1000), 0.0, 0.0, 1.0,
                0.5 + noise_x, -0.3 + noise_y, -3.2 + noise_z,
                now=t, hz=31,
            )
            total_px += abs(dx)
        self.assertEqual(total_px, 0)
        self.assertTrue(out["zupt_active"])
        self.assertAlmostEqual(out["yaw"], 0.0, delta=1.0)

    def test_zupt_tracks_thermal_drift(self):
        eng = Stage1Engine()
        t = 0.0
        _, out, t = _feed(eng, 1.2, gx=0.0, gy=0.0, gz=0.0, t0=t)
        self.assertEqual(out["cal_state"], "locked")

        # Slow thermal drift to +3.0 deg/s over 8 seconds while hand rests still
        dt = 1.0 / 31.0
        for i in range(8 * 31):
            t += dt
            drift = 3.0 * min(1.0, i / (5.0 * 31))
            eng.process_sample(int(t * 1000), 0.0, 0.0, 1.0, 0.0, 0.0, drift, now=t, hz=31)
        self.assertGreater(eng.bias[2], 2.5)
        self.assertLess(abs(eng.last_output["yaw"]), 0.6)

    def test_zupt_recovers_from_catastrophic_minus_30_bias(self):
        eng = Stage1Engine()
        # Simulate the exact Video 1 state: locked with bad +30.5 deg/s bias while raw gz = 0
        eng.cal_state = "locked"
        eng.bias = [0.0, 0.0, 30.5]
        eng.tracker.init_from_accel(0.0, 0.0, 1.0)

        # Hold truly dead still for 2.5s -> ZUPT self-healing pulls bias down to ~0
        _, out, _ = _feed(eng, 2.5, gx=0.0, gy=0.0, gz=0.0, t0=0.0)
        self.assertTrue(out["zupt_active"])
        self.assertAlmostEqual(eng.bias[2], 0.0, delta=0.5)
        self.assertAlmostEqual(out["active"], 0.0, delta=0.5)

    def test_wrist_pivot_left_right_polarity(self):
        eng = Stage1Engine()
        t = 0.0
        _, out, t = _feed(eng, 1.2, gx=0.0, gy=0.0, gz=0.0, t0=t)
        self.assertEqual(out["cal_state"], "locked")

        # Video 1 verified: pivot LEFT -> gz positive (+46 deg/s) -> REL_X MUST be negative
        dxs_left, _, t = _feed(eng, 0.35, gx=0.0, gy=0.0, gz=46.0, t0=t)
        self.assertLess(sum(dxs_left), -150)

        # Return to rest
        _, _, t = _feed(eng, 0.25, gx=0.0, gy=0.0, gz=0.0, t0=t)

        # Pivot RIGHT -> gz negative (-60 deg/s) -> REL_X MUST be positive
        dxs_right, _, t = _feed(eng, 0.35, gx=0.0, gy=0.0, gz=-60.0, t0=t)
        self.assertGreater(sum(dxs_right), 200)

    def test_axis_verifier_detects_gz_and_negative_sign(self):
        eng = Stage1Engine()
        t = 0.0
        _, out, t = _feed(eng, 1.2, gx=0.0, gy=0.0, gz=0.0, t0=t)
        self.assertEqual(out["cal_state"], "locked")

        eng.start_axis_verify(t)
        # Pivot LEFT (+45 deg/s on gz) then settle
        _, _, t = _feed(eng, 0.45, gx=0.0, gy=0.0, gz=45.0, t0=t)
        _, out, t = _feed(eng, 0.6, gx=0.0, gy=0.0, gz=0.0, t0=t)
        res = out["axis_verify"]["result"]
        self.assertIsNotNone(res)
        self.assertTrue(res["ok"])
        self.assertEqual(res["dominant_axis"], "gz")
        self.assertEqual(res["recommended_sign"], -1)

    def test_motion_pacer_preserves_total_pixels_smoothly(self):
        pacer = MotionPacer(target_hz=120.0)
        self.assertEqual(pacer.push(16, 0.032), 0)
        steps = [pacer.tick(1.0 / 120.0) for _ in range(5)]
        self.assertEqual(sum(steps), 16)
        self.assertTrue(all(0 < s < 16 for s in steps[:3]))
        # Disabled mode passes raw delta directly
        pacer.enabled = False
        self.assertEqual(pacer.push(-9, 0.032), -9)

    def test_hand_mapper_and_fusion_pose(self):
        mapper = HandMapper(screen_w=1366, screen_h=768, phase_s=0.5)
        mapper.start(0.0)
        dt = 1.0 / 33.0
        t = 0.0
        res = None
        # Phase 1: LEFT (+gz for ~0.55s -> ~25 deg left)
        while mapper.phase_idx == 0 and mapper.active:
            t += dt
            res = mapper.push(t, dt, 0.0, 0.0, 45.0, 0.0, 0.0, 1.0)
        # Phase 2: RIGHT (-gz at -80 deg/s -> crosses center to ~20 deg right)
        while mapper.phase_idx == 1 and mapper.active:
            t += dt
            res = mapper.push(t, dt, 0.0, 0.0, -80.0, 0.0, 0.0, 1.0)
        # Phase 3: UP (+gy)
        while mapper.active:
            t += dt
            res = mapper.push(t, dt, 0.0, 40.0, 0.0, -0.4, 0.0, 0.9)
        self.assertIsNotNone(res)
        self.assertTrue(res["ok"])
        hm = res["hand_map"]
        self.assertEqual(hm["yaw_axis"], 2)
        self.assertEqual(hm["yaw_sign"], -1)
        self.assertEqual(hm["pitch_axis"], 1)
        self.assertEqual(hm["screen_w"], 1366)
        self.assertGreater(hm["rec_px_per_deg"], 15.0)
        tracker = HandPoseTracker(hm, sample_rate=33.0)
        # First sample in flat mount -> right-handed det=+1, EXACT (0, 0, 0) rest pose
        import numpy as np
        self.assertAlmostEqual(float(np.linalg.det(tracker.R)), 1.0, places=5)
        rest_pose = tracker.update(0.0, 0.0, 0.0, -0.03, 0.06, 0.998, dt, stationary=True)
        self.assertAlmostEqual(rest_pose["roll"], 0.0, delta=0.5)
        self.assertAlmostEqual(rest_pose["pitch"], 0.0, delta=0.5)
        self.assertAlmostEqual(rest_pose["yaw"], 0.0, delta=0.5)
        # 3 seconds of ZUPT rest with noise -> MUST stay at exact 0.0 deg
        for _ in range(100):
            rp = tracker.update(0.4, -0.5, 0.3, -0.03, 0.06, 0.998, dt, stationary=True)
        self.assertAlmostEqual(rp["yaw"], 0.0, delta=0.5)
        self.assertAlmostEqual(rp["roll"], 0.0, delta=1.0)
        # Default hand map must ALSO have det == +1 (never flipped upside-down!)
        default_tracker = HandPoseTracker()
        self.assertAlmostEqual(float(np.linalg.det(default_tracker.R)), 1.0, places=5)
        dp = default_tracker.update(0.0, 0.0, 0.0, -0.03, 0.06, 0.998, dt, stationary=True)
        self.assertAlmostEqual(dp["roll"], 0.0, delta=0.5)
        pose = tracker.update(0.0, 0.0, -30.0, -0.03, 0.06, 0.998, dt)
        self.assertIn("yaw", pose)


if __name__ == "__main__":
    unittest.main()
