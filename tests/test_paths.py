"""Unit tests for OS-native paths, legacy fallback, and private runtime directory permissions."""
import os
import stat
import tempfile
import unittest
from unittest.mock import patch

from daemon import paths


class TestPaths(unittest.TestCase):
    def test_runtime_dir_is_private_0700(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp}, clear=False):
                rt = paths.runtime_dir()
                self.assertEqual(rt, os.path.join(tmp, "null01"))
                self.assertTrue(os.path.isdir(rt))
                if os.name != "nt":
                    mode = stat.S_IMODE(os.stat(rt).st_mode)
                    self.assertEqual(mode, 0o700)

    def test_resolve_config_prefers_null01_over_legacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            xdg_cfg = os.path.join(tmp, "cfg")
            old_dir = os.path.join(tmp, "daktil")
            new_dir = os.path.join(xdg_cfg, "null01")
            os.makedirs(old_dir)
            os.makedirs(new_dir)
            old_file = os.path.join(old_dir, "settings.json")
            new_file = os.path.join(new_dir, "settings.json")
            with open(old_file, "w", encoding="utf-8") as f:
                f.write("{}")
            with patch.object(paths.sys, "platform", "linux"):
                with patch.dict(os.environ, {"XDG_CONFIG_HOME": xdg_cfg}, clear=False):
                    self.assertEqual(paths.resolve_config_file("settings.json", legacy_dir=old_dir), old_file)
                    with open(new_file, "w", encoding="utf-8") as f:
                        f.write("{}")
                    self.assertEqual(paths.resolve_config_file("settings.json", legacy_dir=old_dir), new_file)

    def test_resolve_data_fallback_when_legacy_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            xdg_data = os.path.join(tmp, "data")
            legacy = os.path.join(tmp, "hand_map.json")
            with open(legacy, "w", encoding="utf-8") as f:
                f.write("{}")
            with patch.object(paths.sys, "platform", "linux"):
                with patch.dict(os.environ, {"XDG_DATA_HOME": xdg_data}, clear=False):
                    self.assertEqual(paths.resolve_data_file("hand_map.json", legacy_fallback=legacy), legacy)
                    self.assertEqual(
                        paths.resolve_data_file("missing.json"),
                        os.path.join(xdg_data, "null01", "missing.json"),
                    )

    def test_os_native_dirs(self):
        with patch.object(paths.sys, "platform", "darwin"):
            self.assertTrue(paths.config_dir().endswith(os.path.join("Library", "Application Support", "Null 01")))
            self.assertTrue(paths.data_dir().endswith(os.path.join("Library", "Application Support", "Null 01")))
        with patch.object(paths.sys, "platform", "win32"):
            with patch.dict(os.environ, {"APPDATA": "/roam", "LOCALAPPDATA": "/local"}, clear=False):
                self.assertEqual(paths.config_dir(), os.path.join("/roam", "Null 01"))
                self.assertEqual(paths.data_dir(), os.path.join("/local", "Null 01"))


if __name__ == "__main__":
    unittest.main()
