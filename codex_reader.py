from __future__ import annotations

import datetime as dt
import json
from version import __version__
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


TAIL_CHUNK_BYTES = 512 * 1024
MAX_TAIL_EXPAND_BYTES = 4 * 1024 * 1024
COLD_SCAN_FILE_LIMIT = 40
ARCHIVED_SCAN_INTERVAL_SECONDS = 60.0


def parse_iso_timestamp(ts: str | None) -> float:
    if not ts or not isinstance(ts, str):
        return 0.0
    try:
        normalized = ts.strip()
        if normalized.endswith("Z"):
            normalized = normalized[:-1] + "+00:00"
        return dt.datetime.fromisoformat(normalized).timestamp()
    except (ValueError, OverflowError, OSError):
        return 0.0


def format_window_labels(window_key: str, window_minutes: int | None) -> tuple[str, str]:
    if isinstance(window_minutes, (int, float)) and window_minutes > 0:
        mins = int(round(window_minutes))
        if mins % 1440 == 0:
            days = mins // 1440
            if days == 7:
                return "7天额度", "周"
            return f"{days}天额度", f"{days}d"
        if mins % 60 == 0:
            hours = mins // 60
            return f"{hours}小时额度", f"{hours}h"
        return f"{mins}分钟额度", f"{mins}m"
    if window_key == "primary":
        return "主窗口额度", "主"
    return "次窗口额度", "次"


def format_duration(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    days, rem = divmod(sec, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days > 0:
        return f"{days}天{hours:02d}小时{minutes:02d}分"
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_duration_compact(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    days, rem = divmod(sec, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days > 0:
        return f"{days}天{hours}h"
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_duration_short(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    if sec >= 86400:
        days = sec // 86400
        hours = (sec % 86400) // 3600
        return f"{days}d{hours}h"
    if sec >= 3600:
        hours = sec // 3600
        minutes = (sec % 3600) // 60
        return f"{hours}h{minutes:02d}m"
    if sec >= 60:
        return f"{sec // 60}m"
    return f"{sec}s"


def format_reset_time(resets_at: float | None, now: float | None = None) -> str:
    if not resets_at:
        return "未知"
    local_tz = dt.datetime.now().astimezone().tzinfo
    target = dt.datetime.fromtimestamp(resets_at, tz=local_tz)
    ref = dt.datetime.fromtimestamp(now if now is not None else dt.datetime.now().timestamp(), tz=local_tz)
    if target.date() == ref.date():
        return target.strftime("%H:%M")
    if (target.date() - ref.date()).days == 1:
        return f"明天 {target.strftime('%H:%M')}"
    return target.strftime("%m-%d %H:%M")


@dataclass
class QuotaWindow:
    key: str  # "primary" | "secondary"
    label: str
    short_label: str
    window_minutes: int | None
    raw_used_percent: float
    raw_remaining_percent: float
    resets_at: float | None
    reset_elapsed: bool
    display_remaining_percent: float
    seconds_until_reset: float | None

    @property
    def cycle_id(self) -> str:
        return str(int(self.resets_at)) if self.resets_at else "no_reset"


MAX_SAMPLE_POINTS_PER_FILE = 80
CYCLE_JITTER_SECONDS = 60.0


def _merge_cycle_samples(raw_points: list[tuple[float, float]]) -> list[list[float]]:
    """Keep time-ordered, non-decreasing (used_percent) samples so stale replays never distort slope."""
    if not raw_points:
        return []
    ordered = sorted(raw_points, key=lambda item: (item[0], item[1]))
    cleaned: list[list[float]] = []
    max_used = -1.0
    for ts, used in ordered:
        if ts <= 0:
            continue
        if used < max_used - 0.05:
            continue
        if cleaned and abs(used - cleaned[-1][1]) < 0.05:
            continue
        max_used = max(max_used, used)
        cleaned.append([round(ts, 1), round(used, 1)])
    return cleaned[-30:]


@dataclass
class QuotaSnapshot:
    available: bool
    limit_id: str | None = None
    plan_type: str | None = None
    observed_ts: float = 0.0
    source_file: str | None = None
    windows: dict[str, QuotaWindow] = field(default_factory=dict)
    recent_samples: dict[str, list[list[float]]] = field(default_factory=dict)
    credits_has_credits: bool | None = None
    credits_unlimited: bool | None = None
    credits_balance: str | None = None
    rate_limit_reached_type: str | None = None
    spend_control_reached: bool | None = None
    error: str | None = None

    @property
    def primary(self) -> QuotaWindow | None:
        return self.windows.get("primary")

    @property
    def secondary(self) -> QuotaWindow | None:
        return self.windows.get("secondary")


def _extract_rate_limits_from_text(
    text: str,
) -> tuple[dict[str, tuple[float, dict[str, Any]]], dict[str, list[tuple[float, float, float | None]]]]:
    """Return latest rate_limits dict per limit_id and per-window historical points (ts, used, resets_at)."""
    latest: dict[str, tuple[float, dict[str, Any]]] = {}
    points: dict[str, list[tuple[float, float, float | None]]] = {}
    for line in text.splitlines():
        if "rate_limits" not in line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            continue
        rl = payload.get("rate_limits")
        if not isinstance(rl, dict):
            continue
        for key in ("primary", "secondary"):
            rw = rl.get(key)
            if not isinstance(rw, dict):
                continue
            used = rw.get("used_percent")
            if type(used) not in (int, float) or not 0 <= used <= 100:
                rl[key] = None
                continue
            for field, maximum in (("resets_at", 253402214400), ("window_minutes", 5256000)):
                val = rw.get(field)
                if type(val) not in (int, float) or not 0 < val < maximum:
                    rw[field] = None
        lid = str(rl.get("limit_id") or "unknown")
        has_window = isinstance(rl.get("primary"), dict) or isinstance(rl.get("secondary"), dict)
        key = lid if has_window else f"{lid}::__meta__"
        ts = parse_iso_timestamp(obj.get("timestamp"))
        prev = latest.get(key)
        if prev is None or ts >= prev[0]:
            latest[key] = (ts, rl)
        if has_window and ts > 0:
            for wkey in ("primary", "secondary"):
                rw = rl.get(wkey)
                if not isinstance(rw, dict) or rw.get("used_percent") is None:
                    continue
                used = max(0.0, min(100.0, float(rw["used_percent"])))
                ra_raw = rw.get("resets_at")
                ra = float(ra_raw) if isinstance(ra_raw, (int, float)) and ra_raw > 0 else None
                pkey = f"{lid}:{wkey}"
                points.setdefault(pkey, []).append((ts, used, ra))
    for pkey, plist in points.items():
        if len(plist) > MAX_SAMPLE_POINTS_PER_FILE:
            points[pkey] = plist[-MAX_SAMPLE_POINTS_PER_FILE:]
    return latest, points


def _read_tail_text(path: Path, size: int, tail_bytes: int) -> str:
    with path.open("rb") as f:
        if size > tail_bytes:
            f.seek(size - tail_bytes)
            raw = f.read(tail_bytes)
            # Drop potentially truncated first line
            nl = raw.find(b"\n")
            if nl != -1:
                raw = raw[nl + 1 :]
        else:
            raw = f.read()
    return raw.decode("utf-8", errors="replace")


LIVE_SOURCE_LABEL = "codex app-server (实时)"
LIVE_STALE_SECONDS = 90.0
_CREATE_NO_WINDOW = 0x08000000
_cached_codex_exe: tuple[float, str | None] = (0.0, None)


def find_codex_executable(cache_ttl: float = 600.0) -> str | None:
    """Locate official local codex.exe without probing credentials or auth files."""
    global _cached_codex_exe
    now_m = time.monotonic()
    if _cached_codex_exe[0] > 0 and (now_m - _cached_codex_exe[0]) < cache_ttl and _cached_codex_exe[1]:
        if Path(_cached_codex_exe[1]).exists():
            return _cached_codex_exe[1]
    which = shutil.which("codex")
    if which:
        _cached_codex_exe = (now_m, which)
        return which
    try:
        win_apps = Path(r"C:\Program Files\WindowsApps")
        if win_apps.exists():
            cands = sorted(
                win_apps.glob("OpenAI.Codex_*/app/resources/codex.exe"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if cands:
                exe = str(cands[0])
                _cached_codex_exe = (now_m, exe)
                return exe
    except OSError:
        pass
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "(Get-Process codex -ErrorAction SilentlyContinue | Select-Object -First 1).Path",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=_CREATE_NO_WINDOW,
            startupinfo=si,
        )
        exe = (proc.stdout or "").strip()
        if exe and Path(exe).exists():
            _cached_codex_exe = (now_m, exe)
            return exe
    except Exception:
        pass
    _cached_codex_exe = (now_m, None)
    return None


def _normalize_live_window(rw: object) -> dict[str, Any] | None:
    if not isinstance(rw, dict):
        return None
    used = rw.get("usedPercent")
    if used is None:
        used = rw.get("used_percent")
    if type(used) not in (int, float) or not 0 <= used <= 100:
        return None
    mins = rw.get("windowDurationMins")
    if mins is None:
        mins = rw.get("window_minutes")
    ra = rw.get("resetsAt")
    if ra is None:
        ra = rw.get("resets_at")
    return {
        "used_percent": max(0.0, min(100.0, float(used))),
        "window_minutes": int(mins) if type(mins) in (int, float) and 0 < mins < 5256000 else None,
        "resets_at": float(ra) if type(ra) in (int, float) and 0 < ra < 253402214400 else None,
    }


def _normalize_live_rate_limits(result: dict[str, Any]) -> dict[str, Any] | None:
    """Convert official codex app-server camelCase rateLimits payload into snake_case; drops accountId."""
    if not isinstance(result, dict):
        return None
    by_id = result.get("rateLimitsByLimitId")
    rl_raw: dict[str, Any] | None = None
    if isinstance(by_id, dict) and isinstance(by_id.get("codex"), dict):
        rl_raw = by_id["codex"]
    elif isinstance(result.get("rateLimits"), dict):
        rl_raw = result["rateLimits"]
    if rl_raw is None:
        return None
    primary = _normalize_live_window(rl_raw.get("primary"))
    secondary = _normalize_live_window(rl_raw.get("secondary"))
    if primary is None and secondary is None:
        return None
    credits_raw = rl_raw.get("credits") if isinstance(rl_raw.get("credits"), dict) else {}
    return {
        "limit_id": str(rl_raw.get("limitId") or rl_raw.get("limit_id") or "codex"),
        "plan_type": rl_raw.get("planType") or rl_raw.get("plan_type"),
        "primary": primary,
        "secondary": secondary,
        "credits": {
            "has_credits": credits_raw.get("hasCredits", credits_raw.get("has_credits")),
            "unlimited": credits_raw.get("unlimited"),
            "balance": credits_raw.get("balance"),
        },
        "rate_limit_reached_type": rl_raw.get("rateLimitReachedType", rl_raw.get("rate_limit_reached_type")),
        "spend_control_reached": rl_raw.get("spendControlReached", rl_raw.get("spend_control_reached")),
    }


def fetch_live_rate_limits(codex_exe: str | None = None, timeout: float = 6.0) -> tuple[dict[str, Any] | None, str | None]:
    """Read live account rate limits via official `codex app-server` stdio JSON-RPC (no auth file access)."""
    exe = codex_exe or find_codex_executable()
    if not exe:
        return None, "未找到 codex.exe"
    proc: subprocess.Popen[str] | None = None
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        proc = subprocess.Popen(
            [exe, "app-server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_CREATE_NO_WINDOW,
            startupinfo=si,
        )
        assert proc.stdin is not None and proc.stdout is not None
        for payload in (
            {"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "gpt_quota_reminder", "version": __version__}}},
            {"id": 2, "method": "account/rateLimits/read", "params": {}},
        ):
            proc.stdin.write(json.dumps(payload) + "\n")
        proc.stdin.flush()

        deadline = time.monotonic() + max(1.0, float(timeout))
        result_box: list[tuple[dict[str, Any] | None, str | None]] = []

        def _reader() -> None:
            try:
                assert proc is not None and proc.stdout is not None
                while time.monotonic() < deadline:
                    line = proc.stdout.readline()
                    if not line:
                        break
                    try:
                        msg = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(msg, dict) or msg.get("id") != 2:
                        continue
                    if "error" in msg:
                        result_box.append((None, str(msg.get("error"))))
                        return
                    norm = _normalize_live_rate_limits(msg.get("result") or {})
                    if norm is None:
                        result_box.append((None, "实时额度响应为空"))
                    else:
                        result_box.append((norm, None))
                    return
            except Exception as exc:
                result_box.append((None, str(exc)))

        t = threading.Thread(target=_reader, daemon=True)
        t.start()
        t.join(timeout=max(0.5, deadline - time.monotonic()))
        if result_box:
            return result_box[0]
        return None, "实时接口超时"
    except Exception as exc:
        return None, str(exc)
    finally:
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


class CodexQuotaReader:
    def __init__(self, codex_home: str | Path | None = None) -> None:
        if codex_home and str(codex_home).strip():
            self.codex_home = Path(os.path.expandvars(str(codex_home))).expanduser()
        else:
            self.codex_home = Path(os.path.expandvars(r"%USERPROFILE%\.codex"))
        # Cache: path_str -> (mtime_ns, size, latest_map, points_map)
        self._cache: dict[
            str,
            tuple[
                int,
                int,
                dict[str, tuple[float, dict[str, Any]]],
                dict[str, list[tuple[float, float, float | None]]],
            ],
        ] = {}
        self._archived_files_cache: list[tuple[float, int, int, Path]] = []
        self._archived_scanned_at: float = -1e9
        self.archived_scan_count: int = 0
        self._live_lock = threading.Lock()
        self._live_rl: tuple[float, dict[str, Any]] | None = None

    def set_live_rate_limits(self, obs_ts: float, normalized_rl: dict[str, Any] | None) -> None:
        with self._live_lock:
            self._live_rl = (float(obs_ts), normalized_rl) if normalized_rl else None

    def get_live_rate_limits(self) -> tuple[float, dict[str, Any]] | None:
        with self._live_lock:
            return self._live_rl

    def _scan_dir_entries(self, root: Path) -> list[tuple[float, int, int, Path]]:
        out: list[tuple[float, int, int, Path]] = []
        if not root.exists():
            return out
        for p in root.rglob("*.jsonl"):
            try:
                st = p.stat()
            except OSError:
                continue
            out.append((st.st_mtime, st.st_mtime_ns, st.st_size, p))
        return out

    def _iter_session_files(self, include_archived: bool = False) -> list[tuple[float, int, int, Path]]:
        entries = self._scan_dir_entries(self.codex_home / "sessions")
        now_m = time.monotonic()
        if include_archived or (now_m - self._archived_scanned_at) >= ARCHIVED_SCAN_INTERVAL_SECONDS:
            self._archived_files_cache = self._scan_dir_entries(self.codex_home / "archived_sessions")
            self._archived_scanned_at = now_m
            self.archived_scan_count += 1
        if self._archived_files_cache:
            entries.extend(self._archived_files_cache)
        entries.sort(key=lambda item: item[0], reverse=True)
        return entries

    def _scan_file(
        self, path: Path, mtime_ns: int, size: int
    ) -> tuple[dict[str, tuple[float, dict[str, Any]]], dict[str, list[tuple[float, float, float | None]]]]:
        key = str(path)
        cached = self._cache.get(key)
        if cached and cached[0] == mtime_ns and cached[1] == size:
            return cached[2], cached[3]

        found: dict[str, tuple[float, dict[str, Any]]] = {}
        points: dict[str, list[tuple[float, float, float | None]]] = {}
        # Expand tail progressively so huge rollout files stay fast
        for chunk in (TAIL_CHUNK_BYTES, MAX_TAIL_EXPAND_BYTES):
            try:
                text = _read_tail_text(path, size, chunk)
            except OSError:
                return (cached[2], cached[3]) if cached else ({}, {})
            found, points = _extract_rate_limits_from_text(text)
            if any(not k.endswith("::__meta__") for k in found) or size <= chunk:
                break

        # If a file had valid entries previously and the latest tail only added non-window lines,
        # keep previous valid entries merged so we never regress.
        if cached:
            merged = dict(cached[2])
            for k, (ts, rl) in found.items():
                prev = merged.get(k)
                if prev is None or ts >= prev[0]:
                    merged[k] = (ts, rl)
            found = merged
            merged_pts = {k: list(v) for k, v in cached[3].items()}
            for k, plist in points.items():
                seen = set(merged_pts.get(k, []))
                combined = list(merged_pts.get(k, []))
                for item in plist:
                    if item not in seen:
                        combined.append(item)
                        seen.add(item)
                combined.sort(key=lambda x: x[0])
                merged_pts[k] = combined[-MAX_SAMPLE_POINTS_PER_FILE:]
            points = merged_pts

        self._cache[key] = (mtime_ns, size, found, points)
        return found, points

    def read_snapshot(self, now: float | None = None) -> QuotaSnapshot:
        ts_now = now if now is not None else dt.datetime.now().timestamp()
        try:
            files = self._iter_session_files(include_archived=False)
        except OSError:
            files = []

        best_by_id: dict[str, tuple[float, str, dict[str, Any]]] = {}
        # Collect candidates per (limit_id, window_key) across recent files so stale session replays
        # with lower used_percent inside the SAME resets_at cycle can never overwrite higher actual usage.
        win_candidates: dict[tuple[str, str], list[tuple[float, str, dict[str, Any]]]] = {}
        pts_by_key: dict[tuple[str, str], list[tuple[float, float, float | None]]] = {}
        best_meta: tuple[float, dict[str, Any]] | None = None
        seen_paths: set[str] = set()

        for idx, (_, mtime_ns, size, path) in enumerate(files):
            if idx >= COLD_SCAN_FILE_LIMIT and best_by_id:
                break
            seen_paths.add(str(path))
            try:
                found, points = self._scan_file(path, mtime_ns, size)
            except (OSError, ValueError, TypeError, OverflowError, RecursionError):
                continue
            for k, (ev_ts, rl) in found.items():
                if k.endswith("::__meta__"):
                    if best_meta is None or ev_ts >= best_meta[0]:
                        best_meta = (ev_ts, rl)
                    continue
                prev = best_by_id.get(k)
                if prev is None or ev_ts >= prev[0]:
                    best_by_id[k] = (ev_ts, path.name, rl)
                for wkey in ("primary", "secondary"):
                    rw = rl.get(wkey)
                    if isinstance(rw, dict) and rw.get("used_percent") is not None:
                        win_candidates.setdefault((k, wkey), []).append((ev_ts, path.name, rw))
            for pk, plist in points.items():
                if ":" in pk:
                    lid_p, wkey_p = pk.split(":", 1)
                    pts_by_key.setdefault((lid_p, wkey_p), []).extend(plist)

        # Clean cache entries for deleted files (keep reasonable bound)
        if len(self._cache) > 200:
            for stale in list(self._cache.keys()):
                if stale not in seen_paths:
                    del self._cache[stale]

        # Overlay fresh live app-server rate limits (authoritative over stale rollout logs)
        live_entry = self.get_live_rate_limits()
        live_fresh = False
        live_lid: str | None = None
        live_obs_ts = 0.0
        live_rl: dict[str, Any] | None = None
        if live_entry is not None:
            l_ts, l_rl = live_entry
            if l_ts > 0 and -2 <= ts_now - l_ts <= LIVE_STALE_SECONDS and isinstance(l_rl, dict):
                live_fresh = True
                live_obs_ts = l_ts
                live_rl = l_rl
                live_lid = str(l_rl.get("limit_id") or "codex")
                prev_b = best_by_id.get(live_lid)
                if prev_b is None or l_ts >= prev_b[0]:
                    best_by_id[live_lid] = (l_ts, LIVE_SOURCE_LABEL, l_rl)
                for wkey in ("primary", "secondary"):
                    rw = l_rl.get(wkey)
                    if isinstance(rw, dict) and rw.get("used_percent") is not None:
                        ra_raw = rw.get("resets_at")
                        ra = float(ra_raw) if isinstance(ra_raw, (int, float)) and ra_raw > 0 else None
                        pts_by_key.setdefault((live_lid, wkey), []).append((l_ts, float(rw["used_percent"]), ra))

        if not best_by_id:
            return QuotaSnapshot(available=False, error="近期会话中尚未发现可用的额度窗口数据")

        # Prefer "codex" limit_id if available; otherwise pick the newest limit_id with valid windows.
        if "codex" in best_by_id:
            chosen_id = "codex"
        else:
            chosen_id = max(best_by_id.items(), key=lambda item: item[1][0])[0]

        obs_ts, source_file, rl = best_by_id[chosen_id]
        windows: dict[str, QuotaWindow] = {}
        recent_samples: dict[str, list[list[float]]] = {}
        best_win_obs_ts = 0.0
        best_win_source = source_file

        for wkey in ("primary", "secondary"):
            use_live = bool(
                live_fresh
                and live_rl is not None
                and live_lid == chosen_id
                and isinstance(live_rl.get(wkey), dict)
                and live_rl[wkey].get("used_percent") is not None
            )
            if live_fresh and live_lid == chosen_id and not use_live:
                # Missing windows in a successful response are unavailable.
                continue
            # A later line in one session can replay an older usage value.
            # Preserve the peak only within the chosen cycle and since the last
            # authoritative reading, never across an official correction.
            histories = pts_by_key.get((chosen_id, wkey), [])
            if use_live and live_rl is not None:
                chosen_ts, chosen_src, raw_w = live_obs_ts, LIVE_SOURCE_LABEL, live_rl[wkey]
                reset = raw_w.get("resets_at")
                # Only newer consumption in this cycle, or a confirmed rollover.
                # A subsequent official observation can always correct the estimate.
                if reset:
                    newer = []
                    for stamp, src, win in win_candidates.get((chosen_id, wkey), []):
                        end = win.get("resets_at")
                        if not end or not live_obs_ts < stamp <= ts_now or end <= ts_now:
                            continue
                        if win.get("window_minutes") != raw_w.get("window_minutes"):
                            continue
                        if reset <= stamp and end > reset + CYCLE_JITTER_SECONDS:
                            newer.append((stamp, src, win))
                        elif reset > ts_now and abs(end-reset) <= CYCLE_JITTER_SECONDS and win["used_percent"] > raw_w["used_percent"]:
                            newer.append((stamp, src, dict(win, resets_at=reset)))
                    for stamp, used, end in histories:
                        if (end and live_obs_ts < stamp <= ts_now < reset and
                                abs(end - reset) <= CYCLE_JITTER_SECONDS and used > raw_w["used_percent"]):
                            newer.append((stamp, "local session", dict(raw_w, used_percent=used)))
                    if newer:
                        chosen_ts, chosen_src, raw_w = max(newer, key=lambda x: (x[2]["used_percent"], x[0]))
            else:
                cands = win_candidates.get((chosen_id, wkey), [])
                if not cands:
                    continue
                dated_resets = [
                    float(rw["resets_at"])
                    for _, _, rw in cands
                    if isinstance(rw.get("resets_at"), (int, float)) and float(rw["resets_at"]) > 0
                ]
                latest_ra = max(dated_resets) if dated_resets else None
                if latest_ra is not None:
                    same_cycle = [
                        item
                        for item in cands
                        if isinstance(item[2].get("resets_at"), (int, float))
                        and abs(float(item[2]["resets_at"]) - latest_ra) <= CYCLE_JITTER_SECONDS
                    ]
                    chosen_ts, chosen_src, raw_w = max(
                        same_cycle,
                        key=lambda item: (float(item[2]["used_percent"]), item[0]),
                    )
                else:
                    chosen_ts, chosen_src, raw_w = max(cands, key=lambda item: (item[0], float(item[2]["used_percent"])))

            chosen_reset = raw_w.get("resets_at")
            if not use_live and chosen_reset:
                peaks = [(u, ts) for ts, u, end in histories if end and ts <= ts_now
                         and abs(end - chosen_reset) <= CYCLE_JITTER_SECONDS]
                if peaks:
                    peak, peak_ts = max(peaks)
                    if peak > raw_w["used_percent"]:
                        raw_w = dict(raw_w, used_percent=peak)
                        chosen_ts, chosen_src = peak_ts, "local session"

            if chosen_ts >= best_win_obs_ts:
                best_win_obs_ts = chosen_ts
                best_win_source = chosen_src

            used = max(0.0, min(100.0, float(raw_w["used_percent"])))
            remaining = round(max(0.0, min(100.0, 100.0 - used)), 1)
            win_mins_raw = raw_w.get("window_minutes")
            win_mins = int(win_mins_raw) if isinstance(win_mins_raw, (int, float)) else None
            ra_raw = raw_w.get("resets_at")
            resets_at = float(ra_raw) if isinstance(ra_raw, (int, float)) and ra_raw > 0 else None
            reset_elapsed = bool(resets_at is not None and ts_now >= resets_at)
            secs_left = (resets_at - ts_now) if (resets_at is not None and not reset_elapsed) else None
            display_rem = 100.0 if reset_elapsed else remaining
            label, short_label = format_window_labels(wkey, win_mins)
            windows[wkey] = QuotaWindow(
                key=wkey,
                label=label,
                short_label=short_label,
                window_minutes=win_mins,
                raw_used_percent=round(used, 1),
                raw_remaining_percent=remaining,
                resets_at=resets_at,
                reset_elapsed=reset_elapsed,
                display_remaining_percent=display_rem,
                seconds_until_reset=secs_left,
            )

            raw_pts = pts_by_key.get((chosen_id, wkey), [])
            if resets_at is not None:
                cyc_pts = [
                    (t, u)
                    for t, u, r in raw_pts
                    if r is not None and abs(r - resets_at) <= CYCLE_JITTER_SECONDS
                ]
            else:
                cyc_pts = [(t, u) for t, u, _ in raw_pts]
            cleaned = _merge_cycle_samples(cyc_pts)
            if cleaned:
                recent_samples[wkey] = cleaned

        credits = rl.get("credits") if isinstance(rl.get("credits"), dict) else {}
        final_obs_ts = best_win_obs_ts or obs_ts
        meta_rl = best_meta[1] if (best_meta and best_meta[0] >= final_obs_ts) else rl

        return QuotaSnapshot(
            available=bool(windows),
            limit_id=chosen_id,
            plan_type=str(rl.get("plan_type") or meta_rl.get("plan_type") or "").strip() or None,
            observed_ts=final_obs_ts,
            source_file=best_win_source,
            windows=windows,
            recent_samples=recent_samples,
            credits_has_credits=credits.get("has_credits"),
            credits_unlimited=credits.get("unlimited"),
            credits_balance=str(credits.get("balance")) if credits.get("balance") is not None else None,
            rate_limit_reached_type=meta_rl.get("rate_limit_reached_type"),
            spend_control_reached=rl.get("spend_control_reached"),
        )
