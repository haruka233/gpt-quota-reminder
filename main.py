from __future__ import annotations

import argparse
import material
import acceptance
from network_recovery import Recovery
import ctypes
from ctypes import wintypes
import datetime as dt
import faulthandler
import json
import logging
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Sequence

from runtime_paths import app_directory, launch_command, child_env, portable

APP_DIR = app_directory(__file__)
CONFIG_PATH = APP_DIR / "config.json"
DATA_DIR = APP_DIR / "data"
ASSETS_DIR = APP_DIR / "assets"
STATE_PATH = DATA_DIR / "state.json"
LOG_PATH = DATA_DIR / "app.log"
HANDOFF_LOG_PATH = DATA_DIR / "handoff_pending.md"
TRAY_ICON_PATH = DATA_DIR / "tray_current.ico"
MANUAL_EXIT_FLAG = DATA_DIR / "manual_exit.flag"
OPACITY_PRESETS = (0.62, 0.78, 0.90)

from autostart import (
    install_autostart,
    install_follow_gpt,
    install_start_menu_shortcut,
    is_autostart_enabled,
    is_follow_gpt_enabled,
    start_menu_shortcut_path,
    startup_shortcut_path,
    uninstall_autostart,
    uninstall_follow_gpt,
    watcher_startup_shortcut_path,
)
from agy_cli_reader import (
    AGY_CLI_SOURCE_KEY,
    AGY_CLI_STALE_AFTER_SECONDS,
    AgyCliResult,
    fetch_agy_cli_usage_result,
    find_agy_cli_executable,
)
from agy_reader import (
    AgyQuotaReader,
    AgySnapshot,
    compact_group_label,
    select_agy_group,
    select_best_agy_snapshot,
)
from codex_reader import (
    CodexQuotaReader,
    QuotaSnapshot,
    fetch_live_rate_limits,
    format_duration,
    format_duration_short,
    format_reset_time,
)
from glass_ui import get_cursor_pos, is_mouse_button_down
from icon_gen import ensure_app_icon, save_icon_ico
from monitors import (
    find_monitor_for_rect,
    get_dpi_for_monitor,
    get_preferred_monitor,
    get_secondary_monitor,
    get_taskbar_rect_for_monitor,
    is_fullscreen_active_on_monitor,
    is_system_light_taskbar,
    list_monitors,
)
from notion_handoff import record_handoff, resolve_notion_token
from notifier import send_toast_async, send_toast_sync
from process_watch import DEFAULT_TARGET_PROCESSES, find_matching_processes, is_target_running, run_watcher_loop
from reminder_engine import ReminderEngine, WindowPrediction
from taskbar_widget import TaskbarStrip
from tray import SystemTrayIcon
from updater import check_latest_release, is_newer_version
import portable_update
from version import (
    ANTIGRAVITY_LAUNCH_URI,
    APP_NAME,
    APP_USER_MODEL_ID,
    CODEX_LAUNCH_URI,
    GUI_MUTEX_NAME,
    NOTION_HANDOFF_PAGE_ID,
    NOTION_HANDOFF_URL,
    RELEASES_URL,
    REPO_URL,
    VERSION_NOTES,
    WATCHER_MUTEX_NAME,
    __version__,
)
from widget import FloatingWidget

DETAIL_REFRESH_REUSE_SECONDS = 10.0
CODEX_THREAD_START_RETRY_SECONDS = 5.0


DEFAULT_CONFIG: dict[str, Any] = {
    "codex_home": "",
    "codex_live_sync": True,
    "codex_live_interval_seconds": 60,
    "poll_interval_seconds": 15,
    "low_thresholds": [20, 10],
    "reset_soon_minutes": 30,
    "reset_notify_grace_hours": 6,
    "sound_enabled": True,
    "muted": False,
    "muted_until": 0.0,
    "start_with_widget": True,
    "follow_gpt": {
        "target_processes": list(DEFAULT_TARGET_PROCESSES),
        "check_interval_seconds": 3,
        "launch_if_running_on_start": True,
        "exit_with_gpt": False,
        "exit_grace_seconds": 10,
    },
    "notion": {
        "enabled": True,
        "page_id": NOTION_HANDOFF_PAGE_ID,
        "token": "",
    },
    "agy": {
        "enabled": True,
        "cli_sync": True,
        "cli_path": "",
        "cli_interval_seconds": 60,
        "cli_idle_interval_seconds": 120,
        "cli_timeout_seconds": 20,
        "cli_no_server": True,
        "snapshot_path": "",
        "active_group": "gemini",
        "card_mode": "selected",
        "auto_cycle": False,
        "auto_cycle_seconds": 10,
        "auto_heal_export": False,
    },
    "update": {
        "auto_check": True,
        "auto_install": False,
        "check_interval_hours": 24,
    },
    "widget": {
        "mode": "taskbar",
        "taskbar_style": "transparent",
        "material": "classic",
        "taskbar_show_bars": True,
        "theme": "auto",
        "preferred_monitor": "secondary",
        "taskbar_offset_right": 285,
        "hide_on_fullscreen": True,
        "x": None,
        "y": None,
        "topmost": False,
        "compact": False,
        "alpha": 0.78,
    },
}


def setup_logging() -> logging.Logger:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("gpt_quota_reminder")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    handler = RotatingFileHandler(LOG_PATH, maxBytes=512 * 1024, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(handler)
    return logger


def load_config() -> dict[str, Any]:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if CONFIG_PATH.exists():
        try:
            loaded = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                for k, v in loaded.items():
                    if isinstance(cfg.get(k), dict):
                        if isinstance(v, dict):
                            cfg[k].update(v)
                    else:
                        cfg[k] = v
        except (OSError, json.JSONDecodeError):
            pass
    return cfg


def save_config(cfg: dict[str, Any]) -> None:
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, CONFIG_PATH)


def _fmt_pct(val: float) -> str:
    return f"{val:.1f}%"


def is_muted_effective(cfg: dict[str, Any], now: float) -> bool:
    if bool(cfg.get("muted", False)):
        return True
    until = float(cfg.get("muted_until") or 0.0)
    return until > now


def format_mute_labels(cfg: dict[str, Any], now: float) -> tuple[str, str]:
    """Return (card_chip_label, tray_menu_label)."""
    if bool(cfg.get("muted", False)):
        return "已静音", "取消静音（永久）"
    until = float(cfg.get("muted_until") or 0.0)
    if until > now:
        left_s = format_duration_short(until - now)
        return f"静{left_s}", f"取消静音（剩 {left_s}）"
    return "提醒", "暂停提醒通知"


def next_opacity_preset(current: float) -> float:
    for p in OPACITY_PRESETS:
        if current < p - 0.03:
            return p
    return OPACITY_PRESETS[0]


def build_tooltip(
    snapshot: QuotaSnapshot | None,
    muted: bool,
    now: float,
    agy_snapshot: AgySnapshot | None = None,
    show_agy: bool = True,
) -> str:
    parts: list[str] = []
    if snapshot is None or not snapshot.available:
        parts.append(f"{APP_NAME} v{__version__}：暂无数据")
    else:
        parts.append(f"GPT/AGY v{__version__}" if show_agy else f"ChatGPT/Codex v{__version__}")
        for w in (snapshot.primary, snapshot.secondary):
            if w is None:
                continue
            reset_elapsed = bool(w.resets_at is not None and now >= w.resets_at)
            if reset_elapsed:
                parts.append(f"{w.short_label}:预计100%(待校准)")
            else:
                cd = format_duration_short(w.resets_at - now) if w.resets_at else ""
                if cd:
                    parts.append(f"{w.short_label}:剩{_fmt_pct(w.raw_remaining_percent)}({cd})")
                else:
                    parts.append(f"{w.short_label}:剩{_fmt_pct(w.raw_remaining_percent)}")
    if show_agy and agy_snapshot is not None:
        if agy_snapshot.available and agy_snapshot.groups:
            ag_bits = []
            for g in agy_snapshot.groups[:2]:
                hw = g.headline_window
                if hw is None:
                    continue
                el = bool(hw.resets_at is not None and now >= hw.resets_at)
                ag_bits.append(f"{g.short_name}:{'100%*' if el else _fmt_pct(hw.raw_remaining_percent)}")
            if ag_bits:
                parts.append(" ".join(ag_bits))
        else:
            parts.append("AGY:待同步")
    if muted:
        parts.append("[静音]")
    return " | ".join(parts)[:127]


def build_about_text(
    snapshot: QuotaSnapshot | None = None,
    agy_snapshot: AgySnapshot | None = None,
    patch_status: str | None = None,
) -> str:
    run_mode = "Windows 便携版 EXE" if portable() else "Python 源码运行"
    gpt_info = "暂无数据"
    if snapshot and snapshot.available:
        plan = f" · {snapshot.plan_type.upper()}" if snapshot.plan_type else ""
        gpt_info = f"{snapshot.source_file or '本地会话'}{plan}"
    agy_info = "暂无数据"
    if agy_snapshot and agy_snapshot.available:
        src = "官方 agy.exe CLI" if agy_snapshot.source == AGY_CLI_SOURCE_KEY else "Antigrative Dashboard 快照"
        plan = f" · {agy_snapshot.plan_type.upper()}" if agy_snapshot.plan_type else " · 套餐未获取"
        agy_info = f"{src}{plan}"
    lines = [
        f"{APP_NAME}  v{__version__}",
        f"运行环境：{run_mode} | Python {sys.version.split()[0]}",
        "",
        "说明：",
        "在 Windows 11 任务栏同时查看 ChatGPT/Codex 与 Antigravity 的 5 小时和周额度、预计耗尽时间及重置倒计时。",
        "",
        "当前状态：",
        f"- ChatGPT/Codex：{gpt_info}",
        f"- Antigravity：{agy_info}",
    ]
    if patch_status:
        lines.append(f"- 插件导出补丁：{patch_status}")
    lines += [
        "",
        "本项目为独立工具，与相关厂商无官方隶属关系。内置 Lobe Icons 2.13.0（MIT 许可），仅用于识别对应服务。",
        "",
        f"项目主页：{REPO_URL}",
        f"发布页面：{RELEASES_URL}",
        "提示：按 Ctrl+C 可复制以上信息。",
    ]
    return "\n".join(lines)


def build_changelog_text() -> str:
    lines = [f"{APP_NAME} 近期版本更新记录", ""]
    for ver, desc in VERSION_NOTES:
        lines.append(f"• {ver}：{desc}")
    lines += ["", f"完整发布与下载：{RELEASES_URL}"]
    return "\n".join(lines)


def show_info_dialog_async(title: str, body: str) -> None:
    def _worker() -> None:
        try:
            ctypes.windll.user32.MessageBoxW(None, body, title, 0x00000040 | 0x00040000)
        except Exception:
            pass

    threading.Thread(target=_worker, name="about-dialog", daemon=True).start()


def show_yesno_dialog_async(title: str, body: str, on_yes: Any) -> None:
    def _worker() -> None:
        try:
            # IDYES == 6; MB_YESNO (0x4) | MB_ICONINFORMATION (0x40) | MB_TOPMOST (0x40000)
            res = ctypes.windll.user32.MessageBoxW(None, body, title, 0x00000004 | 0x00000040 | 0x00040000)
            if res == 6:
                on_yes()
        except Exception:
            pass

    threading.Thread(target=_worker, name="update-dialog", daemon=True).start()


def actions_for_alert_kind(kind: str, source: str = "codex") -> list[tuple[str, str]]:
    if source == "agy":
        if kind in ("reset_done", "reset_soon"):
            return [("打开 Notion 交接页", NOTION_HANDOFF_URL)]
        return [("打开 Codex", CODEX_LAUNCH_URI), ("打开 Notion 交接页", NOTION_HANDOFF_URL)]
    if kind in ("reset_done", "reset_soon"):
        return [("打开 Codex", CODEX_LAUNCH_URI)]
    if kind == "combined":
        return [("打开 Notion 交接页", NOTION_HANDOFF_URL), ("打开 Codex", CODEX_LAUNCH_URI)]
    return [("打开 Notion 交接页", NOTION_HANDOFF_URL)]


def print_status(
    snapshot: QuotaSnapshot,
    now: float,
    predictions: dict[str, WindowPrediction | float] | None = None,
    agy_snapshot: AgySnapshot | None = None,
    agy_predictions: dict[str, dict[str, WindowPrediction]] | None = None,
) -> None:
    print(f"{APP_NAME} v{__version__}")
    if not snapshot.available:
        print(f"[ChatGPT/Codex] UNAVAILABLE - {snapshot.error}")
    else:
        local_tz = dt.datetime.now().astimezone().tzinfo
        obs = dt.datetime.fromtimestamp(snapshot.observed_ts, tz=local_tz).strftime("%Y-%m-%d %H:%M:%S")
        print(f"[ChatGPT/Codex] (limit_id={snapshot.limit_id}, plan={snapshot.plan_type or 'unknown'})")
        print(f"  本地记录时间: {obs} | 来源: {snapshot.source_file}")
        preds = predictions or {}
        for w in (snapshot.primary, snapshot.secondary):
            if w is None:
                continue
            reset_elapsed = bool(w.resets_at is not None and now >= w.resets_at)
            if reset_elapsed:
                print(
                    f"  - {w.label}: 已过重置时间（{format_reset_time(w.resets_at, now)}），"
                    f"预计恢复 100%（上次实测剩 {_fmt_pct(w.raw_remaining_percent)}）"
                )
            else:
                left = format_duration(w.resets_at - now) if w.resets_at else "未知"
                p = preds.get(w.key)
                est_s = ""
                if isinstance(p, WindowPrediction):
                    rate_s = f"{int(round(p.burn_rate_per_hour))}%/h" if p.burn_rate_per_hour >= 10 else f"{p.burn_rate_per_hour:.1f}%/h"
                    if p.will_exhaust_before_reset and p.seconds_to_empty is not None:
                        est_s = f" | 速率 {rate_s} · 预计约{format_duration_short(p.seconds_to_empty)}后见底"
                    else:
                        est_s = f" | 速率 {rate_s} · 重置前预计剩 {_fmt_pct(p.projected_remaining_at_reset)}"
                elif isinstance(p, (int, float)):
                    est_s = f" | 预计耗尽: 约{format_duration_short(float(p))}后"
                print(
                    f"  - {w.label}: 剩余 {_fmt_pct(w.raw_remaining_percent)} "
                    f"(已用 {_fmt_pct(w.raw_used_percent)}) | 下次重置: {format_reset_time(w.resets_at, now)} ({left}){est_s}"
                )

    if agy_snapshot is not None:
        if not agy_snapshot.available:
            print(f"[Antigravity] {agy_snapshot.error or '待重启 Antigravity 同步'} (快照: {agy_snapshot.source_path})")
        else:
            local_tz = dt.datetime.now().astimezone().tzinfo
            obs_a = (
                dt.datetime.fromtimestamp(agy_snapshot.observed_ts, tz=local_tz).strftime("%Y-%m-%d %H:%M:%S")
                if agy_snapshot.observed_ts
                else "未知"
            )
            stale_tag = " [已过期]" if agy_snapshot.stale else ""
            plan_tag = f" plan={agy_snapshot.plan_type}" if agy_snapshot.plan_type else ""
            time_lbl = "同步时间" if agy_snapshot.source == AGY_CLI_SOURCE_KEY else "快照时间"
            print(f"[Antigravity]{stale_tag}{plan_tag} {time_lbl}: {obs_a} | 来源: {agy_snapshot.source_path}")
            apreds = agy_predictions or {}
            for g in agy_snapshot.groups:
                gp = apreds.get(g.id) or {}
                for w in (g.primary, g.secondary):
                    if w is None:
                        continue
                    el = bool(w.resets_at is not None and now >= w.resets_at)
                    if el:
                        print(f"  - {g.name} {w.label}: 已过重置时间，预计恢复 100%（待校准）")
                    else:
                        left = format_duration(w.resets_at - now) if w.resets_at else "未知"
                        p = gp.get(w.key)
                        est_s = ""
                        if isinstance(p, WindowPrediction):
                            rate_s = f"{int(round(p.burn_rate_per_hour))}%/h" if p.burn_rate_per_hour >= 10 else f"{p.burn_rate_per_hour:.1f}%/h"
                            if p.will_exhaust_before_reset and p.seconds_to_empty is not None:
                                est_s = f" | 速率 {rate_s} · 预计约{format_duration_short(p.seconds_to_empty)}后见底"
                            else:
                                est_s = f" | 速率 {rate_s} · 重置前预计剩 {_fmt_pct(p.projected_remaining_at_reset)}"
                        print(
                            f"  - {g.name} {w.label}: 剩余 {_fmt_pct(w.raw_remaining_percent)} "
                            f"(已用 {_fmt_pct(w.raw_used_percent)}) | 下次重置: {format_reset_time(w.resets_at, now)} ({left}){est_s}"
                        )


def _mutex_exists(name: str) -> bool:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    k32.OpenMutexW.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    SYNCHRONIZE = 0x00100000
    h = k32.OpenMutexW(SYNCHRONIZE, False, name)
    if h:
        k32.CloseHandle(h)
        return True
    return False


def read_best_agy_snapshot(
    cfg: dict[str, Any],
    pulse_reader: AgyQuotaReader,
    now: float,
    allow_cli: bool = True,
    timeout: float = 15.0,
) -> tuple[AgySnapshot, AgyCliResult | None]:
    agy_cfg = cfg.get("agy", {})
    pulse_snap = pulse_reader.read_snapshot(now=now)
    cli_res: AgyCliResult | None = None
    cli_snap: AgySnapshot | None = None
    cli_err: str | None = None
    if allow_cli and bool(agy_cfg.get("cli_sync", True)):
        cli_res = fetch_agy_cli_usage_result(
            configured_path=str(agy_cfg.get("cli_path") or ""),
            timeout=timeout,
            use_no_server=bool(agy_cfg.get("cli_no_server", True)),
        )
        cli_snap = cli_res.snapshot
        cli_err = cli_res.error
    best, _last = select_best_agy_snapshot(
        cli_snapshot=cli_snap,
        pulse_snapshot=pulse_snap,
        last_good_snapshot=None,
        now=now,
        cli_error=cli_err,
        cli_stale_after=AGY_CLI_STALE_AFTER_SECONDS,
    )
    return best, cli_res


def run_doctor(cfg: dict[str, Any]) -> int:
    enable_dpi_awareness()
    now = dt.datetime.now().timestamp()
    print(f"=== {APP_NAME} v{__version__} 自检报告 ===")
    print(f"[版本] v{__version__} | Python {sys.version.split()[0]}")
    print(f"[进程] 守护运行={_mutex_exists(WATCHER_MUTEX_NAME)} | 界面运行={_mutex_exists(GUI_MUTEX_NAME)}")
    print(
        f"[快捷] 开始菜单={start_menu_shortcut_path().exists()} | "
        f"跟随GPT自启={watcher_startup_shortcut_path().exists()} | "
        f"开机直启={startup_shortcut_path().exists()}"
    )
    targets = list(cfg.get("follow_gpt", {}).get("target_processes") or DEFAULT_TARGET_PROCESSES)
    matched = find_matching_processes(targets)
    print(f"[目标] 期望={targets} | 当前在线={matched or '未运行'}")

    reader = CodexQuotaReader(cfg.get("codex_home"))
    if bool(cfg.get("codex_live_sync", True)):
        live_rl, _live_err = fetch_live_rate_limits(timeout=5.0)
        if live_rl is not None:
            reader.set_live_rate_limits(now, live_rl)
    snap = reader.read_snapshot(now=now)
    agy_cfg = cfg.get("agy", {})
    agy_enabled = bool(agy_cfg.get("enabled", True))
    agy_reader = AgyQuotaReader(agy_cfg.get("snapshot_path"))
    agy_cli_res: AgyCliResult | None = None
    if agy_enabled:
        agy_snap, agy_cli_res = read_best_agy_snapshot(
            cfg,
            agy_reader,
            now=now,
            allow_cli=bool(agy_cfg.get("cli_sync", True)),
            timeout=float(agy_cfg.get("cli_timeout_seconds", 20)),
        )
    else:
        agy_snap = None
    eng = ReminderEngine(STATE_PATH, cfg.get("low_thresholds", [20, 10]), int(cfg.get("reset_soon_minutes", 30)))
    print_status(
        snap,
        now,
        predictions=eng.get_predictions_detail(snap, now),
        agy_snapshot=agy_snap,
        agy_predictions=eng.get_agy_predictions_detail(agy_snap, now),
    )
    if agy_enabled:
        cli_exe = find_agy_cli_executable(str(agy_cfg.get("cli_path") or ""))
        if not bool(agy_cfg.get("cli_sync", True)):
            cli_state = "已关闭"
        elif agy_cli_res is not None and agy_cli_res.snapshot is not None:
            cli_state = f"正常 ({agy_cli_res.elapsed_s:.2f}s)"
        elif agy_cli_res is not None:
            cli_state = f"失败 ({agy_cli_res.error})"
        else:
            cli_state = "未检测"
        print(f"[AGY CLI] 路径={cli_exe or '未找到'} | 状态={cli_state} | 模式={'no-server' if agy_cfg.get('cli_no_server', True) else 'default'}")
    stats = eng.get_stats(now)
    print(
        f"[统计] 今日提醒={stats['today_alerts']}次 | 已追踪周期={stats['tracked_cycles']} | "
        f"最近低额度={stats['last_low_time'] or '无'} | 最近重置={stats['last_reset_time'] or '无'}"
    )
    chip_lbl, _menu_lbl = format_mute_labels(cfg, now)
    if bool(cfg.get("muted", False)):
        mute_desc = "已永久静音，不会弹出通知"
    elif is_muted_effective(cfg, now):
        mute_desc = f"临时静音中（{chip_lbl}）"
    else:
        mute_desc = "正常开启（未静音）"
    print(f"[提醒] 状态={mute_desc}")

    mons = list_monitors()
    print(f"[显示] 检测到 {len(mons)} 块显示器 | 系统主题={'浅色' if is_system_light_taskbar() else '深色'}")
    for i, m in enumerate(mons, 1):
        role = "主屏" if m.is_primary else "副屏"
        dpi = get_dpi_for_monitor(m)
        tb = get_taskbar_rect_for_monitor(m)
        print(f"  - #{i} {role}: ({m.left},{m.top}) {m.width}x{m.height} DPI={dpi} 任务栏={tb}")

    ntok = resolve_notion_token(str(cfg.get("notion", {}).get("token") or ""))
    handoff_cnt = 0
    if HANDOFF_LOG_PATH.exists():
        handoff_cnt = sum(1 for ln in HANDOFF_LOG_PATH.read_text(encoding="utf-8").splitlines() if ln.startswith("- "))
    print(f"[联动] Notion API 直写={'已配置密钥' if ntok else '未配置 NOTION_TOKEN（仅本地记录）'} | 本地记录条数={handoff_cnt}")

    try:
        from restore_agy_export import check_export_patch

        patch_ok, patch_msg = check_export_patch()
        cli_healthy = bool(agy_cli_res is not None and agy_cli_res.snapshot is not None)
        if patch_ok:
            patch_status = "正常"
            heal_note = ""
        elif cli_healthy:
            patch_status = "缺少补丁"
            heal_note = "（官方 CLI 额度同步正常，但不含套餐字段；如需显示 Antigravity plan 徽章需补回导出补丁）"
        else:
            patch_status = "需补回"
            heal_note = ""
        print(f"[插件] 导出补丁={patch_status} | {patch_msg}{heal_note}")
    except Exception as exc:
        print(f"[插件] 检查跳过: {exc}")

    warn_lines: list[str] = []
    if LOG_PATH.exists():
        for ln in LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]:
            if "[ERROR]" in ln or "[WARNING]" in ln:
                warn_lines.append(ln)
    print(f"[日志] 最近200行告警/错误数={len(warn_lines)}")
    for ln in warn_lines[-3:]:
        print(f"  ! {ln}")
    return 0 if snap.available else 1


def acquire_mutex(name: str) -> int | None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel32.CreateMutexW(None, False, name)
    err = ctypes.get_last_error()
    if not handle:
        return None
    if err == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return None
    return int(handle)


def release_mutex(handle: int | None) -> None:
    if not handle:
        return
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.CloseHandle(ctypes.c_void_p(handle))


def stop_existing_gui(exclude_pid: int) -> None:
    ps = (
        f"Get-CimInstance Win32_Process | Where-Object {{ "
        f"$_.ProcessId -ne {int(exclude_pid)} -and "
        f"$_.Name -match '^pythonw?\\.exe$' -and "
        f"$_.CommandLine -match 'gpt-quota-reminder' -and "
        f"$_.CommandLine -match 'main\\.py' -and "
        f"$_.CommandLine -notmatch '--watch-gpt' "
        f"}} | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }}"
    )
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps],
            capture_output=True,
            timeout=10,
            creationflags=creationflags,
        )
    except Exception:
        pass
    time.sleep(0.5)


def spawn_watcher_detached() -> None:
    creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(
        launch_command(APP_DIR, "--watch-gpt"),
        env=child_env(),
        cwd=str(APP_DIR),
        creationflags=creationflags,
        close_fds=True,
    )


def enable_dpi_awareness() -> None:
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = ctypes.c_bool
        if not user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass


def _point_in_rect(px: int, py: int, rect: tuple[int, int, int, int] | None) -> bool:
    if rect is None:
        return False
    x, y, w, h = rect
    return x <= px <= x + w and y <= py <= y + h


def run_agy_export_heal_once(panel_dir: Path | None = None) -> tuple[str, str]:
    """Check and silently restore the sanitized AGY export patch if overwritten by a plugin update."""
    from restore_agy_export import check_export_patch, restore_export_patch

    ok, msg = check_export_patch(panel_dir)
    if ok:
        return "ok", msg
    if msg.startswith("未找到插件文件"):
        return "skip", msg
    ok_fix, fix_msg = restore_export_patch(panel_dir)
    return ("healed", fix_msg) if ok_fix else ("failed", fix_msg)


class QuotaReminderApp:
    def __init__(self, args: argparse.Namespace, cfg: dict[str, Any], logger: logging.Logger) -> None:
        self.args = args
        self.cfg = cfg
        material.set_mode(cfg.get("widget", {}).get("material","liquid"))
        self.logger = logger
        self.app_icon = ensure_app_icon(ASSETS_DIR)
        self.reader = CodexQuotaReader(cfg.get("codex_home"))
        self.agy_reader = AgyQuotaReader(cfg.get("agy", {}).get("snapshot_path"))
        self.engine = ReminderEngine(
            state_path=STATE_PATH,
            low_thresholds=cfg.get("low_thresholds", [20, 10]),
            reset_soon_minutes=int(cfg.get("reset_soon_minutes", 30)),
            reset_notify_grace_hours=float(cfg.get("reset_notify_grace_hours", 6)),
        )
        self.poll_interval = max(5, int(cfg.get("poll_interval_seconds", 15)))
        self.actions: queue.Queue[str] = queue.Queue()
        self.snapshot: QuotaSnapshot | None = None
        self.agy_snapshot: AgySnapshot | None = None
        self._predictions: dict[str, WindowPrediction] = {}
        self._agy_predictions: dict[str, dict[str, WindowPrediction]] = {}
        self._agy_active_group: str = str(cfg.get("agy", {}).get("active_group", "gemini") or "gemini").strip().lower()
        self._agy_card_mode: str = str(cfg.get("agy", {}).get("card_mode", "selected") or "selected")
        if self._agy_card_mode not in ("selected", "all"):
            self._agy_card_mode = "selected"
        self._last_agy_cycle_mono: float = time.monotonic()
        self._agy_heal_checked_once = False
        self._agy_heal_running = False
        self._agy_heal_last_mono = 0.0
        self._agy_heal_notified_sig: str | None = None
        self._agy_cli_results: queue.Queue[AgyCliResult] = queue.Queue()
        self._agy_cli_running = False
        self._agy_cli_last_mono = -1e9
        self._agy_cli_last_ok_mono = -1e9
        self._agy_cli_last_snap: AgySnapshot | None = None
        self._agy_last_good_snap: AgySnapshot | None = None
        self._agy_cli_last_error: str | None = None
        self._agy_cli_last_error_kind: str | None = None
        self._agy_cli_failures = 0
        self._agy_cli_unchanged_count = 0
        self._agy_cli_last_usage_sig: tuple[tuple[str, str, float], ...] | None = None
        self._agy_cli_interval = max(30.0, float(cfg.get("agy", {}).get("cli_interval_seconds", 60)))
        self._agy_cli_last_warn_mono = -1e9
        self._agy_cli_warn_kind: str | None = None
        self._agy_reset_seen: set[tuple[str, str, str]] = set()
        self._last_tick_wall = dt.datetime.now().timestamp()
        self._last_tick_mono = time.monotonic()
        self._recovery = Recovery()
        self._codex_live_running = False
        self._codex_live_last_mono = -1e9
        self._codex_live_last_ok_mono = -1e9
        self._codex_live_retry_at: float | None = None
        self._codex_initial_pending = bool(cfg.get("codex_live_sync", True))
        self._codex_live_interval = 30.0
        self._codex_last_usage = None
        self._codex_reset_seen = set()
        self._codex_live_last_warn_mono = -1e9
        self._last_icon_sig: tuple[int | None, bool, bool] | None = None
        self._last_tooltip: str = ""
        self._gpt_absent_since: float | None = None
        self._hidden_by_fullscreen = False
        self._popup_open_before_fs = False
        self._popup_opened_at = 0.0
        self._click_watch_id: str | None = None
        self._prev_mouse_down = False
        self._tick_count = 0
        self._own_pid = os.getpid()
        self._update_checking = False
        self._update_install_requested = False
        self._update_installing = False
        self._exiting = False

        enable_dpi_awareness()
        self.root = tk.Tk()
        self.root.withdraw()

        wcfg = cfg.get("widget", {})
        mode = str(wcfg.get("mode", "taskbar"))
        if args.compact:
            mode = "compact"
        if mode not in ("taskbar", "card", "compact"):
            mode = "taskbar"
        self._mode = mode
        preferred = str(wcfg.get("preferred_monitor", "secondary"))

        show_agy = bool(cfg.get("agy", {}).get("enabled", True))
        agy_auto_cycle = bool(cfg.get("agy", {}).get("auto_cycle", False))
        self.widget = FloatingWidget(
            root=self.root,
            x=wcfg.get("x"),
            y=wcfg.get("y"),
            topmost=bool(wcfg.get("topmost", False)),
            compact=(mode == "compact"),
            alpha=float(wcfg.get("alpha", 0.78)),
            on_action=self.enqueue_action,
            on_move=self._on_widget_move,
            poll_interval_seconds=self.poll_interval,
            preferred_monitor=preferred,
            theme=str(wcfg.get("theme", "auto")),
            taskbar_style=str(wcfg.get("taskbar_style", "transparent")),
            mode=mode,
            show_agy=show_agy,
            agy_active_group=self._agy_active_group,
            agy_card_mode=self._agy_card_mode,
        )
        self.taskbar = TaskbarStrip(
            root=self.root,
            preferred_monitor=preferred,
            offset_right=int(wcfg.get("taskbar_offset_right", 285)),
            on_action=self.enqueue_action,
            on_offset_change=self._on_taskbar_offset_change,
            taskbar_style=str(wcfg.get("taskbar_style", "transparent")),
            theme=str(wcfg.get("theme", "auto")),
            show_bars=bool(wcfg.get("taskbar_show_bars", True)),
            show_agy=show_agy,
            agy_active_group=self._agy_active_group,
            agy_auto_cycle=agy_auto_cycle,
            suppress_tooltip_cb=lambda: self.widget.visible,
        )
        self._apply_visibility_for_mode(initial=True)

        if MANUAL_EXIT_FLAG.exists():
            try:
                MANUAL_EXIT_FLAG.unlink()
            except OSError:
                pass

        self.tray = SystemTrayIcon(
            icon_path=self.app_icon,
            tooltip=f"{APP_NAME} v{__version__}：正在启动...",
            on_action=self.enqueue_action,
            get_menu_state=self._get_menu_state,
            app_title=f"{APP_NAME} v{__version__}",
        )

    def _start_click_watch(self) -> None:
        self._stop_click_watch()
        if self._mode != "taskbar" or not self.widget.visible:
            return
        self._popup_opened_at = time.monotonic()
        self._prev_mouse_down = is_mouse_button_down()
        self._click_watch_id = self.root.after(100, self._poll_outside_click)

    def _stop_click_watch(self) -> None:
        if self._click_watch_id is not None:
            try:
                self.root.after_cancel(self._click_watch_id)
            except tk.TclError:
                pass
            self._click_watch_id = None

    def _poll_outside_click(self) -> None:
        self._click_watch_id = None
        if self._exiting or self._mode != "taskbar" or not self.widget.visible:
            return
        if self.tray.menu_open:
            self._click_watch_id = self.root.after(100,self._poll_outside_click)
            return
        down = is_mouse_button_down()
        if (time.monotonic() - self._popup_opened_at) >= 0.28 and down and not self._prev_mouse_down:
            cx, cy = get_cursor_pos()
            if (not _point_in_rect(cx, cy, self.widget.rect)) and (not _point_in_rect(cx, cy, self.taskbar.anchor_rect)):
                self.widget.set_visible(False)
                self.logger.info("Popup auto-dismissed on outside click")
                return
        self._prev_mouse_down = down
        self._click_watch_id = self.root.after(100, self._poll_outside_click)

    def _apply_visibility_for_mode(self, initial: bool = False) -> None:
        self._stop_click_watch()
        if self.args.no_widget and initial:
            self.taskbar.set_visible(False)
            self.widget.set_visible(False)
            return
        if self._mode == "taskbar":
            self.widget.set_visible(False)
            self.taskbar.set_visible(not self._hidden_by_fullscreen)
        else:
            self.taskbar.set_visible(False)
            self.widget.set_compact(self._mode == "compact")
            self.widget.set_visible(not self._hidden_by_fullscreen)

    def _get_menu_state(self) -> dict[str, object]:
        fgpt = self.cfg.get("follow_gpt", {})
        wcfg = self.cfg.get("widget", {})
        now = dt.datetime.now().timestamp()
        _chip_lbl, mute_menu_lbl = format_mute_labels(self.cfg, now)
        ag, _gi = select_agy_group(self.agy_snapshot, self._agy_active_group)
        ag_lbl = compact_group_label(ag.name, ag.id) if ag else ("Claude" if "claude" in self._agy_active_group or self._agy_active_group == "3p" else "Gemini")
        return {
            "mode": self._mode,
            "material_label": material.modes[material.mode],
            "taskbar_style": str(wcfg.get("taskbar_style", "transparent")),
            "taskbar_show_bars": bool(wcfg.get("taskbar_show_bars", True)),
            "show_agy": bool(self.cfg.get("agy", {}).get("enabled", True)),
            "agy_group_label": ag_lbl,
            "agy_auto_cycle": bool(self.cfg.get("agy", {}).get("auto_cycle", False)),
            "theme": str(wcfg.get("theme", "auto")),
            "opacity": float(wcfg.get("alpha", 0.78)),
            "widget_visible": self.widget.visible,
            "compact": self._mode == "compact",
            "topmost": bool(wcfg.get("topmost", False)),
            "hide_on_fullscreen": bool(wcfg.get("hide_on_fullscreen", True)),
            "muted": is_muted_effective(self.cfg, now),
            "mute_menu_label": mute_menu_lbl,
            "autostart": is_autostart_enabled(),
            "follow_gpt": is_follow_gpt_enabled(),
            "exit_with_gpt": bool(fgpt.get("exit_with_gpt", False)),
            "has_secondary": get_secondary_monitor() is not None,
            "version": __version__,
            "portable_update": portable(),
            "auto_install_update": bool(self.cfg.get("update", {}).get("auto_install", False)),
        }

    def enqueue_action(self, action: str) -> None:
        self.actions.put(action)

    def _notify(
        self,
        title: str,
        message: str,
        level: str = "info",
        sound: bool | None = None,
        actions: Sequence[tuple[str, str]] | None = None,
    ) -> None:
        use_sound = bool(self.cfg.get("sound_enabled", True)) if sound is None else bool(sound)

        def _on_done(ok: bool, detail: str) -> None:
            if ok:
                self.logger.info("Toast delivered (%s): %s", detail, title)
            else:
                self.logger.warning("Toast FAILED (%s): %s", detail, title)

        send_toast_async(
            title=title,
            message=message,
            level=level,
            sound_enabled=use_sound,
            icon_path=self.app_icon,
            actions=actions,
            on_done=_on_done,
        )

    def _record_handoff_async(self, reason: str, notify_user: bool = False) -> None:
        ncfg = self.cfg.get("notion", {})
        if not notify_user and not bool(ncfg.get("enabled", True)):
            return
        snap = self.snapshot

        def _worker() -> None:
            ok, detail = record_handoff(
                local_path=HANDOFF_LOG_PATH,
                snapshot=snap,
                reason=reason,
                notion_page_id=str(ncfg.get("page_id") or NOTION_HANDOFF_PAGE_ID),
                notion_token=str(ncfg.get("token") or ""),
            )
            self.logger.info("Handoff recorded (notion_api_ok=%s): %s", ok, detail)
            if notify_user:
                self._notify(
                    f"{APP_NAME} · 切换记录",
                    "已同步写入 Notion 交接页。" if ok else f"{detail}，点击下方可打开交接页。",
                    level="info",
                    sound=False,
                    actions=[("打开 Notion 交接页", NOTION_HANDOFF_URL)],
                )

        threading.Thread(target=_worker, daemon=True).start()

    def _on_widget_move(self, x: int, y: int) -> None:
        if self._mode == "taskbar":
            return
        self.cfg.setdefault("widget", {})["x"] = int(x)
        self.cfg.setdefault("widget", {})["y"] = int(y)
        save_config(self.cfg)

    def _on_taskbar_offset_change(self, offset_right: int) -> None:
        self.cfg.setdefault("widget", {})["taskbar_offset_right"] = int(offset_right)
        save_config(self.cfg)
        self.logger.info("Taskbar offset updated: right=%d", offset_right)

    def _check_timed_mute_expiry(self, now: float) -> bool:
        until = float(self.cfg.get("muted_until") or 0.0)
        if until > 0 and now >= until:
            self.cfg["muted_until"] = 0.0
            save_config(self.cfg)
            self.logger.info("Timed mute expired -> alerts resumed")
            self._notify(APP_NAME, "定时静音已结束，额度提醒已恢复。", level="info", sound=False)
            return True
        return False

    def _update_tray_visuals(self, now: float) -> None:
        p = self.snapshot.primary if (self.snapshot and self.snapshot.available) else None
        muted = is_muted_effective(self.cfg, now)
        if p is not None:
            reset_elapsed = bool(p.resets_at is not None and now >= p.resets_at)
            rem_int = 100 if reset_elapsed else int(round(p.raw_remaining_percent))
            sig = (rem_int, reset_elapsed, muted)
            rem_val: float | None = 100.0 if reset_elapsed else p.raw_remaining_percent
        else:
            reset_elapsed = False
            sig = (None, False, muted)
            rem_val = None

        show_agy = bool(self.cfg.get("agy", {}).get("enabled", True))
        tooltip = build_tooltip(self.snapshot, muted, now, agy_snapshot=self.agy_snapshot, show_agy=show_agy)
        icon_changed = False
        if sig != self._last_icon_sig or not TRAY_ICON_PATH.exists():
            try:
                save_icon_ico(TRAY_ICON_PATH, rem_val, reset_elapsed=reset_elapsed, muted=muted)
                self._last_icon_sig = sig
                icon_changed = True
            except Exception as exc:
                self.logger.warning("Failed to render tray icon: %s", exc)
        if icon_changed or tooltip != self._last_tooltip:
            icon_use = TRAY_ICON_PATH if TRAY_ICON_PATH.exists() else self.app_icon
            self.tray.update(icon_use, tooltip)
            self._last_tooltip = tooltip

    def _refresh_all_views(self, now: float | None = None) -> None:
        ts_now = now if now is not None else dt.datetime.now().timestamp()
        muted = is_muted_effective(self.cfg, ts_now)
        chip_lbl, _menu_lbl = format_mute_labels(self.cfg, ts_now)
        if self._mode == "taskbar":
            self.taskbar.refresh_view(
                self.snapshot,
                muted=muted,
                now=ts_now,
                predictions=self._predictions,
                agy_snapshot=self.agy_snapshot,
                agy_predictions=self._agy_predictions,
            )
            if self.widget.visible:
                self.widget.refresh_view(
                    self.snapshot,
                    muted=muted,
                    now=ts_now,
                    predictions=self._predictions,
                    muted_label=chip_lbl,
                    agy_snapshot=self.agy_snapshot,
                    agy_predictions=self._agy_predictions,
                )
        else:
            self.widget.refresh_view(
                self.snapshot,
                muted=muted,
                now=ts_now,
                predictions=self._predictions,
                muted_label=chip_lbl,
                agy_snapshot=self.agy_snapshot,
                agy_predictions=self._agy_predictions,
            )

    def _poll_once(self) -> None:
        now = dt.datetime.now().timestamp()
        try:
            self._check_timed_mute_expiry(now)
            self._maybe_fetch_codex_live(force=False)
            try:
                snap = self.reader.read_snapshot(now=now)
            except Exception as exc:
                self.logger.warning("Codex read failed: %s", type(exc).__name__)
                snap = QuotaSnapshot(available=False, error="GPT 同步暂不可用")
            if snap.available:
                due = {(w.key, w.cycle_id) for w in snap.windows.values() if w.reset_elapsed}
                if due - self._codex_reset_seen:
                    self._maybe_fetch_codex_live(force=True)
                self._codex_reset_seen = due
                live = self.reader.get_live_rate_limits()
                if live and snap.observed_ts > live[0]:
                    self._codex_live_interval = 15.0
                    self._maybe_fetch_codex_live()
            self.snapshot = snap
            show_agy = bool(self.cfg.get("agy", {}).get("enabled", True))
            if show_agy:
                self._maybe_fetch_agy_cli(force=False)
                pulse_snap = self.agy_reader.read_snapshot(now=now)
                agy_snap, self._agy_last_good_snap = select_best_agy_snapshot(
                    cli_snapshot=self._agy_cli_last_snap,
                    pulse_snapshot=pulse_snap,
                    last_good_snapshot=self._agy_last_good_snap,
                    now=now,
                    cli_error=self._agy_cli_last_error,
                    cli_stale_after=AGY_CLI_STALE_AFTER_SECONDS,
                )
            else:
                agy_snap = None
            self.agy_snapshot = agy_snap
            muted = is_muted_effective(self.cfg, now)
            events = [] if self._codex_initial_pending else self.engine.evaluate(snap, now=now, muted=muted)
            self._predictions = self.engine.get_predictions_detail(snap, now=now)
            if show_agy and agy_snap is not None:
                if agy_snap.available and not agy_snap.stale:
                    due_agy = {
                        (g.id, w.key, w.cycle_id)
                        for g in agy_snap.groups
                        for w in g.windows.values()
                        if w.reset_elapsed
                    }
                    if due_agy - self._agy_reset_seen:
                        self._maybe_fetch_agy_cli(force=True)
                    self._agy_reset_seen = due_agy
                    events.extend(self.engine.evaluate_agy(agy_snap, now=now, muted=muted))
                    self._agy_predictions = self.engine.get_agy_predictions_detail(agy_snap, now=now)
                else:
                    self._agy_predictions = {}
                self._maybe_heal_agy_export(agy_snap)
            else:
                self._agy_predictions = {}
            for ev in events:
                self.logger.info("Alert [%s/%s/%s]: %s | %s", ev.source, ev.kind, ev.level, ev.title, ev.message)
                self._notify(ev.title, ev.message, level=ev.level, actions=actions_for_alert_kind(ev.kind, ev.source))
                if ev.source == "codex" and (ev.kind in ("low_10", "combined") or ev.level == "critical"):
                    self._record_handoff_async(reason=ev.title, notify_user=False)
            self._refresh_all_views(now)
            self._update_tray_visuals(now)
        except Exception as exc:
            self.logger.exception("Poll error: %s", exc)

    def _check_fullscreen_avoidance(self) -> None:
        if not bool(self.cfg.get("widget", {}).get("hide_on_fullscreen", True)):
            if self._hidden_by_fullscreen:
                self._hidden_by_fullscreen = False
                if self._mode == "taskbar":
                    self.taskbar.set_visible(True)
                    if self._popup_open_before_fs:
                        self.widget.set_visible(True, force_topmost=True)
                        self._start_click_watch()
                else:
                    self.widget.set_visible(self._popup_open_before_fs)
            return

        mons = list_monitors()
        if self._mode == "taskbar":
            mon = get_preferred_monitor(str(self.cfg.get("widget", {}).get("preferred_monitor", "secondary")), mons)
        else:
            wx, wy, ww, wh = self.widget.rect
            mon = find_monitor_for_rect(wx, wy, max(1, ww), max(1, wh), mons) or get_preferred_monitor(
                str(self.cfg.get("widget", {}).get("preferred_monitor", "secondary")), mons
            )
        if mon is None:
            return

        fs = is_fullscreen_active_on_monitor(mon, own_pid=self._own_pid)
        if fs and not self._hidden_by_fullscreen:
            self._hidden_by_fullscreen = True
            self._popup_open_before_fs = self.widget.visible
            self._stop_click_watch()
            self.taskbar.set_visible(False)
            self.widget.set_visible(False)
            self.logger.info("Fullscreen detected on monitor (%d,%d) -> auto-hiding UI", mon.left, mon.top)
        elif not fs and self._hidden_by_fullscreen:
            self._hidden_by_fullscreen = False
            if self._mode == "taskbar":
                self.taskbar.set_visible(True)
                if self._popup_open_before_fs:
                    self.widget.set_visible(True, force_topmost=True)
                    self._start_click_watch()
            else:
                self.widget.set_visible(self._popup_open_before_fs)
            self.logger.info("Fullscreen ended -> restoring UI")

    def _check_exit_with_gpt(self) -> None:
        fgpt = self.cfg.get("follow_gpt", {})
        if not bool(fgpt.get("exit_with_gpt", False)):
            self._gpt_absent_since = None
            return
        targets = fgpt.get("target_processes") or DEFAULT_TARGET_PROCESSES
        grace = max(3.0, float(fgpt.get("exit_grace_seconds", 10)))
        if is_target_running(targets):
            self._gpt_absent_since = None
            return
        now = time.monotonic()
        if self._gpt_absent_since is None:
            self._gpt_absent_since = now
            return
        if now - self._gpt_absent_since >= grace:
            self.logger.info("GPT/Codex closed for %.1fs; exit_with_gpt=True -> shutting down.", now - self._gpt_absent_since)
            self._write_manual_exit_flag("exit_with_gpt")
            self.shutdown()

    def _write_manual_exit_flag(self, reason: str) -> None:
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            MANUAL_EXIT_FLAG.write_text(f"{reason}:{int(time.time())}\n", encoding="utf-8")
        except OSError:
            pass

    def _set_mode(self, mode: str) -> None:
        self.taskbar.hide_tooltip()
        self._mode = mode
        self.widget.set_mode(mode)
        self.cfg.setdefault("widget", {})["mode"] = mode
        self.cfg["widget"]["compact"] = mode == "compact"
        save_config(self.cfg)
        self._apply_visibility_for_mode()
        self._refresh_all_views()

    def _handle_action(self, action: str) -> None:
        self.logger.info("Action: %s", action)
        now = dt.datetime.now().timestamp()
        if action == "show_menu":
            self.tray.request_menu()
            return
        if action in ("toggle_popup", "toggle_widget"):
            self.taskbar.hide_tooltip()
            if self.widget.visible:
                self._stop_click_watch()
                self.widget.set_visible(False)
            else:
                muted_eff = is_muted_effective(self.cfg, now)
                chip_lbl, _ = format_mute_labels(self.cfg, now)
                if self._mode == "taskbar":
                    anchor = self.taskbar.anchor_rect
                    self.widget.refresh_view(self.snapshot, muted_eff, now=now, predictions=self._predictions,
                                             muted_label=chip_lbl, agy_snapshot=self.agy_snapshot,
                                             agy_predictions=self._agy_predictions)
                    if anchor:
                        self.widget.position_above_rect(*anchor)
                    self.widget.set_visible(True, force_topmost=True)
                    self._start_click_watch()
                else:
                    self.widget.refresh_view(
                        self.snapshot,
                        muted_eff,
                        now=now,
                        predictions=self._predictions,
                        muted_label=chip_lbl,
                        agy_snapshot=self.agy_snapshot,
                        agy_predictions=self._agy_predictions,
                    )
                    self.widget.set_visible(True)
                self._refresh_on_details_open()
        elif action == "hide_widget":
            self.taskbar.hide_tooltip()
            self._stop_click_watch()
            self.widget.set_visible(False)
        elif action == "mode_taskbar":
            self._set_mode("taskbar")
        elif action == "mode_card":
            self._set_mode("card")
        elif action == "mode_compact":
            self._set_mode("compact")
        elif action == "toggle_compact":
            if self._mode == "taskbar":
                self._set_mode("card")
            elif self._mode == "compact":
                self._set_mode("card")
            else:
                self._set_mode("compact")
        elif action == "cycle_material" or action.startswith("material:"):
            keys = list(material.modes)
            material.set_mode(action.split(":")[1] if ":" in action else keys[(keys.index(material.mode)+1)%len(keys)])
            self.cfg.setdefault("widget", {})["material"] = material.mode
            save_config(self.cfg)
            self.taskbar.hide_tooltip()
            self.taskbar._last_render_sig = self.widget._last_render_sig = None
            self._refresh_all_views()
        elif action == "toggle_taskbar_style":
            cur = str(self.cfg.get("widget", {}).get("taskbar_style", "transparent"))
            nxt = "glass" if cur == "transparent" else "transparent"
            self.cfg.setdefault("widget", {})["taskbar_style"] = nxt
            save_config(self.cfg)
            self.taskbar.set_style(nxt)
            self.widget.set_taskbar_style(nxt)
        elif action == "toggle_taskbar_bars":
            cur = bool(self.cfg.get("widget", {}).get("taskbar_show_bars", True))
            nxt = not cur
            self.cfg.setdefault("widget", {})["taskbar_show_bars"] = nxt
            save_config(self.cfg)
            self.taskbar.set_show_bars(nxt)
        elif action == "toggle_show_agy":
            cur = bool(self.cfg.get("agy", {}).get("enabled", True))
            nxt = not cur
            self.cfg.setdefault("agy", {})["enabled"] = nxt
            save_config(self.cfg)
            self.taskbar.set_show_agy(nxt)
            self.widget.set_show_agy(nxt)
            if nxt:
                self._maybe_fetch_agy_cli(force=True)
                self._poll_once()
            else:
                self.agy_snapshot = None
                self._agy_cli_last_snap = None
                self._agy_last_good_snap = None
                self._agy_predictions = {}
                self._refresh_all_views(now)
                self._update_tray_visuals(now)
        elif action == "cycle_agy_group":
            groups = self.agy_snapshot.groups if (self.agy_snapshot and self.agy_snapshot.available) else []
            if len(groups) >= 2:
                _cur, idx = select_agy_group(self.agy_snapshot, self._agy_active_group)
                nxt_g = groups[(idx + 1) % len(groups)]
                self._agy_active_group = nxt_g.id.lower()
            else:
                self._agy_active_group = "3p" if self._agy_active_group == "gemini" else "gemini"
            self._agy_card_mode = "selected"
            self.cfg.setdefault("agy", {})["active_group"] = self._agy_active_group
            self.cfg["agy"]["card_mode"] = "selected"
            save_config(self.cfg)
            self._last_agy_cycle_mono = time.monotonic()
            self.taskbar.set_agy_group(self._agy_active_group)
            self.widget.set_agy_view(self._agy_active_group, "selected")
            self._refresh_all_views(now)
        elif action.startswith("agy_sel:"):
            target = action.split(":", 1)[1].strip().lower()
            if target == "all":
                self._agy_card_mode = "all"
                self.cfg.setdefault("agy", {})["card_mode"] = "all"
                save_config(self.cfg)
                self.widget.set_agy_view(self._agy_active_group, "all")
            else:
                self._agy_active_group = target
                self._agy_card_mode = "selected"
                self.cfg.setdefault("agy", {})["active_group"] = target
                self.cfg["agy"]["card_mode"] = "selected"
                save_config(self.cfg)
                self._last_agy_cycle_mono = time.monotonic()
                self.taskbar.set_agy_group(self._agy_active_group)
                self.widget.set_agy_view(self._agy_active_group, "selected")
            self._refresh_all_views(now)
        elif action == "toggle_agy_auto_cycle":
            cur = bool(self.cfg.get("agy", {}).get("auto_cycle", False))
            nxt = not cur
            self.cfg.setdefault("agy", {})["auto_cycle"] = nxt
            save_config(self.cfg)
            self._last_agy_cycle_mono = time.monotonic()
            self.taskbar.set_agy_group(self._agy_active_group, auto_cycle=nxt)
            self._notify(
                APP_NAME,
                "已开启 Antigravity 模型池自动轮播（每 10 秒切换）。" if nxt else "已关闭 Antigravity 模型池自动轮播（改为手动切换）。",
                level="info",
                sound=False,
            )
        elif action == "cycle_theme" or action.startswith("theme:"):
            order = ("auto", "light", "dark")
            cur = str(self.cfg.get("widget", {}).get("theme", "auto"))
            nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "auto"
            if ":" in action:
                nxt = action.split(":")[1]
            self.cfg.setdefault("widget", {})["theme"] = nxt
            save_config(self.cfg)
            self.taskbar.set_theme(nxt)
            self.widget.set_theme(nxt)
        elif action == "cycle_opacity" or action.startswith("opacity:"):
            cur = float(self.cfg.get("widget", {}).get("alpha", 0.78))
            nxt = OPACITY_PRESETS[int(action.split(":")[1])] if ":" in action else next_opacity_preset(cur)
            self.cfg.setdefault("widget", {})["alpha"] = nxt
            save_config(self.cfg)
            self.widget.set_opacity(nxt)
        elif action == "toggle_topmost":
            new_val = not bool(self.cfg.get("widget", {}).get("topmost", False))
            self.cfg.setdefault("widget", {})["topmost"] = new_val
            save_config(self.cfg)
            self.widget.set_topmost(new_val)
        elif action == "toggle_fullscreen_hide":
            new_val = not bool(self.cfg.get("widget", {}).get("hide_on_fullscreen", True))
            self.cfg.setdefault("widget", {})["hide_on_fullscreen"] = new_val
            save_config(self.cfg)
            self._check_fullscreen_avoidance()
        elif action in ("move_secondary", "move_primary"):
            which = "secondary" if action == "move_secondary" else "primary"
            self.cfg.setdefault("widget", {})["preferred_monitor"] = which
            self.taskbar.set_monitor_and_offset(which)
            x, y = self.widget.move_to_monitor(which)
            self.cfg["widget"]["x"] = int(x)
            self.cfg["widget"]["y"] = int(y)
            save_config(self.cfg)
            if self._mode == "taskbar":
                self._stop_click_watch()
                self.widget.set_visible(False)
                self.taskbar.refresh_view(
                    self.snapshot,
                    is_muted_effective(self.cfg, now),
                    predictions=self._predictions,
                    agy_snapshot=self.agy_snapshot,
                    agy_predictions=self._agy_predictions,
                )
                self.taskbar.keep_on_top()
            self.logger.info("Moved to %s monitor", which)
        elif action == "taskbar_recreated":
            if self._mode == "taskbar" and not self._hidden_by_fullscreen:
                self.taskbar.set_monitor_and_offset(
                    str(self.cfg.get("widget", {}).get("preferred_monitor", "secondary"))
                )
                self.taskbar.set_visible(True)
                self.taskbar.refresh_view(
                    self.snapshot,
                    is_muted_effective(self.cfg, now),
                    predictions=self._predictions,
                    agy_snapshot=self.agy_snapshot,
                    agy_predictions=self._agy_predictions,
                )
        elif action == "refresh":
            self._maybe_fetch_codex_live(force=True)
            self._maybe_fetch_agy_cli(force=True)
            self._poll_once()
        elif action == "open_codex":
            try:
                os.startfile(CODEX_LAUNCH_URI)
            except OSError as exc:
                self.logger.warning("open_codex failed: %s", exc)
        elif action == "open_antigravity":
            try:
                os.startfile(ANTIGRAVITY_LAUNCH_URI)
            except OSError as exc:
                self.logger.warning("open_antigravity failed: %s", exc)
        elif action == "open_notion":
            try:
                os.startfile(NOTION_HANDOFF_URL)
            except OSError as exc:
                self.logger.warning("open_notion failed: %s", exc)
        elif action == "record_handoff":
            self._record_handoff_async(reason="手动切换记录", notify_user=True)
        elif action == "test_notify":
            self._notify(
                f"{APP_NAME} v{__version__} · 测试通知",
                "已合并 ChatGPT/Codex 与 Antigravity 双平台额度监控、并排任务栏与统一提醒。",
                level="info",
                actions=[("打开 Notion 交接页", NOTION_HANDOFF_URL), ("打开 Codex", CODEX_LAUNCH_URI)],
            )
        elif action == "toggle_mute":
            if is_muted_effective(self.cfg, now):
                self.cfg["muted"] = False
                self.cfg["muted_until"] = 0.0
            else:
                self.cfg["muted"] = True
                self.cfg["muted_until"] = 0.0
            save_config(self.cfg)
            self._refresh_all_views(now)
            self._update_tray_visuals(now)
        elif action == "mute_1h":
            self.cfg["muted"] = False
            self.cfg["muted_until"] = now + 3600.0
            save_config(self.cfg)
            self._refresh_all_views(now)
            self._update_tray_visuals(now)
            self._notify(APP_NAME, "已开启定时静音 1 小时，到期自动恢复提醒。", level="info", sound=False)
        elif action == "mute_until_reset":
            p = self.snapshot.primary if (self.snapshot and self.snapshot.available) else None
            if p and p.resets_at and p.resets_at > now:
                self.cfg["muted"] = False
                self.cfg["muted_until"] = float(p.resets_at)
                save_config(self.cfg)
                self._refresh_all_views(now)
                self._update_tray_visuals(now)
                self._notify(
                    APP_NAME,
                    f"已静音至本轮重置（{format_reset_time(p.resets_at, now)}），届时自动恢复提醒。",
                    level="info",
                    sound=False,
                )
            else:
                self._notify(APP_NAME, "当前未检测到未来重置时间，已改为静音 1 小时。", level="info", sound=False)
                self.cfg["muted"] = False
                self.cfg["muted_until"] = now + 3600.0
                save_config(self.cfg)
                self._refresh_all_views(now)
                self._update_tray_visuals(now)
        elif action == "toggle_follow_gpt":
            if is_follow_gpt_enabled():
                ok, msg = uninstall_follow_gpt()
                self.logger.info("Follow-GPT disabled: %s (%s)", ok, msg)
                self._notify(APP_NAME, "已关闭“跟随 GPT 启动”。", level="info", sound=False)
            else:
                ok, msg = install_follow_gpt(APP_DIR, self.app_icon)
                self.logger.info("Follow-GPT enabled: %s (%s)", ok, msg)
                if ok:
                    try:
                        spawn_watcher_detached()
                    except Exception as exc:
                        self.logger.warning("Failed to start watcher immediately: %s", exc)
                tip = "已开启“跟随 GPT 启动”（下次打开 ChatGPT/Codex 自动拉起）。" if ok else f"开启失败：{msg}"
                self._notify(APP_NAME, tip, level="info" if ok else "warning", sound=False)
        elif action == "toggle_exit_with_gpt":
            fgpt = self.cfg.setdefault("follow_gpt", {})
            new_val = not bool(fgpt.get("exit_with_gpt", False))
            fgpt["exit_with_gpt"] = new_val
            save_config(self.cfg)
            self._gpt_absent_since = None
            msg = "已开启：GPT/Codex 关闭后自动退出提醒。" if new_val else "已关闭：GPT/Codex 关闭后继续等待重置提醒。"
            self._notify(APP_NAME, msg, level="info", sound=False)
        elif action == "toggle_autostart":
            if is_autostart_enabled():
                ok, msg = uninstall_autostart()
                self.logger.info("Autostart disabled: %s (%s)", ok, msg)
                self._notify(APP_NAME, "已取消开机直接启动。", level="info", sound=False)
            else:
                uninstall_follow_gpt()
                ok, msg = install_autostart(APP_DIR, self.app_icon)
                self.logger.info("Autostart enabled: %s (%s)", ok, msg)
                tip = "已开启开机直接启动（已自动替代跟随 GPT 启动模式）。" if ok else f"开启失败：{msg}"
                self._notify(APP_NAME, tip, level="info" if ok else "warning", sound=False)
        elif action == "open_log":
            try:
                if not LOG_PATH.exists():
                    LOG_PATH.write_text("", encoding="utf-8")
                os.startfile(str(LOG_PATH))
            except OSError as exc:
                self.logger.warning("open_log failed: %s", exc)
        elif action == "open_dir":
            try:
                os.startfile(str(APP_DIR))
            except OSError as exc:
                self.logger.warning("open_dir failed: %s", exc)
        elif action == "show_about":
            patch_status = None
            try:
                from restore_agy_export import check_export_patch

                ok_p, _msg_p = check_export_patch()
                patch_status = "正常（含套餐字段）" if ok_p else "缺少补丁（影响 plan 徽章）"
            except Exception:
                patch_status = None
            show_info_dialog_async(
                f"关于 {APP_NAME} v{__version__}",
                build_about_text(self.snapshot, self.agy_snapshot, patch_status=patch_status),
            )
        elif action == "show_changelog":
            show_info_dialog_async(
                f"{APP_NAME} v{__version__} · 更新记录",
                build_changelog_text(),
            )
        elif action == "open_diagnostics":
            def _run_diag() -> None:
                diag_path = DATA_DIR / "diagnostics.txt"
                try:
                    DATA_DIR.mkdir(parents=True, exist_ok=True)
                    cmd = launch_command(APP_DIR, "--doctor") if portable() else [
                        sys.executable, str((APP_DIR / "main.py").resolve()), "--doctor"
                    ]
                    si = subprocess.STARTUPINFO()
                    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                    si.wShowWindow = 0
                    if portable():
                        subprocess.run(cmd, cwd=str(APP_DIR), env=child_env(), timeout=45,
                                       creationflags=0x08000000, startupinfo=si)
                    else:
                        with diag_path.open("w", encoding="utf-8") as out:
                            subprocess.run(cmd, cwd=str(APP_DIR), env=child_env(), stdout=out,
                                           stderr=subprocess.STDOUT, timeout=45,
                                           creationflags=0x08000000, startupinfo=si)
                    if diag_path.exists():
                        os.startfile(str(diag_path))
                except Exception as exc:
                    self.logger.warning("open_diagnostics failed: %s", exc)

            threading.Thread(target=_run_diag, name="open-diagnostics", daemon=True).start()
        elif action == "open_releases":
            try:
                os.startfile(RELEASES_URL)
            except OSError as exc:
                self.logger.warning("open_releases failed: %s", exc)
        elif action == "check_update":
            self._start_update_check(manual=True)
        elif action == "install_update":
            self._start_update_check(manual=True, install=True)
        elif action == "toggle_auto_install_update" and portable():
            update_cfg = self.cfg.setdefault("update", {})
            enabled = not bool(update_cfg.get("auto_install", False))
            update_cfg["auto_install"] = enabled
            save_config(self.cfg)
            if enabled:
                self._start_update_check()
        elif action.startswith("portable_update_ready|"):
            self._finish_update_download(action.split("|", 1)[1])
        elif action.startswith("update_check_done|"):
            self._handle_update_check_result(action.split("|", 1)[1])
        elif action.startswith("codex_live_done|"):
            self._codex_live_running = False
            status = action.split("|", 1)[1]
            self._codex_initial_pending = False
            live = self.reader.get_live_rate_limits()
            if self._sync_result("GPT", bool(status == "ok" and live)):
                self.logger.info("GPT live sync recovered")
            if status == "ok" and live:
                self._codex_live_last_ok_mono = time.monotonic()
                usage = tuple((live[1].get(k) or {}).get("used_percent") for k in ("primary", "secondary"))
                old = self._codex_last_usage
                fast = old and any(x is not None and y is not None and x-y >= 2 for x,y in zip(usage, old))
                self._codex_live_interval = 15.0 if fast else (60.0 if old == usage else 30.0)
                self._codex_last_usage = usage
            else:
                self._codex_live_interval = 30.0
            self._poll_once()
        elif action == "agy_cli_done":
            self._handle_agy_cli_done()
        elif action.startswith("agy_heal_done|"):
            self._agy_heal_running = False
            parts = action.split("|", 2)
            status = parts[1] if len(parts) > 1 else "skip"
            msg = parts[2] if len(parts) > 2 else ""
            if status == "healed":
                self.logger.info("AGY export patch auto-healed: %s", msg)
                sig = f"healed|{msg}"
                if self._agy_heal_notified_sig != sig:
                    self._agy_heal_notified_sig = sig
                    self._notify(
                        APP_NAME,
                        "Antigravity 插件刚更新过，已自动帮你修好额度同步，重启一次 Antigravity 即可恢复显示。",
                        level="info",
                        sound=False,
                    )
            elif status == "failed":
                self.logger.warning("AGY export patch auto-heal failed: %s", msg)
                sig = f"failed|{msg}"
                if self._agy_heal_notified_sig != sig:
                    self._agy_heal_notified_sig = sig
                    self._notify(
                        APP_NAME,
                        "Antigravity 插件更新后结构变化，自动修复未生效（不影响 ChatGPT/Codex 提醒）。",
                        level="warning",
                        sound=False,
                    )
        elif action == "exit":
            self._write_manual_exit_flag("user_exit")
            self.shutdown()

    def _sync_result(self, source, ok, transient=True):
        if not hasattr(self,"_recovery"):
            self._recovery = Recovery()
        return self._recovery.result(source, ok, time.monotonic(), transient)

    def _retry_after_recovery(self, now):
        if not self._recovery.failed:
            return
        agy = self.cfg.get("agy", {})
        enabled = {"GPT": self.cfg.get("codex_live_sync",True),
                   "AGY": agy.get("enabled",True) and agy.get("cli_sync",True)}
        for source in list(self._recovery.failed):
            if not enabled[source]:
                self._recovery.result(source,False,now,transient=False)
        due = self._recovery.due(now,
            {"GPT": self._codex_live_running, "AGY": self._agy_cli_running},
            {"GPT": self._codex_live_last_mono, "AGY": self._agy_cli_last_mono})
        for source in due:
            self.logger.info("Recovery signal: retrying %s",source)
            if source == "GPT":
                self._maybe_fetch_codex_live(force=True)
            else:
                self._maybe_fetch_agy_cli(force=True)

    def _refresh_on_details_open(self) -> None:
        now = time.monotonic()
        if now - self._codex_live_last_ok_mono >= DETAIL_REFRESH_REUSE_SECONDS:
            self._maybe_fetch_codex_live(force=True)
        if now - self._agy_cli_last_ok_mono >= DETAIL_REFRESH_REUSE_SECONDS:
            self._maybe_fetch_agy_cli(force=True)

    def _maybe_fetch_codex_live(self, force: bool = False) -> None:
        if not bool(self.cfg.get("codex_live_sync", True)) or self._codex_live_running:
            return
        interval = min(self._codex_live_interval, max(15.0, float(self.cfg.get("codex_live_interval_seconds", 60))))
        now_m = time.monotonic()
        if not force:
            next_attempt = self._codex_live_retry_at
            if next_attempt is None:
                next_attempt = self._codex_live_last_mono + interval
            if now_m < next_attempt:
                return
        self._codex_live_running = True
        self._codex_live_last_mono = now_m

        def _worker() -> None:
            live_rl = None
            offline = acceptance.offline("GPT")
            try:
                live_rl, _ = fetch_live_rate_limits(timeout=6.0)
            except Exception:
                pass
            finally:
                acceptance.record("GPT", offline, bool(live_rl))
                self.reader.set_live_rate_limits(time.time(), live_rl)
                self.enqueue_action("codex_live_done|ok" if live_rl else "codex_live_done|err")
            if not live_rl and (time.monotonic() - self._codex_live_last_warn_mono) >= 300.0:
                self._codex_live_last_warn_mono = time.monotonic()
                self.logger.warning("Codex live sync unavailable, using local records")

        try:
            threading.Thread(target=_worker, name="codex-live-sync", daemon=True).start()
        except (RuntimeError, OSError) as exc:
            self._codex_live_running = False
            self._codex_live_retry_at = now_m + CODEX_THREAD_START_RETRY_SECONDS
            self.logger.warning("Could not start Codex sync thread (%s), will retry", type(exc).__name__)
        else:
            self._codex_live_retry_at = None

    def _agy_usage_sig(self, snap: AgySnapshot) -> tuple[tuple[str, str, float], ...]:
        items: list[tuple[str, str, float]] = []
        for g in sorted(snap.groups, key=lambda x: x.id.lower()):
            for wkey in ("primary", "secondary"):
                w = g.windows.get(wkey)
                if w is not None:
                    items.append((g.id.lower(), wkey, round(w.raw_remaining_percent, 1)))
        return tuple(items)

    def _agy_usage_changed(
        self,
        old_sig: tuple[tuple[str, str, float], ...] | None,
        new_sig: tuple[tuple[str, str, float], ...],
    ) -> bool:
        if old_sig is None or len(old_sig) != len(new_sig):
            return True
        for (og, ow, ov), (ng, nw, nv) in zip(old_sig, new_sig):
            if og != ng or ow != nw or abs(ov - nv) >= 0.5:
                return True
        return False

    def _maybe_fetch_agy_cli(self, force: bool = False) -> None:
        agy_cfg = self.cfg.get("agy", {})
        if not bool(agy_cfg.get("enabled", True)) or not bool(agy_cfg.get("cli_sync", True)):
            return
        if self._agy_cli_running:
            return
        now_m = time.monotonic()
        if (not force) and (now_m - self._agy_cli_last_mono) < self._agy_cli_interval:
            return
        self._agy_cli_running = True
        self._agy_cli_last_mono = now_m
        cli_path = str(agy_cfg.get("cli_path") or "")
        timeout = max(5.0, float(agy_cfg.get("cli_timeout_seconds", 20)))
        use_no_server = bool(agy_cfg.get("cli_no_server", True))

        def _worker() -> None:
            res = AgyCliResult(snapshot=None, error="Antigravity CLI 执行异常", error_kind="failed")
            offline = acceptance.offline("AGY")
            try:
                res = fetch_agy_cli_usage_result(
                    configured_path=cli_path,
                    timeout=timeout,
                    use_no_server=use_no_server,
                )
            except Exception:
                res = AgyCliResult(snapshot=None, error="Antigravity CLI 执行异常", error_kind="failed")
            finally:
                acceptance.record("AGY", offline, bool(res.snapshot and res.snapshot.available and not res.snapshot.stale))
                self._agy_cli_results.put(res)
                self.enqueue_action("agy_cli_done")

        try:
            threading.Thread(target=_worker, name="agy-cli-sync", daemon=True).start()
        except Exception:
            self._agy_cli_running = False
            self._agy_cli_failures += 1
            self._agy_cli_last_error = "Antigravity CLI 后台线程启动失败"
            self._agy_cli_last_error_kind = "failed"
            self._agy_cli_interval = min(300.0, 30.0 * (2 ** min(self._agy_cli_failures - 1, 4)))

    def _handle_agy_cli_done(self) -> None:
        self._agy_cli_running = False
        try:
            res = self._agy_cli_results.get_nowait()
        except queue.Empty:
            return
        agy_cfg = self.cfg.get("agy", {})
        base_interval = max(30.0, float(agy_cfg.get("cli_interval_seconds", 60)))
        idle_interval = max(base_interval, float(agy_cfg.get("cli_idle_interval_seconds", 120)))
        now_m = time.monotonic()

        if res.snapshot is not None and res.snapshot.available:
            self._sync_result("AGY",True)
            was_failing = self._agy_cli_failures > 0
            self._agy_cli_failures = 0
            self._agy_cli_last_error = None
            self._agy_cli_last_error_kind = None
            if not res.snapshot.stale:
                self._agy_cli_last_ok_mono = now_m
            self._agy_cli_last_snap = res.snapshot
            sig = self._agy_usage_sig(res.snapshot)
            if self._agy_usage_changed(self._agy_cli_last_usage_sig, sig):
                self._agy_cli_unchanged_count = 0
                self._agy_cli_interval = base_interval
            else:
                self._agy_cli_unchanged_count += 1
                self._agy_cli_interval = idle_interval if self._agy_cli_unchanged_count >= 3 else base_interval
            self._agy_cli_last_usage_sig = sig
            if was_failing:
                self.logger.info("AGY CLI sync recovered (%.2fs)", res.elapsed_s)
            elif self._agy_cli_unchanged_count == 0:
                self.logger.info("AGY CLI sync ok (%.2fs, next=%.0fs)", res.elapsed_s, self._agy_cli_interval)
        else:
            self._agy_cli_failures += 1
            self._agy_cli_last_error = res.error or "Antigravity CLI 暂不可用"
            self._agy_cli_last_error_kind = res.error_kind or "failed"
            self._sync_result("AGY",False,res.error_kind in ("timeout","network"))
            if res.error_kind == "auth":
                self._agy_cli_interval = 600.0
                warn_gap = 1800.0
            elif res.error_kind == "missing":
                self._agy_cli_interval = 300.0
                warn_gap = 600.0
            else:
                self._agy_cli_interval = min(300.0, 30.0 * (2 ** min(self._agy_cli_failures - 1, 4)))
                warn_gap = 300.0
            if (
                self._agy_cli_warn_kind != self._agy_cli_last_error_kind
                or (now_m - self._agy_cli_last_warn_mono) >= warn_gap
            ):
                self._agy_cli_warn_kind = self._agy_cli_last_error_kind
                self._agy_cli_last_warn_mono = now_m
                self.logger.warning(
                    "AGY CLI sync unavailable (%s, fail=%d, retry=%.0fs): %s",
                    self._agy_cli_last_error_kind,
                    self._agy_cli_failures,
                    self._agy_cli_interval,
                    self._agy_cli_last_error,
                )
        self._poll_once()

    def _maybe_heal_agy_export(self, agy_snap: AgySnapshot | None) -> None:
        agy_cfg = self.cfg.get("agy", {})
        if not bool(agy_cfg.get("enabled", True)) or not bool(agy_cfg.get("auto_heal_export", False)):
            return
        if str(agy_cfg.get("snapshot_path") or "").strip():
            return
        if bool(agy_cfg.get("cli_sync", True)):
            # Skip touching third-party plugin while official CLI sync is active/healthy or still starting
            if agy_snap is not None and agy_snap.available and agy_snap.source == AGY_CLI_SOURCE_KEY and not agy_snap.stale:
                self._agy_heal_notified_sig = None
                return
            if self._agy_cli_running and self._agy_cli_failures == 0:
                return
            if self._agy_cli_failures < 2 and self._agy_cli_last_error_kind != "missing":
                return
        if agy_snap is not None and agy_snap.available and not agy_snap.stale:
            self._agy_heal_notified_sig = None
            if self._agy_heal_checked_once:
                return
        elif self._agy_heal_running:
            return
        now_mono = time.monotonic()
        if self._agy_heal_checked_once and (now_mono - self._agy_heal_last_mono) < 300.0:
            return
        self._agy_heal_checked_once = True
        self._agy_heal_running = True
        self._agy_heal_last_mono = now_mono

        def _worker() -> None:
            try:
                status, msg = run_agy_export_heal_once()
            except Exception as exc:
                status, msg = "failed", str(exc)
            self.enqueue_action(f"agy_heal_done|{status}|{msg}")

        threading.Thread(target=_worker, name="agy-export-heal", daemon=True).start()

    def _poll_ui_events(self) -> None:
        if self._exiting:
            return
        material.tick()
        self.taskbar.poll_events()
        self.widget.poll_events()
        while True:
            try:
                act = self.actions.get_nowait()
            except queue.Empty:
                break
            try:
                self._handle_action(act)
            except Exception as exc:
                self.logger.warning("UI action failed: %s", type(exc).__name__)
            if self._exiting:
                return
        if not self._exiting:
            self.root.after(16 if material.has_active_animation() else 30, self._poll_ui_events)

    def _tick_countdown(self) -> None:
        if self._exiting:
            return
        self._tick_count += 1
        now = dt.datetime.now().timestamp()
        now_m = time.monotonic()
        wall_delta = now - self._last_tick_wall
        mono_delta = now_m - self._last_tick_mono
        self._last_tick_wall = now
        self._last_tick_mono = now_m
        woke_from_sleep = (wall_delta - mono_delta) > 30.0 or mono_delta > 15.0

        self._retry_after_recovery(now_m)
        self._maybe_fetch_codex_live()
        if bool(self.cfg.get("agy", {}).get("enabled", True)):
            if woke_from_sleep:
                self.logger.info("System resume detected (wall=%.1fs, mono=%.1fs) -> triggering AGY CLI sync", wall_delta, mono_delta)
                self._agy_cli_interval = max(30.0, float(self.cfg.get("agy", {}).get("cli_interval_seconds", 60)))
                self._maybe_fetch_agy_cli(force=True)
            else:
                self._maybe_fetch_agy_cli()
        expired = self._check_timed_mute_expiry(now)
        if self.snapshot is not None:
            if not self._hidden_by_fullscreen:
                self._refresh_all_views(now)
            need_poll = False
            codex_due = False
            agy_due = False
            for w in (self.snapshot.primary, self.snapshot.secondary):
                if w and w.resets_at and not w.reset_elapsed and now >= w.resets_at:
                    need_poll = True
                    codex_due = True
                    break
            if self.agy_snapshot and self.agy_snapshot.available:
                for g in self.agy_snapshot.groups:
                    for w in (g.primary, g.secondary):
                        if w and w.resets_at and not w.reset_elapsed and now >= w.resets_at:
                            need_poll = True
                            agy_due = True
                            break
                    if agy_due:
                        break
            if need_poll:
                if codex_due:
                    self._maybe_fetch_codex_live(force=True)
                if agy_due:
                    self._maybe_fetch_agy_cli(force=True)
                self._poll_once()
            else:
                show_agy = bool(self.cfg.get("agy", {}).get("enabled", True))
                tooltip = build_tooltip(
                    self.snapshot, is_muted_effective(self.cfg, now), now, agy_snapshot=self.agy_snapshot, show_agy=show_agy
                )
                if expired or tooltip != self._last_tooltip:
                    self._update_tray_visuals(now)

        if self._tick_count % 2 == 0:
            self._check_fullscreen_avoidance()
            if self._mode == "taskbar" and not self._hidden_by_fullscreen:
                self.taskbar.keep_on_top()

        if (
            bool(self.cfg.get("agy", {}).get("enabled", True))
            and bool(self.cfg.get("agy", {}).get("auto_cycle", False))
            and self.agy_snapshot is not None
            and self.agy_snapshot.available
            and len(self.agy_snapshot.groups) >= 2
        ):
            cycle_sec = max(5.0, float(self.cfg.get("agy", {}).get("auto_cycle_seconds", 10)))
            if (time.monotonic() - self._last_agy_cycle_mono) >= cycle_sec:
                self._last_agy_cycle_mono = time.monotonic()
                _cur, idx = select_agy_group(self.agy_snapshot, self._agy_active_group)
                self._agy_active_group = self.agy_snapshot.groups[(idx + 1) % len(self.agy_snapshot.groups)].id.lower()
                self.taskbar.set_agy_group(self._agy_active_group)
                if self._agy_card_mode != "all":
                    self.widget.set_agy_view(self._agy_active_group, self._agy_card_mode)
                self._refresh_all_views(now)

        self._check_exit_with_gpt()
        self.root.after(1000, self._tick_countdown)

    def _start_update_check(self, manual: bool = False, install: bool = False) -> None:
        if self._update_installing:
            if manual:
                show_info_dialog_async(f"{APP_NAME} · 更新", "正在准备安装更新。")
            return
        if install:
            self._update_install_requested = True
        if self._update_checking:
            if manual:
                show_info_dialog_async(f"{APP_NAME} · 检查更新", "正在检查更新，请稍候。")
            return
        self._update_checking = True

        def _worker() -> None:
            try:
                info, has_update, err = check_latest_release(__version__, timeout=8.0)
                self.enqueue_action(
                    "update_check_done|" + json.dumps(
                        {
                            "manual": manual,
                            "has_update": has_update,
                            "err": err,
                            "info": (
                                {
                                    "tag": info.tag,
                                    "version": info.version,
                                    "name": info.name,
                                    "url": info.url,
                                    "notes": info.notes,
                                    "published_at": info.published_at,
                                }
                                if info is not None
                                else None
                            ),
                        },
                        ensure_ascii=False,
                    )
                )
            finally:
                self._update_checking = False

        try:
            threading.Thread(target=_worker, name="update-check", daemon=True).start()
        except RuntimeError:
            self._update_checking = False
            self._update_install_requested = False
            if manual:
                show_info_dialog_async(f"{APP_NAME} · 更新", "无法启动检查更新，请稍后再试。")

    def _handle_update_check_result(self, payload_json: str) -> None:
        try:
            data = json.loads(payload_json)
        except json.JSONDecodeError:
            return
        install_requested = self._update_install_requested is True
        self._update_install_requested = False
        manual = bool(data.get("manual")) or install_requested
        has_update = bool(data.get("has_update"))
        err = data.get("err")
        info = data.get("info") if isinstance(data.get("info"), dict) else None
        now_ts = dt.datetime.now().timestamp()

        ustate = self.engine.state.setdefault("update", {})
        if not err:
            ustate["last_check"] = now_ts
            try:
                self.engine._save_state()
            except OSError:
                pass

        if err:
            self.logger.info("Update check skipped/failed (manual=%s): %s", manual, err)
            if manual:
                show_yesno_dialog_async(
                    f"{APP_NAME} · 检查更新",
                    f"{err}\n\n是否直接打开 GitHub 发布页查看？",
                    lambda: os.startfile(RELEASES_URL),
                )
            return

        if not info:
            return
        tag = str(info.get("tag") or "")
        url = str(info.get("url") or RELEASES_URL)
        pub = str(info.get("published_at") or "")
        notes = str(info.get("notes") or "")

        if has_update:
            self.logger.info("New version available: %s (current=v%s)", tag, __version__)
            if portable():
                result = portable_update.read_json(APP_DIR / portable_update.UPDATE_DIR / "result.json")
                failed = result.get("tag") == tag and result.get("status") in ("rolled_back", "rollback_failed")
                auto_install = bool(self.cfg.get("update", {}).get("auto_install", False))
                if install_requested or (not manual and auto_install and not failed):
                    self._install_portable_update(tag, manual=install_requested)
                    return
            already_notified = str(ustate.get("notified_tag") or "") == tag
            if not manual and already_notified:
                return
            ustate["notified_tag"] = tag
            try:
                self.engine._save_state()
            except OSError:
                pass
            if manual:
                body = (
                    f"发现新版本：{tag}（当前 v{__version__}）\n"
                    f"发布日期：{pub or '未知'}\n\n"
                    f"更新摘要：\n{notes}\n\n"
                    + ("是否下载、校验并重启完成安装？" if portable() else "是否打开 GitHub 发布页下载？")
                )
                def accept_update():
                    if portable():
                        self.enqueue_action("install_update")
                    else:
                        os.startfile(url)
                show_yesno_dialog_async(f"{APP_NAME} · 发现新版本 {tag}", body, accept_update)
            else:
                self._notify(
                    f"{APP_NAME} · 发现新版本 {tag}",
                    f"当前 v{__version__}，可点击下方打开发布页下载更新。",
                    level="info",
                    sound=False,
                    actions=[("打开发布页", url)],
                )
        elif manual:
            status = (
                "本地版本高于 GitHub 上最新的已发布版本"
                if is_newer_version(__version__, tag)
                else "本地版本与 GitHub 最新发布版一致"
            )
            body = (
                f"{status}\n当前版本：v{__version__}\n"
                f"远端最新标签：{tag}" + (f"（发布于 {pub}）" if pub else "")
            )
            show_info_dialog_async(f"{APP_NAME} · 检查更新", body)

    def _install_portable_update(self, tag: str, manual: bool) -> None:
        if not portable() or self._update_installing or self._exiting:
            return
        self._update_installing = True
        self.logger.info("Downloading portable update %s", tag)

        def download():
            folder = APP_DIR / portable_update.UPDATE_DIR
            try:
                digest = portable_update.stage_release(folder, tag, __version__)
                result = {"tag": tag, "digest": digest, "manual": manual}
            except Exception as exc:
                result = {"tag": tag, "error": str(exc), "manual": manual}
            self.enqueue_action("portable_update_ready|" + json.dumps(result, ensure_ascii=False))

        try:
            threading.Thread(target=download, name="portable-update-download", daemon=True).start()
        except RuntimeError as exc:
            self._portable_update_failed(tag, str(exc), manual)

    def _portable_update_failed(self, tag: str, message: str, manual: bool) -> None:
        self._update_installing = False
        self.logger.warning("Portable update %s failed: %s", tag, message)
        if manual:
            show_info_dialog_async(f"{APP_NAME} · 更新失败", message)

    def _finish_update_download(self, payload: str) -> None:
        result = json.loads(payload)
        tag, manual = result["tag"], result["manual"]
        if result.get("error"):
            self._portable_update_failed(tag, result["error"], manual)
            return
        if not manual and not self.cfg.get("update", {}).get("auto_install", False):
            self._update_installing = False
            return
        try:
            process, token = portable_update.start_helper(Path(sys.executable), tag, result["digest"])
        except OSError as exc:
            self._portable_update_failed(tag, str(exc), manual)
            return

        deadline = time.monotonic() + 25
        ready_path = APP_DIR / portable_update.UPDATE_DIR / "ready.json"
        def await_helper():
            if process.poll() is not None or time.monotonic() >= deadline:
                self._portable_update_failed(tag, "更新助手未能启动，当前版本继续运行。", manual)
            elif portable_update.read_json(ready_path).get("token") == token:
                self.shutdown()
            else:
                self.root.after(200, await_helper)
        await_helper()

    def _schedule_update_check(self) -> None:
        if self._exiting:
            return
        ucfg = self.cfg.get("update", {})
        if bool(ucfg.get("auto_check", True)):
            interval_s = max(3600.0, float(ucfg.get("check_interval_hours", 24)) * 3600.0)
            ustate = self.engine.state.get("update", {})
            last_check = float(ustate.get("last_check") or 0.0) if isinstance(ustate, dict) else 0.0
            now_ts = dt.datetime.now().timestamp()
            if (now_ts - last_check) >= interval_s:
                self._start_update_check(manual=False)
        self.root.after(3600 * 1000, self._schedule_update_check)

    def _schedule_poll(self) -> None:
        if self._exiting:
            return
        self._poll_once()
        self.root.after(self.poll_interval * 1000, self._schedule_poll)

    def shutdown(self) -> None:
        if self._exiting:
            return
        self._exiting = True
        self._stop_click_watch()
        self.logger.info("Shutting down v%s...", __version__)
        try:
            self.tray.stop()
        except Exception:
            pass
        try:
            self.taskbar.destroy()
        except Exception:
            pass
        try:
            self.widget.destroy()
            self.root.quit()
            self.root.destroy()
        except Exception:
            pass

    def _report_update_result(self) -> None:
        result = portable_update.read_json(APP_DIR / portable_update.UPDATE_DIR / "result.json")
        status, tag = result.get("status"), result.get("tag")
        if not status or self.engine.state.get("update", {}).get("reported_result") == [tag, status]:
            return
        self.logger.info("Portable update %s result: %s", tag, status)
        self.engine.state.setdefault("update", {})["reported_result"] = [tag, status]
        try:
            self.engine._save_state()
        except OSError:
            pass
        if status == "rolled_back":
            self._notify(f"{APP_NAME} · 更新已回退", f"{tag} 未通过启动检查，已恢复上一版。", sound=False)

    def run(self) -> None:
        self.logger.info(
            "Starting %s v%s (mode=%s, poll=%ss, preferred_monitor=%s)",
            APP_NAME,
            __version__,
            self._mode,
            self.poll_interval,
            self.cfg.get("widget", {}).get("preferred_monitor", "secondary"),
        )
        acceptance.start(DATA_DIR, getattr(self.args,"startup",False))
        self.tray.start()
        self.root.after(30, self._poll_ui_events)
        self.root.after(200, self._schedule_poll)
        self.root.after(1200, self._tick_countdown)
        self.root.after(20000, self._schedule_update_check)
        if portable() and self.args.portable_update_health:
            token, _tag = self.args.portable_update_health
            folder = APP_DIR / portable_update.UPDATE_DIR
            self.root.after(2500, lambda: portable_update.write_json(folder / "health.json", {"token": token}))
        if portable():
            self.root.after(4500, self._report_update_result)
        if self.args.auto_exit_seconds and self.args.auto_exit_seconds > 0:
            self.root.after(int(self.args.auto_exit_seconds * 1000), self.shutdown)
        try:
            self.root.mainloop()
        finally:
            self.shutdown()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} v{__version__}")
    parser.add_argument("--version", action="store_true", help="显示版本号")
    parser.add_argument("--startup", action="store_true", help="由开机直接启动快捷方式启动")
    parser.add_argument("--doctor", action="store_true", help="运行完整环境与状态自检")
    parser.add_argument("--status", action="store_true", help="仅查询并打印当前 ChatGPT/Codex额度 状态")
    parser.add_argument("--once", action="store_true", help="执行一次额度检测并触发必要提醒")
    parser.add_argument("--test-notify", action="store_true", help="发送一条带快捷按钮的 Windows 原生测试通知")
    parser.add_argument("--watch-gpt", action="store_true", help="以轻量守护模式运行，检测到 GPT/Codex 启动时自动拉起界面")
    parser.add_argument("--restart", action="store_true", help="先结束旧的界面实例，再重新启动")
    parser.add_argument("--install-shortcuts", action="store_true", help="安装/更新开始菜单快捷方式")
    parser.add_argument("--install-follow-gpt", action="store_true", help="开启跟随 GPT/Codex 启动（写入开机守护快捷方式）")
    parser.add_argument("--uninstall-follow-gpt", action="store_true", help="取消跟随 GPT/Codex 启动")
    parser.add_argument("--install-autostart", action="store_true", help="开启开机直接启动")
    parser.add_argument("--uninstall-autostart", action="store_true", help="取消开机直接启动")
    parser.add_argument("--no-widget", action="store_true", help="启动时隐藏任务栏条与悬浮窗，仅驻留系统托盘")
    parser.add_argument("--compact", action="store_true", help="以精简胶囊模式启动悬浮窗")
    parser.add_argument("--auto-exit-seconds", type=float, default=0.0, help="调试用：运行指定秒数后自动退出")
    parser.add_argument("--apply-portable-update", help=argparse.SUPPRESS)
    parser.add_argument("--portable-update-health", nargs=2, help=argparse.SUPPRESS)
    return parser.parse_args()


def restore_card(api) -> bool:
    from tray import CMD_TOGGLE_POPUP, WM_COMMAND
    tray = api.FindWindowW("GPTQuotaReminderTrayWnd", None)
    card = api.FindWindowW("GPTQuotaGlassCardWnd", None)
    if not tray or not card:
        return False
    def owner(hwnd):
        pid = wintypes.DWORD()
        api.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value
    pid = owner(tray)
    if not pid or pid != owner(card):
        return False
    if api.IsWindowVisible(card):
        return True
    if not api.PostMessageW(tray, WM_COMMAND, CMD_TOGGLE_POPUP, 0):
        return False
    for _ in range(25):
        time.sleep(0.04)
        if api.IsWindowVisible(card):
            return True
    return False


def reopen_existing_card() -> bool:
    # Serialize simultaneous manual launches because the running v2.6.0 uses a toggle.
    lock = acquire_mutex(GUI_MUTEX_NAME + "_reopen")
    if not lock:
        return False
    try:
        api = ctypes.WinDLL("user32", use_last_error=True)
        api.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        api.FindWindowW.restype = wintypes.HWND
        api.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        api.IsWindowVisible.argtypes = [wintypes.HWND]
        api.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        return restore_card(api)
    finally:
        release_mutex(lock)


def main() -> int:
    args = parse_args()
    if args.version:
        print(f"{APP_NAME} v{__version__}")
        return 0

    update_mutex = GUI_MUTEX_NAME + portable_update.UPDATE_MUTEX_SUFFIX
    if args.apply_portable_update:
        if not portable() or APP_DIR.name != portable_update.UPDATE_DIR:
            return 1
        restart_watcher = _mutex_exists(WATCHER_MUTEX_NAME)
        update_lock = acquire_mutex(update_mutex)
        if update_lock is None:
            return 1
        try:
            target, restart_old = portable_update.apply_staged_update(
                APP_DIR, args.apply_portable_update, __version__,
                lambda: _mutex_exists(GUI_MUTEX_NAME) or _mutex_exists(WATCHER_MUTEX_NAME),
            )
        except Exception:
            result = portable_update.read_json(APP_DIR / "result.json")
            if result.get("status") == "rollback_failed":
                ctypes.windll.user32.MessageBoxW(None, f"自动回退失败。旧版备份位于：{APP_DIR / 'previous.exe'}", APP_NAME, 0x10)
            return 1
        finally:
            release_mutex(update_lock)
        if restart_old:
            portable_update.launch(target)
        if restart_watcher:
            portable_update.launch(target, "--watch-gpt")
        return 0
    if args.portable_update_health:
        token, tag = args.portable_update_health
        request = portable_update.read_json(APP_DIR / portable_update.UPDATE_DIR / "request.json")
        if (not portable() or not _mutex_exists(update_mutex) or request.get("token") != token
                or request.get("tag") != tag or tag != f"v{__version__}"):
            return 1

    cfg = load_config()
    try:
        logger = setup_logging()
        app_icon = ensure_app_icon(ASSETS_DIR)
        if portable() and not CONFIG_PATH.exists():
            save_config(cfg)
    except OSError:
        if not portable():
            raise
        ctypes.windll.user32.MessageBoxW(None, "无法写入配置或数据。请把 EXE 移到可写的独立文件夹后再打开。", APP_NAME, 0x10)
        return 1
    if portable() and (args.doctor or args.status):
        sys.stdout = (DATA_DIR / "diagnostics.txt").open("w", encoding="utf-8")

    if args.doctor:
        return run_doctor(cfg)

    if args.install_shortcuts:
        ok, msg = install_start_menu_shortcut(APP_DIR, app_icon)
        print(f"install-shortcuts: ok={ok} {msg}")
        return 0 if ok else 1

    if args.install_follow_gpt:
        ok, msg = install_follow_gpt(APP_DIR, app_icon)
        print(f"install-follow-gpt: ok={ok} {msg}")
        return 0 if ok else 1

    if args.uninstall_follow_gpt:
        ok, msg = uninstall_follow_gpt()
        print(f"uninstall-follow-gpt: ok={ok} {msg}")
        return 0 if ok else 1

    if args.install_autostart:
        ok, msg = install_autostart(APP_DIR, app_icon)
        print(f"install-autostart: ok={ok} {msg}")
        return 0 if ok else 1

    if args.uninstall_autostart:
        ok, msg = uninstall_autostart()
        print(f"uninstall-autostart: ok={ok} {msg}")
        return 0 if ok else 1

    if args.test_notify:
        ok, msg = send_toast_sync(
            title=f"{APP_NAME} v{__version__} · 测试通知",
            message="已合并 ChatGPT/Codex 与 Antigravity 双平台额度监控、并排任务栏与统一提醒。",
            level="info",
            sound_enabled=bool(cfg.get("sound_enabled", True)),
            icon_path=app_icon,
            actions=[("打开 Notion 交接页", NOTION_HANDOFF_URL), ("打开 Codex", CODEX_LAUNCH_URI)],
        )
        print(f"test-notify: ok={ok} {msg}")
        return 0 if ok else 1

    if args.watch_gpt:
        if portable() and _mutex_exists(update_mutex):
            return 0
        mutex = acquire_mutex(WATCHER_MUTEX_NAME)
        if mutex is None:
            logger.info("Watcher already running; exiting.")
            if sys.stdout is not None:
                print(f"{APP_NAME} v{__version__} 守护进程已在运行中。")
            return 0
        try:
            fgpt = cfg.get("follow_gpt", {})
            return run_watcher_loop(
                app_dir=APP_DIR,
                targets=list(fgpt.get("target_processes") or DEFAULT_TARGET_PROCESSES),
                check_interval_seconds=float(fgpt.get("check_interval_seconds", 3)),
                launch_if_running_on_start=bool(fgpt.get("launch_if_running_on_start", True)),
                logger=logger,
                gui_is_running_cb=lambda: _mutex_exists(GUI_MUTEX_NAME),
                manual_exit_flag=MANUAL_EXIT_FLAG,
                stop_requested=(lambda: _mutex_exists(update_mutex)) if portable() else None,
            )
        finally:
            release_mutex(mutex)

    reader = CodexQuotaReader(cfg.get("codex_home"))
    agy_cfg = cfg.get("agy", {})
    agy_reader = AgyQuotaReader(agy_cfg.get("snapshot_path"))
    now = dt.datetime.now().timestamp()
    if (args.status or args.once) and bool(cfg.get("codex_live_sync", True)):
        live_rl, _live_err = fetch_live_rate_limits(timeout=5.0)
        if live_rl is not None:
            reader.set_live_rate_limits(now, live_rl)

    if args.status:
        snap = reader.read_snapshot(now=now)
        if bool(agy_cfg.get("enabled", True)):
            agy_snap, _agy_res = read_best_agy_snapshot(
                cfg,
                agy_reader,
                now=now,
                allow_cli=bool(agy_cfg.get("cli_sync", True)),
                timeout=float(agy_cfg.get("cli_timeout_seconds", 20)),
            )
        else:
            agy_snap = None
        eng = ReminderEngine(STATE_PATH, cfg.get("low_thresholds", [20, 10]), int(cfg.get("reset_soon_minutes", 30)))
        print_status(
            snap,
            now,
            predictions=eng.get_predictions_detail(snap, now),
            agy_snapshot=agy_snap,
            agy_predictions=eng.get_agy_predictions_detail(agy_snap, now),
        )
        return 0 if (snap.available or (agy_snap and agy_snap.available)) else 1

    if args.once:
        snap = reader.read_snapshot(now=now)
        if bool(agy_cfg.get("enabled", True)):
            agy_snap, _agy_res = read_best_agy_snapshot(
                cfg,
                agy_reader,
                now=now,
                allow_cli=bool(agy_cfg.get("cli_sync", True)),
                timeout=float(agy_cfg.get("cli_timeout_seconds", 20)),
            )
        else:
            agy_snap = None
        eng = ReminderEngine(
            state_path=STATE_PATH,
            low_thresholds=cfg.get("low_thresholds", [20, 10]),
            reset_soon_minutes=int(cfg.get("reset_soon_minutes", 30)),
            reset_notify_grace_hours=float(cfg.get("reset_notify_grace_hours", 6)),
        )
        events = eng.evaluate(snap, now=now, muted=bool(cfg.get("muted", False)))
        if agy_snap is not None:
            events.extend(eng.evaluate_agy(agy_snap, now=now, muted=bool(cfg.get("muted", False))))
        print_status(
            snap,
            now,
            predictions=eng.get_predictions_detail(snap, now),
            agy_snapshot=agy_snap,
            agy_predictions=eng.get_agy_predictions_detail(agy_snap, now),
        )
        if not snap.available and not (agy_snap and agy_snap.available):
            return 1
        print(f"Triggered alerts: {len(events)}")
        for ev in events:
            ok, msg = send_toast_sync(
                title=ev.title,
                message=ev.message,
                level=ev.level,
                sound_enabled=bool(cfg.get("sound_enabled", True)),
                icon_path=app_icon,
                actions=actions_for_alert_kind(ev.kind, ev.source),
            )
            print(f"  -> [{ev.source}/{ev.kind}] ok={ok} {ev.title} | {ev.message} ({msg})")
        return 0

    if args.restart and not portable():
        stop_existing_gui(os.getpid())

    if not args.portable_update_health and _mutex_exists(update_mutex):
        return 0
    mutex = acquire_mutex(GUI_MUTEX_NAME)
    if mutex is None:
        if not (args.startup or args.no_widget):
            logger.info("Manual launch: existing card visible=%s", reopen_existing_card())
        else:
            logger.info("Background launch: keeping existing instance.")
        if sys.stdout is not None:
            print(f"{APP_NAME} v{__version__} 已在后台运行中。")
        return 0

    crash_fh = None
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        crash_fh = (DATA_DIR / "crash.log").open("a", encoding="utf-8")
        faulthandler.enable(file=crash_fh, all_threads=True)
    except OSError:
        crash_fh = None

    try:
        app = QuotaReminderApp(args, cfg, logger)
        app.run()
    finally:
        release_mutex(mutex)
        if crash_fh is not None:
            try:
                faulthandler.disable()
                crash_fh.close()
            except OSError:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
