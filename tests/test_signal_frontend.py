"""Unit tests for v2.3 peak_jerk packet unpacking and Gram-Schmidt canonical invariance."""
import math
import struct
import unittest

from daemon.signal_frontend import (
    CANONICAL_CHANNELS,
    CanonicalSignalFrontend,
    LRStrokeCalibrator,
    PKT_FMT,
    PKT_SIZE,
    build_gram_schmidt_frame,
    is_orthonormal_right_handed,
    pack_imu_packet,
    project_canonical,
    unpack_imu_packet,
)


def _rot_z(v: tuple[float, float, float], deg: float) -> tuple[float, float, float]:
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return (c * v[0] - s * v[1], s * v[0] + c * v[1], v[2])


def _rot_axis(v: tuple[float, float, float], axis: tuple[float, float, float], deg: float) -> tuple[float, float, float]:
    """Rodrigues rotation formula for arbitrary 3D strap twist."""
    n = math.sqrt(sum(a * a for a in axis))
    k = (axis[0] / n, axis[1] / n, axis[2] / n)
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    dot = k[0] * v[0] + k[1] * v[1] + k[2] * v[2]
    cx = (k[1] * v[2] - k[2] * v[1], k[2] * v[0] - k[0] * v[2], k[0] * v[1] - k[1] * v[0])
    return (
        v[0] * c + cx[0] * s + k[0] * dot * (1.0 - c),
        v[1] * c + cx[1] * s + k[1] * dot * (1.0 - c),
        v[2] * c + cx[2] * s + k[2] * dot * (1.0 - c),
    )


class TestSignalFrontend(unittest.TestCase):
    def test_v23_packet_roundtrip_and_peak_jerk(self):
        raw = pack_imu_packet(
            ts_ms=123456,
            ax_g=0.125,
            ay_g=-0.250,
            az_g=0.960,
            gx_dps=12.3,
            gy_dps=-45.6,
            gz_dps=78.9,
            peak_jerk_mg=1842.0,
            flags=0x03,
        )
        self.assertEqual(len(raw), PKT_SIZE)
        self.assertEqual(struct.calcsize(PKT_FMT), 20)
        pkt = unpack_imu_packet(raw)
        self.assertIsNotNone(pkt)
        self.assertEqual(pkt["ts_ms"], 123456)
        self.assertAlmostEqual(pkt["ax"], 0.125, places=3)
        self.assertAlmostEqual(pkt["ay"], -0.250, places=3)
        self.assertAlmostEqual(pkt["az"], 0.960, places=3)
        self.assertAlmostEqual(pkt["gx"], 12.3, places=1)
        self.assertAlmostEqual(pkt["gy"], -45.6, places=1)
        self.assertAlmostEqual(pkt["gz"], 78.9, places=1)
        self.assertEqual(pkt["peak_jerk"], 1842.0)
        self.assertEqual(pkt["flags"], 0x03)

    def test_peak_jerk_clamps_uint16(self):
        raw = pack_imu_packet(1, 0, 0, 1, 0, 0, 0, peak_jerk_mg=99999.0)
        pkt = unpack_imu_packet(raw)
        self.assertEqual(pkt["peak_jerk"], 65535.0)
        raw_neg = pack_imu_packet(1, 0, 0, 1, 0, 0, 0, peak_jerk_mg=-5.0)
        self.assertEqual(unpack_imu_packet(raw_neg)["peak_jerk"], 0.0)
        self.assertIsNone(unpack_imu_packet(b"\x00" * 19))

    def test_gram_schmidt_orthonormal_right_handed(self):
        u_grav = (0.12, -0.35, 0.93)
        v_lr = (0.85, 0.25, 0.46)
        r_canon, used = build_gram_schmidt_frame(u_grav, v_lr)
        self.assertTrue(used)
        self.assertTrue(is_orthonormal_right_handed(r_canon))

    def test_gram_schmidt_parallel_fallback(self):
        r_canon, used = build_gram_schmidt_frame((0.0, 0.0, 1.0), (0.0, 0.0, 5.0))
        self.assertFalse(used)
        self.assertTrue(is_orthonormal_right_handed(r_canon))

    def test_fallback_matches_physical_ring_axes_no_90deg_swap(self):
        """
        Regression test for the 90-deg pitch_u/roll_u swap caught in s12..s19:
        With palm tilted slightly off vertical (real ring gravity), fallback
        reference (-Z) must keep vertical +gy aligned with pitch_u/roll_u consistently
        and NEVER flip 90 deg from the calibrated v_lr=(-Z) frame.
        """
        u_grav = (-0.50, -0.10, 0.86)
        r_cal, used_cal = build_gram_schmidt_frame(u_grav, (0.0, 0.0, -1.0))
        r_fb, used_fb = build_gram_schmidt_frame(u_grav, u_grav)  # triggers fallback
        self.assertTrue(used_cal)
        self.assertFalse(used_fb)
        c_cal = project_canonical(r_cal, (0.0, 40.0, 0.0), (0.0, 0.0, 0.0), u_grav, 0.0)
        c_fb = project_canonical(r_fb, (0.0, 40.0, 0.0), (0.0, 0.0, 0.0), u_grav, 0.0)
        self.assertAlmostEqual(c_cal["pitch_u"], c_fb["pitch_u"], places=5)
        self.assertAlmostEqual(c_cal["roll_u"], c_fb["roll_u"], places=5)
        self.assertAlmostEqual(c_cal["yaw_u"], c_fb["yaw_u"], places=5)

    def test_strap_twist_invariance_3d(self):
        """
        Rotate the entire sensor (gravity, L->R calibration stroke, gyro, and a_lin)
        by arbitrary 3D strap twists. Canonical outputs MUST remain identical.
        """
        u_grav_base = (0.10, -0.22, 0.97)
        v_lr_base = (0.78, 0.32, 0.54)
        g_base = (35.5, -18.2, 42.7)
        a_lin_base = (0.31, -0.14, 0.09)

        r_base, _ = build_gram_schmidt_frame(u_grav_base, v_lr_base)
        c_base = project_canonical(r_base, g_base, a_lin_base, u_grav_base, 412.0)

        for deg, axis in [
            (12.0, (0.0, 0.0, 1.0)),
            (-37.0, (0.0, 0.0, 1.0)),
            (19.0, (0.3, -0.7, 0.6)),
            (-64.0, (0.8, 0.4, -0.2)),
            (142.0, (-0.5, 0.6, 0.6)),
        ]:
            u_tw = _rot_axis(u_grav_base, axis, deg)
            v_tw = _rot_axis(v_lr_base, axis, deg)
            g_tw = _rot_axis(g_base, axis, deg)
            a_tw = _rot_axis(a_lin_base, axis, deg)
            r_tw, used = build_gram_schmidt_frame(u_tw, v_tw)
            self.assertTrue(used)
            self.assertTrue(is_orthonormal_right_handed(r_tw))
            c_tw = project_canonical(r_tw, g_tw, a_tw, u_tw, 412.0)
            for ch in ("yaw_u", "pitch_u", "roll_u", "ax_lin_u", "ay_lin_u", "az_lin_u", "gyro_mag", "peak_jerk"):
                self.assertAlmostEqual(c_tw[ch], c_base[ch], places=5, msg=f"mismatch {ch} at {deg} deg")

    def test_frontend_zupt_zero_drift_and_lr_calibration(self):
        fe = CanonicalSignalFrontend()
        bias = (1.8, -2.3, 0.9)
        t = 0.0
        ts = 0
        # Lock resting bias over ~1.1 s at 67 Hz (15 ms step)
        for _ in range(80):
            pkt = pack_imu_packet(ts, 0.0, 0.0, 1.0, bias[0], bias[1], bias[2], peak_jerk_mg=10.0)
            out = fe.process_packet(pkt, now=t)
            t += 0.015
            ts += 15
        self.assertEqual(fe.cal_state, "locked")
        self.assertIsNotNone(out)

        # Feed still samples long enough for runtime ZUPT to engage -> 0.0 deg/s drift
        for _ in range(45):
            pkt = pack_imu_packet(ts, 0.0, 0.0, 1.0, bias[0], bias[1], bias[2], peak_jerk_mg=4.0)
            out = fe.process_packet(pkt, now=t)
            t += 0.015
            ts += 15
        self.assertTrue(out["zupt_active"])
        self.assertEqual(out["yaw_u"], 0.0)
        self.assertEqual(out["pitch_u"], 0.0)
        self.assertEqual(out["roll_u"], 0.0)
        self.assertEqual(out["gyro_mag"], 0.0)
        self.assertEqual(len(fe.frame_vector(out, include_jerk=False)), 10)
        self.assertEqual(len(fe.frame_vector(out, include_jerk=True)), 11)
        self.assertEqual(len(CANONICAL_CHANNELS), 11)

        # Run 0.5 s L->R stroke tilted out of pure Z
        fe.start_lr_stroke()
        for _ in range(40):
            pkt = pack_imu_packet(
                ts, 0.0, 0.0, 1.0,
                bias[0] + 40.0, bias[1] + 10.0, bias[2] + 25.0,
                peak_jerk_mg=250.0,
            )
            out = fe.process_packet(pkt, now=t)
            t += 0.015
            ts += 15
        self.assertTrue(fe.canon_ready)
        self.assertTrue(fe.canon_used_v_lr)
        self.assertTrue(is_orthonormal_right_handed(fe.r_canon))
        self.assertEqual(out["peak_jerk"], 250.0)

    def test_lr_stroke_calibrator_rejects_tiny_motion(self):
        cal = LRStrokeCalibrator(min_duration_s=0.5, start_thresh_dps=10.0, min_angle_deg=10.0)
        cal.start()
        res = None
        for _ in range(40):
            res = cal.push((12.0, 0.0, 0.0), 0.015)
            if res is not None:
                break
        self.assertIsNotNone(res)
        self.assertFalse(res["ok"])


if __name__ == "__main__":
    unittest.main()
