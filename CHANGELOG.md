# Changelog

All notable changes to Null 01 are documented in this file.

Desktop app and firmware are versioned independently:

| Desktop App | Firmware | Notes |
|---|---|---|
| `0.2.1` | `v2.9.4` | Removed all legacy `SilentBand` and `Daktil` names from code, filenames, configs, and `.deb` package. |
| `0.2.0` | `v2.9.4` | Dual-mode BLE HID mouse + Companion handoff, `Null 01` BLE name, `120 ms` click-freeze, startup splash/retry, cross-platform input layer, Rust core crate. |
| `0.1.0` | `v2.8.3` | Initial open-source release (BLE 5.0 72 Hz IMU, acoustic click, lift-to-speak voice, INT1 deep sleep). |

## [0.2.1] - 2026-12-30

### Changed
- Renamed all remaining legacy `SilentBand` and `Daktil` strings, identifiers, macros, and files (`daemon/voice.py`, `tests/test_voice.py`, `Null01Voice`, `Null01Hand3D`, `NULL01_GROQ_API_KEY`, `NULL01_TAP_THS`, `NULL01_PDM_GAIN`) to **Null 01**.
- Dropped legacy `~/.config/daktil/` and `daktil.desktop` fallbacks.

## [0.2.0] - 2026-12-30

### Added
- **Firmware `v2.9.4` Dual-Mode BLE HID Mouse + Companion GATT:** Adds `120 ms` click-freeze + `(0, 0)` click-down motion and `5.5 dps` rest deadzone in standalone HID mode so real clicks never turn into micro-drags. Combines atomic `hid_mouse_report_t` clicks, retries button release if BLE TX queue is busy, advertises as `Null 01`, and supports `CTRL 0x06`/`0x07` companion handoff.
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
- Updated `README.md` and `docs/BLE_PROTOCOL.md` for `v0.2.0` / `v2.9.4`.
- **Note:** `macOS` and `Windows` input backends in `daemon/input_backend.py` are experimental and CI/unit-tested; `desktop_app.py` targets Ubuntu/Debian Linux.

## [0.1.0] - 2026-12-29

### Added
- Native Linux GTK 3 + WebKit2 companion app with 3D gesture preview (`Point`, `Tap`, `Roll`, `Lift`).
- Floating click-through Mini HUD (Cairo + GTK 3) that hides when the main window has focus.
- BLE 5.0 engine with `VQF` / `Madgwick` gravity tracking, hover lock, `2x3` linear aim calibration, and 8-tap personal calibration.
- On-demand `16 kHz` PDM voice dictation with hands-free tap-to-cancel and `Esc` cancel.
- Arduino firmware `v2.8.3` for Seeed Studio XIAO nRF52840 Sense with high-drive IMU power and Wake-on-Motion deep sleep.
- Debian/Ubuntu `.deb` packaging with proper `udev` rule (`99-null01-uinput.rules`).
- No-3D-printer DIY build guide (`hardware/DIY_BUILD.md`) and structured `hardware/bom.csv`.
- XDG Base Directory support (`~/.config/null01/`, `~/.local/share/null01/`, `$XDG_RUNTIME_DIR/null01/`).

### Security
- Added `Host`, `Origin`, `Sec-Fetch-Site`, and `1 MiB` body-size checks to the localhost HTTP API.
- Removed `sudo chmod 0666 /dev/uinput` from `run.sh` in favor of the scoped `udev` rule.
- Moved lock files and focus IPC flag from `/tmp` to a `0700` per-user runtime directory.
