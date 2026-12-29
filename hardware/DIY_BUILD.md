# Null 01 — DIY Build Guide

You can build **Null 01** with simple hand tools.
You do not need a custom PCB or a 3D printer.

## Parts List

| Part | Specification | Quantity |
|---|---|---|
| Microcontroller | Seeed Studio XIAO nRF52840 Sense (`LSM6DS3TR-C` IMU, `16 kHz` PDM mic, BLE 5.0) | `1` |
| Battery | `3.7 V` LiPo pouch cell (`502030`, `200 mAh` or smaller) | `1` |
| Wire | Thin insulated wire | `1` set |
| Puncture shield | Flat PVC card, `30 × 20 × 0.8 mm` | `1` |
| Spacer | Double-sided foam tape, `21 × 18 × 2.0 mm` | `1` |
| Side wedges | Scrap foam or folded tray strips, `29 × 4.5 mm` | `2` |
| Shell | Rigid matte-black plastic tray (`33.0 × 21.6 mm` top, `11.3 mm` walls) | `1` |
| Band | Ring band (`9.5 mm` wide) | `1` |

## Safety Instructions

- **WARNING:** Do not puncture, fold, crush, or seal the LiPo battery tightly. A damaged LiPo cell can start a fire.
- **CAUTION:** Make sure that the battery polarity is correct before you connect power. Incorrect polarity damages the charge circuit.
- **CAUTION:** Keep all GPIO pins at `3.3 V` logic. Higher voltage damages the microcontroller.
- **CAUTION:** Do not put a needle or pin into the small hole on the PDM microphone. Sharp objects damage the diaphragm.

## Wire the Battery

1. Disconnect the USB-C cable from the board.
2. Connect the black wire (`-`) from the battery to the **`BAT-`** pad on the underside of the board.
3. Connect the red wire (`+`) from the battery to the **`BAT+`** pad on the underside of the board.
4. Make sure that no bare wire touches the metal shield or the battery pouch.
5. Put insulation tape around each bare splice.

## Assemble the Stack

The stack order from your finger upward is:

1. Ring band (`1.0 mm` wall).
2. `502030` LiPo battery (`5.0 mm`), aligned along the finger.
3. Two anti-wobble side wedges under the left and right edges of the battery.
4. PVC card puncture shield (`0.8 mm`) on top of the battery.
5. Foam spacer (`2.0 mm`) with two small cutouts for the underside `BAT+` and `BAT-` solder points.
6. XIAO nRF52840 Sense (`3.5 mm`), with the USB-C port pointed toward your fingertip.
7. Plastic tray shell (`0.7 mm` wall) folded down on four sides.

Total stack height above the skin is approximately `13.0 mm`.

## Cut the Shell Openings

1. Cut a USB-C notch (`9.2 × 4.6 mm`) on the fingertip wall of the shell.
2. Mark the position of the onboard PDM microphone (`MSM261D3526H1CPM`) directly above the chip.
3. Make a `1.5–2.0 mm` opening over the microphone so speech and tap clicks stay clear.
4. Make a `1.2 mm` hole over the onboard Reset button for emergency USB bootloader access.
5. Keep foam and tape away from the microphone opening.

## Flash the Firmware

1. Connect the board to your computer with a USB-C cable.
2. Push the onboard **Reset** button two times fast.
3. Wait until the USB drive `XIAO-SENSE` appears.
4. Copy `null01_v2.8.3.uf2` from the release page to the `XIAO-SENSE` drive.
5. Wait until the drive disconnects and the board restarts.

## Wear the Ring

Put the ring on your index finger between the base knuckle and the middle joint.
Point the USB-C port toward your fingertip so the cable clears your knuckle when you charge the ring.
