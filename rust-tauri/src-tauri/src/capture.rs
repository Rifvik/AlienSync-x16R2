use crate::config::SyncConfig;
use crate::led_map::{DeviceKind, LedInfo};
use serde::Serialize;

pub const WORK_W: usize = 64;
pub const WORK_H: usize = 36;

#[derive(Debug, Clone, Serialize)]
pub struct MonitorRect {
    pub left: i32,
    pub top: i32,
    pub width: i32,
    pub height: i32,
}

#[derive(Debug, Clone, Serialize)]
pub struct MonitorDescriptor {
    pub key: String,
    pub label: String,
    pub rect: Option<MonitorRect>,
    pub is_primary: bool,
}

/// Pure-Rust downscaled RGB frame buffer (WORK_W x WORK_H x 3).
#[derive(Clone)]
pub struct SmallFrame {
    pub width: usize,
    pub height: usize,
    pub rgb: Vec<[u8; 3]>,
}

impl SmallFrame {
    #[inline]
    pub fn get(&self, x: usize, y: usize) -> [u8; 3] {
        self.rgb[y * self.width + x]
    }
}

#[cfg(windows)]
mod win_cap {
    use super::{MonitorDescriptor, MonitorRect, SmallFrame, WORK_H, WORK_W};
    use std::ffi::c_void;
    use std::mem::size_of;
    use std::ptr;
    use windows_sys::Win32::Foundation::{BOOL, LPARAM, RECT};
    use windows_sys::Win32::Graphics::Gdi::{
        BitBlt, CreateCompatibleBitmap, CreateCompatibleDC, DeleteDC, DeleteObject,
        EnumDisplayMonitors, GetDC, GetDIBits, GetMonitorInfoW, MonitorFromWindow, ReleaseDC,
        SelectObject, BITMAPINFO, BITMAPINFOHEADER, BI_RGB, DIB_RGB_COLORS, HBITMAP, HDC, HMONITOR,
        MONITORINFOEXW, MONITOR_DEFAULTTONEAREST, SRCCOPY,
    };
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetForegroundWindow, GetSystemMetrics, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN,
        SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN,
    };

    const MONITORINFOF_PRIMARY: u32 = 1;

    struct RawMonitor {
        rect: MonitorRect,
        is_primary: bool,
        name: String,
    }

    unsafe extern "system" fn enum_mon_proc(
        hmon: HMONITOR,
        _hdc: HDC,
        _lprect: *mut RECT,
        lparam: LPARAM,
    ) -> BOOL {
        let list = &mut *(lparam as *mut Vec<RawMonitor>);
        let mut info: MONITORINFOEXW = std::mem::zeroed();
        info.monitorInfo.cbSize = size_of::<MONITORINFOEXW>() as u32;
        if GetMonitorInfoW(hmon, &mut info.monitorInfo as *mut _) != 0 {
            let r = info.monitorInfo.rcMonitor;
            let len = info
                .szDevice
                .iter()
                .position(|&c| c == 0)
                .unwrap_or(info.szDevice.len());
            let name = String::from_utf16_lossy(&info.szDevice[..len]);
            list.push(RawMonitor {
                rect: MonitorRect {
                    left: r.left,
                    top: r.top,
                    width: (r.right - r.left).max(1),
                    height: (r.bottom - r.top).max(1),
                },
                is_primary: (info.monitorInfo.dwFlags & MONITORINFOF_PRIMARY) != 0,
                name,
            });
        }
        1
    }

    fn raw_monitors() -> Vec<RawMonitor> {
        let mut list: Vec<RawMonitor> = Vec::new();
        unsafe {
            EnumDisplayMonitors(
                ptr::null_mut(),
                ptr::null(),
                Some(enum_mon_proc),
                &mut list as *mut Vec<RawMonitor> as LPARAM,
            );
        }
        // Sort primary first, then left-to-right
        list.sort_by_key(|m| (!m.is_primary, m.rect.left, m.rect.top));
        list
    }

    pub fn list_monitors() -> Vec<MonitorDescriptor> {
        let mut items = vec![MonitorDescriptor {
            key: "auto".to_string(),
            label: "Auto (Active Window's Monitor)".to_string(),
            rect: None,
            is_primary: false,
        }];
        let mons = raw_monitors();
        for (i, m) in mons.iter().enumerate() {
            let idx = i + 1;
            let tag = if m.is_primary {
                "Primary"
            } else if m.name.to_ascii_lowercase().contains("alienware") {
                "Built-in Laptop"
            } else {
                "Display"
            };
            items.push(MonitorDescriptor {
                key: idx.to_string(),
                label: format!("Monitor {idx}: {tag} ({}x{})", m.rect.width, m.rect.height),
                rect: Some(m.rect.clone()),
                is_primary: m.is_primary,
            });
        }
        if mons.len() > 1 {
            unsafe {
                let vx = GetSystemMetrics(SM_XVIRTUALSCREEN);
                let vy = GetSystemMetrics(SM_YVIRTUALSCREEN);
                let vw = GetSystemMetrics(SM_CXVIRTUALSCREEN).max(1);
                let vh = GetSystemMetrics(SM_CYVIRTUALSCREEN).max(1);
                items.push(MonitorDescriptor {
                    key: "all".to_string(),
                    label: format!("All Monitors Combined ({vw}x{vh})"),
                    rect: Some(MonitorRect {
                        left: vx,
                        top: vy,
                        width: vw,
                        height: vh,
                    }),
                    is_primary: false,
                });
            }
        }
        items
    }

    pub fn active_monitor_rect() -> Option<MonitorRect> {
        unsafe {
            let hwnd = GetForegroundWindow();
            if hwnd.is_null() {
                return None;
            }
            let hmon = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
            if hmon.is_null() {
                return None;
            }
            let mut info: MONITORINFOEXW = std::mem::zeroed();
            info.monitorInfo.cbSize = size_of::<MONITORINFOEXW>() as u32;
            if GetMonitorInfoW(hmon, &mut info.monitorInfo as *mut _) == 0 {
                return None;
            }
            let r = info.monitorInfo.rcMonitor;
            Some(MonitorRect {
                left: r.left,
                top: r.top,
                width: (r.right - r.left).max(1),
                height: (r.bottom - r.top).max(1),
            })
        }
    }

    pub struct GdiCapturer {
        mem_dc: HDC,
        bmp: HBITMAP,
        bmp_w: i32,
        bmp_h: i32,
        bgra_buf: Vec<u8>,
        pub active_label: String,
    }

    // SAFETY: Used exclusively on the single engine worker thread
    unsafe impl Send for GdiCapturer {}

    impl GdiCapturer {
        pub fn new() -> Self {
            Self {
                mem_dc: ptr::null_mut(),
                bmp: ptr::null_mut(),
                bmp_w: 0,
                bmp_h: 0,
                bgra_buf: Vec::new(),
                active_label: String::new(),
            }
        }

        fn release_gdi(&mut self) {
            unsafe {
                if !self.bmp.is_null() {
                    DeleteObject(self.bmp);
                    self.bmp = ptr::null_mut();
                }
                if !self.mem_dc.is_null() {
                    DeleteDC(self.mem_dc);
                    self.mem_dc = ptr::null_mut();
                }
            }
            self.bmp_w = 0;
            self.bmp_h = 0;
        }

        fn resolve_rect(&mut self, monitor_key: &str) -> Option<MonitorRect> {
            let mons = raw_monitors();
            if mons.is_empty() {
                return None;
            }
            if monitor_key == "all" {
                unsafe {
                    let vx = GetSystemMetrics(SM_XVIRTUALSCREEN);
                    let vy = GetSystemMetrics(SM_YVIRTUALSCREEN);
                    let vw = GetSystemMetrics(SM_CXVIRTUALSCREEN).max(1);
                    let vh = GetSystemMetrics(SM_CYVIRTUALSCREEN).max(1);
                    self.active_label = format!("All ({vw}x{vh})");
                    return Some(MonitorRect {
                        left: vx,
                        top: vy,
                        width: vw,
                        height: vh,
                    });
                }
            }
            if monitor_key == "auto" {
                if let Some(ar) = active_monitor_rect() {
                    for (i, m) in mons.iter().enumerate() {
                        if (m.rect.left - ar.left).abs() <= 8 && (m.rect.top - ar.top).abs() <= 8 {
                            self.active_label =
                                format!("Monitor {} ({}x{})", i + 1, m.rect.width, m.rect.height);
                            return Some(m.rect.clone());
                        }
                    }
                    self.active_label = format!("Active ({}x{})", ar.width, ar.height);
                    return Some(ar);
                }
            } else if let Ok(idx) = monitor_key.parse::<usize>() {
                if idx >= 1 && idx <= mons.len() {
                    let m = &mons[idx - 1];
                    self.active_label =
                        format!("Monitor {idx} ({}x{})", m.rect.width, m.rect.height);
                    return Some(m.rect.clone());
                }
            }
            let m = &mons[0];
            self.active_label = format!("Monitor 1 ({}x{})", m.rect.width, m.rect.height);
            Some(m.rect.clone())
        }

        pub fn grab_small_rgb(&mut self, monitor_key: &str) -> Option<SmallFrame> {
            let rect = self.resolve_rect(monitor_key)?;
            let w = rect.width;
            let h = rect.height;
            if w <= 0 || h <= 0 {
                return None;
            }

            unsafe {
                let screen_dc = GetDC(ptr::null_mut());
                if screen_dc.is_null() {
                    return None;
                }

                if self.mem_dc.is_null() || self.bmp_w != w || self.bmp_h != h {
                    self.release_gdi();
                    let mem_dc = CreateCompatibleDC(screen_dc);
                    if mem_dc.is_null() {
                        ReleaseDC(ptr::null_mut(), screen_dc);
                        return None;
                    }
                    let bmp = CreateCompatibleBitmap(screen_dc, w, h);
                    if bmp.is_null() {
                        DeleteDC(mem_dc);
                        ReleaseDC(ptr::null_mut(), screen_dc);
                        return None;
                    }
                    self.mem_dc = mem_dc;
                    self.bmp = bmp;
                    self.bmp_w = w;
                    self.bmp_h = h;
                    self.bgra_buf.resize((w as usize) * (h as usize) * 4, 0);
                }

                let old_obj = SelectObject(self.mem_dc, self.bmp);
                let ok = BitBlt(
                    self.mem_dc,
                    0,
                    0,
                    w,
                    h,
                    screen_dc,
                    rect.left,
                    rect.top,
                    SRCCOPY,
                );
                if ok == 0 {
                    SelectObject(self.mem_dc, old_obj);
                    ReleaseDC(ptr::null_mut(), screen_dc);
                    return None;
                }

                let mut bmi: BITMAPINFO = std::mem::zeroed();
                bmi.bmiHeader.biSize = size_of::<BITMAPINFOHEADER>() as u32;
                bmi.bmiHeader.biWidth = w;
                bmi.bmiHeader.biHeight = -h; // Top-down DIB
                bmi.bmiHeader.biPlanes = 1;
                bmi.bmiHeader.biBitCount = 32;
                bmi.bmiHeader.biCompression = BI_RGB;

                let lines = GetDIBits(
                    self.mem_dc,
                    self.bmp,
                    0,
                    h as u32,
                    self.bgra_buf.as_mut_ptr() as *mut c_void,
                    &mut bmi,
                    DIB_RGB_COLORS,
                );
                SelectObject(self.mem_dc, old_obj);
                ReleaseDC(ptr::null_mut(), screen_dc);

                if lines == 0 {
                    return None;
                }

                // Ultra-fast strided box-filter downscale directly from BGRA into 64x36 RGB
                let wu = w as usize;
                let hu = h as usize;
                let step_x = (wu / (WORK_W * 4)).max(1);
                let step_y = (hu / (WORK_H * 4)).max(1);
                let mut out = vec![[0u8; 3]; WORK_W * WORK_H];

                for oy in 0..WORK_H {
                    let y0 = oy * hu / WORK_H;
                    let y1 = ((oy + 1) * hu / WORK_H).max(y0 + 1).min(hu);
                    for ox in 0..WORK_W {
                        let x0 = ox * wu / WORK_W;
                        let x1 = ((ox + 1) * wu / WORK_W).max(x0 + 1).min(wu);
                        let mut sr: u32 = 0;
                        let mut sg: u32 = 0;
                        let mut sb: u32 = 0;
                        let mut cnt: u32 = 0;
                        let mut y = y0;
                        while y < y1 {
                            let row_base = y * wu;
                            let mut x = x0;
                            while x < x1 {
                                let off = (row_base + x) * 4;
                                sb += self.bgra_buf[off] as u32;
                                sg += self.bgra_buf[off + 1] as u32;
                                sr += self.bgra_buf[off + 2] as u32;
                                cnt += 1;
                                x += step_x;
                            }
                            y += step_y;
                        }
                        if let (Some(r), Some(g), Some(b)) =
                            (sr.checked_div(cnt), sg.checked_div(cnt), sb.checked_div(cnt))
                        {
                            out[oy * WORK_W + ox] = [r as u8, g as u8, b as u8];
                        }
                    }
                }

                Some(SmallFrame {
                    width: WORK_W,
                    height: WORK_H,
                    rgb: out,
                })
            }
        }
    }

    impl Drop for GdiCapturer {
        fn drop(&mut self) {
            self.release_gdi();
        }
    }
}

pub fn list_monitors() -> Vec<MonitorDescriptor> {
    #[cfg(windows)]
    {
        win_cap::list_monitors()
    }
    #[cfg(not(windows))]
    {
        vec![MonitorDescriptor {
            key: "auto".to_string(),
            label: "Auto (Primary)".to_string(),
            rect: None,
            is_primary: true,
        }]
    }
}

pub fn boost_vibrance_pixel(rgb: [u8; 3], vibrance: f32) -> [u8; 3] {
    if (vibrance - 1.0).abs() < 0.02 {
        return rgb;
    }
    let r = rgb[0] as f32;
    let g = rgb[1] as f32;
    let b = rgb[2] as f32;
    let luma = 0.299 * r + 0.587 * g + 0.114 * b;
    [
        (luma + (r - luma) * vibrance).clamp(0.0, 255.0) as u8,
        (luma + (g - luma) * vibrance).clamp(0.0, 255.0) as u8,
        (luma + (b - luma) * vibrance).clamp(0.0, 255.0) as u8,
    ]
}

pub fn rgb_sat_val(rgb: [u8; 3]) -> (f32, f32) {
    let r = rgb[0] as f32 / 255.0;
    let g = rgb[1] as f32 / 255.0;
    let b = rgb[2] as f32 / 255.0;
    let mx = r.max(g).max(b);
    let mn = r.min(g).min(b);
    let sat = if mx > 1e-5 { (mx - mn) / mx } else { 0.0 };
    (sat, mx)
}

pub fn gaussian_blur_rgb(frame: &SmallFrame) -> Vec<[f32; 3]> {
    let w = frame.width;
    let h = frame.height;
    let kernel: [f32; 5] = [1.0 / 16.0, 4.0 / 16.0, 6.0 / 16.0, 4.0 / 16.0, 1.0 / 16.0];
    let mut hx = vec![[0.0f32; 3]; w * h];
    let mut hy = vec![[0.0f32; 3]; w * h];

    // Horizontal pass
    for y in 0..h {
        for x in 0..w {
            let mut acc = [0.0f32; 3];
            for (ki, &kw) in kernel.iter().enumerate() {
                let sx = (x as isize + ki as isize - 2).clamp(0, (w - 1) as isize) as usize;
                let p = frame.rgb[y * w + sx];
                acc[0] += kw * p[0] as f32;
                acc[1] += kw * p[1] as f32;
                acc[2] += kw * p[2] as f32;
            }
            hx[y * w + x] = acc;
        }
    }

    // Vertical pass
    for y in 0..h {
        for x in 0..w {
            let mut acc = [0.0f32; 3];
            for (ki, &kw) in kernel.iter().enumerate() {
                let sy = (y as isize + ki as isize - 2).clamp(0, (h - 1) as isize) as usize;
                let p = hx[sy * w + x];
                acc[0] += kw * p[0];
                acc[1] += kw * p[1];
                acc[2] += kw * p[2];
            }
            hy[y * w + x] = acc;
        }
    }
    hy
}

pub fn gaussian_blur_scalar(data: &[f32], w: usize, h: usize) -> Vec<f32> {
    let kernel: [f32; 7] = [
        1.0 / 64.0,
        6.0 / 64.0,
        15.0 / 64.0,
        20.0 / 64.0,
        15.0 / 64.0,
        6.0 / 64.0,
        1.0 / 64.0,
    ];
    let mut hx = vec![0.0f32; w * h];
    let mut hy = vec![0.0f32; w * h];
    for y in 0..h {
        for x in 0..w {
            let mut acc = 0.0f32;
            for (ki, &kw) in kernel.iter().enumerate() {
                let sx = (x as isize + ki as isize - 3).clamp(0, (w - 1) as isize) as usize;
                acc += kw * data[y * w + sx];
            }
            hx[y * w + x] = acc;
        }
    }
    for y in 0..h {
        for x in 0..w {
            let mut acc = 0.0f32;
            for (ki, &kw) in kernel.iter().enumerate() {
                let sy = (y as isize + ki as isize - 3).clamp(0, (h - 1) as isize) as usize;
                acc += kw * hx[sy * w + x];
            }
            hy[y * w + x] = acc;
        }
    }
    hy
}

pub fn extract_vivid_color(frame: &SmallFrame, x0: usize, x1: usize) -> [f32; 3] {
    let mut sum = [0.0f32; 3];
    let mut w_sum = 0.0f32;
    for y in 0..frame.height {
        for x in x0..x1.min(frame.width) {
            let p = frame.get(x, y);
            let (sat, val) = rgb_sat_val(p);
            let wt = sat.powf(1.8) * val.max(0.01).sqrt() + 0.02;
            sum[0] += p[0] as f32 * wt;
            sum[1] += p[1] as f32 * wt;
            sum[2] += p[2] as f32 * wt;
            w_sum += wt;
        }
    }
    let denom = w_sum.max(1e-5);
    [
        (sum[0] / denom).clamp(0.0, 255.0),
        (sum[1] / denom).clamp(0.0, 255.0),
        (sum[2] / denom).clamp(0.0, 255.0),
    ]
}

fn crop_letterbox(frame: &SmallFrame) -> SmallFrame {
    let w = frame.width;
    let h = frame.height;
    let mut row_mean = vec![0.0f32; h];
    let mut col_mean = vec![0.0f32; w];

    for (y, rm) in row_mean.iter_mut().enumerate().take(h) {
        let mut s = 0.0f32;
        for (x, cm) in col_mean.iter_mut().enumerate().take(w) {
            let p = frame.get(x, y);
            let l = (p[0] as f32 + p[1] as f32 + p[2] as f32) / 3.0;
            s += l;
            *cm += l;
        }
        *rm = s / w as f32;
    }
    for cm in &mut col_mean {
        *cm /= h as f32;
    }

    let thresh = 10.0f32;
    let max_y = (h as f32 * 0.22) as usize;
    let max_x = (w as f32 * 0.22) as usize;

    let mut top = 0usize;
    while top < max_y && row_mean[top] < thresh {
        top += 1;
    }
    let mut bottom = h;
    while bottom > h - max_y && row_mean[bottom - 1] < thresh {
        bottom -= 1;
    }
    let mut left = 0usize;
    while left < max_x && col_mean[left] < thresh {
        left += 1;
    }
    let mut right = w;
    while right > w - max_x && col_mean[right - 1] < thresh {
        right -= 1;
    }

    if (bottom - top) >= (h / 2).max(8)
        && (right - left) >= (w / 2).max(12)
        && (top > 0 || bottom < h || left > 0 || right < w)
    {
        let cw = right - left;
        let ch = bottom - top;
        let mut out = vec![[0u8; 3]; w * h];
        for oy in 0..h {
            let sy = top + (oy * ch) / h;
            for ox in 0..w {
                let sx = left + (ox * cw) / w;
                out[oy * w + ox] = frame.get(sx.min(w - 1), sy.min(h - 1));
            }
        }
        return SmallFrame {
            width: w,
            height: h,
            rgb: out,
        };
    }
    frame.clone()
}

pub struct ScreenCaptureEngine {
    #[cfg(windows)]
    capturer: win_cap::GdiCapturer,
    ema_state: Vec<Option<[f32; 3]>>,
}

impl ScreenCaptureEngine {
    pub fn new(n_leds: usize) -> Self {
        Self {
            #[cfg(windows)]
            capturer: win_cap::GdiCapturer::new(),
            ema_state: vec![None; n_leds],
        }
    }

    pub fn active_monitor_label(&self) -> String {
        #[cfg(windows)]
        {
            self.capturer.active_label.clone()
        }
        #[cfg(not(windows))]
        {
            "Simulated Display".to_string()
        }
    }

    pub fn reset_smoothing(&mut self) {
        self.ema_state.fill(None);
    }

    pub fn grab_small_rgb(&mut self, monitor_key: &str) -> Option<SmallFrame> {
        #[cfg(windows)]
        {
            self.capturer.grab_small_rgb(monitor_key)
        }
        #[cfg(not(windows))]
        {
            let _ = monitor_key;
            None
        }
    }

    pub fn process_frame(
        &mut self,
        small_rgb: &SmallFrame,
        leds: &[LedInfo],
        cfg: &SyncConfig,
    ) -> Vec<[u8; 3]> {
        if self.ema_state.len() != leds.len() {
            self.ema_state.resize(leds.len(), None);
        }

        let mut work = if cfg.crop_black_bars {
            crop_letterbox(small_rgb)
        } else {
            small_rgb.clone()
        };
        if (cfg.vibrance - 1.0).abs() >= 0.02 {
            for p in &mut work.rgb {
                *p = boost_vibrance_pixel(*p, cfg.vibrance);
            }
        }

        let blurred = gaussian_blur_rgb(&work);
        let w = work.width;
        let h = work.height;

        let dominant_col = extract_vivid_color(&work, 0, w);
        let left_col = extract_vivid_color(&work, 0, w / 2);
        let right_col = extract_vivid_color(&work, w / 2, w);

        let bx = ((w as f32 * 0.18) as usize).max(2);
        let by = ((h as f32 * 0.18) as usize).max(2);

        let mut edge_sum = [0.0f32; 3];
        let mut edge_cnt = 0.0f32;
        for y in 0..h {
            for x in 0..w {
                if y < by || y >= h - by || x < bx || x >= w - bx {
                    let p = blurred[y * w + x];
                    edge_sum[0] += p[0];
                    edge_sum[1] += p[1];
                    edge_sum[2] += p[2];
                    edge_cnt += 1.0;
                }
            }
        }
        let edge_avg = [
            edge_sum[0] / edge_cnt.max(1.0),
            edge_sum[1] / edge_cnt.max(1.0),
            edge_sum[2] / edge_cnt.max(1.0),
        ];

        let floor_val = ((cfg.dark_floor as f32 / 100.0) * 255.0).clamp(0.0, 64.0);
        let alpha = cfg.smoothing.clamp(0.0, 0.95);
        let lift = cfg.midtone_lift.clamp(0.45, 1.5);

        let mut out = vec![[0u8; 3]; leds.len()];

        for (i, led) in leds.iter().enumerate() {
            let mut raw = match led.device_kind {
                DeviceKind::Chassis => match cfg.chassis_mode.as_str() {
                    "off" => [0.0, 0.0, 0.0],
                    "dominant" => dominant_col,
                    "edge_avg" => edge_avg,
                    _ => sample_edge(&blurred, w, h, led.u, led.v, bx, by),
                },
                DeviceKind::Keyboard => match cfg.sync_mode.as_str() {
                    "dominant" => dominant_col,
                    "split" => {
                        let t = led.u;
                        [
                            left_col[0] * (1.0 - t) + right_col[0] * t,
                            left_col[1] * (1.0 - t) + right_col[1] * t,
                            left_col[2] * (1.0 - t) + right_col[2] * t,
                        ]
                    }
                    "edge" => sample_edge(&blurred, w, h, led.u, led.v, bx, by),
                    _ => {
                        let cx = (led.u * (w - 1) as f32).round() as isize;
                        let cy = (led.v * (h - 1) as f32).round() as isize;
                        let x0 = (cx - 2).max(0) as usize;
                        let x1 = (cx + 3).min(w as isize) as usize;
                        let y0 = (cy - 2).max(0) as usize;
                        let y1 = (cy + 3).min(h as isize) as usize;
                        mean_rect(&blurred, w, x0, x1, y0, y1)
                    }
                },
            };

            let is_chassis_off =
                led.device_kind == DeviceKind::Chassis && cfg.chassis_mode == "off";
            if !is_chassis_off && floor_val > 0.5 {
                let peak = raw[0].max(raw[1]).max(raw[2]);
                if peak < floor_val {
                    if peak > 2.0 {
                        let s = floor_val / peak;
                        raw[0] *= s;
                        raw[1] *= s;
                        raw[2] *= s;
                    } else {
                        raw = [floor_val * 0.45, floor_val * 0.75, floor_val];
                    }
                }
            }

            let smoothed = match self.ema_state[i] {
                Some(prev) if alpha > 0.01 => [
                    prev[0] * alpha + raw[0] * (1.0 - alpha),
                    prev[1] * alpha + raw[1] * (1.0 - alpha),
                    prev[2] * alpha + raw[2] * (1.0 - alpha),
                ],
                _ => raw,
            };
            self.ema_state[i] = Some(smoothed);

            out[i] = [
                ((smoothed[0] / 255.0).clamp(0.0, 1.0).powf(lift) * 255.0).round() as u8,
                ((smoothed[1] / 255.0).clamp(0.0, 1.0).powf(lift) * 255.0).round() as u8,
                ((smoothed[2] / 255.0).clamp(0.0, 1.0).powf(lift) * 255.0).round() as u8,
            ];
        }

        out
    }
}

fn mean_rect(buf: &[[f32; 3]], w: usize, x0: usize, x1: usize, y0: usize, y1: usize) -> [f32; 3] {
    let mut acc = [0.0f32; 3];
    let mut cnt = 0.0f32;
    for y in y0..y1 {
        for x in x0..x1 {
            let p = buf[y * w + x];
            acc[0] += p[0];
            acc[1] += p[1];
            acc[2] += p[2];
            cnt += 1.0;
        }
    }
    let d = cnt.max(1.0);
    [acc[0] / d, acc[1] / d, acc[2] / d]
}

fn sample_edge(
    blurred: &[[f32; 3]],
    w: usize,
    h: usize,
    u: f32,
    v: f32,
    bx: usize,
    by: usize,
) -> [f32; 3] {
    let d_top = v;
    let d_bot = 1.0 - v;
    let d_left = u;
    let d_right = 1.0 - u;
    let min_d = d_top.min(d_bot).min(d_left).min(d_right);

    let cx = (u * (w - 1) as f32).round() as isize;
    let cy = (v * (h - 1) as f32).round() as isize;

    if (min_d - d_top).abs() < 1e-6 {
        let x0 = (cx - 3).max(0) as usize;
        let x1 = (cx + 4).min(w as isize) as usize;
        mean_rect(blurred, w, x0, x1, 0, by)
    } else if (min_d - d_bot).abs() < 1e-6 {
        let x0 = (cx - 3).max(0) as usize;
        let x1 = (cx + 4).min(w as isize) as usize;
        mean_rect(blurred, w, x0, x1, h - by, h)
    } else if (min_d - d_left).abs() < 1e-6 {
        let y0 = (cy - 3).max(0) as usize;
        let y1 = (cy + 4).min(h as isize) as usize;
        mean_rect(blurred, w, 0, bx, y0, y1)
    } else {
        let y0 = (cy - 3).max(0) as usize;
        let y1 = (cy + 4).min(h as isize) as usize;
        mean_rect(blurred, w, w - bx, w, y0, y1)
    }
}
