from __future__ import annotations

import datetime as dt
import json
import math
import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from codex_reader import QuotaSnapshot, QuotaWindow, format_reset_time
from agy_reader import AgySnapshot


MAX_SAMPLES_PER_CYCLE = 360
SAMPLE_WINDOW_SECONDS = 45 * 60
SAMPLE_WINDOW_LONG_SECONDS = 24 * 3600
SAMPLE_MIN_GAP_SECONDS = 60.0
MIN_PREDICTION_SPAN_SECONDS = 60.0
MIN_PREDICTION_USED_DELTA = 1.0
MIN_LONG_PREDICTION_SPAN_SECONDS = 30 * 60.0
MIN_LONG_PREDICTION_USED_DELTA = 2.0


@dataclass(frozen=True)
class WindowPrediction:
    window_key: str
    burn_rate_per_hour: float
    seconds_to_empty: float | None
    will_exhaust_before_reset: bool
    projected_remaining_at_reset: float
    sample_count: int
    last_change: float | None = None


REST_HOURS = 8.0
LONG_RECENCY_HALF_LIFE_SECONDS = 3 * 3600.0
SHORT_CYCLE_SECONDS = 5 * 3600.0
MIN_SHORT_BUDGET_SECONDS = 1800.0
SHORT_LOW_REM_TRUST_PERCENT = 5.0


def _clean_monotonic_samples(samples: list[list[float]] | None) -> list[tuple[float, float]]:
    if not samples:
        return []
    ordered = sorted(((float(t), float(u)) for t, u in samples if len((t, u)) == 2), key=lambda x: x[0])
    clean: list[tuple[float, float]] = []
    max_u = -1.0
    for t, u in ordered:
        if u < max_u - 0.05:
            continue
        if clean and abs(u - clean[-1][1]) < 0.05:
            continue
        max_u = max(max_u, u)
        clean.append((t, u))
    return clean


def _interp_sample(points: list[tuple[float, float]], target_ts: float) -> float | None:
    if len(points) < 2 or target_ts < points[0][0] or target_ts > points[-1][0]:
        return None
    for (ta, ua), (tb, ub) in zip(points, points[1:]):
        if ta <= target_ts <= tb:
            if tb <= ta:
                return ub
            return ua + (ub - ua) * (target_ts - ta) / (tb - ta)
    return None


def infer_rest_shift(samples: list[list[float]] | None, now: float | None = None) -> float:
    """Infer recurring multi-night rest shift (hours relative to 00:00-08:00) from >=2 quiet nights."""
    clean = _clean_monotonic_samples(samples)
    if len(clean) < 4:
        return 0.0
    shifts_by_night: dict[dt.date, float] = {}
    for (ta, _), (tb, _) in zip(clean, clean[1:]):
        if now is not None and tb > now + 60:
            continue
        gap = tb - ta
        if gap < 5 * 3600 or gap > 18 * 3600:
            continue
        mid_dt = dt.datetime.fromtimestamp((ta + tb) / 2.0)
        mid_h = mid_dt.hour + mid_dt.minute / 60.0
        if 10.0 <= mid_h < 20.0:
            continue
        start_dt = dt.datetime.fromtimestamp(ta)
        start_h = start_dt.hour + start_dt.minute / 60.0
        night_date = start_dt.date()
        if start_h >= 18.0:
            night_date += dt.timedelta(days=1)
            start_h -= 24.0
        elif start_h > 6.0:
            continue
        end_dt = dt.datetime.fromtimestamp(tb)
        end_h = end_dt.hour + end_dt.minute / 60.0
        if end_dt.date() > night_date:
            end_h += 24.0 * (end_dt.date() - night_date).days
        # Combine bedtime offset (vs 00:00) and wake offset (vs REST_HOURS) when gap spans night
        est_shift = 0.5 * (start_h + (end_h - REST_HOURS))
        shifts_by_night[night_date] = max(-2.0, min(4.0, est_shift))
    if len(shifts_by_night) < 2:
        return 0.0
    vals = sorted(shifts_by_night.values())
    mid = len(vals) // 2
    return vals[mid] if len(vals) % 2 == 1 else 0.5 * (vals[mid - 1] + vals[mid])


def estimate_weekly_per_short_ratio(
    short_samples: list[list[float]] | None,
    week_samples: list[list[float]] | None,
    short_resets_at: float | None = None,
) -> float | None:
    """Estimate how many weekly % are consumed per 1% of a 5h quota from overlapping samples."""
    sp = _clean_monotonic_samples(short_samples)
    wp = _clean_monotonic_samples(week_samples)
    if short_resets_at is not None and sp:
        cycle_start = short_resets_at - SHORT_CYCLE_SECONDS
        sp_cycle = [(t, u) for t, u in sp if cycle_start - 300.0 <= t <= short_resets_at + 60.0]
        if len(sp_cycle) >= 2:
            sp = sp_cycle
    if len(sp) < 2 or len(wp) < 2:
        return None
    lo = max(sp[0][0], wp[0][0])
    hi = min(sp[-1][0], wp[-1][0])
    if hi - lo < 900.0:
        return None
    s0, s1 = _interp_sample(sp, lo), _interp_sample(sp, hi)
    w0, w1 = _interp_sample(wp, lo), _interp_sample(wp, hi)
    if s0 is None or s1 is None or w0 is None or w1 is None:
        return None
    ds = s1 - s0
    dw = w1 - w0
    if ds < 10.0 or dw < 1.5:
        return None
    ratio = dw / ds
    if not (0.01 <= ratio <= 1.0):
        return None
    return ratio


def _estimate_short_cycle_budget(
    short: QuotaWindow,
    short_samples: list[list[float]] | None,
    short_last_change: float | None,
) -> float | None:
    """Estimate active seconds a full 5h quota lasts using elapsed cycle time and used %."""
    if short.window_minutes != 300 or not short.resets_at:
        return None
    used = short.raw_used_percent
    if used < 10.0:
        return None
    cycle_start = short.resets_at - SHORT_CYCLE_SECONDS
    last_t = short_last_change
    if last_t is None and short_samples:
        clean = _clean_monotonic_samples(short_samples)
        in_cycle = [t for t, _ in clean if cycle_start - 300.0 <= t <= short.resets_at + 60.0]
        if in_cycle:
            last_t = in_cycle[-1]
    if last_t is None or last_t <= cycle_start:
        return None
    active_elapsed = min(SHORT_CYCLE_SECONDS, last_t - cycle_start)
    if active_elapsed < 900.0:
        return None
    return max(MIN_SHORT_BUDGET_SECONDS, min(SHORT_CYCLE_SECONDS, active_elapsed * 100.0 / used))


def rest_window(now, last):
    """Estimate this night's start only. Never treat daytime inactivity as sleep."""
    if last is None or last > now or now-last > 14*3600:
        return None
    local = dt.datetime.fromtimestamp(last)
    hour = local.hour + local.minute/60
    midnight = local.replace(hour=0,minute=0,second=0,microsecond=0)
    if hour >= 21:
        midnight += dt.timedelta(days=1)
        # Only infer an earlier bedtime after an actual quiet interval.
        shift = max(-2.0,min(0.0,hour+0.5-24)) * min(1.0,max(0.0,(now-last-1800)/3600))
    elif hour < 5:
        shift = min(4.5,hour+0.5)
    elif hour < 10:
        # A morning quota change is evidence of waking up.
        shift = min(0.0,hour-REST_HOURS-1)
    else:
        return None
    return midnight.date(),shift


def activity_weight(timestamp: float, window=None, default_shift: float = 0.0) -> float:
    """Eight-hour soft rest interval with symmetric one-hour transitions."""
    local = dt.datetime.fromtimestamp(timestamp)
    hour = local.hour + local.minute/60 + local.second/3600
    date = local.date()
    if hour >= 18:
        date += dt.timedelta(days=1)
        hour -= 24
    if window and date == window[0]:
        hour -= window[1]
    elif default_shift:
        hour -= default_shift
    rest = max(0.0,min(1.0,(hour+1)/2,(REST_HOURS+1-hour)/2))
    return 1.0-0.9*rest


def weighted_time(start, end, default_shift: float = 0.0):
    total = 0.0
    window = rest_window(end,start) if end-start >= 3600 else None
    while start < end:
        stop = min(end, start + 900)
        total += (stop-start)*activity_weight((start+stop)/2,window,default_shift=default_shift)
        start = stop
    return total


def estimate_prediction_from_samples(
    samples: list[list[float]] | None,
    current_used: float,
    seconds_until_reset: float | None,
    window_key: str = "primary",
    window_minutes: int | None = None,
    now: float | None = None,
    idle_pause: bool = False,
    rest_shift: float = 0.0,
) -> WindowPrediction | None:
    """Estimate burn rate, depletion ETA, and projected remaining % at reset via regression."""
    if not samples or len(samples) < 2:
        return None
    if current_used >= 100 or current_used <= 0.0 or (seconds_until_reset is not None and seconds_until_reset <= 0):
        return None

    clean = _clean_monotonic_samples(samples)
    if len(clean) < 2:
        return None

    t_last = clean[-1][0]
    max_u = clean[-1][1]
    is_long = (window_minutes or 0) >= 1440
    horizon = SAMPLE_WINDOW_LONG_SECONDS if is_long else SAMPLE_WINDOW_SECONDS
    # No changes are recorded while idle. Age estimates against wall time.
    clock = max(t_last, now) if now is not None else t_last
    wobble_tol = 1.0 if is_long else 0.5
    if clock - t_last >= horizon or current_used < max_u - wobble_tol:
        return None
    cutoff = clock - horizon
    recent = [(t, u) for t, u in clean if t >= cutoff]
    if len(recent) < 2:
        return None

    span = recent[-1][0] - recent[0][0]
    delta = recent[-1][1] - recent[0][1]
    min_span = MIN_LONG_PREDICTION_SPAN_SECONDS if is_long else MIN_PREDICTION_SPAN_SECONDS
    min_delta = MIN_LONG_PREDICTION_USED_DELTA if is_long else MIN_PREDICTION_USED_DELTA
    if span < min_span or delta < min_delta:
        return None

    # Weighted least squares slope (percent / second), shifted for numerical stability
    t0 = recent[0][0]
    xs = [t - t0 for t, _ in recent]
    idle = clock - t_last
    ws = [1.0] * len(recent)
    if is_long:
        # Count observed bursts at full rate. Compress long quiet overnight gaps.
        xs = [0.0]
        for (a,_), (b,_) in zip(recent,recent[1:]):
            xs.append(xs[-1] + (b-a if b-a <= 3600 else weighted_time(a,b,default_shift=rest_shift)))
        span = xs[-1]
        if span < min_span:
            return None
        # Forced cooldown waiting at the 5h limit is NOT voluntary idle.
        idle = 0.0 if idle_pause else weighted_time(t_last,clock,default_shift=rest_shift)
        # Apply gentle recency weighting once we have enough multi-point history.
        if len(recent) >= 3 and span > 3600.0:
            xn = xs[-1]
            decay = math.log(2.0) / LONG_RECENCY_HALF_LIFE_SECONDS
            ws = [math.exp(-decay * (xn - x)) for x in xs]
    ys = [u for _, u in recent]
    sw = sum(ws)
    mx = sum(w * x for w, x in zip(ws, xs)) / sw
    my = sum(w * y for w, y in zip(ws, ys)) / sw
    denom = sum(w * (x - mx) ** 2 for w, x in zip(ws, xs))
    if denom <= 0:
        return None
    slope = sum(w * (x - mx) * (y - my) for w, x, y in zip(ws, xs, ys)) / denom
    if slope <= 1e-6:
        return None

    # Gradually reduce the extrapolated rate during voluntary inactivity.
    slope *= span / (span + idle)
    rate_per_hour = round(slope * 3600.0, 1)
    if rate_per_hour <= 0:
        return None
    rem_now = max(0.0, 100.0 - current_used)
    secs_to_empty = rem_now / slope
    will_exhaust = bool(
        seconds_until_reset is not None and seconds_until_reset > 0 and secs_to_empty < seconds_until_reset
    )
    proj_used = current_used + slope * max(0.0, seconds_until_reset or 0.0)
    proj_rem = round(max(0.0, min(100.0, 100.0 - proj_used)), 1)
    if (not will_exhaust) and rem_now > 0 and proj_rem == 0.0:
        proj_rem = 0.1
    return WindowPrediction(
        window_key=window_key,
        burn_rate_per_hour=rate_per_hour,
        seconds_to_empty=secs_to_empty,
        will_exhaust_before_reset=will_exhaust,
        projected_remaining_at_reset=proj_rem,
        sample_count=len(recent),
        last_change=t_last,
    )


def limit_weekly(
    preds: dict[str, WindowPrediction],
    windows: dict[str, QuotaWindow],
    now: float,
    short_samples: list[list[float]] | None = None,
    week_samples: list[list[float]] | None = None,
    rest_shift: float = 0.0,
) -> None:
    """Convert weekly demand to wall time, accounting for soft rest and rolling 5h limits."""
    short, week = windows.get("primary"), windows.get("secondary")
    p, weekly = preds.get("primary"), preds.get("secondary")
    if week and week.raw_remaining_percent <= 0 and (not week.resets_at or week.resets_at > now):
        preds.pop("primary", None)
        return
    if not (week and weekly and weekly.seconds_to_empty and
            (week.window_minutes or 0) >= 1440 and week.resets_at and week.resets_at > now):
        return
    cycle = SHORT_CYCLE_SECONDS
    demand = weekly.seconds_to_empty
    w_rate = week.raw_remaining_percent / demand if demand > 0 else 0.0
    boundary: float | None = None
    budget = available = cycle
    ratio = (
        estimate_weekly_per_short_ratio(short_samples, week_samples, short.resets_at if short else None)
        if short and short.window_minutes == 300
        else None
    )
    if short and short.window_minutes == 300:
        cycle_budget = _estimate_short_cycle_budget(short, short_samples, p.last_change if p else None)
        if short.resets_at and short.resets_at > now:
            boundary = short.resets_at
            if short.raw_remaining_percent <= 0:
                available = 0.0
                if cycle_budget is not None:
                    budget = cycle_budget
            else:
                if p and p.seconds_to_empty and p.seconds_to_empty > 0:
                    available = p.seconds_to_empty
                    if short.raw_remaining_percent >= SHORT_LOW_REM_TRUST_PERCENT:
                        budget = min(cycle, available * 100.0 / short.raw_remaining_percent)
                    elif cycle_budget is not None:
                        budget = cycle_budget
                elif cycle_budget is not None:
                    budget = cycle_budget
                    available = budget * short.raw_remaining_percent / 100.0
                if ratio is not None and w_rate > 0:
                    curr_cap = (short.raw_remaining_percent * ratio) / w_rate
                    available = min(available, max(0.0, curr_cap))
        elif short.resets_at is not None:
            # Elapsed short window is awaiting sync calibration; keep weekly prediction alive
            # as a fresh rolling 5h window instead of flashing blank.
            boundary = None
            if cycle_budget is not None and short.raw_used_percent >= 50.0:
                budget = available = cycle_budget
        else:
            # Unused rolling 5h window (e.g., reset_time is None) starts on next active use.
            boundary = None
    if ratio is not None and w_rate > 0:
        cycle_cap = (100.0 * ratio) / w_rate
        budget = min(budget, max(MIN_SHORT_BUDGET_SECONDS, cycle_cap))
    if boundary is None and short and short.window_minutes == 300 and (
        short.resets_at is None or short.resets_at <= now
    ):
        available = budget

    last = max(weekly.last_change or -1e12, (p.last_change if p else None) or -1e12)
    window = rest_window(now,last)
    # Accumulate usable time once, cutting intervals at each actual reset.
    # Future rolling 5h windows only begin ticking once active consumption resumes.
    cursor, consumed, usable, eta = now, 0.0, 0.0, None
    end = min(now+10*86400, week.resets_at+86400)
    while cursor < end:
        if boundary is not None and cursor >= boundary:
            available = budget
            boundary = None
        stop = min(cursor+900, end)
        if boundary is not None:
            stop = min(stop, boundary)
        if cursor < week.resets_at:
            stop = min(stop,week.resets_at)
        mid = (cursor+stop)/2
        # Recent observed consumption overrides the night prior, then fades.
        active = max(0.0,min(1.0,(last+3600-mid)/1800))
        weight = max(activity_weight(mid,window,default_shift=rest_shift),active)
        if boundary is None and available > 0 and weight >= 0.5:
            boundary = cursor + cycle
            stop = min(stop, boundary)
            mid = (cursor+stop)/2
            active = max(0.0,min(1.0,(last+3600-mid)/1800))
            weight = max(activity_weight(mid,window,default_shift=rest_shift),active)
        work = min(available,(stop-cursor)*weight)
        if eta is None and consumed+work >= demand:
            eta = cursor-now + (demand-consumed)/weight
        consumed += work
        available -= work
        if boundary is None and available <= 1e-6:
            boundary = stop + cycle
        if stop <= week.resets_at:
            usable = consumed
        if stop >= week.resets_at and eta is not None:
            break
        cursor = stop
    horizon = week.resets_at - now
    will_exhaust = eta is not None and eta < horizon
    remaining = 0.0 if will_exhaust else week.raw_remaining_percent * max(0.0, 1.0 - usable / demand)
    proj_rem = round(remaining, 1)
    if (not will_exhaust) and remaining > 0.0 and proj_rem == 0.0:
        proj_rem = 0.1
    preds["secondary"] = replace(weekly, seconds_to_empty=eta,
                                 will_exhaust_before_reset=will_exhaust,
                                 projected_remaining_at_reset=proj_rem)


def estimate_depletion_from_samples(
    samples: list[list[float]] | None,
    current_used: float,
    seconds_until_reset: float | None,
) -> float | None:
    """Estimate seconds until used_percent reaches 100%, ONLY if earlier than reset."""
    if seconds_until_reset is None or seconds_until_reset <= 0:
        return None
    pred = estimate_prediction_from_samples(samples, current_used, seconds_until_reset)
    if pred is not None and pred.will_exhaust_before_reset:
        return pred.seconds_to_empty
    return None


@dataclass
class AlertEvent:
    kind: str  # "low_20" | "low_10" | "reset_soon" | "reset_done" | "combined"
    level: str  # "info" | "warning" | "critical"
    title: str
    message: str
    window_key: str
    cycle_id: str
    created_at: float
    source: str = "codex"


class ReminderEngine:
    def __init__(
        self,
        state_path: Path,
        low_thresholds: list[int] | None = None,
        reset_soon_minutes: int = 30,
        reset_notify_grace_hours: float = 6.0,
    ) -> None:
        self.state_path = Path(state_path)
        thresholds = sorted({int(x) for x in (low_thresholds or [20, 10]) if 0 <= int(x) <= 100}, reverse=True)
        self.low_thresholds = thresholds
        self.reset_soon_seconds = max(60, int(reset_soon_minutes) * 60)
        self.reset_notify_grace_seconds = max(300.0, float(reset_notify_grace_hours) * 3600.0)
        self.state: dict[str, Any] = self._load_state()

    def _load_state(self) -> dict[str, Any]:
        if not self.state_path.exists():
            return {"windows": {}, "history": []}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("windows", {})
                data.setdefault("history", [])
                return data
        except (OSError, json.JSONDecodeError):
            pass
        return {"windows": {}, "history": []}

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def _is_stale_idle_entry(self, entry: dict[str, Any], idle_cutoff: float) -> bool:
        try:
            touched = float(entry.get("updated_at") or 0.0)
            if not touched or touched >= idle_cutoff:
                return False
            if any(v for k, v in entry.items() if k.startswith("low_") or k in ("reset_soon", "reset_done")):
                return False
            if float(entry.get("last_remaining", 100.0)) < 99.95:
                return False
            samples = entry.get("samples")
            if isinstance(samples, list):
                for pt in samples:
                    if not isinstance(pt, (list, tuple)) or len(pt) != 2:
                        return False
                    if float(pt[1]) > 0.05:
                        return False
            return True
        except (TypeError, ValueError):
            return False

    def _prune_old_entries(self, now: float) -> None:
        cutoff = now - 14 * 86400
        idle_cutoff = now - 6 * 3600
        windows = self.state.get("windows", {})
        for key in list(windows.keys()):
            entry = windows.get(key)
            if not isinstance(entry, dict):
                del windows[key]
                continue
            touched = float(entry.get("updated_at") or 0.0)
            if (touched and touched < cutoff) or self._is_stale_idle_entry(entry, idle_cutoff):
                del windows[key]
        history = self.state.get("history", [])
        if len(history) > 50:
            self.state["history"] = history[-50:]

    def _fmt_pct(self, val: float) -> str:
        return f"{val:.1f}%"

    def _merge_samples(self, entry: dict[str, Any], seed_samples: list[list[float]] | None) -> bool:
        if not seed_samples:
            return False
        existing = entry.get("samples")
        combined: list[tuple[float, float]] = []
        if isinstance(existing, list):
            combined.extend((float(t), float(u)) for t, u in existing if len((t, u)) == 2)
        combined.extend((float(t), float(u)) for t, u in seed_samples if len((t, u)) == 2)
        combined.sort(key=lambda x: (x[0], x[1]))
        cleaned: list[list[float]] = []
        max_u = -1.0
        for t, u in combined:
            if u < max_u - 0.05:
                continue
            if cleaned and abs(u - cleaned[-1][1]) < 0.05:
                continue
            max_u = max(max_u, u)
            cleaned.append([round(t, 1), round(u, 1)])
        cleaned = cleaned[-MAX_SAMPLES_PER_CYCLE:]
        if cleaned != existing:
            entry["samples"] = cleaned
            return True
        return False

    def _record_sample(self, entry: dict[str, Any], ts_now: float, used: float) -> bool:
        samples = entry.get("samples")
        if not isinstance(samples, list):
            samples = []
            entry["samples"] = samples
        if samples:
            last_ts, last_used = float(samples[-1][0]), float(samples[-1][1])
            if used < last_used or (used - last_used < 0.2 and used < 100):
                return False
            if abs(used - last_used) < 0.05:
                return False
            if ts_now < last_ts:
                return False
        samples.append([round(ts_now, 1), round(used, 1)])
        if len(samples) > MAX_SAMPLES_PER_CYCLE:
            entry["samples"] = samples[-MAX_SAMPLES_PER_CYCLE:]
        return True

    def get_predictions_detail(
        self, snapshot: QuotaSnapshot | None, now: float | None = None
    ) -> dict[str, WindowPrediction]:
        if snapshot is None or not snapshot.available:
            return {}
        ts_now = now if now is not None else dt.datetime.now().timestamp()
        lid = snapshot.limit_id or "codex"
        windows_state = self.state.get("windows", {})
        preds: dict[str, WindowPrediction] = {}
        samples_by_key: dict[str, list[list[float]]] = {}
        short_w = snapshot.windows.get("primary")
        forced_cooldown = bool(
            short_w
            and short_w.window_minutes == 300
            and short_w.raw_remaining_percent <= 0
            and short_w.resets_at is not None
            and short_w.resets_at > ts_now
        )
        rest_shift = 0.0
        for wkey in ("primary", "secondary"):
            w = snapshot.windows.get(wkey)
            if w is None or (w.resets_at is not None and ts_now >= w.resets_at):
                continue
            merged_samples: list[list[float]] = []
            entry = windows_state.get(f"{lid}:{w.key}:{w.cycle_id}")
            if isinstance(entry, dict) and isinstance(entry.get("samples"), list):
                merged_samples.extend(entry["samples"])
            seeded = snapshot.recent_samples.get(wkey) if hasattr(snapshot, "recent_samples") else None
            if seeded:
                merged_samples.extend(seeded)
            samples_by_key[wkey] = merged_samples
            secs_left = (w.resets_at - ts_now) if w.resets_at is not None else None
            is_long = (w.window_minutes or 0) >= 1440
            if is_long:
                rest_shift = infer_rest_shift(merged_samples, ts_now)
            pred = estimate_prediction_from_samples(
                merged_samples,
                w.raw_used_percent,
                secs_left,
                window_key=wkey,
                window_minutes=w.window_minutes,
                now=ts_now,
                idle_pause=forced_cooldown if is_long else False,
                rest_shift=rest_shift if is_long else 0.0,
            )
            if pred is not None:
                preds[wkey] = pred
        limit_weekly(
            preds,
            snapshot.windows,
            ts_now,
            short_samples=samples_by_key.get("primary"),
            week_samples=samples_by_key.get("secondary"),
            rest_shift=rest_shift,
        )
        return preds

    def get_predictions(self, snapshot: QuotaSnapshot | None, now: float | None = None) -> dict[str, float]:
        details = self.get_predictions_detail(snapshot, now=now)
        return {
            k: p.seconds_to_empty
            for k, p in details.items()
            if p.will_exhaust_before_reset and p.seconds_to_empty is not None
        }

    def get_stats(self, now: float | None = None) -> dict[str, object]:
        ts_now = now if now is not None else dt.datetime.now().timestamp()
        local_tz = dt.datetime.now().astimezone().tzinfo
        today_prefix = dt.datetime.fromtimestamp(ts_now, tz=local_tz).strftime("%Y-%m-%d")
        history = self.state.get("history", [])
        today_alerts = 0
        last_low: str | None = None
        last_reset: str | None = None
        for item in history:
            if not isinstance(item, dict):
                continue
            t_str = str(item.get("time") or "")
            if t_str.startswith(today_prefix):
                today_alerts += 1
            kind = str(item.get("kind") or "")
            if kind in ("low_20", "low_10", "combined") or str(item.get("level") or "") == "critical":
                last_low = t_str
            if kind == "reset_done":
                last_reset = t_str
        return {
            "today_alerts": today_alerts,
            "total_history": len(history),
            "tracked_cycles": len(self.state.get("windows", {})),
            "last_low_time": last_low,
            "last_reset_time": last_reset,
        }

    def get_agy_predictions_detail(
        self, agy_snapshot: AgySnapshot | None, now: float | None = None
    ) -> dict[str, dict[str, WindowPrediction]]:
        if agy_snapshot is None or not agy_snapshot.available or agy_snapshot.stale:
            return {}
        ts_now = now if now is not None else dt.datetime.now().timestamp()
        windows_state = self.state.get("windows", {})
        result: dict[str, dict[str, WindowPrediction]] = {}
        for group in agy_snapshot.groups:
            gpreds: dict[str, WindowPrediction] = {}
            samples_by_key: dict[str, list[list[float]] | None] = {}
            short_w = group.windows.get("primary")
            forced_cooldown = bool(
                short_w
                and short_w.window_minutes == 300
                and short_w.raw_remaining_percent <= 0
                and short_w.resets_at is not None
                and short_w.resets_at > ts_now
            )
            rest_shift = 0.0
            for wkey in ("primary", "secondary"):
                w = group.windows.get(wkey)
                if w is None or (w.resets_at is not None and ts_now >= w.resets_at):
                    continue
                entry = windows_state.get(f"agy:{group.id}:{w.key}:{w.cycle_id}")
                samples = entry.get("samples") if (isinstance(entry, dict) and isinstance(entry.get("samples"), list)) else None
                samples_by_key[wkey] = samples
                secs_left = (w.resets_at - ts_now) if w.resets_at is not None else None
                is_long = (w.window_minutes or 0) >= 1440
                if is_long:
                    rest_shift = infer_rest_shift(samples, ts_now)
                pred = estimate_prediction_from_samples(
                    samples,
                    w.raw_used_percent,
                    secs_left,
                    window_key=wkey,
                    window_minutes=w.window_minutes,
                    now=ts_now,
                    idle_pause=forced_cooldown if is_long else False,
                    rest_shift=rest_shift if is_long else 0.0,
                )
                if pred is not None:
                    gpreds[wkey] = pred
            limit_weekly(
                gpreds,
                group.windows,
                ts_now,
                short_samples=samples_by_key.get("primary"),
                week_samples=samples_by_key.get("secondary"),
                rest_shift=rest_shift,
            )
            if gpreds:
                result[group.id] = gpreds
        return result

    def _evaluate_window(
        self,
        windows_state: dict[str, Any],
        state_key: str,
        w: QuotaWindow,
        title_prefix: str,
        switch_tip: str,
        seed_samples: list[list[float]] | None,
        sample_ts: float,
        ts_now: float,
        source: str,
    ) -> tuple[AlertEvent | None, bool]:
        dirty = False
        existing_entry = windows_state.get(state_key)
        existed = isinstance(existing_entry, dict)
        entry: dict[str, Any] = existing_entry if existed else {"updated_at": ts_now}

        # Case 1: Reset time has arrived / elapsed
        if w.reset_elapsed and w.resets_at is not None:
            if not existed:
                windows_state[state_key] = entry
                dirty = True
            if not entry.get("reset_done"):
                entry["reset_done"] = True
                entry["updated_at"] = ts_now
                dirty = True
                age = ts_now - w.resets_at
                if w.raw_used_percent > 0 and 0 <= age <= self.reset_notify_grace_seconds:
                    title = f"{title_prefix} {w.label}已重置恢复"
                    msg = (
                        f"已到达重置时间（{format_reset_time(w.resets_at, ts_now)}），"
                        f"预计额度已恢复可用，可切回继续使用（下次同步后自动校准）。"
                    )
                    return (
                        AlertEvent(
                            kind="reset_done",
                            level="info",
                            title=title,
                            message=msg,
                            window_key=w.key,
                            cycle_id=w.cycle_id,
                            created_at=ts_now,
                            source=source,
                        ),
                        True,
                    )
            return None, dirty

        # Active window — skip persisting unused rolling windows (0% used, no alert)
        # so shifting reset timestamps on idle polls cannot bloat state.json.
        rem = w.raw_remaining_percent
        reset_str = format_reset_time(w.resets_at, ts_now)
        mins_left = int(max(1, round((w.seconds_until_reset or 0) / 60))) if w.seconds_until_reset else None
        unseen_hit = [th for th in self.low_thresholds if rem <= th and not entry.get(f"low_{th}")]
        would_reset_soon = (
            w.resets_at is not None
            and w.seconds_until_reset is not None
            and 0 < w.seconds_until_reset <= self.reset_soon_seconds
            and not entry.get("reset_soon")
        )
        has_used_seed = bool(
            seed_samples
            and any(isinstance(pt, (list, tuple)) and len(pt) == 2 and float(pt[1]) > 0.05 for pt in seed_samples)
        )
        if not existed and w.raw_used_percent <= 0.05 and not has_used_seed and not unseen_hit and not would_reset_soon:
            return None, False

        if not existed:
            windows_state[state_key] = entry
            dirty = True

        # Seed & track monotonic consumption trend samples for burn-rate prediction
        if self._merge_samples(entry, seed_samples):
            entry["updated_at"] = ts_now
            dirty = True
        if self._record_sample(entry, sample_ts, w.raw_used_percent):
            entry["updated_at"] = ts_now
            dirty = True

        # Case 2: Active window — check low quota thresholds & reset-soon
        triggered_low: int | None = None
        if unseen_hit:
            triggered_low = min(unseen_hit)
            for th in unseen_hit:
                entry[f"low_{th}"] = True
            entry["updated_at"] = ts_now
            dirty = True

        triggered_reset_soon = False
        if would_reset_soon:
            triggered_reset_soon = True
            entry["reset_soon"] = True
            entry["updated_at"] = ts_now
            dirty = True

        ev: AlertEvent | None = None
        if triggered_low is not None and triggered_reset_soon:
            level = "critical" if triggered_low <= 10 else "warning"
            if rem <= 0.05:
                title = f"{title_prefix} {w.label}已耗尽 · 即将重置"
                tip = f"可先切到 {switch_tip}；"
            else:
                title = f"{title_prefix} {w.label}剩余 {self._fmt_pct(rem)} · 即将重置"
                tip = f"建议尽快收尾或切到 {switch_tip}；"
            msg = (
                f"当前剩余 {self._fmt_pct(rem)}（已用 {self._fmt_pct(w.raw_used_percent)}），"
                f"{tip}将于 {reset_str}（约 {mins_left} 分钟后）重置。"
            )
            ev = AlertEvent(
                kind="combined",
                level=level,
                title=title,
                message=msg,
                window_key=w.key,
                cycle_id=w.cycle_id,
                created_at=ts_now,
                source=source,
            )
        elif triggered_low is not None:
            level = "critical" if triggered_low <= 10 else "warning"
            if rem <= 0.05:
                title = f"{title_prefix} {w.label}已耗尽"
                msg = f"当前剩余 0%（已用 100%），建议先切到 {switch_tip}。下次重置：{reset_str}。"
            else:
                title = f"{title_prefix} {w.label}低额度提醒（剩 {self._fmt_pct(rem)}）"
                msg = (
                    f"已低于 {triggered_low}% 阈值（已用 {self._fmt_pct(w.raw_used_percent)}），"
                    f"可准备收尾或切到 {switch_tip}。下次重置：{reset_str}。"
                )
            ev = AlertEvent(
                kind=f"low_{triggered_low}",
                level=level,
                title=title,
                message=msg,
                window_key=w.key,
                cycle_id=w.cycle_id,
                created_at=ts_now,
                source=source,
            )
        elif triggered_reset_soon:
            title = f"{title_prefix} {w.label}将于 {mins_left} 分钟后重置"
            if rem <= 5:
                msg = f"将在 {reset_str} 重置恢复可用（当前剩 {self._fmt_pct(rem)}）。"
            else:
                msg = f"将在 {reset_str} 重置，当前仍剩 {self._fmt_pct(rem)}，有需要可趁重置前用掉。"
            ev = AlertEvent(
                kind="reset_soon",
                level="info",
                title=title,
                message=msg,
                window_key=w.key,
                cycle_id=w.cycle_id,
                created_at=ts_now,
                source=source,
            )

        if entry.get("last_remaining") != rem:
            entry["last_remaining"] = rem
            entry["updated_at"] = ts_now
            dirty = True

        return ev, dirty

    def _finalize_events(self, events: list[AlertEvent], dirty: bool, ts_now: float, muted: bool) -> list[AlertEvent]:
        if events:
            history = self.state.setdefault("history", [])
            for ev in events:
                history.append(
                    {
                        "time": dt.datetime.fromtimestamp(ev.created_at).strftime("%Y-%m-%d %H:%M:%S"),
                        "source": ev.source,
                        "kind": ev.kind,
                        "level": ev.level,
                        "title": ev.title,
                        "message": ev.message,
                        "muted": muted,
                    }
                )
            dirty = True

        if dirty:
            self._prune_old_entries(ts_now)
            self._save_state()

        return [] if muted else events

    def evaluate(self, snapshot: QuotaSnapshot, now: float | None = None, muted: bool = False) -> list[AlertEvent]:
        ts_now = now if now is not None else dt.datetime.now().timestamp()
        if not snapshot.available:
            return []

        events: list[AlertEvent] = []
        windows_state: dict[str, Any] = self.state.setdefault("windows", {})
        dirty = False
        lid = snapshot.limit_id or "codex"
        sample_ts = snapshot.observed_ts if (snapshot.observed_ts and snapshot.observed_ts <= ts_now) else ts_now

        for wkey in ("primary", "secondary"):
            w: QuotaWindow | None = snapshot.windows.get(wkey)
            if w is None:
                continue
            seeded = snapshot.recent_samples.get(wkey) if hasattr(snapshot, "recent_samples") else None
            ev, w_dirty = self._evaluate_window(
                windows_state=windows_state,
                state_key=f"{lid}:{w.key}:{w.cycle_id}",
                w=w,
                title_prefix="ChatGPT/Codex",
                switch_tip="Antigravity",
                seed_samples=seeded,
                sample_ts=sample_ts,
                ts_now=ts_now,
                source="codex",
            )
            if w_dirty:
                dirty = True
            if ev is not None:
                events.append(ev)

        return self._finalize_events(events, dirty, ts_now, muted)

    def evaluate_agy(
        self, agy_snapshot: AgySnapshot | None, now: float | None = None, muted: bool = False
    ) -> list[AlertEvent]:
        ts_now = now if now is not None else dt.datetime.now().timestamp()
        if agy_snapshot is None or not agy_snapshot.available or agy_snapshot.stale:
            return []

        events: list[AlertEvent] = []
        windows_state: dict[str, Any] = self.state.setdefault("windows", {})
        dirty = False
        sample_ts = agy_snapshot.observed_ts if (agy_snapshot.observed_ts and agy_snapshot.observed_ts <= ts_now) else ts_now

        for group in agy_snapshot.groups:
            for wkey in ("primary", "secondary"):
                w: QuotaWindow | None = group.windows.get(wkey)
                if w is None:
                    continue
                ev, w_dirty = self._evaluate_window(
                    windows_state=windows_state,
                    state_key=f"agy:{group.id}:{w.key}:{w.cycle_id}",
                    w=w,
                    title_prefix=f"Antigravity {group.name}",
                    switch_tip="ChatGPT/Codex",
                    seed_samples=None,
                    sample_ts=sample_ts,
                    ts_now=ts_now,
                    source="agy",
                )
                if w_dirty:
                    dirty = True
                if ev is not None:
                    events.append(ev)

        return self._finalize_events(events, dirty, ts_now, muted)
