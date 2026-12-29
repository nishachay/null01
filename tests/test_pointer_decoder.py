"""Unit tests for HybridPointerDecoder (Linear 2x3 <-> pointer_net.onnx fallback & A/B sync)."""
import os
import unittest
import numpy as np

from daemon.linear_decoder import Linear2DPointer
from daemon.pointer_decoder import HybridPointerDecoder


class _FakeOnnxSession:
    def get_inputs(self):
        class _In:
            name = "imu_window"
        return [_In()]

    def run(self, _outs, feed):
        x = feed["imu_window"]
        assert x.shape == (1, 16, 9)
        return [np.array([[1.0, -0.5]], dtype=np.float32), np.array([[0.8]], dtype=np.float32)]


class TestHybridPointerDecoder(unittest.TestCase):
    def test_missing_onnx_falls_back_cleanly_to_linear(self):
        lin = Linear2DPointer(1366, 768)
        hyb = HybridPointerDecoder(lin, "/tmp/does_not_exist_sb.onnx", 1366, 768)
        self.assertFalse(hyb.onnx_ready)
        self.assertEqual(hyb.set_mode("neural"), "linear")

    def test_neural_step_syncs_position_and_respects_zupt(self):
        lin = Linear2DPointer(1366, 768)
        hyb = HybridPointerDecoder(lin, "/tmp/does_not_exist_sb.onnx", 1366, 768)
        hyb.session = _FakeOnnxSession()
        self.assertEqual(hyb.set_mode("neural"), "neural")
        hyb.reset(0.5, 0.5)

        for _ in range(16):
            hyb.push_features(0.0, 20.0, -30.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)

        out = hyb.step_neural(speed_pct=100.0, stationary=False, gain_scale_x=1.0, gain_scale_y=1.0)
        self.assertGreater(out["x"], 682.5)  # +1.0 / 100 * 1366 = +13.66 px
        self.assertLess(out["y"], 383.5)     # -0.5 / 100 * 768  = -3.84 px
        self.assertAlmostEqual(out["gate"], 0.8, places=3)
        self.assertEqual(lin.pos_x, out["x"])

        # Stationary ZUPT hard freeze
        still = hyb.step_neural(stationary=True)
        self.assertEqual(still["dx"], 0)
        self.assertEqual(still["dy"], 0)
        self.assertEqual(still["gate"], 0.0)

        # Toggle back to linear keeps exact cursor spot (zero jump)
        self.assertEqual(hyb.set_mode("linear"), "linear")
        self.assertEqual(lin.pos_x, out["x"])
        self.assertEqual(lin.pos_y, out["y"])

    def test_auto_reach_trim_scales_small_vs_wide_hands(self):
        lin = Linear2DPointer(1366, 768)
        hyb = HybridPointerDecoder(lin, "/tmp/does_not_exist_sb.onnx", 1366, 768)
        tx_wide, ty_wide = hyb.set_reach_trim(40.0, 40.0)
        tx_small, ty_small = hyb.set_reach_trim(18.0, 15.0)
        self.assertGreater(tx_small, tx_wide)
        self.assertGreater(ty_small, ty_wide)
        self.assertLessEqual(tx_small, 8.0)
        self.assertLessEqual(ty_small, 8.0)

    def test_fast_out_slow_back_keeps_center(self):
        lin = Linear2DPointer(1366, 768)
        model_path = os.path.join(os.path.dirname(__file__), "..", "models", "pointer_net.onnx")
        if not os.path.exists(model_path):
            self.skipTest("pointer_net.onnx not present")
        hyb = HybridPointerDecoder(lin, model_path, 1366, 768)
        hyb.set_reach_trim(38.7, 40.5)
        hyb.set_mode("neural")
        hyb.reset(0.5, 0.5)
        for _ in range(16):
            hyb.push_features(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)
        # 20 deg fast RIGHT (13f @ -100 dps) then 20 deg slow LEFT (53f @ +25 dps)
        seq = [(0.0, 0.0, -100.0)] * 13 + [(0.0, 0.0, 25.0)] * 53 + [(0.0, 0.0, 0.0)] * 10
        for gx, gy, gz in seq:
            hyb.push_features(gx, gy, gz, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)
            out = hyb.step_neural(speed_pct=100.0, dt_s=0.015)
        # Flat trim_x reaches full screen edges AND returns within ~10% of screen width (vs old +218 px)!
        self.assertLess(abs(out["x"] - 683.0), 140.0)

    def test_grav_y_zero_drift_top_and_bottom(self):
        lin = Linear2DPointer(1366, 768)
        hyb = HybridPointerDecoder(lin, "/tmp/does_not_exist_sb.onnx", 1366, 768)
        hyb.set_grav_y(True)
        # Seed neutral -> lift high -> drop low -> lift high again (must hit EXACT same TOP!)
        hyb.map_grav_y(0.0, 0.0, 1.0, 0.015)
        y_top1 = hyb.map_grav_y(0.55, 0.0, 0.835, 0.015)
        y_bot = hyb.map_grav_y(-0.35, 0.0, 0.937, 0.015)
        for _ in range(8):
            y_top2 = hyb.map_grav_y(0.55, 0.0, 0.835, 0.015)
        self.assertLess(y_top1, 200.0)
        self.assertGreater(y_bot, 550.0)
        self.assertLess(abs(y_top2 - 0.0), 10.0)

    def test_grav_y_default_on_and_returns_exact_center(self):
        lin = Linear2DPointer(1366, 768)
        hyb = HybridPointerDecoder(lin, "/tmp/does_not_exist_sb.onnx", 1366, 768)
        self.assertTrue(hyb.grav_y_enabled)
        hyb.set_grav_rest(0.0, 0.0, 1.0)
        # Tilt up, tilt down, then return to exact resting pitch -> must settle at y = 383.5!
        for _ in range(10):
            hyb.map_grav_y(0.35, 0.0, 0.937, 0.015)
        for _ in range(10):
            hyb.map_grav_y(-0.35, 0.0, 0.937, 0.015)
        y_rest = 0.0
        for _ in range(40):
            y_rest = hyb.map_grav_y(0.0, 0.0, 1.0, 0.015)
        self.assertLess(abs(y_rest - 383.5), 10.0)

    def test_ortho_zero_cross_coupling_and_exact_return(self):
        lin = Linear2DPointer(1366, 768)
        hyb = HybridPointerDecoder(lin, "/tmp/does_not_exist_sb.onnx", 1366, 768)
        hyb.set_mode("ortho")
        hyb.ortho_slope_zy = 0.0  # pure aligned synthetic sensor
        hyb.reset(0.5, 0.5)
        # Pure Up/Down (+ roll noise gx=40!) must move X by EXACT 0.0 px
        for _ in range(15):
            o = hyb.step_ortho(gx_deb=40.0, gy_deb=50.0, gz_deb=0.0, dt_s=0.015)
        self.assertEqual(o["x"], 682.5)
        self.assertGreater(o["y"], 480.0)
        # With real 3.4 deg ring twist (slope_zy=0.059), tilted Up/Down still lands dead straight!
        hyb.ortho_slope_zy = 0.059
        hyb.reset(0.5, 0.5)
        for _ in range(15):
            ot = hyb.step_ortho(gx_deb=0.0, gy_deb=50.0, gz_deb=2.95, dt_s=0.015)
        self.assertLess(abs(ot["x"] - 682.5), 1.0)
        # Pure fast-out, slow-back horizontal sweep returns to EXACT starting spot!
        hyb.reset(0.5, 0.5)
        for _ in range(10):
            hyb.step_ortho(0.0, 0.0, -100.0, dt_s=0.015)
        for _ in range(40):
            o = hyb.step_ortho(0.0, 0.0, +25.0, dt_s=0.015)
        self.assertLess(abs(o["x"] - 682.5), 12.0)


if __name__ == "__main__":
    unittest.main()
