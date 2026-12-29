"""OS-native config, data, and runtime directory helpers for Null 01.

- Linux:   XDG Base Directories (~/.config/null01, ~/.local/share/null01, $XDG_RUNTIME_DIR/null01)
- macOS:   ~/Library/Application Support/Null 01
- Windows: %APPDATA%\\Null 01 and %LOCALAPPDATA%\\Null 01

Reads legacy ~/.config/daktil and ~/.local/share/daktil files automatically on Linux.
"""
from __future__ import annotations

import os
import sys
import tempfile

APP_DIR_NAME = "null01"
LEGACY_DIR_NAME = "daktil"


def config_dir() -> str:
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Application Support", "Null 01")
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
        return os.path.join(base, "Null 01")
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, APP_DIR_NAME)


def data_dir() -> str:
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Application Support", "Null 01")
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "Null 01")
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, APP_DIR_NAME)


def runtime_dir() -> str:
    """Return a private 0700 directory for single-instance locks and IPC flags."""
    xdg_rt = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_rt and os.path.isdir(xdg_rt):
        path = os.path.join(xdg_rt, APP_DIR_NAME)
    else:
        user_tag = str(os.getuid()) if hasattr(os, "getuid") else (os.environ.get("USERNAME") or "user")
        path = os.path.join(tempfile.gettempdir(), f"{APP_DIR_NAME}-{user_tag}")
    os.makedirs(path, mode=0o700, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass
    return path


def resolve_config_file(filename: str, legacy_dir: str | None = None) -> str:
    """Prefer OS config path; fall back to reading legacy ~/.config/daktil/<filename>."""
    new_path = os.path.join(config_dir(), filename)
    if os.path.exists(new_path):
        return new_path
    old_base = legacy_dir or os.path.join(os.path.expanduser("~"), ".config", LEGACY_DIR_NAME)
    old_path = os.path.join(old_base, filename)
    if os.path.exists(old_path):
        return old_path
    return new_path


def resolve_data_file(filename: str, legacy_fallback: str | None = None) -> str:
    """Prefer OS data path; fall back to reading an existing legacy file."""
    new_path = os.path.join(data_dir(), filename)
    if os.path.exists(new_path):
        return new_path
    if legacy_fallback and os.path.exists(legacy_fallback):
        return legacy_fallback
    old_path = os.path.join(os.path.expanduser("~"), ".local", "share", LEGACY_DIR_NAME, filename)
    if os.path.exists(old_path):
        return old_path
    return new_path
