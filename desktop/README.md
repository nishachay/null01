# Null 01 Desktop (Rust + Tauri v2)

Cross-platform native companion app scaffold reusing `../app/` (HTML, CSS, Three.js) with **zero `127.0.0.1` HTTP server** — UI and backend talk over Tauri native IPC.

## Status

- **`crates/null01-core/`** (implemented & tested, zero dependencies):
  - `ImuPacket` (`20 B`), `AudioPacket` (`125 B` IMA-ADPCM decoder), `CtrlCmd` (`0x00`–`0x07`), `ClickCooldown` (`220 ms`), BLE UUIDs.
- **`desktop/`** (Tauri v2 scaffold):
  - Native window (`#0b0b0c`, hides on close), IPC command surface, points directly at `../app/`.
  - Next milestones: wire `btleplug` (BLE GATT + bonded HID attach), `enigo` (cross-platform cursor/click/scroll/paste), system tray menu, and Groq Whisper voice upload.

## Build prerequisites (Ubuntu / Debian)

```bash
sudo apt install -y \
  libwebkit2gtk-4.1-dev \
  libgtk-3-dev \
  libayatana-appindicator3-dev \
  libdbus-1-dev \
  libudev-dev \
  librsvg2-dev \
  build-essential
```

## Test core crate (no system GUI headers needed)

```bash
cd crates/null01-core
cargo test
```

## Build desktop shell (low-RAM safe)

```bash
cd desktop
CARGO_BUILD_JOBS=2 cargo build --release
```
