"""Unit tests for Milestone 2 pointer_net dataset cleaner."""
import unittest
import numpy as np

from ml.prepare_pointer_dataset import build_windows, compute_session_bias, moving_average


class TestPreparePointerDataset(unittest.TestCase):
    def test_moving_average_preserves_length_and_smooths(self):
        arr = np.array([0.0, 1.0, 0.0, 1.0, 0.0, 1.0, 0.0], dtype=np.float64)
        sm = moving_average(arr, 3)
        self.assertEqual(len(sm), len(arr))
        self.assertLess(sm[1:-1].std(), arr[1:-1].std())

    def test_compute_session_bias_uses_stillness_anchors(self):
        n = 200
        drills = np.array(["lines_bounds"] * 100 + ["stillness_intent"] * 100, dtype=object)
        gx = np.concatenate([np.full(100, 50.0), np.full(100, 0.6)])
        gy = np.concatenate([np.full(100, -40.0), np.full(100, -1.9)])
        gz = np.concatenate([np.full(100, 30.0), np.full(100, 0.5)])
        bias = compute_session_bias(gx, gy, gz, drills)
        self.assertAlmostEqual(float(bias[0]), 0.6, places=3)
        self.assertAlmostEqual(float(bias[1]), -1.9, places=3)
        self.assertAlmostEqual(float(bias[2]), 0.5, places=3)

    def test_build_windows_enforces_lag_and_still_zero(self):
        n = 60
        feats = np.arange(n * 9, dtype=np.float32).reshape(n, 9)
        targets = np.full((n, 2), 0.01, dtype=np.float32)
        targets[:30] = np.stack([np.linspace(0, 0.02, 30), np.zeros(30)], axis=1)
        vm = np.zeros(n, dtype=bool)
        vm[:30] = True
        vs = np.zeros(n, dtype=bool)
        vs[30:] = True
        ts = np.arange(n, dtype=np.int64) * 15
        sessions = {
            "s05": {"feats": feats, "targets": targets, "valid_move": vm, "valid_still": vs, "ts_ms": ts}
        }
        X, y, st, sid = build_windows(sessions, ("s05",), seq_len=16, lag_frames=4)
        self.assertGreater(len(X), 0)
        self.assertEqual(X.shape[1:], (16, 9))
        self.assertTrue(np.allclose(y[st == 1], 0.0))
        self.assertEqual(int(sid.max()), 0)

    def test_build_windows_rejects_ble_gaps(self):
        n = 30
        ts = np.arange(n, dtype=np.int64) * 15
        ts[20:] += 200  # 200 ms BLE drop
        sessions = {
            "s05": {
                "feats": np.zeros((n, 9), dtype=np.float32),
                "targets": np.zeros((n, 2), dtype=np.float32),
                "valid_move": np.ones(n, dtype=bool),
                "valid_still": np.zeros(n, dtype=bool),
                "ts_ms": ts,
            }
        }
        X, _, _, _ = build_windows(sessions, ("s05",), seq_len=16, lag_frames=0)
        # Only frames before index 20 (indices 15..19 = 5 windows) have gap-free 16-frame history
        self.assertEqual(len(X), 5)


if __name__ == "__main__":
    unittest.main()
