from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agy_reader import (
    AgyGroup,
    AgySnapshot,
    friendly_group_name,
    normalize_plan_label,
    shorten_group_name,
)
from codex_reader import QuotaWindow

DEFAULT_AGY_CLI_PATH = Path.home() / ".local" / "bin" / "agy.exe"
AGY_CLI_SOURCE_KEY = "agy-cli"
AGY_CLI_SOURCE_LABEL = "agy.exe usage --json (官方实时)"
AGY_CLI_STALE_AFTER_SECONDS = 5 * 60.0
_CREATE_NO_WINDOW = 0x08000000
_MAX_VALID_TS = 4_102_444_800.0  # 2100-01-01T00:00:00Z
_EXE_CACHE_TTL_MISSING = 60.0
_cached_missing_at: float = -1e9
_cached_missing_cfg: str = ""

_AUTH_ERR_KEYWORDS = (
    "login",
    "sign in",
    "signin",
    "not logged",
    "logged out",
    "unauthenticated",
    "unauthorized",
    "credential",
    "re-auth",
    "reauth",
)
_NET_ERR_KEYWORDS = (
    "network",
    "timeout",
    "timed out",
    "connection",
    "dns",
    "offline",
    "unreachable",
    "dial ",
    "eof",
    "unavailable",
    "reset by peer",
)


@dataclass(frozen=True)
class AgyCliResult:
    snapshot: AgySnapshot | None
    error: str | None = None
    error_kind: str | None = None  # "missing" | "auth" | "network" | "timeout" | "parse" | "failed"
    elapsed_s: float = 0.0
    exe_path: str | None = None


def reset_exe_cache() -> None:
    global _cached_missing_at, _cached_missing_cfg
    _cached_missing_at = -1e9
    _cached_missing_cfg = ""


def find_agy_cli_executable(configured_path: str | Path | None = None) -> str | None:
    """Locate official Antigravity CLI binary without mutating PATH or scanning legacy temp dirs."""
    global _cached_missing_at, _cached_missing_cfg
    raw_cfg = str(configured_path or "").strip()
    if raw_cfg:
        cand = Path(os.path.expandvars(raw_cfg)).expanduser()
        return str(cand) if cand.is_file() else None

    now_m = time.monotonic()
    if _cached_missing_cfg == "" and _cached_missing_at > 0 and (now_m - _cached_missing_at) < _EXE_CACHE_TTL_MISSING:
        return None

    if DEFAULT_AGY_CLI_PATH.is_file():
        return str(DEFAULT_AGY_CLI_PATH)

    which = shutil.which("agy")
    if which and Path(which).is_file():
        return which

    _cached_missing_at = now_m
    _cached_missing_cfg = ""
    return None


def parse_reset_timestamp(val: Any) -> float | None:
    """Parse RFC3339/ISO timestamp (naive treated as UTC) or Unix seconds/milliseconds safely."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        fval = float(val)
        if not math.isfinite(fval) or fval <= 0:
            return None
        if fval >= 1e11:
            fval /= 1000.0
        if fval <= 0 or fval >= _MAX_VALID_TS:
            return None
        return fval
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        if s.endswith("Z") or s.endswith("z"):
            s = s[:-1] + "+00:00"
        try:
            parsed = dt.datetime.fromisoformat(s)
        except (ValueError, OverflowError, OSError):
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        try:
            ts = parsed.timestamp()
        except (ValueError, OverflowError, OSError):
            return None
        if not math.isfinite(ts) or ts <= 0 or ts >= _MAX_VALID_TS:
            return None
        return ts
    return None


def _parse_remaining_percent(bucket: dict[str, Any]) -> float | None:
    """Extract remaining % strictly from known fields without guessing or defaulting unknown to 0/100."""
    rem_frac = bucket.get("remaining_fraction")
    if rem_frac is not None:
        if isinstance(rem_frac, bool) or not isinstance(rem_frac, (int, float)):
            return None
        fv = float(rem_frac)
        if not math.isfinite(fv) or fv < 0.0 or fv > 1.0:
            return None
        return round(fv * 100.0, 1)

    rem_pct = bucket.get("remaining_percent")
    if rem_pct is not None:
        if isinstance(rem_pct, bool) or not isinstance(rem_pct, (int, float)):
            return None
        fv = float(rem_pct)
        if not math.isfinite(fv) or fv < 0.0 or fv > 100.0:
            return None
        return round(fv, 1)

    used_frac = bucket.get("used_fraction")
    if used_frac is not None:
        if isinstance(used_frac, bool) or not isinstance(used_frac, (int, float)):
            return None
        fv = float(used_frac)
        if not math.isfinite(fv) or fv < 0.0 or fv > 1.0:
            return None
        return round(max(0.0, min(100.0, (1.0 - fv) * 100.0)), 1)

    used_pct = bucket.get("used_percent")
    if used_pct is not None:
        if isinstance(used_pct, bool) or not isinstance(used_pct, (int, float)):
            return None
        fv = float(used_pct)
        if not math.isfinite(fv) or fv < 0.0 or fv > 100.0:
            return None
        return round(max(0.0, min(100.0, 100.0 - fv)), 1)

    return None


def _map_window_spec(bucket: dict[str, Any]) -> tuple[str, str, str, int] | None:
    raw_win = str(bucket.get("window") or "").strip().lower()
    if raw_win in ("5h", "five_hour", "5_hour", "fivehour"):
        return ("primary", "5小时额度", "5h", 300)
    if raw_win in ("weekly", "week", "7d", "seven_day"):
        return ("secondary", "7天额度", "周", 10080)
    return None


def _derive_group_id(raw_name: str, buckets: list[Any], idx: int) -> str:
    for b in buckets:
        if not isinstance(b, dict):
            continue
        bid = str(b.get("id") or "").strip().lower()
        if bid:
            stripped = re.sub(r"[-_](5h|five[-_]?hour|weekly|week|7d)$", "", bid)
            if stripped:
                return stripped
    low = raw_name.strip().lower()
    if "gemini" in low:
        return "gemini"
    if "claude" in low or "3p" in low:
        return "3p"
    slug = re.sub(r"[^a-z0-9]+", "-", low).strip("-")
    return slug or f"group-{idx}"


def _extract_explicit_plan(cdata: dict[str, Any], payload: dict[str, Any]) -> str | None:
    """Only accept explicit structured plan/tier keys; never regex-guess from prose descriptions."""
    for container in (cdata, payload):
        if not isinstance(container, dict):
            continue
        for key in ("plan", "plan_name", "planName", "tier", "user_tier", "userTier"):
            val = container.get(key)
            if isinstance(val, dict):
                val = val.get("name") or val.get("preferredName") or val.get("id")
            norm = normalize_plan_label(val)
            if norm:
                return norm
    return None


def parse_agy_cli_usage(
    payload: Any,
    observed_ts: float | None = None,
    source_path: str = AGY_CLI_SOURCE_LABEL,
) -> tuple[AgySnapshot | None, str | None]:
    """Parse sanitized quota fields from official `agy usage --json` output without retaining raw JSON."""
    if not isinstance(payload, dict):
        return None, "官方 CLI 输出结构异常"

    status = str(payload.get("status") or "").strip().upper()
    if status != "SUCCESS":
        return None, f"官方 CLI 状态异常 ({status or 'UNKNOWN'})"

    cmd = payload.get("command")
    if not isinstance(cmd, dict) or str(cmd.get("name") or "").strip().lower() != "usage":
        return None, "官方 CLI 未返回 usage 数据"

    cdata = cmd.get("data")
    if not isinstance(cdata, dict):
        return None, "官方 CLI 缺少额度数据字段"

    raw_groups = cdata.get("groups")
    if not isinstance(raw_groups, list):
        return None, "官方 CLI 缺少额度分组字段"

    ts_obs = float(observed_ts) if (observed_ts is not None and observed_ts > 0) else dt.datetime.now().timestamp()
    groups: list[AgyGroup] = []
    seen_group_ids: set[str] = set()

    for idx, rg in enumerate(raw_groups):
        if not isinstance(rg, dict):
            continue
        raw_name = str(rg.get("name") or "").strip()
        buckets = rg.get("buckets")
        if not isinstance(buckets, list):
            continue
        gid = _derive_group_id(raw_name, buckets, idx)
        if gid in seen_group_ids:
            gid = f"{gid}-{idx}"
        seen_group_ids.add(gid)

        windows: dict[str, QuotaWindow] = {}
        for bucket in buckets:
            if not isinstance(bucket, dict):
                continue
            if bucket.get("disabled") is True or bucket.get("available") is False:
                continue
            spec = _map_window_spec(bucket)
            if spec is None:
                continue
            dst_key, label, short_lbl, wmins = spec
            if dst_key in windows:
                continue
            rem_pct = _parse_remaining_percent(bucket)
            if rem_pct is None:
                continue
            used_pct = round(max(0.0, min(100.0, 100.0 - rem_pct)), 1)
            resets_at = parse_reset_timestamp(bucket.get("reset_time"))
            expired = bool(resets_at is not None and ts_obs >= resets_at)
            secs_left = (resets_at - ts_obs) if (resets_at is not None and not expired) else None
            windows[dst_key] = QuotaWindow(
                key=dst_key,
                label=label,
                short_label=short_lbl,
                window_minutes=wmins,
                raw_used_percent=used_pct,
                raw_remaining_percent=rem_pct,
                resets_at=resets_at,
                reset_elapsed=expired,
                display_remaining_percent=100.0 if expired else rem_pct,
                seconds_until_reset=secs_left,
            )

        if windows:
            groups.append(
                AgyGroup(
                    id=gid,
                    name=friendly_group_name(raw_name, gid),
                    short_name=shorten_group_name(raw_name, gid),
                    windows=windows,
                )
            )

    if not groups:
        return None, "官方 CLI 暂无可用额度窗口"

    plan_type = _extract_explicit_plan(cdata, payload)
    snap = AgySnapshot(
        available=True,
        observed_ts=ts_obs,
        stale=False,
        plan_type=plan_type,
        groups=groups,
        source_path=source_path,
        source=AGY_CLI_SOURCE_KEY,
    )
    return snap, None


def _classify_cli_failure(returncode: int, stderr_text: str, stdout_text: str) -> tuple[str, str]:
    """Map CLI exit failure to safe, non-sensitive error message and category."""
    blob = f"{stderr_text}\n{stdout_text}".lower()
    if any(k in blob for k in _AUTH_ERR_KEYWORDS):
        return "auth", "Antigravity CLI 登录已失效，需手动重新授权"
    if any(k in blob for k in _NET_ERR_KEYWORDS):
        return "network", "Antigravity CLI 网络暂不可用"
    return "failed", f"Antigravity CLI 查询失败 (exit={returncode})"


def _terminate_proc(proc: subprocess.Popen[str]) -> None:
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.communicate(timeout=2.0)
                return
            except subprocess.TimeoutExpired:
                proc.kill()
        proc.communicate(timeout=1.0)
    except Exception:
        pass


def fetch_agy_cli_usage_result(
    agy_exe: str | None = None,
    configured_path: str | Path | None = None,
    timeout: float = 20.0,
    use_no_server: bool = True,
) -> AgyCliResult:
    """Invoke official `agy.exe usage --json` in a hidden window with zero shell usage and strict cleanup."""
    exe = agy_exe or find_agy_cli_executable(configured_path)
    if not exe:
        return AgyCliResult(snapshot=None, error="未找到官方 agy.exe", error_kind="missing")

    cmd = [exe]
    if use_no_server:
        cmd.append("--no-server")
    cmd.extend(["usage", "--json"])

    proc: subprocess.Popen[str] | None = None
    t0 = time.monotonic()
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_CREATE_NO_WINDOW,
            startupinfo=si,
        )
        stdout_txt, stderr_txt = proc.communicate(timeout=max(2.0, float(timeout)))
        elapsed = time.monotonic() - t0
    except subprocess.TimeoutExpired:
        if proc is not None:
            _terminate_proc(proc)
        return AgyCliResult(
            snapshot=None,
            error="Antigravity CLI 查询超时",
            error_kind="timeout",
            elapsed_s=time.monotonic() - t0,
            exe_path=exe,
        )
    except OSError:
        if proc is not None:
            _terminate_proc(proc)
        return AgyCliResult(
            snapshot=None,
            error="无法启动官方 agy.exe",
            error_kind="missing",
            elapsed_s=time.monotonic() - t0,
            exe_path=exe,
        )
    except Exception:
        if proc is not None:
            _terminate_proc(proc)
        return AgyCliResult(
            snapshot=None,
            error="Antigravity CLI 执行异常",
            error_kind="failed",
            elapsed_s=time.monotonic() - t0,
            exe_path=exe,
        )

    if proc.returncode != 0:
        kind, msg = _classify_cli_failure(proc.returncode, stderr_txt or "", stdout_txt or "")
        return AgyCliResult(snapshot=None, error=msg, error_kind=kind, elapsed_s=elapsed, exe_path=exe)

    raw = (stdout_txt or "").strip()
    if not raw:
        return AgyCliResult(snapshot=None, error="官方 CLI 返回为空", error_kind="parse", elapsed_s=elapsed, exe_path=exe)

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        kind, msg = _classify_cli_failure(0, stderr_txt or "", raw)
        if kind == "auth":
            return AgyCliResult(snapshot=None, error=msg, error_kind="auth", elapsed_s=elapsed, exe_path=exe)
        return AgyCliResult(snapshot=None, error="官方 CLI JSON 格式异常", error_kind="parse", elapsed_s=elapsed, exe_path=exe)

    snap, parse_err = parse_agy_cli_usage(data, observed_ts=dt.datetime.now().timestamp())
    if snap is None:
        return AgyCliResult(
            snapshot=None,
            error=parse_err or "官方 CLI 解析失败",
            error_kind="parse",
            elapsed_s=elapsed,
            exe_path=exe,
        )
    return AgyCliResult(snapshot=snap, error=None, error_kind=None, elapsed_s=elapsed, exe_path=exe)


def fetch_agy_cli_usage(
    agy_exe: str | None = None,
    configured_path: str | Path | None = None,
    timeout: float = 20.0,
    use_no_server: bool = True,
) -> tuple[AgySnapshot | None, str | None]:
    res = fetch_agy_cli_usage_result(
        agy_exe=agy_exe,
        configured_path=configured_path,
        timeout=timeout,
        use_no_server=use_no_server,
    )
    return res.snapshot, res.error
