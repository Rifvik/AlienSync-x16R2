use crate::led_map::{DeviceKind, LedInfo};
use serde::Serialize;
use std::collections::HashMap;
use std::f32::consts::TAU;

const GRID_ORIGIN_COL: i32 = 3;
const GRID_ORIGIN_ROW: i32 = 1;
const ART_W: i32 = 16;
const ART_H: i32 = 6;

#[derive(Debug, Clone, Serialize)]
pub struct EmojiMeta {
    pub key: String,
    pub label: String,
    pub anim_kind: String,
}

pub struct EmojiSpec {
    pub key: &'static str,
    pub label: &'static str,
    pub grid: [&'static str; 6],
    pub palette: &'static [(char, [u8; 3])],
    pub chassis_rgb: [u8; 3],
    pub bg_tint: [u8; 3],
    pub anim_kind: &'static str,
}

pub const EMOJI_LIST: &[EmojiSpec] = &[
    EmojiSpec {
        key: "heart",
        label: "Red Heart (Beating)",
        grid: [
            "....RR...RR.....",
            "...RHHWRRHHR....",
            "...RRRRRRRRR....",
            "....RRRRRRR.....",
            ".....RRRRR......",
            ".......R........",
        ],
        palette: &[
            ('R', [255, 10, 28]),
            ('H', [255, 70, 95]),
            ('W', [255, 175, 190]),
        ],
        chassis_rgb: [255, 12, 32],
        bg_tint: [38, 4, 12],
        anim_kind: "heartbeat",
    },
    EmojiSpec {
        key: "alien",
        label: "Alienware Head",
        grid: [
            ".....CCCCCC.....",
            "...CCCCCCCCCC...",
            "...C.ECCCCE.C...",
            "....CCEEEECC....",
            ".....CCCCCC.....",
            "......CCCC......",
        ],
        palette: &[('C', [0, 235, 255]), ('E', [15, 255, 110])],
        chassis_rgb: [0, 235, 255],
        bg_tint: [6, 22, 38],
        anim_kind: "alien_glow",
    },
    EmojiSpec {
        key: "smiley",
        label: "Happy Smiley",
        grid: [
            "....YYYYYYYY....",
            "...YYEYYYYEYY...",
            "...YYYYYYYYYY...",
            "...YYSYYYYYSY...",
            "....YYSSSSYY....",
            ".....YYYYYY.....",
        ],
        palette: &[
            ('Y', [255, 200, 0]),
            ('E', [20, 40, 255]),
            ('S', [255, 70, 20]),
        ],
        chassis_rgb: [255, 190, 0],
        bg_tint: [28, 20, 4],
        anim_kind: "blink",
    },
    EmojiSpec {
        key: "fire",
        label: "Flickering Fire",
        grid: [
            ".......R........",
            "......ROR.......",
            ".....ROOOR......",
            "....ROYYOOR.....",
            "...ROYYYYOOR....",
            "....RROOORR.....",
        ],
        palette: &[
            ('R', [255, 30, 0]),
            ('O', [255, 115, 0]),
            ('Y', [255, 235, 40]),
        ],
        chassis_rgb: [255, 85, 0],
        bg_tint: [38, 10, 0],
        anim_kind: "flicker",
    },
    EmojiSpec {
        key: "star",
        label: "Golden Star",
        grid: [
            ".......Y........",
            "......YYY.......",
            "..YYYYYWWYYYY...",
            "....YYYYYYY.....",
            "...YYY...YYY....",
            "..YY.......YY...",
        ],
        palette: &[('Y', [255, 205, 0]), ('W', [255, 255, 190])],
        chassis_rgb: [255, 210, 20],
        bg_tint: [14, 14, 42],
        anim_kind: "twinkle",
    },
    EmojiSpec {
        key: "bolt",
        label: "Lightning Bolt",
        grid: [
            "........YYY.....",
            ".......YYY......",
            ".....YYYYYY.....",
            "......YYYYY.....",
            ".....YYY........",
            "....YY..........",
        ],
        palette: &[('Y', [255, 235, 20])],
        chassis_rgb: [255, 230, 30],
        bg_tint: [10, 18, 45],
        anim_kind: "surge",
    },
    EmojiSpec {
        key: "crown",
        label: "Royal Crown",
        grid: [
            "..Y....Y....Y...",
            "..YY..YYY..YY...",
            "..YYYYYYYYYYY...",
            "..YRYBYYYGYRY...",
            "..YYYYYYYYYYY...",
            "...GGGGGGGGG....",
        ],
        palette: &[
            ('Y', [255, 195, 0]),
            ('G', [255, 145, 0]),
            ('R', [255, 20, 60]),
            ('B', [0, 215, 255]),
        ],
        chassis_rgb: [255, 185, 0],
        bg_tint: [28, 12, 38],
        anim_kind: "shimmer",
    },
    EmojiSpec {
        key: "ghost",
        label: "Arcade Ghost",
        grid: [
            ".....CCCCCC.....",
            "....CCCCCCCC....",
            "...CCWCCWCCCC...",
            "...CCBCCBCCCC...",
            "...CCCCCCCCCC...",
            "...CC.CC..CC....",
        ],
        palette: &[
            ('C', [0, 225, 255]),
            ('W', [255, 255, 255]),
            ('B', [25, 55, 255]),
        ],
        chassis_rgb: [0, 210, 255],
        bg_tint: [20, 8, 40],
        anim_kind: "float",
    },
    EmojiSpec {
        key: "music",
        label: "Music Note",
        grid: [
            "......PPPPPPP...",
            "......PP...PP...",
            "......PP...PP...",
            "....PPPP..PPP...",
            "...PPPP..PPPP...",
            "....PP.....PP...",
        ],
        palette: &[('P', [255, 35, 180])],
        chassis_rgb: [255, 40, 185],
        bg_tint: [18, 8, 42],
        anim_kind: "pulse",
    },
    EmojiSpec {
        key: "dual_hearts",
        label: "Dual Hearts (Pink + Cyan)",
        grid: [
            ".PP..PP..CC..CC.",
            "PPPPPPPPCCCCCCCC",
            "PPPPPPPPCCCCCCCC",
            ".PPPPPP..CCCCCC.",
            "..PPPP....CCCC..",
            "...PP......CC...",
        ],
        palette: &[('P', [255, 30, 130]), ('C', [0, 225, 255])],
        chassis_rgb: [255, 40, 165],
        bg_tint: [20, 8, 28],
        anim_kind: "heartbeat",
    },
    EmojiSpec {
        key: "rainbow_arc",
        label: "Rainbow Arc",
        grid: [
            "....RRRRRRRR....",
            "..RROOOOOOOORR..",
            ".ROOYYYYYYYYOOR.",
            ".OYGGGGGGGGGGYO.",
            "OYGBBBBBBBBBGBYO",
            "WW.V........V.WW",
        ],
        palette: &[
            ('R', [255, 25, 25]),
            ('O', [255, 125, 0]),
            ('Y', [255, 230, 0]),
            ('G', [20, 240, 70]),
            ('B', [0, 175, 255]),
            ('V', [175, 45, 255]),
            ('W', [220, 240, 255]),
        ],
        chassis_rgb: [0, 210, 255],
        bg_tint: [10, 16, 30],
        anim_kind: "shimmer",
    },
    EmojiSpec {
        key: "gaming",
        label: "Pro Gamer (WASD + Arrows)",
        grid: [
            "PPPPPPPPPPPPPPPP",
            "PPPPPYYYYYYPPPPP",
            "PPWPPPPPPPPPPPPP",
            "PASDPPPPPPPPPPPP",
            "PPPPPPPPPPPPPPAP",
            "PPPPGGGGPPPPAAAP",
        ],
        palette: &[
            ('W', [0, 245, 255]),
            ('A', [255, 25, 65]),
            ('S', [0, 245, 255]),
            ('D', [0, 245, 255]),
            ('Y', [255, 185, 0]),
            ('G', [0, 255, 130]),
            ('P', [48, 18, 95]),
        ],
        chassis_rgb: [0, 235, 255],
        bg_tint: [20, 8, 38],
        anim_kind: "pulse",
    },
];

pub fn list_emojis() -> Vec<EmojiMeta> {
    EMOJI_LIST
        .iter()
        .map(|e| EmojiMeta {
            key: e.key.to_string(),
            label: e.label.to_string(),
            anim_kind: e.anim_kind.to_string(),
        })
        .collect()
}

fn find_emoji(key: &str) -> &'static EmojiSpec {
    EMOJI_LIST
        .iter()
        .find(|e| e.key == key)
        .unwrap_or(&EMOJI_LIST[0])
}

#[inline]
fn clamp_rgb(r: f32, g: f32, b: f32) -> [u8; 3] {
    [
        r.round().clamp(0.0, 255.0) as u8,
        g.round().clamp(0.0, 255.0) as u8,
        b.round().clamp(0.0, 255.0) as u8,
    ]
}

#[inline]
fn apply_lift(rgb: [u8; 3], lift: f32) -> [u8; 3] {
    if (lift - 1.0).abs() < 0.01 {
        return rgb;
    }
    [
        ((rgb[0] as f32 / 255.0).powf(lift) * 255.0).round() as u8,
        ((rgb[1] as f32 / 255.0).powf(lift) * 255.0).round() as u8,
        ((rgb[2] as f32 / 255.0).powf(lift) * 255.0).round() as u8,
    ]
}

#[allow(clippy::too_many_arguments)]
pub fn render_emoji_frame(
    emoji_key: &str,
    leds: &[LedInfo],
    speed: f32,
    animate: bool,
    bg_mode: &str,
    chassis_mode: &str,
    midtone_lift: f32,
    screen_bg_frame: Option<&[[u8; 3]]>,
    now_secs: f32,
) -> Vec<[u8; 3]> {
    let spec = find_emoji(emoji_key);
    let t = now_secs * speed.max(0.25);
    let lift = midtone_lift.clamp(0.45, 1.5);

    let mut global_scale = 1.0f32;
    let mut blink_closed = false;
    let mut surge_flash = 0.0f32;

    if animate {
        match spec.anim_kind {
            "heartbeat" => {
                let cyc = (t * 0.85).rem_euclid(1.0);
                let beat1 = (-((cyc - 0.14) / 0.065).powi(2)).exp();
                let beat2 = 0.72 * (-((cyc - 0.30) / 0.075).powi(2)).exp();
                global_scale = 0.52 + 0.55 * beat1.max(beat2);
            }
            "pulse" => {
                global_scale = 0.65 + 0.35 * (0.5 + 0.5 * (t * 2.8).sin());
            }
            "blink" => {
                let cyc = (t * 0.32).rem_euclid(1.0);
                blink_closed = (0.88..=0.94).contains(&cyc);
            }
            "surge" => {
                let cyc = (t * 0.9).rem_euclid(1.0);
                surge_flash = (-((cyc - 0.2) / 0.05).powi(2)).exp()
                    + 0.6 * (-((cyc - 0.33) / 0.04).powi(2)).exp();
                global_scale = 0.62 + 0.45 * surge_flash.min(1.0);
            }
            "alien_glow" => {
                global_scale = 0.78 + 0.22 * (t * 2.0).sin();
            }
            _ => {}
        }
    }

    let mut out = vec![[0u8; 3]; leds.len()];

    for (idx, led) in leds.iter().enumerate() {
        if led.device_kind == DeviceKind::Chassis {
            if chassis_mode == "off" {
                continue;
            }
            let rgb = if bg_mode == "screen" {
                if let Some(sc_frame) = screen_bg_frame {
                    let sc = sc_frame[idx];
                    clamp_rgb(
                        spec.chassis_rgb[0] as f32 * 0.55 * global_scale + sc[0] as f32 * 0.45,
                        spec.chassis_rgb[1] as f32 * 0.55 * global_scale + sc[1] as f32 * 0.45,
                        spec.chassis_rgb[2] as f32 * 0.55 * global_scale + sc[2] as f32 * 0.45,
                    )
                } else {
                    spec.chassis_rgb
                }
            } else {
                let wave = if animate {
                    0.80 + 0.20 * (t * 2.2 + led.u * TAU).sin()
                } else {
                    1.0
                };
                clamp_rgb(
                    spec.chassis_rgb[0] as f32 * global_scale * wave,
                    spec.chassis_rgb[1] as f32 * global_scale * wave,
                    spec.chassis_rgb[2] as f32 * global_scale * wave,
                )
            };
            out[idx] = apply_lift(rgb, lift);
            continue;
        }

        let mut ch = '.';
        let mut art_c = -1i32;
        let mut art_r = -1i32;
        for &(gc, gr) in &led.grid_cells {
            let ac = gc - GRID_ORIGIN_COL;
            let ar = gr - GRID_ORIGIN_ROW;
            if (0..ART_H).contains(&ar) && (0..ART_W).contains(&ac) {
                let candidate = spec.grid[ar as usize].as_bytes()[ac as usize] as char;
                if candidate != '.' {
                    ch = candidate;
                    art_c = ac;
                    art_r = ar;
                    break;
                }
                art_c = ac;
                art_r = ar;
            }
        }

        if blink_closed && spec.key == "smiley" && ch == 'E' {
            ch = 'Y';
        }

        if let Some(&(_, base_rgb)) = spec.palette.iter().find(|&&(k, _)| k == ch) {
            let mut r = base_rgb[0] as f32;
            let mut g = base_rgb[1] as f32;
            let mut b = base_rgb[2] as f32;
            let mut local_scale = global_scale;

            if animate {
                match spec.anim_kind {
                    "flicker" => {
                        let fl = 0.72 + 0.28 * (t * 9.0 + art_c as f32 * 1.7 - art_r as f32 * 1.3).sin();
                        let fl2 = 0.85 + 0.15 * (t * 14.5 - art_c as f32 * 2.3).cos();
                        local_scale = fl * fl2;
                        if art_r <= 2 {
                            g = (g + 45.0 * (t * 8.0 + art_c as f32).sin().max(0.0)).min(255.0);
                        }
                    }
                    "twinkle" => {
                        local_scale =
                            0.70 + 0.30 * (t * 4.5 + art_c as f32 * 1.1 + art_r as f32 * 1.9).sin();
                    }
                    "shimmer" => {
                        local_scale =
                            0.78 + 0.22 * (t * 3.8 - art_c as f32 * 0.65 + art_r as f32 * 0.4).sin();
                    }
                    "float" => {
                        local_scale = 0.80 + 0.20 * (t * 3.0 + art_r as f32 * 0.8).sin();
                    }
                    "surge" if surge_flash > 0.25 => {
                        r = (r + 90.0 * surge_flash).min(255.0);
                        g = (g + 120.0 * surge_flash).min(255.0);
                        b = (b + 220.0 * surge_flash).min(255.0);
                    }
                    "alien_glow" if ch == 'E' => {
                        local_scale = 0.75 + 0.35 * (t * 4.0).sin();
                    }
                    _ => {}
                }
            }

            let rgb = clamp_rgb(r * local_scale, g * local_scale, b * local_scale);
            out[idx] = apply_lift(rgb, lift);
        } else if bg_mode == "screen" {
            if let Some(sc_frame) = screen_bg_frame {
                let sc = sc_frame[idx];
                out[idx] = [
                    (sc[0] as f32 * 0.52) as u8,
                    (sc[1] as f32 * 0.52) as u8,
                    (sc[2] as f32 * 0.52) as u8,
                ];
            }
        } else if bg_mode == "glow" {
            let aura = if animate {
                0.75 + 0.25 * (t * 1.8 + led.u * 3.0).sin()
            } else {
                1.0
            };
            let rgb = clamp_rgb(
                spec.bg_tint[0] as f32 * aura,
                spec.bg_tint[1] as f32 * aura,
                spec.bg_tint[2] as f32 * aura,
            );
            out[idx] = apply_lift(rgb, lift);
        }
    }

    out
}

pub fn render_custom_led_frame(
    custom_colors: &HashMap<String, [u8; 3]>,
    leds: &[LedInfo],
    chassis_mode: &str,
    midtone_lift: f32,
) -> Vec<[u8; 3]> {
    let lift = midtone_lift.clamp(0.45, 1.5);
    leds.iter()
        .map(|led| {
            if led.device_kind == DeviceKind::Chassis && chassis_mode == "off" {
                return [0, 0, 0];
            }
            match custom_colors.get(&led.storage_key) {
                Some(&rgb) => apply_lift(rgb, lift),
                None => [0, 0, 0],
            }
        })
        .collect()
}

pub fn snapshot_emoji_to_custom(
    emoji_key: &str,
    leds: &[LedInfo],
    bg_mode: &str,
) -> HashMap<String, [u8; 3]> {
    let effective_bg = if bg_mode == "screen" { "dark" } else { bg_mode };
    let frame = render_emoji_frame(emoji_key, leds, 1.0, false, effective_bg, "spatial", 1.0, None, 0.0);
    let mut map = HashMap::new();
    for (i, led) in leds.iter().enumerate() {
        if frame[i] != [0, 0, 0] {
            map.insert(led.storage_key.clone(), frame[i]);
        }
    }
    map
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::led_map::{build_chassis_leds, build_keyboard_leds, X16_R2_CHASSIS_LEDS};

    #[test]
    fn emoji_grids_are_exact_16x6_and_render_nonempty() {
        let ch: Vec<(u8, String)> = X16_R2_CHASSIS_LEDS
            .iter()
            .map(|&(id, n)| (id, n.to_string()))
            .collect();
        let mut leds = build_chassis_leds(0, 0, &ch);
        leds.extend(build_keyboard_leds(leds.len(), 1));

        for spec in EMOJI_LIST {
            for row in spec.grid {
                assert_eq!(row.len(), 16, "Emoji {} row length mismatch", spec.key);
            }
            let frame = render_emoji_frame(spec.key, &leds, 1.0, true, "glow", "spatial", 0.78, None, 0.5);
            assert_eq!(frame.len(), 98);
            assert!(frame.iter().any(|&c| c != [0, 0, 0]));
        }
    }
}
