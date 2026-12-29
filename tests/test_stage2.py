"""Unit tests for Stage 2 gravity-anchored vertical controller."""
import unittest

from daemon.vertical_controller import VerticalCalibrator, VerticalController


class TestVerticalController(unittest.TestCase):
    def test_rest_stays_at_center(self):
        vc = VerticalController(screen_h=768)
        y, dy, eff = vc.step(0.0, 0.03, px_per_deg_y=56.0, sign_y=-1)
        self.assertAlmostEqual(y, 384.0, delta=0.5)
        self.assertEqual(dy, 0)
        self.assertEqual(eff, 0.0)

    def test_pitch_up_moves_toward_top(self):
        vc = VerticalController(screen_h=768)
        for _ in range(30):
            y, _, _ = vc.step(6.0, 0.03, px_per_deg_y=56.0, sign_y=-1)
        self.assertLess(y, 120.0)

    def test_pitch_down_moves_toward_bottom(self):
        vc = VerticalController(screen_h=768)
        for _ in range(30):
            y, _, _ = vc.step(-6.0, 0.03, px_per_deg_y=56.0, sign_y=-1)
        self.assertGreater(y, 650.0)

    def test_edge_clamp_auto_recenter(self):
        vc = VerticalController(screen_h=768)
        # Push well past TOP edge (+20 deg when half_deg ~ 6.9 deg)
        for _ in range(20):
            y, _, eff = vc.step(20.0, 0.03, px_per_deg_y=56.0, sign_y=-1)
        self.assertAlmostEqual(y, 0.0, delta=2.0)
        self.assertGreater(vc.pitch_offset, 10.0)
        # Small reverse turn immediately moves off the edge
        y2, _, _ = vc.step(17.0, 0.03, px_per_deg_y=56.0, sign_y=-1)
        self.assertGreater(y2, y)

    def test_glide_deadband_blocks_tiny_shiver(self):
        vc = VerticalController(screen_h=768)
        vc.target_y = vc.display_y + 2.0
        self.assertIsNone(vc.glide(1.0 / 120.0, deadband_px=3.0))
        vc.target_y = vc.display_y + 25.0
        out = vc.glide(1.0 / 120.0, deadband_px=3.0)
        self.assertIsNotNone(out)
        self.assertGreater(out, 384)

    def test_gravity_calibrator_works_at_any_mount_angle(self):
        cal = VerticalCalibrator(phase_s=0.5)
        # Resting pod tilted diagonally on wrist
        g_rest = (0.3, 0.2, 0.93)
        cal.start(0.0, g_rest)
        # Comfortable gentle UP tilt (~10 deg diagonal)
        t = 0.0
        res = None
        while cal.phase_idx == 0 and cal.active:
            t += 0.05
            res = cal.push(t, (0.42, 0.30, 0.85))
        # Comfortable gentle DOWN tilt (~10 deg diagonal)
        while cal.active:
            t += 0.05
            res = cal.push(t, (0.18, 0.10, 0.98))
        self.assertIsNotNone(res)
        self.assertTrue(res["ok"])

        vc = VerticalController(screen_h=768)
        vc.set_gravity_cal(res)
        y_rest, _, _ = vc.step_gravity(g_rest, 0.03)
        self.assertAlmostEqual(y_rest, 384.0, delta=2.0)
        for _ in range(30):
            y_up, _, _ = vc.step_gravity((0.42, 0.30, 0.85), 0.03)
        self.assertLess(y_up, 40.0)
        for _ in range(40):
            y_dn, _, _ = vc.step_gravity((0.18, 0.10, 0.98), 0.03)
        self.assertGreater(y_dn, 725.0)

    def test_functional_calibrator_diagonal_wrist_mount(self):
        import math
        import numpy as np
        from daemon.functional_calib import FunctionalCalibrator

        # Simulate arbitrary sensor mount rotated 37 deg yaw + 20 deg roll on wrist
        ty, tr = math.radians(37.0), math.radians(20.0)
        Rz = np.array([[math.cos(ty), -math.sin(ty), 0], [math.sin(ty), math.cos(ty), 0], [0, 0, 1]])
        Rx = np.array([[1, 0, 0], [0, math.cos(tr), -math.sin(tr)], [0, math.sin(tr), math.cos(tr)]])
        R_true = Rx @ Rz  # sensor->hand true rotation; inverse maps hand->sensor

        def to_sensor(v):
            return R_true.T @ np.array(v, dtype=np.float64)

        def pitch_grav(deg):
            r = math.radians(deg)
            return [-math.sin(r), 0.0, math.cos(r)]

        cal = FunctionalCalibrator(phase_s=0.5)
        cal.start(0.0, to_sensor([0.0, 0.0, 1.0]))
        t = 0.0
        res = None
        # Phase 1: BOTTOM rest (0 deg)
        while cal.phase_idx == 0 and cal.active:
            t += 0.05
            res = cal.push(t, to_sensor([0.0, 0.0, 0.0]), to_sensor(pitch_grav(0.0)))
        # Phase 2: gentle +12 deg UP lift (in NWU: tilting fingers UP is -Y gyro)
        t_up0 = t
        while cal.phase_idx == 1 and cal.active:
            t += 0.05
            g = to_sensor([0.0, -35.0, 0.0]) if (t - t_up0) < 0.25 else to_sensor([0.0, 0.0, 0.0])
            res = cal.push(t, g, to_sensor(pitch_grav(12.0)))
        # Phase 3: relax back to BOTTOM (0 deg, +Y gyro)
        t_dn0 = t
        while cal.active:
            t += 0.05
            g = to_sensor([0.0, 35.0, 0.0]) if (t - t_dn0) < 0.25 else to_sensor([0.0, 0.0, 0.0])
            res = cal.push(t, g, to_sensor(pitch_grav(0.0)))

        self.assertIsNotNone(res)
        self.assertTrue(res["ok"])
        R_est = np.asarray(res["R"])
        self.assertAlmostEqual(float(np.linalg.det(R_est)), 1.0, places=4)
        self.assertLess(float(np.linalg.norm(R_est @ R_est.T - np.eye(3))), 1e-4)
        self.assertGreater(res["pca_explained"], 0.95)
        self.assertAlmostEqual(res["range_deg"], 12.0, delta=1.5)

        vc = VerticalController(screen_h=768)
        vc.set_func_cal(res)
        for _ in range(40):
            y_btm, _, _ = vc.step_functional(to_sensor(pitch_grav(0.0)), 0.03, sign_y=1, rest_at_bottom=True)
        for _ in range(40):
            y_mid, _, _ = vc.step_functional(to_sensor(pitch_grav(7.9)), 0.03, sign_y=1, rest_at_bottom=True)
        for _ in range(40):
            y_top, _, _ = vc.step_functional(to_sensor(pitch_grav(12.0)), 0.03, sign_y=1, rest_at_bottom=True)
        self.assertGreater(y_btm, 745.0)
        self.assertAlmostEqual(y_mid, 384.0, delta=30.0)
        self.assertLess(y_top, 20.0)

    def test_rest_at_bottom_desk_ergonomics(self):
        import math
        import numpy as np
        vc = VerticalController(screen_h=768)
        vc.set_func_cal({"ok": True, "R": np.eye(3).tolist(), "p_mid_deg": 0.0, "half_deg": 6.0})
        def pg(d):
            r = math.radians(d)
            return (-math.sin(r), 0.0, math.cos(r))
        # Rest flat on desk (0 deg) -> BOTTOM (y = 767)
        for _ in range(40):
            y_rest, _, _ = vc.step_functional(pg(0.0), 0.03, sign_y=1, rest_at_bottom=True)
        self.assertGreater(y_rest, 755.0)
        # Progressive curve (lin ** 1.35) hits CENTER (y ~ 384) at ~7.9 deg
        for _ in range(40):
            y_mid, _, _ = vc.step_functional(pg(7.9), 0.03, sign_y=1, rest_at_bottom=True)
        self.assertAlmostEqual(y_mid, 384.0, delta=25.0)
        # Lift comfortably (+12 deg) -> TOP (y ~ 0)
        for _ in range(40):
            y_top, _, _ = vc.step_functional(pg(12.0), 0.03, sign_y=1, rest_at_bottom=True)
        self.assertLess(y_top, 20.0)

    def test_signal_cleaner_spike_hysteresis_and_slew(self):
        from daemon.signal_pipeline import SignalCleaner

        sc = SignalCleaner(span_px=768.0, enter_lock_px=4.0, exit_lock_px=9.0, max_screens_per_s=2.6)
        sc.reset(0.5)
        # Single-frame huge spike must be rejected by 3-sample median!
        sc.update(0.5, 0.03)
        sc.update(0.5, 0.03)
        after_spike = sc.update(1.0, 0.03)
        self.assertAlmostEqual(after_spike, 0.5, delta=0.01)
        # Tiny 5 px jitter inside Schmitt hysteresis band (exit = 9 px) must stay locked!
        jitter = sc.update(0.5 + (5.0 / 768.0), 0.03)
        self.assertEqual(jitter, 0.5)
        # Sustained jump must be slew-rate limited (<= 2.6 * 0.03 = 0.078 per frame)
        prev = sc.out_norm
        for _ in range(3):
            cur = sc.update(1.0, 0.03)
            self.assertLessEqual(cur - prev, 2.6 * 0.03 + 1e-4)
            prev = cur
        # ZUPT stationary hold freezes output exactly
        held = sc.update(0.0, 0.03, stationary=True)
        self.assertEqual(held, prev)


if __name__ == "__main__":
    unittest.main()
