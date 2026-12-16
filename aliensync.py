"""
AlienSync — Standalone Screen-Synced RGB, Animated Emojis & Custom Per-LED Studio
for Alienware x16 R2.

Controls all 88 per-key RGB keyboard LEDs (VID 0x0D62:0x1ABC, APIv5) and all 10
AW-ELC chassis/stadium/logo/touchpad LEDs (VID 0x187C:0x0551, APIv4) natively over
USB HID (zero AWCC, zero LightFX.dll, zero admin rights required).

Usage:
    python aliensync.py                  # Launch dark-mode GUI & start syncing immediately
    python aliensync.py --headless       # Run silently in background using config.json
    python aliensync.py --emoji heart    # Launch directly into Emoji Display (e.g. heart)
    python aliensync.py --test           # Run a 2.6s live hardware smooth ripple demo
"""

from __future__ import annotations

import argparse
import copy
import ctypes
import json
import signal
import sys
import threading
import time
import winreg
from dataclasses import asdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import tkinter as tk
from tkinter import colorchooser, ttk

from capture_engine import (
    CHASSIS_MODES,
    MonitorDescriptor,
    ScreenCaptureEngine,
    SyncConfig,
    list_monitors,
)
from effects_engine import (
    ALL_MODES,
    RIPPLE_THEMES,
    SCREEN_MODES,
    EffectsEngine,
    hsv_to_rgb_vec,
)
from emoji_art import (
    EMOJI_BG_MODES,
    EMOJI_BY_KEY,
    EMOJI_LIST,
    led_storage_key,
    render_custom_led_frame,
    render_emoji_frame,
    snapshot_emoji_to_custom,
)
from lightfx_driver import LedInfo, LightFXDriver
from tray_icon import SingleInstanceGuard, WindowsTrayIcon, create_aliensync_hicon


# Store config.json next to AlienSync.exe when frozen, or next to aliensync.py in source mode
if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "config.json"
RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_REG_NAME = "AlienSync_x16R2"

# Enable crisp HiDPI rendering on Windows
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


QUICK_SWATCHES: List[Tuple[str, Tuple[int, int, int]]] = [
    ("Red", (255, 16, 36)),
    ("Orange", (255, 110, 0)),
    ("Gold", (255, 210, 0)),
    ("Lime", (45, 255, 60)),
    ("Emerald", (0, 235, 130)),
    ("Cyan", (0, 229, 255)),
    ("Blue", (20, 100, 255)),
    ("Indigo", (105, 50, 255)),
    ("Violet", (185, 40, 255)),
    ("Magenta", (255, 30, 165)),
    ("Pink", (255, 105, 180)),
    ("White", (255, 255, 255)),
    ("Off", (0, 0, 0)),
]


def load_config() -> SyncConfig:
    if CONFIG_PATH.is_file():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            valid = {k: v for k, v in data.items() if k in SyncConfig.__dataclass_fields__}
            return SyncConfig(**valid)
        except Exception:
            pass
    return SyncConfig()


def save_config(cfg: SyncConfig) -> None:
    try:
        CONFIG_PATH.write_text(json.dumps(asdict(cfg), indent=2), encoding="utf-8")
    except Exception:
        pass


def get_autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ) as k:
            winreg.QueryValueEx(k, RUN_REG_NAME)
            return True
    except OSError:
        return False


def set_autostart_enabled(enabled: bool) -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_SET_VALUE) as k:
            if enabled:
                if getattr(sys, "frozen", False):
                    cmd = f'"{Path(sys.executable).resolve()}" --headless'
                else:
                    vbs = APP_DIR / "Launch AlienSync (Background).vbs"
                    cmd = f'wscript.exe "{vbs}"'
                winreg.SetValueEx(k, RUN_REG_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(k, RUN_REG_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


def _rgb_to_hex(rgb: Tuple[int, int, int]) -> str:
    return f"#{max(0, min(255, int(rgb[0]))):02x}{max(0, min(255, int(rgb[1]))):02x}{max(0, min(255, int(rgb[2]))):02x}"


class SyncWorker:
    """Background capture + effects + emoji + custom LED loop decoupled from Tkinter UI."""

    def __init__(self, driver: LightFXDriver, config: SyncConfig) -> None:
        self.driver = driver
        self.config = config
        self.engine = ScreenCaptureEngine()
        self.effects = EffectsEngine(driver.leds)

        self._lock = threading.Lock()
        self._stop_evt = threading.Event()
        self._running = True
        self._override_until = 0.0
        self._thread: Optional[threading.Thread] = None

        self.latest_colors: Dict[Tuple[int, int], Tuple[int, int, int]] = {}
        self.measured_fps: float = 0.0
        self.status_text: str = "Starting..."

    @property
    def is_running(self) -> bool:
        return self._running

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._loop, name="AlienSyncLoop", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        self.engine.close()

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._running = not paused
            if not paused:
                self.engine.reset_smoothing()

    def update_config(self, **kwargs: object) -> None:
        with self._lock:
            for k, v in kwargs.items():
                if hasattr(self.config, k):
                    if isinstance(v, (dict, list)):
                        setattr(self.config, k, copy.deepcopy(v))
                    else:
                        setattr(self.config, k, v)
            if "monitor" in kwargs or "sync_mode" in kwargs:
                self.engine.reset_smoothing()
                self.effects.reset()

    def set_custom_led(self, storage_key: str, rgb: Tuple[int, int, int]) -> None:
        """Thread-safely update a single user-painted LED color."""
        with self._lock:
            if rgb == (0, 0, 0):
                self.config.custom_leds.pop(storage_key, None)
            else:
                self.config.custom_leds[storage_key] = [int(rgb[0]), int(rgb[1]), int(rgb[2])]

    def set_custom_leds_bulk(self, mapping: Dict[str, List[int]]) -> None:
        """Thread-safely replace the entire custom per-LED color map."""
        with self._lock:
            self.config.custom_leds = {k: [int(c[0]), int(c[1]), int(c[2])] for k, c in mapping.items()}

    def get_latest_colors_copy(self) -> Dict[Tuple[int, int], Tuple[int, int, int]]:
        with self._lock:
            return dict(self.latest_colors)

    def trigger_preview_ripple(self, u: float, v: float) -> None:
        """Spawn a smooth circular ripple at (u, v)."""
        with self._lock:
            theme = self.config.ripple_theme
            speed = self.config.effect_speed
        self.effects.spawn_ripple(u, v, theme=theme, speed_mult=speed, intensity=1.15)

    def run_rainbow_sweep(self, duration: float = 2.4) -> None:
        """Temporarily run a vivid horizontal rainbow wave across all LEDs to test hardware."""
        def _sweep() -> None:
            self._override_until = time.perf_counter() + duration + 0.15
            t_start = time.perf_counter()
            while (time.perf_counter() - t_start) < duration and not self._stop_evt.is_set():
                phase = (time.perf_counter() - t_start) / 1.2
                frame: Dict[Tuple[int, int], Tuple[int, int, int]] = {}
                for led in self.driver.leds:
                    c = hsv_to_rgb_vec(led.u - phase, 1.0, 1.0)
                    frame[(led.dev_idx, led.light_idx)] = (int(c[0]), int(c[1]), int(c[2]))
                with self._lock:
                    br = int(round((self.config.brightness / 100.0) * 255))
                    self.latest_colors = frame
                self.driver.set_frame(frame, brightness=br)
                time.sleep(1.0 / 35.0)
            self._override_until = 0.0
            self.engine.reset_smoothing()

        threading.Thread(target=_sweep, daemon=True).start()

    def flash_single_led(self, dev_idx: int, light_idx: int, duration: float = 1.6) -> None:
        """Flash one specific LED bright cyan to identify its physical location on the laptop."""
        def _flash() -> None:
            self._override_until = time.perf_counter() + duration + 0.1
            self.driver.highlight_single_led(dev_idx, light_idx, color=(0, 255, 255), bg=(8, 8, 14))
            frame = {
                (led.dev_idx, led.light_idx): (
                    (0, 255, 255) if (led.dev_idx == dev_idx and led.light_idx == light_idx) else (8, 8, 14)
                )
                for led in self.driver.leds
            }
            with self._lock:
                self.latest_colors = frame
            time.sleep(duration)
            self._override_until = 0.0
            self.engine.reset_smoothing()

        threading.Thread(target=_flash, daemon=True).start()

    def _snapshot_config(self) -> Tuple[SyncConfig, bool, bool]:
        with self._lock:
            # Fast shallow copy + dict copy of custom_leds (avoids copying presets every frame)
            cfg = SyncConfig(
                monitor=self.config.monitor,
                sync_mode=self.config.sync_mode,
                chassis_mode=self.config.chassis_mode,
                ripple_theme=self.config.ripple_theme,
                key_ripple_overlay=self.config.key_ripple_overlay,
                effect_speed=self.config.effect_speed,
                brightness=self.config.brightness,
                vibrance=self.config.vibrance,
                smoothing=self.config.smoothing,
                dark_floor=self.config.dark_floor,
                fps=self.config.fps,
                crop_black_bars=self.config.crop_black_bars,
                midtone_lift=self.config.midtone_lift,
                emoji_name=self.config.emoji_name,
                emoji_animate=self.config.emoji_animate,
                emoji_bg_mode=self.config.emoji_bg_mode,
                custom_leds=dict(self.config.custom_leds),
            )
            active = self._running
            overridden = time.perf_counter() < self._override_until
        return cfg, active, overridden

    def _loop(self) -> None:
        fps_frames = 0
        fps_t0 = time.perf_counter()

        while not self._stop_evt.is_set():
            t0 = time.perf_counter()
            cfg, active, overridden = self._snapshot_config()
            interval = 1.0 / max(5, min(60, cfg.fps))

            if overridden:
                self.status_text = "Hardware test active..."
                time.sleep(0.04)
                continue

            if not active:
                self.status_text = "Paused"
                self.measured_fps = 0.0
                time.sleep(0.10)
                continue

            mode = cfg.sync_mode
            mode_title = next((lbl for k, lbl in ALL_MODES if k == mode), mode)

            if mode in SCREEN_MODES:
                small = self.engine.grab_small_rgb(cfg.monitor)
                if small is None:
                    err = self.engine.last_error or "Capture unavailable"
                    self.status_text = f"Waiting for desktop ({err[:44]})"
                    self.measured_fps = 0.0
                    time.sleep(0.35)
                    continue

                if mode == "screen_wave":
                    work = self.engine._crop_letterbox(small) if cfg.crop_black_bars else small
                    raw_wave = self.effects.render_screen_wave(work, cfg.effect_speed, cfg.vibrance)
                    if cfg.chassis_mode == "off":
                        raw_wave[self.effects.is_chassis] = 0.0
                    lift = max(0.45, min(1.5, float(cfg.midtone_lift)))
                    lifted = np.power(np.clip(raw_wave / 255.0, 0.0, 1.0), lift) * 255.0
                    frame = {
                        self.effects.keys_list[i]: (
                            int(round(lifted[i, 0])),
                            int(round(lifted[i, 1])),
                            int(round(lifted[i, 2])),
                        )
                        for i in range(self.effects.n_leds)
                    }
                elif mode == "screen_ripple":
                    base_cfg = copy.copy(cfg)
                    base_cfg.sync_mode = "per_key"
                    frame = self.engine.process_frame(small, self.driver.leds, base_cfg)
                    frame = {k: (int(c[0] * 0.62), int(c[1] * 0.62), int(c[2] * 0.62)) for k, c in frame.items()}
                    self.effects.detect_screen_motion_ripples(small, cfg.effect_speed, cfg.ripple_theme)
                else:
                    frame = self.engine.process_frame(small, self.driver.leds, cfg)

                frame = self.effects.apply_ripple_overlay(
                    frame=frame,
                    speed=cfg.effect_speed,
                    theme=cfg.ripple_theme,
                    enable_keypress_ripples=cfg.key_ripple_overlay,
                    midtone_lift=cfg.midtone_lift,
                    chassis_off=(cfg.chassis_mode == "off"),
                )
                source_lbl = self.engine.active_monitor_label or cfg.monitor

            elif mode == "emoji":
                screen_bg = None
                if cfg.emoji_bg_mode == "screen":
                    small = self.engine.grab_small_rgb(cfg.monitor)
                    if small is not None:
                        bg_cfg = copy.copy(cfg)
                        bg_cfg.sync_mode = "per_key"
                        screen_bg = self.engine.process_frame(small, self.driver.leds, bg_cfg)

                frame = render_emoji_frame(
                    emoji_key=cfg.emoji_name,
                    leds=self.driver.leds,
                    speed=cfg.effect_speed,
                    animate=cfg.emoji_animate,
                    bg_mode=cfg.emoji_bg_mode,
                    chassis_mode=cfg.chassis_mode,
                    midtone_lift=cfg.midtone_lift,
                    screen_bg_frame=screen_bg,
                )
                frame = self.effects.apply_ripple_overlay(
                    frame=frame,
                    speed=cfg.effect_speed,
                    theme=cfg.ripple_theme,
                    enable_keypress_ripples=cfg.key_ripple_overlay,
                    midtone_lift=cfg.midtone_lift,
                    chassis_off=(cfg.chassis_mode == "off"),
                )
                em_spec = EMOJI_BY_KEY.get(cfg.emoji_name, EMOJI_LIST[0])
                source_lbl = f"Emoji: {em_spec.label}"

            elif mode == "custom":
                frame = render_custom_led_frame(
                    custom_colors=cfg.custom_leds,
                    leds=self.driver.leds,
                    chassis_mode=cfg.chassis_mode,
                    midtone_lift=cfg.midtone_lift,
                )
                frame = self.effects.apply_ripple_overlay(
                    frame=frame,
                    speed=cfg.effect_speed,
                    theme=cfg.ripple_theme,
                    enable_keypress_ripples=cfg.key_ripple_overlay,
                    midtone_lift=cfg.midtone_lift,
                    chassis_off=(cfg.chassis_mode == "off"),
                )
                painted = len(cfg.custom_leds)
                source_lbl = f"Custom Per-LED ({painted} lit)"

            else:
                frame = self.effects.render_standalone_mode(
                    mode=mode,
                    speed=cfg.effect_speed,
                    ripple_theme=cfg.ripple_theme,
                    dark_floor=cfg.dark_floor,
                    smoothing=cfg.smoothing,
                    midtone_lift=cfg.midtone_lift,
                    chassis_mode=cfg.chassis_mode,
                    key_ripple_overlay=cfg.key_ripple_overlay,
                )
                source_lbl = mode_title

            br = int(round((cfg.brightness / 100.0) * 255))
            self.driver.set_frame(frame, brightness=br)

            with self._lock:
                self.latest_colors = frame

            fps_frames += 1
            now = time.perf_counter()
            if (now - fps_t0) >= 0.75:
                self.measured_fps = fps_frames / (now - fps_t0)
                fps_frames = 0
                fps_t0 = now

            hw_lbl = "Hardware Live" if self.driver.is_connected else "Preview Only"
            self.status_text = f"{hw_lbl}  •  {source_lbl}  •  {self.measured_fps:.1f} FPS"

            elapsed = time.perf_counter() - t0
            sleep_for = interval - elapsed
            if sleep_for > 0.001:
                self._stop_evt.wait(sleep_for)


class AlienSyncApp:
    """Sleek dark-mode Alienware RGB Studio with Sync, Animated Emojis & Per-LED Painter."""

    BG = "#0B0E14"
    CARD = "#131924"
    BORDER = "#222D40"
    TEXT = "#E6EDF7"
    MUTED = "#8A9BB5"
    ACCENT = "#00E5FF"
    ACCENT_DARK = "#009BB0"

    def __init__(
        self,
        driver: LightFXDriver,
        worker: SyncWorker,
        config: SyncConfig,
        start_minimized: bool = False,
        wake_msg_id: int = 0,
    ) -> None:
        self.driver = driver
        self.worker = worker
        self.config = config
        self.monitors: List[MonitorDescriptor] = list_monitors()

        self.paint_mode: bool = (config.sync_mode == "custom")
        self.brush_rgb: Tuple[int, int, int] = (0, 229, 255)
        self._last_painted_led: Optional[Tuple[int, int]] = None
        self._tray_notified: bool = False
        self._closing: bool = False
        self._hidden_in_tray: bool = False
        self._win_hicon: Optional[int] = None

        self.root = tk.Tk()
        self.root.title("AlienSync — Alienware x16 R2 RGB Studio")
        self.root.configure(bg=self.BG)
        self.root.geometry("860x795")
        self.root.minsize(800, 735)
        self.root.protocol("WM_DELETE_WINDOW", self._on_window_close_btn)
        self.root.bind("<Unmap>", self._on_window_unmap)

        self._style_ttk()
        self._kb_rects: Dict[Tuple[int, int], int] = {}
        self._chassis_rects: Dict[int, int] = {}
        self._hitboxes: List[Tuple[float, float, float, float, LedInfo]] = []
        self._emoji_buttons: Dict[str, tk.Button] = {}
        self._build_ui()
        self._apply_window_icon()
        self._update_canvas_hint()

        # Start native Windows System Tray icon
        self.tray = WindowsTrayIcon(
            tooltip="AlienSync — Alienware x16 R2 RGB Studio",
            on_show=lambda: self._dispatch_ui(self.show_window),
            on_toggle_pause=lambda: self._dispatch_ui(self._on_toggle_sync),
            on_quick_mode=lambda m, e: self._dispatch_ui(lambda: self._apply_tray_quick_mode(m, e)),
            on_quit=lambda: self._dispatch_ui(self.quit_app),
            is_paused_fn=lambda: not self.worker.is_running,
            wake_msg_id=wake_msg_id,
        )
        self.tray.start()

        if start_minimized:
            self._hidden_in_tray = True
            self.root.withdraw()

        self._schedule_preview_tick()

    def _dispatch_ui(self, fn) -> None:
        if self._closing:
            return
        try:
            self.root.after(0, fn)
        except Exception:
            pass

    def _apply_window_icon(self) -> None:
        """Apply custom glowing cyan AlienSync HICON to the Tk window titlebar & taskbar."""
        try:
            self.root.update_idletasks()
            user32 = ctypes.windll.user32
            user32.GetParent.argtypes = [ctypes.c_void_p]
            user32.GetParent.restype = ctypes.c_void_p
            user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
            user32.SendMessageW.restype = ctypes.c_ssize_t
            hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            hicon = create_aliensync_hicon(32)
            if hicon:
                self._win_hicon = hicon
                WM_SETICON = 0x0080
                user32.SendMessageW(hwnd, WM_SETICON, 0, hicon)
                user32.SendMessageW(hwnd, WM_SETICON, 1, hicon)
        except Exception:
            pass

    def hide_to_tray(self, notify: bool = True) -> None:
        if self._closing:
            return
        self._hidden_in_tray = True
        try:
            self.root.withdraw()
        except Exception:
            pass
        if notify and not self._tray_notified:
            self._tray_notified = True
            self.tray.show_balloon(
                "AlienSync minimized to tray",
                "RGB sync continues in the background. Click the tray icon to reopen, or right-click to Quit.",
            )

    def show_window(self) -> None:
        if self._closing:
            return
        self._hidden_in_tray = False
        try:
            self.root.deiconify()
            self.root.state("normal")
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(120, lambda: self.root.attributes("-topmost", False))
            self.root.focus_force()
        except Exception:
            pass

    def _on_window_unmap(self, evt: tk.Event) -> None:
        if self._closing or evt.widget is not self.root:
            return
        if self.config.minimize_to_tray and not self._hidden_in_tray:
            try:
                if self.root.state() == "iconic":
                    self.root.after(10, lambda: self.hide_to_tray(notify=True))
            except Exception:
                pass

    def _on_window_close_btn(self) -> None:
        if self.config.minimize_to_tray:
            self.hide_to_tray(notify=True)
        else:
            self.quit_app()

    def _apply_tray_quick_mode(self, mode_key: str, emoji_key: Optional[str]) -> None:
        if emoji_key:
            self._select_emoji(emoji_key)
        else:
            self._switch_mode(mode_key)
            if mode_key == "custom":
                self.paint_mode = True
                self._update_canvas_hint()

    def _style_ttk(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "TCombobox",
            fieldbackground="#182030",
            background="#182030",
            foreground=self.TEXT,
            arrowcolor=self.ACCENT,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", "#182030")],
            selectbackground=[("readonly", "#182030")],
        )
        style.configure("TNotebook", background=self.BG, borderwidth=0)
        style.configure(
            "TNotebook.Tab",
            background="#151D2B",
            foreground=self.MUTED,
            padding=(16, 7),
            font=("Segoe UI", 9, "bold"),
            borderwidth=0,
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", self.CARD)],
            foreground=[("selected", self.ACCENT)],
        )

    def _build_ui(self) -> None:
        # Header bar
        hdr = tk.Frame(self.root, bg=self.BG, padx=18, pady=10)
        hdr.pack(fill="x")

        title_col = tk.Frame(hdr, bg=self.BG)
        title_col.pack(side="left")
        tk.Label(
            title_col,
            text="ALIENSYNC",
            font=("Segoe UI", 16, "bold"),
            fg=self.ACCENT,
            bg=self.BG,
        ).pack(anchor="w")
        tk.Label(
            title_col,
            text=f"Alienware x16 R2 RGB Studio  •  {len(self.driver.keyboard_leds)} Keys + {len(self.driver.chassis_leds)} Chassis LEDs ({self.driver.version})",
            font=("Segoe UI", 9),
            fg=self.MUTED,
            bg=self.BG,
        ).pack(anchor="w")

        btn_col = tk.Frame(hdr, bg=self.BG)
        btn_col.pack(side="right")

        tk.Button(
            btn_col,
            text="Ripple Pulse",
            command=lambda: self.worker.trigger_preview_ripple(0.5, 0.5),
            font=("Segoe UI", 9, "bold"),
            bg="#1D2738",
            fg=self.ACCENT,
            activebackground="#28364D",
            activeforeground=self.ACCENT,
            relief="flat",
            padx=11,
            pady=6,
            cursor="hand2",
        ).pack(side="left", padx=(0, 8))

        self.test_btn = tk.Button(
            btn_col,
            text="Rainbow Test",
            command=self._on_rainbow_test,
            font=("Segoe UI", 9, "bold"),
            bg="#1D2738",
            fg=self.TEXT,
            activebackground="#28364D",
            activeforeground=self.TEXT,
            relief="flat",
            padx=11,
            pady=6,
            cursor="hand2",
        )
        self.test_btn.pack(side="left", padx=(0, 8))

        self.toggle_btn = tk.Button(
            btn_col,
            text="Pause",
            command=self._on_toggle_sync,
            font=("Segoe UI", 10, "bold"),
            bg=self.ACCENT,
            fg="#061018",
            activebackground=self.ACCENT_DARK,
            activeforeground="#FFFFFF",
            relief="flat",
            padx=14,
            pady=6,
            cursor="hand2",
        )
        self.toggle_btn.pack(side="left", padx=(0, 8))

        tk.Button(
            btn_col,
            text="Quit",
            command=self.quit_app,
            font=("Segoe UI", 9, "bold"),
            bg="#351924",
            fg="#FF7A95",
            activebackground="#4A2232",
            activeforeground="#FFFFFF",
            relief="flat",
            padx=11,
            pady=6,
            cursor="hand2",
        ).pack(side="left")

        # Status bar
        status_bar = tk.Frame(self.root, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1, padx=14, pady=6)
        status_bar.pack(fill="x", padx=18, pady=(0, 10))
        self.status_dot = tk.Label(status_bar, text="●", font=("Segoe UI", 11), fg=self.ACCENT, bg=self.CARD)
        self.status_dot.pack(side="left", padx=(0, 8))
        self.status_lbl = tk.Label(status_bar, text="Initializing...", font=("Segoe UI", 9), fg=self.TEXT, bg=self.CARD)
        self.status_lbl.pack(side="left")

        # Live Interactive RGB Preview Card (shared across all 3 tabs — also serves as the Per-LED Painter canvas!)
        prev_card = tk.Frame(self.root, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1, padx=14, pady=10)
        prev_card.pack(fill="x", padx=18, pady=(0, 10))

        prev_hdr = tk.Frame(prev_card, bg=self.CARD)
        prev_hdr.pack(fill="x", pady=(0, 5))
        tk.Label(prev_hdr, text="LIVE INTERACTIVE RGB DECK", font=("Segoe UI", 9, "bold"), fg=self.MUTED, bg=self.CARD).pack(side="left")
        self.canvas_hint_lbl = tk.Label(prev_hdr, text="", font=("Segoe UI", 8, "bold"), fg=self.MUTED, bg=self.CARD)
        self.canvas_hint_lbl.pack(side="right")

        self.canvas = tk.Canvas(prev_card, width=790, height=220, bg="#080B10", highlightthickness=0, cursor="hand2")
        self.canvas.pack(fill="x")
        self._build_preview_canvas()

        # Unified pointer bindings for smooth click + drag painting OR ripple/identify clicks
        self.canvas.bind("<Button-1>", self._on_canvas_left_down)
        self.canvas.bind("<B1-Motion>", self._on_canvas_left_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_canvas_release)
        self.canvas.bind("<Button-3>", self._on_canvas_right_down)
        self.canvas.bind("<B3-Motion>", self._on_canvas_right_drag)
        self.canvas.bind("<ButtonRelease-3>", self._on_canvas_release)

        # Tabbed Studio Area
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=18, pady=(0, 14))
        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        self.tab_sync = tk.Frame(self.notebook, bg=self.BG)
        self.tab_emoji = tk.Frame(self.notebook, bg=self.BG)
        self.tab_paint = tk.Frame(self.notebook, bg=self.BG)

        self.notebook.add(self.tab_sync, text="  Sync & Effects  ")
        self.notebook.add(self.tab_emoji, text="  Emoji Display  ")
        self.notebook.add(self.tab_paint, text="  Custom Per-LED Painter  ")

        self._build_sync_tab()
        self._build_emoji_tab()
        self._build_painter_tab()

        # Open directly on matching tab if saved mode is emoji or custom
        if self.config.sync_mode == "emoji":
            self.notebook.select(self.tab_emoji)
        elif self.config.sync_mode == "custom":
            self.notebook.select(self.tab_paint)

    # ------------------------------------------------------------------
    # Tab 1: Sync & Effects
    # ------------------------------------------------------------------
    def _build_sync_tab(self) -> None:
        body = tk.Frame(self.tab_sync, bg=self.BG, pady=8)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)

        left = tk.Frame(body, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1, padx=14, pady=12)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        right = tk.Frame(body, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1, padx=14, pady=12)
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        tk.Label(left, text="MODE & DISPLAY", font=("Segoe UI", 9, "bold"), fg=self.ACCENT, bg=self.CARD).pack(anchor="w", pady=(0, 6))

        tk.Label(left, text=f"Lighting / Sync Mode ({len(ALL_MODES)} Modes)", font=("Segoe UI", 9), fg=self.MUTED, bg=self.CARD).pack(anchor="w")
        self.mode_var = tk.StringVar()
        mode_labels = [lbl for _, lbl in ALL_MODES]
        self.mode_combo = ttk.Combobox(left, textvariable=self.mode_var, values=mode_labels, state="readonly")
        self.mode_combo.pack(fill="x", pady=(2, 8))
        cur_mode_lbl = next((lbl for k, lbl in ALL_MODES if k == self.config.sync_mode), mode_labels[0])
        self.mode_var.set(cur_mode_lbl)
        self.mode_combo.bind("<<ComboboxSelected>>", self._on_mode_change)

        tk.Label(left, text="Target Monitor (for Screen Sync modes)", font=("Segoe UI", 9), fg=self.MUTED, bg=self.CARD).pack(anchor="w")
        mon_row = tk.Frame(left, bg=self.CARD)
        mon_row.pack(fill="x", pady=(2, 8))
        self.monitor_var = tk.StringVar()
        self.monitor_combo = ttk.Combobox(mon_row, textvariable=self.monitor_var, state="readonly")
        self.monitor_combo.pack(side="left", fill="x", expand=True)
        self.monitor_combo.bind("<<ComboboxSelected>>", self._on_monitor_change)
        tk.Button(
            mon_row,
            text="Refresh",
            command=self._refresh_monitors,
            bg="#1D2738",
            fg=self.TEXT,
            relief="flat",
            font=("Segoe UI", 8),
            padx=8,
            cursor="hand2",
        ).pack(side="left", padx=(6, 0))
        self._populate_monitors()

        tk.Label(left, text="Chassis / Stadium / Touchpad Mode", font=("Segoe UI", 9), fg=self.MUTED, bg=self.CARD).pack(anchor="w")
        self.chassis_var = tk.StringVar()
        ch_labels = [lbl for _, lbl in CHASSIS_MODES]
        self.chassis_combo = ttk.Combobox(left, textvariable=self.chassis_var, values=ch_labels, state="readonly")
        self.chassis_combo.pack(fill="x", pady=(2, 8))
        cur_ch_lbl = next((lbl for k, lbl in CHASSIS_MODES if k == self.config.chassis_mode), ch_labels[0])
        self.chassis_var.set(cur_ch_lbl)
        self.chassis_combo.bind("<<ComboboxSelected>>", self._on_chassis_change)

        tk.Label(left, text="Ripple & Accent Color Theme", font=("Segoe UI", 9), fg=self.MUTED, bg=self.CARD).pack(anchor="w")
        self.theme_var = tk.StringVar()
        theme_labels = [lbl for _, lbl in RIPPLE_THEMES]
        self.theme_combo = ttk.Combobox(left, textvariable=self.theme_var, values=theme_labels, state="readonly")
        self.theme_combo.pack(fill="x", pady=(2, 10))
        cur_theme_lbl = next((lbl for k, lbl in RIPPLE_THEMES if k == self.config.ripple_theme), theme_labels[0])
        self.theme_var.set(cur_theme_lbl)
        self.theme_combo.bind("<<ComboboxSelected>>", self._on_theme_change)

        self.ripple_overlay_var = tk.BooleanVar(value=self.config.key_ripple_overlay)
        tk.Checkbutton(
            left,
            text="Smooth Keypress Ripple Overlay (works in ANY mode!)",
            variable=self.ripple_overlay_var,
            command=self._on_ripple_overlay_toggle,
            bg=self.CARD,
            fg=self.ACCENT,
            selectcolor="#182030",
            activebackground=self.CARD,
            activeforeground=self.ACCENT,
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor="w", pady=(0, 4))

        self.crop_var = tk.BooleanVar(value=self.config.crop_black_bars)
        tk.Checkbutton(
            left,
            text="Auto-crop movie black bars (letterbox)",
            variable=self.crop_var,
            command=self._on_crop_toggle,
            bg=self.CARD,
            fg=self.TEXT,
            selectcolor="#182030",
            activebackground=self.CARD,
            activeforeground=self.TEXT,
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(0, 4))

        self.tray_var = tk.BooleanVar(value=self.config.minimize_to_tray)
        tk.Checkbutton(
            left,
            text="Minimize to system tray on close / minimize",
            variable=self.tray_var,
            command=self._on_tray_toggle,
            bg=self.CARD,
            fg=self.TEXT,
            selectcolor="#182030",
            activebackground=self.CARD,
            activeforeground=self.TEXT,
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(0, 4))

        self.autostart_var = tk.BooleanVar(value=get_autostart_enabled())
        tk.Checkbutton(
            left,
            text="Start silently in tray with Windows",
            variable=self.autostart_var,
            command=self._on_autostart_toggle,
            bg=self.CARD,
            fg=self.TEXT,
            selectcolor="#182030",
            activebackground=self.CARD,
            activeforeground=self.TEXT,
            font=("Segoe UI", 9),
        ).pack(anchor="w")

        # Right card: sliders
        tk.Label(right, text="COLOR, SPEED & MOTION TUNING", font=("Segoe UI", 9, "bold"), fg=self.ACCENT, bg=self.CARD).pack(anchor="w", pady=(0, 4))

        self._add_slider(right, "Brightness", 10, 100, self.config.brightness, 1, "%", lambda v: self._set_cfg("brightness", int(v)))
        self._add_slider(right, "Effect / Ripple / Emoji Speed", 0.25, 2.50, self.config.effect_speed, 0.05, "x", lambda v: self._set_cfg("effect_speed", round(float(v), 2)))
        self._add_slider(right, "Vibrance (Screen Saturation Boost)", 0.5, 2.5, self.config.vibrance, 0.05, "x", lambda v: self._set_cfg("vibrance", round(float(v), 2)))
        self._add_slider(right, "Temporal Smoothing", 0.0, 0.90, self.config.smoothing, 0.05, "", lambda v: self._set_cfg("smoothing", round(float(v), 2)))
        self._add_slider(right, "Target Update Rate", 15, 60, self.config.fps, 1, " FPS", lambda v: self._set_cfg("fps", int(v)))
        self._add_slider(right, "Dark Scene Floor", 0, 25, self.config.dark_floor, 1, "%", lambda v: self._set_cfg("dark_floor", int(v)))

    # ------------------------------------------------------------------
    # Tab 2: Emoji Display (Animated Pixel-Art Gallery)
    # ------------------------------------------------------------------
    def _build_emoji_tab(self) -> None:
        outer = tk.Frame(self.tab_emoji, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1, padx=16, pady=12)
        outer.pack(fill="both", expand=True, pady=8)

        top_row = tk.Frame(outer, bg=self.CARD)
        top_row.pack(fill="x", pady=(0, 10))
        tk.Label(
            top_row,
            text="PIXEL-ART EMOJI GALLERY — Click any icon to display it live on your keyboard & stadium ring",
            font=("Segoe UI", 9, "bold"),
            fg=self.ACCENT,
            bg=self.CARD,
        ).pack(side="left")

        grid_frame = tk.Frame(outer, bg=self.CARD)
        grid_frame.pack(fill="both", expand=True, pady=(0, 12))
        for col in range(4):
            grid_frame.columnconfigure(col, weight=1)

        self._emoji_buttons.clear()
        for idx, spec in enumerate(EMOJI_LIST):
            r = idx // 4
            c = idx % 4
            accent_hex = _rgb_to_hex(spec.chassis_rgb)
            btn = tk.Button(
                grid_frame,
                text=f"●  {spec.label}",
                command=lambda k=spec.key: self._select_emoji(k),
                font=("Segoe UI", 9, "bold"),
                bg="#182132",
                fg=accent_hex,
                activebackground="#24324B",
                activeforeground=accent_hex,
                relief="flat",
                padx=10,
                pady=11,
                anchor="w",
                cursor="hand2",
            )
            btn.grid(row=r, column=c, sticky="nsew", padx=5, pady=5)
            self._emoji_buttons[spec.key] = btn

        self._highlight_active_emoji_btn()

        # Bottom controls for Emoji Display
        ctrl = tk.Frame(outer, bg="#0F1520", highlightbackground=self.BORDER, highlightthickness=1, padx=12, pady=10)
        ctrl.pack(fill="x")

        self.emoji_anim_var = tk.BooleanVar(value=self.config.emoji_animate)
        tk.Checkbutton(
            ctrl,
            text="Animate Emoji (heartbeat, flicker, blink, surge)",
            variable=self.emoji_anim_var,
            command=self._on_emoji_anim_toggle,
            bg="#0F1520",
            fg=self.TEXT,
            selectcolor="#182030",
            activebackground="#0F1520",
            activeforeground=self.TEXT,
            font=("Segoe UI", 9),
        ).pack(side="left", padx=(0, 16))

        tk.Label(ctrl, text="Background:", font=("Segoe UI", 9), fg=self.MUTED, bg="#0F1520").pack(side="left", padx=(0, 6))
        self.emoji_bg_var = tk.StringVar()
        bg_labels = [lbl for _, lbl in EMOJI_BG_MODES]
        self.emoji_bg_combo = ttk.Combobox(ctrl, textvariable=self.emoji_bg_var, values=bg_labels, state="readonly", width=26)
        self.emoji_bg_combo.pack(side="left", padx=(0, 12))
        cur_bg_lbl = next((lbl for k, lbl in EMOJI_BG_MODES if k == self.config.emoji_bg_mode), bg_labels[1])
        self.emoji_bg_var.set(cur_bg_lbl)
        self.emoji_bg_combo.bind("<<ComboboxSelected>>", self._on_emoji_bg_change)

        tk.Button(
            ctrl,
            text="Customize in Per-LED Painter  ->",
            command=self._load_current_emoji_into_painter,
            font=("Segoe UI", 9, "bold"),
            bg=self.ACCENT,
            fg="#061018",
            activebackground=self.ACCENT_DARK,
            activeforeground="#FFFFFF",
            relief="flat",
            padx=12,
            pady=5,
            cursor="hand2",
        ).pack(side="right")

    # ------------------------------------------------------------------
    # Tab 3: Custom Per-LED Painter (Self-Defined LED Studio)
    # ------------------------------------------------------------------
    def _build_painter_tab(self) -> None:
        outer = tk.Frame(self.tab_paint, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1, padx=16, pady=12)
        outer.pack(fill="both", expand=True, pady=8)

        # Top bar: Brush Picker + Quick Color Swatches
        brush_bar = tk.Frame(outer, bg=self.CARD)
        brush_bar.pack(fill="x", pady=(0, 10))

        tk.Label(brush_bar, text="ACTIVE BRUSH:", font=("Segoe UI", 9, "bold"), fg=self.ACCENT, bg=self.CARD).pack(side="left", padx=(0, 8))
        self.brush_swatch = tk.Label(
            brush_bar,
            text="   ",
            bg=_rgb_to_hex(self.brush_rgb),
            width=4,
            relief="solid",
            bd=1,
        )
        self.brush_swatch.pack(side="left", padx=(0, 8))

        tk.Button(
            brush_bar,
            text="Pick Custom Color...",
            command=self._pick_brush_color,
            font=("Segoe UI", 9, "bold"),
            bg="#1D2738",
            fg=self.TEXT,
            activebackground="#28364D",
            activeforeground=self.TEXT,
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
        ).pack(side="left", padx=(0, 12))

        self.paint_active_btn = tk.Button(
            brush_bar,
            text="Activate Custom Paint Mode",
            command=self._activate_custom_paint_mode,
            font=("Segoe UI", 9, "bold"),
            bg=self.ACCENT,
            fg="#061018",
            activebackground=self.ACCENT_DARK,
            activeforeground="#FFFFFF",
            relief="flat",
            padx=12,
            pady=4,
            cursor="hand2",
        )
        self.paint_active_btn.pack(side="right")

        # Quick Palette Row
        swatch_row = tk.Frame(outer, bg="#0F1520", highlightbackground=self.BORDER, highlightthickness=1, padx=10, pady=8)
        swatch_row.pack(fill="x", pady=(0, 10))
        tk.Label(swatch_row, text="Quick Palette:", font=("Segoe UI", 8, "bold"), fg=self.MUTED, bg="#0F1520").pack(side="left", padx=(0, 8))
        for name, rgb in QUICK_SWATCHES:
            bg_hex = _rgb_to_hex(rgb)
            fg_hex = "#080B10" if (rgb[0] * 0.3 + rgb[1] * 0.6 + rgb[2] * 0.1) > 135 else "#E6EDF7"
            txt = "Off" if name == "Off" else ""
            tk.Button(
                swatch_row,
                text=txt,
                width=3 if not txt else 4,
                bg=bg_hex,
                fg=fg_hex,
                activebackground=bg_hex,
                relief="flat",
                font=("Segoe UI", 7, "bold"),
                command=lambda c=rgb: self._set_brush_rgb(c),
                cursor="hand2",
            ).pack(side="left", padx=3)

        # Quick Fill & Snapshot Actions
        act_row = tk.Frame(outer, bg=self.CARD)
        act_row.pack(fill="x", pady=(0, 12))

        actions = [
            ("Fill All LEDs", lambda: self._fill_leds("all")),
            ("Fill Keyboard", lambda: self._fill_leds("keyboard")),
            ("Fill Chassis", lambda: self._fill_leds("chassis")),
            ("Clear All (Off)", self._clear_all_custom_leds),
            ("Grab Current Live Frame", self._grab_live_frame_to_painter),
            ("Load Current Emoji", self._load_current_emoji_into_painter),
        ]
        for label, cmd in actions:
            tk.Button(
                act_row,
                text=label,
                command=cmd,
                font=("Segoe UI", 8, "bold"),
                bg="#1D2738",
                fg=self.TEXT,
                activebackground="#28364D",
                activeforeground=self.TEXT,
                relief="flat",
                padx=9,
                pady=6,
                cursor="hand2",
            ).pack(side="left", padx=(0, 6))

        # Presets Manager (Save / Load / Delete named per-LED designs)
        preset_card = tk.Frame(outer, bg="#0F1520", highlightbackground=self.BORDER, highlightthickness=1, padx=12, pady=10)
        preset_card.pack(fill="x", pady=(0, 8))

        tk.Label(preset_card, text="CUSTOM LED PRESETS", font=("Segoe UI", 9, "bold"), fg=self.ACCENT, bg="#0F1520").pack(anchor="w", pady=(0, 6))

        save_row = tk.Frame(preset_card, bg="#0F1520")
        save_row.pack(fill="x", pady=(0, 6))
        tk.Label(save_row, text="Save As:", font=("Segoe UI", 9), fg=self.MUTED, bg="#0F1520").pack(side="left", padx=(0, 6))
        self.preset_name_var = tk.StringVar(value="My Custom Layout")
        tk.Entry(
            save_row,
            textvariable=self.preset_name_var,
            bg="#182030",
            fg=self.TEXT,
            insertbackground=self.ACCENT,
            relief="flat",
            font=("Segoe UI", 9),
            width=26,
        ).pack(side="left", padx=(0, 8), ipady=3)
        tk.Button(
            save_row,
            text="Save Preset",
            command=self._save_custom_preset,
            font=("Segoe UI", 9, "bold"),
            bg=self.ACCENT,
            fg="#061018",
            relief="flat",
            padx=12,
            pady=3,
            cursor="hand2",
        ).pack(side="left")

        load_row = tk.Frame(preset_card, bg="#0F1520")
        load_row.pack(fill="x")
        tk.Label(load_row, text="Saved:", font=("Segoe UI", 9), fg=self.MUTED, bg="#0F1520").pack(side="left", padx=(0, 14))
        self.preset_select_var = tk.StringVar()
        self.preset_combo = ttk.Combobox(load_row, textvariable=self.preset_select_var, state="readonly", width=26)
        self.preset_combo.pack(side="left", padx=(0, 8))
        tk.Button(
            load_row,
            text="Load",
            command=self._load_custom_preset,
            font=("Segoe UI", 9, "bold"),
            bg="#1D2738",
            fg=self.TEXT,
            relief="flat",
            padx=12,
            pady=3,
            cursor="hand2",
        ).pack(side="left", padx=(0, 6))
        tk.Button(
            load_row,
            text="Delete",
            command=self._delete_custom_preset,
            font=("Segoe UI", 9),
            bg="#351924",
            fg="#FF7A95",
            relief="flat",
            padx=10,
            pady=3,
            cursor="hand2",
        ).pack(side="left")
        self._refresh_preset_dropdown()

        # Helpful hint footer
        tk.Label(
            outer,
            text="Tip: Left-click or click-and-drag across ANY key or Chassis #1-#10 box above to paint live on your x16 R2. Right-click erases.",
            font=("Segoe UI", 8),
            fg=self.MUTED,
            bg=self.CARD,
        ).pack(anchor="w", pady=(4, 0))

    def _add_slider(
        self,
        parent: tk.Widget,
        label: str,
        mn: float,
        mx: float,
        init: float,
        res: float,
        suffix: str,
        callback,
    ) -> None:
        row = tk.Frame(parent, bg=self.CARD)
        row.pack(fill="x", pady=(1, 0))
        tk.Label(row, text=label, font=("Segoe UI", 9), fg=self.MUTED, bg=self.CARD).pack(side="left")
        fmt = "{:.2f}" if isinstance(res, float) and res < 1 else "{:.0f}"
        val_lbl = tk.Label(row, text=f"{fmt.format(init)}{suffix}", font=("Segoe UI", 9, "bold"), fg=self.TEXT, bg=self.CARD)
        val_lbl.pack(side="right")

        def _changed(v_str: str) -> None:
            v = float(v_str)
            val_lbl.configure(text=f"{fmt.format(v)}{suffix}")
            callback(v)

        scale = tk.Scale(
            parent,
            from_=mn,
            to=mx,
            resolution=res,
            orient="horizontal",
            showvalue=False,
            bg=self.CARD,
            fg=self.ACCENT,
            troughcolor="#1C2536",
            activebackground=self.ACCENT,
            highlightthickness=0,
            sliderrelief="flat",
            width=12,
            command=_changed,
        )
        scale.set(init)
        scale.pack(fill="x", pady=(0, 4))

    # ------------------------------------------------------------------
    # Interactive RGB Canvas (Preview + Click/Drag Per-LED Painter)
    # ------------------------------------------------------------------
    def _build_preview_canvas(self) -> None:
        self.canvas.delete("all")
        self._kb_rects.clear()
        self._chassis_rects.clear()
        self._hitboxes.clear()

        n_ch = max(1, len(self.driver.chassis_leds))
        pad_x = 18
        total_w = 754
        gap = 8
        box_w = (total_w - gap * (n_ch - 1)) / n_ch
        self.canvas.create_text(pad_x, 12, text="AW-ELC CHASSIS / STADIUM / LOGO (10 LEDs)", anchor="w", fill=self.MUTED, font=("Segoe UI", 7, "bold"))

        for i, led in enumerate(self.driver.chassis_leds):
            x0 = pad_x + i * (box_w + gap)
            y0 = 24
            x1 = x0 + box_w
            y1 = 46
            rect_id = self.canvas.create_rectangle(x0, y0, x1, y1, fill="#141C2B", outline="#28364D", width=1)
            self.canvas.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=f"#{i + 1}", fill="#B9C7DC", font=("Segoe UI", 8))
            self._chassis_rects[led.light_idx] = rect_id
            self._hitboxes.append((x0, y0, x1, y1, led))

        self.canvas.create_text(pad_x, 62, text="PER-KEY RGB KEYBOARD (88 LEDs)", anchor="w", fill=self.MUTED, font=("Segoe UI", 7, "bold"))
        min_c, max_c = 3, 19
        min_r, max_r = 1, 6
        cols = max_c - min_c + 1
        cell_w = total_w / cols
        cell_h = 22
        top_y = 74

        drawn_cells = set()
        for led in self.driver.keyboard_leds:
            if not led.grid_cells:
                continue
            cs = [c for c, _ in led.grid_cells]
            rs = [r for _, r in led.grid_cells]
            c0, c1 = min(cs), max(cs)
            r0, r1 = min(rs), max(rs)
            if (c0, r0, c1, r1) in drawn_cells:
                continue
            drawn_cells.add((c0, r0, c1, r1))

            x0 = pad_x + (c0 - min_c) * cell_w + 1.5
            y0 = top_y + (r0 - min_r) * cell_h + 1.5
            x1 = pad_x + (c1 - min_c + 1) * cell_w - 1.5
            y1 = top_y + (r1 - min_r + 1) * cell_h - 1.5
            rect_id = self.canvas.create_rectangle(x0, y0, x1, y1, fill="#141C2B", outline="#1F2A3C", width=1)
            short_lbl = led.name[:4] if led.name and not led.name.startswith("Key ") and not led.name.startswith("LED ") else ""
            if short_lbl:
                self.canvas.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=short_lbl, fill="#0D1117", font=("Segoe UI", 6, "bold"))
            self._kb_rects[(led.dev_idx, led.light_idx)] = rect_id
            self._hitboxes.append((x0, y0, x1, y1, led))

    def _find_led_at(self, x: float, y: float) -> Optional[LedInfo]:
        for x0, y0, x1, y1, led in self._hitboxes:
            if x0 <= x <= x1 and y0 <= y <= y1:
                return led
        return None

    def _paint_led(self, led: LedInfo, rgb: Tuple[int, int, int]) -> None:
        key = (led.dev_idx, led.light_idx)
        if key == self._last_painted_led:
            return
        self._last_painted_led = key

        # Auto-switch into Custom Per-LED Paint mode when user paints!
        if self.config.sync_mode != "custom":
            self._switch_mode("custom")

        sk = led_storage_key(led)
        if rgb == (0, 0, 0):
            self.config.custom_leds.pop(sk, None)
        else:
            self.config.custom_leds[sk] = [rgb[0], rgb[1], rgb[2]]
        self.worker.set_custom_led(sk, rgb)

        # Also paint paired wide-key secondary LED (e.g., lid 54 with 55, lid 81 with 80) so wide keys match!
        pair_map = {55: 54, 54: 55, 80: 81, 81: 80}
        if led.device_kind == "keyboard" and led.hardware_id in pair_map:
            pair_sk = f"kb:{pair_map[led.hardware_id]}"
            if rgb == (0, 0, 0):
                self.config.custom_leds.pop(pair_sk, None)
            else:
                self.config.custom_leds[pair_sk] = [rgb[0], rgb[1], rgb[2]]
            self.worker.set_custom_led(pair_sk, rgb)

    def _on_canvas_left_down(self, evt: tk.Event) -> None:
        self._last_painted_led = None
        led = self._find_led_at(evt.x, evt.y)
        if led is None:
            return
        if self.paint_mode:
            self._paint_led(led, self.brush_rgb)
            save_config(self.config)
        elif led.device_kind == "chassis":
            self.worker.flash_single_led(led.dev_idx, led.light_idx)
        else:
            self.worker.trigger_preview_ripple(led.u, led.v)

    def _on_canvas_left_drag(self, evt: tk.Event) -> None:
        if not self.paint_mode:
            return
        led = self._find_led_at(evt.x, evt.y)
        if led is not None:
            self._paint_led(led, self.brush_rgb)

    def _on_canvas_right_down(self, evt: tk.Event) -> None:
        if not self.paint_mode:
            return
        self._last_painted_led = None
        led = self._find_led_at(evt.x, evt.y)
        if led is not None:
            self._paint_led(led, (0, 0, 0))
            save_config(self.config)

    def _on_canvas_right_drag(self, evt: tk.Event) -> None:
        if not self.paint_mode:
            return
        led = self._find_led_at(evt.x, evt.y)
        if led is not None:
            self._paint_led(led, (0, 0, 0))

    def _on_canvas_release(self, _evt: tk.Event) -> None:
        if self._last_painted_led is not None:
            self._last_painted_led = None
            save_config(self.config)

    def _update_canvas_hint(self) -> None:
        if self.paint_mode:
            self.canvas_hint_lbl.configure(
                text="PAINT MODE ACTIVE — Click or drag any key / Chassis #1-#10 to paint  •  Right-click to erase",
                fg=self.ACCENT,
            )
        else:
            self.canvas_hint_lbl.configure(
                text="Click any key to trigger a ripple  •  Click Chassis #1-#10 to blink & identify it",
                fg=self.MUTED,
            )

    # ------------------------------------------------------------------
    # Event Handlers: Tabs, Modes, Emojis & Painter
    # ------------------------------------------------------------------
    def _on_tab_changed(self, _evt: object = None) -> None:
        sel = self.notebook.select()
        self.paint_mode = (sel == str(self.tab_paint))
        self._update_canvas_hint()

    def _switch_mode(self, mode_key: str) -> None:
        self._set_cfg("sync_mode", mode_key)
        lbl = next((l for k, l in ALL_MODES if k == mode_key), "")
        if lbl:
            self.mode_var.set(lbl)

    def _select_emoji(self, emoji_key: str) -> None:
        self._set_cfg("emoji_name", emoji_key)
        self._switch_mode("emoji")
        self._highlight_active_emoji_btn()

    def _highlight_active_emoji_btn(self) -> None:
        for key, btn in self._emoji_buttons.items():
            if key == self.config.emoji_name:
                btn.configure(bg="#263754", highlightbackground=self.ACCENT)
            else:
                btn.configure(bg="#182132")

    def _on_emoji_anim_toggle(self) -> None:
        self._set_cfg("emoji_animate", bool(self.emoji_anim_var.get()))

    def _on_emoji_bg_change(self, _evt: object = None) -> None:
        lbl = self.emoji_bg_var.get()
        match = next((k for k, l in EMOJI_BG_MODES if l == lbl), "glow")
        self._set_cfg("emoji_bg_mode", match)

    def _set_brush_rgb(self, rgb: Tuple[int, int, int]) -> None:
        self.brush_rgb = rgb
        self.brush_swatch.configure(bg=_rgb_to_hex(rgb))

    def _pick_brush_color(self) -> None:
        chosen = colorchooser.askcolor(color=_rgb_to_hex(self.brush_rgb), title="Choose LED Brush Color")
        if chosen and chosen[0] is not None:
            r, g, b = chosen[0]
            self._set_brush_rgb((int(r), int(g), int(b)))

    def _activate_custom_paint_mode(self) -> None:
        self.paint_mode = True
        self._switch_mode("custom")
        self._update_canvas_hint()

    def _fill_leds(self, target: str) -> None:
        self._activate_custom_paint_mode()
        for led in self.driver.leds:
            if target == "keyboard" and led.device_kind != "keyboard":
                continue
            if target == "chassis" and led.device_kind != "chassis":
                continue
            sk = led_storage_key(led)
            if self.brush_rgb == (0, 0, 0):
                self.config.custom_leds.pop(sk, None)
            else:
                self.config.custom_leds[sk] = list(self.brush_rgb)
        self.worker.set_custom_leds_bulk(self.config.custom_leds)
        save_config(self.config)

    def _clear_all_custom_leds(self) -> None:
        self._activate_custom_paint_mode()
        self.config.custom_leds.clear()
        self.worker.set_custom_leds_bulk({})
        save_config(self.config)

    def _grab_live_frame_to_painter(self) -> None:
        snap = self.worker.get_latest_colors_copy()
        new_map: Dict[str, List[int]] = {}
        for led in self.driver.leds:
            rgb = snap.get((led.dev_idx, led.light_idx), (0, 0, 0))
            if rgb != (0, 0, 0):
                new_map[led_storage_key(led)] = [int(rgb[0]), int(rgb[1]), int(rgb[2])]
        self.config.custom_leds = new_map
        self.worker.set_custom_leds_bulk(new_map)
        self._activate_custom_paint_mode()
        save_config(self.config)

    def _load_current_emoji_into_painter(self) -> None:
        new_map = snapshot_emoji_to_custom(self.config.emoji_name, self.driver.leds, bg_mode="dark")
        self.config.custom_leds = new_map
        self.worker.set_custom_leds_bulk(new_map)
        self._switch_mode("custom")
        self.notebook.select(self.tab_paint)
        self.paint_mode = True
        self._update_canvas_hint()
        save_config(self.config)

    def _refresh_preset_dropdown(self) -> None:
        names = sorted(self.config.custom_presets.keys())
        self.preset_combo["values"] = names
        if names and self.preset_select_var.get() not in names:
            self.preset_select_var.set(names[0])
        elif not names:
            self.preset_select_var.set("")

    def _save_custom_preset(self) -> None:
        name = self.preset_name_var.get().strip()
        if not name:
            return
        self.config.custom_presets[name] = copy.deepcopy(self.config.custom_leds)
        save_config(self.config)
        self._refresh_preset_dropdown()
        self.preset_select_var.set(name)

    def _load_custom_preset(self) -> None:
        name = self.preset_select_var.get().strip()
        if not name or name not in self.config.custom_presets:
            return
        loaded = copy.deepcopy(self.config.custom_presets[name])
        self.config.custom_leds = loaded
        self.worker.set_custom_leds_bulk(loaded)
        self._activate_custom_paint_mode()
        save_config(self.config)

    def _delete_custom_preset(self) -> None:
        name = self.preset_select_var.get().strip()
        if name and name in self.config.custom_presets:
            del self.config.custom_presets[name]
            save_config(self.config)
            self._refresh_preset_dropdown()

    def _populate_monitors(self) -> None:
        labels = [m.label for m in self.monitors]
        self.monitor_combo["values"] = labels
        chosen = next((m.label for m in self.monitors if m.key == self.config.monitor), labels[0] if labels else "")
        self.monitor_var.set(chosen)

    def _refresh_monitors(self) -> None:
        self.monitors = list_monitors()
        self._populate_monitors()

    def _set_cfg(self, key: str, value: object) -> None:
        setattr(self.config, key, value)
        self.worker.update_config(**{key: value})
        save_config(self.config)

    def _on_monitor_change(self, _evt: object = None) -> None:
        lbl = self.monitor_var.get()
        match = next((m.key for m in self.monitors if m.label == lbl), "auto")
        self._set_cfg("monitor", match)

    def _on_mode_change(self, _evt: object = None) -> None:
        lbl = self.mode_var.get()
        match = next((k for k, l in ALL_MODES if l == lbl), "per_key")
        self._set_cfg("sync_mode", match)
        if match == "custom":
            self.paint_mode = True
            self._update_canvas_hint()

    def _on_chassis_change(self, _evt: object = None) -> None:
        lbl = self.chassis_var.get()
        match = next((k for k, l in CHASSIS_MODES if l == lbl), "spatial")
        self._set_cfg("chassis_mode", match)

    def _on_theme_change(self, _evt: object = None) -> None:
        lbl = self.theme_var.get()
        match = next((k for k, l in RIPPLE_THEMES if l == lbl), "rainbow")
        self._set_cfg("ripple_theme", match)

    def _on_ripple_overlay_toggle(self) -> None:
        self._set_cfg("key_ripple_overlay", bool(self.ripple_overlay_var.get()))

    def _on_crop_toggle(self) -> None:
        self._set_cfg("crop_black_bars", bool(self.crop_var.get()))

    def _on_tray_toggle(self) -> None:
        self._set_cfg("minimize_to_tray", bool(self.tray_var.get()))

    def _on_autostart_toggle(self) -> None:
        ok = set_autostart_enabled(bool(self.autostart_var.get()))
        if not ok:
            self.autostart_var.set(get_autostart_enabled())

    def _on_toggle_sync(self) -> None:
        now_paused = self.worker.is_running
        self.worker.set_paused(now_paused)
        if now_paused:
            self.toggle_btn.configure(text="Resume", bg="#26334A", fg=self.TEXT)
            self.status_dot.configure(fg=self.MUTED)
        else:
            self.toggle_btn.configure(text="Pause", bg=self.ACCENT, fg="#061018")
            self.status_dot.configure(fg=self.ACCENT)

    def _on_rainbow_test(self) -> None:
        self.worker.run_rainbow_sweep(duration=2.4)

    def _schedule_preview_tick(self) -> None:
        if self._closing:
            return
        if not self._hidden_in_tray:
            self.status_lbl.configure(text=self.worker.status_text)
            colors = self.worker.get_latest_colors_copy()
            if colors:
                for led in self.driver.chassis_leds:
                    c = colors.get((led.dev_idx, led.light_idx))
                    rid = self._chassis_rects.get(led.light_idx)
                    if c and rid:
                        self.canvas.itemconfigure(rid, fill=_rgb_to_hex(c))
                for key, rid in self._kb_rects.items():
                    c = colors.get(key)
                    if c:
                        self.canvas.itemconfigure(rid, fill=_rgb_to_hex(c))
        self.root.after(33 if not self._hidden_in_tray else 250, self._schedule_preview_tick)

    def quit_app(self) -> None:
        if self._closing:
            return
        self._closing = True
        save_config(self.config)
        try:
            self.tray.stop()
        except Exception:
            pass
        if self._win_hicon:
            try:
                u32 = ctypes.windll.user32
                u32.DestroyIcon.argtypes = [ctypes.c_void_p]
                u32.DestroyIcon(self._win_hicon)
            except Exception:
                pass
            self._win_hicon = None
        self.worker.stop()
        self.driver.release()
        try:
            self.root.destroy()
        except Exception:
            pass

    def _on_close(self) -> None:
        self.quit_app()

    def run(self) -> None:
        self.root.mainloop()


def run_headless(driver: LightFXDriver, config: SyncConfig) -> None:
    worker = SyncWorker(driver, config)
    worker.start()

    stop_flag = threading.Event()

    def _handle_sig(_sig, _frame) -> None:
        stop_flag.set()

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)

    print(f"AlienSync headless running ({len(driver.leds)} LEDs, mode={config.sync_mode}, {config.fps} FPS).")
    print("Press Ctrl+C to stop.")
    try:
        while not stop_flag.is_set():
            time.sleep(0.5)
    finally:
        worker.stop()
        driver.release()


def run_hardware_test(driver: LightFXDriver, emoji_key: Optional[str] = None) -> None:
    print(f"Testing {len(driver.leds)} LEDs ({len(driver.keyboard_leds)} keyboard + {len(driver.chassis_leds)} chassis) via {driver.version}...")
    t0 = time.perf_counter()
    duration = 2.6
    frames = 0
    if emoji_key:
        while (time.perf_counter() - t0) < duration:
            frame = render_emoji_frame(
                emoji_key=emoji_key,
                leds=driver.leds,
                speed=1.1,
                animate=True,
                bg_mode="glow",
            )
            driver.set_frame(frame, brightness=255)
            frames += 1
            time.sleep(1.0 / 35.0)
        print(f"Completed animated emoji '{emoji_key}' demo: {frames} frames sent cleanly.")
    else:
        effects = EffectsEngine(driver.leds)
        spawned = set()
        while (time.perf_counter() - t0) < duration:
            elapsed = time.perf_counter() - t0
            if elapsed >= 0.0 and 0 not in spawned:
                effects.spawn_ripple(0.18, 0.5, theme="cyan", speed_mult=1.2)
                spawned.add(0)
            if elapsed >= 0.45 and 1 not in spawned:
                effects.spawn_ripple(0.50, 0.5, theme="magenta", speed_mult=1.2)
                spawned.add(1)
            if elapsed >= 0.90 and 2 not in spawned:
                effects.spawn_ripple(0.82, 0.5, theme="rainbow", speed_mult=1.2)
                spawned.add(2)
            frame = effects.render_standalone_mode(
                mode="ripple_keys",
                speed=1.1,
                ripple_theme="rainbow",
                dark_floor=5,
                smoothing=0.25,
                midtone_lift=0.78,
                chassis_mode="spatial",
                key_ripple_overlay=False,
            )
            driver.set_frame(frame, brightness=255)
            frames += 1
            time.sleep(1.0 / 40.0)
        print(f"Completed smooth ripple demo: {frames} frames sent cleanly.")
    driver.release()


def main() -> int:
    parser = argparse.ArgumentParser(description="AlienSync — Screen-synced RGB, Emojis & Per-LED Studio for Alienware x16 R2")
    parser.add_argument("--headless", action="store_true", help="Run silently without GUI window")
    parser.add_argument("--test", action="store_true", help="Run a 2.6s live hardware test and exit")
    parser.add_argument("--monitor", type=str, default=None, help="Override monitor ('auto', 'all', '1', '2', ...)")
    parser.add_argument("--mode", type=str, default=None, choices=[k for k, _ in ALL_MODES], help="Override lighting/sync mode")
    parser.add_argument("--emoji", type=str, default=None, choices=list(EMOJI_BY_KEY.keys()), help="Launch into Emoji Display with specified emoji")
    parser.add_argument("--fps", type=int, default=None, help="Override target FPS (15-60)")
    args = parser.parse_args()

    config = load_config()
    if args.monitor is not None:
        config.monitor = args.monitor
    if args.mode is not None:
        config.sync_mode = args.mode
    if args.emoji is not None:
        config.emoji_name = args.emoji
        if args.mode is None:
            config.sync_mode = "emoji"
    if args.fps is not None:
        config.fps = max(15, min(60, args.fps))

    driver = LightFXDriver()
    driver.initialize()

    if args.test:
        run_hardware_test(driver, emoji_key=args.emoji)
        return 0

    # Ensure only one AlienSync instance owns the USB HID controllers; wake existing window if already running
    guard = SingleInstanceGuard()
    if not guard.acquire():
        driver.release()
        return 0

    try:
        worker = SyncWorker(driver, config)
        worker.start()
        # Both normal launch and --headless now include the Windows System Tray icon!
        # (--headless simply starts minimized in the tray so you can click it anytime to open or quit.)
        app = AlienSyncApp(
            driver,
            worker,
            config,
            start_minimized=bool(args.headless),
            wake_msg_id=guard.wake_msg_id,
        )
        app.run()
    finally:
        guard.release()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        import traceback
        err_text = traceback.format_exc()
        try:
            (APP_DIR / "aliensync_error.log").write_text(err_text, encoding="utf-8")
        except Exception:
            pass
        try:
            from tkinter import messagebox
            r = tk.Tk()
            r.withdraw()
            messagebox.showerror("AlienSync Startup Error", err_text)
            r.destroy()
        except Exception:
            pass
        raise
