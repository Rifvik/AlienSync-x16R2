"""
Native Windows System Tray Icon & Single-Instance Guard (Pure Win32 ctypes).

Zero external dependencies (no pystray / Pillow required):
  - Generates a crisp 32x32 ARGB AlienSync cyan-on-dark icon in memory via CreateIconIndirect.
  - Runs a lightweight hidden Win32 message-pump thread for Shell_NotifyIconW.
  - Handles Left-click / Double-click to reopen window, Right-click native popup menu
    (Open, Pause/Resume, Quick Modes, Quit), TaskbarCreated recovery, and Balloon notice.
  - Provides SingleInstanceGuard (CreateMutexW + broadcast wake message) so launching
    AlienSync a second time brings the existing tray instance to the front.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import math
import threading
from typing import Callable, Optional


# 64-bit safe pointer-sized integer types
LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
HICON = wt.HANDLE
HCURSOR = wt.HANDLE
HBRUSH = wt.HANDLE
HMENU = wt.HANDLE

WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, WPARAM, LPARAM)

# Win32 Constants
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010
NIIF_INFO = 0x00000001

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
MF_POPUP = 0x00000010
TPM_RIGHTBUTTON = 0x0002
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100
HWND_BROADCAST = 0xFFFF
ERROR_ALREADY_EXISTS = 183

# Menu Command IDs
CMD_OPEN = 1001
CMD_TOGGLE_PAUSE = 1002
CMD_MODE_PER_KEY = 1101
CMD_MODE_EDGE = 1102
CMD_MODE_HEART = 1103
CMD_MODE_ALIEN = 1104
CMD_MODE_RIPPLE = 1105
CMD_MODE_AURORA = 1106
CMD_MODE_CUSTOM = 1107
CMD_QUIT = 1999


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.UINT),
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", HICON),
        ("hCursor", HCURSOR),
        ("hbrBackground", HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
        ("hIconSm", HICON),
    ]


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wt.DWORD),
        ("Data2", wt.WORD),
        ("Data3", wt.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uID", wt.UINT),
        ("uFlags", wt.UINT),
        ("uCallbackMessage", wt.UINT),
        ("hIcon", HICON),
        ("szTip", wt.WCHAR * 128),
        ("dwState", wt.DWORD),
        ("dwStateMask", wt.DWORD),
        ("szInfo", wt.WCHAR * 256),
        ("uTimeoutOrVersion", wt.UINT),
        ("szInfoTitle", wt.WCHAR * 64),
        ("dwInfoFlags", wt.DWORD),
        ("guidItem", _GUID),
        ("hBalloonIcon", HICON),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class _ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wt.BOOL),
        ("xHotspot", wt.DWORD),
        ("yHotspot", wt.DWORD),
        ("hbmMask", wt.HBITMAP),
        ("hbmColor", wt.HBITMAP),
    ]


class _POINT(ctypes.Structure):
    _fields_ = [("x", wt.LONG), ("y", wt.LONG)]


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wt.HWND),
        ("message", wt.UINT),
        ("wParam", WPARAM),
        ("lParam", LPARAM),
        ("time", wt.DWORD),
        ("pt", _POINT),
    ]


def _bind_win32():
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    shell32 = ctypes.windll.shell32
    kernel32 = ctypes.windll.kernel32

    kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wt.HMODULE

    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
    kernel32.CreateMutexW.restype = wt.HANDLE

    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.CloseHandle.restype = wt.BOOL

    kernel32.GetLastError.argtypes = []
    kernel32.GetLastError.restype = wt.DWORD

    user32.RegisterWindowMessageW.argtypes = [wt.LPCWSTR]
    user32.RegisterWindowMessageW.restype = wt.UINT

    user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
    user32.RegisterClassExW.restype = wt.ATOM

    user32.UnregisterClassW.argtypes = [wt.LPCWSTR, wt.HINSTANCE]
    user32.UnregisterClassW.restype = wt.BOOL

    user32.CreateWindowExW.argtypes = [
        wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wt.HWND, HMENU, wt.HINSTANCE, ctypes.c_void_p,
    ]
    user32.CreateWindowExW.restype = wt.HWND

    user32.DestroyWindow.argtypes = [wt.HWND]
    user32.DestroyWindow.restype = wt.BOOL

    user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, WPARAM, LPARAM]
    user32.DefWindowProcW.restype = LRESULT

    user32.GetMessageW.argtypes = [ctypes.POINTER(_MSG), wt.HWND, wt.UINT, wt.UINT]
    user32.GetMessageW.restype = wt.BOOL

    user32.TranslateMessage.argtypes = [ctypes.POINTER(_MSG)]
    user32.TranslateMessage.restype = wt.BOOL

    user32.DispatchMessageW.argtypes = [ctypes.POINTER(_MSG)]
    user32.DispatchMessageW.restype = LRESULT

    user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, WPARAM, LPARAM]
    user32.PostMessageW.restype = wt.BOOL

    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.PostQuitMessage.restype = None

    user32.CreatePopupMenu.argtypes = []
    user32.CreatePopupMenu.restype = HMENU

    user32.AppendMenuW.argtypes = [HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
    user32.AppendMenuW.restype = wt.BOOL

    user32.SetMenuDefaultItem.argtypes = [HMENU, wt.UINT, wt.UINT]
    user32.SetMenuDefaultItem.restype = wt.BOOL

    user32.DestroyMenu.argtypes = [HMENU]
    user32.DestroyMenu.restype = wt.BOOL

    user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
    user32.GetCursorPos.restype = wt.BOOL

    user32.SetForegroundWindow.argtypes = [wt.HWND]
    user32.SetForegroundWindow.restype = wt.BOOL

    user32.TrackPopupMenu.argtypes = [
        HMENU, wt.UINT, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, wt.HWND, ctypes.c_void_p,
    ]
    user32.TrackPopupMenu.restype = wt.BOOL

    user32.CreateIconIndirect.argtypes = [ctypes.POINTER(_ICONINFO)]
    user32.CreateIconIndirect.restype = HICON

    user32.DestroyIcon.argtypes = [HICON]
    user32.DestroyIcon.restype = wt.BOOL

    gdi32.CreateDIBSection.argtypes = [
        wt.HDC, ctypes.POINTER(_BITMAPINFOHEADER), wt.UINT,
        ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wt.HBITMAP

    gdi32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, wt.UINT, wt.UINT, ctypes.c_void_p]
    gdi32.CreateBitmap.restype = wt.HBITMAP

    gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
    gdi32.DeleteObject.restype = wt.BOOL

    shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
    shell32.Shell_NotifyIconW.restype = wt.BOOL

    return user32, gdi32, shell32, kernel32


def create_aliensync_hicon(size: int = 32) -> Optional[int]:
    """Create a crisp glowing Alienware-cyan RGB HICON in memory (zero external .ico files)."""
    try:
        user32, gdi32, _, _ = _bind_win32()
        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.biWidth = size
        bmi.biHeight = -size  # top-down DIB
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0  # BI_RGB

        bits_ptr = ctypes.c_void_p()
        hbm_color = gdi32.CreateDIBSection(None, ctypes.byref(bmi), 0, ctypes.byref(bits_ptr), None, 0)
        if not hbm_color or not bits_ptr.value:
            return None

        buf = (ctypes.c_ubyte * (size * size * 4))()
        cx = (size - 1) / 2.0
        cy = (size - 1) / 2.0
        max_r = size * 0.48

        for y in range(size):
            for x in range(size):
                dx = (x - cx) / max_r
                dy = (y - cy) / max_r
                r = math.hypot(dx, dy)
                idx = (y * size + x) * 4

                if r > 1.0:
                    # Transparent outside badge
                    buf[idx : idx + 4] = (0, 0, 0, 0)
                    continue

                # Smooth anti-aliased outer edge
                alpha = int(min(1.0, max(0.0, (1.0 - r) * 7.5)) * 255)

                # Outer glowing RGB-cyan stadium ring
                if 0.78 <= r <= 1.0:
                    # Subtle cyan -> violet gradient around the ring
                    ang = (math.atan2(dy, dx) + math.pi) / math.tau
                    cr = int(0 + 165 * (0.5 + 0.5 * math.sin(ang * math.tau)))
                    cg = int(235 - 140 * (0.5 + 0.5 * math.sin(ang * math.tau)))
                    cb = 255
                    buf[idx] = cb      # B
                    buf[idx + 1] = cg  # G
                    buf[idx + 2] = cr  # R
                    buf[idx + 3] = alpha
                else:
                    # Deep space navy background
                    br, bg, bb = 11, 16, 28
                    # Stylized glowing cyan Alien head / diamond inside
                    # Tapered oval: wider at top, pointed chin at bottom
                    head_w = 0.56 * (1.0 - 0.42 * max(0.0, dy))
                    in_head = ((dx / max(0.12, head_w)) ** 2 + ((dy + 0.04) / 0.64) ** 2) <= 1.0
                    # Slanted dark eyes
                    eye_l = (((dx + 0.21) * 1.1 + (dy + 0.04) * 0.5) ** 2) / 0.022 + (((dy + 0.04) * 1.1 - (dx + 0.21) * 0.5) ** 2) / 0.008 <= 1.0
                    eye_r = (((dx - 0.21) * 1.1 - (dy + 0.04) * 0.5) ** 2) / 0.022 + (((dy + 0.04) * 1.1 + (dx - 0.21) * 0.5) ** 2) / 0.008 <= 1.0

                    if in_head and not (eye_l or eye_r):
                        buf[idx] = 255      # B
                        buf[idx + 1] = 229  # G
                        buf[idx + 2] = 0    # R
                        buf[idx + 3] = alpha
                    elif in_head and (eye_l or eye_r):
                        buf[idx] = 40
                        buf[idx + 1] = 255
                        buf[idx + 2] = 15
                        buf[idx + 3] = alpha
                    else:
                        buf[idx] = bb
                        buf[idx + 1] = bg
                        buf[idx + 2] = br
                        buf[idx + 3] = alpha

        ctypes.memmove(bits_ptr.value, buf, len(buf))
        hbm_mask = gdi32.CreateBitmap(size, size, 1, 1, None)

        icon_info = _ICONINFO()
        icon_info.fIcon = True
        icon_info.hbmMask = hbm_mask
        icon_info.hbmColor = hbm_color
        hicon = user32.CreateIconIndirect(ctypes.byref(icon_info))

        gdi32.DeleteObject(hbm_color)
        if hbm_mask:
            gdi32.DeleteObject(hbm_mask)
        return hicon
    except Exception:
        return None


class SingleInstanceGuard:
    """Prevents duplicate AlienSync instances; wakes the existing tray window instead."""

    MUTEX_NAME = "Local\\AlienSync_x16R2_SingleInstance_v1"
    WAKE_MSG_NAME = "AlienSync_x16R2_ShowWindow"

    def __init__(self) -> None:
        self._user32, _, _, self._k32 = _bind_win32()
        self._mutex = None
        self.wake_msg_id = self._user32.RegisterWindowMessageW(self.WAKE_MSG_NAME)

    def acquire(self) -> bool:
        """Return True if this is the primary instance, False if another is already running."""
        h = self._k32.CreateMutexW(None, False, self.MUTEX_NAME)
        err = self._k32.GetLastError()
        if not h:
            return True
        if err == ERROR_ALREADY_EXISTS:
            self._k32.CloseHandle(h)
            # Wake existing instance so its window pops right up!
            self._user32.PostMessageW(HWND_BROADCAST, self.wake_msg_id, 0, 0)
            return False
        self._mutex = h
        return True

    def release(self) -> None:
        if self._mutex:
            try:
                self._k32.CloseHandle(self._mutex)
            except Exception:
                pass
            self._mutex = None


class WindowsTrayIcon:
    """Native Windows System Tray icon with context menu & wake-window listener."""

    def __init__(
        self,
        tooltip: str,
        on_show: Callable[[], None],
        on_toggle_pause: Callable[[], None],
        on_quick_mode: Callable[[str, Optional[str]], None],
        on_quit: Callable[[], None],
        is_paused_fn: Callable[[], bool],
        wake_msg_id: int = 0,
    ) -> None:
        self.tooltip = tooltip
        self.on_show = on_show
        self.on_toggle_pause = on_toggle_pause
        self.on_quick_mode = on_quick_mode
        self.on_quit = on_quit
        self.is_paused_fn = is_paused_fn
        self.wake_msg_id = wake_msg_id

        self._user32, _, self._shell32, self._k32 = _bind_win32()
        self._taskbar_created_msg = self._user32.RegisterWindowMessageW("TaskbarCreated")
        self._hwnd: Optional[int] = None
        self._hicon: Optional[int] = None
        self._wndproc_ref = None  # prevent GC!
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._class_name = f"AlienSyncTrayHost_{id(self)}"
        self._stopped = False

    def start(self) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return True
        self._ready.clear()
        self._stopped = False
        self._thread = threading.Thread(target=self._run_loop, name="AlienSyncTray", daemon=True)
        self._thread.start()
        return self._ready.wait(timeout=3.0)

    def stop(self) -> None:
        self._stopped = True
        if self._hwnd:
            try:
                self._remove_icon()
                self._user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None

    def show_balloon(self, title: str, message: str) -> None:
        """Display a native Windows tray notification balloon."""
        if not self._hwnd or not self._hicon or self._stopped:
            return
        try:
            nid = _NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
            nid.hWnd = self._hwnd
            nid.uID = 1
            nid.uFlags = NIF_INFO
            nid.szInfoTitle = title[:63]
            nid.szInfo = message[:255]
            nid.dwInfoFlags = NIIF_INFO
            self._shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        except Exception:
            pass

    def _add_icon(self) -> None:
        if not self._hwnd:
            return
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self._hicon or 0
        nid.szTip = self.tooltip[:127]
        self._shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

    def _remove_icon(self) -> None:
        if not self._hwnd:
            return
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        self._shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))

    def _show_context_menu(self) -> None:
        if not self._hwnd:
            return
        menu = self._user32.CreatePopupMenu()
        if not menu:
            return
        sub = self._user32.CreatePopupMenu()
        try:
            self._user32.AppendMenuW(menu, MF_STRING, CMD_OPEN, "Open AlienSync Studio")
            self._user32.SetMenuDefaultItem(menu, CMD_OPEN, 0)

            paused = False
            try:
                paused = bool(self.is_paused_fn())
            except Exception:
                pass
            self._user32.AppendMenuW(menu, MF_STRING, CMD_TOGGLE_PAUSE, "Resume RGB Sync" if paused else "Pause RGB Sync")

            if sub:
                self._user32.AppendMenuW(sub, MF_STRING, CMD_MODE_PER_KEY, "Screen Sync (2D Mirror)")
                self._user32.AppendMenuW(sub, MF_STRING, CMD_MODE_EDGE, "Screen Sync (Edge Ambilight)")
                self._user32.AppendMenuW(sub, MF_SEPARATOR, 0, None)
                self._user32.AppendMenuW(sub, MF_STRING, CMD_MODE_HEART, "Emoji: Red Heart (Beating)")
                self._user32.AppendMenuW(sub, MF_STRING, CMD_MODE_ALIEN, "Emoji: Alienware Head")
                self._user32.AppendMenuW(sub, MF_SEPARATOR, 0, None)
                self._user32.AppendMenuW(sub, MF_STRING, CMD_MODE_RIPPLE, "Smooth Typing Ripple")
                self._user32.AppendMenuW(sub, MF_STRING, CMD_MODE_AURORA, "Aurora Borealis")
                self._user32.AppendMenuW(sub, MF_STRING, CMD_MODE_CUSTOM, "Custom Per-LED Paint")
                self._user32.AppendMenuW(menu, MF_POPUP, sub, "Quick Mode")

            self._user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            self._user32.AppendMenuW(menu, MF_STRING, CMD_QUIT, "Quit AlienSync")

            pt = _POINT()
            self._user32.GetCursorPos(ctypes.byref(pt))
            self._user32.SetForegroundWindow(self._hwnd)
            cmd = self._user32.TrackPopupMenu(
                menu,
                TPM_RIGHTBUTTON | TPM_NONOTIFY | TPM_RETURNCMD,
                pt.x,
                pt.y,
                0,
                self._hwnd,
                None,
            )
            self._user32.PostMessageW(self._hwnd, 0, 0, 0)
            if cmd:
                self._dispatch_menu_cmd(int(cmd))
        finally:
            self._user32.DestroyMenu(menu)

    def _dispatch_menu_cmd(self, cmd: int) -> None:
        if cmd == CMD_OPEN:
            self.on_show()
        elif cmd == CMD_TOGGLE_PAUSE:
            self.on_toggle_pause()
        elif cmd == CMD_MODE_PER_KEY:
            self.on_quick_mode("per_key", None)
        elif cmd == CMD_MODE_EDGE:
            self.on_quick_mode("edge", None)
        elif cmd == CMD_MODE_HEART:
            self.on_quick_mode("emoji", "heart")
        elif cmd == CMD_MODE_ALIEN:
            self.on_quick_mode("emoji", "alien")
        elif cmd == CMD_MODE_RIPPLE:
            self.on_quick_mode("ripple_keys", None)
        elif cmd == CMD_MODE_AURORA:
            self.on_quick_mode("aurora", None)
        elif cmd == CMD_MODE_CUSTOM:
            self.on_quick_mode("custom", None)
        elif cmd == CMD_QUIT:
            self.on_quit()

    def _wndproc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_TRAYICON:
            ev = lparam & 0xFFFF
            if ev in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                self.on_show()
            elif ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                self._show_context_menu()
            return 0
        if self.wake_msg_id and msg == self.wake_msg_id:
            self.on_show()
            return 0
        if msg == self._taskbar_created_msg and self._taskbar_created_msg != 0:
            self._add_icon()
            return 0
        if msg == WM_CLOSE:
            self._remove_icon()
            self._user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            self._user32.PostQuitMessage(0)
            return 0
        return self._user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _run_loop(self) -> None:
        hinst = self._k32.GetModuleHandleW(None)
        self._wndproc_ref = WNDPROC(self._wndproc)

        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = self._class_name

        self._user32.RegisterClassExW(ctypes.byref(wc))
        self._hwnd = self._user32.CreateWindowExW(
            0, self._class_name, "AlienSyncTrayHost", 0,
            0, 0, 0, 0, None, None, hinst, None,
        )
        self._hicon = create_aliensync_hicon(32)
        if self._hwnd:
            self._add_icon()

        self._ready.set()

        msg = _MSG()
        while self._user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            self._user32.TranslateMessage(ctypes.byref(msg))
            self._user32.DispatchMessageW(ctypes.byref(msg))

        self._remove_icon()
        if self._hicon:
            try:
                self._user32.DestroyIcon(self._hicon)
            except Exception:
                pass
            self._hicon = None
        try:
            self._user32.UnregisterClassW(self._class_name, hinst)
        except Exception:
            pass
        self._hwnd = None
