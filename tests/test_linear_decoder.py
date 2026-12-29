"""Unit tests for production 2x3 linear gyro decoder and motion-triggered calibrator."""
import math
import unittest

import numpy as np

from daemon.linear_decoder import Linear2DPointer, StrokeDecoderCalibrator, solve_linear_decoder


class TestLinearDecoder(unittest.TestCase):
    def test_non_orthogonal_tilted_asymmetric_wrist_exact_decoupling(self):
        # Realistic messy wrist mount:
        #   - L/R arc is 22 deg tilted diagonally across all 3 chip axes
        #   - U/D arc is only 11 deg and 74 deg away from L/R (NOT 90 deg!)
        a_r = np.array([6.0, -17.0, 12.6])
        a_r = a_r * (22.0 / np.linalg.norm(a_r))
        # Create a_d at 74 deg from a_r
        perp = np.cross(a_r, np.array([1.0, 0.2, -0.3]))
        perp = perp / np.linalg.norm(perp)
        u_r = a_r / np.linalg.norm(a_r)
        a_d = (math.cos(math.radians(74.0)) * u_r + math.sin(math.radians(74.0)) * perp) * 11.0
        # Pure wrist twist/roll orthogonal to BOTH arcs
        roll = np.cross(a_r, a_d)
        roll = roll * (80.0 / np.linalg.norm(roll))

        res = solve_linear_decoder(a_r, -a_r, -a_d, a_d, screen_w=1366, screen_h=768)
        self.assertTrue(res["ok"], msg=res.get("message"))
        M = np.asarray(res["M_px"])

        # Exact half-screen reach with ZERO crosstalk on ALL 4 directions + roll!
        out_r = M @ a_r
        out_l = M @ (-a_r)
        out_d = M @ a_d
        out_u = M @ (-a_d)
        out_roll = M @ roll

        self.assertAlmostEqual(out_r[0], 683.0, delta=0.1)
        self.assertAlmostEqual(out_r[1], 0.0, delta=0.1)
        self.assertAlmostEqual(out_l[0], -683.0, delta=0.1)
        self.assertAlmostEqual(out_l[1], 0.0, delta=0.1)
        self.assertAlmostEqual(out_d[0], 0.0, delta=0.1)
        self.assertAlmostEqual(out_d[1], 384.0, delta=0.1)
        self.assertAlmostEqual(out_u[0], 0.0, delta=0.1)
        self.assertAlmostEqual(out_u[1], -384.0, delta=0.1)
        self.assertAlmostEqual(out_roll[0], 0.0, delta=0.1)
        self.assertAlmostEqual(out_roll[1], 0.0, delta=0.1)

    def test_rejects_bad_symmetry_and_collinear(self):
        # RIGHT and LEFT going same way -> rejected
        r1 = solve_linear_decoder([20, 0, 0], [18, 0, 0], [0, -12, 0], [0, 12, 0])
        self.assertFalse(r1["ok"])
        # L/R and U/D on same axis -> rejected
        r2 = solve_linear_decoder([20, 0, 0], [-20, 0, 0], [15, 0, 0], [-15, 0, 0])
        self.assertFalse(r2["ok"])

    def test_motion_triggered_calibrator_waits_patiently(self):
        cal = StrokeDecoderCalibrator(screen_w=1366, screen_h=768)
        cal.start(0.0)
        t = 0.0
        dt = 0.03

        def wait_still(secs):
            nonlocal t
            found = None
            for _ in range(int(secs / dt)):
                t += dt
                r = cal.push(t, (0.5, -0.4, 0.3), dt)
                if r is not None:
                    found = r
            return found

        def do_stroke(vec_dps, secs):
            nonlocal t
            res = None
            for _ in range(int(secs / dt)):
                t += dt
                res = cal.push(t, vec_dps, dt)
            return res

        # User spends 4 seconds reading prompt before moving -> must stay on step 1!
        wait_still(4.0)
        self.assertEqual(cal.phase_idx, 0)
        self.assertTrue(cal.active)

        # Tiny twitch ignored!
        do_stroke((22.0, 0.0, 0.0), 0.12)
        wait_still(0.8)
        self.assertEqual(cal.phase_idx, 0)

        # Real 4 strokes with arbitrary reading pauses between them
        do_stroke((0.0, 0.0, -40.0), 0.5)   # RIGHT
        wait_still(0.8)
        self.assertEqual(cal.phase_idx, 1)

        wait_still(2.0)  # reading step 2
        do_stroke((0.0, 0.0, 40.0), 0.5)    # LEFT
        wait_still(0.8)
        self.assertEqual(cal.phase_idx, 2)

        do_stroke((0.0, -30.0, 0.0), 0.5)   # UP
        wait_still(0.8)
        self.assertEqual(cal.phase_idx, 3)

        do_stroke((0.0, 30.0, 0.0), 0.5)    # DOWN
        res = wait_still(0.8)
        self.assertIsNotNone(res)
        self.assertTrue(res["ok"], msg=res.get("message"))
        self.assertFalse(cal.active)

    def test_pointer_linear_straight_and_rest_hold(self):
        res = solve_linear_decoder([0, 0, -20], [0, 0, 20], [0, -10, 0], [0, 10, 0])
        ptr = Linear2DPointer(screen_w=1366, screen_h=768)
        ptr.set_matrix(res["M_px"])
        ptr.reset(0.5, 0.5)

        # Pure RIGHT stroke -> exact horizontal movement (dy == 0!)
        for _ in range(10):
            out = ptr.step((0.0, 0.0, -30.0), 0.03, curve_mode="linear")
        self.assertGreater(out["sim_x"], 0.65)
        self.assertAlmostEqual(out["sim_y"], 0.5, places=4)

        # Rest hold -> 0.0 drift!
        sx, sy = out["sim_x"], out["sim_y"]
        for _ in range(30):
            held = ptr.step((0.5, -0.5, 0.3), 0.03, stationary=True)
        self.assertAlmostEqual(held["sim_x"], sx, places=6)
        self.assertAlmostEqual(held["sim_y"], sy, places=6)

        # Glide converges cleanly
        pt = None
        for _ in range(30):
            nxt = ptr.glide(0.008)
            if nxt is not None:
                pt = nxt
        self.assertIsNotNone(pt)
        self.assertAlmostEqual(pt[0], ptr.pos_x, delta=2.0)


if __name__ == "__main__":
    unittest.main()
