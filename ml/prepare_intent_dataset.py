"""
Build causal 28x11 gravity/roll-invariant training dataset for Null 01 Model 2 (`models/intent_net.onnx`).

Fixes over v0.1:
  - Strips raw hand-dependent (ux_grav, uy_grav, uz_grav) that caused intent_net.onnx to go
    blind whenever the user's wrist rolled away from flat!
  - Replaces channels 3..5 with 100% rotation-invariant scalars:
      [a_lin_mag, tkeo_jerk_log, local_jerk_prom_log]
  - Mines high-gyro fast-motion hard negatives from `session_neon_live_debug_*.parquet`
    in addition to `session_s*.parquet` and `session_intent_right_click_*.parquet`.
"""
from __future__ import annotations

import glob
import json
import os
from typing import Optional

import numpy as np

SEQ_LEN = 28
NUM_CHANNELS = 11
CLASS_NAMES = ("aiming", "thumb_tap")


def extract_11ch_features(cols: dict[str, np.ndarray]) -> np.ndarray:
    gx = np.asarray(cols["gx"], dtype=np.float32)
    gy = np.asarray(cols["gy"], dtype=np.float32)
    gz = np.asarray(cols["gz"], dtype=np.float32)

    lbl = np.asarray(cols.get("intent_label", np.zeros(len(gx))), dtype=np.int8)
    drill = cols.get("drill_type")
    if drill is not None:
        still_mask = np.asarray([str(d) == "stillness_intent" for d in drill], dtype=bool)
    else:
        still_mask = lbl == 0
    g_raw = np.stack([gx, gy, gz], axis=1)
    if still_mask.sum() >= 30:
        bias = np.median(g_raw[still_mask], axis=0)
    else:
        g_norm = np.linalg.norm(g_raw, axis=1)
        thr = np.percentile(g_norm, 25)
        q_mask = g_norm <= max(thr, 1e-3)
        bias = np.median(g_raw[q_mask], axis=0) if q_mask.sum() >= 10 else np.zeros(3, dtype=np.float32)
    g_deb = g_raw - bias

    alx = np.asarray(cols["ax_lin_u"], dtype=np.float32)
    aly = np.asarray(cols["ay_lin_u"], dtype=np.float32)
    alz = np.asarray(cols["az_lin_u"], dtype=np.float32)
    a_mag = np.sqrt(alx * alx + aly * aly + alz * alz).astype(np.float32)

    g_mag = np.linalg.norm(g_deb, axis=1).astype(np.float32)
    pj = np.maximum(0.0, np.asarray(cols["peak_jerk"], dtype=np.float32))
    pj_log = np.log1p(pj).astype(np.float32)

    # Strictly causal 1D TKEO energy & local rolling contrast (100% roll/hand invariant!)
    pj_prev = np.concatenate([[pj[0]], pj[:-1]]) if len(pj) else pj
    pj_prev2 = np.concatenate([[pj[0], pj[0]], pj[:-2]]) if len(pj) >= 2 else pj_prev
    tkeo_pj = np.log1p(np.sqrt(np.maximum(0.0, pj * pj - pj_prev * pj_prev2))).astype(np.float32)

    prom = np.zeros_like(pj, dtype=np.float32)
    for i in range(len(pj)):
        s0 = max(0, i - 14)
        s1 = max(1, i)
        base = float(np.median(pj[s0:s1])) if s1 > s0 else 0.0
        prom[i] = np.log1p(max(0.0, float(pj[i]) - base))

    return np.stack(
        [g_deb[:, 0], g_deb[:, 1], g_deb[:, 2], a_mag, tkeo_pj, prom, alx, aly, alz, g_mag, pj_log],
        axis=1,
    ).astype(np.float32)


def find_cue_segments(labels: np.ndarray) -> list[tuple[int, int, int]]:
    segs: list[tuple[int, int, int]] = []
    n = len(labels)
    i = 0
    while i < n:
        c = int(labels[i])
        if c > 0:
            j = i + 1
            while j < n and int(labels[j]) == c:
                j += 1
            segs.append((i, j, c))
            i = j
        else:
            i += 1
    return segs


def peak_index_in_segment(feat: np.ndarray, start: int, end: int, cls_id: int) -> int:
    if end <= start + 1:
        return start
    pj = feat[start:end, 10]
    gm = feat[start:end, 9]
    if cls_id in (1, 3):
        return start + int(np.argmax(pj))
    score = (pj / (float(pj.max()) + 1e-4)) * 0.5 + (gm / (float(gm.max()) + 1e-4)) * 0.5
    return start + int(np.argmax(score))


def find_tap_peaks(feat: np.ndarray, start: int, end: int, cls_id: int) -> list[int]:
    """Return 1 peak for single tap (cls 1), up to 2 separated peaks for double tap (cls 3)."""
    if cls_id != 3:
        return [peak_index_in_segment(feat, start, end, cls_id)]
    pj = feat[start:end, 10]
    p1 = int(np.argmax(pj))
    pj2 = pj.copy()
    pj2[max(0, p1 - 6):min(len(pj2), p1 + 7)] = -1.0
    p2 = int(np.argmax(pj2))
    peaks = [start + p1]
    if pj2[p2] > float(np.percentile(pj, 60)):
        peaks.append(start + p2)
    return sorted(peaks)


def build_session_windows(
    feat: np.ndarray,
    labels: np.ndarray,
    seq_len: int = SEQ_LEN,
    neg_stride: int = 8,
    max_neg: Optional[int] = None,
    treat_all_as_neg: bool = False,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    n = len(feat)
    if n < seq_len:
        return (
            np.zeros((0, seq_len, feat.shape[1]), dtype=np.float32),
            np.zeros((0,), dtype=np.int64),
            np.zeros((0,), dtype=np.float32),
        )

    xs: list[np.ndarray] = []
    ys: list[int] = []
    fs: list[float] = []

    pos_mask = np.zeros(n, dtype=bool)
    if not treat_all_as_neg:
        for s, e, c in find_cue_segments(labels):
            if c not in (1, 3):
                continue
            pos_mask[max(0, s - 6):min(n, e + 6)] = True
            for pk in find_tap_peaks(feat, s, e, c):
                for off in (-1, 0, 1, 2):
                    end_i = pk + off + 1
                    if seq_len <= end_i <= n:
                        xs.append(feat[end_i - seq_len:end_i])
                        ys.append(1)
                        fs.append(0.0)
                for off in (-5, -4, -3, -2):
                    end_i = pk + off + 1
                    if seq_len <= end_i <= n:
                        xs.append(feat[end_i - seq_len:end_i])
                        ys.append(0)
                        fs.append(1.0)

    neg_indices = [i for i in range(seq_len, n + 1, max(1, neg_stride)) if not pos_mask[i - 1]]
    if max_neg is not None and len(neg_indices) > max_neg:
        energies = np.array([feat[i - 1, 10] + 0.05 * feat[i - 1, 9] for i in neg_indices])
        n_hard = max_neg // 2
        hard_idx = np.argsort(energies)[-n_hard:]
        rest_pool = np.setdiff1d(np.arange(len(neg_indices)), hard_idx)
        rng = np.random.default_rng(42)
        unif_idx = rng.choice(rest_pool, size=min(len(rest_pool), max_neg - len(hard_idx)), replace=False)
        chosen = np.sort(np.concatenate([hard_idx, unif_idx]))
        neg_indices = [neg_indices[k] for k in chosen]

    for end_i in neg_indices:
        xs.append(feat[end_i - seq_len:end_i])
        ys.append(0)
        fs.append(0.0)

    if not xs:
        return (
            np.zeros((0, seq_len, feat.shape[1]), dtype=np.float32),
            np.zeros((0,), dtype=np.int64),
            np.zeros((0,), dtype=np.float32),
        )
    return (
        np.asarray(xs, dtype=np.float32),
        np.asarray(ys, dtype=np.int64),
        np.asarray(fs, dtype=np.float32),
    )


def prepare_intent_dataset(
    datasets_dir: str = "datasets",
    out_path: str = "ml/clean_intent_data.npz",
    max_neg_per_aim_session: int = 1600,
) -> dict:
    import pyarrow.parquet as pq

    lc_files = sorted(glob.glob(os.path.join(datasets_dir, "session_intent_left_click_*.parquet")))
    dc_files = sorted(glob.glob(os.path.join(datasets_dir, "session_intent_double_click_*.parquet")))
    rc_files = sorted(glob.glob(os.path.join(datasets_dir, "session_intent_right_click_*.parquet")))
    aim_files = sorted(glob.glob(os.path.join(datasets_dir, "session_s*.parquet")))
    live_debug_files = sorted(glob.glob(os.path.join(datasets_dir, "session_neon_live_debug_*.parquet")))

    X_tr, y_tr, f_tr = [], [], []
    X_va, y_va, f_va = [], [], []

    val_intent = {lc_files[-1]} if len(lc_files) >= 2 else set()

    for fp in lc_files + dc_files:
        tbl = pq.read_table(fp)
        cols = {k: tbl[k].to_numpy() for k in tbl.column_names}
        feat = extract_11ch_features(cols)
        lbl = np.asarray(cols["intent_label"], dtype=np.int8)
        X, y, f = build_session_windows(feat, lbl, seq_len=SEQ_LEN, neg_stride=8, max_neg=600)
        if fp in val_intent:
            X_va.append(X); y_va.append(y); f_va.append(f)
        else:
            X_tr.append(X); y_tr.append(y); f_tr.append(f)

    for fp in rc_files:
        tbl = pq.read_table(fp)
        cols = {k: tbl[k].to_numpy() for k in tbl.column_names}
        feat = extract_11ch_features(cols)
        lbl = np.zeros(len(feat), dtype=np.int8)
        X, y, f = build_session_windows(feat, lbl, seq_len=SEQ_LEN, neg_stride=6, max_neg=800, treat_all_as_neg=True)
        X_tr.append(X); y_tr.append(y); f_tr.append(f)

    # Hard-negative fast-motion aiming bumps from real live desktop sessions (pre_gyro >= 45 dps)
    live_neg_total = 0
    for fp in live_debug_files:
        tbl = pq.read_table(fp)
        cols = {k: tbl[k].to_numpy() for k in tbl.column_names}
        feat = extract_11ch_features(cols)
        # Keep only clearly fast-moving frames (gyro_mag >= 45 dps) as safe hard negatives
        fast_mask = feat[:, 9] >= 45.0
        if fast_mask.sum() >= SEQ_LEN:
            lbl = np.zeros(len(feat), dtype=np.int8)
            X, y, f = build_session_windows(feat, lbl, seq_len=SEQ_LEN, neg_stride=8, max_neg=1200, treat_all_as_neg=True)
            # Filter windows whose pre-tap median gyro is >= 45 dps (avoid labeling real live clicks as neg!)
            keep = np.median(X[:, -12:-2, 9], axis=1) >= 45.0
            if keep.any():
                X_tr.append(X[keep]); y_tr.append(y[keep]); f_tr.append(f[keep])
                live_neg_total += int(keep.sum())

    aim_neg_total = 0
    for fp in aim_files:
        base = os.path.basename(fp)
        if any(bad in base for bad in ("_s08_", "_s10_", "_s11_", "_s13_", "_s16_", "_s18_")):
            continue
        tbl = pq.read_table(fp)
        if tbl.num_rows < 200:
            continue
        cols = {k: tbl[k].to_numpy() for k in tbl.column_names}
        feat = extract_11ch_features(cols)
        lbl = np.zeros(len(feat), dtype=np.int8)
        is_val = ("_s17_" in base) or ("_s19_" in base)
        X, y, f = build_session_windows(
            feat, lbl, seq_len=SEQ_LEN, neg_stride=5, max_neg=max_neg_per_aim_session
        )
        aim_neg_total += len(X)
        if is_val:
            X_va.append(X); y_va.append(y); f_va.append(f)
        else:
            X_tr.append(X); y_tr.append(y); f_tr.append(f)

    X_train = np.concatenate(X_tr, axis=0)
    y_train = np.concatenate(y_tr, axis=0)
    f_train = np.concatenate(f_tr, axis=0)
    X_val = np.concatenate(X_va, axis=0)
    y_val = np.concatenate(y_va, axis=0)
    f_val = np.concatenate(f_va, axis=0)

    norm_mean = X_train.reshape(-1, NUM_CHANNELS).mean(axis=0).astype(np.float32)
    norm_std = np.maximum(X_train.reshape(-1, NUM_CHANNELS).std(axis=0), 1e-4).astype(np.float32)

    meta = {
        "mode": "binary_thumb_tap_roll_invariant",
        "seq_len": SEQ_LEN,
        "num_channels": NUM_CHANNELS,
        "class_names": list(CLASS_NAMES),
        "train_windows": int(len(X_train)),
        "train_pos": int((y_train == 1).sum()),
        "train_neg": int((y_train == 0).sum()),
        "train_flinch": int((f_train == 1.0).sum()),
        "val_windows": int(len(X_val)),
        "val_pos": int((y_val == 1).sum()),
        "val_neg": int((y_val == 0).sum()),
        "val_intent_files": sorted(os.path.basename(p) for p in val_intent),
        "aim_neg_total": int(aim_neg_total),
        "live_debug_hard_neg_total": int(live_neg_total),
    }

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    np.savez_compressed(
        out_path,
        X_train=X_train,
        y_train=y_train,
        f_train=f_train,
        X_val=X_val,
        y_val=y_val,
        f_val=f_val,
        norm_mean=norm_mean,
        norm_std=norm_std,
        meta_json=json.dumps(meta),
    )
    return meta


if __name__ == "__main__":
    print(json.dumps(prepare_intent_dataset(), indent=2))
