use crate::led_map::{
    build_chassis_leds, build_keyboard_leds, DeviceKind, LedInfo, X16_R2_CHASSIS_LEDS,
};
use serde::Serialize;
use std::collections::{HashMap, HashSet};
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc, Condvar, Mutex,
};
use std::thread::{self, JoinHandle};
use std::time::Duration;

#[derive(Debug, Clone, Serialize)]
pub struct HardwareDeviceInfo {
    pub dev_idx: usize,
    pub name: String,
    pub kind: DeviceKind,
    pub vid: u16,
    pub pid: u16,
    pub num_lights: usize,
}

#[derive(Debug, Clone, Serialize)]
pub struct HardwareStatus {
    pub connected: bool,
    pub simulated: bool,
    pub backend: String,
    pub version: String,
    pub devices: Vec<HardwareDeviceInfo>,
    pub total_leds: usize,
    pub keyboard_leds: usize,
    pub chassis_leds: usize,
}

#[cfg(windows)]
mod win_hid {
    use std::collections::HashMap;
    use std::ffi::c_void;
    use std::ptr;
    use windows_sys::core::GUID;
    use windows_sys::Win32::Devices::DeviceAndDriverInstallation::{
        SetupDiDestroyDeviceInfoList, SetupDiEnumDeviceInterfaces, SetupDiGetClassDevsW,
        SetupDiGetDeviceInterfaceDetailW, DIGCF_DEVICEINTERFACE, DIGCF_PRESENT,
        SP_DEVICE_INTERFACE_DATA, SP_DEVICE_INTERFACE_DETAIL_DATA_W,
    };
    use windows_sys::Win32::Devices::HumanInterfaceDevice::{
        HidD_FreePreparsedData, HidD_GetAttributes, HidD_GetFeature, HidD_GetHidGuid,
        HidD_GetPreparsedData, HidD_SetFeature, HidD_SetOutputReport, HidP_GetCaps,
        HIDD_ATTRIBUTES, HIDP_CAPS,
    };
    use windows_sys::Win32::Foundation::{CloseHandle, HANDLE, INVALID_HANDLE_VALUE};
    use windows_sys::Win32::Storage::FileSystem::{
        CreateFileW, FILE_GENERIC_READ, FILE_GENERIC_WRITE, FILE_SHARE_READ, FILE_SHARE_WRITE,
        OPEN_EXISTING,
    };
    use winreg::enums::*;
    use winreg::RegKey;

    pub struct NativeHidDevice {
        handle: HANDLE,
        pub vid: u16,
        pub pid: u16,
        pub api_version: u8, // 4 = AW-ELC (34B Output), 5 = Darfon KB (64B Feature)
        report_len: usize,
        pub name: String,
    }

    // SAFETY: Win32 HID file handles are only mutated by our dedicated HID writer thread
    unsafe impl Send for NativeHidDevice {}

    impl NativeHidDevice {
        fn send(&self, payload: &[u8]) -> bool {
            if self.handle.is_null() || self.handle == INVALID_HANDLE_VALUE {
                return false;
            }
            let mut buf = vec![0u8; self.report_len];
            let n = payload.len().min(self.report_len);
            buf[..n].copy_from_slice(&payload[..n]);
            unsafe {
                if self.api_version == 4 {
                    HidD_SetOutputReport(
                        self.handle,
                        buf.as_ptr() as *const c_void,
                        self.report_len as u32,
                    ) != 0
                } else {
                    HidD_SetFeature(
                        self.handle,
                        buf.as_ptr() as *const c_void,
                        self.report_len as u32,
                    ) != 0
                }
            }
        }

        fn get_v5_status(&self) {
            if self.api_version != 5
                || self.handle.is_null()
                || self.handle == INVALID_HANDLE_VALUE
            {
                return;
            }
            let mut buf = vec![0u8; self.report_len];
            buf[0] = 0xCC;
            buf[1] = 0x93;
            unsafe {
                HidD_SetFeature(
                    self.handle,
                    buf.as_ptr() as *const c_void,
                    self.report_len as u32,
                );
                HidD_GetFeature(
                    self.handle,
                    buf.as_mut_ptr() as *mut c_void,
                    self.report_len as u32,
                );
            }
        }

        pub fn init_hardware(&self, light_ids: &[u8]) {
            if self.api_version == 4 {
                // COMMV4_turnOn: [0x00, 0x03, 0x26, 0x00 (100% bright), 0x00, count, ids...]
                let chunk = &light_ids[..light_ids.len().min(28)];
                let mut pkt = vec![0u8; self.report_len];
                pkt[0] = 0x00;
                pkt[1] = 0x03;
                pkt[2] = 0x26;
                pkt[3] = 0x00;
                pkt[4] = 0x00;
                pkt[5] = chunk.len() as u8;
                for (i, &lid) in chunk.iter().enumerate() {
                    pkt[6 + i] = lid;
                }
                self.send(&pkt);
            } else if self.api_version == 5 {
                // Reset + COMMV5_turnOnSet
                self.send(&[0xCC, 0x94]);
                self.get_v5_status();
                self.send(&[0xCC, 0x83, 0x38, 0x9C, 0xFF]);
            }
        }

        pub fn write_frame(&self, updates: &[(u8, u8, u8, u8)]) {
            if updates.is_empty() {
                return;
            }
            if self.api_version == 4 {
                // APIv4: Reset -> color-grouped COMMV4_setOneColor -> commit & play
                self.send(&[0x00, 0x03, 0x21, 0x00, 0x04, 0xFF, 0xFF]);
                self.send(&[0x00, 0x03, 0x21, 0x00, 0x01, 0xFF, 0xFF]);

                let mut by_rgb: HashMap<(u8, u8, u8), Vec<u8>> = HashMap::new();
                for &(lid, r, g, b) in updates {
                    by_rgb.entry((r, g, b)).or_default().push(lid);
                }
                for ((r, g, b), lids) in by_rgb {
                    for chunk in lids.chunks(26) {
                        let mut pkt = vec![0u8; self.report_len];
                        pkt[0] = 0x00;
                        pkt[1] = 0x03;
                        pkt[2] = 0x27;
                        pkt[3] = r;
                        pkt[4] = g;
                        pkt[5] = b;
                        pkt[6] = 0x00;
                        pkt[7] = chunk.len() as u8;
                        for (i, &lid) in chunk.iter().enumerate() {
                            pkt[8 + i] = lid;
                        }
                        self.send(&pkt);
                    }
                }
                self.send(&[0x00, 0x03, 0x21, 0x00, 0x03, 0xFF, 0xFF]);
            } else if self.api_version == 5 {
                // APIv5: Reset -> 15 LEDs per 64-byte COMMV5_colorSet -> loop + update
                self.send(&[0xCC, 0x94]);
                self.get_v5_status();
                for chunk in updates.chunks(15) {
                    let mut pkt = vec![0u8; self.report_len];
                    pkt[0] = 0xCC;
                    pkt[1] = 0x8C;
                    pkt[2] = 0x02;
                    pkt[3] = 0x00;
                    let mut pos = 4;
                    for &(lid, r, g, b) in chunk {
                        pkt[pos] = lid.wrapping_add(1);
                        pkt[pos + 1] = r;
                        pkt[pos + 2] = g;
                        pkt[pos + 3] = b;
                        pos += 4;
                    }
                    self.send(&pkt);
                }
                self.send(&[0xCC, 0x8C, 0x13]);
                self.send(&[0xCC, 0x8B, 0x01, 0xFF]);
            }
        }
    }

    impl Drop for NativeHidDevice {
        fn drop(&mut self) {
            if !self.handle.is_null() && self.handle != INVALID_HANDLE_VALUE {
                unsafe {
                    CloseHandle(self.handle);
                }
                self.handle = ptr::null_mut();
            }
        }
    }

    pub fn discover_native_hid_devices() -> Vec<NativeHidDevice> {
        let mut found = Vec::new();
        let mut seen_chassis = false;
        let mut seen_keyboard = false;

        unsafe {
            let mut hid_guid = GUID {
                data1: 0,
                data2: 0,
                data3: 0,
                data4: [0; 8],
            };
            HidD_GetHidGuid(&mut hid_guid);

            let dev_info = SetupDiGetClassDevsW(
                &hid_guid,
                ptr::null(),
                ptr::null_mut(),
                DIGCF_PRESENT | DIGCF_DEVICEINTERFACE,
            );
            if dev_info == 0 || dev_info == INVALID_HANDLE_VALUE as isize {
                return found;
            }

            let mut idx: u32 = 0;
            loop {
                let mut if_data: SP_DEVICE_INTERFACE_DATA = std::mem::zeroed();
                if_data.cbSize = std::mem::size_of::<SP_DEVICE_INTERFACE_DATA>() as u32;
                if SetupDiEnumDeviceInterfaces(
                    dev_info,
                    ptr::null(),
                    &hid_guid,
                    idx,
                    &mut if_data,
                ) == 0
                {
                    break;
                }
                idx += 1;

                let mut req: u32 = 0;
                SetupDiGetDeviceInterfaceDetailW(
                    dev_info,
                    &if_data,
                    ptr::null_mut(),
                    0,
                    &mut req,
                    ptr::null_mut(),
                );
                if req == 0 {
                    continue;
                }

                let mut buf = vec![0u8; req as usize];
                let detail = buf.as_mut_ptr() as *mut SP_DEVICE_INTERFACE_DETAIL_DATA_W;
                (*detail).cbSize = std::mem::size_of::<SP_DEVICE_INTERFACE_DETAIL_DATA_W>() as u32;
                if SetupDiGetDeviceInterfaceDetailW(
                    dev_info,
                    &if_data,
                    detail,
                    req,
                    ptr::null_mut(),
                    ptr::null_mut(),
                ) == 0
                {
                    continue;
                }

                // Read UTF-16 device path starting at offset 4 (after cbSize DWORD)
                let path_ptr = buf.as_ptr().add(4) as *const u16;
                let mut len = 0usize;
                while *path_ptr.add(len) != 0 {
                    len += 1;
                }
                let wide_slice = std::slice::from_raw_parts(path_ptr, len);
                let path_str = String::from_utf16_lossy(wide_slice).to_ascii_lowercase();
                if !path_str.contains("vid_187c") && !path_str.contains("vid_0d62") {
                    continue;
                }

                let h = CreateFileW(
                    path_ptr,
                    FILE_GENERIC_READ | FILE_GENERIC_WRITE,
                    FILE_SHARE_READ | FILE_SHARE_WRITE,
                    ptr::null(),
                    OPEN_EXISTING,
                    0,
                    ptr::null_mut(),
                );
                if h.is_null() || h == INVALID_HANDLE_VALUE {
                    continue;
                }

                let mut attrs: HIDD_ATTRIBUTES = std::mem::zeroed();
                attrs.Size = std::mem::size_of::<HIDD_ATTRIBUTES>() as u32;
                if HidD_GetAttributes(h, &mut attrs) == 0 {
                    CloseHandle(h);
                    continue;
                }

                let mut pp: isize = 0;
                if HidD_GetPreparsedData(h, &mut pp) == 0 {
                    CloseHandle(h);
                    continue;
                }
                let mut caps: HIDP_CAPS = std::mem::zeroed();
                HidP_GetCaps(pp, &mut caps);
                HidD_FreePreparsedData(pp);

                if attrs.VendorID == 0x187C && caps.OutputReportByteLength == 34 && !seen_chassis {
                    seen_chassis = true;
                    found.push(NativeHidDevice {
                        handle: h,
                        vid: attrs.VendorID,
                        pid: attrs.ProductID,
                        api_version: 4,
                        report_len: 34,
                        name: format!(
                            "Alienware AW-ELC (HID {:04X}:{:04X})",
                            attrs.VendorID, attrs.ProductID
                        ),
                    });
                } else if attrs.VendorID == 0x0D62
                    && caps.FeatureReportByteLength == 64
                    && !seen_keyboard
                {
                    seen_keyboard = true;
                    found.push(NativeHidDevice {
                        handle: h,
                        vid: attrs.VendorID,
                        pid: attrs.ProductID,
                        api_version: 5,
                        report_len: 64,
                        name: format!(
                            "Alienware Per-Key Keyboard (HID {:04X}:{:04X})",
                            attrs.VendorID, attrs.ProductID
                        ),
                    });
                } else {
                    CloseHandle(h);
                }
            }

            SetupDiDestroyDeviceInfoList(dev_info);
        }

        found.sort_by_key(|d| d.api_version);
        found
    }

    pub fn read_optional_registry_chassis_ids(pid: u16) -> Vec<(u8, String)> {
        let mut items: Vec<(u8, String)> = Vec::new();
        let hkcu = RegKey::predef(HKEY_CURRENT_USER);
        if let Ok(root) = hkcu.open_subkey_with_flags(r"Software\Alienfx_SDK", KEY_READ) {
            for sub_name in root.enum_keys().flatten() {
                if let Some(rest) = sub_name.strip_prefix("Light") {
                    if let Some((dev_part, lid_part)) = rest.split_once('-') {
                        if let (Ok(dev_val), Ok(lid_val)) =
                            (dev_part.parse::<u32>(), lid_part.parse::<u8>())
                        {
                            if (dev_val & 0xFFFF) as u16 == pid {
                                let lname = root
                                    .open_subkey_with_flags(&sub_name, KEY_READ)
                                    .ok()
                                    .and_then(|s| s.get_value::<String, _>("Name").ok())
                                    .filter(|s| !s.is_empty())
                                    .unwrap_or_else(|| format!("Chassis #{}", items.len() + 1));
                                items.push((lid_val, lname));
                            }
                        }
                    }
                }
            }
        }
        if items.is_empty() {
            crate::led_map::X16_R2_CHASSIS_LEDS
                .iter()
                .map(|&(id, name)| (id, name.to_string()))
                .collect()
        } else {
            items
        }
    }
}

type PendingMap = HashMap<usize, HashMap<u8, [u8; 3]>>;

pub struct HidDriver {
    pub status: HardwareStatus,
    pub leds: Vec<LedInfo>,
    last_sent: Mutex<Vec<Option<[u8; 4]>>>,
    pending: Arc<(Mutex<PendingMap>, Condvar)>,
    stop_flag: Arc<AtomicBool>,
    writer_handle: Option<JoinHandle<()>>,
}

impl HidDriver {
    pub fn initialize(force_simulate: bool) -> Self {
        let mut devices_info = Vec::new();
        let mut leds = Vec::new();
        let pending = Arc::new((Mutex::new(PendingMap::new()), Condvar::new()));
        let stop_flag = Arc::new(AtomicBool::new(false));

        #[cfg(windows)]
        let mut hid_map: HashMap<usize, win_hid::NativeHidDevice> = HashMap::new();

        #[cfg(windows)]
        if !force_simulate {
            let discovered = win_hid::discover_native_hid_devices();
            if !discovered.is_empty() {
                let mut has_kb = false;
                let mut has_ch = false;

                for (d_idx, hdev) in discovered.into_iter().enumerate() {
                    if hdev.api_version == 4 {
                        has_ch = true;
                        let ch_list = win_hid::read_optional_registry_chassis_ids(hdev.pid);
                        let ids: Vec<u8> = ch_list.iter().map(|&(id, _)| id).collect();
                        hdev.init_hardware(&ids);
                        let built = build_chassis_leds(leds.len(), d_idx, &ch_list);
                        devices_info.push(HardwareDeviceInfo {
                            dev_idx: d_idx,
                            name: hdev.name.clone(),
                            kind: DeviceKind::Chassis,
                            vid: hdev.vid,
                            pid: hdev.pid,
                            num_lights: built.len(),
                        });
                        leds.extend(built);
                    } else if hdev.api_version == 5 {
                        has_kb = true;
                        let built = build_keyboard_leds(leds.len(), d_idx);
                        let ids: Vec<u8> = built.iter().map(|l| l.hardware_id).collect();
                        hdev.init_hardware(&ids);
                        devices_info.push(HardwareDeviceInfo {
                            dev_idx: d_idx,
                            name: hdev.name.clone(),
                            kind: DeviceKind::Keyboard,
                            vid: hdev.vid,
                            pid: hdev.pid,
                            num_lights: built.len(),
                        });
                        leds.extend(built);
                    }
                    hid_map.insert(d_idx, hdev);
                }

                let mut parts = Vec::new();
                if has_kb {
                    parts.push("KB APIv5");
                }
                if has_ch {
                    parts.push("ELC APIv4");
                }

                let kb_count = leds
                    .iter()
                    .filter(|l| l.device_kind == DeviceKind::Keyboard)
                    .count();
                let ch_count = leds
                    .iter()
                    .filter(|l| l.device_kind == DeviceKind::Chassis)
                    .count();

                let status = HardwareStatus {
                    connected: true,
                    simulated: false,
                    backend: "Native Rust USB HID".to_string(),
                    version: format!("Standalone Native HID ({})", parts.join(" + ")),
                    devices: devices_info,
                    total_leds: leds.len(),
                    keyboard_leds: kb_count,
                    chassis_leds: ch_count,
                };

                let pending_clone = Arc::clone(&pending);
                let stop_clone = Arc::clone(&stop_flag);
                let handle = thread::Builder::new()
                    .name("aliensync-hid-writer".to_string())
                    .spawn(move || {
                        let (lock, cvar) = &*pending_clone;
                        while !stop_clone.load(Ordering::Relaxed) {
                            let batch = {
                                let mut guard = lock.lock().unwrap();
                                if guard.is_empty() {
                                    let (g, _) = cvar
                                        .wait_timeout(guard, Duration::from_millis(100))
                                        .unwrap();
                                    guard = g;
                                }
                                if stop_clone.load(Ordering::Relaxed) {
                                    break;
                                }
                                std::mem::take(&mut *guard)
                            };
                            for (dev_idx, led_map) in batch {
                                if let Some(hdev) = hid_map.get(&dev_idx) {
                                    let updates: Vec<(u8, u8, u8, u8)> = led_map
                                        .into_iter()
                                        .map(|(hw_id, [r, g, b])| (hw_id, r, g, b))
                                        .collect();
                                    hdev.write_frame(&updates);
                                }
                            }
                        }
                    })
                    .ok();

                let n = leds.len();
                return Self {
                    status,
                    leds,
                    last_sent: Mutex::new(vec![None; n]),
                    pending,
                    stop_flag,
                    writer_handle: handle,
                };
            }
        }

        // Simulation / Preview fallback (full 98-LED Alienware x16 R2 map)
        let _ = force_simulate;
        let ch_list: Vec<(u8, String)> = X16_R2_CHASSIS_LEDS
            .iter()
            .map(|&(id, name)| (id, name.to_string()))
            .collect();
        let ch_leds = build_chassis_leds(0, 0, &ch_list);
        let kb_leds = build_keyboard_leds(ch_leds.len(), 1);
        devices_info.push(HardwareDeviceInfo {
            dev_idx: 0,
            name: "Simulated Alienware AW-ELC".to_string(),
            kind: DeviceKind::Chassis,
            vid: 0x187C,
            pid: 0x0551,
            num_lights: ch_leds.len(),
        });
        devices_info.push(HardwareDeviceInfo {
            dev_idx: 1,
            name: "Simulated Alienware Per-Key Keyboard".to_string(),
            kind: DeviceKind::Keyboard,
            vid: 0x0D62,
            pid: 0x1ABC,
            num_lights: kb_leds.len(),
        });
        let ch_count = ch_leds.len();
        let kb_count = kb_leds.len();
        leds.extend(ch_leds);
        leds.extend(kb_leds);
        let total = leds.len();

        Self {
            status: HardwareStatus {
                connected: false,
                simulated: true,
                backend: "Simulated".to_string(),
                version: "Standalone Preview (No x16 R2 HID Detected)".to_string(),
                devices: devices_info,
                total_leds: total,
                keyboard_leds: kb_count,
                chassis_leds: ch_count,
            },
            leds,
            last_sent: Mutex::new(vec![None; total]),
            pending,
            stop_flag,
            writer_handle: None,
        }
    }

    /// Push a full RGB frame to USB HID hardware with delta diffing and perceptual gamma^2 scaling.
    pub fn set_frame(&self, frame: &[[u8; 3]], brightness_pct: u8, force: bool) -> usize {
        if !self.status.connected {
            return frame.len();
        }
        let br = ((brightness_pct.min(100) as u32 * 255 + 50) / 100) as u8;
        let br_u32 = br as u32;
        let mut dev_batches: PendingMap = HashMap::new();
        let mut changed = 0usize;

        {
            let mut last = self.last_sent.lock().unwrap();
            for (idx, &[r, g, b]) in frame.iter().enumerate() {
                if idx >= self.leds.len() {
                    break;
                }
                let packed = [r, g, b, br];
                if !force && last[idx] == Some(packed) {
                    continue;
                }
                last[idx] = Some(packed);
                let led = &self.leds[idx];
                // Perceptual gamma^2 + brightness scaling (identical to AlienSync v1 / LightFX)
                let hr = ((r as u32 * r as u32 * br_u32) / 65025) as u8;
                let hg = ((g as u32 * g as u32 * br_u32) / 65025) as u8;
                let hb = ((b as u32 * b as u32 * br_u32) / 65025) as u8;
                dev_batches
                    .entry(led.dev_idx)
                    .or_default()
                    .insert(led.hardware_id, [hr, hg, hb]);
                changed += 1;
            }
        }

        if changed > 0 {
            let (lock, cvar) = &*self.pending;
            let mut guard = lock.lock().unwrap();
            for (dev_idx, updates) in dev_batches {
                guard.entry(dev_idx).or_default().extend(updates);
            }
            cvar.notify_one();
        }
        changed
    }

    pub fn unique_device_kinds(&self) -> HashSet<String> {
        self.status
            .devices
            .iter()
            .map(|d| format!("{:?}", d.kind))
            .collect()
    }
}

impl Drop for HidDriver {
    fn drop(&mut self) {
        self.stop_flag.store(true, Ordering::Relaxed);
        let (_, cvar) = &*self.pending;
        cvar.notify_all();
        if let Some(handle) = self.writer_handle.take() {
            let _ = handle.join();
        }
    }
}
