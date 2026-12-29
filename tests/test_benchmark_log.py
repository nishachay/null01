"""Unit tests for Phase 1 benchmark trajectory logger."""
import json
import os
import tempfile
import unittest

from daemon.benchmark_log import compute_path_efficiency, save_benchmark_run


class TestBenchmarkLog(unittest.TestCase):
    def test_straight_path_efficiency_is_one(self):
        samples = [
            {"t": 0, "px": 100.0, "py": 200.0},
            {"t": 15, "px": 200.0, "py": 200.0},
            {"t": 30, "px": 300.0, "py": 200.0},
        ]
        self.assertAlmostEqual(compute_path_efficiency(samples), 1.0, places=3)

    def test_detour_path_efficiency_is_lower(self):
        samples = [
            {"t": 0, "px": 0.0, "py": 0.0},
            {"t": 15, "px": 0.0, "py": 100.0},
            {"t": 30, "px": 100.0, "py": 100.0},
            {"t": 45, "px": 100.0, "py": 0.0},
        ]
        eff = compute_path_efficiency(samples)
        self.assertIsNotNone(eff)
        self.assertAlmostEqual(eff, 100.0 / 300.0, delta=0.01)

    def test_save_benchmark_run_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            res = save_benchmark_run(
                out_dir=td,
                tag="Index Finger!",
                summary={"sepDeg": 82.4, "symX": 0.96, "symY": 0.93, "avgT": 620, "avgO": 12, "hits": 11},
                decoder={"axis_sep_deg": 82.4, "sym_lr": 0.96, "sym_ud": 0.93},
                samples=[
                    {"t": 0, "px": 683.0, "py": 384.0, "gx": 0.0, "gy": 0.0, "gz": 0.0},
                    {"t": 15, "px": 750.0, "py": 384.0, "gx": 0.0, "gy": -20.0, "gz": 0.0},
                ],
                now_s=1700000000,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["file"], "index_finger_1700000000.json")
            self.assertTrue(os.path.exists(res["path"]))
            with open(res["path"], "r", encoding="utf-8") as f:
                data = json.load(f)
            self.assertEqual(data["sample_count"], 2)
            self.assertEqual(data["summary"]["hits"], 11)
            self.assertAlmostEqual(data["path_efficiency"], 1.0, places=3)


if __name__ == "__main__":
    unittest.main()
