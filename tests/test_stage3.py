"""Unit tests for Stage 3 lg-magic (omega x p) roll-locked 2D EV_ABS controller."""
import math
import unittest

from daemon.stage3_controller import Stage3Controller, decompose_lg_magic_rates


class TestStage3Controller(unittest.TestCase):
    def test_roll_around_pointing_axis_is_exact_zero(self):
        # Arbitrary rolled gravity vector (45 deg wrist roll!)
        g_body = (0.16, 0.70, 0.696)
        R = [
            [-0.79, 0.14, -0.59],
            [-0.61, -0.19, 0.77],
            [0.0, 0.97, 0.24],
        ]
        p = R[0]
        pn = math.sqrt(sum(c * c for c in p))
        pu = tuple(c / pn for c in p)
        pure_roll = tuple(95.0 * c for c in pu)
        rx, ry, rr = decompose_lg_magic_rates(pure_roll, g_body, R)
        self.assertAlmostEqual(rx, 0.0, places=5)
        self.assertAlmostEqual(ry, 0.0, places=5)
        self.assertAlmostEqual(rr, 95.0, places=3)

    def test_turn_right_and_lift_up_signs_are_exact(self):
        R = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
        g = (0.0, 0.0, 1.0)
        # Turn RIGHT: omega = (0, 0, -40)
        rx, ry, rr = decompose_lg_magic_rates((0.0, 0.0, -40.0), g, R)
        self.assertAlmostEqual(rx, 40.0, places=4)
        self.assertAlmostEqual(ry, 0.0, places=5)
        self.assertAlmostEqual(rr, 0.0, places=5)
        # Lift UP: omega = (0, -35, 0) -> screen Y decreases (-35)
        rx2, ry2, rr2 = decompose_lg_magic_rates((0.0, -35.0, 0.0), g, R)
        self.assertAlmostEqual(rx2, 0.0, places=5)
        self.assertAlmostEqual(ry2, -35.0, places=4)
        self.assertAlmostEqual(rr2, 0.0, places=5)

    def test_diagonal_move_and_stop(self):
        c = Stage3Controller(screen_w=1366, screen_h=768)
        c.reset(0.5, 0.5)
        # Combined turn RIGHT (gz=-30) + lift UP (gy=-25)
        for _ in range(15):
            out = c.step(
                gyro_dps=(0.0, -25.0, -30.0),
                g_body=(0.0, 0.0, 1.0),
                R=[[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                dt_s=0.03,
                sign_x=1,
                sign_y=1,
            )
        self.assertGreater(out["sim_x"], 0.58)
        self.assertLess(out["sim_y"], 0.42)
        sx, sy = out["sim_x"], out["sim_y"]
        for _ in range(30):
            held = c.step(
                gyro_dps=(0.0, 0.0, 0.0),
                g_body=(0.0, 0.0, 1.0),
                R=[[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                dt_s=0.03,
                stationary=True,
            )
        self.assertAlmostEqual(held["sim_x"], sx, places=5)
        self.assertAlmostEqual(held["sim_y"], sy, places=5)

    def test_rolled_45_deg_keeps_horizon_level(self):
        # Even when wrist is rolled 45 deg, turning around gravity = PURE horizontal screen X!
        R = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
        inv = 1.0 / math.sqrt(2.0)
        g_rolled = (0.0, inv, inv)
        turn_around_gravity = (0.0, -40.0 * inv, -40.0 * inv)
        rx, ry, _ = decompose_lg_magic_rates(turn_around_gravity, g_rolled, R)
        self.assertAlmostEqual(rx, 40.0, places=3)
        self.assertAlmostEqual(ry, 0.0, places=5)

    def test_slew_cap_prevents_teleports(self):
        c = Stage3Controller(screen_w=1366, screen_h=768)
        c.reset(0.5, 0.5)
        out = c.step(
            gyro_dps=(250.0, 250.0, -250.0),
            g_body=(0.0, 0.0, 1.0),
            R=[[1, 0, 0], [0, 1, 0], [0, 0, 1]],
            dt_s=0.031,
            sign_x=1,
            sign_y=1,
        )
        mag = (out["dx"] ** 2 + out["dy"] ** 2) ** 0.5
        self.assertLessEqual(mag, 51.0)

    def test_radial_preserves_exact_30_deg_diagonal(self):
        c = Stage3Controller(screen_w=1366, screen_h=768)
        c.reset(0.5, 0.5)
        ang = math.radians(30.0)
        wx_in = math.cos(ang) * 30.0
        wy_in = math.sin(ang) * 30.0
        # For R=I, g=(0,0,1): screen_right = -gz, screen_down = +gy
        out = c.step(
            gyro_dps=(0.0, wy_in, -wx_in),
            g_body=(0.0, 0.0, 1.0),
            R=[[1, 0, 0], [0, 1, 0], [0, 0, 1]],
            dt_s=0.03,
            sign_x=1,
            sign_y=1,
        )
        out_ang = math.degrees(math.atan2(out["y"] - 383.5, out["x"] - 682.5))
        self.assertAlmostEqual(out_ang, 30.0, delta=0.5)

    def test_gravity_tracker_snaps_when_still_and_rejects_spikes(self):
        from daemon.filters import GravityTracker
        gt = GravityTracker(beta=0.08)
        # Bad upside-down startup estimate
        gt.init_from_accel(0.0, 0.0, -1.0)
        self.assertLess(gt.gravity_body()[2], -0.9)
        # 1.4 g accel spike outside +-0.15 g gate MUST be ignored even while still
        gt.update(0.0, 0.0, 0.0, 0.0, 1.4, 0.0, 0.03, still=True)
        self.assertLess(gt.gravity_body()[2], -0.9)
        # Valid 1.0 g handshake accel while still -> snaps immediately!
        gt.update(0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.03, still=True)
        self.assertGreater(gt.gravity_body()[1], 0.99)

    def test_variable_gain_slow_precision_vs_linear_lg_magic(self):
        # Slow creep (eff_r = 5 deg/s) -> 15 px/deg; brisk move -> higher gain
        c_var = Stage3Controller(screen_w=1366, screen_h=768, deadzone_dps=1.5)
        c_var.reset(0.5, 0.5)
        slow = c_var.step((0.0, 0.0, -6.5), (0.0, 0.0, 1.0), [[1, 0, 0], [0, 1, 0], [0, 0, 1]], 0.03, curve_mode="variable")
        slow_gain = (slow["x"] - 682.5) / (5.0 * 0.03)
        self.assertAlmostEqual(slow_gain, 15.0, delta=0.5)

        c_lin = Stage3Controller(screen_w=1366, screen_h=768, deadzone_dps=1.5)
        c_lin.reset(0.5, 0.5)
        lin = c_lin.step((0.0, 0.0, -21.5), (0.0, 0.0, 1.0), [[1, 0, 0], [0, 1, 0], [0, 0, 1]], 0.03, curve_mode="linear")
        lin_gain = (lin["x"] - 682.5) / (20.0 * 0.03)
        self.assertAlmostEqual(lin_gain, 20.9, delta=0.5)


if __name__ == "__main__":
    unittest.main()
