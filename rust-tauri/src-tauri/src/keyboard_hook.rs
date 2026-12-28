use std::sync::{
    atomic::{AtomicBool, AtomicU32, Ordering},
    Mutex, OnceLock,
};
use std::thread::{self, JoinHandle};

static EVENT_QUEUE: OnceLock<Mutex<Vec<u32>>> = OnceLock::new();

fn queue() -> &'static Mutex<Vec<u32>> {
    EVENT_QUEUE.get_or_init(|| Mutex::new(Vec::with_capacity(64)))
}

#[cfg(windows)]
mod win_hook {
    use super::queue;
    use std::ptr;
    use windows_sys::Win32::Foundation::{LPARAM, LRESULT, WPARAM};
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        CallNextHookEx, DispatchMessageW, GetMessageW, PostThreadMessageW, SetWindowsHookExW,
        TranslateMessage, UnhookWindowsHookEx, HHOOK, KBDLLHOOKSTRUCT, MSG, WH_KEYBOARD_LL,
        WM_KEYDOWN, WM_QUIT, WM_SYSKEYDOWN,
    };

    unsafe extern "system" fn ll_keyboard_proc(
        code: i32,
        wparam: WPARAM,
        lparam: LPARAM,
    ) -> LRESULT {
        if code >= 0 && (wparam as u32 == WM_KEYDOWN || wparam as u32 == WM_SYSKEYDOWN) {
            let kb = &*(lparam as *const KBDLLHOOKSTRUCT);
            if let Ok(mut q) = queue().try_lock() {
                if q.len() < 128 {
                    q.push(kb.vkCode);
                }
            }
        }
        CallNextHookEx(ptr::null_mut(), code, wparam, lparam)
    }

    pub fn run_hook_thread(thread_id_out: &std::sync::atomic::AtomicU32) {
        unsafe {
            let tid = windows_sys::Win32::System::Threading::GetCurrentThreadId();
            thread_id_out.store(tid, std::sync::atomic::Ordering::SeqCst);

            let hook: HHOOK = SetWindowsHookExW(
                WH_KEYBOARD_LL,
                Some(ll_keyboard_proc),
                ptr::null_mut(),
                0,
            );
            if hook.is_null() {
                return;
            }
            let mut msg: MSG = std::mem::zeroed();
            while GetMessageW(&mut msg, ptr::null_mut(), 0, 0) > 0 {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
            UnhookWindowsHookEx(hook);
        }
    }

    pub fn stop_hook_thread(tid: u32) {
        if tid != 0 {
            unsafe {
                PostThreadMessageW(tid, WM_QUIT, 0, 0);
            }
        }
    }
}

/// Event-driven low-level Windows keyboard hook (zero polling CPU overhead!).
pub struct KeyboardHook {
    thread_id: std::sync::Arc<AtomicU32>,
    active: AtomicBool,
    handle: Option<JoinHandle<()>>,
}

impl KeyboardHook {
    pub fn start() -> Self {
        let tid = std::sync::Arc::new(AtomicU32::new(0));
        #[cfg(windows)]
        let handle = {
            let tid_clone = std::sync::Arc::clone(&tid);
            thread::Builder::new()
                .name("aliensync-kb-hook".to_string())
                .spawn(move || win_hook::run_hook_thread(&tid_clone))
                .ok()
        };
        #[cfg(not(windows))]
        let handle = None;

        Self {
            thread_id: tid,
            active: AtomicBool::new(handle.is_some()),
            handle,
        }
    }

    pub fn drain_pressed_vks(&self) -> Vec<u32> {
        if let Ok(mut q) = queue().lock() {
            if q.is_empty() {
                return Vec::new();
            }
            return std::mem::take(&mut *q);
        }
        Vec::new()
    }

    pub fn is_active(&self) -> bool {
        self.active.load(Ordering::Relaxed)
    }
}

impl Drop for KeyboardHook {
    fn drop(&mut self) {
        #[cfg(windows)]
        {
            let tid = self.thread_id.load(Ordering::SeqCst);
            win_hook::stop_hook_thread(tid);
        }
        if let Some(h) = self.handle.take() {
            let _ = h.join();
        }
    }
}
