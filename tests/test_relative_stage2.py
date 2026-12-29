"""Unit tests for commercial relative gyro-rate EV_ABS pointer."""
import unittest

from daemon.relative_pointer import RelativeAxisPointer


class TestRelativeAxisPointer(unittest.TestCase):
    def test_rest_and_zupt_zero_movement(self):
        rp = RelativeAxisPointer(screen_span=768, deadzone_dps=2.0)
        rp.reset(0.5)
        for _ in range(50):
            y, dy, _ = rp.step(0.8, 0.03, px_per_deg=100.0, stationary=False)
            self.assertEqual(dy, 0)
        y, dy, _ = rp.step(40.0, 0.03, px_per_deg=100.0, stationary=True)
        self.assertEqual(dy, 0)
        self.assertAlmostEqual(y, 383.5, delta=1.0)

    def test_up_stays_at_top_after_hand_stops(self):
        rp = RelativeAxisPointer(screen_span=768, deadzone_dps=2.0)
        rp.reset(0.5)
        # Brief upward wrist move (-60 deg/s)
        for _ in range(25):
            rp.step(-60.0, 0.03, px_per_deg=100.0, sign=1)
        self.assertLess(rp.pos_px, 20.0)
        top_pos = rp.pos_px
        # Stop hand completely -> MUST STAY at top!
        for _ in range(50):
            rp.step(0.0, 0.03, px_per_deg=100.0, stationary=True)
        self.assertAlmostEqual(rp.pos_px, top_pos, places=4)

    def test_no_edge_windup(self):
        rp = RelativeAxisPointer(screen_span=768, deadzone_dps=2.0)
        rp.reset(0.0)
        # Push hard past top edge
        for _ in range(30):
            rp.step(-100.0, 0.03, px_per_deg=100.0, sign=1)
        self.assertEqual(rp.pos_px, 0.0)
        # Reverse move must quickly leave the edge with zero windup!
        for _ in range(10):
            y, dy, _ = rp.step(50.0, 0.03, px_per_deg=100.0, sign=1)
        self.assertGreater(y, 10.0)

    def test_calibrated_range_reaches_full_screen(self):
        rp = RelativeAxisPointer(screen_span=768, deadzone_dps=1.8)
        rp.reset(1.0)
        # 14.7 deg calibrated lift over 0.6s (~24.5 deg/s) should reach near TOP
        for _ in range(20):
            rp.step(-24.5, 0.03, px_per_deg=100.0, sign=1, range_deg=14.7)
        self.assertLess(rp.pos_norm(), 0.15)

    def test_slow_aim_is_precision_damped(self):
        rp_slow = RelativeAxisPointer(screen_span=768, deadzone_dps=1.8)
        rp_fast = RelativeAxisPointer(screen_span=768, deadzone_dps=1.8)
        rp_slow.reset(0.5)
        rp_fast.reset(0.5)
        # Same total angle (~6 deg): slow (6 deg/s for 1s) vs fast (30 deg/s for 0.2s)
        for _ in range(33):
            rp_slow.step(-6.0, 0.03, px_per_deg=100.0, sign=1, range_deg=14.7)
        for _ in range(7):
            rp_fast.step(-30.0, 0.03, px_per_deg=100.0, sign=1, range_deg=14.7)
        slow_dist = 383.5 - rp_slow.pos_px
        fast_dist = 383.5 - rp_fast.pos_px
        self.assertGreater(fast_dist, slow_dist * 1.8)


if __name__ == "__main__":
    unittest.main()
