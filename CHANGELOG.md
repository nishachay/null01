# Changelog

All notable changes to Null 01 are documented in this file.

Desktop app and firmware are versioned independently:

| Desktop App | Firmware | Notes |
|---|---|---|
| `0.1.0` | `v2.8.3` | Initial open-source release (BLE 5.0 72 Hz IMU, acoustic click, lift-to-speak voice, INT1 deep sleep). |

## [Unreleased]

### Added
- **Firmware `v2.9.2` Dual-Mode BLE HID Mouse + Companion GATT:** Advertises as `Null 01` alongside standard BLE HID Mouse (`0x1812`), Device Info (`0x180A`), and custom Null 01 service (`19b10000-...`). Bonded hosts connect natively with zero app running; sending `CTRL 0x06` (or subscribing to `imuChar`) switches to Companion mode with zero double-cursor. Standalone HID mode triggers left-clicks from silicon tap (`0x0001`) or gyro-gated acoustic PDM (`0x0008`, `gMag < 85 dps`, `500 ms` settle, `260 ms` cooldown).
- Direct BlueZ D-Bus attach in `studio_server.py` so already-connected bonded HID rings attach immediately without scanning or dropping the OS mouse link.
- BT 5.x-aware adaptive reconnect duty cycle, `60 s` disconnected wake window, distinct red single-pulse (searching) vs double-pulse (low battery) LEDs, and solid green standalone HID indicator.
- Cross-platform input adapter (`daemon/input_backend.py`) with Linux `/dev/uinput`, experimental macOS `Quartz` (CoreGraphics), and experimental Windows `SendInput` (`ctypes`) backends plus OS clipboard dispatch (`pbcopy`, `clip`, `wl-copy`, `xclip`).
- OS-native config and data paths in `daemon/paths.py` (Linux XDG, macOS `Application Support`, Windows `%APPDATA%` / `%LOCALAPPDATA%`).
- 3-OS GitHub Actions test matrix (`ubuntu-latest`, `macos-latest`, `windows-latest`).
- Unit tests in `tests/test_input_backend.py`.

### Fixed
- Tray menu `Quit` now reads `Quit (stops ring)` so users know `X` hides to the top bar.
- `Reset settings` preserves `Launch at login` instead of disabling background auto-connect.
- Removed duplicate `self._auto_active_pending = True` overwrite in `studio_server.py` and subscribed to `IMU_UUID` before reading battery level.

## [0.1.0] - 2026-12-29

### Added
- Native Linux GTK 3 + WebKit2 companion app with 3D gesture preview (`Point`, `Tap`, `Roll`, `Lift`).
- Floating click-through Mini HUD (Cairo + GTK 3) that hides when the main window has focus.
- BLE 5.0 engine with `VQF` / `Madgwick` gravity tracking, hover lock, `2x3` linear aim calibration, and 8-tap personal calibration.
- On-demand `16 kHz` PDM voice dictation with hands-free tap-to-cancel and `Esc` cancel.
- Arduino firmware `v2.8.3` for Seeed Studio XIAO nRF52840 Sense with high-drive IMU power and Wake-on-Motion deep sleep.
- Debian/Ubuntu `.deb` packaging with proper `udev` rule (`99-null01-uinput.rules`).
- No-3D-printer DIY build guide (`hardware/DIY_BUILD.md`) and structured `hardware/bom.csv`.
- XDG Base Directory support (`~/.config/null01/`, `~/.local/share/null01/`, `$XDG_RUNTIME_DIR/null01/`) with automatic fallback from legacy `~/.config/daktil/`.

### Security
- Added `Host`, `Origin`, `Sec-Fetch-Site`, and `1 MiB` body-size checks to the localhost HTTP API.
- Removed `sudo chmod 0666 /dev/uinput` from `run.sh` in favor of the scoped `udev` rule.
- Moved lock files and focus IPC flag from `/tmp` to a `0700` per-user runtime directory.
