"""
Production 6-Family Dataset Recorder for Silent Band v1.3.0.

Exports Hugging Face-ready Parquet files matching PRODUCTION_AI_ARCHITECTURE.md §5:
  datasets/session_<id>_<timestamp>.parquet
  datasets/session_<id>_<timestamp>.metadata.json

Intent labels (0..5):
  0 = aiming / rest / hard negative
  1 = left_click (thumb-to-index tap)
  2 = right_click
  3 = double_click
  4 = scroll_toggle
  5 = notype_voice
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Optional

INTENT_LABELS = {
    0: "aiming",
    1: "left_click",
    2: "right_click",
    3: "double_click",
    4: "scroll_toggle",
    5: "notype_voice",
}

DRILL_FAMILIES = (
    "lines_bounds",
    "geometric_shapes",
    "organic_curves",
    "fitts_targets",
    "fine_nudges",
    "stillness_intent",
)

PARQUET_COLUMNS = (
    # Raw sensor columns
    "ts_ms",
    "ax",
    "ay",
    "az",
    "gx",
    "gy",
    "gz",
    "peak_jerk",
    "flags",
    # Canonical columns
    "yaw_u",
    "pitch_u",
    "roll_u",
    "ux_grav",
    "uy_grav",
    "uz_grav",
    "ax_lin_u",
    "ay_lin_u",
    "az_lin_u",
    "gyro_mag",
    # Pointer ground truth
    "target_x",
    "target_y",
    "target_vx",
    "target_vy",
    "drill_type",
    # Intent ground truth
    "intent_label",
    "session_id",
    "rewear_id",
)

_FLOAT_COLS = (
    "ax", "ay", "az", "gx", "gy", "gz", "peak_jerk",
    "yaw_u", "pitch_u", "roll_u",
    "ux_grav", "uy_grav", "uz_grav",
    "ax_lin_u", "ay_lin_u", "az_lin_u", "gyro_mag",
    "target_x", "target_y", "target_vx", "target_vy",
)


def _safe_id(value: str, default: str = "s1") -> str:
    clean = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(value or default)).strip("_").lower()
    return clean or default


def build_pyarrow_schema():
    import pyarrow as pa

    return pa.schema([
        ("ts_ms", pa.int64()),
        ("ax", pa.float32()),
        ("ay", pa.float32()),
        ("az", pa.float32()),
        ("gx", pa.float32()),
        ("gy", pa.float32()),
        ("gz", pa.float32()),
        ("peak_jerk", pa.float32()),
        ("flags", pa.int32()),
        ("yaw_u", pa.float32()),
        ("pitch_u", pa.float32()),
        ("roll_u", pa.float32()),
        ("ux_grav", pa.float32()),
        ("uy_grav", pa.float32()),
        ("uz_grav", pa.float32()),
        ("ax_lin_u", pa.float32()),
        ("ay_lin_u", pa.float32()),
        ("az_lin_u", pa.float32()),
        ("gyro_mag", pa.float32()),
        ("target_x", pa.float32()),
        ("target_y", pa.float32()),
        ("target_vx", pa.float32()),
        ("target_vy", pa.float32()),
        ("drill_type", pa.string()),
        ("intent_label", pa.int8()),
        ("session_id", pa.string()),
        ("rewear_id", pa.string()),
    ])


def validate_parquet_file(path: str) -> dict:
    """Read back a Parquet file and verify exact canonical schema and non-empty rows."""
    import pyarrow.parquet as pq

    table = pq.read_table(path)
    cols = tuple(table.column_names)
    missing = [c for c in PARQUET_COLUMNS if c not in cols]
    extra = [c for c in cols if c not in PARQUET_COLUMNS]
    ok = (len(missing) == 0 and len(extra) == 0 and table.num_rows > 0)
    return {
        "ok": ok,
        "rows": int(table.num_rows),
        "columns": list(cols),
        "missing": missing,
        "extra": extra,
    }


def list_recorded_sessions(out_dir: str) -> list[dict]:
    if not os.path.isdir(out_dir):
        return []
    entries = []
    for name in sorted(os.listdir(out_dir), reverse=True):
        if not name.endswith(".parquet"):
            continue
        pq_path = os.path.join(out_dir, name)
        meta_path = pq_path[:-8] + ".metadata.json"
        meta = {}
        if os.path.exists(meta_path):
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    meta = json.load(f)
            except Exception:
                meta = {}
        entries.append({
            "file": name,
            "size_kb": round(os.path.getsize(pq_path) / 1024.0, 1),
            "rows": int(meta.get("rows", 0)),
            "session_id": meta.get("session_id", ""),
            "rewear_id": meta.get("rewear_id", ""),
            "drill_counts": meta.get("drill_counts", {}),
            "intent_counts": meta.get("intent_counts", {}),
        })
    return entries


class DatasetRecorder:
    """Buffers 67 Hz canonical frames during a guided session and writes Parquet."""

    def __init__(self, out_dir: str):
        self.out_dir = out_dir
        self.active = False
        self.session_id = ""
        self.rewear_id = ""
        self.placement = "index_finger_proximal"
        self.posture = "seated_upright"
        self.firmware_version = "v2.3"
        self.screen_w = 1366
        self.screen_h = 768
        self.started_at = 0.0

        self.drill_type = "lines_bounds"
        self.intent_label = 0
        self.target_x = 0.5
        self.target_y = 0.5
        self.target_vx = 0.0
        self.target_vy = 0.0
        self.is_teleport = False
        self.cursor_x = 0.5
        self.cursor_y = 0.5

        self.rows: list[dict] = []
        self.drill_counts: dict[str, int] = {}
        self.intent_counts: dict[str, int] = {}
        self.last_saved: Optional[dict] = None

    def start(
        self,
        session_id: str,
        rewear_id: str = "r01",
        placement: str = "index_finger_proximal",
        posture: str = "seated_upright",
        screen_w: int = 1366,
        screen_h: int = 768,
        firmware_version: str = "v2.3",
    ) -> dict:
        self.active = True
        self.session_id = _safe_id(session_id, "s01")
        self.rewear_id = _safe_id(rewear_id, "r01")
        self.placement = str(placement or "index_finger_proximal")
        self.posture = str(posture or "seated_upright")
        self.screen_w = int(screen_w)
        self.screen_h = int(screen_h)
        self.firmware_version = str(firmware_version or "v2.3")
        self.started_at = time.time()
        self.rows.clear()
        self.drill_counts.clear()
        self.intent_counts.clear()
        return self.status()

    def set_ground_truth(
        self,
        target_x: Optional[float] = None,
        target_y: Optional[float] = None,
        target_vx: Optional[float] = None,
        target_vy: Optional[float] = None,
        drill_type: Optional[str] = None,
        intent_label: Optional[int] = None,
        is_teleport: Optional[bool] = None,
        cursor_x: Optional[float] = None,
        cursor_y: Optional[float] = None,
    ) -> None:
        if target_x is not None:
            self.target_x = max(0.0, min(1.0, float(target_x)))
        if target_y is not None:
            self.target_y = max(0.0, min(1.0, float(target_y)))
        if target_vx is not None:
            self.target_vx = float(target_vx)
        if target_vy is not None:
            self.target_vy = float(target_vy)
        if drill_type is not None:
            self.drill_type = str(drill_type)
        if intent_label is not None:
            lbl = int(intent_label)
            self.intent_label = lbl if lbl in INTENT_LABELS else 0
        if is_teleport is not None:
            self.is_teleport = bool(is_teleport)
        if cursor_x is not None:
            self.cursor_x = max(0.0, min(1.0, float(cursor_x)))
        if cursor_y is not None:
            self.cursor_y = max(0.0, min(1.0, float(cursor_y)))

    def push_frame(self, frame: dict) -> None:
        if not self.active or frame is None:
            return
        # Encode is_teleport in flags bit 2 (0x04) to preserve exact 27-col Parquet contract
        flags_val = int(frame.get("flags", 0))
        if self.is_teleport:
            flags_val |= 0x04
            self.is_teleport = False
        row = {
            "ts_ms": int(frame.get("ts_ms", 0)),
            "flags": flags_val,
            "drill_type": self.drill_type,
            "intent_label": int(self.intent_label),
            "session_id": self.session_id,
            "rewear_id": self.rewear_id,
            "target_x": float(self.target_x),
            "target_y": float(self.target_y),
            "target_vx": float(self.target_vx),
            "target_vy": float(self.target_vy),
        }
        for col in _FLOAT_COLS:
            if col in row:
                continue
            row[col] = float(frame.get(col, 0.0))
        self.rows.append(row)
        self.drill_counts[self.drill_type] = self.drill_counts.get(self.drill_type, 0) + 1
        lbl_key = INTENT_LABELS.get(int(self.intent_label), str(self.intent_label))
        self.intent_counts[lbl_key] = self.intent_counts.get(lbl_key, 0) + 1

    def cancel(self) -> None:
        self.active = False
        self.rows.clear()
        self.drill_counts.clear()
        self.intent_counts.clear()

    def stop_and_save(self, frontend_meta: Optional[dict] = None, now_s: Optional[float] = None) -> dict:
        if not self.rows:
            self.active = False
            return {"ok": False, "error": "No frames recorded"}

        import pyarrow as pa
        import pyarrow.parquet as pq

        os.makedirs(self.out_dir, exist_ok=True)
        ts = int(now_s if now_s is not None else time.time())
        stem = f"session_{self.session_id}_{ts}"
        pq_path = os.path.join(self.out_dir, f"{stem}.parquet")
        meta_path = os.path.join(self.out_dir, f"{stem}.metadata.json")

        arrays = {col: [r[col] for r in self.rows] for col in PARQUET_COLUMNS}
        schema = build_pyarrow_schema()
        table = pa.table(arrays, schema=schema)
        pq.write_table(table, pq_path, compression="zstd")

        meta = {
            "session_id": self.session_id,
            "rewear_id": self.rewear_id,
            "placement": self.placement,
            "posture": self.posture,
            "screen_w": self.screen_w,
            "screen_h": self.screen_h,
            "firmware_version": self.firmware_version,
            "timestamp": ts,
            "rows": len(self.rows),
            "duration_s": round(max(0.0, time.time() - self.started_at), 2),
            "drill_counts": dict(self.drill_counts),
            "intent_counts": dict(self.intent_counts),
            "columns": list(PARQUET_COLUMNS),
            "frontend": dict(frontend_meta) if frontend_meta else None,
        }
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2)

        # Keep latest index metadata.json updated for convenience
        index_path = os.path.join(self.out_dir, "metadata.json")
        with open(index_path, "w", encoding="utf-8") as f:
            json.dump({"latest": os.path.basename(pq_path), "sessions": list_recorded_sessions(self.out_dir)}, f, indent=2)

        result = {
            "ok": True,
            "file": os.path.basename(pq_path),
            "path": pq_path,
            "meta_path": meta_path,
            "rows": len(self.rows),
            "drill_counts": dict(self.drill_counts),
            "intent_counts": dict(self.intent_counts),
        }
        self.last_saved = result
        self.active = False
        self.rows.clear()
        return result

    def status(self) -> dict:
        return {
            "active": self.active,
            "session_id": self.session_id,
            "rewear_id": self.rewear_id,
            "drill_type": self.drill_type,
            "intent_label": self.intent_label,
            "intent_name": INTENT_LABELS.get(self.intent_label, "aiming"),
            "frames": len(self.rows),
            "drill_counts": dict(self.drill_counts),
            "intent_counts": dict(self.intent_counts),
            "last_saved": self.last_saved,
        }
