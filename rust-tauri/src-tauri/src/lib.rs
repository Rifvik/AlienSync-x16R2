pub mod app_watcher;
pub mod audio;
pub mod capture;
pub mod config;
pub mod effects;
pub mod emoji;
pub mod engine;
pub mod hid_driver;
pub mod keyboard_hook;
pub mod led_map;
pub mod startup;
pub mod telemetry;
pub mod wled_sync;

use capture::{list_monitors, MonitorDescriptor};
use config::{load_config, save_config, SyncConfig};
use effects::{ModeInfo, ALL_MODES};
use emoji::{list_emojis, snapshot_emoji_to_custom, EmojiMeta};
use engine::AlienSyncEngine;
use hid_driver::HardwareStatus;
use led_map::LedInfo;
use serde::Serialize;
use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{Emitter, Manager, State, WindowEvent};

pub struct AppState {
    pub engine: Arc<Mutex<AlienSyncEngine>>,
}

#[derive(Debug, Clone, Serialize)]
pub struct BootstrapPayload {
    pub config: SyncConfig,
    pub hardware: HardwareStatus,
    pub leds: Vec<LedInfo>,
    pub modes: Vec<ModeInfo>,
    pub emojis: Vec<EmojiMeta>,
    pub monitors: Vec<MonitorDescriptor>,
    pub paused: bool,
}

#[tauri::command]
fn get_bootstrap(state: State<'_, AppState>) -> Result<BootstrapPayload, String> {
    let eng = state.engine.lock().map_err(|_| "Engine lock poisoned")?;
    Ok(BootstrapPayload {
        config: eng.get_config(),
        hardware: eng.hardware.clone(),
        leds: eng.leds.clone(),
        modes: ALL_MODES.to_vec(),
        emojis: list_emojis(),
        monitors: list_monitors(),
        paused: eng.is_paused(),
    })
}

#[tauri::command]
fn list_available_monitors() -> Vec<MonitorDescriptor> {
    list_monitors()
}

#[tauri::command]
fn update_config(state: State<'_, AppState>, new_config: SyncConfig) -> Result<SyncConfig, String> {
    let eng = state.engine.lock().map_err(|_| "Engine lock poisoned")?;
    let prev = eng.get_config();
    if new_config.run_on_startup != prev.run_on_startup {
        startup::set_startup_enabled(new_config.run_on_startup)?;
    }
    save_config(&new_config)?;
    eng.update_config(new_config.clone());
    Ok(new_config)
}

#[tauri::command]
fn set_paused(state: State<'_, AppState>, paused: bool) -> Result<bool, String> {
    let eng = state.engine.lock().map_err(|_| "Engine lock poisoned")?;
    eng.set_paused(paused);
    Ok(paused)
}

#[tauri::command]
fn set_custom_led(
    state: State<'_, AppState>,
    storage_key: String,
    rgb: [u8; 3],
) -> Result<SyncConfig, String> {
    let eng = state.engine.lock().map_err(|_| "Engine lock poisoned")?;
    let cfg = eng.set_custom_led(storage_key, rgb);
    let _ = save_config(&cfg);
    Ok(cfg)
}

#[tauri::command]
fn set_custom_leds_bulk(
    state: State<'_, AppState>,
    mapping: HashMap<String, [u8; 3]>,
) -> Result<SyncConfig, String> {
    let eng = state.engine.lock().map_err(|_| "Engine lock poisoned")?;
    let cfg = eng.set_custom_leds_bulk(mapping);
    save_config(&cfg)?;
    Ok(cfg)
}

#[tauri::command]
fn grab_live_frame(state: State<'_, AppState>) -> Result<SyncConfig, String> {
    let eng = state.engine.lock().map_err(|_| "Engine lock poisoned")?;
    let cfg = eng.grab_live_frame_to_custom();
    save_config(&cfg)?;
    Ok(cfg)
}

#[tauri::command]
fn import_emoji_to_custom(
    state: State<'_, AppState>,
    emoji_key: String,
) -> Result<SyncConfig, String> {
    let eng = state.engine.lock().map_err(|_| "Engine lock poisoned")?;
    let map = snapshot_emoji_to_custom(&emoji_key, &eng.leds, "dark");
    let mut cfg = eng.set_custom_leds_bulk(map);
    cfg.sync_mode = "custom".to_string();
    eng.update_config(cfg.clone());
    save_config(&cfg)?;
    Ok(cfg)
}

#[tauri::command]
fn save_custom_preset(state: State<'_, AppState>, name: String) -> Result<SyncConfig, String> {
    let trimmed = name.trim().to_string();
    if trimmed.is_empty() {
        return Err("Preset name cannot be empty".to_string());
    }
    let eng = state.engine.lock().map_err(|_| "Engine lock poisoned")?;
    let mut cfg = eng.get_config();
    cfg.custom_presets
        .insert(trimmed, cfg.custom_leds.clone());
    eng.update_config(cfg.clone());
    save_config(&cfg)?;
    Ok(cfg)
}

#[tauri::command]
fn load_custom_preset(state: State<'_, AppState>, name: String) -> Result<SyncConfig, String> {
    let eng = state.engine.lock().map_err(|_| "Engine lock poisoned")?;
    let mut cfg = eng.get_config();
    let preset = cfg
        .custom_presets
        .get(&name)
        .cloned()
        .ok_or_else(|| format!("Preset '{name}' not found"))?;
    cfg.custom_leds = preset;
    cfg.sync_mode = "custom".to_string();
    eng.update_config(cfg.clone());
    save_config(&cfg)?;
    Ok(cfg)
}

#[tauri::command]
fn delete_custom_preset(state: State<'_, AppState>, name: String) -> Result<SyncConfig, String> {
    let eng = state.engine.lock().map_err(|_| "Engine lock poisoned")?;
    let mut cfg = eng.get_config();
    cfg.custom_presets.remove(&name);
    eng.update_config(cfg.clone());
    save_config(&cfg)?;
    Ok(cfg)
}

#[tauri::command]
fn trigger_preview_ripple(state: State<'_, AppState>, u: f32, v: f32) -> Result<(), String> {
    let eng = state.engine.lock().map_err(|_| "Engine lock poisoned")?;
    eng.trigger_ripple(u, v);
    Ok(())
}

#[tauri::command]
fn run_rainbow_sweep(state: State<'_, AppState>) -> Result<(), String> {
    let eng = state.engine.lock().map_err(|_| "Engine lock poisoned")?;
    eng.run_rainbow_sweep();
    Ok(())
}

#[tauri::command]
fn flash_single_led(state: State<'_, AppState>, index: usize) -> Result<(), String> {
    let eng = state.engine.lock().map_err(|_| "Engine lock poisoned")?;
    eng.flash_single_led(index);
    Ok(())
}

#[tauri::command]
fn get_active_process(state: State<'_, AppState>) -> Result<Option<String>, String> {
    let eng = state.engine.lock().map_err(|_| "Engine lock poisoned")?;
    Ok(eng.active_process())
}

#[cfg(windows)]
fn acquire_single_instance_guard() -> Option<windows_sys::Win32::Foundation::HANDLE> {
    use windows_sys::Win32::Foundation::{GetLastError, ERROR_ALREADY_EXISTS};
    use windows_sys::Win32::System::Threading::CreateMutexW;
    let name: Vec<u16> = "Local\\AlienSync_x16R2_v2_SingleInstance\0"
        .encode_utf16()
        .collect();
    unsafe {
        let handle = CreateMutexW(std::ptr::null(), 1, name.as_ptr());
        if handle.is_null() {
            return None;
        }
        if GetLastError() == ERROR_ALREADY_EXISTS {
            windows_sys::Win32::Foundation::CloseHandle(handle);
            return None;
        }
        Some(handle)
    }
}

pub fn run() {
    let args: Vec<String> = std::env::args().collect();

    // Parse optional `--emoji <key>` argument
    let emoji_arg = args
        .windows(2)
        .find(|w| w[0] == "--emoji")
        .map(|w| w[1].clone());

    // CLI `--test`: run live 2.6s hardware demo and exit cleanly
    if args.iter().any(|a| a == "--test") {
        engine::run_cli_hardware_test(emoji_arg.as_deref());
        return;
    }

    // Single-instance check (skip during --test)
    #[cfg(windows)]
    let _single_instance = match acquire_single_instance_guard() {
        Some(h) => h,
        None => return,
    };

    let start_hidden = args.iter().any(|a| a == "--headless" || a == "--background");
    let force_sim = args.iter().any(|a| a == "--simulate");

    let mut cfg = load_config();
    if let Some(ek) = emoji_arg {
        cfg.sync_mode = "emoji".to_string();
        cfg.emoji_name = ek;
    }

    tauri::Builder::default()
        .setup(move |app| {
            let app_handle = app.handle().clone();
            let engine = AlienSyncEngine::start(cfg, force_sim, move |ev| {
                let _ = app_handle.emit("studio-frame", &ev);
            });
            if start_hidden {
                engine.set_ui_visible(false);
            }
            let engine_arc = Arc::new(Mutex::new(engine));
            app.manage(AppState {
                engine: Arc::clone(&engine_arc),
            });

            // Build native Windows System Tray with Quick Modes
            let open_i = MenuItem::with_id(app, "open", "Open AlienSync Studio", true, None::<&str>)?;
            let pause_i = MenuItem::with_id(app, "pause", "Pause / Resume RGB", true, None::<&str>)?;
            let sep1 = PredefinedMenuItem::separator(app)?;
            let m_per_key = MenuItem::with_id(app, "mode_per_key", "Screen Sync: Per-Key Spatial", true, None::<&str>)?;
            let m_edge = MenuItem::with_id(app, "mode_edge", "Screen Sync: Edge Ambilight", true, None::<&str>)?;
            let m_audio = MenuItem::with_id(app, "mode_audio", "WASAPI Audio Spectrum", true, None::<&str>)?;
            let m_thermal = MenuItem::with_id(app, "mode_thermal", "Thermal & Load Guard", true, None::<&str>)?;
            let m_heart = MenuItem::with_id(app, "mode_heart", "Emoji: Beating Red Heart", true, None::<&str>)?;
            let m_ripple = MenuItem::with_id(app, "mode_ripple", "Smooth Typing Ripple", true, None::<&str>)?;
            let m_aurora = MenuItem::with_id(app, "mode_aurora", "Aurora Borealis", true, None::<&str>)?;
            let m_custom = MenuItem::with_id(app, "mode_custom", "Custom Per-LED Paint", true, None::<&str>)?;
            let sep2 = PredefinedMenuItem::separator(app)?;
            let quit_i = MenuItem::with_id(app, "quit", "Quit AlienSync", true, None::<&str>)?;

            let menu = Menu::with_items(
                app,
                &[
                    &open_i,
                    &pause_i,
                    &sep1,
                    &m_per_key,
                    &m_edge,
                    &m_audio,
                    &m_thermal,
                    &m_heart,
                    &m_ripple,
                    &m_aurora,
                    &m_custom,
                    &sep2,
                    &quit_i,
                ],
            )?;

            let mut tray_builder = TrayIconBuilder::with_id("aliensync-tray")
                .tooltip("AlienSync v2 — Alienware x16 R2 RGB Studio")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| {
                    let state = app.state::<AppState>();
                    match event.id.as_ref() {
                        "open" => {
                            if let Some(win) = app.get_webview_window("main") {
                                let _ = win.show();
                                let _ = win.unminimize();
                                let _ = win.set_focus();
                            }
                            if let Ok(eng) = state.engine.lock() {
                                eng.set_ui_visible(true);
                            }
                        }
                        "pause" => {
                            if let Ok(eng) = state.engine.lock() {
                                let _ = eng.toggle_paused();
                            }
                        }
                        "mode_per_key" => switch_mode_from_tray(app, &state, "per_key"),
                        "mode_edge" => switch_mode_from_tray(app, &state, "edge"),
                        "mode_audio" => switch_mode_from_tray(app, &state, "audio_spectrum"),
                        "mode_thermal" => switch_mode_from_tray(app, &state, "thermal_guard"),
                        "mode_ripple" => switch_mode_from_tray(app, &state, "ripple_keys"),
                        "mode_aurora" => switch_mode_from_tray(app, &state, "aurora"),
                        "mode_custom" => switch_mode_from_tray(app, &state, "custom"),
                        "mode_heart" => {
                            if let Ok(eng) = state.engine.lock() {
                                let cfg = eng.set_emoji_mode("heart");
                                let _ = save_config(&cfg);
                                let _ = app.emit("config-synced", &cfg);
                            }
                        }
                        "quit" => {
                            if let Ok(mut eng) = state.engine.lock() {
                                eng.stop();
                            }
                            app.exit(0);
                        }
                        _ => {}
                    }
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        let app = tray.app_handle();
                        if let Some(win) = app.get_webview_window("main") {
                            let _ = win.show();
                            let _ = win.unminimize();
                            let _ = win.set_focus();
                        }
                        let state = app.state::<AppState>();
                        if let Ok(eng) = state.engine.lock() {
                            eng.set_ui_visible(true);
                        };
                    }
                });

            if let Some(icon) = app.default_window_icon() {
                tray_builder = tray_builder.icon(icon.clone());
            }
            tray_builder.build(app)?;

            if start_hidden {
                if let Some(win) = app.get_webview_window("main") {
                    let _ = win.hide();
                }
            }

            Ok(())
        })
        .on_window_event(|window, event| match event {
            WindowEvent::CloseRequested { api, .. } => {
                let state = window.state::<AppState>();
                let should_hide = state
                    .engine
                    .lock()
                    .map(|e| e.get_config().minimize_to_tray)
                    .unwrap_or(true);
                if should_hide {
                    api.prevent_close();
                    let _ = window.hide();
                    if let Ok(eng) = state.engine.lock() {
                        eng.set_ui_visible(false);
                    }
                } else if let Ok(mut eng) = state.engine.lock() {
                    eng.stop();
                }
            }
            WindowEvent::Resized(_) => {
                if let Ok(minimized) = window.is_minimized() {
                    let state = window.state::<AppState>();
                    if minimized {
                        let should_hide = state
                            .engine
                            .lock()
                            .map(|e| e.get_config().minimize_to_tray)
                            .unwrap_or(true);
                        if should_hide {
                            let _ = window.hide();
                            if let Ok(eng) = state.engine.lock() {
                                eng.set_ui_visible(false);
                            }
                        }
                    }
                }
            }
            _ => {}
        })
        .invoke_handler(tauri::generate_handler![
            get_bootstrap,
            list_available_monitors,
            update_config,
            set_paused,
            set_custom_led,
            set_custom_leds_bulk,
            grab_live_frame,
            import_emoji_to_custom,
            save_custom_preset,
            load_custom_preset,
            delete_custom_preset,
            trigger_preview_ripple,
            run_rainbow_sweep,
            flash_single_led,
            get_active_process,
        ])
        .run(tauri::generate_context!())
        .expect("error while running AlienSync v2");
}

fn switch_mode_from_tray(app: &tauri::AppHandle, state: &State<'_, AppState>, mode: &str) {
    if let Ok(eng) = state.engine.lock() {
        let cfg = eng.set_mode(mode);
        let _ = save_config(&cfg);
        let _ = app.emit("config-synced", &cfg);
    }
}
