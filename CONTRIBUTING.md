# Contributing to Null 01

Thanks for helping make **Null 01** better! This is a hardware + Linux desktop project — clear, measured changes beat guesses every time.

## How to Run Locally
```bash
./install.sh
python3 -m unittest discover -s tests -q
```
Build the Debian/Ubuntu package:
```bash
./packaging/build_deb.sh
```
Compile the ring firmware (`Seeeduino:nrf52` core):
```bash
arduino-cli compile --fqbn Seeeduino:nrf52:xiaonRF52840Sense firmware/v2_7_soft_sleep
```

## Guidelines
- **Keep changes focused:** One fix or feature per PR, with unit tests passing (`python3 -m unittest discover -s tests -q`).
- **Back tuning changes with real data:** For motion, tap, scroll, or sleep/wake threshold changes, include measured numbers (before vs. after) — not assumptions.
- **No secrets or personal configs:** Never commit API keys, `~/.config/null01/*`, raw user audio, or local session recordings unless intentionally anonymized.
- **Respect BLE & hardware safety locks:** Do not remove USB-C sleep lockout, boot grace periods, or `3.3 V` GPIO limits.
- **Building a macOS, Windows, or mobile client?** Follow [`docs/BLE_PROTOCOL.md`](docs/BLE_PROTOCOL.md) — feel free to open an issue to link your client!

## Reporting Issues
Please include:
1. OS & desktop session (e.g., Ubuntu 24.04 Wayland)
2. Firmware version (e.g., `v2.8`)
3. Exact steps to reproduce and what happened vs. what you expected
