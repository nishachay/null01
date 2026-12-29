"""
Pure-Python IMA-ADPCM decoder for Daktil Firmware v2.5 on-ring PDM microphone.

Matches firmware/v2_5_pdm_voice/v2_5_pdm_voice.ino bit-for-bit:
  - Packet format: <HhB (5-byte header: uint16 seq, int16 predictor, uint8 index)
                   + 120 bytes packed 4-bit IMA-ADPCM nibbles (240 mono PCM16 samples)
                   = 125 bytes per BLE notification.
  - Because every packet carries its own (predictor, index), dropped BLE packets
    self-heal immediately on the very next frame with zero cumulative distortion.
"""
from __future__ import annotations

import struct

AUDIO_PKT_HDR_FMT = "<HhB"
AUDIO_PKT_HDR_SIZE = 5
AUDIO_PKT_SIZE = 125

IMA_STEP_TABLE = (
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45,
    50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230,
    253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658, 724, 796, 876, 963,
    1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327,
    3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442,
    11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794,
    32767,
)
IMA_INDEX_TABLE = (-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8)


def _decode_nibble(nibble: int, pred: int, idx: int) -> tuple[int, int]:
    step = IMA_STEP_TABLE[idx]
    vpdiff = step >> 3
    if nibble & 4:
        vpdiff += step
    if nibble & 2:
        vpdiff += step >> 1
    if nibble & 1:
        vpdiff += step >> 2
    if nibble & 8:
        pred -= vpdiff
    else:
        pred += vpdiff
    if pred > 32767:
        pred = 32767
    elif pred < -32768:
        pred = -32768
    idx += IMA_INDEX_TABLE[nibble & 0x0F]
    if idx < 0:
        idx = 0
    elif idx > 88:
        idx = 88
    return pred, idx


def ima_encode_samples(samples: list[int]) -> tuple[bytes, int, int]:
    """Reference IMA-ADPCM encoder (matches firmware v2.5) for unit testing."""
    pred = 0
    idx = 0
    nibbles: list[int] = []
    for s in samples:
        step = IMA_STEP_TABLE[idx]
        diff = int(s) - pred
        nibble = 0
        if diff < 0:
            nibble = 8
            diff = -diff
        vpdiff = step >> 3
        if diff >= step:
            nibble |= 4
            diff -= step
            vpdiff += step
        step >>= 1
        if diff >= step:
            nibble |= 2
            diff -= step
            vpdiff += step
        step >>= 1
        if diff >= step:
            nibble |= 1
            vpdiff += step
        pred = pred - vpdiff if (nibble & 8) else pred + vpdiff
        pred = max(-32768, min(32767, pred))
        idx = max(0, min(88, idx + IMA_INDEX_TABLE[nibble]))
        nibbles.append(nibble & 0x0F)
    out = bytearray()
    for i in range(0, len(nibbles) - 1, 2):
        out.append(nibbles[i] | (nibbles[i + 1] << 4))
    return bytes(out), 0, 0


def decode_audio_packet(pkt: bytes) -> tuple[int, bytes]:
    """Decode one 125-byte v2.5 IMA-ADPCM packet -> (seq, raw s16le mono PCM bytes)."""
    if len(pkt) < AUDIO_PKT_HDR_SIZE + 1:
        return 0, b""
    seq, pred, idx = struct.unpack_from(AUDIO_PKT_HDR_FMT, pkt, 0)
    idx = max(0, min(88, int(idx)))
    pred = int(pred)
    out_samples: list[int] = []
    for b in pkt[AUDIO_PKT_HDR_SIZE:]:
        pred, idx = _decode_nibble(b & 0x0F, pred, idx)
        out_samples.append(pred)
        pred, idx = _decode_nibble((b >> 4) & 0x0F, pred, idx)
        out_samples.append(pred)
    return int(seq), struct.pack(f"<{len(out_samples)}h", *out_samples)
