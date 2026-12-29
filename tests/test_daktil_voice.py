"""Unit tests for native Daktil Voice dictation engine."""
from __future__ import annotations

import os
import stat
import struct
import tempfile
import time
import unittest
import wave
import io

from daemon.daktil_voice import (
    DaktilVoice,
    VoiceConfigStore,
    pcm_rms_level,
    pcm_to_wav_bytes,
)


class TestDaktilVoice(unittest.TestCase):
    def _make_pcm(self, amp: int, n_samples: int = 800) -> bytes:
        return struct.pack(f"<{n_samples}h", *([amp] * n_samples))

    def test_pcm_rms_level_silence_and_speech(self) -> None:
        self.assertEqual(pcm_rms_level(b""), 0.0)
        self.assertEqual(pcm_rms_level(self._make_pcm(0)), 0.0)
        quiet = pcm_rms_level(self._make_pcm(200))
        loud = pcm_rms_level(self._make_pcm(6000))
        self.assertGreater(loud, quiet)
        self.assertLessEqual(loud, 1.0)
        self.assertGreaterEqual(quiet, 0.0)

    def test_pcm_to_wav_bytes_header_valid(self) -> None:
        pcm = self._make_pcm(1000, 1600)
        wav = pcm_to_wav_bytes(pcm, 16000)
        with wave.open(io.BytesIO(wav), "rb") as wf:
            self.assertEqual(wf.getnchannels(), 1)
            self.assertEqual(wf.getsampwidth(), 2)
            self.assertEqual(wf.getframerate(), 16000)
            self.assertEqual(wf.getnframes(), 1600)

    def test_config_store_permissions_and_key_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_path = os.path.join(td, "voice.json")
            old_env = os.environ.pop("DAKTIL_GROQ_API_KEY", None)
            old_g = os.environ.pop("GROQ_API_KEY", None)
            try:
                store = VoiceConfigStore(cfg_path)
                store.save({"api_key": "test-secret-123", "auto_paste": False, "silence_s": 2.2})
                if os.name != "nt":
                    mode = stat.S_IMODE(os.stat(cfg_path).st_mode)
                    self.assertEqual(mode, 0o600)

                v = DaktilVoice(config_path=cfg_path)
                st = v.status()
                self.assertTrue(st["has_key"])
                self.assertFalse(st["auto_paste"])
                self.assertAlmostEqual(st["silence_s"], 2.2)
                self.assertNotIn("api_key", st)
                self.assertNotIn("test-secret-123", str(st))
            finally:
                if old_env is not None:
                    os.environ["DAKTIL_GROQ_API_KEY"] = old_env
                if old_g is not None:
                    os.environ["GROQ_API_KEY"] = old_g

    def test_voice_capture_transcribe_and_paste_flow(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_path = os.path.join(td, "voice.json")
            raw_path = os.path.join(td, "sample.raw")
            with open(raw_path, "wb") as f:
                # 0.45 s loud speech followed by 0.2 s silence
                f.write(self._make_pcm(6000, 7200))
                f.write(self._make_pcm(0, 3200))

            copied: list[str] = []
            pasted: list[bool] = []
            store = VoiceConfigStore(cfg_path)
            store.save({"api_key": "dummy-key", "auto_paste": True, "silence_s": 1.0})

            v = DaktilVoice(
                config_path=cfg_path,
                transcriber=lambda _wav, _cfg: "hello daktil",
                clipboard_fn=lambda txt: (copied.append(txt) or True),
                paste_fn=lambda: (pasted.append(True) or True),
                recorder_cmd=["cat", raw_path],
            )
            st0 = v.start()
            self.assertIn(st0["state"], ("listening", "transcribing", "pasted"))

            for _ in range(40):
                st = v.status()
                if st["state"] in ("pasted", "copied", "error"):
                    break
                time.sleep(0.05)
            st = v.status()
            self.assertEqual(st["state"], "pasted")
            self.assertEqual(st["last_text"], "hello daktil")
            self.assertEqual(copied, ["hello daktil"])
            self.assertEqual(pasted, [True])
            self.assertEqual(len(st["levels"]), 8)
            v.close()

    def test_missing_api_key_reports_error_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_path = os.path.join(td, "voice.json")
            old_env = os.environ.pop("DAKTIL_GROQ_API_KEY", None)
            old_g = os.environ.pop("GROQ_API_KEY", None)
            try:
                v = DaktilVoice(config_path=cfg_path, recorder_cmd=["cat", "/dev/null"])
                st = v.start()
                self.assertEqual(st["state"], "error")
                self.assertIn("key", st["last_error"].lower())
                v.close()
            finally:
                if old_env is not None:
                    os.environ["DAKTIL_GROQ_API_KEY"] = old_env
                if old_g is not None:
                    os.environ["GROQ_API_KEY"] = old_g

    def test_silence_only_does_not_call_api(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_path = os.path.join(td, "voice.json")
            raw_path = os.path.join(td, "silent.raw")
            with open(raw_path, "wb") as f:
                f.write(self._make_pcm(0, 8000))
            called = []
            VoiceConfigStore(cfg_path).save({"api_key": "dummy-key"})
            v = DaktilVoice(
                config_path=cfg_path,
                transcriber=lambda _w, _c: (called.append(1) or "should not happen"),
                recorder_cmd=["cat", raw_path],
            )
            v.start()
            for _ in range(30):
                if v.status()["state"] == "error":
                    break
                time.sleep(0.05)
            self.assertEqual(called, [])
            self.assertEqual(v.status()["state"], "error")
            self.assertIn("speech", v.status()["last_error"].lower())
            v.close()


if __name__ == "__main__":
    unittest.main()
