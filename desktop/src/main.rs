// Prevents additional console window on Windows in release builds.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use null01_core::{AUDIO_CHAR_UUID, CTRL_CHAR_UUID, HID_SERVICE_UUID, IMU_CHAR_UUID, SB_SERVICE_UUID};
use serde::Serialize;

#[derive(Serialize)]
struct ProtocolInfo {
    firmware_target: &'static str,
    hid_service_uuid: &'static str,
    sb_service_uuid: &'static str,
    imu_char_uuid: &'static str,
    audio_char_uuid: &'static str,
    ctrl_char_uuid: &'static str,
}

#[tauri::command]
fn get_protocol_info() -> ProtocolInfo {
    ProtocolInfo {
        firmware_target: "v2.9.3",
        hid_service_uuid: HID_SERVICE_UUID,
        sb_service_uuid: SB_SERVICE_UUID,
        imu_char_uuid: IMU_CHAR_UUID,
        audio_char_uuid: AUDIO_CHAR_UUID,
        ctrl_char_uuid: CTRL_CHAR_UUID,
    }
}

fn main() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![get_protocol_info])
        .on_window_event(|window, event| {
            // Match companion behavior: close hides to tray instead of killing ring tracking.
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                let _ = window.hide();
                api.prevent_close();
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running Null 01");
}
