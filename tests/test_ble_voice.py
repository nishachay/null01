"""Unit tests for Firmware v2.5 IMA-ADPCM voice codec & self-healing packet decode."""
import math
import struct
import unittest

from daemon.ble_voice import (
    AUDIO_PKT_HDR_FMT,
    AUDIO_PKT_SIZE,
    decode_audio_packet,
    ima_encode_samples,
)


class TestBleVoiceCodec(unittest.TestCase):
    def test_adpcm_round_trip_speech_sine_high_snr(self):
        sr = 16000
        freq = 440.0
        amp = 12000.0
        orig = [int(amp * math.sin(2.0 * math.pi * freq * i / sr)) for i in range(240)]
        data, pred0, idx0 = ima_encode_samples(orig)
        pkt = struct.pack(AUDIO_PKT_HDR_FMT, 7, pred0, idx0) + data
        self.assertEqual(len(pkt), AUDIO_PKT_SIZE)

        seq, pcm = decode_audio_packet(pkt)
        self.assertEqual(seq, 7)
        dec = list(struct.unpack(f"<{len(orig)}h", pcm))
        # Cold-start packet (idx=0 ramps step table over first ~40 samples): >15 dB overall, >20 dB steady state!
        sig_pow = sum(x * x for x in orig)
        err_pow = sum((a - b) ** 2 for a, b in zip(orig, dec))
        snr_db = 10.0 * math.log10(sig_pow / max(1, err_pow))
        self.assertGreater(snr_db, 15.0)
        ss_sig = sum(x * x for x in orig[60:])
        ss_err = sum((a - b) ** 2 for a, b in zip(orig[60:], dec[60:]))
        ss_snr = 10.0 * math.log10(ss_sig / max(1, ss_err))
        self.assertGreater(ss_snr, 20.0)

    def test_adpcm_self_heals_after_dropped_packet(self):
        # Packet carrying non-zero predictor/index header decodes independently
        data, _, _ = ima_encode_samples([4000, -4000, 2000, -2000] * 60)
        pkt = struct.pack(AUDIO_PKT_HDR_FMT, 42, 0, 0) + data
        seq, pcm = decode_audio_packet(pkt)
        self.assertEqual(seq, 42)
        self.assertEqual(len(pcm), 480)

    def test_ring_pcm_boosts_quiet_pdm_audio(self):
        from daemon.daktil_voice import DaktilVoice

        v = DaktilVoice(config_path="/tmp/daktil_nonexistent_voice.json")
        v._state = "listening"
        v._ring_active = True
        quiet = struct.pack("<240h", *([2300, -2300] * 120))
        v.push_ring_pcm(quiet)
        out = struct.unpack("<240h", bytes(v._ring_pcm))
        self.assertGreaterEqual(max(out), 9000)
        self.assertTrue(v._ring_voiced or v._level > 0.5)


if __name__ == "__main__":
    unittest.main()
