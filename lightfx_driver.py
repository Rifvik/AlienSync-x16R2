"""
Standalone Direct USB HID Driver + Built-In Alienware x16 R2 LED Mapper.

Talks directly to Alienware USB HID lighting controllers via standard Windows
SetupAPI / HID APIs (`setupapi.dll`, `hid.dll`, `kernel32.dll`) with:
  - ZERO Alienware Command Center (AWCC) required
  - ZERO AlienFX-Tools / LightFX.dll required
  - ZERO registry entries required
  - ZERO admin privileges required

Supported native USB HID controllers:
  - Alienware AW-ELC (VID 0x187C, APIv4, UsagePage 0xFF00, 34-byte Output reports)
    Drives chassis / stadium ring / logo / touchpad LEDs (10 zones on x16 R2).
  - Darfon Per-Key RGB Keyboard (VID 0x0D62, APIv5, UsagePage 0xFF89, 64-byte Feature reports)
    Drives all 88 individual per-key RGB LEDs on x16 R2 (and compatible Alienware laptops).

Protocol reference credit: AlienRGB-SDK / alienfx-tools by T-Troll (MIT License).
Automatically falls back to LightFX.dll if present and no native HID devices match.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import struct
import threading
import winreg
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Built-in physical layout for Alienware x16 R2 (zero registry dependency!)
# Format: (hardware_id, clean_label, [(col, row), ...]) in 22x9 grid space
# ---------------------------------------------------------------------------
X16_R2_CHASSIS_LEDS: List[Tuple[int, str]] = [
    (61, "Chassis #1"),
    (62, "Chassis #2"),
    (63, "Chassis #3"),
    (64, "Chassis #4"),
    (65, "Chassis #5"),
    (66, "Chassis #6"),
    (67, "Chassis #7"),
    (68, "Chassis #8"),
    (69, "Chassis #9"),
    (70, "Chassis #10"),
]

X16_R2_KEYBOARD_LEDS: List[Tuple[int, str, List[Tuple[int, int]]]] = [
    # Row 1: Esc, F1..F12, Home, End, Del
    (0, "Esc", [(3, 1)]),
    (1, "F1", [(4, 1)]),
    (2, "F2", [(5, 1)]),
    (3, "F3", [(6, 1)]),
    (4, "F4", [(7, 1)]),
    (5, "F5", [(8, 1)]),
    (6, "F6", [(9, 1)]),
    (7, "F7", [(10, 1)]),
    (8, "F8", [(11, 1)]),
    (9, "F9", [(12, 1)]),
    (10, "F10", [(13, 1)]),
    (11, "F11", [(14, 1)]),
    (12, "F12", [(15, 1)]),
    (13, "Home", [(16, 1)]),
    (14, "End", [(17, 1)]),
    (15, "Del", [(18, 1)]),
    # Row 2: ~ 1..0 - = Backspace + Media Mute
    (20, "`", [(3, 2)]),
    (21, "1", [(4, 2)]),
    (22, "2", [(5, 2)]),
    (23, "3", [(6, 2)]),
    (24, "4", [(7, 2)]),
    (25, "5", [(8, 2)]),
    (26, "6", [(9, 2)]),
    (27, "7", [(10, 2)]),
    (28, "8", [(11, 2)]),
    (29, "9", [(12, 2)]),
    (30, "0", [(13, 2)]),
    (31, "-", [(14, 2)]),
    (32, "=", [(15, 2)]),
    (34, "Bksp", [(16, 2), (17, 2), (18, 2)]),
    (19, "Mute", [(19, 2)]),
    # Row 3: Tab Q..P [ ] \ + Vol+
    (40, "Tab", [(3, 3)]),
    (42, "Q", [(4, 3)]),
    (43, "W", [(5, 3)]),
    (44, "E", [(6, 3)]),
    (45, "R", [(7, 3)]),
    (46, "T", [(8, 3)]),
    (47, "Y", [(9, 3)]),
    (48, "U", [(10, 3)]),
    (49, "I", [(11, 3)]),
    (50, "O", [(12, 3)]),
    (51, "P", [(13, 3)]),
    (52, "[", [(14, 3)]),
    (53, "]", [(15, 3)]),
    (54, "\\", [(16, 3)]),
    (55, "\\", [(16, 3), (17, 3), (18, 3)]),
    (16, "Vol+", [(19, 3)]),
    # Row 4: Caps A..L ; ' Enter + Vol-
    (60, "Caps", [(3, 4)]),
    (62, "A", [(4, 4)]),
    (63, "S", [(5, 4)]),
    (64, "D", [(6, 4)]),
    (65, "F", [(7, 4)]),
    (66, "G", [(8, 4)]),
    (67, "H", [(9, 4)]),
    (68, "J", [(10, 4)]),
    (69, "K", [(11, 4)]),
    (70, "L", [(12, 4)]),
    (71, ";", [(13, 4)]),
    (72, "'", [(14, 4)]),
    (74, "Ent", [(15, 4), (16, 4), (17, 4), (18, 4)]),
    (18, "Vol-", [(19, 4)]),
    # Row 5: LShift Z..M , . / RShift Up + Mic
    (80, "Shft", [(3, 5), (4, 5)]),
    (81, "Shft", [(4, 5)]),
    (83, "Z", [(5, 5)]),
    (84, "X", [(6, 5)]),
    (85, "C", [(7, 5)]),
    (86, "V", [(8, 5)]),
    (87, "B", [(9, 5)]),
    (88, "N", [(10, 5)]),
    (89, "M", [(11, 5)]),
    (90, ",", [(12, 5)]),
    (91, ".", [(13, 5)]),
    (92, "/", [(14, 5)]),
    (94, "Shft", [(15, 5), (16, 5)]),
    (114, "Up", [(17, 5)]),
    (17, "Mic", [(19, 5)]),
    # Row 6: Ctrl Fn Win Alt Space RAlt Menu RCtrl Left Down Right
    (100, "Ctrl", [(3, 6)]),
    (101, "Fn", [(4, 6)]),
    (102, "Win", [(5, 6)]),
    (104, "Alt", [(6, 6)]),
    (106, "Spc", [(7, 6), (8, 6)]),
    (107, "Spc", [(9, 6), (10, 6)]),
    (111, "RAlt", [(12, 6)]),
    (109, "Menu", [(13, 6)]),
    (112, "RCtl", [(14, 6), (15, 6)]),
    (133, "Left", [(16, 6)]),
    (134, "Down", [(17, 6)]),
    (135, "Rght", [(18, 6)]),
]


@dataclass
class LedInfo:
    """Represents a single addressable RGB LED and its normalized screen sample point."""
    dev_idx: int
    light_idx: int
    hardware_id: int
    name: str
    device_kind: str  # "keyboard" or "chassis"
    u: float          # Normalized horizontal coordinate [0.0 .. 1.0]
    v: float          # Normalized vertical coordinate [0.0 .. 1.0]
    grid_cells: List[Tuple[int, int]]


# ---------------------------------------------------------------------------
# Pure-Python Win32 HID structures & bindings (zero external dependencies)
# ---------------------------------------------------------------------------
class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wt.DWORD),
        ("Data2", wt.WORD),
        ("Data3", wt.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("InterfaceClassGuid", _GUID),
        ("Flags", wt.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


class _HIDD_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("Size", wt.ULONG),
        ("VendorID", wt.USHORT),
        ("ProductID", wt.USHORT),
        ("VersionNumber", wt.USHORT),
    ]


class _HIDP_CAPS(ctypes.Structure):
    _fields_ = [
        ("Usage", wt.USHORT),
        ("UsagePage", wt.USHORT),
        ("InputReportByteLength", wt.USHORT),
        ("OutputReportByteLength", wt.USHORT),
        ("FeatureReportByteLength", wt.USHORT),
        ("Reserved", wt.USHORT * 17),
        ("NumberLinkCollectionNodes", wt.USHORT),
        ("NumberInputButtonCaps", wt.USHORT),
        ("NumberInputValueCaps", wt.USHORT),
        ("NumberInputDataIndices", wt.USHORT),
        ("NumberOutputButtonCaps", wt.USHORT),
        ("NumberOutputValueCaps", wt.USHORT),
        ("NumberOutputDataIndices", wt.USHORT),
        ("NumberFeatureButtonCaps", wt.USHORT),
        ("NumberFeatureValueCaps", wt.USHORT),
        ("NumberFeatureDataIndices", wt.USHORT),
    ]


class _LFX_COLOR(ctypes.Structure):
    _fields_ = [
        ("red", ctypes.c_ubyte),
        ("green", ctypes.c_ubyte),
        ("blue", ctypes.c_ubyte),
        ("brightness", ctypes.c_ubyte),
    ]


_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_GENERIC_READ_WRITE = 0xC0000000
_FILE_SHARE_RW = 0x00000003
_OPEN_EXISTING = 3
_DIGCF_PRESENT_INTERFACE = 0x00000012


def _setup_win32_hid():
    setupapi = ctypes.windll.setupapi
    hid = ctypes.windll.hid
    k32 = ctypes.windll.kernel32

    hid.HidD_GetHidGuid.argtypes = [ctypes.POINTER(_GUID)]
    hid.HidD_GetHidGuid.restype = None

    hid.HidD_GetAttributes.argtypes = [wt.HANDLE, ctypes.POINTER(_HIDD_ATTRIBUTES)]
    hid.HidD_GetAttributes.restype = wt.BOOLEAN

    hid.HidD_GetPreparsedData.argtypes = [wt.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
    hid.HidD_GetPreparsedData.restype = wt.BOOLEAN

    hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
    hid.HidD_FreePreparsedData.restype = wt.BOOLEAN

    hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(_HIDP_CAPS)]
    hid.HidP_GetCaps.restype = ctypes.c_long

    hid.HidD_SetOutputReport.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.ULONG]
    hid.HidD_SetOutputReport.restype = wt.BOOLEAN

    hid.HidD_SetFeature.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.ULONG]
    hid.HidD_SetFeature.restype = wt.BOOLEAN

    hid.HidD_GetFeature.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.ULONG]
    hid.HidD_GetFeature.restype = wt.BOOLEAN

    setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(_GUID), wt.LPCWSTR, wt.HWND, wt.DWORD]
    setupapi.SetupDiGetClassDevsW.restype = wt.HANDLE

    setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
        wt.HANDLE,
        ctypes.c_void_p,
        ctypes.POINTER(_GUID),
        wt.DWORD,
        ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA),
    ]
    setupapi.SetupDiEnumDeviceInterfaces.restype = wt.BOOL

    setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        wt.HANDLE,
        ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA),
        ctypes.c_void_p,
        wt.DWORD,
        ctypes.POINTER(wt.DWORD),
        ctypes.c_void_p,
    ]
    setupapi.SetupDiGetDeviceInterfaceDetailW.restype = wt.BOOL

    setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wt.HANDLE]
    setupapi.SetupDiDestroyDeviceInfoList.restype = wt.BOOL

    k32.CreateFileW.argtypes = [
        wt.LPCWSTR,
        wt.DWORD,
        wt.DWORD,
        ctypes.c_void_p,
        wt.DWORD,
        wt.DWORD,
        wt.HANDLE,
    ]
    k32.CreateFileW.restype = wt.HANDLE

    k32.CloseHandle.argtypes = [wt.HANDLE]
    k32.CloseHandle.restype = wt.BOOL

    return setupapi, hid, k32


class _NativeHIDDevice:
    """Direct USB HID handle for either Alienware AW-ELC (APIv4) or Darfon Keyboard (APIv5)."""

    def __init__(
        self,
        handle: int,
        vid: int,
        pid: int,
        api_version: int,
        report_len: int,
        hid_dll,
        k32_dll,
        name: str,
    ) -> None:
        self.handle = handle
        self.vid = vid
        self.pid = pid
        self.api_version = api_version  # 4 = AW-ELC (Out=34), 5 = Darfon KB (Feat=64)
        self.report_len = report_len
        self._hid = hid_dll
        self._k32 = k32_dll
        self.name = name
        self._closed = False

    def _send(self, payload: bytes) -> bool:
        if self._closed or not self.handle:
            return False
        buf = (ctypes.c_ubyte * self.report_len)()
        n = min(len(payload), self.report_len)
        for i in range(n):
            buf[i] = payload[i]
        if self.api_version == 4:
            return bool(self._hid.HidD_SetOutputReport(self.handle, buf, self.report_len))
        return bool(self._hid.HidD_SetFeature(self.handle, buf, self.report_len))

    def _get_v5_status(self) -> None:
        if self._closed or not self.handle or self.api_version != 5:
            return
        buf = (ctypes.c_ubyte * self.report_len)()
        buf[0] = 0xCC
        buf[1] = 0x93
        self._hid.HidD_SetFeature(self.handle, buf, self.report_len)
        self._hid.HidD_GetFeature(self.handle, buf, self.report_len)

    def init_hardware(self, light_ids: List[int]) -> None:
        """Set full hardware brightness so per-LED RGB colors render at full dynamic range."""
        if self.api_version == 4:
            # COMMV4_turnOn: [0x00, 0x03, 0x26, 0x64 - bright(=0 for 100%), 0x00, count, ids...]
            chunk = light_ids[:28]
            pkt = bytearray(self.report_len)
            pkt[0] = 0x00
            pkt[1] = 0x03
            pkt[2] = 0x26
            pkt[3] = 0x00  # 0x64 - 0x64 = 0 => 100% brightness on APIv4
            pkt[4] = 0x00
            pkt[5] = len(chunk)
            for i, lid in enumerate(chunk):
                pkt[6 + i] = lid & 0xFF
            self._send(bytes(pkt))
        elif self.api_version == 5:
            # Reset + COMMV5_turnOnSet: [0xCC, 0x83, 0x38, 0x9C, 0xFF]
            self._send(bytes([0xCC, 0x94]))
            self._get_v5_status()
            self._send(bytes([0xCC, 0x83, 0x38, 0x9C, 0xFF]))

    def write_frame(self, updates: List[Tuple[int, int, int, int]]) -> None:
        """
        Push a batch of (hardware_id, r, g, b) updates in one atomic hardware commit.
        """
        if not updates or self._closed:
            return

        if self.api_version == 4:
            # APIv4: Reset (remove + start new), group identical colors into COMMV4_setOneColor, then commit (finish & play)
            self._send(bytes([0x00, 0x03, 0x21, 0x00, 0x04, 0xFF, 0xFF]))
            self._send(bytes([0x00, 0x03, 0x21, 0x00, 0x01, 0xFF, 0xFF]))

            # Group lights sharing the exact same RGB to minimize HID packet count
            by_rgb: Dict[Tuple[int, int, int], List[int]] = {}
            for lid, r, g, b in updates:
                by_rgb.setdefault((r, g, b), []).append(lid)

            for (r, g, b), lids in by_rgb.items():
                for start in range(0, len(lids), 26):
                    chunk = lids[start : start + 26]
                    pkt = bytearray(self.report_len)
                    pkt[0] = 0x00
                    pkt[1] = 0x03
                    pkt[2] = 0x27
                    pkt[3] = r & 0xFF
                    pkt[4] = g & 0xFF
                    pkt[5] = b & 0xFF
                    pkt[6] = 0x00
                    pkt[7] = len(chunk)
                    for i, lid in enumerate(chunk):
                        pkt[8 + i] = lid & 0xFF
                    self._send(bytes(pkt))

            # Commit & play
            self._send(bytes([0x00, 0x03, 0x21, 0x00, 0x03, 0xFF, 0xFF]))

        elif self.api_version == 5:
            # APIv5: Reset, pack 15 LEDs per 64-byte COMMV5_colorSet, then loop + update
            self._send(bytes([0xCC, 0x94]))
            self._get_v5_status()

            # 15 entries per 64-byte report (offsets 4, 8, ..., 60)
            for start in range(0, len(updates), 15):
                chunk = updates[start : start + 15]
                pkt = bytearray(self.report_len)
                pkt[0] = 0xCC
                pkt[1] = 0x8C
                pkt[2] = 0x02
                pkt[3] = 0x00
                pos = 4
                for lid, r, g, b in chunk:
                    pkt[pos] = (lid + 1) & 0xFF
                    pkt[pos + 1] = r & 0xFF
                    pkt[pos + 2] = g & 0xFF
                    pkt[pos + 3] = b & 0xFF
                    pos += 4
                self._send(bytes(pkt))

            self._send(bytes([0xCC, 0x8C, 0x13]))
            self._send(bytes([0xCC, 0x8B, 0x01, 0xFF]))

    def close(self) -> None:
        if not self._closed and self.handle:
            try:
                self._k32.CloseHandle(self.handle)
            except Exception:
                pass
            self.handle = 0
            self._closed = True


def _discover_native_hid_devices() -> List[_NativeHIDDevice]:
    """Enumerate and open Alienware AW-ELC (APIv4) and Darfon Keyboard (APIv5) HID interfaces."""
    found: List[_NativeHIDDevice] = []
    seen_roles = set()
    try:
        setupapi, hid, k32 = _setup_win32_hid()
        hid_guid = _GUID()
        hid.HidD_GetHidGuid(ctypes.byref(hid_guid))
        dev_info = setupapi.SetupDiGetClassDevsW(
            ctypes.byref(hid_guid), None, None, _DIGCF_PRESENT_INTERFACE
        )
        if not dev_info or dev_info == _INVALID_HANDLE_VALUE:
            return found

        idx = 0
        try:
            while True:
                if_data = _SP_DEVICE_INTERFACE_DATA()
                if_data.cbSize = ctypes.sizeof(if_data)
                if not setupapi.SetupDiEnumDeviceInterfaces(
                    dev_info, None, ctypes.byref(hid_guid), idx, ctypes.byref(if_data)
                ):
                    break
                idx += 1

                req = wt.DWORD(0)
                setupapi.SetupDiGetDeviceInterfaceDetailW(
                    dev_info, ctypes.byref(if_data), None, 0, ctypes.byref(req), None
                )
                if req.value == 0:
                    continue

                buf = ctypes.create_string_buffer(req.value)
                # cbSize of SP_DEVICE_INTERFACE_DETAIL_DATA_W is 8 on 64-bit Windows, 6 on 32-bit
                cb_size = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
                ctypes.cast(buf, ctypes.POINTER(wt.DWORD))[0] = cb_size
                if not setupapi.SetupDiGetDeviceInterfaceDetailW(
                    dev_info, ctypes.byref(if_data), buf, req.value, None, None
                ):
                    continue

                path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
                pl = path.lower()
                if "vid_187c" not in pl and "vid_0d62" not in pl:
                    continue

                h = k32.CreateFileW(
                    path, _GENERIC_READ_WRITE, _FILE_SHARE_RW, None, _OPEN_EXISTING, 0, None
                )
                if not h or h == _INVALID_HANDLE_VALUE:
                    continue

                attrs = _HIDD_ATTRIBUTES()
                attrs.Size = ctypes.sizeof(attrs)
                if not hid.HidD_GetAttributes(h, ctypes.byref(attrs)):
                    k32.CloseHandle(h)
                    continue

                pp = ctypes.c_void_p()
                caps = _HIDP_CAPS()
                if not hid.HidD_GetPreparsedData(h, ctypes.byref(pp)):
                    k32.CloseHandle(h)
                    continue
                hid.HidP_GetCaps(pp, ctypes.byref(caps))
                hid.HidD_FreePreparsedData(pp)

                # Match Alienware AW-ELC APIv4 (VID 0x187C, Out=34)
                if (
                    attrs.VendorID == 0x187C
                    and caps.OutputReportByteLength == 34
                    and "chassis" not in seen_roles
                ):
                    seen_roles.add("chassis")
                    found.append(
                        _NativeHIDDevice(
                            handle=h,
                            vid=attrs.VendorID,
                            pid=attrs.ProductID,
                            api_version=4,
                            report_len=34,
                            hid_dll=hid,
                            k32_dll=k32,
                            name=f"Alienware AW-ELC (HID {attrs.VendorID:04X}:{attrs.ProductID:04X})",
                        )
                    )
                # Match Darfon Per-Key Keyboard APIv5 (VID 0x0D62, UsagePage 0xFF89, Feat=64)
                elif (
                    attrs.VendorID == 0x0D62
                    and caps.FeatureReportByteLength == 64
                    and "keyboard" not in seen_roles
                ):
                    seen_roles.add("keyboard")
                    found.append(
                        _NativeHIDDevice(
                            handle=h,
                            vid=attrs.VendorID,
                            pid=attrs.ProductID,
                            api_version=5,
                            report_len=64,
                            hid_dll=hid,
                            k32_dll=k32,
                            name=f"Alienware Per-Key Keyboard (HID {attrs.VendorID:04X}:{attrs.ProductID:04X})",
                        )
                    )
                else:
                    k32.CloseHandle(h)
        finally:
            setupapi.SetupDiDestroyDeviceInfoList(dev_info)
    except Exception:
        pass

    # Deterministic order: chassis (APIv4) first, keyboard (APIv5) second
    found.sort(key=lambda d: d.api_version)
    return found


def find_lightfx_dll(custom_path: Optional[str] = None) -> Optional[Path]:
    """Optional fallback: locate 64-bit LightFX.dll if native HID finds no devices."""
    candidates: List[Path] = []
    if custom_path:
        candidates.append(Path(custom_path))

    local_app = os.environ.get("LOCALAPPDATA", "")
    prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    windir = os.environ.get("WINDIR", r"C:\Windows")

    if local_app:
        candidates.append(Path(local_app) / "AlienFX Tools" / "LightFX" / "x64" / "LightFX.dll")
    candidates.extend([
        Path(prog_files) / "AlienFX Tools" / "LightFX" / "x64" / "LightFX.dll",
        Path(__file__).resolve().parent / "LightFX.dll",
        Path(windir) / "System32" / "LightFX.dll",
    ])

    for path in candidates:
        if path.is_file():
            return path
    return None


def _read_optional_registry_chassis_ids(pid: int) -> List[Tuple[int, str]]:
    """If user mapped custom AW-ELC light IDs in AlienFX_SDK registry, use those; else built-in x16 R2 IDs."""
    items: List[Tuple[int, str]] = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Alienfx_SDK") as root:
            i = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(root, i)
                    i += 1
                except OSError:
                    break
                if sub_name.startswith("Light") and "-" in sub_name:
                    try:
                        dev_part, lid_part = sub_name[5:].split("-", 1)
                        if (int(dev_part) & 0xFFFF) == pid:
                            lid = int(lid_part)
                            lname = ""
                            try:
                                with winreg.OpenKey(root, sub_name) as sub:
                                    lname, _ = winreg.QueryValueEx(sub, "Name")
                            except OSError:
                                pass
                            items.append((lid, str(lname) or f"Chassis #{len(items) + 1}"))
                    except ValueError:
                        continue
    except OSError:
        pass
    return items if items else list(X16_R2_CHASSIS_LEDS)


class LightFXDriver:
    """
    Standalone hardware RGB controller for Alienware x16 R2 (and compatible Alienware laptops).

    Backend priority:
      1. Native Direct USB HID (100% standalone — zero DLLs, zero AWCC, zero registry needed!)
      2. Optional LightFX.dll fallback (for older/other Alienware models)
      3. Preview-only simulation mode (when no hardware is connected)
    """

    def __init__(self, dll_path: Optional[str] = None, simulate: bool = False) -> None:
        self.dll_path = find_lightfx_dll(dll_path)
        self.simulate = simulate
        self.backend = "Simulated"
        self.version = "Simulated"

        self._hid_devices: Dict[int, _NativeHIDDevice] = {}
        self._dll: Optional[ctypes.CDLL] = None
        self._initialized = False

        self.grid_cols = 22
        self.grid_rows = 9
        self.devices: List[Dict[str, object]] = []
        self.leds: List[LedInfo] = []
        self.keyboard_leds: List[LedInfo] = []
        self.chassis_leds: List[LedInfo] = []
        self._led_lookup: Dict[Tuple[int, int], LedInfo] = {}
        self._last_sent: Dict[Tuple[int, int], Tuple[int, int, int, int]] = {}

        # Async USB HID writer thread (keeps UI & capture loop completely non-blocking!)
        self._writer_lock = threading.Lock()
        self._writer_evt = threading.Event()
        self._writer_stop = threading.Event()
        self._pending_updates: Dict[int, Dict[int, Tuple[int, int, int]]] = {}
        self._writer_thread: Optional[threading.Thread] = None

    @property
    def is_connected(self) -> bool:
        return self._initialized and not self.simulate

    def initialize(self) -> bool:
        """Connect to hardware (Native USB HID first, LightFX.dll fallback, else Simulate)."""
        self.devices.clear()
        self.leds.clear()
        self.keyboard_leds.clear()
        self.chassis_leds.clear()
        self._led_lookup.clear()
        self._last_sent.clear()

        if not self.simulate:
            hid_devs = _discover_native_hid_devices()
            if hid_devs:
                self._init_native_hid(hid_devs)
                return True

            if self.dll_path is not None and self._init_lightfx_fallback():
                return True

        # Simulation fallback using embedded x16 R2 layout
        self.simulate = True
        self.backend = "Simulated"
        self.version = "Standalone Preview (No HID Device)"
        self._build_embedded_x16r2_map(has_chassis=True, has_keyboard=True, simulated=True)
        return False

    def _init_native_hid(self, hid_devs: List[_NativeHIDDevice]) -> None:
        self._hid_devices.clear()
        has_chassis = False
        has_keyboard = False

        for d_idx, hdev in enumerate(hid_devs):
            self._hid_devices[d_idx] = hdev
            if hdev.api_version == 4:
                has_chassis = True
                ch_list = _read_optional_registry_chassis_ids(hdev.pid)
                hdev.init_hardware([lid for lid, _ in ch_list])
                self._register_chassis_leds(d_idx, hdev.name, hdev.pid, ch_list)
            elif hdev.api_version == 5:
                has_keyboard = True
                hdev.init_hardware([lid for lid, _, _ in X16_R2_KEYBOARD_LEDS])
                self._register_keyboard_leds(d_idx, hdev.name, hdev.pid, X16_R2_KEYBOARD_LEDS)

        # Start non-blocking async HID writer thread
        self._writer_stop.clear()
        self._writer_evt.clear()
        self._writer_thread = threading.Thread(
            target=self._hid_writer_loop, name="AlienSyncHIDWriter", daemon=True
        )
        self._writer_thread.start()

        self._initialized = True
        self.simulate = False
        self.backend = "Native USB HID"
        parts = []
        if has_keyboard:
            parts.append("KB APIv5")
        if has_chassis:
            parts.append("ELC APIv4")
        self.version = f"Standalone Native HID ({' + '.join(parts)})"

    def _register_chassis_leds(
        self, dev_idx: int, dev_name: str, pid: int, ch_list: List[Tuple[int, str]]
    ) -> None:
        n = len(ch_list)
        self.devices.append({
            "dev_idx": dev_idx,
            "name": dev_name,
            "kind": "chassis",
            "pid": pid,
            "num_lights": n,
        })
        for l_idx, (hw_id, lname) in enumerate(ch_list):
            u = l_idx / max(1, n - 1)
            v = 0.15 if (l_idx % 2 == 0) else 0.85
            led = LedInfo(
                dev_idx=dev_idx,
                light_idx=l_idx,
                hardware_id=hw_id,
                name=lname,
                device_kind="chassis",
                u=u,
                v=v,
                grid_cells=[],
            )
            self.leds.append(led)
            self.chassis_leds.append(led)
            self._led_lookup[(dev_idx, l_idx)] = led

    def _register_keyboard_leds(
        self,
        dev_idx: int,
        dev_name: str,
        pid: int,
        kb_list: List[Tuple[int, str, List[Tuple[int, int]]]],
    ) -> None:
        all_cells = [cell for _, _, cells in kb_list for cell in cells]
        min_c = min(c for c, _ in all_cells)
        max_c = max(c for c, _ in all_cells)
        min_r = min(r for _, r in all_cells)
        max_r = max(r for _, r in all_cells)
        span_c = max(1, max_c - min_c)
        span_r = max(1, max_r - min_r)

        self.devices.append({
            "dev_idx": dev_idx,
            "name": dev_name,
            "kind": "keyboard",
            "pid": pid,
            "num_lights": len(kb_list),
        })
        for l_idx, (hw_id, lname, cells) in enumerate(kb_list):
            avg_c = sum(c for c, _ in cells) / len(cells)
            avg_r = sum(r for _, r in cells) / len(cells)
            u = min(1.0, max(0.0, (avg_c - min_c) / span_c))
            v = min(1.0, max(0.0, (avg_r - min_r) / span_r))
            led = LedInfo(
                dev_idx=dev_idx,
                light_idx=l_idx,
                hardware_id=hw_id,
                name=lname,
                device_kind="keyboard",
                u=u,
                v=v,
                grid_cells=list(cells),
            )
            self.leds.append(led)
            self.keyboard_leds.append(led)
            self._led_lookup[(dev_idx, l_idx)] = led

    def _build_embedded_x16r2_map(
        self, has_chassis: bool, has_keyboard: bool, simulated: bool
    ) -> None:
        d_idx = 0
        if has_chassis:
            self._register_chassis_leds(
                d_idx,
                "Simulated Alienware AW-ELC" if simulated else "Alienware AW-ELC",
                0x0551,
                X16_R2_CHASSIS_LEDS,
            )
            d_idx += 1
        if has_keyboard:
            self._register_keyboard_leds(
                d_idx,
                "Simulated Alienware Keyboard" if simulated else "Alienware Keyboard",
                0x1ABC,
                X16_R2_KEYBOARD_LEDS,
            )

    def _init_lightfx_fallback(self) -> bool:
        """Fallback to LightFX.dll only if no native APIv4/APIv5 HID devices were found."""
        try:
            dll = ctypes.CDLL(str(self.dll_path))
            dll.LFX_Initialize.restype = ctypes.c_uint
            dll.LFX_Release.restype = ctypes.c_uint
            dll.LFX_Update.restype = ctypes.c_uint
            dll.LFX_GetNumDevices.argtypes = [ctypes.POINTER(ctypes.c_uint)]
            dll.LFX_GetNumDevices.restype = ctypes.c_uint
            dll.LFX_GetDeviceDescription.argtypes = [
                ctypes.c_uint, ctypes.c_char_p, ctypes.c_uint, ctypes.POINTER(ctypes.c_ubyte)
            ]
            dll.LFX_GetNumLights.argtypes = [ctypes.c_uint, ctypes.POINTER(ctypes.c_uint)]
            dll.LFX_SetLightColor.argtypes = [
                ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(_LFX_COLOR)
            ]
            if dll.LFX_Initialize() != 0:
                return False

            self._dll = dll
            self._initialized = True
            self.simulate = False
            self.backend = "LightFX.dll"
            self.version = "LightFX.dll Fallback"

            num_devs = ctypes.c_uint(0)
            dll.LFX_GetNumDevices(ctypes.byref(num_devs))
            for d in range(num_devs.value):
                desc = ctypes.create_string_buffer(256)
                dtype = ctypes.c_ubyte(0)
                dll.LFX_GetDeviceDescription(d, desc, 256, ctypes.byref(dtype))
                dname = desc.value.decode("utf-8", "ignore")
                nl = ctypes.c_uint(0)
                dll.LFX_GetNumLights(d, ctypes.byref(nl))
                is_kb = ("keyboard" in dname.lower()) or (dtype.value == 6) or (nl.value > 20)
                if is_kb and nl.value == len(X16_R2_KEYBOARD_LEDS):
                    self._register_keyboard_leds(d, dname, 0x1ABC, X16_R2_KEYBOARD_LEDS)
                elif not is_kb:
                    ch_list = [(i, f"Zone #{i + 1}") for i in range(nl.value)]
                    self._register_chassis_leds(d, dname, 0x0551, ch_list)
                else:
                    # Generic keyboard spread
                    kb_gen = [(i, f"Key {i}", [(3 + (i % 17), 1 + (i // 17) % 6)]) for i in range(nl.value)]
                    self._register_keyboard_leds(d, dname, 0, kb_gen)
            return True
        except Exception:
            return False

    def _hid_writer_loop(self) -> None:
        """Background USB HID transmitter: coalesces latest frame per device for zero-lag updates."""
        while not self._writer_stop.is_set():
            self._writer_evt.wait(timeout=0.1)
            self._writer_evt.clear()
            if self._writer_stop.is_set():
                break

            with self._writer_lock:
                batch = self._pending_updates
                self._pending_updates = {}

            for dev_idx, led_map in batch.items():
                hdev = self._hid_devices.get(dev_idx)
                if hdev is None or not led_map:
                    continue
                updates = [(hw_id, rgb[0], rgb[1], rgb[2]) for hw_id, rgb in led_map.items()]
                try:
                    hdev.write_frame(updates)
                except Exception:
                    pass

    def set_frame(
        self,
        colors: Dict[Tuple[int, int], Tuple[int, int, int]],
        brightness: int = 255,
        force: bool = False,
    ) -> int:
        """
        Push a full RGB frame to hardware, only sending LEDs whose color actually changed.
        Uses perceptual gamma^2 scaling matching LightFX for rich, accurate LED colors.
        """
        br = max(0, min(255, int(brightness)))
        changed = 0

        if not self._initialized:
            return len(colors)

        # Native Direct USB HID path (standalone!)
        if self._hid_devices:
            dev_batches: Dict[int, Dict[int, Tuple[int, int, int]]] = {}
            for key, (r, g, b) in colors.items():
                r_i = max(0, min(255, int(r)))
                g_i = max(0, min(255, int(g)))
                b_i = max(0, min(255, int(b)))
                packed = (r_i, g_i, b_i, br)
                if not force and self._last_sent.get(key) == packed:
                    continue
                self._last_sent[key] = packed
                led = self._led_lookup.get(key)
                if led is None:
                    continue
                # Apply gamma^2 + brightness scaling cleanly (identical to LightFX.dll)
                hr = (r_i * r_i * br) // 65025
                hg = (g_i * g_i * br) // 65025
                hb = (b_i * b_i * br) // 65025
                dev_batches.setdefault(led.dev_idx, {})[led.hardware_id] = (hr, hg, hb)
                changed += 1

            if changed > 0:
                with self._writer_lock:
                    for d_idx, upd in dev_batches.items():
                        self._pending_updates.setdefault(d_idx, {}).update(upd)
                self._writer_evt.set()
            return changed

        # LightFX.dll fallback path
        if self._dll is not None:
            set_fn = self._dll.LFX_SetLightColor
            byref = ctypes.byref
            for key, (r, g, b) in colors.items():
                r_i = max(0, min(255, int(r)))
                g_i = max(0, min(255, int(g)))
                b_i = max(0, min(255, int(b)))
                packed = (r_i, g_i, b_i, br)
                if not force and self._last_sent.get(key) == packed:
                    continue
                self._last_sent[key] = packed
                clr = _LFX_COLOR(r_i, g_i, b_i, br)
                set_fn(key[0], key[1], byref(clr))
                changed += 1
            if changed > 0:
                self._dll.LFX_Update()
        return changed

    def set_solid(self, r: int, g: int, b: int, brightness: int = 255) -> None:
        frame = {(led.dev_idx, led.light_idx): (r, g, b) for led in self.leds}
        self.set_frame(frame, brightness=brightness, force=True)

    def highlight_single_led(
        self,
        dev_idx: int,
        light_idx: int,
        color: Tuple[int, int, int] = (0, 255, 255),
        bg: Tuple[int, int, int] = (12, 12, 18),
        brightness: int = 255,
    ) -> None:
        frame = {
            (led.dev_idx, led.light_idx): (
                color if (led.dev_idx == dev_idx and led.light_idx == light_idx) else bg
            )
            for led in self.leds
        }
        self.set_frame(frame, brightness=brightness, force=True)

    def release(self) -> None:
        """Stop async HID writer thread and close all USB HID / LightFX handles cleanly."""
        self._writer_stop.set()
        self._writer_evt.set()
        if self._writer_thread is not None:
            self._writer_thread.join(timeout=1.5)
            self._writer_thread = None

        for hdev in self._hid_devices.values():
            hdev.close()
        self._hid_devices.clear()

        if self._dll is not None:
            try:
                self._dll.LFX_Release()
            except Exception:
                pass
            self._dll = None

        self._initialized = False
        self._last_sent.clear()
