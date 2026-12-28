const { invoke } = window.__TAURI__.core;
const { listen } = window.__TAURI__.event;

const QUICK_SWATCHES = [
  ["Red", [255, 16, 36]],
  ["Orange", [255, 110, 0]],
  ["Gold", [255, 210, 0]],
  ["Lime", [45, 255, 60]],
  ["Emerald", [0, 235, 130]],
  ["Cyan", [0, 229, 255]],
  ["Blue", [20, 100, 255]],
  ["Indigo", [105, 50, 255]],
  ["Violet", [185, 40, 255]],
  ["Magenta", [255, 30, 165]],
  ["Pink", [255, 105, 180]],
  ["White", [255, 255, 255]],
  ["Off", [0, 0, 0]],
];

const state = {
  config: null,
  hardware: null,
  leds: [],
  modes: [],
  emojis: [],
  monitors: [],
  paused: false,
  colors: [],
  ledBoxes: [], // [{ index, led, x, y, w, h }]
  brushRgb: [0, 229, 255],
  painting: false,
  paintErase: false,
  hoveredIndex: -1,
  saveTimer: null,
};

const $ = (id) => document.getElementById(id);

function rgbToHex([r, g, b]) {
  return (
    "#" +
    [r, g, b]
      .map((v) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, "0"))
      .join("")
  );
}

function hexToRgb(hex) {
  const clean = hex.replace("#", "");
  return [
    parseInt(clean.slice(0, 2), 16) || 0,
    parseInt(clean.slice(2, 4), 16) || 0,
    parseInt(clean.slice(4, 6), 16) || 0,
  ];
}

function scheduleConfigSave() {
  if (!state.config) return;
  if (state.saveTimer) clearTimeout(state.saveTimer);
  state.saveTimer = setTimeout(async () => {
    try {
      state.config = await invoke("update_config", { newConfig: state.config });
    } catch (e) {
      console.error("Failed updating config:", e);
    }
  }, 60);
}

async function commitConfigNow() {
  if (!state.config) return;
  if (state.saveTimer) {
    clearTimeout(state.saveTimer);
    state.saveTimer = null;
  }
  try {
    state.config = await invoke("update_config", { newConfig: state.config });
  } catch (e) {
    console.error("Failed saving config:", e);
  }
}

/* --------------------------------------------------------------------------
 * Interactive 98-LED Hardware Canvas Layout & Rendering
 * ------------------------------------------------------------------------ */
function computeLedLayout() {
  const canvas = $("led-canvas");
  const W = canvas.width;
  const H = canvas.height;
  const boxes = [];

  const kbPadX = 115;
  const kbPadTop = 44;
  const kbW = W - kbPadX * 2;
  const kbH = H - kbPadTop - 44;

  // Grid columns 3..19 (17 cols), rows 1..6 (6 rows)
  const cellW = kbW / 17;
  const cellH = kbH / 6;

  // Place 10 AW-ELC Chassis LEDs around the stadium perimeter (top 5, bottom 5)
  const chassisLeds = state.leds.filter((l) => l.device_kind === "chassis");
  chassisLeds.forEach((led, i) => {
    const isTop = i < 5;
    const slot = isTop ? i : i - 5;
    const spanW = kbW - 60;
    const segW = spanW / 5 - 12;
    const x = kbPadX + 30 + slot * (spanW / 5) + 6;
    const y = isTop ? 12 : H - 28;
    boxes.push({ index: led.index, led, x, y, w: segW, h: 16, isChassis: true });
  });

  // Place 88 Keyboard LEDs using exact Grid1 cells
  const kbLeds = state.leds.filter((l) => l.device_kind === "keyboard");
  kbLeds.forEach((led) => {
    if (!led.grid_cells || !led.grid_cells.length) return;
    let minC = Infinity, maxC = -Infinity, minR = Infinity, maxR = -Infinity;
    for (const [c, r] of led.grid_cells) {
      if (c < minC) minC = c;
      if (c > maxC) maxC = c;
      if (r < minR) minR = r;
      if (r > maxR) maxR = r;
    }
    const x = kbPadX + (minC - 3) * cellW + 3;
    const y = kbPadTop + (minR - 1) * cellH + 3;
    const w = (maxC - minC + 1) * cellW - 6;
    const h = (maxR - minR + 1) * cellH - 6;
    boxes.push({ index: led.index, led, x, y, w, h, isChassis: false });
  });

  state.ledBoxes = boxes;
}

function drawRoundedRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  ctx.roundRect(x, y, w, h, r);
}

function renderLedCanvas() {
  const canvas = $("led-canvas");
  const ctx = canvas.getContext("2d");
  const W = canvas.width;
  const H = canvas.height;

  ctx.clearRect(0, 0, W, H);

  // Subtle laptop deck frame
  ctx.strokeStyle = "rgba(0, 229, 255, 0.14)";
  ctx.lineWidth = 1.5;
  drawRoundedRect(ctx, 102, 36, W - 204, H - 72, 14);
  ctx.stroke();

  for (const box of state.ledBoxes) {
    const rgb = state.colors[box.index] || [14, 22, 38];
    const [r, g, b] = rgb;
    const lum = 0.299 * r + 0.587 * g + 0.114 * b;

    ctx.save();
    if (lum > 18) {
      ctx.shadowColor = `rgba(${r},${g},${b},0.65)`;
      ctx.shadowBlur = box.isChassis ? 14 : 10;
    }

    ctx.fillStyle = `rgb(${Math.max(12, r)}, ${Math.max(18, g)}, ${Math.max(30, b)})`;
    drawRoundedRect(ctx, box.x, box.y, box.w, box.h, box.isChassis ? 7 : 6);
    ctx.fill();

    // Hover highlight
    if (box.index === state.hoveredIndex) {
      ctx.shadowBlur = 0;
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 2;
      ctx.stroke();
    } else {
      ctx.shadowBlur = 0;
      ctx.strokeStyle = "rgba(255,255,255,0.12)";
      ctx.lineWidth = 1;
      ctx.stroke();
    }

    // Keycap legend
    if (!box.isChassis) {
      ctx.fillStyle = lum > 145 ? "rgba(5, 10, 20, 0.92)" : "rgba(232, 240, 255, 0.88)";
      ctx.font = "600 10.5px Segoe UI, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(box.led.name, box.x + box.w / 2, box.y + box.h / 2 + 0.5);
    }
    ctx.restore();
  }
}

function hitTestCanvas(ev) {
  const canvas = $("led-canvas");
  const rect = canvas.getBoundingClientRect();
  const sx = (ev.clientX - rect.left) * (canvas.width / rect.width);
  const sy = (ev.clientY - rect.top) * (canvas.height / rect.height);
  for (let i = state.ledBoxes.length - 1; i >= 0; i--) {
    const b = state.ledBoxes[i];
    if (sx >= b.x && sx <= b.x + b.w && sy >= b.y && sy <= b.y + b.h) {
      return b;
    }
  }
  return null;
}

async function paintBox(box, erase) {
  if (!box) return;
  const rgb = erase ? [0, 0, 0] : [...state.brushRgb];
  state.colors[box.index] = rgb;
  renderLedCanvas();
  try {
    state.config = await invoke("set_custom_led", {
      storageKey: box.led.storage_key,
      rgb,
    });
  } catch (e) {
    console.error(e);
  }
}

function bindCanvasEvents() {
  const canvas = $("led-canvas");

  canvas.addEventListener("contextmenu", (e) => e.preventDefault());

  canvas.addEventListener("mousedown", (e) => {
    const hit = hitTestCanvas(e);
    if (!hit) return;

    if (state.config && state.config.sync_mode === "custom") {
      state.painting = true;
      state.paintErase = e.button === 2;
      paintBox(hit, state.paintErase);
    } else if (e.button === 0) {
      invoke("trigger_preview_ripple", { u: hit.led.u, v: hit.led.v }).catch(() => {});
    }
  });

  canvas.addEventListener("mousemove", (e) => {
    const hit = hitTestCanvas(e);
    const nextHover = hit ? hit.index : -1;
    if (nextHover !== state.hoveredIndex) {
      state.hoveredIndex = nextHover;
      $("hover-readout").textContent = hit
        ? `${hit.led.name} (${hit.led.storage_key}) · RGB(${(state.colors[hit.index] || [0, 0, 0]).join(", ")})`
        : `${state.leds.length} LEDs · ${state.hardware.keyboard_leds} Keys + ${state.hardware.chassis_leds} Chassis`;
      renderLedCanvas();
    }
    if (state.painting && hit && state.config?.sync_mode === "custom") {
      paintBox(hit, state.paintErase);
    }
  });

  window.addEventListener("mouseup", () => {
    state.painting = false;
  });
}

/* --------------------------------------------------------------------------
 * Audio Spectrum Visualizer Canvas
 * ------------------------------------------------------------------------ */
function renderAudioCanvas(audio) {
  const canvas = $("audio-canvas");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const W = canvas.width;
  const H = canvas.height;
  ctx.clearRect(0, 0, W, H);

  const bands = audio?.bands || new Array(16).fill(0);
  const sens = state.config ? state.config.audio_sensitivity : 1.35;
  const pad = 12;
  const gap = 8;
  const barW = (W - pad * 2 - gap * (bands.length - 1)) / bands.length;

  bands.forEach((v, i) => {
    const norm = Math.min(1, v * sens);
    const bh = Math.max(4, norm * (H - 28));
    const x = pad + i * (barW + gap);
    const y = H - 14 - bh;
    const grad = ctx.createLinearGradient(0, H, 0, 10);
    grad.addColorStop(0, "#00e5ff");
    grad.addColorStop(0.55, "#10f5a0");
    grad.addColorStop(0.85, "#ffb300");
    grad.addColorStop(1, "#ff2a85");
    ctx.fillStyle = grad;
    drawRoundedRect(ctx, x, y, barW, bh, 4);
    ctx.fill();
  });
}

/* --------------------------------------------------------------------------
 * UI Builders & Sync
 * ------------------------------------------------------------------------ */
function renderModeGroups() {
  const container = $("mode-groups");
  container.innerHTML = "";
  const grouped = new Map();
  for (const m of state.modes) {
    if (!grouped.has(m.group)) grouped.set(m.group, []);
    grouped.get(m.group).push(m);
  }

  for (const [groupName, items] of grouped.entries()) {
    const wrap = document.createElement("div");
    const title = document.createElement("div");
    title.className = "mode-group-title";
    title.textContent = groupName;
    wrap.appendChild(title);

    const grid = document.createElement("div");
    grid.className = "chip-grid";
    for (const m of items) {
      const btn = document.createElement("button");
      btn.className = "chip" + (state.config.sync_mode === m.key ? " active" : "");
      btn.textContent = m.label;
      btn.dataset.mode = m.key;
      btn.addEventListener("click", () => {
        state.config.sync_mode = m.key;
        syncControlsFromConfig();
        commitConfigNow();
      });
      grid.appendChild(btn);
    }
    wrap.appendChild(grid);
    container.appendChild(wrap);
  }
}

function renderEmojiGrid() {
  const grid = $("emoji-grid");
  grid.innerHTML = "";
  for (const e of state.emojis) {
    const btn = document.createElement("button");
    btn.className = "chip" + (state.config.emoji_name === e.key ? " active" : "");
    btn.textContent = e.label;
    btn.addEventListener("click", () => {
      state.config.emoji_name = e.key;
      state.config.sync_mode = "emoji";
      syncControlsFromConfig();
      commitConfigNow();
    });
    grid.appendChild(btn);
  }
}

function renderSwatches() {
  const row = $("swatch-row");
  row.innerHTML = "";
  QUICK_SWATCHES.forEach(([name, rgb]) => {
    const btn = document.createElement("button");
    btn.className = "swatch";
    btn.title = name;
    btn.style.backgroundColor = rgbToHex(rgb);
    btn.addEventListener("click", () => {
      state.brushRgb = [...rgb];
      $("paint-color").value = rgbToHex(rgb);
      document.querySelectorAll(".swatch").forEach((s) => s.classList.remove("active"));
      btn.classList.add("active");
    });
    row.appendChild(btn);
  });
}

function renderPresets() {
  const list = $("preset-list");
  list.innerHTML = "";
  const names = Object.keys(state.config.custom_presets || {}).sort();
  if (!names.length) {
    list.innerHTML = `<span class="muted">No saved presets yet. Paint keys above and save!</span>`;
    return;
  }
  for (const name of names) {
    const chip = document.createElement("div");
    chip.className = "preset-chip";
    const loadBtn = document.createElement("button");
    loadBtn.textContent = name;
    loadBtn.style.color = "var(--text)";
    loadBtn.addEventListener("click", async () => {
      state.config = await invoke("load_custom_preset", { name });
      syncControlsFromConfig();
    });
    const delBtn = document.createElement("button");
    delBtn.textContent = "✕";
    delBtn.title = "Delete preset";
    delBtn.addEventListener("click", async () => {
      state.config = await invoke("delete_custom_preset", { name });
      renderPresets();
    });
    chip.appendChild(loadBtn);
    chip.appendChild(delBtn);
    list.appendChild(chip);
  }
}

function renderMonitors() {
  const sel = $("sel-monitor");
  sel.innerHTML = "";
  for (const m of state.monitors) {
    const opt = document.createElement("option");
    opt.value = m.key;
    opt.textContent = m.label;
    sel.appendChild(opt);
  }
  sel.value = state.config.monitor;
}

function renderProfiles() {
  const list = $("profiles-list");
  list.innerHTML = "";
  const profs = state.config.app_profiles || [];
  if (!profs.length) {
    list.innerHTML = `<span class="muted">No app profiles configured.</span>`;
    return;
  }
  profs.forEach((p, idx) => {
    const row = document.createElement("div");
    row.className = "profile-item";
    row.innerHTML = `
      <div>
        <strong>${p.name}</strong>
        <div class="muted"><code>${p.process_name}</code> → ${p.sync_mode}</div>
      </div>
      <div class="btn-row">
        <label class="toggle"><input type="checkbox" ${p.enabled ? "checked" : ""} /><span>On</span></label>
        <button class="btn btn-sm btn-danger">✕</button>
      </div>
    `;
    row.querySelector("input").addEventListener("change", (e) => {
      state.config.app_profiles[idx].enabled = e.target.checked;
      commitConfigNow();
    });
    row.querySelector("button").addEventListener("click", () => {
      state.config.app_profiles.splice(idx, 1);
      renderProfiles();
      commitConfigNow();
    });
    list.appendChild(row);
  });
}

function renderHardwareDevices() {
  const hw = state.hardware;
  const badge = $("hw-badge");
  badge.textContent = hw.connected ? `USB HID · ${hw.total_leds} LEDs` : `Simulated · ${hw.total_leds} LEDs`;
  badge.classList.toggle("connected", hw.connected);
  $("hw-version-text").textContent = hw.version;

  const list = $("hw-devices-list");
  list.innerHTML = "";
  for (const d of hw.devices) {
    const item = document.createElement("div");
    item.className = "hw-item";
    item.innerHTML = `
      <div>
        <strong>${d.name}</strong>
        <div class="muted">VID:PID ${d.vid.toString(16).padStart(4, "0").toUpperCase()}:${d.pid
      .toString(16)
      .padStart(4, "0")
      .toUpperCase()} · ${d.kind}</div>
      </div>
      <span class="pill pill-fps">${d.num_lights} LEDs</span>
    `;
    list.appendChild(item);
  }

  const sel = $("sel-flash-led");
  sel.innerHTML = "";
  for (const l of state.leds) {
    const opt = document.createElement("option");
    opt.value = l.index;
    opt.textContent = `[${l.storage_key}] ${l.name}`;
    sel.appendChild(opt);
  }
}

function syncControlsFromConfig() {
  const c = state.config;
  if (!c) return;

  $("active-mode-label").textContent = c.sync_mode;
  $("emoji-panel").classList.toggle("hidden", c.sync_mode !== "emoji");
  $("custom-panel").classList.toggle("hidden", c.sync_mode !== "custom");
  $("deck-hint").textContent =
    c.sync_mode === "custom"
      ? "Paint mode: Left-drag to paint LEDs · Right-click to erase"
      : "Click any key on the deck to launch a live circular ripple";

  document.querySelectorAll("#mode-groups .chip").forEach((el) => {
    el.classList.toggle("active", el.dataset.mode === c.sync_mode);
  });
  renderEmojiGrid();
  renderPresets();
  renderProfiles();

  $("sel-monitor").value = c.monitor;
  $("sel-chassis").value = c.chassis_mode;
  $("sel-ripple-theme").value = c.ripple_theme;
  $("chk-key-ripple").checked = c.key_ripple_overlay;
  $("chk-crop-bars").checked = c.crop_black_bars;
  $("chk-emoji-animate").checked = c.emoji_animate;
  $("sel-emoji-bg").value = c.emoji_bg_mode;

  $("rng-brightness").value = c.brightness;
  $("val-brightness").textContent = `${c.brightness}%`;
  $("rng-fps").value = c.fps;
  $("val-fps").textContent = `${c.fps} FPS`;
  $("rng-vibrance").value = c.vibrance;
  $("val-vibrance").textContent = `${c.vibrance.toFixed(2)}×`;
  $("rng-smoothing").value = c.smoothing;
  $("val-smoothing").textContent = `${Math.round(c.smoothing * 100)}%`;
  $("rng-speed").value = c.effect_speed;
  $("val-speed").textContent = `${c.effect_speed.toFixed(2)}×`;
  $("rng-floor").value = c.dark_floor;
  $("val-floor").textContent = `${c.dark_floor}%`;
  $("rng-lift").value = c.midtone_lift;
  $("val-lift").textContent = c.midtone_lift.toFixed(2);

  $("rng-audio-sens").value = c.audio_sensitivity;
  $("val-audio-sens").textContent = `${c.audio_sensitivity.toFixed(2)}×`;
  $("sel-thermal-source").value = c.thermal_source;
  $("rng-cool").value = c.thermal_cool_c;
  $("val-cool").textContent = `${Math.round(c.thermal_cool_c)}°C`;
  $("rng-hot").value = c.thermal_hot_c;
  $("val-hot").textContent = `${Math.round(c.thermal_hot_c)}°C`;

  $("chk-auto-profiles").checked = c.auto_profiles_enabled;
  $("chk-wled-enable").checked = c.wled_sync_enabled;
  $("inp-wled-host").value = c.wled_host;
  $("inp-wled-port").value = c.wled_port;

  $("chk-min-tray").checked = c.minimize_to_tray;
  $("chk-startup").checked = c.run_on_startup;
}

function bindControls() {
  // Tabs
  document.querySelectorAll(".tab").forEach((t) => {
    t.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((x) => x.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((x) => x.classList.remove("active"));
      t.classList.add("active");
      $("tab-" + t.dataset.tab).classList.add("active");
    });
  });

  // Topbar actions
  $("btn-pause").addEventListener("click", async () => {
    state.paused = await invoke("set_paused", { paused: !state.paused });
    $("btn-pause").textContent = state.paused ? "▶ Resume" : "⏸ Pause";
    $("live-dot").classList.toggle("paused", state.paused);
  });

  $("btn-rainbow").addEventListener("click", () => {
    invoke("run_rainbow_sweep").catch(() => {});
  });

  $("btn-refresh-mons").addEventListener("click", async () => {
    state.monitors = await invoke("list_available_monitors");
    renderMonitors();
  });

  // Selectors & checkboxes
  $("sel-monitor").addEventListener("change", (e) => {
    state.config.monitor = e.target.value;
    commitConfigNow();
  });
  $("sel-chassis").addEventListener("change", (e) => {
    state.config.chassis_mode = e.target.value;
    commitConfigNow();
  });
  $("sel-ripple-theme").addEventListener("change", (e) => {
    state.config.ripple_theme = e.target.value;
    commitConfigNow();
  });
  $("chk-key-ripple").addEventListener("change", (e) => {
    state.config.key_ripple_overlay = e.target.checked;
    commitConfigNow();
  });
  $("chk-crop-bars").addEventListener("change", (e) => {
    state.config.crop_black_bars = e.target.checked;
    commitConfigNow();
  });
  $("chk-emoji-animate").addEventListener("change", (e) => {
    state.config.emoji_animate = e.target.checked;
    commitConfigNow();
  });
  $("sel-emoji-bg").addEventListener("change", (e) => {
    state.config.emoji_bg_mode = e.target.value;
    commitConfigNow();
  });

  // Sliders
  const bindSlider = (id, key, fmt, isInt = false) => {
    $(id).addEventListener("input", (e) => {
      const val = isInt ? parseInt(e.target.value, 10) : parseFloat(e.target.value);
      state.config[key] = val;
      fmt(val);
      scheduleConfigSave();
    });
  };
  bindSlider("rng-brightness", "brightness", (v) => ($("val-brightness").textContent = `${v}%`), true);
  bindSlider("rng-fps", "fps", (v) => ($("val-fps").textContent = `${v} FPS`), true);
  bindSlider("rng-vibrance", "vibrance", (v) => ($("val-vibrance").textContent = `${v.toFixed(2)}×`));
  bindSlider("rng-smoothing", "smoothing", (v) => ($("val-smoothing").textContent = `${Math.round(v * 100)}%`));
  bindSlider("rng-speed", "effect_speed", (v) => ($("val-speed").textContent = `${v.toFixed(2)}×`));
  bindSlider("rng-floor", "dark_floor", (v) => ($("val-floor").textContent = `${v}%`), true);
  bindSlider("rng-lift", "midtone_lift", (v) => ($("val-lift").textContent = v.toFixed(2)));
  bindSlider("rng-audio-sens", "audio_sensitivity", (v) => ($("val-audio-sens").textContent = `${v.toFixed(2)}×`));
  bindSlider("rng-cool", "thermal_cool_c", (v) => ($("val-cool").textContent = `${Math.round(v)}°C`));
  bindSlider("rng-hot", "thermal_hot_c", (v) => ($("val-hot").textContent = `${Math.round(v)}°C`));

  // Emoji -> Custom painter
  $("btn-emoji-to-custom").addEventListener("click", async () => {
    state.config = await invoke("import_emoji_to_custom", { emojiKey: state.config.emoji_name });
    syncControlsFromConfig();
  });

  // Custom painter tools
  $("paint-color").addEventListener("input", (e) => {
    state.brushRgb = hexToRgb(e.target.value);
  });

  const bulkFill = async (predicate) => {
    const map = { ...(state.config.custom_leds || {}) };
    for (const l of state.leds) {
      if (predicate(l)) {
        if (state.brushRgb[0] === 0 && state.brushRgb[1] === 0 && state.brushRgb[2] === 0) {
          delete map[l.storage_key];
        } else {
          map[l.storage_key] = [...state.brushRgb];
        }
      }
    }
    state.config = await invoke("set_custom_leds_bulk", { mapping: map });
  };
  $("btn-fill-all").addEventListener("click", () => bulkFill(() => true));
  $("btn-fill-kb").addEventListener("click", () => bulkFill((l) => l.device_kind === "keyboard"));
  $("btn-fill-ch").addEventListener("click", () => bulkFill((l) => l.device_kind === "chassis"));
  $("btn-clear-all").addEventListener("click", async () => {
    state.config = await invoke("set_custom_leds_bulk", { mapping: {} });
  });
  $("btn-grab-live").addEventListener("click", async () => {
    state.config = await invoke("grab_live_frame");
    syncControlsFromConfig();
  });
  $("btn-save-preset").addEventListener("click", async () => {
    const name = $("preset-name").value.trim();
    if (!name) return;
    state.config = await invoke("save_custom_preset", { name });
    $("preset-name").value = "";
    renderPresets();
  });

  // Audio & Telemetry quick activators
  $("btn-mode-spectrum").addEventListener("click", () => {
    state.config.sync_mode = "audio_spectrum";
    syncControlsFromConfig();
    commitConfigNow();
  });
  $("btn-mode-pulse").addEventListener("click", () => {
    state.config.sync_mode = "audio_pulse";
    syncControlsFromConfig();
    commitConfigNow();
  });
  $("btn-mode-thermal").addEventListener("click", () => {
    state.config.sync_mode = "thermal_guard";
    syncControlsFromConfig();
    commitConfigNow();
  });
  $("sel-thermal-source").addEventListener("change", (e) => {
    state.config.thermal_source = e.target.value;
    commitConfigNow();
  });

  // Auto-Profiles & WLED
  $("chk-auto-profiles").addEventListener("change", (e) => {
    state.config.auto_profiles_enabled = e.target.checked;
    commitConfigNow();
  });
  $("btn-add-profile").addEventListener("click", () => {
    const name = $("prof-name").value.trim();
    const proc = $("prof-proc").value.trim().toLowerCase();
    const mode = $("prof-mode").value;
    if (!name || !proc) return;
    state.config.app_profiles.push({
      id: "prof-" + Date.now(),
      name,
      process_name: proc,
      sync_mode: mode,
      preset_name: null,
      emoji_name: null,
      brightness: null,
      ripple_theme: null,
      enabled: true,
    });
    $("prof-name").value = "";
    $("prof-proc").value = "";
    renderProfiles();
    commitConfigNow();
  });
  $("chk-wled-enable").addEventListener("change", (e) => {
    state.config.wled_sync_enabled = e.target.checked;
    commitConfigNow();
  });
  $("inp-wled-host").addEventListener("change", (e) => {
    state.config.wled_host = e.target.value.trim();
    commitConfigNow();
  });
  $("inp-wled-port").addEventListener("change", (e) => {
    state.config.wled_port = parseInt(e.target.value, 10) || 4048;
    commitConfigNow();
  });

  // Hardware & System
  $("btn-flash-led").addEventListener("click", () => {
    const idx = parseInt($("sel-flash-led").value, 10);
    if (!Number.isNaN(idx)) invoke("flash_single_led", { index: idx }).catch(() => {});
  });
  $("chk-min-tray").addEventListener("change", (e) => {
    state.config.minimize_to_tray = e.target.checked;
    commitConfigNow();
  });
  $("chk-startup").addEventListener("change", (e) => {
    state.config.run_on_startup = e.target.checked;
    commitConfigNow();
  });
}

async function init() {
  const boot = await invoke("get_bootstrap");
  state.config = boot.config;
  state.hardware = boot.hardware;
  state.leds = boot.leds;
  state.modes = boot.modes;
  state.emojis = boot.emojis;
  state.monitors = boot.monitors;
  state.paused = boot.paused;
  state.colors = boot.leds.map(() => [0, 0, 0]);

  // Populate profile mode dropdown
  const profMode = $("prof-mode");
  for (const m of state.modes) {
    const opt = document.createElement("option");
    opt.value = m.key;
    opt.textContent = `${m.group}: ${m.label}`;
    profMode.appendChild(opt);
  }

  computeLedLayout();
  renderModeGroups();
  renderSwatches();
  renderMonitors();
  renderHardwareDevices();
  syncControlsFromConfig();
  bindControls();
  bindCanvasEvents();
  renderLedCanvas();

  await listen("config-synced", (ev) => {
    state.config = ev.payload;
    syncControlsFromConfig();
  });

  await listen("studio-frame", (ev) => {
    const d = ev.payload;
    state.colors = d.colors;
    state.paused = d.paused;
    renderLedCanvas();
    renderAudioCanvas(d.audio);

    $("fps-badge").textContent = `${d.fps.toFixed(1)} FPS`;
    $("status-line").textContent = d.status_text;
    $("btn-pause").textContent = d.paused ? "▶ Resume" : "⏸ Pause";
    $("live-dot").classList.toggle("paused", d.paused);

    const profBadge = $("profile-badge");
    if (d.active_profile_name) {
      profBadge.textContent = `Auto: ${d.active_profile_name}`;
      profBadge.classList.remove("hidden");
    } else {
      profBadge.classList.add("hidden");
    }
    $("live-proc-name").textContent = d.active_process || "none";

    // Audio metrics
    const audioBadge = $("audio-device-badge");
    audioBadge.textContent = d.audio.available ? d.audio.device_name : "No Loopback Device";
    audioBadge.classList.toggle("connected", d.audio.available);
    $("m-bass").textContent = `${Math.round(d.audio.bass * 100)}%`;
    $("m-mid").textContent = `${Math.round(d.audio.mid * 100)}%`;
    $("m-treble").textContent = `${Math.round(d.audio.treble * 100)}%`;
    $("m-beat").textContent = d.audio.beat ? "🔥 HIT" : "—";

    // Telemetry metrics
    const gpuBadge = $("gpu-name-badge");
    gpuBadge.textContent = d.telemetry.gpu_available ? d.telemetry.gpu_name : "NVML Not Found";
    gpuBadge.classList.toggle("connected", d.telemetry.gpu_available);
    $("tel-gpu-temp").textContent =
      d.telemetry.gpu_temp_c != null ? `${Math.round(d.telemetry.gpu_temp_c)}°C` : "N/A";
    $("tel-gpu-load").textContent =
      d.telemetry.gpu_usage_pct != null
        ? `${Math.round(d.telemetry.gpu_usage_pct)}%${
            d.telemetry.gpu_power_w != null ? ` · ${d.telemetry.gpu_power_w.toFixed(0)}W` : ""
          }`
        : "N/A";
    $("tel-cpu-load").textContent = `${Math.round(d.telemetry.cpu_usage_pct)}%`;
    $("tel-ram-load").textContent = `${Math.round(d.telemetry.ram_usage_pct)}%`;
  });
}

window.addEventListener("DOMContentLoaded", init);
