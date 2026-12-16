"""
Multi-Monitor Screen Capture & Cinematic RGB Color Engine for AlienSync.

Pure NumPy + MSS implementation (zero OpenCV bloat — keeps standalone .exe tiny & fast!):
  - Uses fast GDI BitBlt capture via `mss` (works across Hybrid Intel + NVIDIA Optimus
    displays and DirectX 12 borderless games where DXGI Desktop Duplication fails).
  - Supports Automatic Active-Window Monitor tracking, specific monitor selection,
    or full combined multi-monitor desktop.
  - Vectorized NumPy pipeline with letterbox black-bar cropping, HSV vibrance boost,
    separable Gaussian spatial smoothing, dark-scene floor, and temporal EMA smoothing.
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import mss
import numpy as np

from lightfx_driver import LedInfo


SYNC_MODES = [
    ("per_key", "Per-Key Spatial (2D Mirror)"),
    ("edge", "Edge Ambilight (Cinema Surround)"),
    ("dominant", "Vivid Dominant (Unified Accent)"),
    ("split", "Left / Right Split"),
]

CHASSIS_MODES = [
    ("spatial", "Spatial Perimeter"),
    ("edge_avg", "Screen Edge Average"),
    ("dominant", "Vivid Dominant"),
    ("off", "Off"),
]


def resize_area_rgb(rgb: np.ndarray, out_w: int, out_h: int) -> np.ndarray:
    """Fast area-averaged downscale/resize for (H, W, 3) uint8/float32 arrays in pure NumPy."""
    in_h, in_w = rgb.shape[:2]
    if in_h == out_h and in_w == out_w:
        return rgb.astype(np.uint8, copy=False)
    arr = rgb.astype(np.float32, copy=False)
    # Use integer bin boundaries along Y then X for clean box-filtering
    y_edges = np.linspace(0, in_h, out_h + 1, dtype=np.int32)
    x_edges = np.linspace(0, in_w, out_w + 1, dtype=np.int32)

    # Fast path when downscaling: average along rows then columns
    if in_h >= out_h:
        tmp = np.empty((out_h, in_w, 3), dtype=np.float32)
        for r in range(out_h):
            y0 = y_edges[r]
            y1 = max(y0 + 1, y_edges[r + 1])
            tmp[r] = arr[y0:y1].mean(axis=0)
    else:
        yi = np.clip(np.linspace(0, in_h - 1, out_h).round().astype(np.int32), 0, in_h - 1)
        tmp = arr[yi]

    if in_w >= out_w:
        out = np.empty((out_h, out_w, 3), dtype=np.float32)
        for c in range(out_w):
            x0 = x_edges[c]
            x1 = max(x0 + 1, x_edges[c + 1])
            out[:, c] = tmp[:, x0:x1].mean(axis=1)
    else:
        xi = np.clip(np.linspace(0, in_w - 1, out_w).round().astype(np.int32), 0, in_w - 1)
        out = tmp[:, xi]

    return np.clip(out, 0, 255).astype(np.uint8)


def gaussian_blur_separable(arr: np.ndarray, radius: int = 2) -> np.ndarray:
    """Fast separable 1D Gaussian blur for 2D or 3D float32 arrays in pure NumPy."""
    f = arr.astype(np.float32, copy=False)
    if radius == 2:
        kernel = np.array([1.0, 4.0, 6.0, 4.0, 1.0], dtype=np.float32) / 16.0
    elif radius == 3:
        kernel = np.array([1.0, 6.0, 15.0, 20.0, 15.0, 6.0, 1.0], dtype=np.float32) / 64.0
    else:
        kernel = np.array([1.0, 2.0, 1.0], dtype=np.float32) / 4.0
    k = len(kernel) // 2

    # Horizontal pass
    pad_spec_x = ((0, 0), (k, k)) if f.ndim == 2 else ((0, 0), (k, k), (0, 0))
    px = np.pad(f, pad_spec_x, mode="edge")
    hx = np.zeros_like(f)
    for i, w in enumerate(kernel):
        hx += w * px[:, i : i + f.shape[1]]

    # Vertical pass
    pad_spec_y = ((k, k), (0, 0)) if f.ndim == 2 else ((k, k), (0, 0), (0, 0))
    py = np.pad(hx, pad_spec_y, mode="edge")
    hy = np.zeros_like(f)
    for i, w in enumerate(kernel):
        hy += w * py[i : i + f.shape[0]]
    return hy


def rgb_to_sat_val(rgb: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Compute HSV saturation (0..1) and value (0..1) from uint8/float32 RGB in pure NumPy."""
    f = rgb.astype(np.float32, copy=False) / 255.0
    mx = f.max(axis=-1)
    mn = f.min(axis=-1)
    sat = np.where(mx > 1e-5, (mx - mn) / np.maximum(mx, 1e-5), 0.0)
    return sat, mx


def boost_vibrance_rgb(rgb: np.ndarray, vibrance: float) -> np.ndarray:
    """Boost color saturation smoothly around each pixel's luminance in pure NumPy."""
    if abs(vibrance - 1.0) < 0.02:
        return rgb
    f = rgb.astype(np.float32, copy=False)
    # Preserve perceived luminance while scaling chroma away from gray
    luma = (0.299 * f[..., 0] + 0.587 * f[..., 1] + 0.114 * f[..., 2])[..., None]
    boosted = luma + (f - luma) * float(vibrance)
    return np.clip(boosted, 0.0, 255.0).astype(np.uint8)


@dataclass
class SyncConfig:
    """User-configurable parameters for screen-to-RGB synchronization & effects."""
    monitor: str = "auto"             # "auto", "all", or "1", "2", ...
    sync_mode: str = "per_key"        # Any key from effects_engine.ALL_MODES
    chassis_mode: str = "spatial"     # "spatial", "edge_avg", "dominant", "off"
    ripple_theme: str = "rainbow"     # "rainbow", "contrast", "cyan", "magenta", "fire", "white"
    key_ripple_overlay: bool = True   # Launch smooth circular ripple on every keypress (works in any mode!)
    effect_speed: float = 1.0         # 0.25 .. 2.5 multiplier for ripples & animated modes
    brightness: int = 100             # 0 .. 100 %
    vibrance: float = 1.45            # 0.5 .. 2.5 saturation multiplier
    smoothing: float = 0.50           # 0.0 (instant) .. 0.92 (ultra smooth)
    dark_floor: int = 4               # 0 .. 25 % minimum glow in dark scenes
    fps: int = 35                     # 15 .. 60 updates per second
    crop_black_bars: bool = True      # Ignore cinema letterbox/pillarbox bars
    midtone_lift: float = 0.78        # Compensates for hardware gamma^2 curve
    # Emoji Display settings
    emoji_name: str = "heart"         # Key from emoji_art.EMOJI_LIST
    emoji_animate: bool = True        # Enable live animation (heartbeat, flicker, blink, etc.)
    emoji_bg_mode: str = "glow"       # "dark", "glow", or "screen"
    # Custom Per-LED Paint settings ("kb:<hw_id>" or "ch:<hw_id>" -> [r, g, b])
    custom_leds: Dict[str, List[int]] = field(default_factory=dict)
    custom_presets: Dict[str, Dict[str, List[int]]] = field(default_factory=dict)
    # System Tray behavior
    minimize_to_tray: bool = True     # Minimize & Close button hide to Windows System Tray


@dataclass
class MonitorDescriptor:
    key: str
    label: str
    rect: Dict[str, int]
    is_primary: bool = False


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", ctypes.c_uint32),
    ]


def get_active_monitor_rect() -> Optional[Tuple[int, int, int, int]]:
    """Return (left, top, width, height) of the monitor holding the active foreground window."""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        MONITOR_DEFAULTTONEAREST = 2
        hmon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return None
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            return None
        r = info.rcMonitor
        return (r.left, r.top, r.right - r.left, r.bottom - r.top)
    except Exception:
        return None


def list_monitors() -> List[MonitorDescriptor]:
    """Enumerate available displays for the monitor selector."""
    items: List[MonitorDescriptor] = [
        MonitorDescriptor(key="auto", label="Auto (Active Window's Monitor)", rect={}),
    ]
    try:
        with mss.MSS() as sct:
            mons = sct.monitors
            for idx in range(1, len(mons)):
                m = mons[idx]
                w, h = m["width"], m["height"]
                primary = bool(m.get("is_primary", idx == 1))
                raw_name = str(m.get("name", "")).strip()
                if "alienware" in raw_name.lower() or "auo" in raw_name.lower():
                    tag = "Built-in Laptop"
                elif primary:
                    tag = "Primary"
                else:
                    tag = f"Display {idx}"
                label = f"Monitor {idx}: {tag} ({w}x{h})"
                items.append(MonitorDescriptor(
                    key=str(idx),
                    label=label,
                    rect={"left": m["left"], "top": m["top"], "width": w, "height": h},
                    is_primary=primary,
                ))
            if len(mons) > 2:
                m0 = mons[0]
                items.append(MonitorDescriptor(
                    key="all",
                    label=f"All Monitors Combined ({m0['width']}x{m0['height']})",
                    rect={"left": m0["left"], "top": m0["top"], "width": m0["width"], "height": m0["height"]},
                ))
    except Exception:
        pass
    return items


class ScreenCaptureEngine:
    """Captures screen frames and maps them to per-LED RGB colors."""

    WORK_W = 64
    WORK_H = 36

    def __init__(self) -> None:
        self._sct: Optional[mss.MSS] = None
        self._ema_state: Dict[Tuple[int, int], np.ndarray] = {}
        self._last_error: Optional[str] = None
        self._active_mon_label: str = ""

    @property
    def last_error(self) -> Optional[str]:
        return self._last_error

    @property
    def active_monitor_label(self) -> str:
        return self._active_mon_label

    def reset_smoothing(self) -> None:
        self._ema_state.clear()

    def close(self) -> None:
        if self._sct is not None:
            try:
                self._sct.close()
            except Exception:
                pass
            self._sct = None

    def _ensure_sct(self) -> mss.MSS:
        if self._sct is None:
            self._sct = mss.MSS()
        return self._sct

    def _resolve_monitor_rect(self, monitor_key: str) -> Optional[Dict[str, int]]:
        sct = self._ensure_sct()
        mons = sct.monitors
        if not mons or len(mons) < 2:
            return None

        if monitor_key == "all":
            self._active_mon_label = f"All ({mons[0]['width']}x{mons[0]['height']})"
            return mons[0]

        if monitor_key == "auto":
            active_rect = get_active_monitor_rect()
            if active_rect is not None:
                al, at, aw, ah = active_rect
                for idx in range(1, len(mons)):
                    m = mons[idx]
                    if abs(m["left"] - al) <= 8 and abs(m["top"] - at) <= 8:
                        self._active_mon_label = f"Monitor {idx} ({m['width']}x{m['height']})"
                        return m
                if aw > 0 and ah > 0:
                    self._active_mon_label = f"Active ({aw}x{ah})"
                    return {"left": al, "top": at, "width": aw, "height": ah}
            self._active_mon_label = f"Monitor 1 ({mons[1]['width']}x{mons[1]['height']})"
            return mons[1]

        try:
            idx = int(monitor_key)
            if 1 <= idx < len(mons):
                m = mons[idx]
                self._active_mon_label = f"Monitor {idx} ({m['width']}x{m['height']})"
                return m
        except ValueError:
            pass

        self._active_mon_label = f"Monitor 1 ({mons[1]['width']}x{mons[1]['height']})"
        return mons[1]

    def grab_small_rgb(self, monitor_key: str = "auto") -> Optional[np.ndarray]:
        """
        Capture the target monitor and downscale to (WORK_H, WORK_W, 3) uint8 RGB.
        Returns None cleanly on transient errors (e.g., locked screen / UAC desktop).
        """
        try:
            rect = self._resolve_monitor_rect(monitor_key)
            if rect is None:
                self._last_error = "No active display found"
                return None
            sct = self._ensure_sct()
            raw = sct.grab(rect)
            bgra = np.frombuffer(raw.bgra, dtype=np.uint8).reshape((raw.height, raw.width, 4))
            # Strided pre-subsample + box average -> <1% CPU on 1440p!
            step_y = max(1, raw.height // (self.WORK_H * 4))
            step_x = max(1, raw.width // (self.WORK_W * 4))
            sub_rgb = bgra[::step_y, ::step_x, 2::-1]  # BGR -> RGB zero-copy view
            small_rgb = resize_area_rgb(sub_rgb, self.WORK_W, self.WORK_H)
            self._last_error = None
            return small_rgb
        except Exception as exc:
            self._last_error = str(exc)
            self.close()
            return None

    @staticmethod
    def _crop_letterbox(rgb: np.ndarray) -> np.ndarray:
        """Trim pure-black cinema letterbox/pillarbox bars up to 22% on each side."""
        h, w, _ = rgb.shape
        luma = rgb.mean(axis=2)
        row_mean = luma.mean(axis=1)
        col_mean = luma.mean(axis=0)

        thresh = 10.0
        max_y = int(h * 0.22)
        max_x = int(w * 0.22)

        top = 0
        while top < max_y and row_mean[top] < thresh:
            top += 1
        bottom = h
        while bottom > h - max_y and row_mean[bottom - 1] < thresh:
            bottom -= 1

        left = 0
        while left < max_x and col_mean[left] < thresh:
            left += 1
        right = w
        while right > w - max_x and col_mean[right - 1] < thresh:
            right -= 1

        if (bottom - top) >= max(8, h // 2) and (right - left) >= max(12, w // 2):
            if top > 0 or bottom < h or left > 0 or right < w:
                return resize_area_rgb(rgb[top:bottom, left:right], w, h)
        return rgb

    @staticmethod
    def _extract_vivid_color(rgb: np.ndarray) -> np.ndarray:
        """Extract the most visually striking accent color from an RGB patch."""
        sat, val = rgb_to_sat_val(rgb)
        weights = (sat ** 1.8) * np.sqrt(np.maximum(val, 0.01)) + 0.02
        flat_rgb = rgb.reshape(-1, 3).astype(np.float32)
        flat_w = weights.reshape(-1, 1)
        color = (flat_rgb * flat_w).sum(axis=0) / max(float(flat_w.sum()), 1e-5)
        return np.clip(color, 0.0, 255.0)

    def process_frame(
        self,
        small_rgb: np.ndarray,
        leds: List[LedInfo],
        config: SyncConfig,
    ) -> Dict[Tuple[int, int], Tuple[int, int, int]]:
        """Convert a downscaled (H, W, 3) RGB screen frame into smoothed per-LED RGB colors."""
        work = self._crop_letterbox(small_rgb) if config.crop_black_bars else small_rgb
        work = boost_vibrance_rgb(work, config.vibrance)

        blurred = gaussian_blur_separable(work, radius=2)
        h, w, _ = blurred.shape

        dominant_col = self._extract_vivid_color(work)
        left_col = self._extract_vivid_color(work[:, : w // 2])
        right_col = self._extract_vivid_color(work[:, w // 2 :])

        bx = max(2, int(w * 0.18))
        by = max(2, int(h * 0.18))
        edge_pixels = np.concatenate([
            blurred[:by, :, :].reshape(-1, 3),
            blurred[h - by :, :, :].reshape(-1, 3),
            blurred[by : h - by, :bx, :].reshape(-1, 3),
            blurred[by : h - by, w - bx :, :].reshape(-1, 3),
        ], axis=0)
        edge_avg = edge_pixels.mean(axis=0)

        floor_val = max(0.0, min(64.0, (config.dark_floor / 100.0) * 255.0))
        alpha = max(0.0, min(0.95, float(config.smoothing)))
        lift = max(0.45, min(1.5, float(config.midtone_lift)))

        out: Dict[Tuple[int, int], Tuple[int, int, int]] = {}

        for led in leds:
            key = (led.dev_idx, led.light_idx)
            if led.device_kind == "chassis":
                if config.chassis_mode == "off":
                    raw_col = np.zeros(3, dtype=np.float32)
                elif config.chassis_mode == "dominant":
                    raw_col = dominant_col
                elif config.chassis_mode == "edge_avg":
                    raw_col = edge_avg
                else:
                    raw_col = self._sample_edge(blurred, led.u, led.v, bx, by)
            else:
                mode = config.sync_mode
                if mode == "dominant":
                    raw_col = dominant_col
                elif mode == "split":
                    t = led.u
                    raw_col = left_col * (1.0 - t) + right_col * t
                elif mode == "edge":
                    raw_col = self._sample_edge(blurred, led.u, led.v, bx, by)
                else:
                    cx = int(round(led.u * (w - 1)))
                    cy = int(round(led.v * (h - 1)))
                    x0, x1 = max(0, cx - 2), min(w, cx + 3)
                    y0, y1 = max(0, cy - 2), min(h, cy + 3)
                    raw_col = blurred[y0:y1, x0:x1].mean(axis=(0, 1))

            if not (led.device_kind == "chassis" and config.chassis_mode == "off"):
                if floor_val > 0.5:
                    peak = float(raw_col.max())
                    if peak < floor_val:
                        if peak > 2.0:
                            raw_col = raw_col * (floor_val / peak)
                        else:
                            raw_col = np.array([floor_val * 0.45, floor_val * 0.75, floor_val], dtype=np.float32)

            prev = self._ema_state.get(key)
            if prev is None or alpha <= 0.01:
                smoothed = raw_col.copy()
            else:
                smoothed = prev * alpha + raw_col * (1.0 - alpha)
            self._ema_state[key] = smoothed

            norm = np.clip(smoothed / 255.0, 0.0, 1.0)
            lifted = np.power(norm, lift) * 255.0
            out[key] = (
                int(round(lifted[0])),
                int(round(lifted[1])),
                int(round(lifted[2])),
            )

        return out

    @staticmethod
    def _sample_edge(blurred: np.ndarray, u: float, v: float, bx: int, by: int) -> np.ndarray:
        """Project (u, v) onto the nearest screen edge region for cinema Ambilight."""
        h, w, _ = blurred.shape
        d_top, d_bot = v, 1.0 - v
        d_left, d_right = u, 1.0 - u
        min_d = min(d_top, d_bot, d_left, d_right)

        cx = int(round(u * (w - 1)))
        cy = int(round(v * (h - 1)))

        if min_d == d_top:
            x0, x1 = max(0, cx - 3), min(w, cx + 4)
            return blurred[:by, x0:x1].mean(axis=(0, 1))
        if min_d == d_bot:
            x0, x1 = max(0, cx - 3), min(w, cx + 4)
            return blurred[h - by :, x0:x1].mean(axis=(0, 1))
        if min_d == d_left:
            y0, y1 = max(0, cy - 3), min(h, cy + 4)
            return blurred[y0:y1, :bx].mean(axis=(0, 1))
        y0, y1 = max(0, cy - 3), min(h, cy + 4)
        return blurred[y0:y1, w - bx :].mean(axis=(0, 1))
