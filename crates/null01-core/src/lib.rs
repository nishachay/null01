//! Core wire protocol and signal primitives for the Null 01 smart ring.
//!
//! Matches `firmware/null01_ring/null01_ring.ino` (`v2.9.1`),
//! `daemon/ble_voice.py`, and `docs/BLE_PROTOCOL.md` bit-for-bit.

pub const HID_SERVICE_UUID: &str = "00001812-0000-1000-8000-00805f9b34fb";
pub const DIS_SERVICE_UUID: &str = "0000180a-0000-1000-8000-00805f9b34fb";
pub const BATTERY_SERVICE_UUID: &str = "0000180f-0000-1000-8000-00805f9b34fb";
pub const BATTERY_LEVEL_CHAR_UUID: &str = "00002a19-0000-1000-8000-00805f9b34fb";

pub const SB_SERVICE_UUID: &str = "19b10000-e8f2-537e-4f6c-d104768a1214";
pub const IMU_CHAR_UUID: &str = "19b10001-e8f2-537e-4f6c-d104768a1214";
pub const AUDIO_CHAR_UUID: &str = "19b10002-e8f2-537e-4f6c-d104768a1214";
pub const CTRL_CHAR_UUID: &str = "19b10003-e8f2-537e-4f6c-d104768a1214";

pub const IMU_PKT_SIZE: usize = 20;
pub const AUDIO_HDR_SIZE: usize = 5;
pub const AUDIO_DATA_SIZE: usize = 120;
pub const AUDIO_PKT_SIZE: usize = AUDIO_HDR_SIZE + AUDIO_DATA_SIZE;
pub const AUDIO_SAMPLES_PER_PKT: usize = AUDIO_DATA_SIZE * 2;

pub const FLAG_TAP: u16 = 0x0001;
pub const FLAG_DOUBLE_TAP: u16 = 0x0002;
pub const FLAG_HW_TAP: u16 = 0x0004;
pub const FLAG_ACOUSTIC_CLICK: u16 = 0x0008;

/// Control bytes written to `CTRL_CHAR_UUID`.
#[repr(u8)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CtrlCmd {
    VoiceStop = 0x00,
    VoiceStart = 0x02,
    ScrollLedOn = 0x03,
    ScrollLedOff = 0x04,
    SleepNow = 0x05,
    ClaimCompanion = 0x06,
    ReleaseCompanion = 0x07,
}

impl CtrlCmd {
    pub const fn as_bytes(self) -> [u8; 1] {
        [self as u8]
    }
}

/// Returns true for advertised BLE names belonging to a Null 01 ring.
pub fn is_null01_device_name(name: &str) -> bool {
    matches!(name.trim(), "Null 01" | "SilentBand")
}

/// Decoded 20-byte IMU packet (`<IhhhhhhHH`).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ImuPacket {
    pub ts_ms: u32,
    pub ax_mg: i16,
    pub ay_mg: i16,
    pub az_mg: i16,
    pub gx_tenth_dps: i16,
    pub gy_tenth_dps: i16,
    pub gz_tenth_dps: i16,
    pub peak_jerk_mg: u16,
    pub flags: u16,
}

impl ImuPacket {
    pub fn parse(raw: &[u8]) -> Option<Self> {
        if raw.len() != IMU_PKT_SIZE {
            return None;
        }
        Some(Self {
            ts_ms: u32::from_le_bytes([raw[0], raw[1], raw[2], raw[3]]),
            ax_mg: i16::from_le_bytes([raw[4], raw[5]]),
            ay_mg: i16::from_le_bytes([raw[6], raw[7]]),
            az_mg: i16::from_le_bytes([raw[8], raw[9]]),
            gx_tenth_dps: i16::from_le_bytes([raw[10], raw[11]]),
            gy_tenth_dps: i16::from_le_bytes([raw[12], raw[13]]),
            gz_tenth_dps: i16::from_le_bytes([raw[14], raw[15]]),
            peak_jerk_mg: u16::from_le_bytes([raw[16], raw[17]]),
            flags: u16::from_le_bytes([raw[18], raw[19]]),
        })
    }

    pub fn gx_dps(self) -> f32 {
        self.gx_tenth_dps as f32 / 10.0
    }

    pub fn gy_dps(self) -> f32 {
        self.gy_tenth_dps as f32 / 10.0
    }

    pub fn gz_dps(self) -> f32 {
        self.gz_tenth_dps as f32 / 10.0
    }

    pub fn has_silicon_tap(self) -> bool {
        (self.flags & FLAG_TAP) != 0
    }

    pub fn has_acoustic_click(self) -> bool {
        (self.flags & FLAG_ACOUSTIC_CLICK) != 0
    }

    pub fn wants_click(self) -> bool {
        (self.flags & (FLAG_TAP | FLAG_ACOUSTIC_CLICK)) != 0
    }
}

/// Debounce gate matching firmware `v2.9.1` standalone click cooldown.
#[derive(Debug, Clone, Copy)]
pub struct ClickCooldown {
    cooldown_ms: u32,
    last_click_ms: Option<u32>,
}

impl ClickCooldown {
    pub const fn new(cooldown_ms: u32) -> Self {
        Self {
            cooldown_ms,
            last_click_ms: None,
        }
    }

    pub fn allow(&mut self, now_ms: u32, flags: u16) -> bool {
        if (flags & (FLAG_TAP | FLAG_ACOUSTIC_CLICK)) == 0 {
            return false;
        }
        if let Some(prev) = self.last_click_ms {
            if now_ms.wrapping_sub(prev) < self.cooldown_ms {
                return false;
            }
        }
        self.last_click_ms = Some(now_ms);
        true
    }

    pub fn reset(&mut self) {
        self.last_click_ms = None;
    }
}

const IMA_STEP_TABLE: [i32; 89] = [
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66,
    73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449,
    494, 544, 598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272,
    2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493,
    10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
];

const IMA_INDEX_TABLE: [i32; 16] = [-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8];

#[inline]
fn decode_nibble(nibble: u8, mut pred: i32, mut idx: i32) -> (i32, i32) {
    let step = IMA_STEP_TABLE[idx as usize];
    let mut vpdiff = step >> 3;
    if (nibble & 4) != 0 {
        vpdiff += step;
    }
    if (nibble & 2) != 0 {
        vpdiff += step >> 1;
    }
    if (nibble & 1) != 0 {
        vpdiff += step >> 2;
    }
    if (nibble & 8) != 0 {
        pred -= vpdiff;
    } else {
        pred += vpdiff;
    }
    pred = pred.clamp(-32768, 32767);
    idx = (idx + IMA_INDEX_TABLE[(nibble & 0x0F) as usize]).clamp(0, 88);
    (pred, idx)
}

/// Decoded 125-byte IMA-ADPCM packet (`<HhB120s`).
pub struct AudioPacket {
    pub seq: u16,
    pub pcm: Vec<i16>,
}

/// Decode one 125-byte on-ring PDM notification into 240 signed 16-bit PCM samples.
pub fn decode_audio_packet(raw: &[u8]) -> Option<AudioPacket> {
    if raw.len() != AUDIO_PKT_SIZE {
        return None;
    }
    let seq = u16::from_le_bytes([raw[0], raw[1]]);
    let mut pred = i16::from_le_bytes([raw[2], raw[3]]) as i32;
    let mut idx = (raw[4] as i32).clamp(0, 88);
    let mut pcm = Vec::with_capacity(AUDIO_SAMPLES_PER_PKT);
    for &byte in &raw[AUDIO_HDR_SIZE..] {
        let (p0, i0) = decode_nibble(byte & 0x0F, pred, idx);
        pred = p0;
        idx = i0;
        pcm.push(pred as i16);

        let (p1, i1) = decode_nibble((byte >> 4) & 0x0F, pred, idx);
        pred = p1;
        idx = i1;
        pcm.push(pred as i16);
    }
    Some(AudioPacket { seq, pcm })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn encode_adpcm(samples: &[i16]) -> Vec<u8> {
        let mut pred: i32 = 0;
        let mut idx: i32 = 0;
        let mut nibbles = Vec::with_capacity(samples.len());
        for &s in samples {
            let mut step = IMA_STEP_TABLE[idx as usize];
            let mut diff = s as i32 - pred;
            let mut nibble: u8 = 0;
            if diff < 0 {
                nibble = 8;
                diff = -diff;
            }
            let mut vpdiff = step >> 3;
            if diff >= step {
                nibble |= 4;
                diff -= step;
                vpdiff += step;
            }
            step >>= 1;
            if diff >= step {
                nibble |= 2;
                diff -= step;
                vpdiff += step;
            }
            step >>= 1;
            if diff >= step {
                nibble |= 1;
                vpdiff += step;
            }
            pred = if (nibble & 8) != 0 {
                pred - vpdiff
            } else {
                pred + vpdiff
            }
            .clamp(-32768, 32767);
            idx = (idx + IMA_INDEX_TABLE[(nibble & 0x0F) as usize]).clamp(0, 88);
            nibbles.push(nibble & 0x0F);
        }
        let mut out = Vec::with_capacity(nibbles.len() / 2);
        for chunk in nibbles.chunks_exact(2) {
            out.push((chunk[0] & 0x0F) | ((chunk[1] & 0x0F) << 4));
        }
        out
    }

    #[test]
    fn parses_imu_packet_and_flags() {
        let mut raw = [0u8; IMU_PKT_SIZE];
        raw[0..4].copy_from_slice(&12345u32.to_le_bytes());
        raw[4..6].copy_from_slice(&(-120i16).to_le_bytes());
        raw[6..8].copy_from_slice(&45i16.to_le_bytes());
        raw[8..10].copy_from_slice(&980i16.to_le_bytes());
        raw[10..12].copy_from_slice(&15i16.to_le_bytes());
        raw[12..14].copy_from_slice(&(-25i16).to_le_bytes());
        raw[14..16].copy_from_slice(&320i16.to_le_bytes());
        raw[16..18].copy_from_slice(&410u16.to_le_bytes());
        raw[18..20].copy_from_slice(&FLAG_ACOUSTIC_CLICK.to_le_bytes());

        let pkt = ImuPacket::parse(&raw).expect("valid 20-byte IMU packet");
        assert_eq!(pkt.ts_ms, 12345);
        assert_eq!(pkt.ax_mg, -120);
        assert_eq!(pkt.az_mg, 980);
        assert!((pkt.gz_dps() - 32.0).abs() < 1e-4);
        assert_eq!(pkt.peak_jerk_mg, 410);
        assert!(!pkt.has_silicon_tap());
        assert!(pkt.has_acoustic_click());
        assert!(pkt.wants_click());
        assert!(ImuPacket::parse(&raw[..19]).is_none());
    }

    #[test]
    fn adpcm_round_trips_sine_wave() {
        let samples: Vec<i16> = (0..AUDIO_SAMPLES_PER_PKT)
            .map(|i| ((i as f32 * 0.15).sin() * 4000.0) as i16)
            .collect();
        let encoded = encode_adpcm(&samples);
        assert_eq!(encoded.len(), AUDIO_DATA_SIZE);

        let mut raw = Vec::with_capacity(AUDIO_PKT_SIZE);
        raw.extend_from_slice(&7u16.to_le_bytes());
        raw.extend_from_slice(&0i16.to_le_bytes());
        raw.push(0);
        raw.extend_from_slice(&encoded);

        let decoded = decode_audio_packet(&raw).expect("valid 125-byte audio packet");
        assert_eq!(decoded.seq, 7);
        assert_eq!(decoded.pcm.len(), AUDIO_SAMPLES_PER_PKT);
        // Skip first 16 ramp-up samples where step index adapts from 0; verify steady-state accuracy.
        let max_err = samples[16..]
            .iter()
            .zip(decoded.pcm[16..].iter())
            .map(|(a, b)| (*a as i32 - *b as i32).abs())
            .max()
            .unwrap_or(0);
        assert!(max_err < 350, "unexpected steady-state ADPCM error: {max_err}");
    }

    #[test]
    fn cooldown_gates_bounce_and_wraps_cleanly() {
        let mut gate = ClickCooldown::new(220);
        assert!(!gate.allow(100, 0));
        assert!(gate.allow(100, FLAG_ACOUSTIC_CLICK));
        assert!(!gate.allow(200, FLAG_ACOUSTIC_CLICK));
        assert!(gate.allow(320, FLAG_TAP));
        gate.reset();
        assert!(gate.allow(u32::MAX - 50, FLAG_ACOUSTIC_CLICK));
        assert!(!gate.allow(50, FLAG_ACOUSTIC_CLICK));
        assert!(gate.allow(200, FLAG_ACOUSTIC_CLICK));
    }

    #[test]
    fn device_names_and_ctrl_bytes() {
        assert!(is_null01_device_name("Null 01"));
        assert!(is_null01_device_name("SilentBand"));
        assert!(!is_null01_device_name("Mivi DuoPods Marathon"));
        assert_eq!(CtrlCmd::ClaimCompanion.as_bytes(), [0x06]);
        assert_eq!(CtrlCmd::ReleaseCompanion.as_bytes(), [0x07]);
    }
}
