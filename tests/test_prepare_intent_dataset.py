"""Unit tests for ml/prepare_intent_dataset.py (11ch extraction, peak alignment, flinch labels)."""
import unittest
import numpy as np

from ml.prepare_intent_dataset import (
    NUM_CHANNELS,
    SEQ_LEN,
    build_session_windows,
    extract_11ch_features,
    find_cue_segments,
    peak_index_in_segment,
)


class TestPrepareIntentDataset(unittest.TestCase):
    def _synth_cols(self, n: int = 120):
        rng = np.random.default_rng(0)
        pj = np.full(n, 20.0, dtype=np.float32)
        pj[60] = 1800.0  # crisp tap spike
        lbl = np.zeros(n, dtype=np.int8)
        lbl[55:68] = 1
        return {
            "gx": rng.normal(0.5, 1.0, n),
            "gy": rng.normal(-1.8, 1.0, n),
            "gz": rng.normal(0.4, 1.0, n),
            "ux_grav": np.zeros(n),
            "uy_grav": np.zeros(n),
            "uz_grav": np.ones(n),
            "ax_lin_u": rng.normal(0, 0.05, n),
            "ay_lin_u": rng.normal(0, 0.05, n),
            "az_lin_u": rng.normal(0, 0.05, n),
            "peak_jerk": pj,
            "intent_label": lbl,
        }

    def test_extract_11ch_shapes_and_log_jerk(self):
        cols = self._synth_cols(120)
        feat = extract_11ch_features(cols)
        self.assertEqual(feat.shape, (120, NUM_CHANNELS))
        # Tap spike at index 60 must stand out sharply in ch 10
        self.assertGreater(feat[60, 10], feat[10, 10] + 3.0)
        self.assertFalse(np.isnan(feat).any())

    def test_peak_align_and_flinch_windows(self):
        cols = self._synth_cols(120)
        feat = extract_11ch_features(cols)
        segs = find_cue_segments(cols["intent_label"])
        self.assertEqual(segs, [(55, 68, 1)])
        self.assertEqual(peak_index_in_segment(feat, 55, 68, 1), 60)

        X, y, f = build_session_windows(feat, cols["intent_label"], seq_len=SEQ_LEN, neg_stride=8)
        self.assertEqual(X.shape[1:], (SEQ_LEN, NUM_CHANNELS))
        self.assertEqual((y == 1).sum(), 4)     # ±1, +2 around peak
        self.assertEqual((f == 1.0).sum(), 4)   # pre-click flinch frames (-5..-2)
        self.assertGreater((y == 0).sum(), 0)   # hard negatives outside cue band


if __name__ == "__main__":
    unittest.main()
