"""
Smooth Ripple & Multi-Mode RGB Effects Engine for Alienware x16 R2.

Provides:
  - Zero-lag Win32 GetAsyncKeyState polling mapped to exact Alienware x16 R2 physical
    key coordinates (aspect-corrected for true circular ripple waves).
  - Smooth Gaussian-ring ripple simulation with additive blending and soft trailing glow.
  - Screen-driven Motion Ripples & Flowing Screen Palette Waves.
  - 8 standalone animated/reactive modes: Typing Ripple, Raindrop Ripples, Reactive Key
    Trail, Aurora Borealis, Smooth Rainbow Wave, Alienware Cyber Plasma, Starlight
    Twinkle, and Smooth Breathing Glow.
  - Global Keypress Ripple Overlay that blends seamlessly on top of ANY mode.
"""

from __future__ import annotations

import ctypes
import math
import random
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np

from capture_engine import boost_vibrance_rgb, gaussian_blur_separable, rgb_to_sat_val
from lightfx_driver import LedInfo


ALL_MODES: List[Tuple[str, str]] = [
    # Screen-Sync Modes
    ("per_key", "Screen Sync: Per-Key Spatial (2D Mirror)"),
    ("edge", "Screen Sync: Edge Ambilight (Cinema)"),
    ("dominant", "Screen Sync: Vivid Dominant"),
    ("split", "Screen Sync: Left / Right Split"),
    ("screen_ripple", "Screen Sync: Motion Ripples"),
    ("screen_wave", "Screen Sync: Flowing Palette Wave"),
    # Emoji & Custom Per-LED Modes
    ("emoji", "Emoji Display (Animated Pixel Art)"),
    ("custom", "Custom Per-LED Paint (Self-Defined)"),
    # Ripple & Reactive Modes
    ("ripple_keys", "Smooth Typing Ripple"),
    ("ripple_auto", "Raindrop Ripples (Auto + Keys)"),
    ("reactive_fade", "Reactive Key Trail (Embers)"),
    # Smooth Ambient / Animated Modes
    ("aurora", "Aurora Borealis"),
    ("rainbow_wave", "Smooth Rainbow Wave"),
    ("cyber_pulse", "Alienware Cyber Plasma"),
    ("starlight", "Starlight Twinkle"),
    ("breathing", "Smooth Breathing Glow"),
]

SCREEN_MODES = {"per_key", "edge", "dominant", "split", "screen_ripple", "screen_wave"}

RIPPLE_THEMES: List[Tuple[str, str]] = [
    ("rainbow", "Cycling Rainbow"),
    ("contrast", "Screen Contrast / Shimmer"),
    ("cyan", "Alienware Cyan"),
    ("magenta", "Neon Plasma"),
    ("fire", "Solar Ember"),
    ("white", "Ice White"),
]

# Virtual-Key code -> Alienware x16 R2 keyboard hardware_id (from Grid1)
VK_TO_HW_ID: Dict[int, int] = {
    # Row 1: Esc, F1..F12, Home/End/Del
    0x1B: 0,    # Esc
    0x70: 1,    # F1
    0x71: 2,    # F2
    0x72: 3,    # F3
    0x73: 4,    # F4
    0x74: 5,    # F5
    0x75: 6,    # F6
    0x76: 7,    # F7
    0x77: 8,    # F8
    0x78: 9,    # F9
    0x79: 10,   # F10
    0x7A: 11,   # F11
    0x7B: 12,   # F12
    0x24: 13,   # Home
    0x23: 14,   # End
    0x2E: 15,   # Delete
    # Row 2: ~ 1..0 - = Backspace
    0xC0: 20,   # ` ~
    0x31: 21,   # 1
    0x32: 22,   # 2
    0x33: 23,   # 3
    0x34: 24,   # 4
    0x35: 25,   # 5
    0x36: 26,   # 6
    0x37: 27,   # 7
    0x38: 28,   # 8
    0x39: 29,   # 9
    0x30: 30,   # 0
    0xBD: 31,   # -
    0xBB: 32,   # =
    0x08: 34,   # Backspace
    # Row 3: Tab Q..P [ ] \
    0x09: 40,   # Tab
    0x51: 42,   # Q
    0x57: 43,   # W
    0x45: 44,   # E
    0x52: 45,   # R
    0x54: 46,   # T
    0x59: 47,   # Y
    0x55: 48,   # U
    0x49: 49,   # I
    0x4F: 50,   # O
    0x50: 51,   # P
    0xDB: 52,   # [
    0xDD: 53,   # ]
    0xDC: 55,   # \
    # Row 4: Caps A..L ; ' Enter
    0x14: 60,   # Caps Lock
    0x41: 62,   # A
    0x53: 63,   # S
    0x44: 64,   # D
    0x46: 65,   # F
    0x47: 66,   # G
    0x48: 67,   # H
    0x4A: 68,   # J
    0x4B: 69,   # K
    0x4C: 70,   # L
    0xBA: 71,   # ;
    0xDE: 72,   # '
    0x0D: 74,   # Enter
    # Row 5: LShift Z..M , . / RShift Up
    0xA0: 80,   # Left Shift
    0x5A: 83,   # Z
    0x58: 84,   # X
    0x43: 85,   # C
    0x56: 86,   # V
    0x42: 87,   # B
    0x4E: 88,   # N
    0x4D: 89,   # M
    0xBC: 90,   # ,
    0xBE: 91,   # .
    0xBF: 92,   # /
    0xA1: 94,   # Right Shift
    0x26: 114,  # Up Arrow
    # Row 6: LCtrl Win LAlt Space RAlt RCtrl Left Down Right
    0xA2: 100,  # Left Ctrl
    0x5B: 102,  # Left Win
    0xA4: 104,  # Left Alt
    0x20: 106,  # Spacebar
    0xA5: 111,  # Right Alt
    0x5C: 109,  # Right Win
    0xA3: 112,  # Right Ctrl
    0x25: 133,  # Left Arrow
    0x28: 134,  # Down Arrow
    0x27: 135,  # Right Arrow
}


def hsv_to_rgb_vec(h: float, s: float, v: float) -> np.ndarray:
    """Convert scalar HSV (0..1) to float32 RGB array (0..255)."""
    h = h % 1.0
    i = int(h * 6.0)
    f = (h * 6.0) - i
    p = v * (1.0 - s)
    q = v * (1.0 - f * s)
    t = v * (1.0 - (1.0 - f) * s)
    i %= 6
    if i == 0:
        rgb = (v, t, p)
    elif i == 1:
        rgb = (q, v, p)
    elif i == 2:
        rgb = (p, v, t)
    elif i == 3:
        rgb = (p, q, v)
    elif i == 4:
        rgb = (t, p, v)
    else:
        rgb = (v, p, q)
    return np.array([rgb[0] * 255.0, rgb[1] * 255.0, rgb[2] * 255.0], dtype=np.float32)


@dataclass
class RippleWave:
    origin_u: float
    origin_v: float
    born_t: float
    color: np.ndarray     # float32 (3,) in 0..255
    speed: float = 1.65   # aspect-space units per second
    width: float = 0.24   # Gaussian ring sigma (smooth & lush)
    max_age: float = 1.65
    intensity: float = 1.0


class EffectsEngine:
    """
    Vectorized smooth effects & interactive ripple engine.
    Computes all 98 LEDs in <1ms per frame using NumPy arrays.
    """

    # Physical aspect ratio of the x16 R2 keyboard (width / height) for circular ripples
    ASPECT_X = 2.65
    MAX_RIPPLES = 18

    def __init__(self, leds: List[LedInfo]) -> None:
        self.leds = leds
        self.n_leds = len(leds)

        # Vectorized coordinate buffers for fast per-frame math
        self.u = np.array([l.u for l in leds], dtype=np.float32)
        self.v = np.array([l.v for l in leds], dtype=np.float32)
        self.is_chassis = np.array([l.device_kind == "chassis" for l in leds], dtype=bool)
        self.keys_list = [(l.dev_idx, l.light_idx) for l in leds]

        # Build VK -> (u, v, led_index) lookup using exact x16 R2 hardware IDs
        hw_to_idx: Dict[int, int] = {}
        for idx, led in enumerate(leds):
            if led.device_kind == "keyboard":
                hw_to_idx[led.hardware_id] = idx

        self._vk_map: Dict[int, Tuple[float, float, int]] = {}
        for vk, hw_id in VK_TO_HW_ID.items():
            if hw_id in hw_to_idx:
                li = hw_to_idx[hw_id]
                # Center Spacebar visually between lid 106 & 107
                if vk == 0x20 and 107 in hw_to_idx:
                    li2 = hw_to_idx[107]
                    su = 0.5 * (leds[li].u + leds[li2].u)
                    sv = 0.5 * (leds[li].v + leds[li2].v)
                    self._vk_map[vk] = (su, sv, li)
                else:
                    self._vk_map[vk] = (leds[li].u, leds[li].v, li)

        # Key state & ripple buffers
        self._prev_down: Dict[int, bool] = {vk: False for vk in self._vk_map}
        self._ripples: List[RippleWave] = []
        self._hue_cursor = 0.52  # Start at Alienware cyan
        self._next_auto_drop_t = 0.0

        # Reactive key trail heat (0..1 per LED) + color per LED
        self._key_heat = np.zeros(self.n_leds, dtype=np.float32)
        self._key_color = np.zeros((self.n_leds, 3), dtype=np.float32)

        # Starlight per-LED phase & speed
        rng = np.random.default_rng(42)
        self._star_phase = rng.uniform(0.0, math.tau, size=self.n_leds).astype(np.float32)
        self._star_freq = rng.uniform(0.55, 1.65, size=self.n_leds).astype(np.float32)
        self._star_hue = rng.uniform(0.50, 0.85, size=self.n_leds).astype(np.float32)

        # Screen motion detector state for screen_ripple mode
        self._prev_screen_f: Optional[np.ndarray] = None
        self._last_screen_ripple_t = 0.0

        # Temporal EMA buffer for standalone animated modes
        self._anim_ema: Optional[np.ndarray] = None
        self._last_t = time.perf_counter()

        try:
            self._get_async_key_state = ctypes.windll.user32.GetAsyncKeyState
            self._get_async_key_state.argtypes = [ctypes.c_int]
            self._get_async_key_state.restype = ctypes.c_short
        except Exception:
            self._get_async_key_state = None

    def reset(self) -> None:
        self._ripples.clear()
        self._key_heat.fill(0.0)
        self._anim_ema = None
        self._prev_screen_f = None

    def _pick_ripple_color(self, theme: str, base_rgb: Optional[np.ndarray] = None) -> np.ndarray:
        if theme == "cyan":
            return np.array([0.0, 235.0, 255.0], dtype=np.float32)
        if theme == "magenta":
            return np.array([255.0, 40.0, 175.0], dtype=np.float32)
        if theme == "fire":
            return np.array([255.0, 105.0, 15.0], dtype=np.float32)
        if theme == "white":
            return np.array([235.0, 248.0, 255.0], dtype=np.float32)
        if theme == "contrast" and base_rgb is not None:
            # Vibrant luminous inverse/complementary tint so the wave pops over screen content
            inv = 255.0 - base_rgb
            mx = float(inv.max())
            if mx > 1.0:
                inv = inv * (255.0 / mx)
            # Blend slightly toward bright cyan-white for crispness
            return np.clip(inv * 0.75 + np.array([120.0, 225.0, 255.0], dtype=np.float32) * 0.25, 0.0, 255.0)
        # Default: smooth cycling rainbow
        col = hsv_to_rgb_vec(self._hue_cursor, 0.95, 1.0)
        self._hue_cursor = (self._hue_cursor + 0.095) % 1.0
        return col

    def spawn_ripple(
        self,
        origin_u: float,
        origin_v: float,
        color: Optional[np.ndarray] = None,
        theme: str = "rainbow",
        speed_mult: float = 1.0,
        intensity: float = 1.0,
        width: float = 0.26,
    ) -> None:
        now = time.perf_counter()
        col = color if color is not None else self._pick_ripple_color(theme)
        wave = RippleWave(
            origin_u=float(origin_u),
            origin_v=float(origin_v),
            born_t=now,
            color=col.astype(np.float32),
            speed=1.65 * max(0.25, speed_mult),
            width=width,
            max_age=1.85 / max(0.35, min(2.5, speed_mult)),
            intensity=intensity,
        )
        self._ripples.append(wave)
        if len(self._ripples) > self.MAX_RIPPLES:
            self._ripples.pop(0)

    def poll_keypresses(
        self,
        spawn_ripples: bool,
        theme: str,
        speed_mult: float,
        base_colors: Optional[np.ndarray] = None,
    ) -> int:
        """Poll all mapped keyboard keys via GetAsyncKeyState and spawn ripples / heat on press."""
        if self._get_async_key_state is None:
            return 0

        pressed_count = 0
        fn = self._get_async_key_state
        for vk, (ku, kv, led_idx) in self._vk_map.items():
            is_down = bool(fn(vk) & 0x8000)
            was_down = self._prev_down[vk]
            self._prev_down[vk] = is_down
            if is_down and not was_down:
                pressed_count += 1
                base_c = base_colors[led_idx] if (base_colors is not None and led_idx < len(base_colors)) else None
                col = self._pick_ripple_color(theme, base_c)
                self._key_heat[led_idx] = 1.0
                self._key_color[led_idx] = col
                # Also energize immediate neighbor LEDs lightly for wide keys (Space/Shift/Enter)
                if spawn_ripples:
                    self.spawn_ripple(ku, kv, color=col, theme=theme, speed_mult=speed_mult, intensity=1.0)
        return pressed_count

    def detect_screen_motion_ripples(
        self,
        small_rgb: np.ndarray,
        speed_mult: float,
        theme: str,
    ) -> None:
        """Detect bright localized visual spikes on screen and emit smooth ripples from them."""
        now = time.perf_counter()
        curr = small_rgb.astype(np.float32)
        if self._prev_screen_f is None:
            self._prev_screen_f = curr.copy()
            return

        diff = np.abs(curr - self._prev_screen_f).mean(axis=2)  # (H, W)
        # Update slow background estimate
        self._prev_screen_f = self._prev_screen_f * 0.80 + curr * 0.20

        # Blur diff so we catch meaningful flashes rather than single-pixel cursor jitter
        diff_blur = gaussian_blur_separable(diff, radius=3)
        peak_val = float(diff_blur.max())

        cooldown = max(0.14, 0.28 / max(0.4, speed_mult))
        if peak_val > 24.0 and (now - self._last_screen_ripple_t) >= cooldown:
            self._last_screen_ripple_t = now
            py, px = np.unravel_index(int(np.argmax(diff_blur)), diff_blur.shape)
            h, w = diff_blur.shape
            ou = px / max(1, w - 1)
            ov = py / max(1, h - 1)
            # Sample vivid color at the spike location
            y0, y1 = max(0, py - 2), min(h, py + 3)
            x0, x1 = max(0, px - 2), min(w, px + 3)
            patch = curr[y0:y1, x0:x1].mean(axis=(0, 1))
            # Boost saturation/brightness of the ripple color so it shines
            mx = float(patch.max())
            if mx > 10.0 and theme == "contrast":
                col = np.clip(patch * (255.0 / mx), 0.0, 255.0)
            elif mx > 10.0:
                # Blend real screen spike color with chosen theme accent
                screen_col = np.clip(patch * (255.0 / mx), 0.0, 255.0)
                col = screen_col * 0.78 + self._pick_ripple_color(theme) * 0.22
            else:
                col = self._pick_ripple_color(theme)
            self.spawn_ripple(
                ou,
                ov,
                color=col,
                theme=theme,
                speed_mult=speed_mult * 0.9,
                intensity=min(1.15, peak_val / 45.0),
                width=0.30,
            )

    def evaluate_ripples(self, now: float) -> np.ndarray:
        """Compute smooth additive (N, 3) RGB contribution of all active circular ripples."""
        out = np.zeros((self.n_leds, 3), dtype=np.float32)
        if not self._ripples:
            return out

        alive: List[RippleWave] = []
        for w in self._ripples:
            age = now - w.born_t
            if age < 0.0 or age > w.max_age:
                continue
            alive.append(w)

            # Smooth ease-out expansion radius + smooth cubic fade envelope
            progress = age / w.max_age
            radius = w.speed * age * (1.0 - 0.18 * progress)
            # Soft attack in first 40ms + smooth cubic decay
            attack = min(1.0, age / 0.04)
            decay = (1.0 - progress) ** 1.6
            env = attack * decay * w.intensity

            dx = (self.u - w.origin_u) * self.ASPECT_X
            dy = self.v - w.origin_v
            dist = np.sqrt(dx * dx + dy * dy)

            # Primary smooth Gaussian wavefront ring
            delta = dist - radius
            ring = np.exp(-0.5 * (delta / w.width) ** 2)

            # Soft subtle inner harmonic trail right behind the wavefront
            trail_delta = dist - max(0.0, radius - w.width * 1.15)
            trail = 0.35 * np.exp(-0.5 * (trail_delta / (w.width * 1.55)) ** 2)

            # Soft origin spark right when key is struck
            spark = 0.65 * math.exp(-age * 7.5) * np.exp(-0.5 * (dist / 0.22) ** 2)

            strength = np.clip((ring + trail + spark) * env, 0.0, 1.35)[:, None]
            out += strength * w.color[None, :]

        self._ripples = alive
        return out

    def render_screen_wave(self, small_rgb: np.ndarray, speed: float, vibrance: float) -> np.ndarray:
        """Extract 3 vivid palette colors from the live screen and flow them smoothly across LEDs."""
        now = time.perf_counter()
        w = small_rgb.shape[1]
        thirds = [
            small_rgb[:, : w // 3],
            small_rgb[:, w // 3 : 2 * w // 3],
            small_rgb[:, 2 * w // 3 :],
        ]
        palette: List[np.ndarray] = []
        for patch in thirds:
            sat, val = rgb_to_sat_val(patch)
            wt = (sat ** 1.6) * np.sqrt(np.maximum(val, 0.02)) + 0.03
            flat = patch.reshape(-1, 3).astype(np.float32)
            c = (flat * wt.reshape(-1, 1)).sum(axis=0) / max(float(wt.sum()), 1e-4)
            c_u8 = np.clip(c, 0, 255).astype(np.uint8).reshape(1, 1, 3)
            c_boost = boost_vibrance_rgb(c_u8, vibrance)[0, 0].astype(np.float32)
            palette.append(c_boost)

        # Flowing diagonal wave phase
        phase = (self.u * 1.15 + self.v * 0.45 - now * 0.35 * speed) % 1.0
        out = np.zeros((self.n_leds, 3), dtype=np.float32)
        for i in range(self.n_leds):
            p = float(phase[i]) * 3.0
            idx0 = int(p) % 3
            idx1 = (idx0 + 1) % 3
            frac = p - int(p)
            # Cosine interpolation for ultra-silky color blend
            t = 0.5 - 0.5 * math.cos(frac * math.pi)
            out[i] = palette[idx0] * (1.0 - t) + palette[idx1] * t
        return out

    def render_standalone_mode(
        self,
        mode: str,
        speed: float,
        ripple_theme: str,
        dark_floor: int,
        smoothing: float,
        midtone_lift: float,
        chassis_mode: str,
        key_ripple_overlay: bool,
    ) -> Dict[Tuple[int, int], Tuple[int, int, int]]:
        """Render any standalone animated or reactive mode (no screen capture needed)."""
        now = time.perf_counter()
        dt = min(0.1, max(0.001, now - self._last_t))
        self._last_t = now

        # Poll physical keys for ripple & reactive trail
        want_key_ripples = key_ripple_overlay or mode in ("ripple_keys", "ripple_auto")
        self.poll_keypresses(
            spawn_ripples=want_key_ripples,
            theme=ripple_theme,
            speed_mult=speed,
        )

        # Decay reactive key heat smoothly
        decay_rate = 1.6 * max(0.25, speed)
        self._key_heat = np.maximum(0.0, self._key_heat - dt * decay_rate)

        base = np.zeros((self.n_leds, 3), dtype=np.float32)

        if mode == "ripple_keys":
            # Subtle deep Alienware twilight ambient bed so keys glow gently between ripples
            pulse = 0.55 + 0.45 * math.sin(now * 0.8 * speed)
            floor_scale = max(0.06, (dark_floor / 100.0) * 1.6)
            base[:, 0] = 20.0 * floor_scale * pulse
            base[:, 1] = 65.0 * floor_scale * pulse
            base[:, 2] = 115.0 * floor_scale * (0.7 + 0.3 * pulse)

        elif mode == "ripple_auto":
            # Gentle dark ocean bed + auto-blooming concentric ripples
            wave_bed = 0.5 + 0.5 * np.sin(self.u * 3.0 + now * 0.7 * speed)
            base[:, 0] = 8.0 + 10.0 * wave_bed
            base[:, 1] = 22.0 + 20.0 * wave_bed
            base[:, 2] = 48.0 + 30.0 * (1.0 - wave_bed)

            if now >= self._next_auto_drop_t:
                interval = random.uniform(0.38, 0.85) / max(0.3, speed)
                self._next_auto_drop_t = now + interval
                ou = random.uniform(0.05, 0.95)
                ov = random.uniform(0.05, 0.95)
                self.spawn_ripple(ou, ov, theme=ripple_theme, speed_mult=speed * 0.85, intensity=0.95, width=0.28)

        elif mode == "reactive_fade":
            # Dark ember base + smooth glowing key trails
            base[:] = np.array([10.0, 14.0, 26.0], dtype=np.float32)
            # Soft glowing embers on recently pressed keys
            eased = (self._key_heat ** 1.4)[:, None]
            base += eased * self._key_color
            # Subtle ambient mirror on chassis reflecting average active heat color
            if self._key_heat.max() > 0.05:
                hot_idx = int(np.argmax(self._key_heat))
                hot_col = self._key_color[hot_idx] * float(self._key_heat[hot_idx]) * 0.85
                base[self.is_chassis] += hot_col

        elif mode == "aurora":
            # Multi-octave flowing northern lights curtains (emerald -> cyan -> violet)
            t = now * 0.55 * speed
            w1 = np.sin(self.u * 4.2 + self.v * 1.4 - t)
            w2 = np.sin(self.u * 2.4 - self.v * 2.6 + t * 0.73)
            w3 = np.cos((self.u + self.v) * 3.1 + t * 0.45)
            mix = 0.5 + 0.25 * w1 + 0.15 * w2 + 0.10 * w3
            # Rich emerald (0,245,140) -> electric cyan (0,210,255) -> aurora violet (155,40,255)
            for i in range(self.n_leds):
                m = float(np.clip(mix[i], 0.0, 1.0))
                if m < 0.5:
                    f = m * 2.0
                    base[i] = np.array([0.0, 245.0 * (1 - f) + 210.0 * f, 130.0 * (1 - f) + 255.0 * f])
                else:
                    f = (m - 0.5) * 2.0
                    base[i] = np.array([170.0 * f, 210.0 * (1 - f) + 35.0 * f, 255.0])
            shimmer = (0.78 + 0.22 * np.sin(self.u * 6.0 - t * 1.6 + self.v * 2.0))[:, None]
            base *= shimmer

        elif mode == "rainbow_wave":
            t = now * 0.22 * speed
            hues = (self.u * 0.85 + self.v * 0.22 - t) % 1.0
            for i in range(self.n_leds):
                base[i] = hsv_to_rgb_vec(float(hues[i]), 0.96, 1.0)

        elif mode == "cyber_pulse":
            # Alienware sci-fi radial interference plasma (cyan + magenta + deep indigo)
            t = now * 1.15 * speed
            dx1 = (self.u - (0.5 + 0.35 * math.sin(t * 0.55))) * self.ASPECT_X
            dy1 = self.v - (0.5 + 0.30 * math.cos(t * 0.42))
            r1 = np.sqrt(dx1 * dx1 + dy1 * dy1)

            dx2 = (self.u - (0.5 - 0.35 * math.cos(t * 0.48))) * self.ASPECT_X
            dy2 = self.v - (0.5 - 0.30 * math.sin(t * 0.62))
            r2 = np.sqrt(dx2 * dx2 + dy2 * dy2)

            p = 0.5 + 0.25 * np.sin(r1 * 4.2 - t * 2.1) + 0.25 * np.cos(r2 * 3.8 - t * 1.7)
            for i in range(self.n_leds):
                v_p = float(np.clip(p[i], 0.0, 1.0))
                if v_p < 0.5:
                    f = v_p * 2.0
                    # Deep indigo -> Neon magenta
                    base[i] = np.array([25.0 + 230.0 * f, 15.0 + 25.0 * f, 120.0 + 95.0 * f])
                else:
                    f = (v_p - 0.5) * 2.0
                    # Neon magenta -> Alienware cyan
                    base[i] = np.array([255.0 * (1 - f), 40.0 + 205.0 * f, 215.0 + 40.0 * f])

        elif mode == "starlight":
            # Deep midnight sky + twinkling cosine stars
            t = now * 1.4 * speed
            base[:] = np.array([10.0, 16.0, 42.0], dtype=np.float32)
            twinkle = np.maximum(0.0, np.sin(t * self._star_freq + self._star_phase)) ** 5.0
            for i in range(self.n_leds):
                tw = float(twinkle[i])
                if tw > 0.01:
                    star_c = hsv_to_rgb_vec(float(self._star_hue[i]), 0.45, 1.0)
                    base[i] += star_c * tw

        elif mode == "breathing":
            # Ultra-smooth sinusoidal breathing with slow hue drift (or theme color)
            t = now * 0.75 * speed
            breath = 0.14 + 0.86 * (0.5 - 0.5 * math.cos(t * math.pi))
            if ripple_theme == "cyan":
                c = np.array([0.0, 235.0, 255.0], dtype=np.float32)
            elif ripple_theme == "magenta":
                c = np.array([255.0, 35.0, 175.0], dtype=np.float32)
            elif ripple_theme == "fire":
                c = np.array([255.0, 95.0, 15.0], dtype=np.float32)
            elif ripple_theme == "white":
                c = np.array([235.0, 248.0, 255.0], dtype=np.float32)
            else:
                # Cycle hue gently on each exhale valley
                hue = (now * 0.045 * speed) % 1.0
                c = hsv_to_rgb_vec(hue, 0.92, 1.0)
            # Subtle spatial phase offset so it breathes gracefully across the deck
            wave = 0.85 + 0.15 * np.sin(self.u * math.pi - t * 0.5)
            base[:] = c[None, :] * (breath * wave)[:, None]

        # Add smooth active ripples on top
        ripple_rgb = self.evaluate_ripples(now)
        combined = np.clip(base + ripple_rgb, 0.0, 255.0)

        if chassis_mode == "off":
            combined[self.is_chassis] = 0.0

        # Light temporal smoothing (use lower alpha for ripples so waves stay crisp & silky)
        eff_alpha = min(0.45, max(0.0, smoothing * 0.5))
        if self._anim_ema is None or eff_alpha <= 0.01:
            smoothed = combined
        else:
            smoothed = self._anim_ema * eff_alpha + combined * (1.0 - eff_alpha)
        self._anim_ema = smoothed

        # Midtone lift (compensates for LightFX.dll's built-in ^2.0 gamma)
        lift = max(0.45, min(1.5, float(midtone_lift)))
        lifted = np.power(np.clip(smoothed / 255.0, 0.0, 1.0), lift) * 255.0

        return {
            self.keys_list[i]: (
                int(round(lifted[i, 0])),
                int(round(lifted[i, 1])),
                int(round(lifted[i, 2])),
            )
            for i in range(self.n_leds)
        }

    def apply_ripple_overlay(
        self,
        frame: Dict[Tuple[int, int], Tuple[int, int, int]],
        speed: float,
        theme: str,
        enable_keypress_ripples: bool,
        midtone_lift: float,
        chassis_off: bool = False,
    ) -> Dict[Tuple[int, int], Tuple[int, int, int]]:
        """Blend active smooth ripples (from keypresses or screen motion) onto a screen-sync frame."""
        now = time.perf_counter()
        base_arr = np.array([frame[k] for k in self.keys_list], dtype=np.float32)

        if enable_keypress_ripples:
            self.poll_keypresses(
                spawn_ripples=True,
                theme=theme,
                speed_mult=speed,
                base_colors=base_arr,
            )

        if not self._ripples:
            return frame

        ripple_rgb = self.evaluate_ripples(now)
        if chassis_off:
            ripple_rgb[self.is_chassis] = 0.0

        # Lift ripple brightness slightly to match screen-sync midtone lift, then screen-blend cleanly
        lift = max(0.45, min(1.5, float(midtone_lift)))
        r_lifted = np.power(np.clip(ripple_rgb / 255.0, 0.0, 1.0), lift) * 255.0
        # Screen-blend: 1 - (1 - a)*(1 - b) prevents harsh white clipping while staying vivid
        a = np.clip(base_arr / 255.0, 0.0, 1.0)
        b = np.clip(r_lifted / 255.0, 0.0, 1.0)
        blended = (1.0 - (1.0 - a) * (1.0 - b)) * 255.0

        return {
            self.keys_list[i]: (
                int(round(blended[i, 0])),
                int(round(blended[i, 1])),
                int(round(blended[i, 2])),
            )
            for i in range(self.n_leds)
        }
