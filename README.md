# AlienSync — Standalone Screen-Synced RGB & Smooth Effects for Alienware x16 R2

A lightweight, **100% standalone** real-time screen-to-RGB studio and smooth effects engine built for the **Alienware x16 R2**.

- **Zero Alienware Command Center (AWCC) required**
- **Zero AlienFX-Tools / `LightFX.dll` required**
- **Zero Python required** (when using the standalone `AlienSync.exe` release!)
- **Zero Administrator privileges required**

Talks directly to both Alienware USB HID lighting controllers via Windows native HID APIs:
- **88 per-key RGB keyboard LEDs** (`VID 0x0D62`, APIv5 Darfon controller) mapped to their exact physical 22×9 layout
- **10 AW-ELC chassis / stadium ring / logo / touchpad LEDs** (`VID 0x187C`, APIv4 controller)

*(Automatically falls back to `LightFX.dll` if present and no native APIv4/APIv5 HID devices are detected.)*

---

## Quick Start

### Option 1: Standalone `AlienSync.exe` (No Python / No Install)
1. Download `AlienSync.exe` from the [Releases](../../releases) page (or build it locally via `build_exe.bat`).
2. Double-click `AlienSync.exe` — your keyboard and chassis RGB sync immediately!
3. Optional: check **"Start silently in background with Windows"** inside the app so it launches automatically on login (`AlienSync.exe --headless`).

### Option 2: Run from Source (Python 3.10+)
```bash
pip install -r requirements.txt
python aliensync.py
```
CLI options:
- `python aliensync.py` — Launch dark-mode GUI & start syncing immediately
- `python aliensync.py --headless` — Run silently in background using `config.json`
- `python aliensync.py --test` — Run a 2.6-second live smooth ripple hardware test

---

## All 14 Lighting Modes

### Screen-Sync Modes (Hybrid Intel + NVIDIA Optimus Safe!)
Uses fast GDI capture (`mss`) + pure NumPy processing — works cleanly across both iGPU/dGPU displays and DirectX 12 borderless games where DXGI capture often fails. Supports **Auto (Active Window's Monitor)**, specific monitor selection, or **All Monitors Combined**.

1. **Screen Sync: Per-Key Spatial (2D Mirror)** — Every individual key mirrors its exact matching region on screen.
2. **Screen Sync: Edge Ambilight (Cinema)** — Samples outer screen borders for movie/gaming surround glow.
3. **Screen Sync: Vivid Dominant** — Extracts the richest accent color on screen across all LEDs.
4. **Screen Sync: Left / Right Split** — Smooth stereo color gradient from left half to right half of your screen.
5. **Screen Sync: Motion Ripples** — Automatically fires smooth circular ripples from wherever bright flashes or action happen on screen.
6. **Screen Sync: Flowing Palette Wave** — Extracts the live palette from your screen and flows it smoothly as a diagonal ribbon.

### Smooth Ripple & Reactive Modes
7. **Smooth Typing Ripple** — Aspect-corrected circular Gaussian waves expand smoothly from every key you press.
8. **Raindrop Ripples (Auto + Keys)** — Organic concentric ripples bloom continuously across the keyboard like glowing raindrops on water, plus react to your typing.
9. **Reactive Key Trail (Embers)** — Keys ignite brightly on press and fade out smoothly like warm embers.

### Smooth Animated Modes
10. **Aurora Borealis** — Multi-layer flowing emerald, cyan, and violet northern lights curtains.
11. **Smooth Rainbow Wave** — Liquid diagonal spectrum wave.
12. **Alienware Cyber Plasma** — Smooth 2D radial interference plasma waves in cyan, violet, and magenta.
13. **Starlight Twinkle** — Deep midnight sky with soft cosine-eased twinkling stars.
14. **Smooth Breathing Glow** — Silky sinusoidal breathing in your chosen color theme or cycling spectrum.

---

## Keypress Ripple Overlay & Live Controls
- **Smooth Keypress Ripple Overlay:** Toggle on to fire circular typing ripples **on top of any mode** (including live 2D Screen Sync!).
- **Interactive Preview Canvas:** Click any key in the live preview to trigger a ripple, or click Chassis `#1–#10` to blink & identify that physical zone on your laptop.
- **Tuning:** Brightness, Effect/Ripple Speed (`0.25x–2.5x`), Screen Vibrance, Temporal Smoothing, Target FPS (`15–60`), Dark Scene Floor, and Auto-Crop Cinema Black Bars.

---

## Building the Standalone `.exe` Yourself
```bat
pip install -r requirements.txt pyinstaller
build_exe.bat
```
Outputs a single self-contained `dist\AlienSync.exe`.

## Notes & Credits
- Keep Alienware Command Center (AWCC) lighting or `alienfx-gui.exe` closed while AlienSync is running so they don't compete over the USB HID controllers (`alienfan-gui.exe` for fan control works fine alongside AlienSync).
- Low-level Alienware APIv4 / APIv5 USB HID packet protocol references credited to **T-Troll**'s MIT-licensed [alienfx-tools / AlienRGB-SDK](https://github.com/T-Troll/alienfx-tools).
- Licensed under the [MIT License](LICENSE).
