from __future__ import annotations

import ctypes
from ctypes import wintypes
import threading
from pathlib import Path
from typing import Callable

from version import __version__


user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
shell32 = ctypes.windll.shell32

WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_OPEN_MENU = WM_USER + 21
MF_POPUP = 0x10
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

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
MF_GRAYED = 0x00000001
MF_CHECKED = 0x00000008
MF_UNCHECKED = 0x00000000
TPM_RIGHTBUTTON = 0x0002
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100

CMD_TOGGLE_POPUP = 1001
CMD_MODE_TASKBAR = 1002
CMD_MODE_CARD = 1003
CMD_MODE_COMPACT = 1004
CMD_TOGGLE_TASKBAR_STYLE = 1005
CMD_CYCLE_THEME = 1006
CMD_TOGGLE_TOPMOST = 1007
CMD_TOGGLE_FULLSCREEN_HIDE = 1008
CMD_MOVE_SECONDARY = 1009
CMD_MOVE_PRIMARY = 1010
CMD_REFRESH = 1011
CMD_TEST_NOTIFY = 1012
CMD_TOGGLE_MUTE = 1013
CMD_OPEN_CODEX = 1014
CMD_OPEN_NOTION = 1015
CMD_RECORD_HANDOFF = 1016
CMD_TOGGLE_FOLLOW_GPT = 1017
CMD_TOGGLE_EXIT_WITH_GPT = 1018
CMD_TOGGLE_AUTOSTART = 1019
CMD_OPEN_LOG = 1020
CMD_OPEN_DIR = 1021
CMD_EXIT = 1022
CMD_TOGGLE_TASKBAR_BARS = 1023
CMD_CYCLE_OPACITY = 1024
CMD_MATERIAL = 1030
CMD_MUTE_1H = 1025
CMD_MUTE_RESET = 1026
CMD_TOGGLE_SHOW_AGY = 1027
CMD_CYCLE_AGY_GROUP = 1028
CMD_TOGGLE_AGY_AUTO_CYCLE = 1029

WNDPROC = ctypes.WINFUNCTYPE(wintypes.LPARAM, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", GUID),
        ("hBalloonIcon", wintypes.HICON),
    ]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", POINT),
    ]


user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = wintypes.LPARAM
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.HWND,
    wintypes.HMENU,
    wintypes.HINSTANCE,
    wintypes.LPVOID,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.LoadImageW.restype = wintypes.HANDLE
user32.DestroyIcon.argtypes = [wintypes.HICON]
user32.DestroyIcon.restype = wintypes.BOOL
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = wintypes.ATOM
user32.CreatePopupMenu.restype = wintypes.HMENU
user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR]
user32.AppendMenuW.restype = wintypes.BOOL
user32.TrackPopupMenu.argtypes = [
    wintypes.HMENU,
    wintypes.UINT,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.HWND,
    ctypes.c_void_p,
]
user32.TrackPopupMenu.restype = wintypes.BOOL
user32.DestroyMenu.argtypes = [wintypes.HMENU]
user32.DestroyMenu.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyWindow.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
user32.RegisterWindowMessageW.restype = wintypes.UINT
user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = wintypes.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
user32.PostQuitMessage.argtypes = [ctypes.c_int]
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = wintypes.BOOL


def menu_items(state):
    """Each row is (label, action or submenu, checked). None separates groups."""
    get = state.get
    mode = get("mode","taskbar")
    visible = get("widget_visible",False)
    label = "详情卡片" if mode == "taskbar" else "悬浮窗"
    placement = [
        ("任务栏额度条","mode_taskbar",mode=="taskbar"),
        ("独立悬浮卡片","mode_card",mode=="card"),
        ("精简悬浮窗","mode_compact",mode=="compact"),
        None, ("移到主屏","move_primary",False)]
    if get("has_secondary"):
        placement.append(("移到副屏","move_secondary",False))
    placement += [None, ("悬浮窗置顶","toggle_topmost",get("topmost")),
                  ("全屏时自动隐藏","toggle_fullscreen_hide",get("hide_on_fullscreen"))]
    alpha = get("opacity",0.78)
    opacity = "0" if alpha<=0.68 else ("2" if alpha>=0.86 else "1")
    appearance = [
        ("显示任务栏进度条","toggle_taskbar_bars",get("taskbar_show_bars",True)),
        ("显示任务栏底色","toggle_taskbar_style",get("taskbar_style")=="glass"),
        None,
        ("界面主题", [(name,"theme:"+key,get("theme","auto")==key)
                     for key,name in (("auto","跟随系统"),("light","浅色"),("dark","深色"))],False),
        ("背景效果", [(name,"material:"+key,get("material_label")==name)
                    for key,name in (("classic","经典透明"),("frost","磨砂玻璃"),("liquid","液态玻璃"))],False),
        ("卡片透明度", [(name,"opacity:"+str(i),opacity==str(i))
                     for i,name in enumerate(("轻透","半透","浓霜"))],False)]
    agy = [("同步并显示 AGY 额度","toggle_show_agy",get("show_agy",True))]
    if get("show_agy",True):
        agy += [("切换模型（当前 "+get("agy_group_label","Gemini")+"）","cycle_agy_group",False),
                ("每 10 秒自动切换模型","toggle_agy_auto_cycle",get("agy_auto_cycle"))]
    alerts = [("恢复提醒" if get("muted") else "暂停提醒，直到手动恢复","toggle_mute",False),
              ("静音 1 小时","mute_1h",False),
              ("静音到 GPT 5 小时额度重置","mute_until_reset",False),
              None,("发送测试提醒","test_notify",False)]
    startup = [("开机登录时启动","toggle_autostart",get("autostart")),
               ("跟随 GPT 启动","toggle_follow_gpt",get("follow_gpt")),
               None,("关闭 GPT 时退出额度工具","toggle_exit_with_gpt",get("exit_with_gpt"))]
    tools = [("打开 Codex","open_codex",False),("打开 Antigravity","open_antigravity",False),
             None,("打开 Notion 交接页","open_notion",False),("记录交接到 Notion","record_handoff",False),
             None,("查看运行日志","open_log",False),("打开程序文件夹","open_dir",False)]
    ver = str(get("version") or __version__).lstrip("v")
    about = [("版本详情与使用说明","show_about",False),
             ("检查更新","check_update",False),
             *([("立即更新","install_update",False),
                ("自动安装更新","toggle_auto_install_update",get("auto_install_update"))]
               if get("portable_update") else []),
             ("近期更新记录","show_changelog",False),
             ("运行并打开自检报告","open_diagnostics",False),
             None,("打开 GitHub 发布页","open_releases",False)]
    return [(("收起" if visible else "显示")+label,"toggle_popup",False),
            ("立即刷新额度","refresh",False),None,
            ("显示方式与位置",placement,False),("外观",appearance,False),("AGY 模型",agy,False),
            ("提醒（已静音）" if get("muted") else "提醒",alerts,False),
            ("启动与退出",startup,False),("工具与交接",tools,False),None,
            (f"关于与版本（v{ver}）",about,False),
            ("退出额度工具","exit",False)]


def fill_menu(menu, items, actions):
    for row in items:
        if row is None:
            user32.AppendMenuW(menu,MF_SEPARATOR,0,None)
            continue
        label, action, checked = row
        if isinstance(action,list):
            child = user32.CreatePopupMenu()
            if not child:
                continue
            if not user32.AppendMenuW(menu,MF_POPUP,child,label):
                user32.DestroyMenu(child)
                continue
            fill_menu(child,action,actions)
        else:
            key = 2000 + len(actions)
            actions[key] = action
            user32.AppendMenuW(menu,MF_CHECKED if checked else MF_STRING,key,label)


class SystemTrayIcon:
    def __init__(
        self,
        icon_path: Path,
        tooltip: str,
        on_action: Callable[[str], None],
        get_menu_state: Callable[[], dict[str, object]],
        app_title: str = "GPT/AGY额度",
    ) -> None:
        self._icon_path = Path(icon_path)
        self._tooltip = tooltip[:127]
        self._on_action = on_action
        self._get_menu_state = get_menu_state
        self._app_title = app_title
        self._hwnd: int | None = None
        self._hicon: int | None = None
        self.menu_open = False
        self._added = False
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._wndproc_ref = WNDPROC(self._wnd_proc)
        self._taskbar_created_msg = user32.RegisterWindowMessageW("TaskbarCreated")
        self._lock = threading.Lock()
        self._class_name = "GPTQuotaReminderTrayWnd"

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run_loop, name="TrayThread", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=5.0)

    def stop(self) -> None:
        hwnd = self._hwnd
        if hwnd:
            user32.PostMessageW(hwnd, WM_DESTROY, 0, 0)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def update(self, icon_path: Path, tooltip: str) -> None:
        with self._lock:
            self._icon_path = Path(icon_path)
            self._tooltip = tooltip[:127]
            if not self._hwnd:
                return
            new_hicon = self._load_hicon(self._icon_path)
            old_hicon = self._hicon
            if new_hicon:
                self._hicon = new_hicon
            nid = self._make_nid()
            nid.uFlags = NIF_TIP | (NIF_ICON if self._hicon else 0)
            ok = shell32.Shell_NotifyIconW(NIM_MODIFY if self._added else NIM_ADD, ctypes.byref(nid))
            if ok:
                self._added = True
            if old_hicon and new_hicon and old_hicon != new_hicon:
                user32.DestroyIcon(old_hicon)

    def _load_hicon(self, path: Path) -> int | None:
        if not path.exists():
            return None
        handle = user32.LoadImageW(None, str(path.resolve()), IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
        return int(handle) if handle else None

    def _make_nid(self) -> NOTIFYICONDATAW:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self._hicon
        nid.szTip = self._tooltip[:127]
        return nid

    def _add_icon(self) -> None:
        with self._lock:
            if not self._hwnd:
                return
            if not self._hicon:
                self._hicon = self._load_hicon(self._icon_path)
            nid = self._make_nid()
            if shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
                self._added = True

    def _remove_icon(self) -> None:
        with self._lock:
            if self._added and self._hwnd:
                nid = NOTIFYICONDATAW()
                nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
                nid.hWnd = self._hwnd
                nid.uID = 1
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                self._added = False
            if self._hicon:
                user32.DestroyIcon(self._hicon)
                self._hicon = None

    def request_menu(self):
        if self._hwnd:
            user32.PostMessageW(self._hwnd,WM_OPEN_MENU,0,0)

    def _show_menu(self, hwnd: int) -> None:
        state = self._get_menu_state()
        menu = user32.CreatePopupMenu()
        if not menu:
            return
        try:
            actions = {}
            fill_menu(menu,menu_items(state),actions)
            pt = POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)
            cmd = user32.TrackPopupMenu(
                menu,
                TPM_RIGHTBUTTON | TPM_NONOTIFY | TPM_RETURNCMD,
                pt.x,
                pt.y,
                0,
                hwnd,
                None,
            )
            user32.PostMessageW(hwnd, 0, 0, 0)
            if cmd in actions:
                self._on_action(actions[cmd])
        finally:
            user32.DestroyMenu(menu)

    def _dispatch_cmd(self, cmd: int) -> None:
        mapping = {
            CMD_TOGGLE_POPUP: "toggle_popup",
            CMD_MODE_TASKBAR: "mode_taskbar",
            CMD_MODE_CARD: "mode_card",
            CMD_MODE_COMPACT: "mode_compact",
            CMD_TOGGLE_TASKBAR_STYLE: "toggle_taskbar_style",
            CMD_CYCLE_THEME: "cycle_theme",
            CMD_TOGGLE_TOPMOST: "toggle_topmost",
            CMD_TOGGLE_FULLSCREEN_HIDE: "toggle_fullscreen_hide",
            CMD_MOVE_SECONDARY: "move_secondary",
            CMD_MOVE_PRIMARY: "move_primary",
            CMD_REFRESH: "refresh",
            CMD_TEST_NOTIFY: "test_notify",
            CMD_TOGGLE_MUTE: "toggle_mute",
            CMD_OPEN_CODEX: "open_codex",
            CMD_OPEN_NOTION: "open_notion",
            CMD_RECORD_HANDOFF: "record_handoff",
            CMD_TOGGLE_FOLLOW_GPT: "toggle_follow_gpt",
            CMD_TOGGLE_EXIT_WITH_GPT: "toggle_exit_with_gpt",
            CMD_TOGGLE_AUTOSTART: "toggle_autostart",
            CMD_OPEN_LOG: "open_log",
            CMD_OPEN_DIR: "open_dir",
            CMD_EXIT: "exit",
            CMD_TOGGLE_TASKBAR_BARS: "toggle_taskbar_bars",
            CMD_MATERIAL: "cycle_material",
            CMD_CYCLE_OPACITY: "cycle_opacity",
            CMD_MUTE_1H: "mute_1h",
            CMD_MUTE_RESET: "mute_until_reset",
            CMD_TOGGLE_SHOW_AGY: "toggle_show_agy",
            CMD_CYCLE_AGY_GROUP: "cycle_agy_group",
            CMD_TOGGLE_AGY_AUTO_CYCLE: "toggle_agy_auto_cycle",
        }
        action = mapping.get(cmd)
        if action:
            self._on_action(action)

    def _wnd_proc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        try:
            if msg == self._taskbar_created_msg:
                self._added = False
                self._add_icon()
                self._on_action("taskbar_recreated")
                return 0
            if msg == WM_TRAYICON:
                ev = lparam & 0xFFFF
                if ev in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self._on_action("toggle_popup")
                    return 0
                if ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self.request_menu()
                    return 0
            if msg == WM_COMMAND:
                self._dispatch_cmd(wparam & 0xFFFF)
                return 0
            if msg == WM_DESTROY:
                self._remove_icon()
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            return 0
        return int(user32.DefWindowProcW(hwnd, msg, wparam, lparam))

    def _run_loop(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = self._class_name
        user32.RegisterClassExW(ctypes.byref(wc))

        hwnd = user32.CreateWindowExW(
            0,
            self._class_name,
            self._class_name,
            0,
            0,
            0,
            0,
            0,
            None,
            None,
            hinst,
            None,
        )
        self._hwnd = int(hwnd) if hwnd else None
        if self._hwnd:
            self._add_icon()
        self._ready.set()
        if not self._hwnd:
            return

        msg = MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_OPEN_MENU:
                self.menu_open = True
                try:
                    self._show_menu(hwnd)
                finally:
                    self.menu_open = False
                continue
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        self._hwnd = None
