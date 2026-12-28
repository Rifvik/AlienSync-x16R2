use crate::audio::{AudioSnapshot, NUM_BANDS};
use crate::capture::{boost_vibrance_pixel, extract_vivid_color, gaussian_blur_scalar, SmallFrame};
use crate::config::SyncConfig;
use crate::led_map::{vk_to_hw_id_map, DeviceKind, LedInfo};
use crate::telemetry::TelemetrySnapshot;
use rand::{rngs::StdRng, Rng, SeedableRng};
use serde::Serialize;
use std::collections::HashMap;
use std::f32::consts::{PI, TAU};

#[derive(Debug, Clone, Serialize)]
pub struct ModeInfo {
    pub key: &'static str,
    pub label: &'static str,
    pub group: &'static str,
}

pub const ALL_MODES: &[ModeInfo] = &[
    // Screen Sync
    ModeInfo { key: "per_key", label: "Per-Key Spatial (2D Mirror)", group: "Screen Sync" },
    ModeInfo { key: "edge", label: "Edge Ambilight (Cinema)", group: "Screen Sync" },
    ModeInfo { key: "dominant", label: "Vivid Dominant Accent", group: "Screen Sync" },
    ModeInfo { key: "split", label: "Left / Right Split", group: "Screen Sync" },
    ModeInfo { key: "screen_ripple", label: "Screen Motion Ripples", group: "Screen Sync" },
    ModeInfo { key: "screen_wave", label: "Flowing Screen Palette", group: "Screen Sync" },
    // Audio Reactive (NEW in v2!)
    ModeInfo { key: "audio_spectrum", label: "WASAPI Audio Spectrum", group: "Audio Reactive" },
    ModeInfo { key: "audio_pulse", label: "WASAPI Beat Shockwave", group: "Audio Reactive" },
    // Hardware Telemetry (NEW in v2!)
    ModeInfo { key: "thermal_guard", label: "Thermal & Load Guard", group: "Telemetry" },
    // Emoji & Custom
    ModeInfo { key: "emoji", label: "Animated Pixel Emoji", group: "Creative" },
    ModeInfo { key: "custom", label: "Custom Per-LED Paint", group: "Creative" },
    // Reactive
    ModeInfo { key: "ripple_keys", label: "Smooth Typing Ripple", group: "Reactive" },
    ModeInfo { key: "ripple_auto", label: "Raindrop Ripples", group: "Reactive" },
    ModeInfo { key: "reactive_fade", label: "Reactive Ember Trail", group: "Reactive" },
    // Ambient
    ModeInfo { key: "aurora", label: "Aurora Borealis", group: "Ambient" },
    ModeInfo { key: "rainbow_wave", label: "Smooth Rainbow Wave", group: "Ambient" },
    ModeInfo { key: "cyber_pulse", label: "Alienware Cyber Plasma", group: "Ambient" },
    ModeInfo { key: "starlight", label: "Starlight Twinkle", group: "Ambient" },
    ModeInfo { key: "breathing", label: "Smooth Breathing Glow", group: "Ambient" },
];

pub fn is_screen_mode(mode: &str) -> bool {
    matches!(
        mode,
        "per_key" | "edge" | "dominant" | "split" | "screen_ripple" | "screen_wave"
    )
}

pub fn hsv_to_rgb(h: f32, s: f32, v: f32) -> [f32; 3] {
    let h = h.rem_euclid(1.0);
    let sector = (h * 6.0).floor() as i32;
    let f = h * 6.0 - sector as f32;
    let p = v * (1.0 - s);
    let q = v * (1.0 - f * s);
    let t = v * (1.0 - (1.0 - f) * s);
    let (r, g, b) = match sector.rem_euclid(6) {
        0 => (v, t, p),
        1 => (q, v, p),
        2 => (p, v, t),
        3 => (p, q, v),
        4 => (t, p, v),
        _ => (v, p, q),
    };
    [r * 255.0, g * 255.0, b * 255.0]
}

#[derive(Clone)]
struct RippleWave {
    origin_u: f32,
    origin_v: f32,
    born_t: f32,
    color: [f32; 3],
    speed: f32,
    width: f32,
    max_age: f32,
    intensity: f32,
}

pub struct EffectsEngine {
    leds: Vec<LedInfo>,
    vk_map: HashMap<u32, (f32, f32, usize)>,
    ripples: Vec<RippleWave>,
    hue_cursor: f32,
    next_auto_drop_t: f32,
    key_heat: Vec<f32>,
    key_color: Vec<[f32; 3]>,
    star_phase: Vec<f32>,
    star_freq: Vec<f32>,
    star_hue: Vec<f32>,
    prev_screen_f: Option<Vec<[f32; 3]>>,
    last_screen_ripple_t: f32,
    anim_ema: Option<Vec<[f32; 3]>>,
    last_t: f32,
    rng: StdRng,
}

impl EffectsEngine {
    const ASPECT_X: f32 = 2.65;
    const MAX_RIPPLES: usize = 20;

    pub fn new(leds: Vec<LedInfo>) -> Self {
        let n = leds.len();
        let mut hw_to_idx: HashMap<u8, usize> = HashMap::new();
        for (idx, led) in leds.iter().enumerate() {
            if led.device_kind == DeviceKind::Keyboard {
                hw_to_idx.insert(led.hardware_id, idx);
            }
        }

        let mut vk_map = HashMap::new();
        for (vk, hw_id) in vk_to_hw_id_map() {
            if let Some(&li) = hw_to_idx.get(&hw_id) {
                if vk == 0x20 {
                    if let Some(&li2) = hw_to_idx.get(&107) {
                        let su = 0.5 * (leds[li].u + leds[li2].u);
                        let sv = 0.5 * (leds[li].v + leds[li2].v);
                        vk_map.insert(vk, (su, sv, li));
                        continue;
                    }
                }
                vk_map.insert(vk, (leds[li].u, leds[li].v, li));
            }
        }

        let mut rng = StdRng::seed_from_u64(42);
        let star_phase = (0..n).map(|_| rng.gen_range(0.0..TAU)).collect();
        let star_freq = (0..n).map(|_| rng.gen_range(0.55..1.65)).collect();
        let star_hue = (0..n).map(|_| rng.gen_range(0.50..0.85)).collect();

        Self {
            leds,
            vk_map,
            ripples: Vec::with_capacity(Self::MAX_RIPPLES),
            hue_cursor: 0.52,
            next_auto_drop_t: 0.0,
            key_heat: vec![0.0; n],
            key_color: vec![[0.0; 3]; n],
            star_phase,
            star_freq,
            star_hue,
            prev_screen_f: None,
            last_screen_ripple_t: 0.0,
            anim_ema: None,
            last_t: 0.0,
            rng,
        }
    }

    pub fn reset(&mut self) {
        self.ripples.clear();
        self.key_heat.fill(0.0);
        self.anim_ema = None;
        self.prev_screen_f = None;
    }

    fn pick_ripple_color(&mut self, theme: &str, base_rgb: Option<[u8; 3]>) -> [f32; 3] {
        match theme {
            "cyan" => [0.0, 235.0, 255.0],
            "magenta" => [255.0, 40.0, 175.0],
            "fire" => [255.0, 105.0, 15.0],
            "white" => [235.0, 248.0, 255.0],
            "contrast" => {
                if let Some(b) = base_rgb {
                    let mut inv = [
                        255.0 - b[0] as f32,
                        255.0 - b[1] as f32,
                        255.0 - b[2] as f32,
                    ];
                    let mx = inv[0].max(inv[1]).max(inv[2]);
                    if mx > 1.0 {
                        let s = 255.0 / mx;
                        inv[0] *= s;
                        inv[1] *= s;
                        inv[2] *= s;
                    }
                    [
                        (inv[0] * 0.75 + 120.0 * 0.25).clamp(0.0, 255.0),
                        (inv[1] * 0.75 + 225.0 * 0.25).clamp(0.0, 255.0),
                        (inv[2] * 0.75 + 255.0 * 0.25).clamp(0.0, 255.0),
                    ]
                } else {
                    [0.0, 235.0, 255.0]
                }
            }
            _ => {
                let c = hsv_to_rgb(self.hue_cursor, 0.95, 1.0);
                self.hue_cursor = (self.hue_cursor + 0.095).rem_euclid(1.0);
                c
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    pub fn spawn_ripple(
        &mut self,
        origin_u: f32,
        origin_v: f32,
        now_secs: f32,
        color: Option<[f32; 3]>,
        theme: &str,
        speed_mult: f32,
        intensity: f32,
        width: f32,
    ) {
        let col = color.unwrap_or_else(|| self.pick_ripple_color(theme, None));
        let wave = RippleWave {
            origin_u,
            origin_v,
            born_t: now_secs,
            color: col,
            speed: 1.65 * speed_mult.max(0.25),
            width,
            max_age: 1.85 / speed_mult.clamp(0.35, 2.5),
            intensity,
        };
        self.ripples.push(wave);
        if self.ripples.len() > Self::MAX_RIPPLES {
            self.ripples.remove(0);
        }
    }

    pub fn ingest_keypresses(
        &mut self,
        vks: &[u32],
        now_secs: f32,
        spawn_ripples: bool,
        theme: &str,
        speed_mult: f32,
        base_colors: Option<&[[u8; 3]]>,
    ) {
        for &vk in vks {
            if let Some(&(ku, kv, led_idx)) = self.vk_map.get(&vk) {
                let base_c = base_colors.and_then(|arr| arr.get(led_idx).copied());
                let col = self.pick_ripple_color(theme, base_c);
                self.key_heat[led_idx] = 1.0;
                self.key_color[led_idx] = col;
                if spawn_ripples {
                    self.spawn_ripple(ku, kv, now_secs, Some(col), theme, speed_mult, 1.0, 0.26);
                }
            }
        }
    }

    pub fn detect_screen_motion_ripples(
        &mut self,
        small: &SmallFrame,
        now_secs: f32,
        speed_mult: f32,
        theme: &str,
    ) {
        let n = small.rgb.len();
        let curr: Vec<[f32; 3]> = small
            .rgb
            .iter()
            .map(|p| [p[0] as f32, p[1] as f32, p[2] as f32])
            .collect();

        let Some(ref mut prev) = self.prev_screen_f else {
            self.prev_screen_f = Some(curr);
            return;
        };
        if prev.len() != n {
            *prev = curr;
            return;
        }

        let mut diff = vec![0.0f32; n];
        for i in 0..n {
            diff[i] = ((curr[i][0] - prev[i][0]).abs()
                + (curr[i][1] - prev[i][1]).abs()
                + (curr[i][2] - prev[i][2]).abs())
                / 3.0;
            prev[i][0] = prev[i][0] * 0.80 + curr[i][0] * 0.20;
            prev[i][1] = prev[i][1] * 0.80 + curr[i][1] * 0.20;
            prev[i][2] = prev[i][2] * 0.80 + curr[i][2] * 0.20;
        }

        let diff_blur = gaussian_blur_scalar(&diff, small.width, small.height);
        let mut peak_val = 0.0f32;
        let mut peak_idx = 0usize;
        for (i, &v) in diff_blur.iter().enumerate() {
            if v > peak_val {
                peak_val = v;
                peak_idx = i;
            }
        }

        let cooldown = (0.28 / speed_mult.max(0.4)).max(0.14);
        if peak_val > 24.0 && (now_secs - self.last_screen_ripple_t) >= cooldown {
            self.last_screen_ripple_t = now_secs;
            let py = peak_idx / small.width;
            let px = peak_idx % small.width;
            let ou = px as f32 / (small.width - 1).max(1) as f32;
            let ov = py as f32 / (small.height - 1).max(1) as f32;

            let y0 = py.saturating_sub(2);
            let y1 = (py + 3).min(small.height);
            let x0 = px.saturating_sub(2);
            let x1 = (px + 3).min(small.width);
            let mut acc = [0.0f32; 3];
            let mut cnt = 0.0f32;
            for y in y0..y1 {
                for x in x0..x1 {
                    let p = curr[y * small.width + x];
                    acc[0] += p[0];
                    acc[1] += p[1];
                    acc[2] += p[2];
                    cnt += 1.0;
                }
            }
            let patch = [acc[0] / cnt.max(1.0), acc[1] / cnt.max(1.0), acc[2] / cnt.max(1.0)];
            let mx = patch[0].max(patch[1]).max(patch[2]);
            let col = if mx > 10.0 {
                let s = 255.0 / mx;
                let sc = [
                    (patch[0] * s).clamp(0.0, 255.0),
                    (patch[1] * s).clamp(0.0, 255.0),
                    (patch[2] * s).clamp(0.0, 255.0),
                ];
                if theme == "contrast" {
                    sc
                } else {
                    let tc = self.pick_ripple_color(theme, None);
                    [
                        sc[0] * 0.78 + tc[0] * 0.22,
                        sc[1] * 0.78 + tc[1] * 0.22,
                        sc[2] * 0.78 + tc[2] * 0.22,
                    ]
                }
            } else {
                self.pick_ripple_color(theme, None)
            };

            self.spawn_ripple(
                ou,
                ov,
                now_secs,
                Some(col),
                theme,
                speed_mult * 0.9,
                (peak_val / 45.0).min(1.15),
                0.30,
            );
        }
    }

    fn evaluate_ripples(&mut self, now_secs: f32) -> Vec<[f32; 3]> {
        let n = self.leds.len();
        let mut out = vec![[0.0f32; 3]; n];
        if self.ripples.is_empty() {
            return out;
        }

        self.ripples.retain(|w| {
            let age = now_secs - w.born_t;
            age >= 0.0 && age <= w.max_age
        });

        for w in &self.ripples {
            let age = now_secs - w.born_t;
            let progress = age / w.max_age;
            let radius = w.speed * age * (1.0 - 0.18 * progress);
            let attack = (age / 0.04).min(1.0);
            let decay = (1.0 - progress).powf(1.6);
            let env = attack * decay * w.intensity;
            let inv_w = 1.0 / w.width;
            let inv_trail_w = 1.0 / (w.width * 1.55);
            let trail_r = (radius - w.width * 1.15).max(0.0);
            let spark_t = 0.65 * (-age * 7.5).exp();

            for (i, led) in self.leds.iter().enumerate() {
                let dx = (led.u - w.origin_u) * Self::ASPECT_X;
                let dy = led.v - w.origin_v;
                let dist = (dx * dx + dy * dy).sqrt();
                let delta = (dist - radius) * inv_w;
                let ring = (-0.5 * delta * delta).exp();
                let tdelta = (dist - trail_r) * inv_trail_w;
                let trail = 0.35 * (-0.5 * tdelta * tdelta).exp();
                let spark = spark_t * (-0.5 * (dist / 0.22).powi(2)).exp();
                let strength = ((ring + trail + spark) * env).clamp(0.0, 1.35);
                out[i][0] += strength * w.color[0];
                out[i][1] += strength * w.color[1];
                out[i][2] += strength * w.color[2];
            }
        }
        out
    }

    pub fn render_screen_wave(
        &self,
        small: &SmallFrame,
        now_secs: f32,
        speed: f32,
        vibrance: f32,
        chassis_off: bool,
        midtone_lift: f32,
    ) -> Vec<[u8; 3]> {
        let w = small.width;
        let p0 = extract_vivid_color(small, 0, w / 3);
        let p1 = extract_vivid_color(small, w / 3, 2 * w / 3);
        let p2 = extract_vivid_color(small, 2 * w / 3, w);
        let palette: [[f32; 3]; 3] = [p0, p1, p2].map(|c| {
            let b = boost_vibrance_pixel([c[0] as u8, c[1] as u8, c[2] as u8], vibrance);
            [b[0] as f32, b[1] as f32, b[2] as f32]
        });

        let lift = midtone_lift.clamp(0.45, 1.5);
        self.leds
            .iter()
            .map(|led| {
                if chassis_off && led.device_kind == DeviceKind::Chassis {
                    return [0, 0, 0];
                }
                let phase = (led.u * 1.15 + led.v * 0.45 - now_secs * 0.35 * speed).rem_euclid(1.0)
                    * 3.0;
                let idx0 = (phase.floor() as usize) % 3;
                let idx1 = (idx0 + 1) % 3;
                let frac = phase - phase.floor();
                let t = 0.5 - 0.5 * (frac * PI).cos();
                let r = palette[idx0][0] * (1.0 - t) + palette[idx1][0] * t;
                let g = palette[idx0][1] * (1.0 - t) + palette[idx1][1] * t;
                let b = palette[idx0][2] * (1.0 - t) + palette[idx1][2] * t;
                [
                    ((r / 255.0).clamp(0.0, 1.0).powf(lift) * 255.0).round() as u8,
                    ((g / 255.0).clamp(0.0, 1.0).powf(lift) * 255.0).round() as u8,
                    ((b / 255.0).clamp(0.0, 1.0).powf(lift) * 255.0).round() as u8,
                ]
            })
            .collect()
    }

    pub fn render_audio_mode(
        &mut self,
        cfg: &SyncConfig,
        audio: &AudioSnapshot,
        vks: &[u32],
        now_secs: f32,
    ) -> Vec<[u8; 3]> {
        let sens = cfg.audio_sensitivity.clamp(0.3, 3.0);
        let speed = cfg.effect_speed.clamp(0.25, 2.5);
        let lift = cfg.midtone_lift.clamp(0.45, 1.5);
        let n = self.leds.len();

        if cfg.key_ripple_overlay {
            self.ingest_keypresses(vks, now_secs, true, &cfg.ripple_theme, speed, None);
        }

        // Trigger shockwave ripple from center on musical beat drops!
        if audio.beat && cfg.sync_mode == "audio_pulse" {
            let col = hsv_to_rgb((now_secs * 0.14).rem_euclid(1.0), 0.96, 1.0);
            self.spawn_ripple(
                0.5,
                0.5,
                now_secs,
                Some(col),
                &cfg.ripple_theme,
                speed * 1.15,
                (audio.beat_strength * sens).clamp(0.5, 1.35),
                0.30,
            );
        }

        let mut base = vec![[0.0f32; 3]; n];

        if cfg.sync_mode == "audio_spectrum" {
            for (i, led) in self.leds.iter().enumerate() {
                if led.device_kind == DeviceKind::Chassis {
                    if cfg.chassis_mode == "off" {
                        continue;
                    }
                    // Stadium ring pulses with live sub-bass & rainbow drift
                    let energy = (audio.bass * sens).clamp(0.08, 1.0);
                    let hue = (0.52 + led.u * 0.35 + now_secs * 0.08 * speed).rem_euclid(1.0);
                    let c = hsv_to_rgb(hue, 0.95, energy);
                    base[i] = c;
                    continue;
                }

                // Map keyboard column (cols 3..18) -> 16 FFT bands, bottom-to-top bar height!
                let col_idx = led
                    .grid_cells
                    .first()
                    .map(|&(c, _)| (c - 3).clamp(0, (NUM_BANDS - 1) as i32) as usize)
                    .unwrap_or(((led.u * (NUM_BANDS - 1) as f32).round() as usize).min(NUM_BANDS - 1));
                let row_from_bottom = 1.0 - led.v; // 0.0 at Spacebar -> 1.0 at F-row
                let level = (audio.bands[col_idx] * sens).clamp(0.0, 1.05);

                if row_from_bottom <= level + 0.08 {
                    let frac = ((level + 0.08 - row_from_bottom) / 0.18).clamp(0.0, 1.0);
                    // Classic synthwave gradient: Cyan -> Emerald -> Amber -> Hot Magenta at peak
                    let col = if row_from_bottom < 0.35 {
                        [0.0, 225.0, 255.0]
                    } else if row_from_bottom < 0.65 {
                        [20.0, 245.0, 150.0]
                    } else if row_from_bottom < 0.85 {
                        [255.0, 175.0, 20.0]
                    } else {
                        [255.0, 30.0, 140.0]
                    };
                    base[i] = [col[0] * frac, col[1] * frac, col[2] * frac];
                } else {
                    // Subtle deep cyber floor so keys remain legible in silence
                    let floor = (cfg.dark_floor as f32 / 100.0) * 1.4;
                    base[i] = [10.0 * floor, 22.0 * floor, 48.0 * floor];
                }
            }
        } else {
            // audio_pulse: Full-deck radial bass aura + treble shimmer + beat shockwaves
            let bass_e = (audio.bass * sens).clamp(0.0, 1.0);
            let mid_e = (audio.mid * sens).clamp(0.0, 1.0);
            let treb_e = (audio.treble * sens).clamp(0.0, 1.0);
            for (i, led) in self.leds.iter().enumerate() {
                if led.device_kind == DeviceKind::Chassis && cfg.chassis_mode == "off" {
                    continue;
                }
                let dx = (led.u - 0.5) * Self::ASPECT_X;
                let dy = led.v - 0.5;
                let dist = (dx * dx + dy * dy).sqrt();
                let radial = (1.0 - dist * 0.45).clamp(0.15, 1.0);
                let hue = (0.55 + dist * 0.18 - now_secs * 0.12 * speed).rem_euclid(1.0);
                let c = hsv_to_rgb(hue, 0.92, (0.12 + bass_e * 0.72 * radial + mid_e * 0.25).clamp(0.0, 1.0));
                let sparkle = treb_e * 95.0 * ((now_secs * 9.0 + led.u * 12.0).sin().max(0.0));
                base[i] = [
                    (c[0] + sparkle).min(255.0),
                    (c[1] + sparkle * 0.9).min(255.0),
                    (c[2] + sparkle).min(255.0),
                ];
            }
        }

        let ripple_rgb = self.evaluate_ripples(now_secs);
        self.finalize_frame(&base, &ripple_rgb, cfg.chassis_mode == "off", cfg.smoothing * 0.35, lift)
    }

    pub fn render_thermal_mode(
        &mut self,
        cfg: &SyncConfig,
        tel: &TelemetrySnapshot,
        vks: &[u32],
        now_secs: f32,
    ) -> Vec<[u8; 3]> {
        let speed = cfg.effect_speed.clamp(0.25, 2.5);
        let lift = cfg.midtone_lift.clamp(0.45, 1.5);
        if cfg.key_ripple_overlay {
            self.ingest_keypresses(vks, now_secs, true, &cfg.ripple_theme, speed, None);
        }

        let temp = match cfg.thermal_source.as_str() {
            "gpu" => tel.gpu_temp_c.or(tel.cpu_temp_c).unwrap_or(45.0),
            "cpu" => tel.cpu_temp_c.or(tel.gpu_temp_c).unwrap_or(45.0),
            _ => match (tel.gpu_temp_c, tel.cpu_temp_c) {
                (Some(g), Some(c)) => g.max(c),
                (Some(g), None) => g,
                (None, Some(c)) => c,
                (None, None) => 40.0 + tel.cpu_usage_pct * 0.45,
            },
        };

        let cool = cfg.thermal_cool_c.min(cfg.thermal_hot_c - 5.0);
        let hot = cfg.thermal_hot_c.max(cool + 5.0);
        let t_norm = ((temp - cool) / (hot - cool)).clamp(0.0, 1.0);
        let load = tel
            .gpu_usage_pct
            .unwrap_or(tel.cpu_usage_pct)
            .clamp(0.0, 100.0)
            / 100.0;

        // Smooth thermal color ramp: Ice Cyan (0.0) -> Emerald (0.35) -> Amber (0.7) -> Alert Red (1.0)
        let thermal_col = |x: f32| -> [f32; 3] {
            if x < 0.35 {
                let f = x / 0.35;
                [0.0, 215.0 + 35.0 * f, 255.0 * (1.0 - f) + 120.0 * f]
            } else if x < 0.70 {
                let f = (x - 0.35) / 0.35;
                [255.0 * f, 250.0 - 75.0 * f, 120.0 * (1.0 - f)]
            } else {
                let f = (x - 0.70) / 0.30;
                [255.0, 175.0 * (1.0 - f) + 18.0 * f, 24.0 * f]
            }
        };

        let main_col = thermal_col(t_norm);
        let pulse_rate = 1.2 + load * 3.5 + if t_norm > 0.88 { 4.0 } else { 0.0 };
        let pulse = 0.78 + 0.22 * (now_secs * pulse_rate * speed).sin();

        let mut base = vec![[0.0f32; 3]; self.leds.len()];
        for (i, led) in self.leds.iter().enumerate() {
            if led.device_kind == DeviceKind::Chassis {
                if cfg.chassis_mode == "off" {
                    continue;
                }
                let wave = 0.80 + 0.20 * (now_secs * pulse_rate - led.u * TAU).sin();
                base[i] = [
                    main_col[0] * wave,
                    main_col[1] * wave,
                    main_col[2] * wave,
                ];
                continue;
            }

            // Top F-row acts as a live linear temperature bar gauge (Esc..Del)
            let is_top_row = led.grid_cells.iter().any(|&(_, r)| r == 1);
            if is_top_row {
                if led.u <= t_norm + 0.04 {
                    let c = thermal_col(led.u);
                    base[i] = c;
                } else {
                    base[i] = [14.0, 20.0, 32.0];
                }
            } else {
                let wave = 0.85 + 0.15 * (led.u * PI - now_secs * 1.4).sin();
                base[i] = [
                    main_col[0] * pulse * wave * 0.85,
                    main_col[1] * pulse * wave * 0.85,
                    main_col[2] * pulse * wave * 0.85,
                ];
            }
        }

        let ripple_rgb = self.evaluate_ripples(now_secs);
        self.finalize_frame(&base, &ripple_rgb, cfg.chassis_mode == "off", cfg.smoothing * 0.5, lift)
    }

    pub fn render_standalone_mode(
        &mut self,
        cfg: &SyncConfig,
        vks: &[u32],
        now_secs: f32,
    ) -> Vec<[u8; 3]> {
        let dt = (now_secs - self.last_t).clamp(0.001, 0.1);
        self.last_t = now_secs;

        let speed = cfg.effect_speed.clamp(0.25, 2.5);
        let want_key_ripples =
            cfg.key_ripple_overlay || matches!(cfg.sync_mode.as_str(), "ripple_keys" | "ripple_auto");
        self.ingest_keypresses(vks, now_secs, want_key_ripples, &cfg.ripple_theme, speed, None);

        let decay = 1.6 * speed.max(0.25);
        for h in &mut self.key_heat {
            *h = (*h - dt * decay).max(0.0);
        }

        let n = self.leds.len();
        let mut base = vec![[0.0f32; 3]; n];

        match cfg.sync_mode.as_str() {
            "ripple_keys" => {
                let pulse = 0.55 + 0.45 * (now_secs * 0.8 * speed).sin();
                let fs = ((cfg.dark_floor as f32 / 100.0) * 1.6).max(0.06);
                base.fill([20.0 * fs * pulse, 65.0 * fs * pulse, 115.0 * fs * (0.7 + 0.3 * pulse)]);
            }
            "ripple_auto" => {
                for (i, led) in self.leds.iter().enumerate() {
                    let wb = 0.5 + 0.5 * (led.u * 3.0 + now_secs * 0.7 * speed).sin();
                    base[i] = [8.0 + 10.0 * wb, 22.0 + 20.0 * wb, 48.0 + 30.0 * (1.0 - wb)];
                }
                if now_secs >= self.next_auto_drop_t {
                    let interval = self.rng.gen_range(0.38..0.85) / speed.max(0.3);
                    self.next_auto_drop_t = now_secs + interval;
                    let ou = self.rng.gen_range(0.05..0.95);
                    let ov = self.rng.gen_range(0.05..0.95);
                    self.spawn_ripple(
                        ou,
                        ov,
                        now_secs,
                        None,
                        &cfg.ripple_theme,
                        speed * 0.85,
                        0.95,
                        0.28,
                    );
                }
            }
            "reactive_fade" => {
                let mut hot_idx = 0usize;
                let mut hot_val = 0.0f32;
                for i in 0..n {
                    base[i] = [10.0, 14.0, 26.0];
                    let heat = self.key_heat[i];
                    if heat > hot_val {
                        hot_val = heat;
                        hot_idx = i;
                    }
                    if heat > 0.001 {
                        let e = heat.powf(1.4);
                        base[i][0] += e * self.key_color[i][0];
                        base[i][1] += e * self.key_color[i][1];
                        base[i][2] += e * self.key_color[i][2];
                    }
                }
                if hot_val > 0.05 {
                    let hc = self.key_color[hot_idx];
                    for (i, led) in self.leds.iter().enumerate() {
                        if led.device_kind == DeviceKind::Chassis {
                            base[i][0] += hc[0] * hot_val * 0.85;
                            base[i][1] += hc[1] * hot_val * 0.85;
                            base[i][2] += hc[2] * hot_val * 0.85;
                        }
                    }
                }
            }
            "aurora" => {
                let t = now_secs * 0.55 * speed;
                for (i, led) in self.leds.iter().enumerate() {
                    let w1 = (led.u * 4.2 + led.v * 1.4 - t).sin();
                    let w2 = (led.u * 2.4 - led.v * 2.6 + t * 0.73).sin();
                    let w3 = ((led.u + led.v) * 3.1 + t * 0.45).cos();
                    let m = (0.5 + 0.25 * w1 + 0.15 * w2 + 0.10 * w3).clamp(0.0, 1.0);
                    let mut c = if m < 0.5 {
                        let f = m * 2.0;
                        [0.0, 245.0 * (1.0 - f) + 210.0 * f, 130.0 * (1.0 - f) + 255.0 * f]
                    } else {
                        let f = (m - 0.5) * 2.0;
                        [170.0 * f, 210.0 * (1.0 - f) + 35.0 * f, 255.0]
                    };
                    let shimmer = 0.78 + 0.22 * (led.u * 6.0 - t * 1.6 + led.v * 2.0).sin();
                    c[0] *= shimmer;
                    c[1] *= shimmer;
                    c[2] *= shimmer;
                    base[i] = c;
                }
            }
            "rainbow_wave" => {
                let t = now_secs * 0.22 * speed;
                for (i, led) in self.leds.iter().enumerate() {
                    let hue = (led.u * 0.85 + led.v * 0.22 - t).rem_euclid(1.0);
                    base[i] = hsv_to_rgb(hue, 0.96, 1.0);
                }
            }
            "cyber_pulse" => {
                let t = now_secs * 1.15 * speed;
                let cx1 = 0.5 + 0.35 * (t * 0.55).sin();
                let cy1 = 0.5 + 0.30 * (t * 0.42).cos();
                let cx2 = 0.5 - 0.35 * (t * 0.48).cos();
                let cy2 = 0.5 - 0.30 * (t * 0.62).sin();
                for (i, led) in self.leds.iter().enumerate() {
                    let r1 = (((led.u - cx1) * Self::ASPECT_X).powi(2) + (led.v - cy1).powi(2)).sqrt();
                    let r2 = (((led.u - cx2) * Self::ASPECT_X).powi(2) + (led.v - cy2).powi(2)).sqrt();
                    let vp = (0.5 + 0.25 * (r1 * 4.2 - t * 2.1).sin() + 0.25 * (r2 * 3.8 - t * 1.7).cos())
                        .clamp(0.0, 1.0);
                    base[i] = if vp < 0.5 {
                        let f = vp * 2.0;
                        [25.0 + 230.0 * f, 15.0 + 25.0 * f, 120.0 + 95.0 * f]
                    } else {
                        let f = (vp - 0.5) * 2.0;
                        [255.0 * (1.0 - f), 40.0 + 205.0 * f, 215.0 + 40.0 * f]
                    };
                }
            }
            "starlight" => {
                let t = now_secs * 1.4 * speed;
                for i in 0..n {
                    let mut c = [10.0, 16.0, 42.0];
                    let tw = (t * self.star_freq[i] + self.star_phase[i]).sin().max(0.0).powf(5.0);
                    if tw > 0.01 {
                        let sc = hsv_to_rgb(self.star_hue[i], 0.45, 1.0);
                        c[0] += sc[0] * tw;
                        c[1] += sc[1] * tw;
                        c[2] += sc[2] * tw;
                    }
                    base[i] = c;
                }
            }
            _ => {
                // breathing
                let t = now_secs * 0.75 * speed;
                let breath = 0.14 + 0.86 * (0.5 - 0.5 * (t * PI).cos());
                let c = match cfg.ripple_theme.as_str() {
                    "cyan" => [0.0, 235.0, 255.0],
                    "magenta" => [255.0, 35.0, 175.0],
                    "fire" => [255.0, 95.0, 15.0],
                    "white" => [235.0, 248.0, 255.0],
                    _ => hsv_to_rgb((now_secs * 0.045 * speed).rem_euclid(1.0), 0.92, 1.0),
                };
                for (i, led) in self.leds.iter().enumerate() {
                    let wave = 0.85 + 0.15 * (led.u * PI - t * 0.5).sin();
                    base[i] = [c[0] * breath * wave, c[1] * breath * wave, c[2] * breath * wave];
                }
            }
        }

        let ripple_rgb = self.evaluate_ripples(now_secs);
        self.finalize_frame(
            &base,
            &ripple_rgb,
            cfg.chassis_mode == "off",
            cfg.smoothing * 0.5,
            cfg.midtone_lift.clamp(0.45, 1.5),
        )
    }

    #[allow(clippy::too_many_arguments)]
    pub fn apply_ripple_overlay(
        &mut self,
        base_frame: &[[u8; 3]],
        vks: &[u32],
        now_secs: f32,
        speed: f32,
        theme: &str,
        enable_keypress_ripples: bool,
        midtone_lift: f32,
        chassis_off: bool,
    ) -> Vec<[u8; 3]> {
        if enable_keypress_ripples {
            self.ingest_keypresses(vks, now_secs, true, theme, speed, Some(base_frame));
        }
        if self.ripples.is_empty() {
            return base_frame.to_vec();
        }
        let ripple_rgb = self.evaluate_ripples(now_secs);
        let lift = midtone_lift.clamp(0.45, 1.5);

        base_frame
            .iter()
            .enumerate()
            .map(|(i, &b)| {
                if chassis_off && self.leds[i].device_kind == DeviceKind::Chassis {
                    return [0, 0, 0];
                }
                let r_lifted = [
                    (ripple_rgb[i][0] / 255.0).clamp(0.0, 1.0).powf(lift),
                    (ripple_rgb[i][1] / 255.0).clamp(0.0, 1.0).powf(lift),
                    (ripple_rgb[i][2] / 255.0).clamp(0.0, 1.0).powf(lift),
                ];
                let a = [b[0] as f32 / 255.0, b[1] as f32 / 255.0, b[2] as f32 / 255.0];
                // Screen blend prevents harsh clipping while staying luminous
                [
                    ((1.0 - (1.0 - a[0]) * (1.0 - r_lifted[0])) * 255.0).round() as u8,
                    ((1.0 - (1.0 - a[1]) * (1.0 - r_lifted[1])) * 255.0).round() as u8,
                    ((1.0 - (1.0 - a[2]) * (1.0 - r_lifted[2])) * 255.0).round() as u8,
                ]
            })
            .collect()
    }

    fn finalize_frame(
        &mut self,
        base: &[[f32; 3]],
        ripple_rgb: &[[f32; 3]],
        chassis_off: bool,
        eff_alpha: f32,
        lift: f32,
    ) -> Vec<[u8; 3]> {
        let n = self.leds.len();
        let alpha = eff_alpha.clamp(0.0, 0.45);
        let mut combined = vec![[0.0f32; 3]; n];
        for i in 0..n {
            if chassis_off && self.leds[i].device_kind == DeviceKind::Chassis {
                continue;
            }
            combined[i] = [
                (base[i][0] + ripple_rgb[i][0]).clamp(0.0, 255.0),
                (base[i][1] + ripple_rgb[i][1]).clamp(0.0, 255.0),
                (base[i][2] + ripple_rgb[i][2]).clamp(0.0, 255.0),
            ];
        }

        let smoothed = match self.anim_ema {
            Some(ref mut prev) if alpha > 0.01 && prev.len() == n => {
                for i in 0..n {
                    prev[i][0] = prev[i][0] * alpha + combined[i][0] * (1.0 - alpha);
                    prev[i][1] = prev[i][1] * alpha + combined[i][1] * (1.0 - alpha);
                    prev[i][2] = prev[i][2] * alpha + combined[i][2] * (1.0 - alpha);
                }
                prev.clone()
            }
            _ => {
                self.anim_ema = Some(combined.clone());
                combined
            }
        };

        smoothed
            .into_iter()
            .map(|c| {
                [
                    ((c[0] / 255.0).clamp(0.0, 1.0).powf(lift) * 255.0).round() as u8,
                    ((c[1] / 255.0).clamp(0.0, 1.0).powf(lift) * 255.0).round() as u8,
                    ((c[2] / 255.0).clamp(0.0, 1.0).powf(lift) * 255.0).round() as u8,
                ]
            })
            .collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::led_map::{build_chassis_leds, build_keyboard_leds, X16_R2_CHASSIS_LEDS};

    #[test]
    fn standalone_and_audio_modes_render_all_98_leds() {
        let ch: Vec<(u8, String)> = X16_R2_CHASSIS_LEDS
            .iter()
            .map(|&(id, n)| (id, n.to_string()))
            .collect();
        let mut leds = build_chassis_leds(0, 0, &ch);
        leds.extend(build_keyboard_leds(leds.len(), 1));
        let mut engine = EffectsEngine::new(leds);

        let mut cfg = SyncConfig::default();
        for mode in [
            "ripple_keys",
            "ripple_auto",
            "reactive_fade",
            "aurora",
            "rainbow_wave",
            "cyber_pulse",
            "starlight",
            "breathing",
        ] {
            cfg.sync_mode = mode.to_string();
            let frame = engine.render_standalone_mode(&cfg, &[0x20], 1.25);
            assert_eq!(frame.len(), 98, "mode {mode} length mismatch");
        }

        cfg.sync_mode = "audio_spectrum".to_string();
        let audio = AudioSnapshot {
            available: true,
            bands: [0.7; NUM_BANDS],
            bass: 0.85,
            ..Default::default()
        };
        let aframe = engine.render_audio_mode(&cfg, &audio, &[], 1.5);
        assert_eq!(aframe.len(), 98);
        assert!(aframe.iter().any(|&c| c != [0, 0, 0]));
    }
}
