<p align="center"><img src="docs/media/banner.png" width="100%" alt="Null 01"></p>

# Null 01

Control your cursor, clicks, scroll, and voice dictation with one finger.

[![Stars](https://img.shields.io/github/stars/nishachay/null01?style=flat&label=stars&labelColor=121214&color=34343a)](https://github.com/nishachay/null01/stargazers) [![MIT](https://img.shields.io/badge/license-MIT-34343a?style=flat&labelColor=121214)](LICENSE) ![v2.9.4](https://img.shields.io/badge/firmware-v2.9.4-34343a?style=flat&labelColor=121214)

[Quick start](#quick-start) · [Flash the ring](#flash-the-ring) · [Build guide](hardware/DIY_BUILD.md) · [BLE protocol](docs/BLE_PROTOCOL.md) · [Design system](docs/DESIGN_SYSTEM.md)

Null 01 is an open-source smart ring for desktop computers.
Point your index finger to move the cursor.
Tap the side of the ring with your thumb to click.
Turn your hand like a handshake to scroll or send a right-click.
Lift your finger toward your face to dictate text into the active app.
Tap once or press <kbd>Esc</kbd> while you speak to cancel dictation.

<p align="center"><img src="docs/media/hero-demo.gif" width="840" alt="Null 01 companion app playing Point, Tap, Roll, and Lift"></p>

## What is Null 01?

The ring uses a Seeed Studio XIAO nRF52840 Sense board and a small LiPo battery.
It sends motion, tap audio, and voice over BLE 5.0 to a local Python daemon.
The daemon converts that data into cursor movement, clicks, scroll events, and dictated text.

All firmware, desktop app code, ML models, BLE docs, and build guides use the MIT license.
The desktop app is tested on Ubuntu and Debian Linux today.
The input layer includes experimental macOS `Quartz` and Windows `SendInput` backends.
You can flash the ring firmware over USB-C from any OS.

<p align="center"><img src="docs/media/ring-hardware.png" width="760" alt="Null 01 smart ring hardware"></p>

## Quick start

### Install on Ubuntu or Debian

Download `null01_0.2.0_amd64.deb` from the release page, then run this command:

```bash
sudo apt install ./null01_0.2.0_amd64.deb
null01
```

Wait until the status dot turns green.
Keep Null 01 open in the top bar for calibrated aim, clicks, scroll, voice dictation, and the Mini HUD.
If you close the app completely, standalone Bluetooth mouse mode provides basic pointer movement and left-click.
When you close the window, Null 01 stays active in the top bar.
The Mini HUD shows live mode and voice status when you work in other apps.
The Mini HUD hides automatically when the Null 01 window has focus.

### Flash the ring

1. Connect the XIAO nRF52840 Sense to your computer with a USB-C cable.
2. Press the onboard **Reset** button two times fast.
3. Wait until the `XIAO-SENSE` USB drive appears.
4. Copy `null01_v2.9.4.uf2` from the release page to `XIAO-SENSE`.
5. Disconnect the USB-C cable. The board restarts automatically.

Read [`hardware/DIY_BUILD.md`](hardware/DIY_BUILD.md) for the shell guide and [`hardware/bom.csv`](hardware/bom.csv) for parts.
Read [`firmware/README.md`](firmware/README.md) for Arduino build flags and [`docs/BLE_PROTOCOL.md`](docs/BLE_PROTOCOL.md) for packet details.

### Calibrate

1. Open Null 01 and press <kbd>K</kbd>.
2. Select **Start** next to **Aim range**.
3. Move your finger right, left, up, and down. Pause briefly after each move.
4. Select **Start** next to **Tap feel**.
5. Tap the side of the ring lightly when the circle turns green (`8` taps).

The app saves calibration on your computer.
To clear settings and calibration, open **Settings** and select **Reset settings**.
That action retains your Groq API key.

## Gestures

| Gesture | Movement | Result |
|---|---|---|
| Point | Move your finger smoothly | Cursor moves with `VQF` gravity tracking and hover lock. |
| Tap | Tap the side of the shell with your thumb | Left-click. Two quick taps send a double-click. |
| Roll | Turn your hand like a handshake | Cursor locks. Tilt to scroll. Tap once to right-click. Tap twice for <kbd>Enter</kbd>. |
| Lift | Raise your finger toward your face | Ring records `16 kHz` speech and pastes text at the cursor. |
| Cancel | Tap once while you speak, or press <kbd>Esc</kbd> | App stops the microphone and discards the audio. |
| Sleep | Put the ring down for `90 s` | Ring enters deep sleep in any position. Desk bumps do not wake it. |
| Wake | Pick up the ring | Ring verifies real rotation and connects again automatically. |

## Interface

<p align="center"><img src="docs/media/app-hero.png" width="840" alt="Null 01 main window"></p>

<p align="center"><img src="docs/media/app-calibrate.png" width="49%" alt="Calibrate modal"> <img src="docs/media/app-settings.png" width="49%" alt="Settings modal"></p>

<p align="center"><img src="docs/media/mini-hud.png" width="840" alt="Mini HUD states"></p>

## Keyboard shortcuts

| Key | Action |
|---|---|
| <kbd>Space</kbd> | Pause or resume cursor control |
| <kbd>C</kbd> | Center the cursor |
| <kbd>V</kbd> | Start or stop voice dictation |
| <kbd>Esc</kbd> | Cancel active voice dictation or close a modal |
| <kbd>1</kbd> – <kbd>4</kbd> | Preview gestures in the 3D view |
| <kbd>D</kbd> | Switch between Demo and Live 3D view |
| <kbd>H</kbd> | Switch between Left and Right hand |
| <kbd>X</kbd> / <kbd>Y</kbd> | Reverse left/right or up/down direction |
| <kbd>R</kbd> | Enable or disable Return to center |
| <kbd>K</kbd> | Open or close Calibrate |
| <kbd>S</kbd> | Open or close Settings |
| <kbd>?</kbd> | Open or close Keyboard shortcuts |

## Privacy

- Motion math, tap detection, and calibration run on your computer.
- The app sends no telemetry or analytics.
- The ring streams microphone audio only during active voice dictation.
- The app saves your Groq API key in `~/.config/null01/voice.json` with `0600` permissions.
- The app also reads `~/.config/daktil/` if that legacy folder exists.
- Audio goes to Groq Whisper only after you add your key and trigger voice dictation.

## Build from source

```bash
./install.sh
python3 -m unittest discover -s tests -q
```

Build a Debian package:

```bash
./packaging/build_deb.sh
```

The script writes the package to `dist/null01_0.2.0_amd64.deb`.

## Repository layout

```text
app/            Companion UI (HTML, CSS, bundled fonts, offline Three.js)
daemon/         BLE engine, VQF filter, input backends, intent and voice modules
desktop_app.py  GTK 3 + WebKit2 desktop window and tray indicator
hud_overlay.py  Floating click-through Mini HUD (Cairo + GTK 3)
firmware/       Arduino sketch for XIAO nRF52840 Sense (v2.9.4)
hardware/       DIY build guide and parts list
models/         ONNX models for tap detection and pointer comparison
ml/             Dataset preparation scripts
packaging/      App icon, udev rule, and .deb build script
docs/           BLE protocol, design system, and UI media
tests/          Unit tests (124 tests)
```

## Known limits

- An IMU ring works best for buttons, scroll, and voice dictation.
- Freehand sketches and small CAD edits need finer precision than an IMU ring gives.
- Battery percentage uses a linear voltage estimate (`±10%`).
- Voice dictation requires a free Groq API key.
- The desktop window uses GTK 3 and WebKit2 on Linux.
- The macOS `Quartz` and Windows `SendInput` input backends are experimental and need a native desktop window.

## License

MIT. Read [`LICENSE`](LICENSE), [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md), [`SECURITY.md`](SECURITY.md), and [`CHANGELOG.md`](CHANGELOG.md).
The pretrained tap backbone builds on [`eth-siplab/microdpad`](https://github.com/eth-siplab/microdpad).
