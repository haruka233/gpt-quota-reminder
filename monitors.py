from __future__ import annotations

import ctypes
import time
import winreg
from ctypes import wintypes
from dataclasses import dataclass


_theme_cache: tuple[float, bool] = (0.0, False)


MONITORINFOF_PRIMARY = 0x00000001
MONITOR_DEFAULTTONEAREST = 2
MDT_EFFECTIVE_DPI = 0
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
HWND_TOPMOST = -1

IGNORED_FULLSCREEN_CLASSES = {
    "progman",
    "workerw",
    "shell_traywnd",
    "shell_secondarytraywnd",
    "windows.ui.core.corewindow",
    "applicationframewindow",
}


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
    ]


@dataclass(frozen=True)
class MonitorInfo:
    left: int
    top: int
    right: int
    bottom: int
    work_left: int
    work_top: int
    work_right: int
    work_bottom: int
    is_primary: bool

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    @property
    def work_width(self) -> int:
        return self.work_right - self.work_left

    @property
    def work_height(self) -> int:
        return self.work_bottom - self.work_top

    def contains_point(self, x: int, y: int) -> bool:
        return self.left <= x < self.right and self.top <= y < self.bottom


MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(RECT), wintypes.LPARAM)

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_shcore = ctypes.WinDLL("shcore", use_last_error=True)

_user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.POINTER(RECT), MONITORENUMPROC, wintypes.LPARAM]
_user32.EnumDisplayMonitors.restype = wintypes.BOOL
_user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
_user32.GetMonitorInfoW.restype = wintypes.BOOL
_user32.MonitorFromPoint.argtypes = [POINT, wintypes.DWORD]
_user32.MonitorFromPoint.restype = wintypes.HMONITOR
_user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
_user32.MonitorFromWindow.restype = wintypes.HMONITOR
_user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
_user32.FindWindowExW.restype = wintypes.HWND
_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
_user32.GetWindowRect.restype = wintypes.BOOL
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetClassNameW.restype = ctypes.c_int
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.IsWindowVisible.restype = wintypes.BOOL
_user32.SetWindowPos.argtypes = [
    wintypes.HWND,
    wintypes.HWND,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.UINT,
]
_user32.SetWindowPos.restype = wintypes.BOOL
_shcore.GetDpiForMonitor.argtypes = [wintypes.HMONITOR, ctypes.c_int, ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]
_shcore.GetDpiForMonitor.restype = ctypes.c_long


def list_monitors() -> list[MonitorInfo]:
    monitors: list[MonitorInfo] = []

    def _cb(hmon: int, _hdc: int, _rect: object, _lparam: int) -> bool:
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if _user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcMonitor
            w = info.rcWork
            monitors.append(
                MonitorInfo(
                    left=int(r.left),
                    top=int(r.top),
                    right=int(r.right),
                    bottom=int(r.bottom),
                    work_left=int(w.left),
                    work_top=int(w.top),
                    work_right=int(w.right),
                    work_bottom=int(w.bottom),
                    is_primary=bool(info.dwFlags & MONITORINFOF_PRIMARY),
                )
            )
        return True

    _user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(_cb), 0)
    return monitors


def get_primary_monitor(monitors: list[MonitorInfo] | None = None) -> MonitorInfo | None:
    mons = monitors if monitors is not None else list_monitors()
    for m in mons:
        if m.is_primary:
            return m
    return mons[0] if mons else None


def get_secondary_monitor(monitors: list[MonitorInfo] | None = None) -> MonitorInfo | None:
    mons = monitors if monitors is not None else list_monitors()
    for m in mons:
        if not m.is_primary:
            return m
    return None


def get_preferred_monitor(preferred: str = "secondary", monitors: list[MonitorInfo] | None = None) -> MonitorInfo | None:
    mons = monitors if monitors is not None else list_monitors()
    if preferred == "secondary":
        sec = get_secondary_monitor(mons)
        if sec is not None:
            return sec
    return get_primary_monitor(mons)


def find_monitor_for_rect(x: int, y: int, w: int, h: int, monitors: list[MonitorInfo] | None = None) -> MonitorInfo | None:
    mons = monitors if monitors is not None else list_monitors()
    cx = x + w // 2
    cy = y + h // 2
    for m in mons:
        if m.contains_point(cx, cy):
            return m
    for m in mons:
        if m.contains_point(x, y):
            return m
    return None


def get_dpi_for_monitor(mon: MonitorInfo) -> int:
    pt = POINT(mon.left + max(1, mon.width // 2), mon.top + max(1, mon.height // 2))
    hmon = _user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
    if not hmon:
        return 96
    dx = ctypes.c_uint(96)
    dy = ctypes.c_uint(96)
    hr = _shcore.GetDpiForMonitor(hmon, MDT_EFFECTIVE_DPI, ctypes.byref(dx), ctypes.byref(dy))
    if hr == 0 and 72 <= dx.value <= 384:
        return int(dx.value)
    return 96


def clamp_to_monitor(x: int, y: int, w: int, h: int, mon: MonitorInfo) -> tuple[int, int]:
    max_x = max(mon.work_left, mon.work_right - w)
    max_y = max(mon.work_top, mon.work_bottom - h)
    nx = max(mon.work_left, min(max_x, int(x)))
    ny = max(mon.work_top, min(max_y, int(y)))
    return nx, ny


def bottom_right_on_monitor(mon: MonitorInfo, w: int, h: int, margin_x: int = 24, margin_y: int = 24) -> tuple[int, int]:
    x = mon.work_right - w - margin_x
    y = mon.work_bottom - h - margin_y
    return clamp_to_monitor(x, y, w, h, mon)


def get_taskbar_rect_for_monitor(mon: MonitorInfo) -> tuple[int, int, int, int] | None:
    """Return (left, top, right, bottom) of Shell_TrayWnd / Shell_SecondaryTrayWnd on mon."""
    classes = ("Shell_TrayWnd",) if mon.is_primary else ("Shell_SecondaryTrayWnd", "Shell_TrayWnd")
    for cls in classes:
        hwnd = _user32.FindWindowExW(None, None, cls, None)
        while hwnd:
            r = RECT()
            if _user32.GetWindowRect(hwnd, ctypes.byref(r)):
                cx = (r.left + r.right) // 2
                cy = (r.top + r.bottom) // 2
                if mon.contains_point(cx, cy) and (r.right - r.left) >= 200 and (r.bottom - r.top) >= 24:
                    return int(r.left), int(r.top), int(r.right), int(r.bottom)
            hwnd = _user32.FindWindowExW(None, hwnd, cls, None)
    # Fallback when taskbar rect isn't reported separately
    if mon.work_bottom < mon.bottom:
        return mon.left, mon.work_bottom, mon.right, mon.bottom
    return None


def is_system_light_taskbar(cache_ttl: float = 5.0) -> bool:
    global _theme_cache
    now = time.monotonic()
    if now - _theme_cache[0] < cache_ttl and _theme_cache[0] > 0.0:
        return _theme_cache[1]
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "SystemUsesLightTheme")
            res = bool(val)
    except OSError:
        res = False
    _theme_cache = (now, res)
    return res


def is_fullscreen_active_on_monitor(mon: MonitorInfo, own_pid: int | None = None) -> bool:
    """Return True if a foreign foreground window covers almost all of `mon`."""
    fg = _user32.GetForegroundWindow()
    if not fg or not _user32.IsWindowVisible(fg):
        return False
    if own_pid is not None:
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
        if pid.value == own_pid:
            return False
    buf = ctypes.create_unicode_buffer(128)
    _user32.GetClassNameW(fg, buf, 128)
    if buf.value.strip().lower() in IGNORED_FULLSCREEN_CLASSES:
        return False
    r = RECT()
    if not _user32.GetWindowRect(fg, ctypes.byref(r)):
        return False
    cx = (r.left + r.right) // 2
    cy = (r.top + r.bottom) // 2
    if not mon.contains_point(cx, cy):
        return False
    tol = 4
    return (
        r.left <= mon.left + tol
        and r.top <= mon.top + tol
        and r.right >= mon.right - tol
        and r.bottom >= mon.bottom - tol
    )


def keep_window_topmost_noactivate(hwnd: int) -> None:
    if hwnd:
        _user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
