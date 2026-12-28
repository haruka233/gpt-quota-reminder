from __future__ import annotations

import datetime as dt
import time
import tkinter as tk
from typing import Callable

from PIL import Image, ImageDraw

from agy_reader import AgySnapshot, compact_group_label, select_agy_group
from codex_reader import QuotaSnapshot, QuotaWindow, format_duration_short, format_reset_time
import material
from glass_ui import (
    liquid_surface,
    GlassTooltip,
    LayeredGlassWindow,
    composite_gradient_pill,
    draw_brand_logo,
    draw_fluent_icon,
    draw_text_shadowed,
    draw_tiny_caret,
    load_font,
    quota_bar_gradient,
)
from monitors import (
    get_dpi_for_monitor,
    get_preferred_monitor,
    get_secondary_monitor,
    get_taskbar_rect_for_monitor,
    is_system_light_taskbar,
    list_monitors,
)
from version import APP_NAME, __version__


def _hex_rgba(h: str, a: int = 255) -> tuple[int, int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a


def _accent_rgba(remaining: float | None, reset_elapsed: bool, light: bool, muted: bool) -> tuple[int, int, int, int]:
    if muted:
        return _hex_rgba("#475569" if light else "#cbd5e1")
    if remaining is None:
        return _hex_rgba("#475569" if light else "#cbd5e1")
    if reset_elapsed or remaining >= 70:
        return _hex_rgba("#047857" if light else "#34d399")
    if remaining >= 30:
        return _hex_rgba("#92400e" if light else "#fbbf24")
    if remaining > 10:
        return _hex_rgba("#c2410c" if light else "#fb923c")
    return _hex_rgba("#b91c1c" if light else "#f87171")


def _fmt_pct(val: float) -> str:
    return f"{val:.1f}%"


def _fmt_rate(rate_per_hour: float) -> str:
    if rate_per_hour >= 10:
        return f"{int(round(rate_per_hour))}%/h"
    return f"{rate_per_hour:.1f}%/h"


def _unpack_prediction(val: object) -> tuple[float | None, bool, float | None, float | None]:
    """Return (seconds_to_empty, will_exhaust_before_reset, burn_rate_per_hour, projected_remaining_at_reset)."""
    if val is None:
        return None, False, None, None
    if isinstance(val, (int, float)):
        return float(val), True, None, None
    secs = getattr(val, "seconds_to_empty", None)
    will = bool(getattr(val, "will_exhaust_before_reset", False))
    rate = getattr(val, "burn_rate_per_hour", None)
    proj = getattr(val, "projected_remaining_at_reset", None)
    return secs, will, rate, proj


def build_taskbar_tooltip_text(
    snapshot: QuotaSnapshot | None,
    muted: bool,
    now: float,
    predictions: dict[str, object] | None = None,
    agy_snapshot: AgySnapshot | None = None,
    agy_predictions: dict[str, dict[str, object]] | None = None,
) -> str:
    parts: list[str] = []
    if snapshot is None or not snapshot.available:
        parts.append("ChatGPT/Codex 暂无数据")
    else:
        plan = (snapshot.plan_type or "").upper()
        parts.append(f"ChatGPT/Codex {plan}".strip())
        preds = predictions or {}
        for w in (snapshot.primary, snapshot.secondary):
            if w is None:
                continue
            elapsed = bool(w.resets_at is not None and now >= w.resets_at)
            if elapsed:
                parts.append(f"{w.short_label} 预计100% (待校准)")
            else:
                segs = [f"{w.short_label} 剩{_fmt_pct(w.raw_remaining_percent)}"]
                if w.resets_at:
                    segs.append(f"{format_reset_time(w.resets_at, now)}重置")
                secs, will_ex, rate, proj = _unpack_prediction(preds.get(w.key))
                if will_ex and secs is not None:
                    segs.append(f"约{format_duration_short(secs)}见底")
                    if rate is not None:
                        segs.append(_fmt_rate(rate))
                elif rate is not None and proj is not None:
                    segs.append(_fmt_rate(rate))
                    segs.append(f"重置剩{_fmt_pct(proj)}")
                parts.append(" · ".join(segs))
    if agy_snapshot is not None:
        if agy_snapshot.available and agy_snapshot.groups:
            ag_parts = []
            apreds = agy_predictions or {}
            for g in agy_snapshot.groups[:2]:
                hw = g.headline_window
                if hw is None:
                    continue
                elapsed = bool(hw.resets_at is not None and now >= hw.resets_at)
                rem = 100.0 if elapsed else hw.raw_remaining_percent
                gp = (apreds.get(g.id) or {}).get(hw.key)
                secs, will_ex, _rate, _proj = _unpack_prediction(gp)
                seg = f"{g.short_name} {'预计100%' if elapsed else '剩' + _fmt_pct(rem)}"
                if (not elapsed) and will_ex and secs is not None:
                    seg += f" 约{format_duration_short(secs)}见底"
                ag_parts.append(seg)
            if ag_parts:
                parts.append("AGY " + " · ".join(ag_parts))
        else:
            parts.append(f"AGY {agy_snapshot.error or '待同步'}")
    if muted:
        parts.append("已静音")
    parts.append("左键展开")
    return "  ｜  ".join(parts)


def _build_window_tooltip_row(
    w: QuotaWindow,
    lbl: str,
    pred_obj: object,
    now: float,
    light: bool,
    muted: bool,
) -> tuple[tuple[int, int, int, int], str, str, str, tuple[int, int, int, int] | None]:
    warn_fg = _hex_rgba("#92400e" if light else "#fde047")
    safe_fg = _hex_rgba("#1e40af" if light else "#bae6fd")
    elapsed = bool(w.resets_at is not None and now >= w.resets_at)
    rem = 100.0 if elapsed else w.raw_remaining_percent
    dot_c = _accent_rgba(rem, elapsed, light, muted)
    if elapsed:
        return (dot_c, lbl, "预计100%", "已过重置时间 · 待校准", None)
    detail_parts: list[str] = []
    if rem <= 0:
        detail_parts.append("已用完")
        pred_obj = None
    if w.resets_at:
        detail_parts.append(f"{format_reset_time(w.resets_at, now)} 重置")
    elif rem >= 99.9:
        detail_parts.append("当前满额可用")
    secs, will_ex, rate, proj = _unpack_prediction(pred_obj)
    detail_color: tuple[int, int, int, int] | None = None
    if will_ex and secs is not None:
        if rate is not None:
            detail_parts.append(_fmt_rate(rate))
        detail_parts.append(f"约 {format_duration_short(secs)} 见底")
        if not muted:
            detail_color = warn_fg
    elif rate is not None and proj is not None:
        detail_parts.append(_fmt_rate(rate))
        detail_parts.append(f"预计剩 {_fmt_pct(proj)}")
        if not muted:
            detail_color = safe_fg
    return (dot_c, lbl, f"剩 {_fmt_pct(rem)}", " · ".join(detail_parts), detail_color)


def build_taskbar_tooltip_card(
    snapshot: QuotaSnapshot | None,
    muted: bool,
    now: float,
    light: bool,
    predictions: dict[str, object] | None = None,
) -> tuple[str, str, str, list[tuple[tuple[int, int, int, int], str, str, str, tuple[int, int, int, int] | None]]]:
    hint = "已静音 · 左键展开" if muted else "左键展开详情"
    if snapshot is None or not snapshot.available:
        return "ChatGPT/Codex", "", hint, [(_accent_rgba(None, False, light, muted), "--", "暂无数据", "请先打开并登录 ChatGPT/Codex", None)]
    badge = (snapshot.plan_type or "").upper()
    preds = predictions or {}
    rows = []
    for w in (snapshot.primary, snapshot.secondary):
        if w is not None:
            rows.append(_build_window_tooltip_row(w, w.short_label, preds.get(w.key), now, light, muted))
    return "ChatGPT/Codex", badge, hint, rows


def build_taskbar_tooltip_sections(
    snapshot: QuotaSnapshot | None,
    agy_snapshot: AgySnapshot | None,
    show_agy: bool,
    muted: bool,
    now: float,
    light: bool,
    predictions: dict[str, object] | None = None,
    agy_predictions: dict[str, dict[str, object]] | None = None,
) -> tuple[
    list[tuple[str, str, list[tuple[tuple[int, int, int, int], str, str, str, tuple[int, int, int, int] | None]]]],
    str,
]:
    c_title, c_badge, hint, c_rows = build_taskbar_tooltip_card(snapshot, muted, now, light, predictions)
    sections = [(c_title, c_badge, c_rows)]
    if not show_agy:
        return sections, hint
    apreds = agy_predictions or {}
    if agy_snapshot is None or not agy_snapshot.available:
        err = (agy_snapshot.error if agy_snapshot and agy_snapshot.error else "待重启 Antigravity 同步")
        sections.append(
            (
                "Antigravity",
                "待同步",
                [(_accent_rgba(None, False, light, muted), "AGY", "未连接", err, None)],
            )
        )
        return sections, hint

    ag_plan = (agy_snapshot.plan_type or "").strip().upper()
    if agy_snapshot.stale and ag_plan:
        ag_badge = f"{ag_plan} · 已过期"
    elif agy_snapshot.stale:
        ag_badge = "已过期"
    else:
        ag_badge = ag_plan
    ag_rows: list[tuple[tuple[int, int, int, int], str, str, str, tuple[int, int, int, int] | None]] = []
    groups = agy_snapshot.groups[:4]
    if len(groups) <= 2:
        for g in groups:
            gp = apreds.get(g.id) or {}
            for w in (g.primary, g.secondary):
                if w is not None:
                    ag_rows.append(_build_window_tooltip_row(w, f"{g.short_name} {w.short_label}", gp.get(w.key), now, light, muted))
    else:
        for g in groups:
            gp = apreds.get(g.id) or {}
            hw = g.headline_window
            if hw is not None:
                ag_rows.append(_build_window_tooltip_row(hw, g.short_name, gp.get(hw.key), now, light, muted))
    if not ag_rows:
        ag_rows.append((_accent_rgba(None, False, light, muted), "AGY", "暂无窗口", "暂无可用额度池", None))
    sections.append(("Antigravity", ag_badge, ag_rows))
    return sections, hint


class TaskbarStrip:
    """True per-pixel transparent (or frosted glass) 2-line badge in Windows 11 taskbar."""

    def __init__(
        self,
        root: tk.Tk,
        preferred_monitor: str,
        offset_right: int,
        on_action: Callable[[str], None],
        on_offset_change: Callable[[int], None],
        taskbar_style: str = "transparent",
        theme: str = "auto",
        show_bars: bool = True,
        show_agy: bool = True,
        agy_active_group: str = "gemini",
        agy_auto_cycle: bool = False,
        suppress_tooltip_cb: Callable[[], bool] | None = None,
    ) -> None:
        self.root = root
        self._preferred_monitor = preferred_monitor or "secondary"
        self._offset_right = max(0, int(offset_right))
        self._on_action = on_action
        self._on_offset_change = on_offset_change
        self._taskbar_style = taskbar_style if taskbar_style in ("transparent", "glass") else "transparent"
        self._theme = theme if theme in ("auto", "light", "dark") else "auto"
        self._show_bars = bool(show_bars)
        self._show_agy = bool(show_agy)
        self._agy_active_group = (agy_active_group or "gemini").strip().lower()
        self._agy_auto_cycle = bool(agy_auto_cycle)
        self._suppress_tooltip_cb = suppress_tooltip_cb

        self._snapshot: QuotaSnapshot | None = None
        self._predictions: dict[str, object] = {}
        self._agy_snapshot: AgySnapshot | None = None
        self._agy_predictions: dict[str, dict[str, object]] = {}
        self._muted = False
        self._hovered = False
        self._hover_part: str | None = None  # "body" | "agy_switch" | None
        self._cursor_sx: int | None = None
        self._agy_chip_rect: tuple[int, int, int, int] | None = None
        self._press_part: str | None = None
        self._hover_since: float | None = None
        self._tooltip_shown = False
        self._tooltip_delay = 0.18
        self._drag_start_sx: int | None = None
        self._drag_start_offset: int = self._offset_right
        self._drag_moved = False
        self._last_geom: tuple[int, int, int, int] = (0, 0, 154, 38)
        self._last_tb_h: int = 48
        self._last_render_sig: tuple[object, ...] | None = None
        self.render_count = 0

        self._tooltip = GlassTooltip()
        self._glass = LayeredGlassWindow(
            class_name="GPTQuotaTaskbarGlassWnd",
            title=f"{APP_NAME} Taskbar v{__version__}",
            topmost=True,
            no_activate=True,
            on_left_press=self._on_press,
            on_left_move=self._on_motion,
            on_left_release=self._on_release,
            on_right_click=self._show_menu,
            on_hover=self._on_hover,
            cursor_hit_test=lambda _lx, _ly: True,
        )

    def _is_light(self) -> bool:
        if self._theme == "light":
            return True
        if self._theme == "dark":
            return False
        return is_system_light_taskbar()

    def _cancel_tooltip(self, fade_out: bool = False) -> None:
        self._hover_since = None
        self._tooltip_shown = False
        self._tooltip.hide(fade_out=fade_out)

    def _in_agy_chip(self, lx: int, ly: int) -> bool:
        if not self._show_agy or self._agy_chip_rect is None:
            return False
        x1, y1, x2, y2 = self._agy_chip_rect
        return x1 <= lx <= x2 and y1 <= ly <= y2

    def _show_tooltip_now(self) -> None:
        if not self._hovered or not self.visible or self._drag_start_sx is not None:
            return
        if self._suppress_tooltip_cb is not None and self._suppress_tooltip_cb():
            return
        self._tooltip_shown = True
        now = dt.datetime.now().timestamp()
        light = self._is_light()
        ax, ay, aw, ah = self._last_geom
        mons = list_monitors()
        mon = get_preferred_monitor(self._preferred_monitor, mons)
        scale = (get_dpi_for_monitor(mon) / 96.0) if mon else 1.0
        if self._hover_part == "agy_switch" and self._agy_chip_rect is not None and self._agy_snapshot and self._agy_snapshot.available:
            ag, _idx = select_agy_group(self._agy_snapshot, self._agy_active_group)
            cur_lbl = compact_group_label(ag.name, ag.id) if ag else "Gemini"
            cx1, cy1, cx2, cy2 = self._agy_chip_rect
            mode_s = " · 自动轮播中" if self._agy_auto_cycle else ""
            self._tooltip.show(
                f"点击切换 Gemini / Claude（当前：{cur_lbl}{mode_s}）",
                ax + cx1,
                ay + cy1,
                max(1, cx2 - cx1),
                light=light,
                scale=scale,
                anchor_h=max(1, cy2 - cy1),
                center_on_anchor=True,
            )
            return
        if self._show_agy:
            sections, hint = build_taskbar_tooltip_sections(
                self._snapshot,
                self._agy_snapshot,
                True,
                self._muted,
                now,
                light,
                self._predictions,
                self._agy_predictions,
            )
            self._tooltip.show_multi_card(
                sections, hint, ax, ay, aw, light=light, scale=scale, cursor_sx=self._cursor_sx
            )
        else:
            title, badge, hint, rows = build_taskbar_tooltip_card(self._snapshot, self._muted, now, light, self._predictions)
            self._tooltip.show_card(
                title, badge, hint, rows, ax, ay, aw, light=light, scale=scale, cursor_sx=self._cursor_sx
            )

    def hide_tooltip(self) -> None:
        self._cancel_tooltip()

    def poll_events(self) -> None:
        self._glass.drain_events()
        if (
            self._hovered
            and self.visible
            and self._drag_start_sx is None
            and not self._tooltip_shown
            and self._hover_since is not None
            and (time.monotonic() - self._hover_since) >= self._tooltip_delay
        ):
            self._show_tooltip_now()

    def _on_hover(self, lx: int | None, ly: int | None) -> None:
        new_h = lx is not None and ly is not None
        if new_h:
            self._cursor_sx = self._last_geom[0] + int(lx)
        else:
            self._cursor_sx = None
        new_part = ("agy_switch" if (new_h and self._in_agy_chip(lx, ly)) else ("body" if new_h else None))
        if new_h == self._hovered and new_part == self._hover_part:
            if new_h and self._tooltip_shown and new_part == "body" and self._cursor_sx is not None:
                self._tooltip.follow_cursor(self._cursor_sx)
            return
        part_changed = new_part != self._hover_part
        self._hovered = new_h
        self._hover_part = new_part
        self._glass.set_cursor_hand(new_h)
        if new_h and part_changed:
            if self._glass._accent:
                material.warmup()
            self._cancel_tooltip(fade_out=False)
            self._hover_since = time.monotonic()
        elif not new_h:
            self._cancel_tooltip(fade_out=True)
        self.refresh_view(
            self._snapshot,
            self._muted,
            predictions=self._predictions,
            agy_snapshot=self._agy_snapshot,
            agy_predictions=self._agy_predictions,
        )

    def _on_press(self, lx: int, ly: int, sx: int, _sy: int) -> None:
        self._cancel_tooltip()
        self._press_part = "agy_switch" if self._in_agy_chip(lx, ly) else "body"
        self._drag_start_sx = sx
        self._drag_start_offset = self._offset_right
        self._drag_moved = False

    def _on_motion(self, _lx: int, _ly: int, sx: int, _sy: int) -> None:
        if self._drag_start_sx is None:
            return
        dx = sx - self._drag_start_sx
        if abs(dx) >= 4:
            self._drag_moved = True
        if self._drag_moved:
            self._offset_right = max(4, self._drag_start_offset - dx)
            self._render_current(force=True)

    def _on_release(self, lx: int, ly: int, _sx: int, _sy: int) -> None:
        if self._drag_start_sx is None:
            return
        was_drag = self._drag_moved
        press_part = self._press_part
        self._press_part = None
        self._drag_start_sx = None
        self._drag_moved = False
        if was_drag:
            self._on_offset_change(self._offset_right)
        elif press_part == "agy_switch" and self._in_agy_chip(lx, ly):
            self._on_action("cycle_agy_group")
        else:
            self._on_action("toggle_popup")

    def _show_menu(self, sx: int, sy: int) -> None:
        self._cancel_tooltip()
        self._on_action("show_menu")

    def set_style(self, taskbar_style: str) -> None:
        if taskbar_style in ("transparent", "glass"):
            self._taskbar_style = taskbar_style
            self._render_current(force=True)

    def set_theme(self, theme: str) -> None:
        if theme in ("auto", "light", "dark"):
            self._theme = theme
            self._render_current(force=True)

    def set_show_bars(self, show_bars: bool) -> None:
        self._show_bars = bool(show_bars)
        self._render_current(force=True)

    def set_show_agy(self, show_agy: bool) -> None:
        self._show_agy = bool(show_agy)
        self._cancel_tooltip()
        self._render_current(force=True)

    def set_agy_group(self, active_group: str, auto_cycle: bool | None = None) -> None:
        self._agy_active_group = (active_group or "gemini").strip().lower()
        if auto_cycle is not None:
            self._agy_auto_cycle = bool(auto_cycle)
        self._cancel_tooltip()
        self._render_current(force=False)

    def set_monitor_and_offset(self, preferred: str, offset_right: int | None = None) -> None:
        self._preferred_monitor = preferred or "secondary"
        if offset_right is not None:
            self._offset_right = max(0, int(offset_right))
        self._render_current(force=True)

    def set_visible(self, visible: bool) -> None:
        if not visible:
            self._cancel_tooltip()
        else:
            self._render_current(force=False)
        self._glass.set_visible(visible, topmost=True)

    @property
    def visible(self) -> bool:
        return self._glass.visible

    @property
    def anchor_rect(self) -> tuple[int, int, int, int]:
        return self._last_geom

    def keep_on_top(self) -> None:
        self._glass.keep_on_top()

    def destroy(self) -> None:
        self._cancel_tooltip()
        self._tooltip.destroy()
        self._glass.destroy()

    def _calc_dims(self) -> tuple[int, int, int, int, int]:
        mons = list_monitors()
        mon = get_preferred_monitor(self._preferred_monitor, mons)
        if mon is None:
            return 24, 24, 424 if self._show_agy else 188, 38, 48
        tb = get_taskbar_rect_for_monitor(mon)
        if tb is None:
            tb_l, tb_t, tb_r, tb_b = mon.left, mon.bottom - 48, mon.right, mon.bottom
        else:
            tb_l, tb_t, tb_r, tb_b = tb
        tb_h = max(32, tb_b - tb_t)
        scale = tb_h / 48.0
        h = max(32, int(round(38 * scale)))
        base_w = 424 if self._show_agy else 188
        w = max(130, int(round(base_w * scale)))
        max_off = max(8, (tb_r - tb_l) - w - 8)
        off = max(8, min(max_off, self._offset_right))
        x = tb_r - off - w
        y = tb_t + (tb_h - h) // 2
        return x, y, w, h, tb_h

    def _window_to_row_state(
        self, key: str, lbl: str, wdata: QuotaWindow | None, pred_obj: object, now: float
    ) -> tuple[object, ...]:
        if wdata is None:
            return (key, lbl, None, False, "--", "", False, None)
        elapsed = bool(wdata.resets_at is not None and now >= wdata.resets_at)
        rem = 100.0 if elapsed else wdata.raw_remaining_percent
        pct_text = "100%*" if elapsed else _fmt_pct(rem)
        secs, will_ex, _rate, proj = _unpack_prediction(pred_obj)
        warn_cd = False
        marker_pct: float | None = None
        reset = format_duration_short(wdata.resets_at - now) if wdata.resets_at else "—"
        if elapsed:
            cd_text = ("", "待校准")
        elif rem <= 0:
            cd_text = ("已用完", reset)
        elif 0 < rem < 100 and will_ex and secs is not None and secs > 0:
            cd_text = (format_duration_short(secs), reset)
            warn_cd = True
        else:
            cd_text = ("满额" if rem >= 100 else "够用" if proj is not None and wdata.resets_at else "—", reset)
            if proj is not None and proj < rem - 1.5:
                marker_pct = round(proj, 1)
        return (key, lbl, round(rem, 1), elapsed, pct_text, cd_text, warn_cd, marker_pct)

    def _row_view_state(self, snapshot: QuotaSnapshot | None, now: float) -> tuple[object, ...]:
        if snapshot is None or not snapshot.available:
            return ("unavailable",)
        rows = [
            self._window_to_row_state(key, (snapshot.windows.get(key).short_label if snapshot.windows.get(key) else fallback_lbl), snapshot.windows.get(key), self._predictions.get(key), now)
            for key, fallback_lbl in (("primary", "5h"), ("secondary", "周"))
        ]
        return tuple(rows)

    def _agy_row_view_state(self, agy_snapshot: AgySnapshot | None, now: float) -> tuple[object, ...]:
        if not self._show_agy:
            return ("hidden",)
        if agy_snapshot is None or not agy_snapshot.available or not agy_snapshot.groups:
            return ("pending", (agy_snapshot.error if agy_snapshot and agy_snapshot.error else "待同步"))
        g, _idx = select_agy_group(agy_snapshot, self._agy_active_group)
        if g is None:
            return ("pending", "待同步")
        gp = {} if agy_snapshot.stale else self._agy_predictions.get(g.id) or {}
        rows: list[tuple[object, ...]] = []
        for key, fallback_lbl in (("primary", "5h"), ("secondary", "周")):
            wdata = g.windows.get(key)
            if wdata is not None:
                rows.append(self._window_to_row_state(f"{g.id}:{key}", wdata.short_label, wdata, gp.get(key), now))
            else:
                rows.append((f"{g.id}:{key}", fallback_lbl, None, False, "--", "", False, None))
        return (g.id, g.short_name, tuple(rows))

    def _draw_strip_rows(
        self,
        img: Image.Image,
        d: ImageDraw.ImageDraw,
        rows: tuple[object, ...],
        x_dot: int,
        x_lbl: int,
        x_val: int,
        x_right: int,
        sh: int,
        scale: float,
        ss: int,
        light: bool,
        muted: bool,
        f_lbl: object,
        f_val: object,
        f_cd: object,
        lbl_fg: tuple[int, int, int, int],
        val_fg: tuple[int, int, int, int],
        dim_fg: tuple[int, int, int, int],
        tshadow: tuple[int, int, int, int],
        dot_ring: tuple[int, int, int, int],
        pending_title: str = "",
        pending_sub: str = "暂无数据",
    ) -> None:
        dot_r = int(round(3.1 * scale * ss))
        if not rows or rows[0] in ("unavailable", "pending"):
            c = _accent_rgba(None, False, light, muted)
            cy = sh // 2
            d.ellipse((x_dot - dot_r, cy - dot_r, x_dot + dot_r, cy + dot_r), fill=c, outline=dot_ring, width=max(1, ss // 2))
            if pending_title:
                draw_text_shadowed(d, (x_lbl, cy), pending_title, f_val, lbl_fg, tshadow, anchor="lm", scale=ss)
                draw_text_shadowed(d, (x_val + int(round(2 * scale * ss)), cy), pending_sub, f_cd, dim_fg, tshadow, anchor="lm", scale=ss)
            else:
                draw_text_shadowed(d, (x_lbl, cy), pending_sub, f_lbl, lbl_fg, tshadow, anchor="lm", scale=ss)
            return

        if len(rows) == 1:
            ys: tuple[int, ...] = (int(round(sh * 0.44)),)
            bar_ys: tuple[int, ...] = (int(round(sh * 0.72)),)
        else:
            ys = (int(round(sh * 0.23)), int(round(sh * 0.655)))
            bar_ys = (int(round(sh * 0.46)), int(round(sh * 0.885)))

        bar_h = max(3, int(round(2.8 * scale * ss)))
        bar_track_a = 52 if (self._hovered or self._taskbar_style == "glass") else 36
        bar_fill_a = 242 if (self._hovered or self._taskbar_style == "glass") else 208
        bar_track = (15, 23, 42, bar_track_a) if light else (255, 255, 255, bar_track_a + 8)
        warn_cd_fg = _hex_rgba("#b45309" if light else "#fcd34d")
        marker_fg = (255, 255, 255, 235)
        marker_ring = (15, 23, 42, 72) if light else (15, 23, 42, 140)

        for row, cy in zip(rows, ys):
            _key, lbl, rem, elapsed, pct_text, cd_text, warn_cd, _marker_pct = row  # type: ignore[misc]
            c = _accent_rgba(rem, elapsed, light, muted)
            d.ellipse((x_dot - dot_r, cy - dot_r, x_dot + dot_r, cy + dot_r), fill=c, outline=dot_ring, width=max(1, ss // 2))
            draw_text_shadowed(d, (x_lbl, cy), str(lbl), f_lbl, lbl_fg, tshadow, anchor="lm", scale=ss)
            vcolor = c if (rem is not None and rem <= 10 and not muted) else val_fg
            draw_text_shadowed(d, (x_val, cy), str(pct_text), f_val, vcolor, tshadow, anchor="lm", scale=ss)
            if cd_text:
                eta, reset = cd_text
                color = warn_cd_fg if (warn_cd or rem == 0) and not muted else dim_fg
                unit = scale * ss
                reset_icon = "refresh" if (reset and not elapsed) else ""
                eta_icon = "trend_down" if (eta and warn_cd) else ""
                if reset:
                    draw_text_shadowed(d, (x_right, cy), reset, f_cd, dim_fg, tshadow, anchor="rm", scale=ss)
                    reset_w = d.textlength(reset, font=f_cd)
                    if reset_icon:
                        cx = x_right - round(reset_w + 6 * unit)
                        draw_fluent_icon(d, reset_icon, cx, cy, round(3.5 * unit), dim_fg,
                                         stroke=max(1, round(1.1 * unit)))
                    reset_left = x_right - reset_w - (11.5 * unit if reset_icon else 0.0)
                else:
                    reset_left = float(x_right)
                if eta:
                    gap = 8.0 * unit
                    eta_right = round(reset_left - gap) if reset else x_right
                    eta_w = d.textlength(eta, font=f_cd)
                    pct_right = x_val + d.textlength(str(pct_text), font=f_val) + 4.0 * unit
                    icon_pad = 10.5 * unit if eta_icon else 0.0
                    # Gently tighten gap for ultra-wide strings like "100.0% · 12h34m · 23h59m".
                    if reset and eta_right - eta_w - icon_pad < pct_right:
                        eta_right = round(reset_left - 5.0 * unit)
                    show_eta_icon = bool(eta_icon) and (eta_right - eta_w - icon_pad >= pct_right)
                    if eta_right - eta_w >= pct_right:
                        draw_text_shadowed(d, (eta_right, cy), eta, f_cd, color, tshadow, anchor="rm", scale=ss)
                        if show_eta_icon:
                            cx = eta_right - round(eta_w + 6 * unit)
                            draw_fluent_icon(d, eta_icon, cx, cy, round(3.5 * unit), color,
                                             stroke=max(1, round(1.1 * unit)))

        if self._show_bars:
            for row, by in zip(rows, bar_ys):
                _key, _lbl, rem, elapsed, _pct_text, _cd_text, warn_cd, marker_pct = row  # type: ignore[misc]
                bx1 = x_val
                bx2 = x_right
                by1 = by - bar_h // 2
                by2 = by1 + bar_h
                c_start, c_mid, c_end = quota_bar_gradient(rem, elapsed, warn_cd, light, muted, alpha=bar_fill_a)
                composite_gradient_pill(img, bx1, by1, bx2, by2, rem, bar_track, c_start, c_end, color_mid=c_mid)
                if marker_pct is not None and marker_pct > 1.0 and not muted:
                    ov_m = Image.new("RGBA", img.size, (0, 0, 0, 0))
                    md = ImageDraw.Draw(ov_m)
                    mx = bx1 + int(round((bx2 - bx1) * max(0.0, min(100.0, float(marker_pct))) / 100.0))
                    mw = max(3, int(round(1.4 * scale * ss)))
                    md.rounded_rectangle(
                        (mx - mw // 2 - 1, by1 - 2, mx + (mw + 1) // 2 + 1, by2 + 2),
                        radius=max(1, (mw + 2) // 2),
                        fill=marker_fg,
                        outline=marker_ring,
                        width=max(1, ss // 3),
                    )
                    img.alpha_composite(ov_m)

    def render_image(self, snapshot: QuotaSnapshot | None, muted: bool, now: float, w: int, h: int, tb_h: int) -> Image.Image:
        light = self._is_light()
        ss = 3
        sw, sh = w * ss, h * ss
        scale = tb_h / 48.0

        img = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)

        is_liquid = (material.mode == "liquid" and material.enabled())
        if self._taskbar_style == "glass" or self._hovered or is_liquid:
            if light:
                if is_liquid and self._taskbar_style != "glass" and not self._hovered:
                    fill = (255, 255, 255, 52)
                    border = (255, 255, 255, 224)
                    outer_ring = (15, 23, 42, 34)
                else:
                    fill = (255, 255, 255, (86 if is_liquid else 148) if self._hovered else (66 if is_liquid else 78))
                    border = (255, 255, 255, 245 if is_liquid else (228 if self._hovered else 135))
                    outer_ring = (15, 23, 42, 36 if is_liquid else 22) if (self._hovered or is_liquid) else None
            else:
                if is_liquid and self._taskbar_style != "glass" and not self._hovered:
                    fill = (18, 24, 36, 122)
                    border = (255, 255, 255, 175)
                    outer_ring = (255, 255, 255, 28)
                else:
                    fill = (18, 24, 36, (154 if is_liquid else 192) if self._hovered else (136 if is_liquid else 172))
                    border = (255, 255, 255, 198 if is_liquid else (118 if self._hovered else 68))
                    outer_ring = (255, 255, 255, 36 if is_liquid else 22) if (self._hovered or is_liquid) else None
            rad_px = max(6 * ss, int(round(10 * scale * ss)))
            if outer_ring is not None:
                d.rounded_rectangle(
                    (0, 0, sw - 1, sh - 1),
                    radius=rad_px,
                    fill=(0, 0, 0, 0),
                    outline=outer_ring,
                    width=max(1, ss // 2),
                )
            d.rounded_rectangle(
                (ss, ss, sw - ss - 1, sh - ss - 1),
                radius=rad_px,
                fill=fill,
                outline=border,
                width=max(1, int(round(1.2 * ss))),
            )
        else:
            d.rounded_rectangle(
                (0, 0, sw - 1, sh - 1),
                radius=max(6 * ss, int(round(10 * scale * ss))),
                fill=(255, 255, 255, 1) if light else (0, 0, 0, 1),
            )

        strong = self._taskbar_style == "glass" or self._hovered or is_liquid
        img.alpha_composite(liquid_surface(img.size, ss if strong else 0,
                                          max(6 * ss, round(10 * scale * ss)), ss, light, strong))
        if light:
            lbl_fg = (15, 23, 42, 255)
            val_fg = (10, 15, 28, 255)
            dim_fg = (30, 41, 59, 250)
            tshadow = (255, 255, 255, 235)
            dot_ring = (255, 255, 255, 238)
            div_c = (15, 23, 42, 42)
        else:
            lbl_fg = (241, 245, 249, 250)
            val_fg = (248, 250, 252, 255)
            dim_fg = (226, 232, 240, 244)
            tshadow = (0, 0, 0, 220)
            dot_ring = (15, 23, 42, 190)
            div_c = (255, 255, 255, 38)

        # Unify font family across labels, numbers, and countdowns for crisp optical baseline alignment
        f_lbl = load_font("ui", int(round(10.4 * scale * ss)))
        f_val = load_font("ui_bold", int(round(11.0 * scale * ss)))
        f_cd = load_font("ui", int(round(10.0 * scale * ss)))

        dot_r = int(round(3.0 * scale * ss))
        gpt_state = self._row_view_state(snapshot, now)
        pending_logos: list[tuple[str, float, float, float, float]] = []

        if self._show_agy:
            logo_fg = (15, 23, 42, 238) if light else (248, 250, 252, 240)
            logo_dim = (71, 85, 105, 185) if light else (148, 163, 184, 195)
            agy_state = self._agy_row_view_state(self._agy_snapshot, now)
            agy_ready = bool(agy_state and agy_state[0] not in ("hidden", "pending"))
            agy_chip_hov = self._hover_part == "agy_switch" and agy_ready

            # Draw subtle frosted highlight ONLY when hovering the switchable AGY model logo
            ax1_px, ay1_px, ax2_px, ay2_px = int(round(214 * scale)), int(round(3 * scale)), int(round(248 * scale)), int(round(35 * scale))
            if agy_ready:
                self._agy_chip_rect = (ax1_px, ay1_px, ax2_px, ay2_px)
                if agy_chip_hov:
                    ov_hov = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
                    hov_fill = (15, 23, 42, 20) if light else (255, 255, 255, 34)
                    hov_bd = (15, 23, 42, 46) if light else (255, 255, 255, 68)
                    ImageDraw.Draw(ov_hov).rounded_rectangle(
                        (int(round(215 * scale * ss)), int(round(5 * scale * ss)), int(round(247 * scale * ss)), int(round(33 * scale * ss))),
                        radius=int(round(7 * scale * ss)),
                        fill=hov_fill,
                        outline=hov_bd,
                        width=max(1, int(round(0.8 * scale * ss))),
                    )
                    img.alpha_composite(ov_hov)
            else:
                self._agy_chip_rect = None

            pending_logos.append(("openai", 20 * scale, 19 * scale, 21 * scale, 1.0))

            d = ImageDraw.Draw(img)
            x_dot = int(round(38 * scale * ss))
            x_lbl = x_dot + dot_r + int(round(5 * scale * ss))
            x_val = x_lbl + int(round(19 * scale * ss))
            left_right = int(round(200 * scale * ss))
            self._draw_strip_rows(
                img,
                d,
                gpt_state,
                x_dot,
                x_lbl,
                x_val,
                left_right,
                sh,
                scale,
                ss,
                light,
                muted,
                f_lbl,
                f_val,
                f_cd,
                lbl_fg,
                val_fg,
                dim_fg,
                tshadow,
                dot_ring,
                pending_sub="暂无数据",
            )

            div_x = int(round(210 * scale * ss))
            d.line(
                (div_x, int(round(sh * 0.20)), div_x, int(round(sh * 0.80))),
                fill=div_c,
                width=max(1, int(round(1.0 * scale * ss))),
            )

            x2_dot = int(round(252 * scale * ss))
            x2_lbl = x2_dot + dot_r + int(round(5 * scale * ss))
            x2_val = x2_lbl + int(round(19 * scale * ss))
            x2_right = sw - int(round(10 * scale * ss))

            if agy_ready:
                gid, _gshort, agy_rows = agy_state  # type: ignore[misc]
                low_id = str(gid).lower()
                is_claude = ("claude" in low_id) or (low_id == "3p")
                if is_claude:
                    pending_logos.append(("claude", 229 * scale, 19 * scale, 20 * scale, 1.0))
                else:
                    pending_logos.append(("gemini", 229 * scale, 19 * scale, 21 * scale, 1.0))
                caret_c = logo_fg if agy_chip_hov else logo_dim
                draw_tiny_caret(d, 242.2 * scale * ss, 27.5 * scale * ss, 1.9 * scale * ss, caret_c)
                self._draw_strip_rows(
                    img,
                    d,
                    agy_rows,  # type: ignore[arg-type]
                    x2_dot,
                    x2_lbl,
                    x2_val,
                    x2_right,
                    sh,
                    scale,
                    ss,
                    light,
                    muted,
                    f_lbl,
                    f_val,
                    f_cd,
                    lbl_fg,
                    val_fg,
                    dim_fg,
                    tshadow,
                    dot_ring,
                    pending_sub="待同步",
                )
            else:
                pending_logos.append(("gemini", 229 * scale, 19 * scale, 20 * scale, 0.45))
                self._draw_strip_rows(
                    img,
                    d,
                    ("pending", "待同步"),
                    x2_dot,
                    x2_lbl,
                    x2_val,
                    x2_right,
                    sh,
                    scale,
                    ss,
                    light,
                    muted,
                    f_lbl,
                    f_val,
                    f_cd,
                    lbl_fg,
                    val_fg,
                    dim_fg,
                    tshadow,
                    dot_ring,
                    pending_sub="待同步",
                )
        else:
            self._agy_chip_rect = None
            x_dot = int(round(11 * scale * ss))
            x_lbl = x_dot + dot_r + int(round(5 * scale * ss))
            x_val = x_lbl + int(round(20 * scale * ss))
            left_right = sw - int(round(10 * scale * ss))
            self._draw_strip_rows(
                img,
                d,
                gpt_state,
                x_dot,
                x_lbl,
                x_val,
                left_right,
                sh,
                scale,
                ss,
                light,
                muted,
                f_lbl,
                f_val,
                f_cd,
                lbl_fg,
                val_fg,
                dim_fg,
                tshadow,
                dot_ring,
                pending_sub="暂无数据",
            )

        out = img.resize((w, h), Image.Resampling.LANCZOS)
        # Composite official brand PNGs once at final output resolution for maximum sharpness
        for brand, lx, ly, lsz, lalpha in pending_logos:
            draw_brand_logo(out, brand, lx, ly, lsz, light=light, alpha=lalpha)
        return out

    def _render_current(self, now: float | None = None, force: bool = False) -> bool:
        ts_now = now if now is not None else dt.datetime.now().timestamp()
        x, y, w, h, tb_h = self._calc_dims()
        light = self._is_light()
        row_state = self._row_view_state(self._snapshot, ts_now)
        agy_state = self._agy_row_view_state(self._agy_snapshot, ts_now)
        sig = (
            x,
            y,
            w,
            h,
            tb_h,
            light,
            self._taskbar_style,
            material.mode,
            self._show_bars,
            self._show_agy,
            self._agy_active_group,
            self._hovered,
            self._hover_part,
            self._muted,
            row_state,
            agy_state,
        )
        if not force and sig == self._last_render_sig:
            return False
        self._last_render_sig = sig
        self._last_geom = (x, y, w, h)
        self._last_tb_h = tb_h
        img = self.render_image(self._snapshot, self._muted, ts_now, w, h, tb_h)
        self._glass.render(
            img,
            x,
            y,
            0,
            max(6, round(10 * tb_h / 48)),
            show_rim=(self._taskbar_style == "glass" or self._hovered or material.mode == "liquid"),
        )
        self.render_count += 1
        return True

    def refresh_view(
        self,
        snapshot: QuotaSnapshot | None,
        muted: bool,
        now: float | None = None,
        predictions: dict[str, object] | None = None,
        agy_snapshot: AgySnapshot | None = None,
        agy_predictions: dict[str, dict[str, object]] | None = None,
    ) -> bool:
        self._snapshot = snapshot
        self._muted = bool(muted)
        if predictions is not None:
            self._predictions = predictions
        if agy_snapshot is not None:
            self._agy_snapshot = agy_snapshot
        if agy_predictions is not None:
            self._agy_predictions = agy_predictions
        changed = self._render_current(now=now, force=False)
        if changed and self._tooltip_shown:
            self._show_tooltip_now()
        return changed
