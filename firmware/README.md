# Null 01 Firmware (`v2.8.3`)

Arduino sketch for the **Seeed Studio XIAO nRF52840 Sense** (`LSM6DS3TR-C` IMU, onboard PDM microphone, BLE 5.0).

## Tested Toolchain

- `arduino-cli`
- Core: `Seeeduino:nrf52` **`1.1.13`** (`Seeed nRF52 Boards`)
- Library: `Seeed Arduino LSM6DS3` **`2.0.8`**
- FQBN: `Seeeduino:nrf52:xiaonRF52840Sense`

## Build & Flash

```bash
arduino-cli core update-index
arduino-cli core install Seeeduino:nrf52@1.1.13
arduino-cli lib install "Seeed Arduino LSM6DS3@2.0.8"

arduino-cli compile \
  --fqbn Seeeduino:nrf52:xiaonRF52840Sense \
  --output-dir build \
  firmware/null01_ring
```

To flash the `.uf2` manually:
1. Connect the XIAO nRF52840 Sense over USB-C.
2. Double-press the onboard **Reset** button.
3. Copy `null01_v2.8.3.uf2` onto the `XIAO-SENSE` USB drive.

## Notes

- Firmware currently advertises `SilentBand` over BLE for backward compatibility; the desktop daemon accepts both `Null 01` and `SilentBand`.
- See [`docs/BLE_PROTOCOL.md`](../docs/BLE_PROTOCOL.md) for GATT UUIDs and packet formats.
