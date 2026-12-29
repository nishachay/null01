"""
Milestone 2 Dataset Cleaner for Silent Band pointer_net.onnx.

Implements the verified consensus fixes from THREE_WAY_AUDIT_SYNTHESIS.md:
  1. Drops stub / dead / weak sessions (s08, s10, s11, s13, s16, s18, s01, s03).
  2. Uses s04, s05, s06, s07, s09, s12, s14, s15 for train (leave s17 + s19 unseen!).
  3. Bypasses the old pitch_u/roll_u 90-deg fallback bug: builds 9 clean channels:
       [gx_deb, gy_deb, gz_deb, ux_grav, uy_grav, uz_grav, ax_lin_u, ay_lin_u, az_lin_u]
     with per-session stillness ZUPT de-biasing (eliminates residual -1.92 deg/s gy bias).
  4. Filters continuous drills (lines_bounds, geometric_shapes, organic_curves)
     inside the reachable inner box [0.22, 0.78], masks teleport spikes
     (|target_vx| > 0.025 or |target_vy| > 0.025), and smooths 20 Hz UI stair-steps
     with a 5-frame moving average.
  5. Preserves stillness_intent frames strictly as zero-velocity anchors (0, 0).
  6. Excludes fitts_targets & fine_nudges from per-frame velocity MSE.
  7. Measures optimal lag (0..+6 frames) across train sessions and outputs clean
     (X_seq[N, 16, 9], y_vel[N, 2], is_still[N], session_ids) to ml/clean_pointer_data.npz.

Usage:
  python3 ml/prepare_pointer_dataset.py
"""
from __future__ import annotations

import glob
import json
import os
import sys

import numpy as np
import pyarrow.parquet as pq

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATASETS_DIR = os.path.join(BASE_DIR, "datasets")
OUT_NPZ = os.path.join(BASE_DIR, "ml", "clean_pointer_data.npz")
OUT_REPORT = os.path.join(BASE_DIR, "ml", "clean_pointer_report.json")

TRAIN_SESSIONS = ("s04", "s05", "s06", "s07", "s09", "s12", "s14", "s15")
HOLDOUT_SESSIONS = ("s17", "s19")
CONTINUOUS_DRILLS = {"lines_bounds", "geometric_shapes", "organic_curves"}
SEQ_LEN = 16
MAX_V_SPIKE = 0.025
SMOOTH_WIN = 5
REACH_MIN = 0.22
REACH_MAX = 0.78
LAG_SHIFT_DEFAULT = 4  # +60 ms verified peak correlation


def moving_average(arr: np.ndarray, win: int) -> np.ndarray:
    if win <= 1 or len(arr) < win:
        return arr.copy()
    kernel = np.ones(win, dtype=np.float64) / float(win)
    out = np.convolve(arr, kernel, mode="same")
    # Preserve edge magnitudes cleanly
    half = win // 2
    out[:half] = arr[:half]
    out[-half:] = arr[-half:]
    return out


def compute_session_bias(gx: np.ndarray, gy: np.ndarray, gz: np.ndarray, drills: np.ndarray) -> np.ndarray:
    """
    Estimate resting gyro bias per session using stillness_intent frames first
    (median resists bumps), falling back to lowest-10%-speed frames if absent.
    """
    g = np.stack([gx, gy, gz], axis=1)
    still_mask = drills == "stillness_intent"
    if still_mask.sum() >= 50:
        gs = g[still_mask]
        mag = np.linalg.norm(gs, axis=1)
        quiet = mag <= np.percentile(mag, 70)
        if quiet.sum() >= 20:
            return np.median(gs[quiet], axis=0)
        return np.median(gs, axis=0)
    mag = np.linalg.norm(g, axis=1)
    quiet = mag <= np.percentile(mag, 10)
    return np.median(g[quiet], axis=0)


def load_session_files(datasets_dir: str) -> dict[str, dict]:
    """Load the largest valid Parquet file for each session ID in TRAIN/HOLDOUT."""
    by_sid: dict[str, tuple[int, str]] = {}
    target_ids = set(TRAIN_SESSIONS) | set(HOLDOUT_SESSIONS)
    for path in sorted(glob.glob(os.path.join(datasets_dir, "*.parquet"))):
        tb = pq.read_table(path)
        if tb.num_rows < 6000:
            continue
        sids = tb["session_id"].to_pylist()
        sid = str(sids[0]) if sids else ""
        if sid not in target_ids:
            continue
        prev = by_sid.get(sid)
        if prev is None or tb.num_rows > prev[0]:
            by_sid[sid] = (tb.num_rows, path)

    loaded: dict[str, dict] = {}
    for sid, (_, path) in sorted(by_sid.items()):
        tb = pq.read_table(path)
        d = {c: tb[c].to_numpy(zero_copy_only=False) for c in tb.column_names}
        gx = d["gx"].astype(np.float64)
        gy = d["gy"].astype(np.float64)
        gz = d["gz"].astype(np.float64)
        drills = np.asarray(tb["drill_type"].to_pylist(), dtype=object)
        bias = compute_session_bias(gx, gy, gz, drills)

        gx_d = gx - bias[0]
        gy_d = gy - bias[1]
        gz_d = gz - bias[2]

        # Reconstruct gravity-subtracted linear accel cleanly from raw accel - u_grav
        ux = d["ux_grav"].astype(np.float64)
        uy = d["uy_grav"].astype(np.float64)
        uz = d["uz_grav"].astype(np.float64)
        unorm = np.sqrt(ux * ux + uy * uy + uz * uz)
        valid_g = unorm > 0.5
        ux = np.where(valid_g, ux / np.maximum(unorm, 1e-6), 0.0)
        uy = np.where(valid_g, uy / np.maximum(unorm, 1e-6), 0.0)
        uz = np.where(valid_g, uz / np.maximum(unorm, 1e-6), 1.0)

        ax_lin = d["ax"].astype(np.float64) - ux
        ay_lin = d["ay"].astype(np.float64) - uy
        az_lin = d["az"].astype(np.float64) - uz

        # Compute clean smoothed target velocities from finite differences of target pos
        # while masking teleport spikes & zero-padded gravity startup frames.
        tx = d["target_x"].astype(np.float64)
        ty = d["target_y"].astype(np.float64)
        tvx_raw = d["target_vx"].astype(np.float64)
        tvy_raw = d["target_vy"].astype(np.float64)

        no_spike = (np.abs(tvx_raw) <= MAX_V_SPIKE) & (np.abs(tvy_raw) <= MAX_V_SPIKE)
        # Mask out broken gravity startup rows (where derived u_grav stuck at exact 0,0,1)
        is_stuck_grav = (ux == 0.0) & (uy == 0.0) & (uz == 1.0) & (d["gyro_mag"].astype(np.float64) == 0.0)

        tvx_sm = moving_average(np.where(no_spike, tvx_raw, 0.0), SMOOTH_WIN)
        tvy_sm = moving_average(np.where(no_spike, tvy_raw, 0.0), SMOOTH_WIN)

        # Re-flag rows within half window of a spike so smoothing never smears teleports
        spike_mask = ~no_spike
        if spike_mask.any():
            pad = np.convolve(spike_mask.astype(np.int32), np.ones(SMOOTH_WIN, dtype=np.int32), mode="same") > 0
        else:
            pad = np.zeros_like(no_spike, dtype=bool)

        in_reach = (tx >= REACH_MIN) & (tx <= REACH_MAX) & (ty >= REACH_MIN) & (ty <= REACH_MAX)
        is_cont = np.array([x in CONTINUOUS_DRILLS for x in drills], dtype=bool)
        is_still = drills == "stillness_intent"

        valid_move = is_cont & in_reach & (~pad) & (~is_stuck_grav) & valid_g
        valid_still = is_still & (~is_stuck_grav) & valid_g

        feats = np.stack([gx_d, gy_d, gz_d, ux, uy, uz, ax_lin, ay_lin, az_lin], axis=1).astype(np.float32)
        targets = np.stack([tvx_sm, tvy_sm], axis=1).astype(np.float32)
        # Zero target strictly on stillness anchors
        targets[valid_still] = 0.0

        loaded[sid] = {
            "path": path,
            "rows": int(tb.num_rows),
            "bias": [round(float(x), 3) for x in bias],
            "feats": feats,
            "targets": targets,
            "valid_move": valid_move,
            "valid_still": valid_still,
            "ts_ms": d["ts_ms"].astype(np.int64),
            "drills": drills,
        }
    return loaded


def find_best_lag(sessions: dict[str, dict], sids: tuple[str, ...]) -> tuple[int, list[dict]]:
    """Measure peak cross-correlation lag (0..+30 frames = 0..450 ms) between (-gz, +gy) and (tvx, tvy)."""
    rows = []
    best_lag = LAG_SHIFT_DEFAULT
    best_score = -1.0
    for lag in range(0, 31):
        cx_list, cy_list = [], []
        for sid in sids:
            if sid not in sessions:
                continue
            s = sessions[sid]
            f = s["feats"]
            y = s["targets"]
            m = s["valid_move"]
            n = len(f)
            if lag >= n:
                continue
            if lag == 0:
                gx_s, gy_s = -f[:, 2], f[:, 1]
                tx_s, ty_s = y[:, 0], y[:, 1]
                ms = m
            else:
                # Target at t matches IMU at t - lag (or human follows target lag frames later:
                # gyro at t+lag tracks target at t -> compare gyro[lag:] vs target[:-lag])
                gx_s, gy_s = -f[lag:, 2], f[lag:, 1]
                tx_s, ty_s = y[:-lag, 0], y[:-lag, 1]
                ms = m[:-lag] & m[lag:]
            if ms.sum() < 200:
                continue
            cx_list.append(float(np.corrcoef(gx_s[ms], tx_s[ms])[0, 1]))
            cy_list.append(float(np.corrcoef(gy_s[ms], ty_s[ms])[0, 1]))
        mx = float(np.mean(cx_list)) if cx_list else 0.0
        my = float(np.mean(cy_list)) if cy_list else 0.0
        score = 0.5 * (mx + my)
        rows.append({"lag_frames": lag, "lag_ms": lag * 15, "corr_x": round(mx, 4), "corr_y": round(my, 4), "score": round(score, 4)})
        if score > best_score:
            best_score = score
            best_lag = lag
    return best_lag, rows


def build_windows(
    sessions: dict[str, dict],
    sids: tuple[str, ...],
    seq_len: int,
    lag_frames: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """
    Build strictly causal [N, seq_len, 9] windows aligned to targets at t - lag_frames.
    (A frame captured at t predicts the smoothed target velocity from lag_frames earlier,
     so runtime inference has ZERO future lookahead lag.)
    """
    xs, ys, stills, sidx = [], [], [], []
    for i_s, sid in enumerate(sids):
        if sid not in sessions:
            continue
        s = sessions[sid]
        feats = s["feats"]
        targets = s["targets"]
        vm = s["valid_move"]
        vs = s["valid_still"]
        ts = s["ts_ms"]
        n = len(feats)
        for t in range(max(seq_len - 1, lag_frames), n):
            t_tgt = t - lag_frames
            is_m = bool(vm[t_tgt] and vm[t])
            is_st = bool(vs[t_tgt] and vs[t])
            if not (is_m or is_st):
                continue
            # Reject windows spanning a BLE gap > 60 ms
            dts = np.diff(ts[t - seq_len + 1 : t + 1])
            if dts.size and dts.max() > 60:
                continue
            xs.append(feats[t - seq_len + 1 : t + 1])
            ys.append(targets[t_tgt] if is_m else np.array([0.0, 0.0], dtype=np.float32))
            stills.append(1 if is_st else 0)
            sidx.append(i_s)
    return (
        np.asarray(xs, dtype=np.float32),
        np.asarray(ys, dtype=np.float32),
        np.asarray(stills, dtype=np.int8),
        np.asarray(sidx, dtype=np.int16),
    )


def build_traj_blocks(
    sessions: dict[str, dict],
    sids: tuple[str, ...],
    seq_len: int,
    rollout_len: int,
    lag_frames: int,
    stride: int = 8,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Build strictly gap-free contiguous blocks of length (seq_len + rollout_len - 1)
    inside continuous reachable moving drills so PointerNet can train with exact
    Multi-Step Integrated Trajectory Loss (L_traj, 32 frames = ~0.5 s).
    Returns:
      X_blk: [M, seq_len + rollout_len - 1, 9]
      y_blk: [M, rollout_len, 2]  (targets aligned by lag_frames)
    """
    total = seq_len + rollout_len - 1
    xs, ys = [], []
    for sid in sids:
        if sid not in sessions:
            continue
        s = sessions[sid]
        feats = s["feats"]
        targets = s["targets"]
        vm = s["valid_move"]
        ts = s["ts_ms"]
        n = len(feats)
        t_start = max(0, lag_frames)
        t = t_start
        while t + total <= n:
            t_end = t + total
            # Ensure every target in the rollout is clean moving & gap-free
            tgt_lo = t + seq_len - 1 - lag_frames
            tgt_hi = tgt_lo + rollout_len
            if tgt_lo < 0 or tgt_hi > n:
                t += stride
                continue
            if not (vm[tgt_lo:tgt_hi].all() and vm[t:t_end].all()):
                t += stride
                continue
            dts = np.diff(ts[t:t_end])
            if dts.size and dts.max() > 45:
                t += stride
                continue
            xs.append(feats[t:t_end])
            ys.append(targets[tgt_lo:tgt_hi])
            t += stride
    return np.asarray(xs, dtype=np.float32), np.asarray(ys, dtype=np.float32)


def main() -> int:
    sessions = load_session_files(DATASETS_DIR)
    if not sessions:
        print("No valid sessions found in", DATASETS_DIR, file=sys.stderr)
        return 1

    best_lag, lag_table = find_best_lag(sessions, TRAIN_SESSIONS)
    print(f"Best lag across train sessions: +{best_lag} frames (+{best_lag * 15} ms)")
    for row in lag_table:
        print(f"  lag=+{row['lag_frames']} ({row['lag_ms']:3d} ms) | corr_x={row['corr_x']:+.4f} corr_y={row['corr_y']:+.4f} score={row['score']:+.4f}")

    X_tr, y_tr, st_tr, id_tr = build_windows(sessions, TRAIN_SESSIONS, SEQ_LEN, best_lag)
    X_ho, y_ho, st_ho, id_ho = build_windows(sessions, HOLDOUT_SESSIONS, SEQ_LEN, best_lag)
    ROLLOUT = 32  # ~0.5 s integrated trajectory loss
    Xb_tr, yb_tr = build_traj_blocks(sessions, TRAIN_SESSIONS, SEQ_LEN, ROLLOUT, best_lag, stride=8)
    Xb_ho, yb_ho = build_traj_blocks(sessions, HOLDOUT_SESSIONS, SEQ_LEN, ROLLOUT, best_lag, stride=8)

    # Fit per-channel normalization stats strictly on TRAIN set (no leakage!)
    flat = X_tr.reshape(-1, X_tr.shape[-1])
    mean = flat.mean(axis=0).astype(np.float32)
    std = np.maximum(flat.std(axis=0), 1e-4).astype(np.float32)

    os.makedirs(os.path.dirname(OUT_NPZ), exist_ok=True)
    np.savez_compressed(
        OUT_NPZ,
        X_train=X_tr,
        y_train=y_tr,
        still_train=st_tr,
        sid_train=id_tr,
        X_holdout=X_ho,
        y_holdout=y_ho,
        still_holdout=st_ho,
        sid_holdout=id_ho,
        Xb_train=Xb_tr,
        yb_train=yb_tr,
        Xb_holdout=Xb_ho,
        yb_holdout=yb_ho,
        rollout_len=np.int32(ROLLOUT),
        train_sessions=np.array(TRAIN_SESSIONS),
        holdout_sessions=np.array(HOLDOUT_SESSIONS),
        feat_mean=mean,
        feat_std=std,
        best_lag_frames=np.int32(best_lag),
        seq_len=np.int32(SEQ_LEN),
        channels=np.array(["gx_deb", "gy_deb", "gz_deb", "ux_grav", "uy_grav", "uz_grav", "ax_lin_u", "ay_lin_u", "az_lin_u"]),
    )

    report = {
        "train_sessions": list(TRAIN_SESSIONS),
        "holdout_sessions": list(HOLDOUT_SESSIONS),
        "best_lag_frames": best_lag,
        "best_lag_ms": best_lag * 15,
        "lag_sweep": lag_table,
        "train_windows": int(len(X_tr)),
        "train_still_windows": int(st_tr.sum()),
        "holdout_windows": int(len(X_ho)),
        "holdout_still_windows": int(st_ho.sum()),
        "train_traj_blocks_32f": int(len(Xb_tr)),
        "holdout_traj_blocks_32f": int(len(Xb_ho)),
        "feat_mean": [round(float(x), 5) for x in mean],
        "feat_std": [round(float(x), 5) for x in std],
        "per_session_bias": {sid: s["bias"] for sid, s in sessions.items()},
    }
    with open(OUT_REPORT, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(f"\nSaved {OUT_NPZ} ({os.path.getsize(OUT_NPZ)/1024/1024:.2f} MB)")
    print(f"  Train:   {len(X_tr):6d} windows ({int(st_tr.sum()):5d} still) | {len(Xb_tr):5d} 0.5s traj blocks")
    print(f"  Holdout: {len(X_ho):6d} windows ({int(st_ho.sum()):5d} still) | {len(Xb_ho):5d} 0.5s traj blocks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
