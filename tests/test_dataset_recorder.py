"""Unit tests for canonical 6-family Parquet DatasetRecorder schema validation."""
import json
import os
import tempfile
import unittest

from daemon.dataset_recorder import (
    DRILL_FAMILIES,
    INTENT_LABELS,
    PARQUET_COLUMNS,
    DatasetRecorder,
    list_recorded_sessions,
    validate_parquet_file,
)


def _sample_frame(ts_ms: int, jerk: float = 12.0) -> dict:
    return {
        "ts_ms": ts_ms,
        "ax": 0.01,
        "ay": -0.02,
        "az": 0.99,
        "gx": 10.5,
        "gy": -4.2,
        "gz": 2.1,
        "peak_jerk": jerk,
        "flags": 0,
        "yaw_u": 2.0,
        "pitch_u": 9.8,
        "roll_u": -3.1,
        "ux_grav": 0.01,
        "uy_grav": -0.02,
        "uz_grav": 0.999,
        "ax_lin_u": 0.0,
        "ay_lin_u": 0.0,
        "az_lin_u": -0.01,
        "gyro_mag": 11.5,
    }


class TestDatasetRecorder(unittest.TestCase):
    def test_parquet_roundtrip_and_exact_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = DatasetRecorder(tmp)
            rec.start(session_id="S01 Finger", rewear_id="R01", screen_w=1366, screen_h=768)
            for i, drill in enumerate(DRILL_FAMILIES):
                rec.set_ground_truth(
                    target_x=0.1 + 0.1 * i,
                    target_y=0.2 + 0.1 * i,
                    target_vx=0.01 * i,
                    target_vy=-0.01 * i,
                    drill_type=drill,
                    intent_label=i % len(INTENT_LABELS),
                )
                rec.push_frame(_sample_frame(1000 + i * 15, jerk=50.0 + i * 100.0))

            res = rec.stop_and_save(
                frontend_meta={"r_canon": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "canon_ready": True},
                now_s=1700000000,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["rows"], len(DRILL_FAMILIES))
            self.assertTrue(os.path.exists(res["path"]))
            self.assertTrue(os.path.exists(res["meta_path"]))

            check = validate_parquet_file(res["path"])
            self.assertTrue(check["ok"], msg=str(check))
            self.assertEqual(tuple(check["columns"]), PARQUET_COLUMNS)
            self.assertEqual(check["rows"], len(DRILL_FAMILIES))

            with open(res["meta_path"], "r", encoding="utf-8") as f:
                meta = json.load(f)
            self.assertEqual(meta["session_id"], "s01_finger")
            self.assertEqual(meta["rewear_id"], "r01")
            self.assertEqual(meta["rows"], len(DRILL_FAMILIES))
            self.assertTrue(meta["frontend"]["canon_ready"])

            sessions = list_recorded_sessions(tmp)
            self.assertEqual(len(sessions), 1)
            self.assertEqual(sessions[0]["rows"], len(DRILL_FAMILIES))

    def test_empty_session_fails_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = DatasetRecorder(tmp)
            rec.start(session_id="empty")
            res = rec.stop_and_save()
            self.assertFalse(res["ok"])
            self.assertFalse(rec.active)

    def test_target_bounds_and_intent_clamping(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = DatasetRecorder(tmp)
            rec.start("bounds")
            rec.set_ground_truth(target_x=1.5, target_y=-0.3, intent_label=99)
            self.assertEqual(rec.target_x, 1.0)
            self.assertEqual(rec.target_y, 0.0)
            self.assertEqual(rec.intent_label, 0)


if __name__ == "__main__":
    unittest.main()
