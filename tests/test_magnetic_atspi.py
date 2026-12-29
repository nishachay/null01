"""Unit tests for AT-SPI2 Magnetic UI Snapping math & config."""
import unittest

from daemon.magnetic_atspi import MagneticAtspiSnapper, compute_snap_delta


class TestMagneticAtspi(unittest.TestCase):
    def test_zero_pull_during_fast_sweep(self):
        targets = [(500.0, 300.0, 40.0, 24.0)]
        dx, dy, hit = compute_snap_delta(480.0, 300.0, speed_px_s=500.0, targets=targets, radius_px=65.0)
        self.assertEqual((dx, dy), (0.0, 0.0))
        self.assertIsNone(hit)

    def test_pulls_smoothly_toward_nearby_button_when_slow(self):
        targets = [(500.0, 300.0, 40.0, 24.0)]
        dx, dy, hit = compute_snap_delta(475.0, 310.0, speed_px_s=40.0, targets=targets, radius_px=65.0)
        self.assertGreater(dx, 0.0)
        self.assertLess(dy, 0.0)
        self.assertEqual(hit, (500.0, 300.0))
        # Never overshoots past center
        self.assertLess(dx, 25.0)
        self.assertGreater(dy, -10.0)

    def test_ignores_outside_radius_and_giant_panels(self):
        giant = [(500.0, 300.0, 900.0, 500.0)]
        dx, dy, hit = compute_snap_delta(480.0, 300.0, speed_px_s=10.0, targets=giant, radius_px=65.0)
        self.assertEqual((dx, dy), (0.0, 0.0))
        self.assertIsNone(hit)

        far = [(800.0, 600.0, 40.0, 24.0)]
        dx2, dy2, hit2 = compute_snap_delta(480.0, 300.0, speed_px_s=10.0, targets=far, radius_px=65.0)
        self.assertEqual((dx2, dy2), (0.0, 0.0))
        self.assertIsNone(hit2)

    def test_snapper_respects_disable_and_radius_clamp(self):
        # Default pull_enabled=False -> never auto-moves cursor!
        sn_def = MagneticAtspiSnapper(enabled=True, radius_px=65.0)
        sn_def.set_targets_for_test([(500.0, 300.0, 32.0, 24.0)])
        self.assertEqual(sn_def.pull(480.0, 300.0, speed_px_s=20.0), (0.0, 0.0))

        sn = MagneticAtspiSnapper(enabled=True, radius_px=65.0, pull_enabled=True)
        sn.set_targets_for_test([(500.0, 300.0, 32.0, 24.0)])
        dx, _ = sn.pull(480.0, 300.0, speed_px_s=20.0)
        self.assertGreater(dx, 0.0)
        self.assertTrue(sn.last_snapped)

        sn.set_config(enabled=False, radius_px=150.0)
        self.assertEqual(sn.radius_px, 90.0)
        dx0, dy0 = sn.pull(480.0, 300.0, speed_px_s=20.0)
        self.assertEqual((dx0, dy0), (0.0, 0.0))

    def test_is_hovering_detects_cached_button(self):
        sn = MagneticAtspiSnapper(enabled=True)
        sn.set_targets_for_test([(100.0, 200.0, 80.0, 30.0)])
        self.assertTrue(sn.is_hovering(140.0, 215.0))
        self.assertTrue(sn.is_hovering(95.0, 215.0))   # within 8px pad
        self.assertFalse(sn.is_hovering(300.0, 300.0))

    def test_directional_gate_releases_when_moving_away(self):
        targets = [(500.0, 300.0, 40.0, 24.0)]
        # Moving LEFT (vx=-50) while cursor is left of button (485) -> moving AWAY -> zero pull!
        dx, dy, hit = compute_snap_delta(485.0, 300.0, speed_px_s=50.0, targets=targets, radius_px=20.0, vx=-50.0, vy=0.0)
        self.assertEqual((dx, dy), (0.0, 0.0))
        self.assertIsNone(hit)
        # Moving RIGHT (vx=+50) toward button -> gentle pull!
        dx2, _, hit2 = compute_snap_delta(485.0, 300.0, speed_px_s=50.0, targets=targets, radius_px=20.0, vx=50.0, vy=0.0)
        self.assertGreater(dx2, 0.0)
        self.assertEqual(hit2, (500.0, 300.0))

    def test_overlapping_neighbor_caps_effective_radius(self):
        # Neighbor 30 px away -> eff_radius capped at 0.4 * 30 = 12 px
        pair = [(100.0, 100.0, 28.0, 24.0), (130.0, 100.0, 28.0, 24.0)]
        dx, dy, hit = compute_snap_delta(115.0, 100.0, speed_px_s=20.0, targets=pair, radius_px=20.0)
        self.assertEqual((dx, dy), (0.0, 0.0))
        self.assertIsNone(hit)


if __name__ == "__main__":
    unittest.main()
