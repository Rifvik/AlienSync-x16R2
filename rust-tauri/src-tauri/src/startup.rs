#[cfg(windows)]
use winreg::enums::*;
#[cfg(windows)]
use winreg::RegKey;

const RUN_REG_PATH: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";
const RUN_REG_NAME: &str = "AlienSync_x16R2";

pub fn is_startup_enabled() -> bool {
    #[cfg(windows)]
    {
        let hkcu = RegKey::predef(HKEY_CURRENT_USER);
        if let Ok(key) = hkcu.open_subkey_with_flags(RUN_REG_PATH, KEY_READ) {
            return key.get_value::<String, _>(RUN_REG_NAME).is_ok();
        }
        false
    }
    #[cfg(not(windows))]
    {
        false
    }
}

pub fn set_startup_enabled(enabled: bool) -> Result<(), String> {
    #[cfg(windows)]
    {
        let hkcu = RegKey::predef(HKEY_CURRENT_USER);
        let key = hkcu
            .open_subkey_with_flags(RUN_REG_PATH, KEY_SET_VALUE)
            .map_err(|e| format!("Failed to open HKCU Run registry key: {e}"))?;
        if enabled {
            let exe = std::env::current_exe()
                .map_err(|e| format!("Failed to resolve executable path: {e}"))?;
            let cmd = format!("\"{}\" --headless", exe.display());
            key.set_value(RUN_REG_NAME, &cmd)
                .map_err(|e| format!("Failed to register startup entry: {e}"))?;
        } else {
            let _ = key.delete_value(RUN_REG_NAME);
        }
        Ok(())
    }
    #[cfg(not(windows))]
    {
        let _ = enabled;
        Ok(())
    }
}
