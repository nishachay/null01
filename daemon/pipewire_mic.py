"""
Milestone 5: On-demand 16 kHz PDM Mic (4:1 IMA ADPCM) -> PipeWire `SilentBand Mic` -> Notype.

Design rules:
  - Mic stays OFF by default (zero battery waste, zero room-noise streaming).
  - Wakes ONLY on Voice Mode (0x02) when triggered by `notype_voice` gesture.
  - Decodes 4-bit IMA ADPCM packets cleanly to 16 kHz 16-bit mono PCM (s16le).
  - Streams to a named FIFO or PipeWire/PulseAudio virtual source if available;
    degrades cleanly to a no-op / WAV buffer on headless test runs.
"""
from __future__ import annotations

import os
import shutil
import struct
import subprocess
from typing import Optional

# Standard IMA ADPCM tables
_INDEX_TABLE = (
    -1, -1, -1, -1, 2, 4, 6, 8,
    -1, -1, -1, -1, 2, 4, 6, 8,
)
_STEP_TABLE = (
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17,
    19, 21, 23, 25, 28, 31, 34, 37, 41, 45,
    50, 55, 60, 66, 73, 80, 88, 97, 107, 118,
    130, 143, 157, 173, 190, 209, 230, 253, 279, 307,
    337, 371, 408, 449, 494, 544, 598, 658, 724, 796,
    876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066,
    2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358,
    5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899,
    15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
)


class ImaAdpcmCodec:
    """Streaming 4:1 IMA ADPCM encoder/decoder for 16 kHz mono int16 PCM."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.pred = 0
        self.index = 0

    def _decode_nibble(self, nib: int) -> int:
        step = _STEP_TABLE[self.index]
        diff = step >> 3
        if nib & 1:
            diff += step >> 2
        if nib & 2:
            diff += step >> 1
        if nib & 4:
            diff += step
        if nib & 8:
            self.pred -= diff
        else:
            self.pred += diff
        self.pred = max(-32768, min(32767, self.pred))
        self.index = max(0, min(88, self.index + _INDEX_TABLE[nib & 0x0F]))
        return self.pred

    def decode(self, data: bytes) -> bytes:
        """Decode packed 4-bit ADPCM bytes (low nibble first) -> s16le PCM bytes."""
        out: list[int] = []
        for b in data:
            out.append(self._decode_nibble(b & 0x0F))
            out.append(self._decode_nibble((b >> 4) & 0x0F))
        return struct.pack(f"<{len(out)}h", *out) if out else b""

    def _encode_sample(self, sample: int) -> int:
        step = _STEP_TABLE[self.index]
        diff = int(sample) - self.pred
        nib = 0
        if diff < 0:
            nib = 8
            diff = -diff
        mask = 4
        temp_step = step
        for _ in range(3):
            if diff >= temp_step:
                nib |= mask
                diff -= temp_step
            temp_step >>= 1
            mask >>= 1
        self._decode_nibble(nib)
        return nib & 0x0F

    def encode(self, pcm_s16le: bytes) -> bytes:
        """Encode s16le PCM bytes (even sample count) -> 4:1 packed ADPCM bytes."""
        n_samp = len(pcm_s16le) // 2
        samples = struct.unpack(f"<{n_samp}h", pcm_s16le[: n_samp * 2])
        out = bytearray()
        for i in range(0, len(samples) - 1, 2):
            lo = self._encode_sample(samples[i])
            hi = self._encode_sample(samples[i + 1])
            out.append(lo | (hi << 4))
        return bytes(out)


class PipeWireVirtualMic:
    """
    Manages an on-demand PipeWire `SilentBand Mic` virtual source fed from BLE 0x02 audio.
    Mic defaults to OFF; call start() when Voice Mode triggers and stop() when done.
    """

    def __init__(
        self,
        source_name: str = "silentband_mic",
        description: str = "SilentBand Mic",
        fifo_path: str = "/tmp/silentband_mic.pcm",
        sample_rate: int = 16000,
    ):
        self.source_name = source_name
        self.description = description
        self.fifo_path = fifo_path
        self.sample_rate = int(sample_rate)
        self.codec = ImaAdpcmCodec()
        self.active = False
        self._module_id: Optional[str] = None
        self._fifo_fd: Optional[int] = None
        self.bytes_written = 0

    def is_supported(self) -> bool:
        return shutil.which("pactl") is not None or shutil.which("pw-cli") is not None

    def start(self) -> dict:
        if self.active:
            return {"ok": True, "active": True, "fifo": self.fifo_path}
        self.codec.reset()
        self.bytes_written = 0
        if not os.path.exists(self.fifo_path):
            os.mkfifo(self.fifo_path, 0o600)
        if shutil.which("pactl"):
            try:
                res = subprocess.run(
                    [
                        "pactl", "load-module", "module-pipe-source",
                        f"source_name={self.source_name}",
                        f"file={self.fifo_path}",
                        "format=s16le",
                        f"rate={self.sample_rate}",
                        "channels=1",
                        f"source_properties=device.description={self.description}",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if res.returncode == 0:
                    self._module_id = res.stdout.strip()
            except Exception:
                self._module_id = None
        self.active = True
        return {
            "ok": True,
            "active": True,
            "fifo": self.fifo_path,
            "module_id": self._module_id,
        }

    def push_adpcm(self, adpcm_bytes: bytes) -> int:
        if not self.active or not adpcm_bytes:
            return 0
        pcm = self.codec.decode(adpcm_bytes)
        if self._fifo_fd is None and os.path.exists(self.fifo_path):
            try:
                self._fifo_fd = os.open(self.fifo_path, os.O_WRONLY | os.O_NONBLOCK)
            except OSError:
                self._fifo_fd = None
        if self._fifo_fd is not None:
            try:
                self.bytes_written += os.write(self._fifo_fd, pcm)
            except OSError:
                pass
        return len(pcm)

    def stop(self) -> dict:
        self.active = False
        if self._fifo_fd is not None:
            try:
                os.close(self._fifo_fd)
            except OSError:
                pass
            self._fifo_fd = None
        if self._module_id and shutil.which("pactl"):
            try:
                subprocess.run(["pactl", "unload-module", self._module_id], capture_output=True, timeout=5)
            except Exception:
                pass
            self._module_id = None
        return {"ok": True, "active": False, "bytes_written": self.bytes_written}

    def status(self) -> dict:
        return {
            "active": self.active,
            "source_name": self.source_name,
            "sample_rate": self.sample_rate,
            "supported": self.is_supported(),
            "bytes_written": self.bytes_written,
        }
