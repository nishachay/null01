// Null 01 Firmware v2.9.4 — Dual-Mode BLE HID Mouse (Click-Freeze + Atomic Reports) + INT1 Sleep.
// Fixed in v2.9.4:
//   - Freezes cursor motion while BTN_LEFT is held and for 120 ms after click (prevents tap-shockwave
//     micro-drags that caused browsers/desktops to treat real clicks as drags!).
//   - Tightens rest deadzone (3.5 -> 5.5 dps) so cursor sits rock-steady on small buttons.
//   - Sends zero movement (0, 0) on the click-down report itself.
// Fixed in v2.9.3:
//   - Combines mouse move + left-click into ONE atomic hid_mouse_report_t via mouseReport()
//     instead of firing back-to-back notifications on the same 14 ms tick (fixes dropped clicks!).
//   - Checks notify return value before flashing blue / setting hidBtnDown, and retries
//     mouseButtonRelease() cleanly if the BLE TX buffer is busy.
// New in v2.9.2:
//   - Advertises as "Null 01" over BLE (3 bytes shorter; companion accepts "Null 01" and "SilentBand").
//   - Standalone acoustic click (0x0008) now requires steady hand (gMag < 85 dps) and ignores
//     the first 500 ms after entering standalone mode to cut false clicks from swings/PDM transients.
//   - 260 ms standalone click cooldown; silicon tap (0x0001) bypasses gyro gate immediately.
// Fixed in v2.9.1:
//   - Standalone BLE HID mode now uses BOTH on-ring acoustic PDM click (0x0008) AND silicon tap
//     (0x0001) with a 220 ms debounce cooldown (v2.9.0 missed 0x0008 in standalone mode!).
// New in v2.9.0:
//   - Standard BLE HID Mouse (BLEHidAdafruit + BLEDis) works on Linux, macOS, Windows, and mobile
//     with ZERO companion app running! Auto-yields immediately when the Null 01 app connects
//     (CTRL 0x06 or imuChar notify enabled) so the cursor never moves twice.
//   - 60 s wake window (SLEEP_DISC_MS) + distinct red single-pulse (searching) vs double-pulse (low battery).
//   - Soft-green LED indicates standalone OS mouse mode; Cyan/Amber/Magenta = Companion Studio mode.
// Root-cause fix preserved from v2.8.3:
//   - P1.08 (6D_PWR / IMU power) MUST use NRF_GPIO_PIN_H0H1 high-drive output (matching Seeed LSM6DS3.cpp!).
//     Standard nrf_gpio_cfg_output() (S0S1) browned out the IMU rail (SDA=0, SCL=0 -> hung Wire1!).
//   - TAP_CFG = 0x90 (LIR=0 non-latched INT1 pulse so INT1 can never stay stuck HIGH).
//   - Re-checks USBREGSTATUS right before sleep; falls back to NVIC_SystemReset() instead of while(1) __WFE().
//   - Safe 9-clock Wire1 recovery + clean non-blocking Serial boot/heartbeat diagnostics.
//
// Soft-OFF Deep Sleep (TEST BEFORE removing physical slide switch!):
//   - SoftDevice-safe: uses sd_power_system_off() & sd_power_usbregstatus_get() (NOT raw registers!)
//   - Puts onboard QSPI flash (P25Q16H) in Deep Power-Down (0xB9) before sleep (~1.5 mA -> ~1-5 uA!)
//     and releases (0xAB) at boot.
//   - Keeps P1.08 (6D_PWR / D15) HIGH and arms LSM6DS3TR-C INT1 (P0.11 / D18) Wake-on-Motion
//     at 12.5 Hz accel-only (~125 mg threshold) -> picks up & reconnects in < 1 s!
//   - Mandatory Safety Locks:
//       1. NEVER sleeps while USB-C VBUS is detected.
//       2. NEVER sleeps during first 60 s after boot/wake.
//       3. NEVER sleeps while Voice is streaming.
//       4. Inactivity: 90 s calm (connected) OR 30 s disconnected + calm.
//       5. 3 quick dim blue blinks right before entering sleep so you can see it happen!

#include <Adafruit_TinyUSB.h>
#include <bluefruit.h>
#include <LSM6DS3.h>
#include <PDM.h>
#include <Wire.h>
#include <math.h>
#include "nrf_gpio.h"
#include "nrf_soc.h"

#ifndef BLE_100HZ_MODE
#define BLE_100HZ_MODE 0
#endif

#ifndef RING_AUDIO_8KHZ
#define RING_AUDIO_8KHZ 0
#endif

#ifndef DAKTIL_TAP_THS
#define DAKTIL_TAP_THS 0x05
#endif

#ifndef DAKTIL_PDM_GAIN
#define DAKTIL_PDM_GAIN 48
#endif

#ifndef ACOUSTIC_HF_PEAK_MIN
#define ACOUSTIC_HF_PEAK_MIN 170
#endif

#ifndef ACOUSTIC_HF_CREST_MIN
#define ACOUSTIC_HF_CREST_MIN 7.2f
#endif

// CRITICAL XIAO nRF52840 Sense hardware fact: onboard LSM6DS3TR-C is on Wire1 (pins 16/17), NOT Wire (4/5)!
#define IMU_WIRE Wire1

// Sleep tuning (v2.8.1 Smart Wake: Wire1 fix + bias-gated path angle, NEVER cancels on shakes!)
static constexpr unsigned long BOOT_GRACE_COLD_MS = 60000UL;   // 60 s safety lock after cold/USB boot
static constexpr unsigned long BOOT_GRACE_WAKE_MS = 20000UL;   // 20 s after real sleep wake (30 s disc sleep works fast!)
static constexpr unsigned long SLEEP_CONN_MS      = 90000UL;   // 90 s still on desk (above 57.0 s max real-use gap across 24 sessions)
static constexpr unsigned long SLEEP_DISC_MS      = 60000UL;   // 60 s disconnected + still (enough time to open app)
static constexpr uint8_t       WAKE_THS_REG       = 0x16;      // ~688 mg @ +-2g FS (effortless pickup; desk/leg bumps killed silently by gyro verify!)
static constexpr uint8_t       WAKE_DUR_REG       = 0x20;      // 2 consecutive samples (~160 ms @ 12.5 Hz)
static constexpr unsigned long SMART_WAKE_SETTLE_MS = 100UL;   // LSM6DS3TR-C gyro turn-on (~70-80 ms)
static constexpr unsigned long SMART_WAKE_CHECK_MS  = 600UL;   // integrate up to 600 ms (exits instantly at >= 15 deg!)
static constexpr float         GYRO_GATE_DPS        = 10.0f;   // ignores bias/desk tremor (desk bumps -> 0.0 deg!)
static constexpr float         SMART_WAKE_DEG       = 15.0f;   // path angle (desk taps <= 0.4 deg; shakes/pickups 40-164 deg!)
// Going-to-sleep filter (measured across ALL 24 sessions, >65 min):
//   bias-gated path angle (gMag >= 10 dps): desk taps max = 0.4 deg, bumps/rest = 0.0 deg, shakes = 164.4 deg!
//   real aiming/wearing worst idle gap = 57.0 s (0 false sleeps @ 20 deg / 0.5 s, 50x desk margin!)
static constexpr unsigned long ACTIVE_WIN_MS      = 500UL;
static constexpr float         ACTIVE_PATH_DEG    = 20.0f;     // 50x margin over hardest desk tap!
static unsigned long bootGraceMs = BOOT_GRACE_COLD_MS;

LSM6DS3 myIMU(I2C_MODE, 0x6A);

BLEDis bledis;
BLEBas blebas;
BLEHidAdafruit blehid;
BLEService sbService("19b10000-e8f2-537e-4f6c-d104768a1214");
BLECharacteristic imuChar("19b10001-e8f2-537e-4f6c-d104768a1214");
BLECharacteristic audioChar("19b10002-e8f2-537e-4f6c-d104768a1214");
BLECharacteristic ctrlChar("19b10003-e8f2-537e-4f6c-d104768a1214");

struct __attribute__((packed)) ImuPacket {
  uint32_t ts_ms;
  int16_t ax, ay, az;
  int16_t gx, gy, gz;
  uint16_t a2_raw;
  uint16_t flags;
};
static_assert(sizeof(ImuPacket) == 20, "ImuPacket must remain exactly 20 bytes");

static constexpr uint16_t AUDIO_SAMPLES_PER_PKT = 240;
static constexpr uint16_t AUDIO_DATA_BYTES = AUDIO_SAMPLES_PER_PKT / 2;
struct __attribute__((packed)) AudioPacket {
  uint16_t seq;
  int16_t  predictor;
  uint8_t  index;
  uint8_t  data[AUDIO_DATA_BYTES];
};
static_assert(sizeof(AudioPacket) == 125, "AudioPacket must remain exactly 125 bytes");

static constexpr unsigned long SAMPLE_PERIOD_US = 2404UL;
#if BLE_100HZ_MODE
static constexpr unsigned long SEND_PERIOD_MS   = 9UL;
#else
static constexpr unsigned long SEND_PERIOD_MS   = 14UL;
#endif
static constexpr unsigned long VOICE_IMU_PERIOD_MS = 95UL;
static constexpr unsigned long VOICE_MAX_MS = 35000UL;

static const int16_t IMA_STEP_TABLE[89] = {
  7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45,
  50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230,
  253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658, 724, 796, 876, 963,
  1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327,
  3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442,
  11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794,
  32767
};
static const int8_t IMA_INDEX_TABLE[16] = {
  -1, -1, -1, -1, 2, 4, 6, 8,
  -1, -1, -1, -1, 2, 4, 6, 8
};

static constexpr uint16_t PCM_RING_SIZE = 2048;
static constexpr uint16_t PCM_RING_MASK = PCM_RING_SIZE - 1;
static int16_t pcmRing[PCM_RING_SIZE];
static volatile uint16_t pcmHead = 0;
static volatile uint16_t pcmTail = 0;
static int16_t pdmTmp[512];

static volatile bool pdmRunning = false;
static volatile bool voiceStreaming = false;
static volatile bool voiceWantOn = false;
static volatile bool voiceWantOff = false;
static volatile bool pdmWantStart = false;
static volatile bool pdmWantStop = false;
static volatile bool scrollLedOn = false;
static volatile bool sleepNowReq = false;
static volatile bool companionMode = false;
static unsigned long connStartedMs = 0;
static constexpr unsigned long COMPANION_GRACE_MS = 2000UL;
static float hidBiasX = 0.0f, hidBiasY = 0.0f, hidBiasZ = 0.0f;
static float hidAccumX = 0.0f, hidAccumY = 0.0f;
static bool hidBtnDown = false;
static unsigned long hidBtnReleaseMs = 0;
static unsigned long hidLastClickMs = 0;
static unsigned long hidFreezeUntil = 0;
static unsigned long voiceStartedMs = 0;
static bool decimateToggle = false;

static volatile int32_t winHfPeak = 0;
static volatile uint64_t winHfSqSum = 0;
static volatile uint32_t winHfCount = 0;
static int16_t prevPdmSample = 0;

static int32_t adpcmPred = 0;
static int8_t  adpcmIdx = 0;
static uint16_t audioSeq = 0;

// Bit-banged 1-byte QSPI flash command (safe, tiny, zero extra libraries!)
static void qspiFlashSendCmd(uint8_t cmd) {
  const uint32_t cs  = NRF_GPIO_PIN_MAP(0, 25);
  const uint32_t sck = NRF_GPIO_PIN_MAP(0, 21);
  const uint32_t io0 = NRF_GPIO_PIN_MAP(0, 20);
  nrf_gpio_cfg_output(cs);
  nrf_gpio_cfg_output(sck);
  nrf_gpio_cfg_output(io0);
  nrf_gpio_pin_clear(sck);
  nrf_gpio_pin_set(cs);
  delayMicroseconds(5);
  nrf_gpio_pin_clear(cs);
  delayMicroseconds(2);
  for (int i = 7; i >= 0; i--) {
    if ((cmd >> i) & 1) nrf_gpio_pin_set(io0);
    else nrf_gpio_pin_clear(io0);
    delayMicroseconds(1);
    nrf_gpio_pin_set(sck);
    delayMicroseconds(1);
    nrf_gpio_pin_clear(sck);
  }
  delayMicroseconds(2);
  nrf_gpio_pin_set(cs);
  delayMicroseconds(5);
}

static bool isUsbConnected() {
  uint32_t usbStatus = 0;
  if (sd_power_usbregstatus_get(&usbStatus) == NRF_SUCCESS) {
    return (usbStatus & POWER_USBREGSTATUS_VBUSDETECT_Msk) != 0;
  }
  return false;
}

static inline uint8_t imaEncodeSample(int16_t sample) {
  int32_t step = IMA_STEP_TABLE[adpcmIdx];
  int32_t diff = (int32_t)sample - adpcmPred;
  uint8_t nibble = 0;
  if (diff < 0) { nibble = 8; diff = -diff; }
  int32_t vpdiff = step >> 3;
  if (diff >= step) { nibble |= 4; diff -= step; vpdiff += step; }
  step >>= 1;
  if (diff >= step) { nibble |= 2; diff -= step; vpdiff += step; }
  step >>= 1;
  if (diff >= step) { nibble |= 1; vpdiff += step; }
  adpcmPred = (nibble & 8) ? (adpcmPred - vpdiff) : (adpcmPred + vpdiff);
  if (adpcmPred > 32767) adpcmPred = 32767;
  if (adpcmPred < -32768) adpcmPred = -32768;
  adpcmIdx += IMA_INDEX_TABLE[nibble];
  if (adpcmIdx < 0) adpcmIdx = 0;
  if (adpcmIdx > 88) adpcmIdx = 88;
  return nibble & 0x0F;
}

static void onPdmData() {
  int avail = PDM.available();
  if (avail <= 0) return;
  if (avail > (int)sizeof(pdmTmp)) avail = sizeof(pdmTmp);
  int n = PDM.read(pdmTmp, avail) / 2;

  if (voiceStreaming) {
    uint16_t h = pcmHead;
    uint16_t t = pcmTail;
    for (int i = 0; i < n; i++) {
#if RING_AUDIO_8KHZ
      decimateToggle = !decimateToggle;
      if (!decimateToggle) continue;
#endif
      uint16_t nextH = (h + 1) & PCM_RING_MASK;
      if (nextH != t) {
        pcmRing[h] = pdmTmp[i];
        h = nextH;
      }
    }
    pcmHead = h;
    prevPdmSample = pdmTmp[n - 1];
    return;
  }

  int32_t hPeak = winHfPeak;
  uint64_t hSq = winHfSqSum;
  int16_t prev = prevPdmSample;
  for (int i = 0; i < n; i++) {
    int32_t s = pdmTmp[i];
    int32_t d = s - prev;
    prev = (int16_t)s;
    int32_t ad = d < 0 ? -d : d;
    if (ad > hPeak) hPeak = ad;
    hSq += (uint64_t)(d * d);
  }
  prevPdmSample = prev;
  winHfPeak = hPeak;
  winHfSqSum = hSq;
  winHfCount += (uint32_t)n;
}

static void startPdmHw() {
  if (pdmRunning) return;
  winHfPeak = 0;
  winHfSqSum = 0;
  winHfCount = 0;
  prevPdmSample = 0;
  PDM.onReceive(onPdmData);
  PDM.setGain(DAKTIL_PDM_GAIN);
  if (PDM.begin(1, 16000)) {
    pdmRunning = true;
  }
}

static void stopPdmHw() {
  voiceStreaming = false;
  if (!pdmRunning) return;
  PDM.end();
  pdmRunning = false;
  pcmHead = 0;
  pcmTail = 0;
  winHfPeak = 0;
  winHfSqSum = 0;
  winHfCount = 0;
}

static void startVoiceStream() {
  if (!pdmRunning) startPdmHw();
  pcmHead = 0;
  pcmTail = 0;
  adpcmPred = 0;
  adpcmIdx = 0;
  audioSeq = 0;
  decimateToggle = false;
  voiceStartedMs = millis();
  voiceStreaming = true;
}

static void stopVoiceStream() {
  voiceStreaming = false;
  pcmHead = 0;
  pcmTail = 0;
  noInterrupts();
  winHfPeak = 0;
  winHfSqSum = 0;
  winHfCount = 0;
  interrupts();
}

static inline uint16_t ringAvailable() {
  return (uint16_t)((pcmHead - pcmTail) & PCM_RING_MASK);
}

static void onCtrlWrite(uint16_t conn_hdl, BLECharacteristic* chr, uint8_t* data, uint16_t len) {
  (void)conn_hdl;
  (void)chr;
  if (len == 0 || data == nullptr) return;
  uint8_t cmd = data[0];
  if (cmd == 0x02) {
    voiceWantOn = true;
    voiceWantOff = false;
  } else if (cmd == 0x00) {
    voiceWantOff = true;
    voiceWantOn = false;
  } else if (cmd == 0x03) {
    scrollLedOn = true;
  } else if (cmd == 0x04) {
    scrollLedOn = false;
  } else if (cmd == 0x05) {
    sleepNowReq = true;
  } else if (cmd == 0x06) {
    companionMode = true;
    if (hidBtnDown) {
      blehid.mouseButtonRelease();
      hidBtnDown = false;
    }
  } else if (cmd == 0x07) {
    companionMode = false;
  }
}

unsigned long lastSampleUs = 0;
unsigned long lastSendMs = 0;
unsigned long lastBatMs = 0;
unsigned long lastActiveMs = 0;
unsigned long activeWinStartMs = 0;
float pathWinDeg = 0.0f;
unsigned long tapLedUntil = 0;
unsigned long lastParamReqMs = 0;
uint16_t activeConnHandle = BLE_CONN_HANDLE_INVALID;
uint8_t lastBatPct = 100;

int32_t accAx = 0, accAy = 0, accAz = 0;
int32_t accGx = 0, accGy = 0, accGz = 0;
uint16_t accCount = 0;
uint16_t pendingFlags = 0;

bool hasPrevAccel = false;
int16_t prevAx = 0, prevAy = 0, prevAz = 0;
float peakJerkMg = 0.0f;

static constexpr float GYRO_TO_TENTH_DPS = 0.175f;
static constexpr float GYRO_TO_DPS       = 0.0175f;
static constexpr float ACCEL_TO_MG       = 0.122f;

void setLed(bool r, bool g, bool b) {
  digitalWrite(LED_RED,   r ? LOW : HIGH);
  digitalWrite(LED_GREEN, g ? LOW : HIGH);
  digitalWrite(LED_BLUE,  b ? LOW : HIGH);
}

static uint8_t rawI2cRead(uint8_t addr, uint8_t reg) {
  IMU_WIRE.beginTransmission(addr);
  IMU_WIRE.write(reg);
  if (IMU_WIRE.endTransmission(false) != 0) return 0;
  if (IMU_WIRE.requestFrom(addr, (uint8_t)1) != 1) return 0;
  return IMU_WIRE.read();
}

static void rawI2cWrite(uint8_t addr, uint8_t reg, uint8_t val) {
  IMU_WIRE.beginTransmission(addr);
  IMU_WIRE.write(reg);
  IMU_WIRE.write(val);
  IMU_WIRE.endTransmission(true);
}

static bool rawI2cReadBytes(uint8_t addr, uint8_t reg, uint8_t* out, uint8_t len) {
  IMU_WIRE.beginTransmission(addr);
  IMU_WIRE.write(reg);
  if (IMU_WIRE.endTransmission(false) != 0) return false;
  if (IMU_WIRE.requestFrom(addr, len) != len) return false;
  for (uint8_t i = 0; i < len; i++) out[i] = IMU_WIRE.read();
  return true;
}

// Power LSM6DS3TR-C using explicit H0H1 HIGH-DRIVE output (required by XIAO Sense IMU rail!)
static void enableImuPowerH0H1() {
  NRF_P1->PIN_CNF[8] = ((uint32_t)NRF_GPIO_PIN_DIR_OUTPUT << GPIO_PIN_CNF_DIR_Pos)
                     | ((uint32_t)NRF_GPIO_PIN_INPUT_DISCONNECT << GPIO_PIN_CNF_INPUT_Pos)
                     | ((uint32_t)NRF_GPIO_PIN_NOPULL << GPIO_PIN_CNF_PULL_Pos)
                     | ((uint32_t)NRF_GPIO_PIN_H0H1 << GPIO_PIN_CNF_DRIVE_Pos)
                     | ((uint32_t)NRF_GPIO_PIN_NOSENSE << GPIO_PIN_CNF_SENSE_Pos);
  nrf_gpio_pin_set(NRF_GPIO_PIN_MAP(1, 8));
}

// Safe 9-clock I2C bus recovery on Wire1 (P0.07 SDA / P0.27 SCL) if IMU was left mid-byte
static void recoverImuWire1() {
  const uint32_t sda = PIN_WIRE1_SDA;
  const uint32_t scl = PIN_WIRE1_SCL;
  pinMode(sda, INPUT_PULLUP);
  pinMode(scl, OUTPUT);
  digitalWrite(scl, HIGH);
  delayMicroseconds(10);
  if (digitalRead(sda) == LOW) {
    for (int i = 0; i < 9; i++) {
      digitalWrite(scl, LOW);  delayMicroseconds(10);
      digitalWrite(scl, HIGH); delayMicroseconds(10);
      if (digitalRead(sda) == HIGH) break;
    }
    pinMode(sda, OUTPUT);
    digitalWrite(sda, LOW);  delayMicroseconds(10);
    digitalWrite(scl, HIGH); delayMicroseconds(10);
    digitalWrite(sda, HIGH); delayMicroseconds(10);
    pinMode(sda, INPUT_PULLUP);
  }
}

static bool armImuWakeAndSleep(bool useSoftDevice) {
  // Final safety check: NEVER enter System OFF if USB-C VBUS is present!
  bool usbVbus = useSoftDevice
    ? isUsbConnected()
    : ((NRF_POWER->USBREGSTATUS & POWER_USBREGSTATUS_VBUSDETECT_Msk) != 0);
  if (usbVbus) {
    return false;
  }

  digitalWrite(VBAT_ENABLE, HIGH);
  setLed(false, false, false);

  // Keep P1.08 (6D_PWR / IMU power) latched HIGH with H0H1 HIGH-DRIVE during System OFF
  enableImuPowerH0H1();

  // Configure LSM6DS3TR-C for ultra-low-power accel-only Wake-on-Motion (LIR=0 pulsed INT1!)
  rawI2cWrite(0x6A, 0x5E, 0x00);         // MD1_CFG  : disarm INT1 while reconfiguring
  rawI2cWrite(0x6A, 0x11, 0x00);         // CTRL2_G  : gyro OFF
  rawI2cWrite(0x6A, 0x15, 0x10);         // CTRL6_C  : XL_HM_MODE=1 (true low-power accel!)
  rawI2cWrite(0x6A, 0x10, 0x10);         // CTRL1_XL : accel 12.5 Hz, +-2g
  rawI2cWrite(0x6A, 0x12, 0x04);         // CTRL3_C  : IF_INC=1, PP_OD=0 (push-pull), H_LACTIVE=0 (active-HIGH)
  rawI2cWrite(0x6A, 0x58, 0x90);         // TAP_CFG  : INTERRUPTS_ENABLE + SLOPE_FDS + LIR=0 (pulsed, never stuck!)
  rawI2cWrite(0x6A, 0x5C, WAKE_DUR_REG); // WAKE_UP_DUR : 2 samples (~160 ms)
  rawI2cWrite(0x6A, 0x5B, WAKE_THS_REG); // WAKE_UP_THS : ~688 mg (paired with silent gyro verify!)

  // Let slope HPF settle >= 2 samples @ 12.5 Hz (160 ms), clear pending flags, THEN route INT1
  delay(240);
  (void)rawI2cRead(0x6A, 0x1B); // WAKE_UP_SRC
  (void)rawI2cRead(0x6A, 0x1C); // TAP_SRC
  rawI2cWrite(0x6A, 0x5E, 0x20);         // MD1_CFG  : route INT1_WU -> P0.11

  // Re-check USB right before cutting power (handles plug-in during 240 ms settle!)
  usbVbus = useSoftDevice
    ? isUsbConnected()
    : ((NRF_POWER->USBREGSTATUS & POWER_USBREGSTATUS_VBUSDETECT_Msk) != 0);
  if (usbVbus) {
    rawI2cWrite(0x6A, 0x5E, 0x00);
    return false;
  }

  // CRITICAL: Put onboard QSPI flash (P25Q16H) into Deep Power-Down (0xB9)
  qspiFlashSendCmd(0xB9);

  // Arm INT1 (P0.11 / D18) high-level wake from System OFF
  nrf_gpio_cfg_sense_input(NRF_GPIO_PIN_MAP(0, 11), NRF_GPIO_PIN_PULLDOWN, NRF_GPIO_PIN_SENSE_HIGH);
  pinMode(PIN_LSM6DS3TR_C_INT1, INPUT_PULLDOWN_SENSE);

  delay(10);
  if (useSoftDevice) {
    sd_power_system_off();
  } else {
    NRF_POWER->SYSTEMOFF = 1;
    __DSB();
    __SEV();
  }
  // Never spin dead in while(1) __WFE()! If USB/debug blocked SYSTEMOFF, wake cleanly by reset.
  delay(25);
  qspiFlashSendCmd(0xAB);
  delayMicroseconds(60);
  rawI2cWrite(0x6A, 0x5E, 0x00);
  NVIC_SystemReset();
  return false;
}

static void enterSoftSleep() {
  if (isUsbConnected()) return;
  // Visual cue: 3 quick blue blinks before sleep
  for (int i = 0; i < 3; i++) {
    setLed(false, false, true);
    delay(45);
    setLed(false, false, false);
    delay(65);
  }
  stopPdmHw();
  if (Bluefruit.connected() && activeConnHandle != BLE_CONN_HANDLE_INVALID) {
    Bluefruit.disconnect(activeConnHandle);
    delay(80);
  }
  Bluefruit.Advertising.stop();
  if (!armImuWakeAndSleep(true)) {
    // USB was plugged in during shutdown — resume advertising immediately!
    Bluefruit.Advertising.start(0);
    lastActiveMs = millis();
  }
}

uint8_t readBatteryPct() {
  digitalWrite(VBAT_ENABLE, LOW);
  delay(2);
  analogReference(AR_INTERNAL_2_4);
  uint32_t sum = 0;
  for (uint8_t i = 0; i < 8; i++) sum += analogRead(PIN_VBAT);
  analogReference(AR_DEFAULT);
  digitalWrite(VBAT_ENABLE, HIGH);

  float raw = (float)sum / 8.0f;
  float vbat = raw * (2.4f / 4096.0f) * (1510.0f / 510.0f);
  float pct = (vbat - 3.30f) / (4.18f - 3.30f) * 100.0f;
  if (pct < 0.0f) pct = 0.0f;
  if (pct > 100.0f) pct = 100.0f;
  return (uint8_t)(pct + 0.5f);
}

void resetWindowAccumulators() {
  accAx = accAy = accAz = accGx = accGy = accGz = 0;
  accCount = 0;
  pendingFlags = 0;
  peakJerkMg = 0.0f;
}

void onConnect(uint16_t conn_handle) {
  activeConnHandle = conn_handle;
  connStartedMs = millis();
  companionMode = false;
  hidBtnDown = false;
  hidBtnReleaseMs = 0;
  hidLastClickMs = 0;
  hidFreezeUntil = 0;
  hidAccumX = 0.0f;
  hidAccumY = 0.0f;
  lastParamReqMs = connStartedMs;
  lastActiveMs = lastParamReqMs;
  activeWinStartMs = lastParamReqMs;
  pathWinDeg = 0.0f;
  scrollLedOn = false;
  lastSampleUs = micros();
  lastSendMs = lastParamReqMs;
  hasPrevAccel = false;
  resetWindowAccumulators();
  pdmWantStart = true;
  pdmWantStop = false;
  BLEConnection* conn = Bluefruit.Connection(conn_handle);
  if (conn) {
#if BLE_100HZ_MODE
    conn->requestConnectionParameter(8);
#else
    conn->requestConnectionParameter(12);
#endif
    conn->requestPHY(BLE_GAP_PHY_2MBPS);
    conn->requestMtuExchange(247);
  }
}

void onDisconnect(uint16_t conn_handle, uint8_t reason) {
  (void)conn_handle;
  (void)reason;
  activeConnHandle = BLE_CONN_HANDLE_INVALID;
  lastParamReqMs = 0;
  lastActiveMs = millis();
  activeWinStartMs = lastActiveMs;
  pathWinDeg = 0.0f;
  voiceWantOn = false;
  voiceWantOff = false;
  voiceStreaming = false;
  pdmWantStop = true;
  pdmWantStart = false;
  scrollLedOn = false;
  companionMode = false;
  hidBtnDown = false;
  hidBtnReleaseMs = 0;
}

void setup() {
  Serial.begin(115200);
  // Wake onboard QSPI flash in case we just booted out of Deep Power-Down (tRES1 >= 30 us)
  qspiFlashSendCmd(0xAB);
  delayMicroseconds(60);

  // Ensure IMU power (P1.08) is explicitly ON with H0H1 high-drive BEFORE touching Wire1!
  enableImuPowerH0H1();
  delay(20);

  pinMode(LED_RED, OUTPUT);
  pinMode(LED_GREEN, OUTPUT);
  pinMode(LED_BLUE, OUTPUT);
  pinMode(VBAT_ENABLE, OUTPUT);
  digitalWrite(VBAT_ENABLE, HIGH);
  analogReadResolution(12);
  setLed(false, false, false); // stay dark until Smart Wake confirms a real pickup!

  uint32_t rr = NRF_POWER->RESETREAS;
  NRF_POWER->RESETREAS = rr;
  bool usbNow = (NRF_POWER->USBREGSTATUS & POWER_USBREGSTATUS_VBUSDETECT_Msk) != 0;

  recoverImuWire1();
  IMU_WIRE.begin();
  IMU_WIRE.setClock(400000);
  delay(10); // let IMU rail & pull-ups stabilize before reading MD1_CFG!
  // Check MD1_CFG (0x5E) BEFORE myIMU.begin() overwrites it — 0x20 proves we just woke from our own deep sleep!
  uint8_t md1Before = rawI2cRead(0x6A, 0x5E);
  Serial.printf("[Null01 v2.9.4] boot rr=0x%lX usb=%d md1=0x%02X whoami=0x%02X\n",
                (unsigned long)rr, usbNow ? 1 : 0, md1Before, rawI2cRead(0x6A, 0x0F));
  if (md1Before == 0x20 && !usbNow) {
    // Silent Smart Wake verify: BLE OFF, LED OFF — bias-gated path angle (NEVER cancels on back-and-forth shakes!)
    (void)rawI2cRead(0x6A, 0x1B);
    (void)rawI2cRead(0x6A, 0x1C);
    rawI2cWrite(0x6A, 0x5E, 0x00); // disarm INT1 while checking gyro
    rawI2cWrite(0x6A, 0x12, 0x04); // CTRL3_C: IF_INC=1
    rawI2cWrite(0x6A, 0x11, 0x64); // CTRL2_G: 416 Hz, +-500 dps
    delay(SMART_WAKE_SETTLE_MS);

    float pathDeg = 0.0f;
    uint16_t validReads = 0;
    unsigned long tStart = millis();
    unsigned long prevUs = micros();
    while ((millis() - tStart) < SMART_WAKE_CHECK_MS) {
      delay(5);
      unsigned long curUs = micros();
      float dtS = (float)(curUs - prevUs) * 1e-6f;
      prevUs = curUs;
      if (dtS > 0.05f) dtS = 0.05f;
      uint8_t gbuf[6] = {0};
      if (rawI2cReadBytes(0x6A, 0x22, gbuf, 6)) {
        validReads++;
        float gx = (int16_t)((gbuf[1] << 8) | gbuf[0]) * GYRO_TO_DPS;
        float gy = (int16_t)((gbuf[3] << 8) | gbuf[2]) * GYRO_TO_DPS;
        float gz = (int16_t)((gbuf[5] << 8) | gbuf[4]) * GYRO_TO_DPS;
        float gMag = sqrtf(gx * gx + gy * gy + gz * gz);
        if (gMag >= GYRO_GATE_DPS) pathDeg += gMag * dtS;
        if (pathDeg >= SMART_WAKE_DEG) break; // instant wake on real pickup or shake!
      }
      if ((NRF_POWER->USBREGSTATUS & POWER_USBREGSTATUS_VBUSDETECT_Msk) != 0) {
        usbNow = true;
        break;
      }
    }
    // Fail-safe: only return to sleep if I2C genuinely read valid samples AND stayed still!
    if (!usbNow && validReads >= 5 && pathDeg < SMART_WAKE_DEG) {
      armImuWakeAndSleep(false);
    }
    bootGraceMs = BOOT_GRACE_WAKE_MS;
  } else {
    bootGraceMs = BOOT_GRACE_COLD_MS;
  }
  Serial.printf("[Null01 v2.9.4] rr=0x%lX md1=0x%02X usb=%d bat=%u%%\n",
                (unsigned long)rr, md1Before, usbNow ? 1 : 0, (unsigned)readBatteryPct());

  setLed(true, false, false);

  myIMU.settings.accelSampleRate = 416;
  myIMU.settings.accelRange = 4;
  myIMU.settings.gyroSampleRate = 416;
  myIMU.settings.gyroRange = 500;
  myIMU.begin();
  IMU_WIRE.setClock(400000);

  // Clear wake-on-motion routing & restore tuned 416 Hz Silicon Single-Tap Detector
  myIMU.writeRegister(0x15, 0x00); // CTRL6_C : restore high-performance accel
  myIMU.writeRegister(0x5E, 0x00);
  myIMU.writeRegister(0x58, 0x8F);
  myIMU.writeRegister(0x59, DAKTIL_TAP_THS);
  myIMU.writeRegister(0x5A, 0x05);
  myIMU.writeRegister(0x5B, 0x00);
  uint8_t _clr = 0;
  myIMU.readRegister(&_clr, 0x1B);
  myIMU.readRegister(&_clr, 0x1C);

  Bluefruit.configPrphBandwidth(BANDWIDTH_MAX);
  Bluefruit.begin();
  Bluefruit.setTxPower(4);
  Bluefruit.setName("Null 01");
#if BLE_100HZ_MODE
  Bluefruit.Periph.setConnInterval(8, 10);
#else
  Bluefruit.Periph.setConnInterval(10, 12);
#endif
  Bluefruit.Periph.setConnectCallback(onConnect);
  Bluefruit.Periph.setDisconnectCallback(onDisconnect);

  bledis.setManufacturer("Null 01");
  bledis.setModel("Null 01 Ring");
  bledis.begin();

  blebas.begin();
  lastBatPct = readBatteryPct();
  blebas.write(lastBatPct);

  blehid.begin();

  sbService.begin();

  imuChar.setProperties(CHR_PROPS_NOTIFY);
  imuChar.setPermission(SECMODE_OPEN, SECMODE_NO_ACCESS);
  imuChar.setFixedLen(sizeof(ImuPacket));
  imuChar.begin();

  audioChar.setProperties(CHR_PROPS_NOTIFY);
  audioChar.setPermission(SECMODE_OPEN, SECMODE_NO_ACCESS);
  audioChar.setFixedLen(sizeof(AudioPacket));
  audioChar.begin();

  ctrlChar.setProperties(CHR_PROPS_WRITE | CHR_PROPS_WRITE_WO_RESP);
  ctrlChar.setPermission(SECMODE_OPEN, SECMODE_OPEN);
  ctrlChar.setFixedLen(1);
  ctrlChar.setWriteCallback(onCtrlWrite);
  ctrlChar.begin();

  Bluefruit.Advertising.addFlags(BLE_GAP_ADV_FLAGS_LE_ONLY_GENERAL_DISC_MODE);
  Bluefruit.Advertising.addTxPower();
  Bluefruit.Advertising.addAppearance(BLE_APPEARANCE_HID_MOUSE);
  Bluefruit.Advertising.addService(blehid);
  Bluefruit.Advertising.addName();
  Bluefruit.ScanResponse.addService(sbService);
  Bluefruit.Advertising.restartOnDisconnect(true);
  Bluefruit.Advertising.setInterval(32, 244);
  Bluefruit.Advertising.setFastTimeout(30);
  Bluefruit.Advertising.start(0);

  lastSampleUs = micros();
  lastSendMs = millis();
  lastActiveMs = lastSendMs;
  activeWinStartMs = lastSendMs;
  pathWinDeg = 0.0f;
}

void loop() {
  unsigned long now = millis();
  unsigned long nowUs = micros();

  if (pdmWantStop)  { pdmWantStop = false;  stopPdmHw(); }
  if (pdmWantStart) { pdmWantStart = false; startPdmHw(); }
  if (voiceWantOff) { voiceWantOff = false; stopVoiceStream(); }
  if (voiceWantOn)  { voiceWantOn = false;  startVoiceStream(); }
  if (voiceStreaming && (now - voiceStartedMs) >= VOICE_MAX_MS) {
    stopVoiceStream();
  }
  if (sleepNowReq) {
    sleepNowReq = false;
    if (!isUsbConnected() && !voiceStreaming) {
      enterSoftSleep();
    }
  }

  // Always sample IMU at 416 Hz (tracks real motion for auto-sleep even when disconnected!)
  unsigned long dtUs = (unsigned long)(nowUs - lastSampleUs);
  if (dtUs >= SAMPLE_PERIOD_US) {
    lastSampleUs = nowUs;
    float dtS = (float)dtUs * 1e-6f;
    if (dtS > 0.05f) dtS = 0.05f;

    uint8_t tapSrc = 0;
    myIMU.readRegister(&tapSrc, 0x1C);
    if (tapSrc & 0x20) { pendingFlags |= 0x0005; tapLedUntil = now + 100; }
    if (tapSrc & 0x10) { pendingFlags |= 0x0006; tapLedUntil = now + 140; }

    uint8_t buf[12] = {0};
    myIMU.readRegisterRegion(buf, 0x22, 12);
    int16_t rawGx = (int16_t)((buf[1]  << 8) | buf[0]);
    int16_t rawGy = (int16_t)((buf[3]  << 8) | buf[2]);
    int16_t rawGz = (int16_t)((buf[5]  << 8) | buf[4]);
    int16_t rawAx = (int16_t)((buf[7]  << 8) | buf[6]);
    int16_t rawAy = (int16_t)((buf[9]  << 8) | buf[8]);
    int16_t rawAz = (int16_t)((buf[11] << 8) | buf[10]);

    float gxD = rawGx * GYRO_TO_DPS;
    float gyD = rawGy * GYRO_TO_DPS;
    float gzD = rawGz * GYRO_TO_DPS;
    float gMag = sqrtf(gxD * gxD + gyD * gyD + gzD * gzD);
    if (gMag >= GYRO_GATE_DPS) {
      pathWinDeg += gMag * dtS;
    }
    if ((now - activeWinStartMs) >= ACTIVE_WIN_MS) {
      if (pathWinDeg >= ACTIVE_PATH_DEG) {
        lastActiveMs = now;
      }
      pathWinDeg = 0.0f;
      activeWinStartMs = now;
    }

    if (hasPrevAccel) {
      float dax = (float)(rawAx - prevAx) * ACCEL_TO_MG;
      float day = (float)(rawAy - prevAy) * ACCEL_TO_MG;
      float daz = (float)(rawAz - prevAz) * ACCEL_TO_MG;
      float jerkMg = sqrtf(dax * dax + day * day + daz * daz);
      if (jerkMg > peakJerkMg) peakJerkMg = jerkMg;
    } else {
      hasPrevAccel = true;
    }
    prevAx = rawAx;
    prevAy = rawAy;
    prevAz = rawAz;

    accGx += rawGx;
    accGy += rawGy;
    accGz += rawGz;
    accAx += rawAx;
    accAy += rawAy;
    accAz += rawAz;
    accCount++;
  }

  // Soft-OFF inactivity check (respects USB-C VBUS, boot grace, and active Voice!)
  if (now >= bootGraceMs && !voiceStreaming && !isUsbConnected()) {
    unsigned long timeoutMs = Bluefruit.connected() ? SLEEP_CONN_MS : SLEEP_DISC_MS;
    if ((now - lastActiveMs) >= timeoutMs) {
      enterSoftSleep();
    }
  }

  if (activeConnHandle != BLE_CONN_HANDLE_INVALID && lastParamReqMs != 0 && (now - lastParamReqMs) > 1500) {
    lastParamReqMs = 0;
    BLEConnection* conn = Bluefruit.Connection(activeConnHandle);
    if (conn) {
#if BLE_100HZ_MODE
      conn->requestConnectionParameter(8);
#else
      conn->requestConnectionParameter(12);
#endif
    }
  }

  if (now - lastBatMs >= 5000) {
    lastBatMs = now;
    uint8_t pct = readBatteryPct();
    if (pct != lastBatPct) {
      lastBatPct = pct;
      if (Bluefruit.connected()) blebas.notify(lastBatPct);
      else blebas.write(lastBatPct);
    }
    Serial.printf("[hb] t=%lus usb=%d conn=%d adv=%d bat=%u%% path=%.1f\n",
                  now / 1000UL, isUsbConnected() ? 1 : 0, Bluefruit.connected() ? 1 : 0,
                  Bluefruit.Advertising.isRunning() ? 1 : 0, (unsigned)lastBatPct, pathWinDeg);
  }

  if (!Bluefruit.connected()) {
    if (pdmRunning) stopPdmHw();
    // Searching: crisp single red pulse every 1 s (distinct from low-battery double pulse)
    setLed((now % 1000UL) < 150UL, false, false);
    resetWindowAccumulators();
    return;
  }

  if (voiceStreaming && audioChar.notifyEnabled()) {
    while (ringAvailable() >= AUDIO_SAMPLES_PER_PKT) {
      AudioPacket apkt;
      apkt.seq = audioSeq;
      apkt.predictor = (int16_t)adpcmPred;
      apkt.index = (uint8_t)adpcmIdx;
      uint16_t t = pcmTail;
      for (uint16_t i = 0; i < AUDIO_DATA_BYTES; i++) {
        int16_t s0 = pcmRing[t];
        t = (t + 1) & PCM_RING_MASK;
        int16_t s1 = pcmRing[t];
        t = (t + 1) & PCM_RING_MASK;
        uint8_t n0 = imaEncodeSample(s0);
        uint8_t n1 = imaEncodeSample(s1);
        apkt.data[i] = (uint8_t)((n0 & 0x0F) | ((n1 & 0x0F) << 4));
      }
      if (audioChar.notify(&apkt, sizeof(apkt))) {
        pcmTail = t;
        audioSeq++;
      } else {
        adpcmPred = apkt.predictor;
        adpcmIdx = (int8_t)apkt.index;
        break;
      }
    }
  }

  bool daemonActive = companionMode || imuChar.notifyEnabled();

  if (!daemonActive) {
    // Release any pending standalone HID left-click (retry until notify succeeds!)
    if (hidBtnDown && now >= hidBtnReleaseMs) {
      if (blehid.mouseButtonRelease()) {
        hidBtnDown = false;
      }
    }

    // Wait briefly after connect so the companion app can claim exclusive control
    // via CTRL 0x06 / imuChar notify before any standalone HID report fires.
    if ((now - connStartedMs) >= COMPANION_GRACE_MS) {
      if ((now - lastSendMs) >= SEND_PERIOD_MS && accCount > 0) {
        lastSendMs = now;

        // Shared on-ring acoustic PDM click detector (0x0008) — required for taped/soft shells!
        if (!voiceStreaming && pdmRunning) {
          noInterrupts();
          int32_t hPeak = winHfPeak;
          uint64_t hSq = winHfSqSum;
          uint32_t hCnt = winHfCount;
          winHfPeak = 0;
          winHfSqSum = 0;
          winHfCount = 0;
          interrupts();
          float hRms = hCnt > 0 ? sqrtf((float)hSq / (float)hCnt) : 0.0f;
          float hCrest = hRms > 1.0f ? ((float)hPeak / hRms) : 0.0f;
          if (hPeak >= ACOUSTIC_HF_PEAK_MIN && hCrest >= ACOUSTIC_HF_CREST_MIN) {
            pendingFlags |= 0x0008;
          }
        }

        float inv = 1.0f / (float)accCount;
        float ax = (accAx * inv) * ACCEL_TO_MG;
        float ay = (accAy * inv) * ACCEL_TO_MG;
        float az = (accAz * inv) * ACCEL_TO_MG;
        float gx = (accGx * inv) * GYRO_TO_DPS;
        float gy = (accGy * inv) * GYRO_TO_DPS;
        float gz = (accGz * inv) * GYRO_TO_DPS;

        float gMagRaw = sqrtf(gx * gx + gy * gy + gz * gz);
        if (gMagRaw < 6.0f) {
          // Track rest gyro bias slowly so standalone cursor never drifts
          hidBiasX = 0.96f * hidBiasX + 0.04f * gx;
          hidBiasY = 0.96f * hidBiasY + 0.04f * gy;
          hidBiasZ = 0.96f * hidBiasZ + 0.04f * gz;
        }
        gx -= hidBiasX;
        gy -= hidBiasY;
        gz -= hidBiasZ;

        // Gravity-referenced yaw for horizontal aim + pitch for vertical aim
        // 5.5 dps deadzone keeps the cursor rock-steady on small buttons while resting.
        float aNorm = sqrtf(ax * ax + ay * ay + az * az);
        float wYaw = (aNorm > 100.0f) ? ((gx * ax + gy * ay + gz * az) / aNorm) : gz;
        bool frozen = hidBtnDown || (now < hidFreezeUntil);
        int8_t mx = 0, my = 0;
        if (frozen) {
          hidAccumX = 0.0f;
          hidAccumY = 0.0f;
        } else {
          float dxF = (fabsf(wYaw) > 5.5f) ? (-wYaw * 0.24f) : 0.0f;
          float dyF = (fabsf(gy)   > 5.5f) ? ( gy   * 0.22f) : 0.0f;
          hidAccumX += dxF;
          hidAccumY += dyF;
          mx = (int8_t)fmaxf(-127.0f, fminf(127.0f, truncf(hidAccumX)));
          my = (int8_t)fmaxf(-127.0f, fminf(127.0f, truncf(hidAccumY)));
          hidAccumX -= mx;
          hidAccumY -= my;
        }

        // Standalone click: silicon tap (0x0001) always fires; acoustic PDM click (0x0008)
        // requires steady hand (gMag < 85 dps) and skips the 500 ms PDM settle window.
        bool settled = (now - connStartedMs) >= (COMPANION_GRACE_MS + 500UL);
        bool siliconTap = (pendingFlags & 0x0001) != 0;
        bool acousticTap = settled && ((pendingFlags & 0x0008) != 0) && (gMagRaw < 85.0f);
        bool fireClick = (siliconTap || acousticTap) && !hidBtnDown && (now - hidLastClickMs) >= 260UL;

        // Send atomic clean click (0, 0 motion!) and freeze cursor so click never turns into a drag.
        if (fireClick) {
          bool ok = blehid.mouseButtonPress(MOUSE_BUTTON_LEFT);
          Serial.printf("[hid] click ok=%d si=%d ac=%d g=%.1f\n", ok ? 1 : 0, siliconTap ? 1 : 0, acousticTap ? 1 : 0, gMagRaw);
          if (ok) {
            hidBtnDown = true;
            hidBtnReleaseMs = now + 55UL;
            hidLastClickMs = now;
            hidFreezeUntil = now + 120UL;
            hidAccumX = 0.0f;
            hidAccumY = 0.0f;
            tapLedUntil = now + 90UL;
          }
        } else if (!frozen && (mx != 0 || my != 0)) {
          blehid.mouseMove(mx, my);
        }

        unsigned long batPhase = now % 1600UL;
        if (lastBatPct < 15 && (batPhase < 120UL || (batPhase >= 220UL && batPhase < 340UL))) {
          setLed(true, false, false);  // Red double-pulse = low battery
        } else if (now < tapLedUntil) {
          setLed(false, false, true);  // Blue flash = standalone HID click
        } else {
          setLed(false, true, false);  // Solid green = standalone OS mouse mode
        }
        resetWindowAccumulators();
      }
      return;
    }

    if (now < tapLedUntil) setLed(false, true, false);
    else setLed(false, false, true);
    return;
  }

  if (!imuChar.notifyEnabled()) {
    return;
  }

  unsigned long effPeriodMs = voiceStreaming ? VOICE_IMU_PERIOD_MS : SEND_PERIOD_MS;
  if ((now - lastSendMs) >= effPeriodMs && accCount > 0) {
    lastSendMs = now;

    if (!voiceStreaming && pdmRunning) {
      noInterrupts();
      int32_t hPeak = winHfPeak;
      uint64_t hSq = winHfSqSum;
      uint32_t hCnt = winHfCount;
      winHfPeak = 0;
      winHfSqSum = 0;
      winHfCount = 0;
      interrupts();
      float hRms = hCnt > 0 ? sqrtf((float)hSq / (float)hCnt) : 0.0f;
      float hCrest = hRms > 1.0f ? ((float)hPeak / hRms) : 0.0f;
      if (hPeak >= ACOUSTIC_HF_PEAK_MIN && hCrest >= ACOUSTIC_HF_CREST_MIN) {
        pendingFlags |= 0x0008;
        tapLedUntil = now + 90;
      }
    }

    unsigned long batPhase = now % 1600UL;
    if (lastBatPct < 15 && (batPhase < 120UL || (batPhase >= 220UL && batPhase < 340UL))) {
      setLed(true, false, false);  // Red double-pulse = low battery (<15%)
    } else if (voiceStreaming) {
      setLed(true, false, true);   // Magenta = Ring Mic streaming
    } else if (now < tapLedUntil) {
      setLed(false, true, false);  // Green flash = acoustic/silicon click detected!
    } else if (scrollLedOn) {
      setLed(true, true, false);   // Amber = Scroll mode active
    } else {
      setLed(false, true, true);   // Cyan = Aim mode active
    }

    float inv = 1.0f / (float)accCount;
    ImuPacket pkt;
    pkt.ts_ms  = now;
    pkt.ax     = (int16_t)lroundf((accAx * inv) * ACCEL_TO_MG);
    pkt.ay     = (int16_t)lroundf((accAy * inv) * ACCEL_TO_MG);
    pkt.az     = (int16_t)lroundf((accAz * inv) * ACCEL_TO_MG);
    pkt.gx     = (int16_t)lroundf((accGx * inv) * GYRO_TO_TENTH_DPS);
    pkt.gy     = (int16_t)lroundf((accGy * inv) * GYRO_TO_TENTH_DPS);
    pkt.gz     = (int16_t)lroundf((accGz * inv) * GYRO_TO_TENTH_DPS);
    uint32_t j = (uint32_t)lroundf(peakJerkMg);
    pkt.a2_raw = (uint16_t)(j > 65535UL ? 65535UL : j);
    pkt.flags  = pendingFlags;

    imuChar.notify(&pkt, sizeof(pkt));
    resetWindowAccumulators();
  }
}
