<p align="center"><img src="docs/media/banner.png" width="100%" alt="Null 01"></p>

# A mouse and mic on one finger.

[![Stars](https://img.shields.io/github/stars/nishachay/null01?style=flat&label=stars&labelColor=121214&color=34343a)](https://github.com/nishachay/null01/stargazers) [![MIT](https://img.shields.io/badge/license-MIT-34343a?style=flat&labelColor=121214)](LICENSE) ![v2.8.3](https://img.shields.io/badge/firmware-v2.8.3-34343a?style=flat&labelColor=121214) ![Ubuntu / Debian](https://img.shields.io/badge/Linux-Ubuntu%20%2F%20Debian-2c7a45?style=flat&labelColor=121214) ![macOS planned](https://img.shields.io/badge/macOS-planned-26262b?style=flat&labelColor=121214) ![Windows planned](https://img.shields.io/badge/Windows-planned-26262b?style=flat&labelColor=121214)

[Quick Start](#quick-start) · [Flash the ring](#flash-the-ring) · [Build Guide](hardware/DIY_BUILD.md) · [BLE Protocol](docs/BLE_PROTOCOL.md) · [Design System](docs/DESIGN_SYSTEM.md)

Null 01 is an open-source button-free smart ring for Linux desktops. Point your index finger to move the cursor, tap the side of the ring with your thumb to click, roll your hand to scroll or right-click, and lift your finger toward your face to dictate text into the active app. Tap once or press <kbd>Esc</kbd> while speaking to cancel.

<p align="center"><img src="docs/media/hero-demo.gif" width="840" alt="Null 01 companion app playing Point, Tap, Roll, and Lift"></p>

## What is Null 01?

The ring runs on a **Seeed Studio XIAO nRF52840 Sense** and a small LiPo battery. It streams motion, tap audio, and voice over BLE 5.0 to a local Python daemon, which translates those signals into cursor movement, clicks, scrolling, and dictation.

All firmware, desktop app code, ML models, BLE docs, and build instructions live in this repo under the MIT license.

## Platform Support

| Platform | Status | Notes |
|---|---|---|
| **Linux (Ubuntu / Debian)** | Supported | Uses `/dev/uinput`, BlueZ, GTK 3, and WebKit2. |
| **macOS** | Planned | Needs a CoreGraphics input backend and native window wrapper. |
| **Windows** | Planned | Needs a `SendInput` backend and native window wrapper. |
| **Ring firmware** | Any OS | Flashes over USB-C by copying one `.uf2` file to `XIAO-SENSE`. |

## Quick Start

### Install on Ubuntu or Debian

Download `null01_0.1.0_amd64.deb` from the release page, then install it:

```bash
sudo apt install ./null01_0.1.0_amd64.deb
null01
```

Wait until the status dot turns green. Closing the window leaves Null 01 running in your top bar. While you work in other apps, the floating Mini HUD shows live mode and voice status, and hides automatically when the Null 01 window has focus.

### Flash the ring

1. Connect the XIAO nRF52840 Sense over USB-C.
2. Double-press the onboard **Reset** button.
3. Wait for the `XIAO-SENSE` USB drive to mount.
4. Copy `null01_v2.8.3.uf2` from the release page onto `XIAO-SENSE`.
5. Unplug the cable. The board reboots on its own.

See [`hardware/DIY_BUILD.md`](hardware/DIY_BUILD.md) for parts ([`bom.csv`](hardware/bom.csv)) and the no-3D-printer shell guide, [`firmware/README.md`](firmware/README.md) for pinned Arduino build flags, and [`docs/BLE_PROTOCOL.md`](docs/BLE_PROTOCOL.md) for packet details.

### Calibrate

1. Open **Null 01** and press <kbd>K</kbd>.
2. Click **Start** next to **Aim range**.
3. Sweep right, left, up, and down, pausing briefly after each move.
4. Click **Start** next to **Tap feel**.
5. Tap the side of the ring lightly whenever the circle turns green (`8` taps).

Calibration is saved locally. Opening **Settings** and clicking **Reset settings** clears all preferences and calibration data while keeping your Groq API key.

## Gestures

| Gesture | Movement | Result |
|---|---|---|
| **Point** | Move your finger smoothly | Cursor follows your finger with `VQF` gravity tracking and hover lock. |
| **Tap** | Tap the side of the shell with your thumb | Left click. Double-tap for double-click. |
| **Roll** | Turn your hand like a handshake | Locks the cursor. Tilt to scroll, tap once to right-click, or tap twice for <kbd>Enter</kbd>. |
| **Lift** | Raise your finger toward your face | Records `16 kHz` speech and pastes text at the cursor. |
| **Cancel** | Tap once while speaking, or press <kbd>Esc</kbd> | Stops recording and discards the audio. |
| **Sleep** | Leave the ring down for `90 s` | Enters deep sleep in any orientation. Desk bumps do not wake it. |
| **Wake** | Pick up the ring | Checks for real rotation and reconnects automatically. |

## Interface

<p align="center"><img src="docs/media/app-hero.png" width="840" alt="Null 01 main window"></p>

<p align="center"><img src="docs/media/app-calibrate.png" width="49%" alt="Calibrate modal"> <img src="docs/media/app-settings.png" width="49%" alt="Settings modal"></p>

<p align="center"><img src="docs/media/mini-hud.png" width="840" alt="Mini HUD states"></p>

## Keyboard Shortcuts

| Key | Action |
|---|---|
| <kbd>Space</kbd> | Pause or resume cursor control |
| <kbd>C</kbd> | Center the cursor |
| <kbd>V</kbd> | Start or stop voice dictation |
| <kbd>Esc</kbd> | Cancel active voice dictation or close a modal |
| <kbd>1</kbd> – <kbd>4</kbd> | Preview gestures in the 3D view |
| <kbd>D</kbd> | Toggle Demo and Live 3D view |
| <kbd>H</kbd> | Toggle Left and Right hand |
| <kbd>X</kbd> / <kbd>Y</kbd> | Flip left/right or up/down direction |
| <kbd>R</kbd> | Toggle Return to center |
| <kbd>K</kbd> | Open or close Calibrate |
| <kbd>S</kbd> | Open or close Settings |
| <kbd>?</kbd> | Open or close Keyboard shortcuts |

## Privacy

- Motion processing, tap detection, and calibration run locally on your machine.
- The app sends no telemetry or analytics.
- Microphone audio streams only during active voice dictation.
- Your Groq API key is stored in `~/.config/null01/voice.json` with `0600` permissions (readable only by your user; legacy `~/.config/daktil/` is still read automatically if present).
- Audio is sent to Groq Whisper only when you add a key and trigger dictation.

## Build from Source

```bash
./install.sh
python3 -m unittest discover -s tests -q
```

To build a Debian package:

```bash
./packaging/build_deb.sh
```

The output package is written to `dist/null01_0.1.0_amd64.deb`.

## Repository Layout

```text
app/            Companion UI (HTML, CSS, bundled fonts, offline Three.js)
daemon/         BLE engine, VQF filter, 2x3 decoder, intent and voice modules
desktop_app.py  GTK 3 + WebKit2 desktop window and tray indicator
hud_overlay.py  Floating click-through Mini HUD (Cairo + GTK 3)
firmware/       Arduino sketch for XIAO nRF52840 Sense (v2.8.3)
hardware/       No-3D-printer build guide and parts list
models/         ONNX models for tap detection and pointer comparison
ml/             Dataset preparation scripts
packaging/      App icon and .deb build script
docs/           BLE protocol, design system, and UI media
tests/          Unit tests (114 tests)
```

## Known Limits

- An IMU ring works well for clicking buttons, scrolling, and dictation. It lacks the precision needed for freehand drawing or fine CAD work.
- Battery percentage is a linear voltage estimate (`±10%`).
- Voice dictation requires a free Groq API key.
- The desktop app currently targets Ubuntu and Debian Linux (`/dev/uinput`).

## License

MIT. See [`LICENSE`](LICENSE), [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md), [`SECURITY.md`](SECURITY.md), and [`CHANGELOG.md`](CHANGELOG.md). Pretrained tap backbone inspired by [`eth-siplab/microdpad`](https://github.com/eth-siplab/microdpad).
