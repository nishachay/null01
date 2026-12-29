"""
Phase 1 benchmark trajectory logger.
Saves objective Hand-Strap vs Index-Finger 11-target runs to benchmarks/*.json
(summary metrics + decoder matrix + full cursor/IMU trajectory).
"""
import json
import os
import re
import time
from typing import Optional


def _safe_tag(tag: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(tag or "run")).strip("_").lower()
    return clean or "run"


def compute_path_efficiency(samples: list[dict]) -> Optional[float]:
    """
    Straightness ratio (0..1) = straight-line distance / total path length
    over the recorded trajectory. Higher = straighter, cleaner control.
    """
    if len(samples) < 2:
        return None
    x0, y0 = float(samples[0].get("px", 0.0)), float(samples[0].get("py", 0.0))
    x1, y1 = float(samples[-1].get("px", 0.0)), float(samples[-1].get("py", 0.0))
    net = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
    total = 0.0
    for i in range(1, len(samples)):
        dx = float(samples[i].get("px", 0.0)) - float(samples[i - 1].get("px", 0.0))
        dy = float(samples[i].get("py", 0.0)) - float(samples[i - 1].get("py", 0.0))
        total += (dx * dx + dy * dy) ** 0.5
    if total < 1e-6:
        return None
    return round(min(1.0, net / total), 3)


def save_benchmark_run(
    out_dir: str,
    tag: str,
    summary: dict,
    decoder: Optional[dict],
    samples: list[dict],
    now_s: Optional[float] = None,
) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    ts = int(now_s if now_s is not None else time.time())
    safe = _safe_tag(tag)
    filename = f"{safe}_{ts}.json"
    path = os.path.join(out_dir, filename)
    payload = {
        "tag": safe,
        "timestamp": ts,
        "summary": dict(summary or {}),
        "decoder": dict(decoder) if decoder else None,
        "sample_count": len(samples),
        "path_efficiency": compute_path_efficiency(samples),
        "samples": list(samples),
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f)
    return {"ok": True, "file": filename, "path": path, "sample_count": len(samples)}
