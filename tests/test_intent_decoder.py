"""Unit tests for v0.1 IntentDecoder (binary thumb_tap + gravity handshake posture + voice lift)."""
import unittest
import numpy as np

from daemon.intent_decoder import IntentDecoder, SEQ_LEN


class _FakeBinaryTapOnnx:
    def __init__(self):
        self.probs = [1.0, 0.0]
        self.flinch = 0.0

    def get_inputs(self):
        class _In:
            name = "imu_window"
        return [_In()]

    def run(self, _outs, feed):
        arr = feed["imu_window"]
        assert arr.shape == (1, SEQ_LEN, 11)
        return [
            np.asarray([self.probs], dtype=np.float32),
            np.asarray([self.flinch], dtype=np.float32),
        ]


class TestIntentDecoder(unittest.TestCase):
    def _fill(self, dec: IntentDecoder, ux: float = 0.0, uy: float = 0.0, uz: float = 1.0, t0: float = 0.0):
        for i in range(SEQ_LEN):
            dec.push_frame(0, 0, 0, ux, uy, uz, 0, 0, 0, 20.0, now=t0 + i * 0.015, cursor_x=500.0 + i, cursor_y=300.0)

    def test_missing_model_degrades_gracefully_and_still_detects_posture(self):
        dec = IntentDecoder("/tmp/does_not_exist_intent.onnx")
        self.assertFalse(dec.onnx_ready)
        dec.set_rest_gravity(0.0, 0.0, 1.0)
        self._fill(dec)
        out = dec.step(1.0)
        self.assertIsNone(out["event"])
        self.assertFalse(out["frozen"])

        # High lift > 45 deg triggers notype_voice even without ONNX!
        dec.push_frame(0, 0, 0, 0.80, 0.0, 0.60, 0, 0, 0, 20.0, now=1.1, cursor_x=500, cursor_y=300)
        o_v = dec.step(1.1)
        self.assertEqual(o_v["event"], "notype_voice")

    def test_flat_left_click_flinch_freeze_and_handshake_right_click_scroll(self):
        dec = IntentDecoder("/tmp/does_not_exist_intent.onnx")
        fake = _FakeBinaryTapOnnx()
        dec.session = fake
        dec.set_rest_gravity(0.0, 0.0, 1.0)
        self._fill(dec, t0=0.0)
        t_cur = SEQ_LEN * 0.015

        # 1. Early flinch rise -> freezes cursor + saves 60 ms rewind anchor
        fake.probs = [0.58, 0.42]
        fake.flinch = 0.65
        o1 = dec.step(t_cur)
        self.assertIsNone(o1["event"])
        self.assertTrue(o1["frozen"])

        # 2. Tap peak crosses 0.80 on flat hand -> left_click + rewind anchor
        fake.probs = [0.08, 0.92]
        o2 = dec.step(t_cur + 0.03)
        self.assertEqual(o2["event"], "left_click")
        self.assertIsNotNone(o2["rewind_xy"])

        # 3. Cooldown blocks duplicate 50 ms later
        o3 = dec.step(t_cur + 0.08)
        self.assertIsNone(o3["event"])

        # 4. Roll hand sideways ~55 deg (handshake posture) -> pauses aiming + enables scroll!
        dec.push_frame(0, 0, 0, 0.0, 0.82, 0.57, 0, 0, 0, 20.0, now=t_cur + 0.35, cursor_x=500, cursor_y=300)
        fake.probs = [0.95, 0.05]
        fake.flinch = 0.0
        o_hs = dec.step(t_cur + 0.35)
        self.assertTrue(o_hs["handshake_mode"])
        self.assertTrue(o_hs["scroll_mode"])
        self.assertTrue(o_hs["frozen"])

        # 5. Same 1 thumb tap inside handshake posture (after 220ms transition lockout!) -> RIGHT CLICK
        fake.probs = [0.06, 0.94]
        o_rc = dec.step(t_cur + 0.60)
        self.assertEqual(o_rc["event"], "right_click")

        # 6. Hysteresis keeps handshake ON at 42 deg, exits cleanly below 38 deg
        dec.push_frame(0, 0, 0, 0.0, 0.67, 0.74, 0, 0, 0, 20.0, now=t_cur + 0.70, cursor_x=500, cursor_y=300)
        self.assertTrue(dec.handshake_mode)
        dec.push_frame(0, 0, 0, 0.0, 0.40, 0.92, 0, 0, 0, 20.0, now=t_cur + 0.75, cursor_x=500, cursor_y=300)
        self.assertFalse(dec.handshake_mode)

    def test_transition_lockout_and_voice_rising_edge_no_spam(self):
        dec = IntentDecoder("/tmp/does_not_exist_intent.onnx")
        fake = _FakeBinaryTapOnnx()
        dec.session = fake
        dec.set_rest_gravity(0.0, 0.0, 1.0)
        self._fill(dec, t0=0.0)
        t = SEQ_LEN * 0.015

        # Rolling rapidly into handshake locks out decel-bump taps for 220 ms
        dec.push_frame(0, 0, 0, 0.0, 0.85, 0.53, 0, 0, 0, 20.0, now=t, cursor_x=500, cursor_y=300)
        fake.probs = [0.02, 0.98]
        self.assertIsNone(dec.step(t + 0.05)["event"])
        self.assertEqual(dec.step(t + 0.30)["event"], "right_click")

        # Holding high lift >= 45 deg for 5 seconds fires EXACTLY ONCE (no toggle spam!)
        dec.push_frame(0, 0, 0, 0.80, 0.0, 0.60, 0, 0, 0, 20.0, now=t + 1.0, cursor_x=500, cursor_y=300)
        events = [dec.step(t + 1.0 + i * 0.25)["event"] for i in range(20)]
        self.assertEqual(events.count("notype_voice"), 1)


if __name__ == "__main__":
    unittest.main()
