use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::fs;
use std::path::PathBuf;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AppProfile {
    pub id: String,
    pub name: String,
    /// Process executable name, e.g. "valorant-win64-shipping.exe" or "code.exe"
    pub process_name: String,
    pub sync_mode: String,
    #[serde(default)]
    pub preset_name: Option<String>,
    #[serde(default)]
    pub emoji_name: Option<String>,
    #[serde(default)]
    pub brightness: Option<u8>,
    #[serde(default)]
    pub ripple_theme: Option<String>,
    #[serde(default = "default_true")]
    pub enabled: bool,
}

fn default_true() -> bool {
    true
}
fn default_monitor() -> String {
    "auto".to_string()
}
fn default_sync_mode() -> String {
    "per_key".to_string()
}
fn default_chassis_mode() -> String {
    "spatial".to_string()
}
fn default_ripple_theme() -> String {
    "rainbow".to_string()
}
fn default_effect_speed() -> f32 {
    1.0
}
fn default_brightness() -> u8 {
    100
}
fn default_vibrance() -> f32 {
    1.45
}
fn default_smoothing() -> f32 {
    0.50
}
fn default_dark_floor() -> u8 {
    4
}
fn default_fps() -> u32 {
    45
}
fn default_midtone_lift() -> f32 {
    0.78
}
fn default_emoji_name() -> String {
    "heart".to_string()
}
fn default_emoji_bg_mode() -> String {
    "glow".to_string()
}
fn default_audio_sensitivity() -> f32 {
    1.35
}
fn default_audio_style() -> String {
    "spectrum".to_string()
}
fn default_thermal_source() -> String {
    "max".to_string()
}
fn default_thermal_cool() -> f32 {
    42.0
}
fn default_thermal_hot() -> f32 {
    85.0
}
fn default_wled_host() -> String {
    "192.168.1.100".to_string()
}
fn default_wled_port() -> u16 {
    4048
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SyncConfig {
    #[serde(default = "default_monitor")]
    pub monitor: String,
    #[serde(default = "default_sync_mode")]
    pub sync_mode: String,
    #[serde(default = "default_chassis_mode")]
    pub chassis_mode: String,
    #[serde(default = "default_ripple_theme")]
    pub ripple_theme: String,
    #[serde(default = "default_true")]
    pub key_ripple_overlay: bool,
    #[serde(default = "default_effect_speed")]
    pub effect_speed: f32,
    #[serde(default = "default_brightness")]
    pub brightness: u8,
    #[serde(default = "default_vibrance")]
    pub vibrance: f32,
    #[serde(default = "default_smoothing")]
    pub smoothing: f32,
    #[serde(default = "default_dark_floor")]
    pub dark_floor: u8,
    #[serde(default = "default_fps")]
    pub fps: u32,
    #[serde(default = "default_true")]
    pub crop_black_bars: bool,
    #[serde(default = "default_midtone_lift")]
    pub midtone_lift: f32,

    // Emoji Display settings
    #[serde(default = "default_emoji_name")]
    pub emoji_name: String,
    #[serde(default = "default_true")]
    pub emoji_animate: bool,
    #[serde(default = "default_emoji_bg_mode")]
    pub emoji_bg_mode: String,

    // Custom Per-LED Paint ("kb:<hw_id>" / "ch:<hw_id>" -> [r, g, b])
    #[serde(default)]
    pub custom_leds: HashMap<String, [u8; 3]>,
    #[serde(default)]
    pub custom_presets: HashMap<String, HashMap<String, [u8; 3]>>,

    // v2 Audio Reactive settings (WASAPI Loopback)
    #[serde(default = "default_audio_sensitivity")]
    pub audio_sensitivity: f32,
    #[serde(default = "default_audio_style")]
    pub audio_style: String,

    // v2 Hardware Thermal Guard settings
    #[serde(default = "default_thermal_source")]
    pub thermal_source: String,
    #[serde(default = "default_thermal_cool")]
    pub thermal_cool_c: f32,
    #[serde(default = "default_thermal_hot")]
    pub thermal_hot_c: f32,

    // v2 Per-Game / Per-App Auto-Profile Switching
    #[serde(default)]
    pub auto_profiles_enabled: bool,
    #[serde(default)]
    pub app_profiles: Vec<AppProfile>,

    // v2 WLED / DDP Network Sync
    #[serde(default)]
    pub wled_sync_enabled: bool,
    #[serde(default = "default_wled_host")]
    pub wled_host: String,
    #[serde(default = "default_wled_port")]
    pub wled_port: u16,

    // Tray & Startup
    #[serde(default = "default_true")]
    pub minimize_to_tray: bool,
    #[serde(default)]
    pub run_on_startup: bool,
}

impl Default for SyncConfig {
    fn default() -> Self {
        Self {
            monitor: default_monitor(),
            sync_mode: default_sync_mode(),
            chassis_mode: default_chassis_mode(),
            ripple_theme: default_ripple_theme(),
            key_ripple_overlay: true,
            effect_speed: default_effect_speed(),
            brightness: default_brightness(),
            vibrance: default_vibrance(),
            smoothing: default_smoothing(),
            dark_floor: default_dark_floor(),
            fps: default_fps(),
            crop_black_bars: true,
            midtone_lift: default_midtone_lift(),
            emoji_name: default_emoji_name(),
            emoji_animate: true,
            emoji_bg_mode: default_emoji_bg_mode(),
            custom_leds: HashMap::new(),
            custom_presets: HashMap::new(),
            audio_sensitivity: default_audio_sensitivity(),
            audio_style: default_audio_style(),
            thermal_source: default_thermal_source(),
            thermal_cool_c: default_thermal_cool(),
            thermal_hot_c: default_thermal_hot(),
            auto_profiles_enabled: false,
            app_profiles: vec![
                AppProfile {
                    id: "default-coding".to_string(),
                    name: "VS Code — Typing Ripples".to_string(),
                    process_name: "code.exe".to_string(),
                    sync_mode: "ripple_keys".to_string(),
                    preset_name: None,
                    emoji_name: None,
                    brightness: Some(85),
                    ripple_theme: Some("cyan".to_string()),
                    enabled: false,
                },
                AppProfile {
                    id: "default-music".to_string(),
                    name: "Spotify — Audio Spectrum".to_string(),
                    process_name: "spotify.exe".to_string(),
                    sync_mode: "audio_spectrum".to_string(),
                    preset_name: None,
                    emoji_name: None,
                    brightness: Some(100),
                    ripple_theme: Some("magenta".to_string()),
                    enabled: false,
                },
            ],
            wled_sync_enabled: false,
            wled_host: default_wled_host(),
            wled_port: default_wled_port(),
            minimize_to_tray: true,
            run_on_startup: false,
        }
    }
}

pub fn config_path() -> PathBuf {
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            let local = dir.join("config.json");
            // Prefer portable config.json next to executable if writable or already exists
            if local.exists()
                || fs::OpenOptions::new()
                    .create(true)
                    .append(true)
                    .open(&local)
                    .map(|_| {
                        let _ = fs::remove_file(&local);
                        true
                    })
                    .unwrap_or(false)
            {
                return local;
            }
        }
    }
    if let Ok(appdata) = std::env::var("APPDATA") {
        let dir = PathBuf::from(appdata).join("AlienSync");
        let _ = fs::create_dir_all(&dir);
        return dir.join("config.json");
    }
    PathBuf::from("config.json")
}

pub fn load_config() -> SyncConfig {
    let path = config_path();
    let mut cfg = if path.is_file() {
        fs::read_to_string(&path)
            .ok()
            .and_then(|txt| serde_json::from_str::<SyncConfig>(&txt).ok())
            .unwrap_or_default()
    } else {
        SyncConfig::default()
    };
    cfg.run_on_startup = crate::startup::is_startup_enabled();
    cfg
}

pub fn save_config(cfg: &SyncConfig) -> Result<(), String> {
    let path = config_path();
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("Failed creating config dir: {e}"))?;
    }
    let json = serde_json::to_string_pretty(cfg)
        .map_err(|e| format!("Failed serializing config: {e}"))?;
    fs::write(&path, json).map_err(|e| format!("Failed writing config: {e}"))
}
