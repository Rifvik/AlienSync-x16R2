# AlienSync — Standalone Screen-Synced RGB, Animated Emojis & Per-LED Studio for Alienware x16 R2

> **NEW in v2 (`rust-tauri/`):** Native **Rust + Tauri v2** rewrite (**4.43 MB** single `.exe`, zero Python/Node/AWCC/LightFX.dll) adding **WASAPI Loopback 16-band Audio Visualizer** (`audio_spectrum` & `audio_pulse`), **event-driven Win32 `WH_KEYBOARD_LL` keyboard hook**, **Live GPU/CPU Thermal Guard** (dynamic `nvml.dll`), **Per-Game Auto-Profile Switching**, **WLED UDP DDP desk-strip sync**, and a modern 60 FPS interactive 98-LED Studio UI. Build directly with `cd rust-tauri\src-tauri && cargo build --release` (or `rust-tauri\build_release.bat`).

A lightweight, **100% standalone** real-time screen-to-RGB studio, animated pixel-art emoji display, custom per-LED painter, and smooth effects engine built for the **Alienware x16 R2**.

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
3. **System Tray Integration:** Minimizing or closing the window hides AlienSync into the **Windows System Tray** (cyan Alien icon near your clock) so RGB keeps running silently. Click the tray icon to reopen anytime, right-click for **Quick Modes / Pause / Quit**, or click **Quit** in the header to exit completely. Double-clicking `AlienSync.exe` while already running in the tray automatically brings the existing window to the front!
4. Optional: check **"Start silently in tray with Windows"** inside the app so it launches automatically in the tray on login (`AlienSync.exe --headless`).

### Option 2: Run from Source (Python 3.10+)
```bash
pip install -r requirements.txt
python aliensync.py
```
CLI options:
- `python aliensync.py` — Launch dark-mode RGB Studio GUI
- `python aliensync.py --emoji heart` — Launch directly into Animated Red Heart Emoji Display
- `python aliensync.py --headless` — Run silently in background using `config.json`
- `python aliensync.py --test` — Run a 2.6-second live smooth ripple test (add `--emoji heart` to test the beating heart)

---

## Features & All 16 Modes

### Custom Per-LED Painter (Self-Defined LED Studio)
- **Paint Every Single LED:** Left-click or click-and-drag across any of the **88 keyboard keys** or **10 AW-ELC chassis / stadium / logo / touchpad LEDs** directly on the live deck to paint them in real time; right-click to erase.
- **Full Color Picker + Quick Neon Swatches:** Pick any exact RGB color, fill all/keyboard/chassis, clear all, or **Grab Current Live Frame** to snapshot your screen sync or effects and edit key-by-key.
- **Named Presets:** Save, load, and delete unlimited custom LED layouts (persisted automatically to `config.json`).
- **Ripple Overlay Compatible:** Keep Smooth Keypress Ripples active right on top of your custom-painted keyboard!

### Animated Pixel-Art Emoji Display (12 Built-In Icons)
Hand-crafted for the Alienware x16 R2's exact 16×6 physical key grid with matching stadium ring glow, live animations, and selectable backgrounds (**Dark / Clean**, **Soft Matching Aura**, or **Live Screen Sync Behind Emoji**):
- **Red Heart (Beating)** — Authentic lub-dub heartbeat pulse + ruby highlight
- **Alienware Head** — Iconic cyan silhouette with pulsing emerald eyes
- **Happy Smiley** — Warm golden face with periodic blink
- **Flickering Fire** — Organic rising animated flames
- **Golden Star** — Shimmering 5-point twinkling star
- **Lightning Bolt** — Electric neon surge flash
- **Royal Crown** — Gold crown with gleaming ruby/sapphire jewels
- **Arcade Ghost** — Floating neon cyan arcade ghost
- **Music Note** — Pulsing magenta eighth note
- **Dual Hearts** — Twin pink & cyan beating hearts
- **Rainbow Arc** — Shimmering curved rainbow arch
- **Pro Gamer** — Neon cyan WASD + crimson arrows + purple deck
- One-click **"Customize in Per-LED Painter"** loads any emoji straight onto the painter canvas so you can recolor or edit individual keys!

### Screen-Sync Modes (Hybrid Intel + NVIDIA Optimus Safe!)
Uses fast GDI capture (`mss`) + pure NumPy processing — works cleanly across both iGPU/dGPU displays and DirectX 12 borderless games where DXGI capture often fails.
1. **Screen Sync: Per-Key Spatial (2D Mirror)**
2. **Screen Sync: Edge Ambilight (Cinema)**
3. **Screen Sync: Vivid Dominant**
4. **Screen Sync: Left / Right Split**
5. **Screen Sync: Motion Ripples**
6. **Screen Sync: Flowing Palette Wave**

### Smooth Ripple & Animated Modes
7. **Emoji Display (Animated Pixel Art)**
8. **Custom Per-LED Paint (Self-Defined)**
9. **Smooth Typing Ripple** — Aspect-corrected circular Gaussian waves on every keypress
10. **Raindrop Ripples (Auto + Keys)** — Concentric blooming ripples + typing ripples
11. **Reactive Key Trail (Embers)** — Glowing key fade trails
12. **Aurora Borealis** — Flowing emerald, cyan, and violet northern lights
13. **Smooth Rainbow Wave** — Liquid diagonal spectrum wave
14. **Alienware Cyber Plasma** — 2D radial interference waves
15. **Starlight Twinkle** — Midnight sky with soft twinkling stars
16. **Smooth Breathing Glow** — Silky sinusoidal breathing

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
