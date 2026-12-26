"""Optional one-time acceptance using only existing official queries."""
import ctypes as c
import json
import os
from pathlib import Path
import threading
import time
from process_watch import list_running_process_names

CLIENTS = {"antigravity.exe", "chatgpt.exe", "codex.exe", "antigravity insiders.exe"}
_lock = threading.Lock()
_state = None
_path = None

def boot_session():
    # SYSTEM_BOOT_ENVIRONMENT_INFORMATION starts with the per-boot GUID.
    buf = c.create_string_buffer(64)
    if c.windll.ntdll.NtQuerySystemInformation(90,buf,len(buf),None) != 0:
        return None
    return buf.raw[:16].hex()

def boot_time():
    # Wall-clock boot estimate, also works on machines with a stable boot GUID.
    uptime = c.windll.kernel32.GetTickCount64
    uptime.restype = c.c_ulonglong
    return time.time() - uptime()/1000.0


def rebooted(state):
    guid = boot_session()
    if guid and guid != state.get("初始开机标识"):
        return True
    prepared = state.get("准备时间戳")
    if prepared is None:
        prepared = time.mktime(time.strptime(state["准备时间"],"%Y-%m-%d %H:%M:%S"))
    return boot_time() > prepared + 5


def stamp():
    return time.strftime("%Y-%m-%d %H:%M:%S")

def write_report():
    tmp = _path.with_suffix(".tmp")
    tmp.write_text(json.dumps(_state,ensure_ascii=False,indent=2),encoding="utf-8")
    os.replace(tmp,_path)

def arm(folder):
    global _state,_path
    _path = Path(folder)/"acceptance-v260.json"
    if _path.exists():
        raise FileExistsError(_path)
    boot = boot_session()
    if not boot:
        raise RuntimeError("无法核对本次开机标识")
    _state = {"初始开机标识":boot,"准备时间戳":time.time(),"准备时间":stamp(),"截止":time.time()+7*86400,
              "开机直启":"等待重启登录","GPT":"等待客户端退出","AGY":"等待客户端退出"}
    write_report()

def start(folder, startup):
    global _state,_path
    _path = Path(folder)/"acceptance-v260.json"
    try:
        if not _path.exists():
            return
        _state = json.loads(_path.read_text(encoding="utf-8"))
        if not active():
            return
        if not passed("开机直启") and rebooted(_state):
            _state["开机直启"] = ("通过 " if startup else "未确认启动来源 ")+stamp()
            write_report()
    except Exception:
        _state = None

def passed(key):
    return _state[key].startswith("通过 ")

def active():
    return bool(_state and time.time() < _state["截止"] and
                not all(passed(k) for k in ("开机直启","GPT","AGY")))

def offline(key):
    try:
        if active() and not passed(key):
            names = list_running_process_names()
            return bool(names and not names.intersection(CLIENTS))
    except Exception:
        pass
    return False

def record(key, before, success):
    if not before or not offline(key):
        return
    try:
        with _lock:
            _state[key] = ("通过 " if success else "官方查询失败，等待重试 ")+stamp()
            write_report()
    except OSError:
        pass

