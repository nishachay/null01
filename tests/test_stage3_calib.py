"""Unit tests for Stage 3 guided 2D calibrator under arbitrary 3D mounts."""
import math
import unittest

import numpy as np

from daemon.stage3_calib import Stage3Calibrator
from daemon.stage3_controller import decompose_lg_magic_rates


def _rand_rot(axis, deg):
    a = np.asarray(axis, dtype=np.float64)
    a = a / np.linalg.norm(a)
    th = math.radians(deg)
    c, s = math.cos(th), math.sin(th)
    K = np.array([[0, -a[2], a[1]], [a[2], 0, -a[0]], [-a[1], a[0], 0]])
    return np.eye(3) + s * K + (1 - c) * (K @ K)


class TestStage3Calibrator(unittest.TestCase):
    def _run_mount_case(self, R_true):
        """
        R_true maps hand frame (X=forward, Y=left, Z=up) -> sensor frame.
        So sensor vectors are R_true @ v_hand.
        """
        g_sensor = R_true @ np.array([0.0, 0.0, 1.0])
        # LEFT turn = +Z in hand frame -> then return (-Z)
        w_left_go = R_true @ np.array([0.0, 0.0, 45.0])
        w_left_back = R_true @ np.array([0.0, 0.0, -45.0])
        # UP lift = -Y in hand frame -> then return (+Y)
        w_up_go = R_true @ np.array([0.0, -35.0, 0.0])
        w_up_back = R_true @ np.array([0.0, 35.0, 0.0])
        g_up = _rand_rot(R_true @ np.array([0.0, -1.0, 0.0]), 18.0) @ g_sensor

        cal = Stage3Calibrator()
        cal.start(0.0)
        t = 0.0
        dt = 0.05
        # Phase 1: neutral (3s)
        while cal.phase_idx == 0 and cal.active:
            t += dt
            cal.push(t, (0.0, 0.0, 0.0), g_sensor)
        # Phase 2: left (1.5s go, 0.5s pause, 1.5s back, 0.6s pause)
        p2_start = t
        while cal.phase_idx == 1 and cal.active:
            t += dt
            el = t - p2_start
            w = w_left_go if el < 1.2 else (np.zeros(3) if el < 1.8 else (w_left_back if el < 3.0 else np.zeros(3)))
            cal.push(t, w, g_sensor)
        # Phase 3: up (1.2s go, 0.6s pause, 1.2s back, 1.1s pause)
        p3_start = t
        res = None
        while cal.active:
            t += dt
            el = t - p3_start
            if el < 1.2:
                w, g = w_up_go, g_up
            elif el < 1.8:
                w, g = np.zeros(3), g_up
            elif el < 3.0:
                w, g = w_up_back, g_sensor
            else:
                w, g = np.zeros(3), g_sensor
            res = cal.push(t, w, g)

        self.assertIsNotNone(res)
        self.assertTrue(res["ok"], msg=res.get("message"))
        self.assertAlmostEqual(res["det"], 1.0, places=4)
        R_cal = res["R"]
        sx, sy = res["sign_x"], res["sign_y"]

        # Verify ALL 4 real directions move the EXACT intended screen direction with ZERO crosstalk!
        lx, ly, _ = decompose_lg_magic_rates(w_left_go, g_sensor, R_cal)
        self.assertLess(lx * sx, -35.0)
        self.assertAlmostEqual(ly * sy, 0.0, delta=1.0)

        rx, ry, _ = decompose_lg_magic_rates(w_left_back, g_sensor, R_cal)
        self.assertGreater(rx * sx, 35.0)
        self.assertAlmostEqual(ry * sy, 0.0, delta=1.0)

        ux, uy, _ = decompose_lg_magic_rates(w_up_go, g_sensor, R_cal)
        self.assertLess(uy * sy, -28.0)
        self.assertAlmostEqual(ux * sx, 0.0, delta=1.0)

        dx, dy, _ = decompose_lg_magic_rates(w_up_back, g_sensor, R_cal)
        self.assertGreater(dy * sy, 28.0)
        self.assertAlmostEqual(dx * sx, 0.0, delta=1.0)

        # Pure roll around fingers -> EXACT ZERO!
        w_roll = R_true @ np.array([70.0, 0.0, 0.0])
        rlx, rly, _ = decompose_lg_magic_rates(w_roll, g_sensor, R_cal)
        self.assertAlmostEqual(rlx, 0.0, delta=1.0)
        self.assertAlmostEqual(rly, 0.0, delta=1.0)

    def test_flat_mount(self):
        self._run_mount_case(np.eye(3))

    def test_handshake_90_deg_mount(self):
        self._run_mount_case(_rand_rot([1, 0, 0], 90.0))

    def test_arbitrary_diagonal_tilted_mount(self):
        R_diag = _rand_rot([1, 1, 0.5], 63.0) @ _rand_rot([0, 0, 1], -38.0)
        self._run_mount_case(R_diag)


if __name__ == "__main__":
    unittest.main()
