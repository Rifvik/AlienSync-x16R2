use serde::Serialize;
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc, Mutex,
};
use std::thread::{self, JoinHandle};
use std::time::Duration;
use sysinfo::{Components, System};

#[derive(Debug, Clone, Serialize)]
pub struct TelemetrySnapshot {
    pub cpu_usage_pct: f32,
    pub ram_usage_pct: f32,
    pub cpu_temp_c: Option<f32>,
    pub gpu_available: bool,
    pub gpu_name: Option<String>,
    pub gpu_temp_c: Option<f32>,
    pub gpu_usage_pct: Option<f32>,
    pub gpu_power_w: Option<f32>,
}

impl Default for TelemetrySnapshot {
    fn default() -> Self {
        Self {
            cpu_usage_pct: 0.0,
            ram_usage_pct: 0.0,
            cpu_temp_c: None,
            gpu_available: false,
            gpu_name: None,
            gpu_temp_c: None,
            gpu_usage_pct: None,
            gpu_power_w: None,
        }
    }
}

/// Optional zero-dependency dynamic `nvml.dll` loader (works automatically on Alienware RTX GPUs
/// without requiring CUDA SDK at compile time or spawning `nvidia-smi.exe`).
#[cfg(windows)]
mod dynamic_nvml {
    use std::ffi::{c_char, c_int, c_uint, c_void, CStr};
    use windows_sys::Win32::Foundation::{FreeLibrary, HMODULE};
    use windows_sys::Win32::System::LibraryLoader::{GetProcAddress, LoadLibraryW};

    #[repr(C)]
    struct NvmlUtilization {
        gpu: c_uint,
        memory: c_uint,
    }

    type FnInit = unsafe extern "C" fn() -> c_int;
    type FnShutdown = unsafe extern "C" fn() -> c_int;
    type FnGetHandle = unsafe extern "C" fn(c_uint, *mut *mut c_void) -> c_int;
    type FnGetName = unsafe extern "C" fn(*mut c_void, *mut c_char, c_uint) -> c_int;
    type FnGetTemp = unsafe extern "C" fn(*mut c_void, c_uint, *mut c_uint) -> c_int;
    type FnGetUtil = unsafe extern "C" fn(*mut c_void, *mut NvmlUtilization) -> c_int;
    type FnGetPower = unsafe extern "C" fn(*mut c_void, *mut c_uint) -> c_int;

    pub struct DynamicNvml {
        module: HMODULE,
        handle: *mut c_void,
        pub gpu_name: String,
        fn_shutdown: FnShutdown,
        fn_get_temp: FnGetTemp,
        fn_get_util: FnGetUtil,
        fn_get_power: Option<FnGetPower>,
    }

    unsafe impl Send for DynamicNvml {}

    impl DynamicNvml {
        pub fn try_load() -> Option<Self> {
            unsafe {
                let wide: Vec<u16> = "nvml.dll\0".encode_utf16().collect();
                let module = LoadLibraryW(wide.as_ptr());
                if module.is_null() {
                    return None;
                }

                let init_sym = GetProcAddress(module, c"nvmlInit_v2".as_ptr() as *const u8)
                    .or_else(|| GetProcAddress(module, c"nvmlInit".as_ptr() as *const u8))?;
                let shutdown_sym = GetProcAddress(module, c"nvmlShutdown".as_ptr() as *const u8)?;
                let handle_sym =
                    GetProcAddress(module, c"nvmlDeviceGetHandleByIndex_v2".as_ptr() as *const u8)
                        .or_else(|| {
                            GetProcAddress(
                                module,
                                c"nvmlDeviceGetHandleByIndex".as_ptr() as *const u8,
                            )
                        })?;
                let name_sym =
                    GetProcAddress(module, c"nvmlDeviceGetName".as_ptr() as *const u8)?;
                let temp_sym =
                    GetProcAddress(module, c"nvmlDeviceGetTemperature".as_ptr() as *const u8)?;
                let util_sym = GetProcAddress(
                    module,
                    c"nvmlDeviceGetUtilizationRates".as_ptr() as *const u8,
                )?;
                let power_sym =
                    GetProcAddress(module, c"nvmlDeviceGetPowerUsage".as_ptr() as *const u8);

                let fn_init: FnInit = std::mem::transmute(init_sym);
                let fn_shutdown: FnShutdown = std::mem::transmute(shutdown_sym);
                let fn_get_handle: FnGetHandle = std::mem::transmute(handle_sym);
                let fn_get_name: FnGetName = std::mem::transmute(name_sym);
                let fn_get_temp: FnGetTemp = std::mem::transmute(temp_sym);
                let fn_get_util: FnGetUtil = std::mem::transmute(util_sym);
                let fn_get_power: Option<FnGetPower> =
                    power_sym.map(|p| std::mem::transmute(p));

                if fn_init() != 0 {
                    FreeLibrary(module);
                    return None;
                }

                let mut dev_handle: *mut c_void = std::ptr::null_mut();
                if fn_get_handle(0, &mut dev_handle) != 0 || dev_handle.is_null() {
                    fn_shutdown();
                    FreeLibrary(module);
                    return None;
                }

                let mut name_buf = [0 as c_char; 96];
                let gpu_name = if fn_get_name(dev_handle, name_buf.as_mut_ptr(), 96) == 0 {
                    CStr::from_ptr(name_buf.as_ptr())
                        .to_string_lossy()
                        .to_string()
                } else {
                    "NVIDIA GPU".to_string()
                };

                Some(Self {
                    module,
                    handle: dev_handle,
                    gpu_name,
                    fn_shutdown,
                    fn_get_temp,
                    fn_get_util,
                    fn_get_power,
                })
            }
        }

        pub fn poll(&self) -> (Option<f32>, Option<f32>, Option<f32>) {
            unsafe {
                let mut temp: c_uint = 0;
                let t = if (self.fn_get_temp)(self.handle, 0, &mut temp) == 0 {
                    Some(temp as f32)
                } else {
                    None
                };
                let mut util = NvmlUtilization { gpu: 0, memory: 0 };
                let u = if (self.fn_get_util)(self.handle, &mut util) == 0 {
                    Some(util.gpu as f32)
                } else {
                    None
                };
                let p = if let Some(f) = self.fn_get_power {
                    let mut mw: c_uint = 0;
                    if f(self.handle, &mut mw) == 0 {
                        Some(mw as f32 / 1000.0)
                    } else {
                        None
                    }
                } else {
                    None
                };
                (t, u, p)
            }
        }
    }

    impl Drop for DynamicNvml {
        fn drop(&mut self) {
            unsafe {
                (self.fn_shutdown)();
                FreeLibrary(self.module);
            }
        }
    }
}

pub struct TelemetryMonitor {
    snapshot: Arc<Mutex<TelemetrySnapshot>>,
    stop_flag: Arc<AtomicBool>,
    worker: Option<JoinHandle<()>>,
}

impl TelemetryMonitor {
    pub fn start() -> Self {
        let snapshot = Arc::new(Mutex::new(TelemetrySnapshot::default()));
        let stop_flag = Arc::new(AtomicBool::new(false));
        let snap_clone = Arc::clone(&snapshot);
        let stop_clone = Arc::clone(&stop_flag);

        let worker = thread::Builder::new()
            .name("aliensync-telemetry".to_string())
            .spawn(move || {
                let mut sys = System::new_all();
                let mut components = Components::new_with_refreshed_list();
                #[cfg(windows)]
                let nvml = dynamic_nvml::DynamicNvml::try_load();

                while !stop_clone.load(Ordering::Relaxed) {
                    sys.refresh_cpu_usage();
                    sys.refresh_memory();
                    components.refresh(false);

                    let cpu_usage = sys.global_cpu_usage();
                    let total_mem = sys.total_memory().max(1) as f32;
                    let used_mem = sys.used_memory() as f32;
                    let ram_pct = (used_mem / total_mem) * 100.0;

                    let cpu_temp = components
                        .iter()
                        .filter_map(|c| c.temperature())
                        .filter(|&t| t > 10.0 && t < 125.0)
                        .reduce(f32::max);

                    #[cfg(windows)]
                    let (gpu_avail, gpu_name, gpu_temp, gpu_util, gpu_power) =
                        if let Some(ref n) = nvml {
                            let (t, u, p) = n.poll();
                            (true, Some(n.gpu_name.clone()), t, u, p)
                        } else {
                            (false, None, None, None, None)
                        };
                    #[cfg(not(windows))]
                    let (gpu_avail, gpu_name, gpu_temp, gpu_util, gpu_power) =
                        (false, None, None, None, None);

                    if let Ok(mut g) = snap_clone.lock() {
                        g.cpu_usage_pct = cpu_usage;
                        g.ram_usage_pct = ram_pct;
                        g.cpu_temp_c = cpu_temp;
                        g.gpu_available = gpu_avail;
                        g.gpu_name = gpu_name;
                        g.gpu_temp_c = gpu_temp;
                        g.gpu_usage_pct = gpu_util;
                        g.gpu_power_w = gpu_power;
                    }

                    for _ in 0..10 {
                        if stop_clone.load(Ordering::Relaxed) {
                            break;
                        }
                        thread::sleep(Duration::from_millis(100));
                    }
                }
            })
            .ok();

        Self {
            snapshot,
            stop_flag,
            worker,
        }
    }

    pub fn snapshot(&self) -> TelemetrySnapshot {
        self.snapshot
            .lock()
            .map(|g| g.clone())
            .unwrap_or_default()
    }
}

impl Drop for TelemetryMonitor {
    fn drop(&mut self) {
        self.stop_flag.store(true, Ordering::Relaxed);
        if let Some(h) = self.worker.take() {
            let _ = h.join();
        }
    }
}
