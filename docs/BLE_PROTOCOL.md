# Null 01 — BLE Protocol Specification (`v2.9.0`)

This document defines the Bluetooth Low Energy (BLE) GATT protocol for the **Null 01** ring firmware (`firmware/null01_ring/null01_ring.ino`) on the **Seeed Studio XIAO nRF52840 Sense**.
Use this specification to build compatible clients for Linux, macOS, Windows, Android, or Web Bluetooth.

## Connection Parameters

- **Advertised device name:** `SilentBand` (kept for backward compatibility with older clients).
- **Standard HID Mouse:** `0x1812` (`BLE_APPEARANCE_HID_MOUSE = 0x03C2`) + Device Information Service (`0x180A`). Bonded hosts (Linux, macOS, Windows, mobile) connect natively with zero companion app running.
- **PHY:** BLE 5.0 2M PHY (`BLE_GAP_PHY_2MBPS`).
- **ATT MTU:** `247` bytes requested.
- **Connection interval:** `10–12` units (`12.5–15 ms`, approximately `67–73 Hz` IMU notification rate).
- **Battery Service:** Standard BLE Battery Service (`0x180F` / Battery Level `0x2A19`). The firmware updates the value every `5 s` (`0–100%`, linear estimate from `3.30–4.18 V`, `±10%` accuracy).

## Custom GATT Service

- **Service UUID:** `19b10000-e8f2-537e-4f6c-d104768a1214`

| Characteristic | UUID | Properties | Size | Direction |
|---|---|---|---|---|
| `imuChar` | `19b10001-e8f2-537e-4f6c-d104768a1214` | Notify | `20` bytes | Ring to Host |
| `audioChar` | `19b10002-e8f2-537e-4f6c-d104768a1214` | Notify | `125` bytes | Ring to Host |
| `ctrlChar` | `19b10003-e8f2-537e-4f6c-d104768a1214` | Write / Write No Resp | `1` byte | Host to Ring |

## 1. IMU Packet (`imuChar`, 20 bytes, little-endian)

Python struct format: `<IhhhhhhHH`

| Offset | Type | Field | Units / Notes |
|---|---|---|---|
| `0` | `uint32` | `ts_ms` | Ring uptime in milliseconds |
| `4` | `int16` | `ax` | Boxcar-averaged accel X (`mg`, `416 Hz` source) |
| `6` | `int16` | `ay` | Boxcar-averaged accel Y (`mg`) |
| `8` | `int16` | `az` | Boxcar-averaged accel Z (`mg`) |
| `10` | `int16` | `gx` | Boxcar-averaged gyro X (`0.1 dps`, divide by `10.0`) |
| `12` | `int16` | `gy` | Boxcar-averaged gyro Y (`0.1 dps`) |
| `14` | `int16` | `gz` | Boxcar-averaged gyro Z (`0.1 dps`) |
| `16` | `uint16` | `a2_raw` | Peak `416 Hz` accel jerk in the window (`mg`) |
| `18` | `uint16` | `flags` | Bitmask of events (cleared on each packet) |

### `flags` Bitmask

| Mask | Meaning |
|---|---|
| `0x0001` | Tap event present |
| `0x0002` | Double-tap flag (if enabled) |
| `0x0004` | Hardware tap event flag (`0x0005` = single tap) |
| `0x0008` | On-ring acoustic click (`PDM` HF peak `>= 170` and crest `>= 7.2`) |

While voice audio streams, IMU notifications decrease from approximately `72 Hz` to approximately `10 Hz` to protect audio bandwidth.

## 2. Audio Packet (`audioChar`, 125 bytes, little-endian)

On-demand **`16 kHz`, 4-bit IMA-ADPCM** mono audio (`64 kbps`, `8 KB/s`).
The stream starts after the host writes `0x02` to `ctrlChar`.
The stream stops after the host writes `0x00`, or automatically after `35 s`.

Python struct format: `<HhB120s`

| Offset | Type | Field | Notes |
|---|---|---|---|
| `0` | `uint16` | `seq` | Incrementing packet sequence number |
| `2` | `int16` | `predictor` | IMA-ADPCM predictor state before byte `0` |
| `4` | `uint8` | `index` | IMA-ADPCM step-table index (`0–88`) before byte `0` |
| `5` | `uint8[120]` | `data` | `240` 4-bit ADPCM samples (`15 ms` of audio). Low nibble is even sample. High nibble is odd sample. |

## 3. Control Commands (`ctrlChar`, 1-byte write)

| Byte | Command | Effect |
|---|---|---|
| `0x00` | Voice Stop | Stops audio stream and restores approximately `72 Hz` IMU and acoustic click |
| `0x02` | Voice Start | Starts `16 kHz` audio stream and sets the LED to magenta |
| `0x03` | Scroll LED On | Sets the ring LED to amber |
| `0x04` | Scroll LED Off | Sets the ring LED to cyan |
| `0x05` | Sleep Now | Enters `SYSTEMOFF` deep sleep (ignored on USB-C or during voice) |
| `0x06` | Claim Companion | Stops standalone HID mouse reports so the companion app owns cursor, clicks, scroll, and voice |
| `0x07` | Release Companion | Returns control to standalone BLE HID mouse mode |

## 4. Deep Sleep and Smart Wake (`v2.9.0`)

- **IMU power rail:** The firmware drives `P1.08` with `NRF_GPIO_PIN_H0H1` high-drive output (`enableImuPowerH0H1()`) so the `LSM6DS3TR-C` rail stays stable after wake.
- **Sleep condition:** The firmware tracks net gyro rotation in `500 ms` windows.
- If rotation stays below `20°` for `90 s` while connected (`60 s` disconnected), the ring starts sleep mode.
- **LED codes:** Single red pulse (`1 s`) = searching. Red double-pulse (`1.6 s`) = low battery (`<15%`). Solid green = standalone HID mouse connected. Cyan/Amber/Magenta = companion mode (aim/scroll/voice).
- Before `SYSTEMOFF`, the ring blinks blue three times, sends QSPI flash Deep Power-Down (`0xB9`), and arms `INT1` Wake-on-Motion (`LIR=0`).
- Desk taps, keyboard use, and small bumps cause `1°` or less of rotation and do not reset the sleep timer.
- The ring does not sleep while USB-C power is connected or while the voice stream is active.
- **Smart Wake:** After wake from `SYSTEMOFF`, the LED and BLE radio stay off while the gyro integrates rotation for up to `600 ms`.
- If rotation stays below `15°`, the ring returns to `SYSTEMOFF` silently.
- If rotation reaches `15°` or more, the ring starts BLE immediately.
