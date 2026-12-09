"""
AlienSync — Real-Time Screen-Synced RGB & Smooth Effects for Alienware x16 R2.

Controls all 88 per-key RGB keyboard LEDs (VID 0x0D62:0x1ABC) and all 10 AW-ELC
chassis/stadium/logo/touchpad LEDs (VID 0x187C:0x0551) via AlienFX-Tools LightFX.dll.

Usage:
    python aliensync.py              # Launch dark-mode GUI & start syncing immediately
    python aliensync.py --headless   # Run silently in background using config.json
    python aliensync.py --test       # Run a 2.4s RGB wave hardware check and exit
"""

from __future__ import annotations

import argparse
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
from tkinter import ttk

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
from lightfx_driver import LightFXDriver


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


class SyncWorker:
    """Background capture + effects loop decoupled from the Tkinter UI thread."""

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
                    setattr(self.config, k, v)
            if "monitor" in kwargs or "sync_mode" in kwargs:
                self.engine.reset_smoothing()
                self.effects.reset()

    def trigger_preview_ripple(self, u: float, v: float) -> None:
        """Spawn a smooth circular ripple at (u, v) — used when clicking keys in the preview!"""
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

    def flash_single_led(self, dev_idx: int, light_idx: int, duration: float = 1.8) -> None:
        """Flash one specific LED bright cyan to identify its physical location on the laptop."""
        def _flash() -> None:
            self._override_until = time.perf_counter() + duration + 0.1
            self.driver.highlight_single_led(dev_idx, light_idx, color=(0, 255, 255), bg=(8, 8, 14))
            frame = {
                (led.dev_idx, led.light_idx): ((0, 255, 255) if (led.dev_idx == dev_idx and led.light_idx == light_idx) else (8, 8, 14))
                for led in self.driver.leds
            }
            with self._lock:
                self.latest_colors = frame
            time.sleep(duration)
            self._override_until = 0.0
            self.engine.reset_smoothing()

        threading.Thread(target=_flash, daemon=True).start()

    def _loop(self) -> None:
        fps_frames = 0
        fps_t0 = time.perf_counter()

        while not self._stop_evt.is_set():
            t0 = time.perf_counter()

            with self._lock:
                cfg = SyncConfig(**asdict(self.config))
                active = self._running
                overridden = time.perf_counter() < self._override_until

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
                    # Screen-sync base dimmed slightly so motion ripples shine vividly!
                    base_cfg = SyncConfig(**asdict(cfg))
                    base_cfg.sync_mode = "per_key"
                    frame = self.engine.process_frame(small, self.driver.leds, base_cfg)
                    # Dim base subtly to 60% so motion ripples stand out clearly
                    frame = {k: (int(c[0] * 0.62), int(c[1] * 0.62), int(c[2] * 0.62)) for k, c in frame.items()}
                    self.effects.detect_screen_motion_ripples(small, cfg.effect_speed, cfg.ripple_theme)
                else:
                    frame = self.engine.process_frame(small, self.driver.leds, cfg)

                # Blend interactive keypress ripples & screen-motion ripples on top!
                frame = self.effects.apply_ripple_overlay(
                    frame=frame,
                    speed=cfg.effect_speed,
                    theme=cfg.ripple_theme,
                    enable_keypress_ripples=cfg.key_ripple_overlay,
                    midtone_lift=cfg.midtone_lift,
                    chassis_off=(cfg.chassis_mode == "off"),
                )
                source_lbl = self.engine.active_monitor_label or cfg.monitor
            else:
                # Standalone animated / ripple / reactive mode (no screen capture overhead!)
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
    """Sleek dark-mode Alienware control panel with real-time interactive 22x9 RGB preview."""

    BG = "#0B0E14"
    CARD = "#131924"
    BORDER = "#222D40"
    TEXT = "#E6EDF7"
    MUTED = "#8A9BB5"
    ACCENT = "#00E5FF"
    ACCENT_DARK = "#009BB0"

    def __init__(self, driver: LightFXDriver, worker: SyncWorker, config: SyncConfig) -> None:
        self.driver = driver
        self.worker = worker
        self.config = config
        self.monitors: List[MonitorDescriptor] = list_monitors()

        self.root = tk.Tk()
        self.root.title("AlienSync — Alienware x16 R2 Screen RGB & Smooth Effects")
        self.root.configure(bg=self.BG)
        self.root.geometry("840x760")
        self.root.minsize(780, 710)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._style_ttk()
        self._kb_rects: Dict[Tuple[int, int], int] = {}
        self._chassis_rects: Dict[int, int] = {}
        self._build_ui()
        self._schedule_preview_tick()

    def _style_ttk(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TCombobox", fieldbackground="#182030", background="#182030", foreground=self.TEXT, arrowcolor=self.ACCENT)
        style.map("TCombobox", fieldbackground=[("readonly", "#182030")], selectbackground=[("readonly", "#182030")])

    def _build_ui(self) -> None:
        # Header bar
        hdr = tk.Frame(self.root, bg=self.BG, padx=18, pady=12)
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
            pady=7,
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
            pady=7,
            cursor="hand2",
        )
        self.test_btn.pack(side="left", padx=(0, 8))

        self.toggle_btn = tk.Button(
            btn_col,
            text="⏸  Pause",
            command=self._on_toggle_sync,
            font=("Segoe UI", 10, "bold"),
            bg=self.ACCENT,
            fg="#061018",
            activebackground=self.ACCENT_DARK,
            activeforeground="#FFFFFF",
            relief="flat",
            padx=15,
            pady=7,
            cursor="hand2",
        )
        self.toggle_btn.pack(side="left")

        # Status bar
        status_bar = tk.Frame(self.root, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1, padx=14, pady=7)
        status_bar.pack(fill="x", padx=18, pady=(0, 10))
        self.status_dot = tk.Label(status_bar, text="●", font=("Segoe UI", 11), fg=self.ACCENT, bg=self.CARD)
        self.status_dot.pack(side="left", padx=(0, 8))
        self.status_lbl = tk.Label(status_bar, text="Initializing...", font=("Segoe UI", 9), fg=self.TEXT, bg=self.CARD)
        self.status_lbl.pack(side="left")

        # Live RGB Preview Card
        prev_card = tk.Frame(self.root, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1, padx=14, pady=10)
        prev_card.pack(fill="x", padx=18, pady=(0, 10))

        prev_hdr = tk.Frame(prev_card, bg=self.CARD)
        prev_hdr.pack(fill="x", pady=(0, 5))
        tk.Label(prev_hdr, text="LIVE INTERACTIVE RGB PREVIEW", font=("Segoe UI", 9, "bold"), fg=self.MUTED, bg=self.CARD).pack(side="left")
        tk.Label(
            prev_hdr,
            text="Click any key to launch a ripple  •  Click Chassis #1–#10 to blink/identify it",
            font=("Segoe UI", 8),
            fg=self.MUTED,
            bg=self.CARD,
        ).pack(side="right")

        self.canvas = tk.Canvas(prev_card, width=780, height=220, bg="#080B10", highlightthickness=0)
        self.canvas.pack(fill="x")
        self._build_preview_canvas()

        # Settings Grid (2 columns)
        body = tk.Frame(self.root, bg=self.BG)
        body.pack(fill="both", expand=True, padx=18, pady=(0, 14))
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)

        left = tk.Frame(body, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1, padx=14, pady=12)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        right = tk.Frame(body, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1, padx=14, pady=12)
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        # --- LEFT CARD: Modes, Display & Ripple Options ---
        tk.Label(left, text="MODE & DISPLAY", font=("Segoe UI", 9, "bold"), fg=self.ACCENT, bg=self.CARD).pack(anchor="w", pady=(0, 6))

        tk.Label(left, text="Lighting / Sync Mode (14 Modes)", font=("Segoe UI", 9), fg=self.MUTED, bg=self.CARD).pack(anchor="w")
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
            text="↻",
            command=self._refresh_monitors,
            bg="#1D2738",
            fg=self.TEXT,
            relief="flat",
            width=3,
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
        ).pack(anchor="w", pady=(0, 5))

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
        ).pack(anchor="w", pady=(0, 5))

        self.autostart_var = tk.BooleanVar(value=get_autostart_enabled())
        tk.Checkbutton(
            left,
            text="Start silently in background with Windows",
            variable=self.autostart_var,
            command=self._on_autostart_toggle,
            bg=self.CARD,
            fg=self.TEXT,
            selectcolor="#182030",
            activebackground=self.CARD,
            activeforeground=self.TEXT,
            font=("Segoe UI", 9),
        ).pack(anchor="w")

        # --- RIGHT CARD: Color & Motion Tuning ---
        tk.Label(right, text="COLOR, SPEED & MOTION TUNING", font=("Segoe UI", 9, "bold"), fg=self.ACCENT, bg=self.CARD).pack(anchor="w", pady=(0, 4))

        self._add_slider(right, "Brightness", 10, 100, self.config.brightness, 1, "%", lambda v: self._set_cfg("brightness", int(v)))
        self._add_slider(right, "Effect / Ripple Speed", 0.25, 2.50, self.config.effect_speed, 0.05, "x", lambda v: self._set_cfg("effect_speed", round(float(v), 2)))
        self._add_slider(right, "Vibrance (Screen Saturation Boost)", 0.5, 2.5, self.config.vibrance, 0.05, "x", lambda v: self._set_cfg("vibrance", round(float(v), 2)))
        self._add_slider(right, "Temporal Smoothing", 0.0, 0.90, self.config.smoothing, 0.05, "", lambda v: self._set_cfg("smoothing", round(float(v), 2)))
        self._add_slider(right, "Target Update Rate", 15, 60, self.config.fps, 1, " FPS", lambda v: self._set_cfg("fps", int(v)))
        self._add_slider(right, "Dark Scene Floor", 0, 25, self.config.dark_floor, 1, "%", lambda v: self._set_cfg("dark_floor", int(v)))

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

    def _build_preview_canvas(self) -> None:
        self.canvas.delete("all")
        self._kb_rects.clear()
        self._chassis_rects.clear()

        n_ch = max(1, len(self.driver.chassis_leds))
        pad_x = 18
        total_w = 744
        gap = 8
        box_w = (total_w - gap * (n_ch - 1)) / n_ch
        self.canvas.create_text(pad_x, 12, text="AW-ELC CHASSIS / STADIUM / LOGO", anchor="w", fill=self.MUTED, font=("Segoe UI", 7, "bold"))

        for i, led in enumerate(self.driver.chassis_leds):
            x0 = pad_x + i * (box_w + gap)
            y0 = 24
            x1 = x0 + box_w
            y1 = 46
            tag = f"ch_{i}"
            rect_id = self.canvas.create_rectangle(x0, y0, x1, y1, fill="#141C2B", outline="#28364D", width=1, tags=(tag,))
            self.canvas.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=f"#{i + 1}", fill="#B9C7DC", font=("Segoe UI", 8), tags=(tag,))
            self._chassis_rects[led.light_idx] = rect_id
            self.canvas.tag_bind(tag, "<Button-1>", lambda _e, d=led.dev_idx, l=led.light_idx: self.worker.flash_single_led(d, l))

        self.canvas.create_text(pad_x, 62, text="PER-KEY RGB KEYBOARD (88 LEDs — click any key to trigger a ripple)", anchor="w", fill=self.MUTED, font=("Segoe UI", 7, "bold"))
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
            tag = f"kb_{led.dev_idx}_{led.light_idx}"
            rect_id = self.canvas.create_rectangle(x0, y0, x1, y1, fill="#141C2B", outline="#1F2A3C", width=1, tags=(tag,))
            short_lbl = led.name[:4] if led.name and not led.name.startswith("Key ") and not led.name.startswith("LED ") else ""
            if short_lbl:
                self.canvas.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=short_lbl, fill="#0D1117", font=("Segoe UI", 6, "bold"), tags=(tag,))
            self._kb_rects[(led.dev_idx, led.light_idx)] = rect_id
            self.canvas.tag_bind(tag, "<Button-1>", lambda _e, u=led.u, v=led.v: self.worker.trigger_preview_ripple(u, v))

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

    def _on_autostart_toggle(self) -> None:
        ok = set_autostart_enabled(bool(self.autostart_var.get()))
        if not ok:
            self.autostart_var.set(get_autostart_enabled())

    def _on_toggle_sync(self) -> None:
        now_paused = self.worker.is_running
        self.worker.set_paused(now_paused)
        if now_paused:
            self.toggle_btn.configure(text="▶  Resume", bg="#26334A", fg=self.TEXT)
            self.status_dot.configure(fg=self.MUTED)
        else:
            self.toggle_btn.configure(text="⏸  Pause", bg=self.ACCENT, fg="#061018")
            self.status_dot.configure(fg=self.ACCENT)

    def _on_rainbow_test(self) -> None:
        self.worker.run_rainbow_sweep(duration=2.4)

    def _schedule_preview_tick(self) -> None:
        self.status_lbl.configure(text=self.worker.status_text)
        colors = self.worker.latest_colors
        if colors:
            for led in self.driver.chassis_leds:
                c = colors.get((led.dev_idx, led.light_idx))
                rid = self._chassis_rects.get(led.light_idx)
                if c and rid:
                    self.canvas.itemconfigure(rid, fill=f"#{c[0]:02x}{c[1]:02x}{c[2]:02x}")
            for key, rid in self._kb_rects.items():
                c = colors.get(key)
                if c:
                    self.canvas.itemconfigure(rid, fill=f"#{c[0]:02x}{c[1]:02x}{c[2]:02x}")
        self.root.after(33, self._schedule_preview_tick)

    def _on_close(self) -> None:
        save_config(self.config)
        self.worker.stop()
        self.driver.release()
        self.root.destroy()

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


def run_hardware_test(driver: LightFXDriver) -> None:
    print(f"Testing {len(driver.leds)} LEDs ({len(driver.keyboard_leds)} keyboard + {len(driver.chassis_leds)} chassis) via {driver.version}...")
    effects = EffectsEngine(driver.leds)
    # Launch 3 smooth circular ripples across the keyboard + chassis so you can see the new ripple effect live!
    t0 = time.perf_counter()
    duration = 2.6
    frames = 0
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
    parser = argparse.ArgumentParser(description="AlienSync — Screen-synced RGB & Smooth Effects for Alienware x16 R2")
    parser.add_argument("--headless", action="store_true", help="Run silently without GUI window")
    parser.add_argument("--test", action="store_true", help="Run a 2.6s live hardware smooth ripple demo and exit")
    parser.add_argument("--monitor", type=str, default=None, help="Override monitor ('auto', 'all', '1', '2', ...)")
    parser.add_argument("--mode", type=str, default=None, choices=[k for k, _ in ALL_MODES], help="Override lighting/sync mode")
    parser.add_argument("--fps", type=int, default=None, help="Override target FPS (15-60)")
    args = parser.parse_args()

    config = load_config()
    if args.monitor is not None:
        config.monitor = args.monitor
    if args.mode is not None:
        config.sync_mode = args.mode
    if args.fps is not None:
        config.fps = max(15, min(60, args.fps))

    driver = LightFXDriver()
    driver.initialize()

    if args.test:
        run_hardware_test(driver)
        return 0

    if args.headless:
        run_headless(driver, config)
        return 0

    worker = SyncWorker(driver, config)
    worker.start()
    app = AlienSyncApp(driver, worker, config)
    app.run()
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
