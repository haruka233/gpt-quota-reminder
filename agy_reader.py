from __future__ import annotations

import datetime as dt
import json
import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from codex_reader import QuotaWindow, parse_iso_timestamp


DEFAULT_AGY_SNAPSHOT_PATH = Path(os.path.expandvars(r"%LOCALAPPDATA%\AntigravityPulse\quota_snapshot.json"))
STALE_AFTER_SECONDS = 10 * 60.0
CYCLE_MATCH_TOLERANCE_SECONDS = 120.0


def normalize_plan_label(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    low = s.lower()
    if "ultra" in low:
        return "ULTRA"
    if "pro" in low:
        return "PRO"
    if "enterprise" in low:
        return "ENT"
    if "team" in low:
        return "TEAM"
    if "free" in low or "individual" in low:
        return "FREE"
    cleaned = s.replace("Google AI ", "").replace("google ai ", "").strip().upper()[:12]
    return cleaned or None


def shorten_group_name(name: str, gid: str = "") -> str:
    raw = (name or gid or "AGY").strip()
    low = raw.lower()
    if "gemini" in low:
        return "Gem"
    if "claude" in low:
        return "Cla"
    if "gpt" in low:
        return "GPT"
    if "argon" in low:
        return "Arg"
    if "pro" in low:
        return "Pro"
    if "flash" in low:
        return "Fls"
    clean = raw.replace(" ", "")
    return clean[:4] if len(clean) > 4 else clean


def friendly_group_name(name: str, gid: str = "") -> str:
    raw = (name or gid or "Antigravity").strip()
    low = raw.lower()
    if "claude" in low and "gpt" in low:
        return "Claude/GPT"
    if "gemini" in low:
        return "Gemini"
    return raw


def compact_group_label(name: str, gid: str = "") -> str:
    raw = (name or gid or "AGY").strip()
    low = raw.lower()
    if "gemini" in low:
        return "Gemini"
    if "claude" in low:
        return "Claude"
    return friendly_group_name(raw, gid)[:8]


def select_agy_group(snapshot: AgySnapshot | None, preferred_id: str | None) -> tuple[AgyGroup | None, int]:
    """Select active Antigravity group by id (or alias like 'claude'/'gemini'); return (group, index)."""
    if snapshot is None or not snapshot.available or not snapshot.groups:
        return None, 0
    pref = (preferred_id or "").strip().lower()
    if pref and pref != "all":
        for idx, g in enumerate(snapshot.groups):
            if g.id.lower() == pref:
                return g, idx
        for idx, g in enumerate(snapshot.groups):
            if pref in g.name.lower() or pref in g.short_name.lower():
                return g, idx
    return snapshot.groups[0], 0


@dataclass
class AgyGroup:
    id: str
    name: str
    short_name: str
    windows: dict[str, QuotaWindow] = field(default_factory=dict)

    @property
    def primary(self) -> QuotaWindow | None:
        return self.windows.get("primary")

    @property
    def secondary(self) -> QuotaWindow | None:
        return self.windows.get("secondary")

    @property
    def headline_window(self) -> QuotaWindow | None:
        """Pick the tighter/shorter active window for compact taskbar display."""
        if self.primary is not None:
            return self.primary
        return self.secondary


@dataclass
class AgySnapshot:
    available: bool
    observed_ts: float = 0.0
    stale: bool = False
    plan_type: str | None = None
    groups: list[AgyGroup] = field(default_factory=list)
    source_path: str | None = None
    error: str | None = None
    source: str = "pulse"


def snapshots_share_cycle(a: AgySnapshot | None, b: AgySnapshot | None, tolerance: float = CYCLE_MATCH_TOLERANCE_SECONDS) -> bool:
    """Return True when two snapshots share at least one matching (group, window, reset_at) cycle."""
    if a is None or b is None or not a.available or not b.available:
        return False
    b_resets: dict[tuple[str, str], float] = {}
    for g in b.groups:
        for wkey, w in g.windows.items():
            if w.resets_at is not None and w.resets_at > 0:
                b_resets[(g.id.lower(), wkey)] = w.resets_at
    for g in a.groups:
        for wkey, w in g.windows.items():
            if w.resets_at is not None and w.resets_at > 0:
                other = b_resets.get((g.id.lower(), wkey))
                if other is not None and abs(w.resets_at - other) <= tolerance:
                    return True
    return False


def _has_dated_reset(snap: AgySnapshot | None) -> bool:
    if snap is None or not snap.available:
        return False
    return any(w.resets_at is not None and w.resets_at > 0 for g in snap.groups for w in g.windows.values())


def _is_snapshot_stale(snap: AgySnapshot, now: float, stale_after: float) -> bool:
    return bool(snap.stale or (snap.observed_ts > 0 and (now - snap.observed_ts) > stale_after))


def select_best_agy_snapshot(
    cli_snapshot: AgySnapshot | None,
    pulse_snapshot: AgySnapshot | None,
    last_good_snapshot: AgySnapshot | None,
    now: float,
    cli_error: str | None = None,
    cli_stale_after: float = 5 * 60.0,
    pulse_stale_after: float = STALE_AFTER_SECONDS,
) -> tuple[AgySnapshot, AgySnapshot | None]:
    """Choose best Antigravity snapshot without mixing accounts or letting stale data overwrite newer observations.

    Returns (active_snapshot, updated_last_good_snapshot).
    """
    cli_present = cli_snapshot is not None and cli_snapshot.available
    cli_ok = bool(cli_present and cli_snapshot is not None and not _is_snapshot_stale(cli_snapshot, now, cli_stale_after))
    pulse_ok = pulse_snapshot is not None and pulse_snapshot.available
    last_ok = last_good_snapshot is not None and last_good_snapshot.available

    # When official CLI snapshot exists but is stale, keep it only as last_good candidate if newer
    if cli_present and not cli_ok and cli_snapshot is not None:
        if not last_ok or (
            last_good_snapshot is not None
            and cli_snapshot.observed_ts > last_good_snapshot.observed_ts + 1.0
        ):
            last_good_snapshot = cli_snapshot
            last_ok = True

    if cli_ok:
        assert cli_snapshot is not None
        # Never let an older CLI timestamp overwrite a newer observation of the same source
        if (
            last_ok
            and last_good_snapshot is not None
            and last_good_snapshot.source == cli_snapshot.source
            and cli_snapshot.observed_ts > 0
            and last_good_snapshot.observed_ts > cli_snapshot.observed_ts + 1.0
        ):
            cli_stale_final = _is_snapshot_stale(last_good_snapshot, now, cli_stale_after)
            kept = replace(last_good_snapshot, stale=cli_stale_final, error=cli_error)
            return kept, kept

        # Only inherit plan badge when the trusted donor snapshot shares a reset cycle (no identity reads)
        plan_type = cli_snapshot.plan_type
        if not plan_type:
            if pulse_ok and pulse_snapshot is not None and pulse_snapshot.plan_type:
                if snapshots_share_cycle(cli_snapshot, pulse_snapshot) or (
                    not _has_dated_reset(cli_snapshot) and not _has_dated_reset(pulse_snapshot)
                ):
                    plan_type = pulse_snapshot.plan_type
            elif last_ok and last_good_snapshot is not None and last_good_snapshot.plan_type:
                if snapshots_share_cycle(cli_snapshot, last_good_snapshot):
                    plan_type = last_good_snapshot.plan_type

        chosen = replace(cli_snapshot, stale=False, plan_type=plan_type, error=None)
        return chosen, chosen

    # Official CLI unavailable -> evaluate fallback pulse snapshot conservatively
    if pulse_ok:
        assert pulse_snapshot is not None
        pulse_stale = _is_snapshot_stale(pulse_snapshot, now, pulse_stale_after)
        allow_pulse = True
        if last_ok and last_good_snapshot is not None:
            if pulse_snapshot.observed_ts > 0 and last_good_snapshot.observed_ts > 0:
                if pulse_snapshot.observed_ts < last_good_snapshot.observed_ts - 1.0:
                    allow_pulse = False
                elif (
                    last_good_snapshot.source != pulse_snapshot.source
                    and _has_dated_reset(last_good_snapshot)
                    and _has_dated_reset(pulse_snapshot)
                    and not snapshots_share_cycle(last_good_snapshot, pulse_snapshot)
                    and (pulse_snapshot.observed_ts - last_good_snapshot.observed_ts) < 120.0
                ):
                    # Avoid silently switching to an unrelated account snapshot within the same window
                    allow_pulse = False
        if allow_pulse:
            plan_type = pulse_snapshot.plan_type
            if not plan_type and last_ok and last_good_snapshot is not None and last_good_snapshot.plan_type:
                if snapshots_share_cycle(pulse_snapshot, last_good_snapshot):
                    plan_type = last_good_snapshot.plan_type
            chosen = replace(pulse_snapshot, stale=pulse_stale, plan_type=plan_type, error=None if not pulse_stale else cli_error)
            return chosen, chosen

    # Neither fresh CLI nor newer fallback is available -> retain last reliable observation with real timestamp
    if last_ok and last_good_snapshot is not None:
        max_age = cli_stale_after if last_good_snapshot.source == "agy-cli" else pulse_stale_after
        stale_flag = _is_snapshot_stale(last_good_snapshot, now, max_age)
        kept = replace(last_good_snapshot, stale=stale_flag, error=cli_error or last_good_snapshot.error)
        return kept, last_good_snapshot

    err_msg = cli_error or (pulse_snapshot.error if pulse_snapshot is not None else None) or "待同步 Antigravity 额度"
    src_path = pulse_snapshot.source_path if pulse_snapshot is not None else None
    return AgySnapshot(available=False, source_path=src_path, error=err_msg, source="none"), last_good_snapshot


class AgyQuotaReader:
    """Read sanitized quota snapshot exported by the user's Antigrative Dashboard sidecar."""

    def __init__(self, snapshot_path: str | Path | None = None) -> None:
        if snapshot_path and str(snapshot_path).strip():
            self.snapshot_path = Path(os.path.expandvars(str(snapshot_path))).expanduser()
        else:
            self.snapshot_path = DEFAULT_AGY_SNAPSHOT_PATH
        self._last_mtime_ns: int = -1
        self._last_size: int = -1
        self._last_data: dict[str, Any] | None = None

    def _load_json(self) -> tuple[dict[str, Any] | None, str | None]:
        if not self.snapshot_path.exists():
            return None, "待重启 Antigravity 同步"
        try:
            st = self.snapshot_path.stat()
        except OSError:
            return None, "无法读取 Antigravity 快照"
        if self._last_data is not None and st.st_mtime_ns == self._last_mtime_ns and st.st_size == self._last_size:
            return self._last_data, None
        try:
            data = json.loads(self.snapshot_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            return None, "Antigravity 快照格式异常"
        if not isinstance(data, dict):
            return None, "Antigravity 快照格式异常"
        self._last_mtime_ns = st.st_mtime_ns
        self._last_size = st.st_size
        self._last_data = data
        return data, None

    def read_snapshot(self, now: float | None = None) -> AgySnapshot:
        ts_now = now if now is not None else dt.datetime.now().timestamp()
        data, err = self._load_json()
        if data is None:
            return AgySnapshot(available=False, source_path=str(self.snapshot_path), error=err)

        obs_ts = 0.0
        ms_raw = data.get("updatedAtMs")
        if isinstance(ms_raw, (int, float)) and ms_raw > 0:
            obs_ts = float(ms_raw) / 1000.0
        elif isinstance(data.get("updatedAt"), str):
            obs_ts = parse_iso_timestamp(data.get("updatedAt"))

        raw_groups = data.get("groups")
        if not isinstance(raw_groups, list):
            return AgySnapshot(
                available=False,
                observed_ts=obs_ts,
                source_path=str(self.snapshot_path),
                error="Antigravity 暂无额度池数据",
            )

        groups: list[AgyGroup] = []
        for idx, rg in enumerate(raw_groups):
            if not isinstance(rg, dict):
                continue
            gid = str(rg.get("id") or f"group-{idx}").strip()
            gname = friendly_group_name(str(rg.get("name") or ""), gid)
            gshort = shorten_group_name(str(rg.get("name") or ""), gid)
            raw_wins = rg.get("windows") if isinstance(rg.get("windows"), dict) else {}
            windows: dict[str, QuotaWindow] = {}
            for src_key, dst_key, label, short_lbl, wmins in (
                ("5h", "primary", "5小时额度", "5h", 300),
                ("weekly", "secondary", "7天额度", "周", 10080),
            ):
                rw = raw_wins.get(src_key)
                if not isinstance(rw, dict) or rw.get("available") is not True or rw.get("disabled") is True:
                    continue
                rem_raw = rw.get("remaining")
                if not isinstance(rem_raw, (int, float)):
                    continue
                rem_frac = max(0.0, min(1.0, float(rem_raw)))
                rem_pct = round(rem_frac * 100.0, 1)
                used_pct = round(max(0.0, min(100.0, 100.0 - rem_pct)), 1)
                ra_str = rw.get("resetAt")
                resets_at = parse_iso_timestamp(ra_str) if isinstance(ra_str, str) else 0.0
                resets_at_opt = resets_at if resets_at > 0 else None
                expired = bool(resets_at_opt is not None and ts_now >= resets_at_opt)
                secs_left = (resets_at_opt - ts_now) if (resets_at_opt is not None and not expired) else None
                windows[dst_key] = QuotaWindow(
                    key=dst_key,
                    label=label,
                    short_label=short_lbl,
                    window_minutes=wmins,
                    raw_used_percent=used_pct,
                    raw_remaining_percent=rem_pct,
                    resets_at=resets_at_opt,
                    reset_elapsed=expired,
                    display_remaining_percent=100.0 if expired else rem_pct,
                    seconds_until_reset=secs_left,
                )
            if windows:
                groups.append(AgyGroup(id=gid, name=gname, short_name=gshort, windows=windows))

        if not groups:
            return AgySnapshot(
                available=False,
                observed_ts=obs_ts,
                source_path=str(self.snapshot_path),
                error="Antigravity 暂无可用额度窗口",
            )

        plan_type = normalize_plan_label(data.get("plan"))

        stale = bool(obs_ts > 0 and (ts_now - obs_ts) > STALE_AFTER_SECONDS)
        return AgySnapshot(
            available=True,
            observed_ts=obs_ts,
            stale=stale,
            plan_type=plan_type,
            groups=groups,
            source_path=str(self.snapshot_path),
            source="pulse",
        )
