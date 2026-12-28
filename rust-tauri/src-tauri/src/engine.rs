use crate::app_watcher::active_foreground_process_name;
use crate::audio::{AudioEngine, AudioSnapshot};
use crate::capture::ScreenCaptureEngine;
use crate::config::SyncConfig;
use crate::effects::{hsv_to_rgb, is_screen_mode, EffectsEngine};
use crate::emoji::{render_custom_led_frame, render_emoji_frame};
use crate::hid_driver::{HardwareStatus, HidDriver};
use crate::keyboard_hook::KeyboardHook;
use crate::led_map::LedInfo;
use crate::telemetry::{TelemetryMonitor, TelemetrySnapshot};
use crate::wled_sync::WledSync;
use serde::Serialize;
use std::collections::HashMap;
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc, Mutex,
};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

#[derive(Debug, Clone, Serialize)]
pub struct StudioFrameEvent {
    pub colors: Vec<[u8; 3]>,
    pub fps: f32,
    pub paused: bool,
    pub active_mode: String,
    pub active_monitor: String,
    pub active_process: Option<String>,
    pub active_profile_name: Option<String>,
    pub audio: AudioSnapshot,
    pub telemetry: TelemetrySnapshot,
    pub status_text: String,
}

enum OverrideAction {
    None,
    RainbowSweep { end: Instant },
    FlashLed { index: usize, end: Instant },
}

struct SharedControl {
    config: SyncConfig,
    paused: bool,
    reset_requested: bool,
    pending_ripples: Vec<(f32, f32)>,
    override_action: OverrideAction,
    latest_colors: Vec<[u8; 3]>,
    last_process: Option<String>,
    last_profile: Option<String>,
    measured_fps: f32,
}

pub struct AlienSyncEngine {
    pub hardware: HardwareStatus,
    pub leds: Vec<LedInfo>,
    control: Arc<Mutex<SharedControl>>,
    ui_visible: Arc<AtomicBool>,
    stop_flag: Arc<AtomicBool>,
    worker: Option<JoinHandle<()>>,
}

impl AlienSyncEngine {
    pub fn start<F>(initial_config: SyncConfig, force_simulate: bool, on_frame: F) -> Self
    where
        F: Fn(StudioFrameEvent) + Send + 'static,
    {
        let driver = HidDriver::initialize(force_simulate);
        let hardware = driver.status.clone();
        let leds = driver.leds.clone();
        let n_leds = leds.len();

        let control = Arc::new(Mutex::new(SharedControl {
            config: initial_config,
            paused: false,
            reset_requested: false,
            pending_ripples: Vec::new(),
            override_action: OverrideAction::None,
            latest_colors: vec![[0, 0, 0]; n_leds],
            last_process: None,
            last_profile: None,
            measured_fps: 0.0,
        }));
        let ui_visible = Arc::new(AtomicBool::new(true));
        let stop_flag = Arc::new(AtomicBool::new(false));

        let ctrl_w = Arc::clone(&control);
        let vis_w = Arc::clone(&ui_visible);
        let stop_w = Arc::clone(&stop_flag);
        let leds_w = leds.clone();

        let worker = thread::Builder::new()
            .name("aliensync-main-engine".to_string())
            .spawn(move || {
                run_engine_loop(driver, leds_w, ctrl_w, vis_w, stop_w, on_frame);
            })
            .ok();

        Self {
            hardware,
            leds,
            control,
            ui_visible,
            stop_flag,
            worker,
        }
    }

    pub fn set_ui_visible(&self, visible: bool) {
        self.ui_visible.store(visible, Ordering::Relaxed);
    }

    pub fn get_config(&self) -> SyncConfig {
        self.control.lock().unwrap().config.clone()
    }

    pub fn update_config(&self, new_cfg: SyncConfig) {
        let mut g = self.control.lock().unwrap();
        let mode_or_mon_changed =
            g.config.sync_mode != new_cfg.sync_mode || g.config.monitor != new_cfg.monitor;
        g.config = new_cfg;
        if mode_or_mon_changed {
            g.reset_requested = true;
        }
    }

    pub fn set_mode(&self, mode: &str) -> SyncConfig {
        let mut g = self.control.lock().unwrap();
        g.config.sync_mode = mode.to_string();
        g.reset_requested = true;
        g.config.clone()
    }

    pub fn set_emoji_mode(&self, emoji_key: &str) -> SyncConfig {
        let mut g = self.control.lock().unwrap();
        g.config.sync_mode = "emoji".to_string();
        g.config.emoji_name = emoji_key.to_string();
        g.reset_requested = true;
        g.config.clone()
    }

    pub fn set_paused(&self, paused: bool) {
        let mut g = self.control.lock().unwrap();
        g.paused = paused;
        if !paused {
            g.reset_requested = true;
        }
    }

    pub fn toggle_paused(&self) -> bool {
        let mut g = self.control.lock().unwrap();
        g.paused = !g.paused;
        if !g.paused {
            g.reset_requested = true;
        }
        g.paused
    }

    pub fn is_paused(&self) -> bool {
        self.control.lock().unwrap().paused
    }

    pub fn set_custom_led(&self, storage_key: String, rgb: [u8; 3]) -> SyncConfig {
        let mut g = self.control.lock().unwrap();
        if rgb == [0, 0, 0] {
            g.config.custom_leds.remove(&storage_key);
        } else {
            g.config.custom_leds.insert(storage_key, rgb);
        }
        g.config.clone()
    }

    pub fn set_custom_leds_bulk(&self, mapping: HashMap<String, [u8; 3]>) -> SyncConfig {
        let mut g = self.control.lock().unwrap();
        g.config.custom_leds = mapping;
        g.config.clone()
    }

    pub fn grab_live_frame_to_custom(&self) -> SyncConfig {
        let mut g = self.control.lock().unwrap();
        let mut map = HashMap::new();
        for (i, led) in self.leds.iter().enumerate() {
            if let Some(&rgb) = g.latest_colors.get(i) {
                if rgb != [0, 0, 0] {
                    map.insert(led.storage_key.clone(), rgb);
                }
            }
        }
        g.config.custom_leds = map;
        g.config.sync_mode = "custom".to_string();
        g.config.clone()
    }

    pub fn trigger_ripple(&self, u: f32, v: f32) {
        let mut g = self.control.lock().unwrap();
        if g.pending_ripples.len() < 12 {
            g.pending_ripples.push((u.clamp(0.0, 1.0), v.clamp(0.0, 1.0)));
        }
    }

    pub fn run_rainbow_sweep(&self) {
        let mut g = self.control.lock().unwrap();
        let now = Instant::now();
        g.override_action = OverrideAction::RainbowSweep {
            end: now + Duration::from_millis(2400),
        };
    }

    pub fn flash_single_led(&self, index: usize) {
        if index >= self.leds.len() {
            return;
        }
        let mut g = self.control.lock().unwrap();
        g.override_action = OverrideAction::FlashLed {
            index,
            end: Instant::now() + Duration::from_millis(1500),
        };
    }

    pub fn active_process(&self) -> Option<String> {
        self.control.lock().unwrap().last_process.clone()
    }

    pub fn stop(&mut self) {
        self.stop_flag.store(true, Ordering::Relaxed);
        if let Some(h) = self.worker.take() {
            let _ = h.join();
        }
    }
}

impl Drop for AlienSyncEngine {
    fn drop(&mut self) {
        self.stop();
    }
}

fn apply_profile_override(base: &SyncConfig, proc_name: Option<&str>) -> (SyncConfig, Option<String>) {
    if !base.auto_profiles_enabled {
        return (base.clone(), None);
    }
    let Some(proc_lower) = proc_name else {
        return (base.clone(), None);
    };
    for prof in &base.app_profiles {
        if !prof.enabled {
            continue;
        }
        let target = prof.process_name.trim().to_ascii_lowercase();
        if !target.is_empty() && proc_lower == target {
            let mut eff = base.clone();
            eff.sync_mode = prof.sync_mode.clone();
            if let Some(ref emo) = prof.emoji_name {
                if !emo.is_empty() {
                    eff.emoji_name = emo.clone();
                }
            }
            if let Some(ref p_name) = prof.preset_name {
                if let Some(preset_map) = base.custom_presets.get(p_name) {
                    eff.custom_leds = preset_map.clone();
                }
            }
            if let Some(br) = prof.brightness {
                eff.brightness = br.min(100);
            }
            if let Some(ref rt) = prof.ripple_theme {
                if !rt.is_empty() {
                    eff.ripple_theme = rt.clone();
                }
            }
            return (eff, Some(prof.name.clone()));
        }
    }
    (base.clone(), None)
}

fn run_engine_loop<F>(
    driver: HidDriver,
    leds: Vec<LedInfo>,
    control: Arc<Mutex<SharedControl>>,
    ui_visible: Arc<AtomicBool>,
    stop_flag: Arc<AtomicBool>,
    on_frame: F,
) where
    F: Fn(StudioFrameEvent) + Send + 'static,
{
    let n_leds = leds.len();
    let mut capture = ScreenCaptureEngine::new(n_leds);
    let mut effects = EffectsEngine::new(leds.clone());
    let audio_engine = AudioEngine::start();
    let telemetry_monitor = TelemetryMonitor::start();
    let kb_hook = KeyboardHook::start();
    let mut wled = WledSync::new();

    let epoch = Instant::now();
    let mut last_ui_emit = Instant::now() - Duration::from_secs(1);
    let mut last_proc_check = Instant::now() - Duration::from_secs(1);
    let mut cached_proc: Option<String> = None;

    let mut fps_counter = 0u32;
    let mut fps_window_start = Instant::now();
    let mut measured_fps = 0.0f32;

    while !stop_flag.load(Ordering::Relaxed) {
        let loop_start = Instant::now();
        let now_secs = epoch.elapsed().as_secs_f32();

        // Poll active foreground process name at ~2 Hz (zero overhead)
        if loop_start.duration_since(last_proc_check) >= Duration::from_millis(500) {
            cached_proc = active_foreground_process_name();
            last_proc_check = loop_start;
        }

        let (base_cfg, paused, reset_req, ripples, override_mode) = {
            let mut g = control.lock().unwrap();
            let r = std::mem::take(&mut g.pending_ripples);
            let reset = g.reset_requested;
            g.reset_requested = false;

            let ov = match g.override_action {
                OverrideAction::None => 0u8,
                OverrideAction::RainbowSweep { end, .. } if loop_start < end => 1,
                OverrideAction::FlashLed { end, .. } if loop_start < end => 2,
                _ => {
                    g.override_action = OverrideAction::None;
                    0
                }
            };
            (g.config.clone(), g.paused, reset, r, ov)
        };

        if reset_req {
            capture.reset_smoothing();
            effects.reset();
        }

        let (cfg, active_profile_name) = apply_profile_override(&base_cfg, cached_proc.as_deref());
        let target_fps = cfg.fps.clamp(15, 60);
        let frame_budget = Duration::from_secs_f64(1.0 / target_fps as f64);

        // Drain zero-polling keyboard hook events
        let vks = kb_hook.drain_pressed_vks();

        // Inject user preview ripples (from clicking keys in Studio UI)
        for (u, v) in ripples {
            effects.spawn_ripple(
                u,
                v,
                now_secs,
                None,
                &cfg.ripple_theme,
                cfg.effect_speed,
                1.15,
                0.26,
            );
        }

        let audio_snap = audio_engine.snapshot();
        let tel_snap = telemetry_monitor.snapshot();

        let (frame, status_text) = if override_mode == 1 {
            // Rainbow hardware sweep test
            let phase = (now_secs / 1.2).rem_euclid(1.0);
            let f: Vec<[u8; 3]> = leds
                .iter()
                .map(|l| {
                    let c = hsv_to_rgb(l.u - phase, 1.0, 1.0);
                    [c[0] as u8, c[1] as u8, c[2] as u8]
                })
                .collect();
            (f, "Running Hardware Rainbow Sweep...".to_string())
        } else if override_mode == 2 {
            // Single LED flash identifier
            let target_idx = match control.lock().unwrap().override_action {
                OverrideAction::FlashLed { index, .. } => index,
                _ => 0,
            };
            let f: Vec<[u8; 3]> = (0..n_leds)
                .map(|i| if i == target_idx { [0, 245, 255] } else { [10, 14, 22] })
                .collect();
            let lname = leds
                .get(target_idx)
                .map(|l| l.name.as_str())
                .unwrap_or("LED");
            (f, format!("Flashing LED: {lname}"))
        } else if paused {
            let prev = control.lock().unwrap().latest_colors.clone();
            (prev, "Paused".to_string())
        } else {
            let mode = cfg.sync_mode.as_str();
            let chassis_off = cfg.chassis_mode == "off";

            if is_screen_mode(mode) {
                if let Some(small) = capture.grab_small_rgb(&cfg.monitor) {
                    if mode == "screen_ripple" {
                        effects.detect_screen_motion_ripples(
                            &small,
                            now_secs,
                            cfg.effect_speed,
                            &cfg.ripple_theme,
                        );
                    }
                    let base_frame = if mode == "screen_wave" {
                        effects.render_screen_wave(
                            &small,
                            now_secs,
                            cfg.effect_speed,
                            cfg.vibrance,
                            chassis_off,
                            cfg.midtone_lift,
                        )
                    } else {
                        capture.process_frame(&small, &leds, &cfg)
                    };
                    let final_frame = effects.apply_ripple_overlay(
                        &base_frame,
                        &vks,
                        now_secs,
                        cfg.effect_speed,
                        &cfg.ripple_theme,
                        cfg.key_ripple_overlay,
                        cfg.midtone_lift,
                        chassis_off,
                    );
                    let mon = capture.active_monitor_label();
                    (final_frame, format!("Screen Sync · {mon}"))
                } else {
                    let prev = control.lock().unwrap().latest_colors.clone();
                    (prev, "Waiting for active display...".to_string())
                }
            } else if mode == "audio_spectrum" || mode == "audio_pulse" {
                let f = effects.render_audio_mode(&cfg, &audio_snap, &vks, now_secs);
                let txt = if audio_snap.available {
                    format!("WASAPI Audio · {}", audio_snap.device_name)
                } else {
                    "WASAPI Audio · No Playback Device".to_string()
                };
                (f, txt)
            } else if mode == "thermal_guard" {
                let f = effects.render_thermal_mode(&cfg, &tel_snap, &vks, now_secs);
                let g_txt = tel_snap
                    .gpu_temp_c
                    .map(|t| format!("GPU {t:.0}°C"))
                    .unwrap_or_else(|| format!("CPU {:.0}%", tel_snap.cpu_usage_pct));
                (f, format!("Thermal Guard · {g_txt}"))
            } else if mode == "emoji" {
                let sc_bg = if cfg.emoji_bg_mode == "screen" {
                    capture
                        .grab_small_rgb(&cfg.monitor)
                        .map(|s| capture.process_frame(&s, &leds, &cfg))
                } else {
                    None
                };
                let base_frame = render_emoji_frame(
                    &cfg.emoji_name,
                    &leds,
                    cfg.effect_speed,
                    cfg.emoji_animate,
                    &cfg.emoji_bg_mode,
                    &cfg.chassis_mode,
                    cfg.midtone_lift,
                    sc_bg.as_deref(),
                    now_secs,
                );
                let final_frame = effects.apply_ripple_overlay(
                    &base_frame,
                    &vks,
                    now_secs,
                    cfg.effect_speed,
                    &cfg.ripple_theme,
                    cfg.key_ripple_overlay,
                    cfg.midtone_lift,
                    chassis_off,
                );
                (final_frame, format!("Emoji · {}", cfg.emoji_name))
            } else if mode == "custom" {
                let base_frame = render_custom_led_frame(
                    &cfg.custom_leds,
                    &leds,
                    &cfg.chassis_mode,
                    cfg.midtone_lift,
                );
                let final_frame = effects.apply_ripple_overlay(
                    &base_frame,
                    &vks,
                    now_secs,
                    cfg.effect_speed,
                    &cfg.ripple_theme,
                    cfg.key_ripple_overlay,
                    cfg.midtone_lift,
                    chassis_off,
                );
                (
                    final_frame,
                    format!("Custom Per-LED ({} painted)", cfg.custom_leds.len()),
                )
            } else {
                let f = effects.render_standalone_mode(&cfg, &vks, now_secs);
                (f, format!("Effect · {mode}"))
            }
        };

        if !paused || override_mode != 0 {
            driver.set_frame(&frame, cfg.brightness, false);
            if cfg.wled_sync_enabled {
                wled.send_frame(&cfg.wled_host, cfg.wled_port, &frame, &leds, cfg.brightness);
            }
        }

        // Measure real engine FPS
        fps_counter += 1;
        let fps_elapsed = fps_window_start.elapsed().as_secs_f32();
        if fps_elapsed >= 0.5 {
            measured_fps = fps_counter as f32 / fps_elapsed;
            fps_counter = 0;
            fps_window_start = Instant::now();
        }

        {
            let mut g = control.lock().unwrap();
            g.latest_colors = frame.clone();
            g.last_process = cached_proc.clone();
            g.last_profile = active_profile_name.clone();
            g.measured_fps = measured_fps;
        }

        // Only stream UI preview events while Studio window is actually visible (~20 FPS cap)
        if ui_visible.load(Ordering::Relaxed)
            && loop_start.duration_since(last_ui_emit) >= Duration::from_millis(50)
        {
            last_ui_emit = loop_start;
            on_frame(StudioFrameEvent {
                colors: frame,
                fps: (measured_fps * 10.0).round() / 10.0,
                paused,
                active_mode: cfg.sync_mode.clone(),
                active_monitor: capture.active_monitor_label(),
                active_process: cached_proc.clone(),
                active_profile_name,
                audio: audio_snap,
                telemetry: tel_snap,
                status_text,
            });
        }

        let elapsed = loop_start.elapsed();
        if elapsed < frame_budget {
            thread::sleep(frame_budget - elapsed);
        }
    }
}

/// CLI `--test`: run a 2.6-second live smooth hardware ripple/rainbow test and exit.
pub fn run_cli_hardware_test(emoji_opt: Option<&str>) {
    let driver = HidDriver::initialize(false);
    let leds = driver.leds.clone();
    let mut effects = EffectsEngine::new(leds.clone());
    let start = Instant::now();
    effects.spawn_ripple(0.5, 0.5, 0.0, None, "rainbow", 1.1, 1.2, 0.28);

    while start.elapsed() < Duration::from_millis(2600) {
        let t = start.elapsed().as_secs_f32();
        let frame = if let Some(ek) = emoji_opt {
            render_emoji_frame(ek, &leds, 1.0, true, "glow", "spatial", 0.78, None, t)
        } else {
            let cfg = SyncConfig {
                sync_mode: "aurora".to_string(),
                ..Default::default()
            };
            effects.render_standalone_mode(&cfg, &[], t)
        };
        driver.set_frame(&frame, 100, false);
        thread::sleep(Duration::from_millis(28));
    }
}
