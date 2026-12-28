use serde::{Deserialize, Serialize};
use std::collections::HashMap;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum DeviceKind {
    Keyboard,
    Chassis,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LedInfo {
    pub index: usize,
    pub dev_idx: usize,
    pub light_idx: usize,
    pub hardware_id: u8,
    pub name: String,
    pub device_kind: DeviceKind,
    pub u: f32,
    pub v: f32,
    pub grid_cells: Vec<(i32, i32)>,
    pub storage_key: String,
}

impl LedInfo {
    pub fn make_storage_key(kind: DeviceKind, hardware_id: u8) -> String {
        match kind {
            DeviceKind::Keyboard => format!("kb:{hardware_id}"),
            DeviceKind::Chassis => format!("ch:{hardware_id}"),
        }
    }
}

pub const X16_R2_CHASSIS_LEDS: &[(u8, &str)] = &[
    (61, "Chassis #1"),
    (62, "Chassis #2"),
    (63, "Chassis #3"),
    (64, "Chassis #4"),
    (65, "Chassis #5"),
    (66, "Chassis #6"),
    (67, "Chassis #7"),
    (68, "Chassis #8"),
    (69, "Chassis #9"),
    (70, "Chassis #10"),
];

pub type KeyboardLedSpec = (u8, &'static str, &'static [(i32, i32)]);

pub const X16_R2_KEYBOARD_LEDS: &[KeyboardLedSpec] = &[
    // Row 1: Esc, F1..F12, Home, End, Del
    (0, "Esc", &[(3, 1)]),
    (1, "F1", &[(4, 1)]),
    (2, "F2", &[(5, 1)]),
    (3, "F3", &[(6, 1)]),
    (4, "F4", &[(7, 1)]),
    (5, "F5", &[(8, 1)]),
    (6, "F6", &[(9, 1)]),
    (7, "F7", &[(10, 1)]),
    (8, "F8", &[(11, 1)]),
    (9, "F9", &[(12, 1)]),
    (10, "F10", &[(13, 1)]),
    (11, "F11", &[(14, 1)]),
    (12, "F12", &[(15, 1)]),
    (13, "Home", &[(16, 1)]),
    (14, "End", &[(17, 1)]),
    (15, "Del", &[(18, 1)]),
    // Row 2: ~ 1..0 - = Backspace + Media Mute
    (20, "`", &[(3, 2)]),
    (21, "1", &[(4, 2)]),
    (22, "2", &[(5, 2)]),
    (23, "3", &[(6, 2)]),
    (24, "4", &[(7, 2)]),
    (25, "5", &[(8, 2)]),
    (26, "6", &[(9, 2)]),
    (27, "7", &[(10, 2)]),
    (28, "8", &[(11, 2)]),
    (29, "9", &[(12, 2)]),
    (30, "0", &[(13, 2)]),
    (31, "-", &[(14, 2)]),
    (32, "=", &[(15, 2)]),
    (34, "Bksp", &[(16, 2), (17, 2), (18, 2)]),
    (19, "Mute", &[(19, 2)]),
    // Row 3: Tab Q..P [ ] \ + Vol+
    (40, "Tab", &[(3, 3)]),
    (42, "Q", &[(4, 3)]),
    (43, "W", &[(5, 3)]),
    (44, "E", &[(6, 3)]),
    (45, "R", &[(7, 3)]),
    (46, "T", &[(8, 3)]),
    (47, "Y", &[(9, 3)]),
    (48, "U", &[(10, 3)]),
    (49, "I", &[(11, 3)]),
    (50, "O", &[(12, 3)]),
    (51, "P", &[(13, 3)]),
    (52, "[", &[(14, 3)]),
    (53, "]", &[(15, 3)]),
    (54, "\\", &[(16, 3)]),
    (55, "\\", &[(16, 3), (17, 3), (18, 3)]),
    (16, "Vol+", &[(19, 3)]),
    // Row 4: Caps A..L ; ' Enter + Vol-
    (60, "Caps", &[(3, 4)]),
    (62, "A", &[(4, 4)]),
    (63, "S", &[(5, 4)]),
    (64, "D", &[(6, 4)]),
    (65, "F", &[(7, 4)]),
    (66, "G", &[(8, 4)]),
    (67, "H", &[(9, 4)]),
    (68, "J", &[(10, 4)]),
    (69, "K", &[(11, 4)]),
    (70, "L", &[(12, 4)]),
    (71, ";", &[(13, 4)]),
    (72, "'", &[(14, 4)]),
    (74, "Ent", &[(15, 4), (16, 4), (17, 4), (18, 4)]),
    (18, "Vol-", &[(19, 4)]),
    // Row 5: LShift Z..M , . / RShift Up + Mic
    (80, "Shft", &[(3, 5), (4, 5)]),
    (81, "Shft", &[(4, 5)]),
    (83, "Z", &[(5, 5)]),
    (84, "X", &[(6, 5)]),
    (85, "C", &[(7, 5)]),
    (86, "V", &[(8, 5)]),
    (87, "B", &[(9, 5)]),
    (88, "N", &[(10, 5)]),
    (89, "M", &[(11, 5)]),
    (90, ",", &[(12, 5)]),
    (91, ".", &[(13, 5)]),
    (92, "/", &[(14, 5)]),
    (94, "Shft", &[(15, 5), (16, 5)]),
    (114, "Up", &[(17, 5)]),
    (17, "Mic", &[(19, 5)]),
    // Row 6: Ctrl Fn Win Alt Space RAlt Menu RCtrl Left Down Right
    (100, "Ctrl", &[(3, 6)]),
    (101, "Fn", &[(4, 6)]),
    (102, "Win", &[(5, 6)]),
    (104, "Alt", &[(6, 6)]),
    (106, "Spc", &[(7, 6), (8, 6)]),
    (107, "Spc", &[(9, 6), (10, 6)]),
    (111, "RAlt", &[(12, 6)]),
    (109, "Menu", &[(13, 6)]),
    (112, "RCtl", &[(14, 6), (15, 6)]),
    (133, "Left", &[(16, 6)]),
    (134, "Down", &[(17, 6)]),
    (135, "Rght", &[(18, 6)]),
];

/// Win32 Virtual-Key code -> Alienware x16 R2 keyboard hardware_id.
pub fn vk_to_hw_id_map() -> HashMap<u32, u8> {
    HashMap::from([
        // Row 1
        (0x1B, 0),
        (0x70, 1),
        (0x71, 2),
        (0x72, 3),
        (0x73, 4),
        (0x74, 5),
        (0x75, 6),
        (0x76, 7),
        (0x77, 8),
        (0x78, 9),
        (0x79, 10),
        (0x7A, 11),
        (0x7B, 12),
        (0x24, 13),
        (0x23, 14),
        (0x2E, 15),
        // Row 2
        (0xC0, 20),
        (0x31, 21),
        (0x32, 22),
        (0x33, 23),
        (0x34, 24),
        (0x35, 25),
        (0x36, 26),
        (0x37, 27),
        (0x38, 28),
        (0x39, 29),
        (0x30, 30),
        (0xBD, 31),
        (0xBB, 32),
        (0x08, 34),
        // Row 3
        (0x09, 40),
        (0x51, 42),
        (0x57, 43),
        (0x45, 44),
        (0x52, 45),
        (0x54, 46),
        (0x59, 47),
        (0x55, 48),
        (0x49, 49),
        (0x4F, 50),
        (0x50, 51),
        (0xDB, 52),
        (0xDD, 53),
        (0xDC, 55),
        // Row 4
        (0x14, 60),
        (0x41, 62),
        (0x53, 63),
        (0x44, 64),
        (0x46, 65),
        (0x47, 66),
        (0x48, 67),
        (0x4A, 68),
        (0x4B, 69),
        (0x4C, 70),
        (0xBA, 71),
        (0xDE, 72),
        (0x0D, 74),
        // Row 5
        (0xA0, 80),
        (0x10, 80), // Generic VK_SHIFT fallback
        (0x5A, 83),
        (0x58, 84),
        (0x43, 85),
        (0x56, 86),
        (0x42, 87),
        (0x4E, 88),
        (0x4D, 89),
        (0xBC, 90),
        (0xBE, 91),
        (0xBF, 92),
        (0xA1, 94),
        (0x26, 114),
        // Row 6
        (0xA2, 100),
        (0x11, 100), // Generic VK_CONTROL fallback
        (0x5B, 102),
        (0xA4, 104),
        (0x12, 104), // Generic VK_MENU fallback
        (0x20, 106),
        (0xA5, 111),
        (0x5C, 109),
        (0xA3, 112),
        (0x25, 133),
        (0x28, 134),
        (0x27, 135),
    ])
}

pub fn build_chassis_leds(
    start_index: usize,
    dev_idx: usize,
    chassis_list: &[(u8, String)],
) -> Vec<LedInfo> {
    let n = chassis_list.len().max(1);
    chassis_list
        .iter()
        .enumerate()
        .map(|(l_idx, (hw_id, lname))| {
            let u = if n > 1 {
                l_idx as f32 / (n - 1) as f32
            } else {
                0.5
            };
            let v = if l_idx % 2 == 0 { 0.15 } else { 0.85 };
            LedInfo {
                index: start_index + l_idx,
                dev_idx,
                light_idx: l_idx,
                hardware_id: *hw_id,
                name: lname.clone(),
                device_kind: DeviceKind::Chassis,
                u,
                v,
                grid_cells: Vec::new(),
                storage_key: LedInfo::make_storage_key(DeviceKind::Chassis, *hw_id),
            }
        })
        .collect()
}

pub fn build_keyboard_leds(start_index: usize, dev_idx: usize) -> Vec<LedInfo> {
    let mut min_c = i32::MAX;
    let mut max_c = i32::MIN;
    let mut min_r = i32::MAX;
    let mut max_r = i32::MIN;

    for &(_, _, cells) in X16_R2_KEYBOARD_LEDS {
        for &(c, r) in cells {
            min_c = min_c.min(c);
            max_c = max_c.max(c);
            min_r = min_r.min(r);
            max_r = max_r.max(r);
        }
    }
    let span_c = (max_c - min_c).max(1) as f32;
    let span_r = (max_r - min_r).max(1) as f32;

    X16_R2_KEYBOARD_LEDS
        .iter()
        .enumerate()
        .map(|(l_idx, &(hw_id, lname, cells))| {
            let avg_c: f32 =
                cells.iter().map(|&(c, _)| c as f32).sum::<f32>() / cells.len() as f32;
            let avg_r: f32 =
                cells.iter().map(|&(_, r)| r as f32).sum::<f32>() / cells.len() as f32;
            let u = ((avg_c - min_c as f32) / span_c).clamp(0.0, 1.0);
            let v = ((avg_r - min_r as f32) / span_r).clamp(0.0, 1.0);
            LedInfo {
                index: start_index + l_idx,
                dev_idx,
                light_idx: l_idx,
                hardware_id: hw_id,
                name: lname.to_string(),
                device_kind: DeviceKind::Keyboard,
                u,
                v,
                grid_cells: cells.to_vec(),
                storage_key: LedInfo::make_storage_key(DeviceKind::Keyboard, hw_id),
            }
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn x16_r2_led_counts_match_hardware() {
        let ch: Vec<(u8, String)> = X16_R2_CHASSIS_LEDS
            .iter()
            .map(|&(id, name)| (id, name.to_string()))
            .collect();
        let chassis = build_chassis_leds(0, 0, &ch);
        let kb = build_keyboard_leds(chassis.len(), 1);
        assert_eq!(chassis.len(), 10);
        assert_eq!(kb.len(), 88);
        assert_eq!(chassis.len() + kb.len(), 98);
        assert!(kb.iter().all(|l| (0.0..=1.0).contains(&l.u) && (0.0..=1.0).contains(&l.v)));
    }
}
