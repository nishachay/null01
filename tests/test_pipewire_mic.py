"""Unit tests for daemon/pipewire_mic.py (4:1 IMA ADPCM codec round-trip & status)."""
import math
import struct
import unittest

from daemon.pipewire_mic import ImaAdpcmCodec, PipeWireVirtualMic


class TestPipeWireMic(unittest.TestCase):
    def test_adpcm_4to1_roundtrip_sine(self):
        n = 320  # 20 ms @ 16 kHz
        src = [int(12000 * math.sin(2.0 * math.pi * 440.0 * i / 16000.0)) for i in range(n)]
        pcm_in = struct.pack(f"<{n}h", *src)

        enc = ImaAdpcmCodec()
        packed = enc.encode(pcm_in)
        self.assertEqual(len(packed), n // 2)  # exact 4:1 compression (16-bit -> 4-bit)

        dec = ImaAdpcmCodec()
        pcm_out = dec.decode(packed)
        self.assertEqual(len(pcm_out), len(pcm_in))
        out = struct.unpack(f"<{n}h", pcm_out)
        # Check correlation is very high (> 0.98)
        num = sum(a * b for a, b in zip(src, out))
        den = math.sqrt(sum(a * a for a in src) * sum(b * b for b in out))
        self.assertGreater(num / den, 0.98)

    def test_mic_defaults_off(self):
        mic = PipeWireVirtualMic()
        self.assertFalse(mic.active)
        self.assertEqual(mic.push_adpcm(b"\x00\x00"), 0)
        self.assertEqual(mic.status()["sample_rate"], 16000)


if __name__ == "__main__":
    unittest.main()
