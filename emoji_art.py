"""
Animated Pixel-Art Emoji & Custom Per-LED Map Engine for Alienware x16 R2.

Designed specifically around the Alienware x16 R2's 17x6 physical per-key grid
(columns 3..19, rows 1..6) so every pixel lands on real physical keys with zero
missing gaps (respecting the spacebar-to-Right-Alt gap at col 11, row 6).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np

from lightfx_driver import LedInfo


GRID_ORIGIN_COL = 3
GRID_ORIGIN_ROW = 1
ART_W = 16  # cols 3..18 (main key block)
ART_H = 6   # rows 1..6


@dataclass(frozen=True)
class EmojiSpec:
    key: str
    label: str
    grid: Tuple[str, ...]                     # 6 strings of length 16
    palette: Dict[str, Tuple[int, int, int]]  # char -> (r, g, b)
    chassis_rgb: Tuple[int, int, int]         # matching stadium/logo glow
    bg_tint: Tuple[int, int, int]             # subtle background aura tint
    anim_kind: str                            # animation preset name


# Note on x16 R2 physical row 5 (bottom row, r=5):
#   c=0..7 (Ctrl..Space) and c=9..15 (RAlt..Right) have LEDs; c=8 (col 11) is blank.
#   Centering symmetric art around c=6..7 ensures every single row hits real keys!
EMOJI_LIST: List[EmojiSpec] = [
    EmojiSpec(
        key="heart",
        label="Red Heart (Beating)",
        grid=(
            "....RR...RR.....",
            "...RHHWRRHHR....",
            "...RRRRRRRRR....",
            "....RRRRRRR.....",
            ".....RRRRR......",
            ".......R........",
        ),
        palette={
            "R": (255, 10, 28),
            "H": (255, 70, 95),
            "W": (255, 175, 190),
        },
        chassis_rgb=(255, 12, 32),
        bg_tint=(38, 4, 12),
        anim_kind="heartbeat",
    ),
    EmojiSpec(
        key="alien",
        label="Alienware Head",
        grid=(
            ".....CCCCCC.....",
            "...CCCCCCCCCC...",
            "...C.ECCCCE.C...",
            "....CCEEEECC....",
            ".....CCCCCC.....",
            "......CCCC......",
        ),
        palette={
            "C": (0, 235, 255),
            "E": (15, 255, 110),
        },
        chassis_rgb=(0, 235, 255),
        bg_tint=(6, 22, 38),
        anim_kind="alien_glow",
    ),
    EmojiSpec(
        key="smiley",
        label="Happy Smiley",
        grid=(
            "....YYYYYYYY....",
            "...YYEYYYYEYY...",
            "...YYYYYYYYYY...",
            "...YYSYYYYYSY...",
            "....YYSSSSYY....",
            ".....YYYYYY.....",
        ),
        palette={
            "Y": (255, 200, 0),
            "E": (20, 40, 255),
            "S": (255, 70, 20),
        },
        chassis_rgb=(255, 190, 0),
        bg_tint=(28, 20, 4),
        anim_kind="blink",
    ),
    EmojiSpec(
        key="fire",
        label="Flickering Fire",
        grid=(
            ".......R........",
            "......ROR.......",
            ".....ROOOR......",
            "....ROYYOOR.....",
            "...ROYYYYOOR....",
            "....RROOORR.....",
        ),
        palette={
            "R": (255, 30, 0),
            "O": (255, 115, 0),
            "Y": (255, 235, 40),
        },
        chassis_rgb=(255, 85, 0),
        bg_tint=(38, 10, 0),
        anim_kind="flicker",
    ),
    EmojiSpec(
        key="star",
        label="Golden Star",
        grid=(
            ".......Y........",
            "......YYY.......",
            "..YYYYYWWYYYY...",
            "....YYYYYYY.....",
            "...YYY...YYY....",
            "..YY.......YY...",
        ),
        palette={
            "Y": (255, 205, 0),
            "W": (255, 255, 190),
        },
        chassis_rgb=(255, 210, 20),
        bg_tint=(14, 14, 42),
        anim_kind="twinkle",
    ),
    EmojiSpec(
        key="bolt",
        label="Lightning Bolt",
        grid=(
            "........YYY.....",
            ".......YYY......",
            ".....YYYYYY.....",
            "......YYYYY.....",
            ".....YYY........",
            "....YY..........",
        ),
        palette={
            "Y": (255, 235, 20),
        },
        chassis_rgb=(255, 230, 30),
        bg_tint=(10, 18, 45),
        anim_kind="surge",
    ),
    EmojiSpec(
        key="crown",
        label="Royal Crown",
        grid=(
            "..Y....Y....Y...",
            "..YY..YYY..YY...",
            "..YYYYYYYYYYY...",
            "..YRYBYYYGYRY...",
            "..YYYYYYYYYYY...",
            "...GGGGGGGGG....",
        ),
        palette={
            "Y": (255, 195, 0),
            "G": (255, 145, 0),
            "R": (255, 20, 60),
            "B": (0, 215, 255),
        },
        chassis_rgb=(255, 185, 0),
        bg_tint=(28, 12, 38),
        anim_kind="shimmer",
    ),
    EmojiSpec(
        key="ghost",
        label="Arcade Ghost",
        grid=(
            ".....CCCCCC.....",
            "....CCCCCCCC....",
            "...CCWCCWCCCC...",
            "...CCBCCBCCCC...",
            "...CCCCCCCCCC...",
            "...CC.CC..CC....",
        ),
        palette={
            "C": (0, 225, 255),
            "W": (255, 255, 255),
            "B": (25, 55, 255),
        },
        chassis_rgb=(0, 210, 255),
        bg_tint=(20, 8, 40),
        anim_kind="float",
    ),
    EmojiSpec(
        key="music",
        label="Music Note",
        grid=(
            "......PPPPPPP...",
            "......PP...PP...",
            "......PP...PP...",
            "....PPPP..PPP...",
            "...PPPP..PPPP...",
            "....PP.....PP...",
        ),
        palette={
            "P": (255, 35, 180),
        },
        chassis_rgb=(255, 40, 185),
        bg_tint=(18, 8, 42),
        anim_kind="pulse",
    ),
    EmojiSpec(
        key="dual_hearts",
        label="Dual Hearts (Pink + Cyan)",
        grid=(
            ".PP..PP..CC..CC.",
            "PPPPPPPPCCCCCCCC",
            "PPPPPPPPCCCCCCCC",
            ".PPPPPP..CCCCCC.",
            "..PPPP....CCCC..",
            "...PP......CC...",
        ),
        palette={
            "P": (255, 30, 130),
            "C": (0, 225, 255),
        },
        chassis_rgb=(255, 40, 165),
        bg_tint=(20, 8, 28),
        anim_kind="heartbeat",
    ),
    EmojiSpec(
        key="rainbow_arc",
        label="Rainbow Arc",
        grid=(
            "....RRRRRRRR....",
            "..RROOOOOOOORR..",
            ".ROOYYYYYYYYOOR.",
            ".OYGGGGGGGGGGYO.",
            "OYGBBBBBBBBBGBYO",
            "WW.V........V.WW",
        ),
        palette={
            "R": (255, 25, 25),
            "O": (255, 125, 0),
            "Y": (255, 230, 0),
            "G": (20, 240, 70),
            "B": (0, 175, 255),
            "V": (175, 45, 255),
            "W": (220, 240, 255),
        },
        chassis_rgb=(0, 210, 255),
        bg_tint=(10, 16, 30),
        anim_kind="shimmer",
    ),
    EmojiSpec(
        key="gaming",
        label="Pro Gamer (WASD + Arrows)",
        grid=(
            "PPPPPPPPPPPPPPPP",
            "PPPPPYYYYYYPPPPP",
            "PPWPPPPPPPPPPPPP",
            "PASDPPPPPPPPPPPP",
            "PPPPPPPPPPPPPPAP",
            "PPPPGGGGPPPPAAAP",
        ),
        palette={
            "W": (0, 245, 255),
            "A": (255, 25, 65),
            "S": (0, 245, 255),
            "D": (0, 245, 255),
            "Y": (255, 185, 0),
            "G": (0, 255, 130),
            "P": (48, 18, 95),
        },
        chassis_rgb=(0, 235, 255),
        bg_tint=(20, 8, 38),
        anim_kind="pulse",
    ),
]

EMOJI_BY_KEY: Dict[str, EmojiSpec] = {e.key: e for e in EMOJI_LIST}

EMOJI_BG_MODES: List[Tuple[str, str]] = [
    ("dark", "Dark / Clean"),
    ("glow", "Soft Matching Aura"),
    ("screen", "Live Screen Sync Behind Emoji"),
]


def _clamp_rgb(r: float, g: float, b: float) -> Tuple[int, int, int]:
    return (
        max(0, min(255, int(round(r)))),
        max(0, min(255, int(round(g)))),
        max(0, min(255, int(round(b)))),
    )


def render_emoji_frame(
    emoji_key: str,
    leds: List[LedInfo],
    speed: float = 1.0,
    animate: bool = True,
    bg_mode: str = "glow",
    chassis_mode: str = "spatial",
    midtone_lift: float = 0.78,
    screen_bg_frame: Optional[Dict[Tuple[int, int], Tuple[int, int, int]]] = None,
    now: Optional[float] = None,
) -> Dict[Tuple[int, int], Tuple[int, int, int]]:
    """
    Render an animated (or static) pixel-art emoji onto all 98 Alienware x16 R2 LEDs.
    """
    spec = EMOJI_BY_KEY.get(emoji_key, EMOJI_LIST[0])
    t = (time.perf_counter() if now is None else now) * max(0.25, speed)
    lift = max(0.45, min(1.5, float(midtone_lift)))

    # Compute global & per-animation modifiers
    global_scale = 1.0
    blink_closed = False
    surge_flash = 0.0
    if animate:
        if spec.anim_kind == "heartbeat":
            # Authentic double-peak lub-dub heartbeat every ~1.25s
            cyc = (t * 0.85) % 1.0
            beat1 = math.exp(-((cyc - 0.14) / 0.065) ** 2)
            beat2 = 0.72 * math.exp(-((cyc - 0.30) / 0.075) ** 2)
            global_scale = 0.52 + 0.55 * max(beat1, beat2)
        elif spec.anim_kind == "pulse":
            global_scale = 0.65 + 0.35 * (0.5 + 0.5 * math.sin(t * 2.8))
        elif spec.anim_kind == "blink":
            cyc = (t * 0.32) % 1.0
            blink_closed = 0.88 <= cyc <= 0.94
        elif spec.anim_kind == "surge":
            cyc = (t * 0.9) % 1.0
            surge_flash = math.exp(-((cyc - 0.2) / 0.05) ** 2) + 0.6 * math.exp(-((cyc - 0.33) / 0.04) ** 2)
            global_scale = 0.62 + 0.45 * min(1.0, surge_flash)
        elif spec.anim_kind == "alien_glow":
            global_scale = 0.78 + 0.22 * math.sin(t * 2.0)

    out: Dict[Tuple[int, int], Tuple[int, int, int]] = {}

    for led in leds:
        key = (led.dev_idx, led.light_idx)

        if led.device_kind == "chassis":
            if chassis_mode == "off":
                out[key] = (0, 0, 0)
                continue
            if bg_mode == "screen" and screen_bg_frame is not None and key in screen_bg_frame:
                sc = screen_bg_frame[key]
                # Blend chassis 55% emoji accent + 45% live screen
                cr = spec.chassis_rgb[0] * 0.55 * global_scale + sc[0] * 0.45
                cg = spec.chassis_rgb[1] * 0.55 * global_scale + sc[1] * 0.45
                cb = spec.chassis_rgb[2] * 0.55 * global_scale + sc[2] * 0.45
            else:
                wave = 0.80 + 0.20 * math.sin(t * 2.2 + led.u * math.tau) if animate else 1.0
                cr = spec.chassis_rgb[0] * global_scale * wave
                cg = spec.chassis_rgb[1] * global_scale * wave
                cb = spec.chassis_rgb[2] * global_scale * wave
            rgb = _clamp_rgb(cr, cg, cb)
            out[key] = _apply_lift(rgb, lift)
            continue

        # Map physical keyboard Grid1 cell -> emoji art (c, r)
        ch = "."
        art_c, art_r = -1, -1
        for gc, gr in led.grid_cells:
            ac = gc - GRID_ORIGIN_COL
            ar = gr - GRID_ORIGIN_ROW
            if 0 <= ar < ART_H and 0 <= ac < ART_W:
                candidate = spec.grid[ar][ac]
                if candidate != ".":
                    ch = candidate
                    art_c, art_r = ac, ar
                    break
                art_c, art_r = ac, ar

        # Handle smiling blink (temporarily turn eyes yellow)
        if blink_closed and spec.key == "smiley" and ch == "E":
            ch = "Y"

        if ch != "." and ch in spec.palette:
            r, g, b = spec.palette[ch]
            local_scale = global_scale

            if animate:
                if spec.anim_kind == "flicker":
                    # Rising organic flame shimmer per column & row
                    fl = 0.72 + 0.28 * math.sin(t * 9.0 + art_c * 1.7 - art_r * 1.3)
                    fl2 = 0.85 + 0.15 * math.cos(t * 14.5 - art_c * 2.3)
                    local_scale = fl * fl2
                    # Slight yellow-to-orange tip shift on top rows
                    if art_r <= 2:
                        g = min(255, int(g + 45 * max(0.0, math.sin(t * 8.0 + art_c))))
                elif spec.anim_kind == "twinkle":
                    tw = 0.70 + 0.30 * math.sin(t * 4.5 + art_c * 1.1 + art_r * 1.9)
                    local_scale = tw
                elif spec.anim_kind == "shimmer":
                    sh = 0.78 + 0.22 * math.sin(t * 3.8 - art_c * 0.65 + art_r * 0.4)
                    local_scale = sh
                elif spec.anim_kind == "float":
                    fl = 0.80 + 0.20 * math.sin(t * 3.0 + art_r * 0.8)
                    local_scale = fl
                elif spec.anim_kind == "surge" and surge_flash > 0.25:
                    # Bright electric cyan-white bolt flash
                    r = min(255, r + int(90 * surge_flash))
                    g = min(255, g + int(120 * surge_flash))
                    b = min(255, b + int(220 * surge_flash))
                elif spec.anim_kind == "alien_glow" and ch == "E":
                    # Alien eyes pulse extra bright emerald
                    eye_p = 0.75 + 0.35 * math.sin(t * 4.0)
                    local_scale = eye_p

            rgb = _clamp_rgb(r * local_scale, g * local_scale, b * local_scale)
            out[key] = _apply_lift(rgb, lift)
        else:
            # Background pixel
            if bg_mode == "screen" and screen_bg_frame is not None and key in screen_bg_frame:
                sc = screen_bg_frame[key]
                # Keep screen slightly dimmed (52%) so the emoji pops clearly in front!
                out[key] = (int(sc[0] * 0.52), int(sc[1] * 0.52), int(sc[2] * 0.52))
            elif bg_mode == "glow":
                aura = 0.75 + 0.25 * math.sin(t * 1.8 + led.u * 3.0) if animate else 1.0
                rgb = _clamp_rgb(
                    spec.bg_tint[0] * aura,
                    spec.bg_tint[1] * aura,
                    spec.bg_tint[2] * aura,
                )
                out[key] = _apply_lift(rgb, lift)
            else:
                out[key] = (0, 0, 0)

    return out


def _apply_lift(rgb: Tuple[int, int, int], lift: float) -> Tuple[int, int, int]:
    if abs(lift - 1.0) < 0.01:
        return rgb
    return (
        int(round(((rgb[0] / 255.0) ** lift) * 255.0)),
        int(round(((rgb[1] / 255.0) ** lift) * 255.0)),
        int(round(((rgb[2] / 255.0) ** lift) * 255.0)),
    )


def led_storage_key(led: LedInfo) -> str:
    """Stable JSON-safe identifier for each physical LED (e.g., 'kb:42' or 'ch:61')."""
    prefix = "kb" if led.device_kind == "keyboard" else "ch"
    return f"{prefix}:{led.hardware_id}"


def render_custom_led_frame(
    custom_colors: Dict[str, List[int]],
    leds: List[LedInfo],
    chassis_mode: str = "spatial",
    midtone_lift: float = 0.78,
) -> Dict[Tuple[int, int], Tuple[int, int, int]]:
    """Render user-defined per-LED custom colors onto all 98 LEDs."""
    lift = max(0.45, min(1.5, float(midtone_lift)))
    out: Dict[Tuple[int, int], Tuple[int, int, int]] = {}
    for led in leds:
        key = (led.dev_idx, led.light_idx)
        if led.device_kind == "chassis" and chassis_mode == "off":
            out[key] = (0, 0, 0)
            continue
        sk = led_storage_key(led)
        raw = custom_colors.get(sk)
        if raw and len(raw) == 3:
            rgb = _clamp_rgb(raw[0], raw[1], raw[2])
            out[key] = _apply_lift(rgb, lift)
        else:
            out[key] = (0, 0, 0)
    return out


def snapshot_emoji_to_custom(
    emoji_key: str,
    leds: List[LedInfo],
    bg_mode: str = "dark",
) -> Dict[str, List[int]]:
    """Convert any built-in emoji into an editable per-LED color dictionary for Custom Paint."""
    frame = render_emoji_frame(
        emoji_key=emoji_key,
        leds=leds,
        animate=False,
        bg_mode=bg_mode if bg_mode != "screen" else "dark",
        chassis_mode="spatial",
        midtone_lift=1.0,  # store raw linear RGB in custom map so lift isn't doubled
    )
    result: Dict[str, List[int]] = {}
    for led in leds:
        rgb = frame.get((led.dev_idx, led.light_idx), (0, 0, 0))
        if rgb != (0, 0, 0):
            result[led_storage_key(led)] = [int(rgb[0]), int(rgb[1]), int(rgb[2])]
    return result
