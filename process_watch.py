from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import subprocess
import sys
from runtime_paths import launch_command, child_env
import time
from pathlib import Path
from typing import Callable, Iterable


TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
DEFAULT_TARGET_PROCESSES = ["ChatGPT.exe", "codex.exe"]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_kernel32.Process32FirstW.restype = wintypes.BOOL
_kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_kernel32.Process32NextW.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL


def list_running_process_names() -> set[str]:
    """Return lowercase executable names currently running (stdlib-only, zero subprocess)."""
    names: set[str] = set()
    snap = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return names
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = _kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            if entry.szExeFile:
                names.add(entry.szExeFile.lower())
            ok = _kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        _kernel32.CloseHandle(snap)
    return names


def find_matching_processes(
    targets: Iterable[str] | None = None,
    running: set[str] | None = None,
) -> list[str]:
    """Exact case-insensitive match so unrelated tools like ChatGPTReminder.exe never trigger."""
    wanted = {t.strip().lower() for t in (targets or DEFAULT_TARGET_PROCESSES) if t and t.strip()}
    if not wanted:
        return []
    cur = running if running is not None else list_running_process_names()
    return sorted(wanted.intersection(cur))


def is_target_running(targets: Iterable[str] | None = None) -> bool:
    return bool(find_matching_processes(targets=targets))


def launch_gui_process(app_dir: Path, logger: logging.Logger | None = None) -> bool:
    command = launch_command(app_dir)
    creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        subprocess.Popen(
            command,
            env=child_env(),
            cwd=str(app_dir),
            creationflags=creationflags,
            close_fds=True,
        )
        if logger:
            logger.info("Watcher launched GUI: %s", command[0])
        return True
    except Exception as exc:
        if logger:
            logger.error("Watcher failed to launch GUI: %s", exc)
        return False


def should_relaunch_gui(
    target_running: bool,
    was_running: bool,
    first_tick: bool,
    launch_if_running_on_start: bool,
    gui_running: bool,
    manual_exit_marked: bool,
    now_mono: float,
    last_launch_mono: float,
    cooldown_seconds: float = 15.0,
) -> tuple[bool, str]:
    """Decide whether watcher should launch or auto-heal the GUI process."""
    if not target_running:
        return False, ""
    if not was_running:
        if (not first_tick) or launch_if_running_on_start:
            return True, "target_started"
        return False, "already_running_disabled"
    # Auto-heal unexpected GUI exit while GPT/Codex remains open (unless user explicitly exited)
    if (not gui_running) and (not manual_exit_marked) and (now_mono - last_launch_mono) >= cooldown_seconds:
        return True, "auto_heal"
    return False, ""


def run_watcher_loop(
    app_dir: Path,
    targets: list[str],
    check_interval_seconds: float,
    launch_if_running_on_start: bool,
    logger: logging.Logger,
    gui_is_running_cb: Callable[[], bool] | None = None,
    manual_exit_flag: Path | None = None,
    respawn_cooldown_seconds: float = 15.0,
    stop_requested: Callable[[], bool] | None = None,
) -> int:
    interval = max(1.0, float(check_interval_seconds))
    logger.info(
        "Watcher started (targets=%s, interval=%.1fs, launch_on_start=%s, auto_heal=%s)",
        targets,
        interval,
        launch_if_running_on_start,
        gui_is_running_cb is not None,
    )
    was_running = False
    first_tick = True
    last_launch_mono = -1e9
    while stop_requested is None or not stop_requested():
        try:
            matched = find_matching_processes(targets)
            running = bool(matched)
            if not running and was_running:
                logger.info("Target process(es) exited; waiting for next launch.")
                if manual_exit_flag is not None and manual_exit_flag.exists():
                    try:
                        manual_exit_flag.unlink()
                    except OSError:
                        pass
            elif running:
                gui_up = gui_is_running_cb() if gui_is_running_cb is not None else True
                manual_flag = bool(manual_exit_flag is not None and manual_exit_flag.exists())
                now_m = time.monotonic()
                do_launch, reason = should_relaunch_gui(
                    target_running=running,
                    was_running=was_running,
                    first_tick=first_tick,
                    launch_if_running_on_start=launch_if_running_on_start,
                    gui_running=gui_up,
                    manual_exit_marked=manual_flag,
                    now_mono=now_m,
                    last_launch_mono=last_launch_mono,
                    cooldown_seconds=respawn_cooldown_seconds,
                )
                if do_launch:
                    if reason == "auto_heal":
                        logger.warning("GUI exited unexpectedly while %s running -> auto-restarting", matched)
                    else:
                        logger.info("Detected target process(es): %s -> launching GUI", matched)
                    if launch_gui_process(app_dir, logger=logger):
                        last_launch_mono = now_m
                elif reason == "already_running_disabled":
                    logger.info("Target already running on watcher start (launch_on_start=False): %s", matched)
            was_running = running
            first_tick = False
        except Exception as exc:
            logger.warning("Watcher check error: %s", exc)
        if stop_requested is None:
            time.sleep(interval)
        else:
            next_check = time.monotonic() + interval
            while (remaining := next_check - time.monotonic()) > 0:
                if stop_requested():
                    return 0
                time.sleep(min(1.0, remaining))
    return 0
