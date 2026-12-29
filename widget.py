from __future__ import annotations

import datetime as dt
import time
import tkinter as tk
from typing import Callable

from PIL import Image, ImageDraw

from agy_reader import AgyGroup, AgySnapshot, compact_group_label, select_agy_group
from codex_reader import (
    QuotaSnapshot,
    QuotaWindow,
    format_duration_compact,
    format_duration_short,
    format_reset_time,
)
import material
from glass_ui import GlassTooltip, HitRect, LayeredGlassWindow, composite_gradient_pill, draw_brand_logo, draw_fluent_icon, draw_shadow_rounded_rect, draw_text_shadowed, load_font, quota_bar_gradient
from monitors import (
    bottom_right_on_monitor,
    clamp_to_monitor,
    find_monitor_for_rect,
    get_dpi_for_monitor,
    get_preferred_monitor,
    get_primary_monitor,
    get_secondary_monitor,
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
    return f"{int(round(rate_per_hour))}%/h" if rate_per_hour >= 10 else f"{rate_per_hour:.1f}%/h"


def _unpack_prediction(val: object) -> tuple[float | None, bool, float | None, float | None]:
    if val is None:
        return None, False, None, None
    if isinstance(val, (int, float)):
        return float(val), True, None, None
    return (
        getattr(val, "seconds_to_empty", None),
        bool(getattr(val, "will_exhaust_before_reset", False)),
        getattr(val, "burn_rate_per_hour", None),
        getattr(val, "projected_remaining_at_reset", None),
    )


def _fmt_age(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    if sec < 60:
        return "刚刚"
    if sec < 3600:
        return f"{sec // 60}m前"
    if sec < 86400:
        return f"{sec // 3600}h前"
    return f"{sec // 86400}d前"


def _palette(light: bool, opacity: float) -> dict[str, tuple[int, int, int, int]]:
    op = max(0.35, min(0.96, float(opacity)))
    card_a = int(round(255 * op))
    is_liquid = (material.mode == "liquid" and material.enabled())
    tile_a = int(round(255 * ((0.42 if is_liquid else 0.58) if light else (0.08 if is_liquid else 0.085))))
    if material.enabled() and material.mode in ("liquid", "frost") and light:
        tile_a = 76 if is_liquid else 110
    if light:
        return {
            "card_fill": (248, 250, 254, card_a),
            "card_border": (255, 255, 255, 245 if is_liquid else 232),
            "tile_fill": (255, 255, 255, tile_a),
            "tile_border": (255, 255, 255, 238 if is_liquid else 210),
            "track": (15, 23, 42, 28 if is_liquid else 24),
            "text": (10, 15, 28, 255) if is_liquid else (15, 23, 42, 255),
            "muted": (30, 41, 59, 255) if is_liquid else (71, 85, 105, 240),
            "subtle": (51, 65, 85, 250) if is_liquid else (100, 116, 139, 225),
            "badge_bg": (59, 130, 246, 48 if is_liquid else 32),
            "badge_fg": (30, 64, 175, 255) if is_liquid else (29, 78, 216, 255),
            "chip_bg": (15, 23, 42, 14),
            "btn_hover": (15, 23, 42, 28),
            "pin_active": (29, 78, 216, 255),
            "mute_active": (146, 64, 14, 255) if is_liquid else (217, 119, 6, 255),
            "warn_text": (146, 64, 14, 255) if is_liquid else (217, 119, 6, 255),
        }
    return {
        "card_fill": (18, 22, 32, max(175, card_a)),
        "card_border": (255, 255, 255, 118 if is_liquid else 52),
        "tile_fill": (255, 255, 255, tile_a),
        "tile_border": (255, 255, 255, 76 if is_liquid else 34),
        "track": (255, 255, 255, 42 if is_liquid else 38),
        "text": (248, 250, 252, 255),
        "muted": (226, 232, 240, 255) if is_liquid else (218, 226, 238, 250),
        "subtle": (203, 213, 225, 248) if is_liquid else (186, 198, 216, 240),
        "badge_bg": (96, 165, 250, 56 if is_liquid else 48),
        "badge_fg": (186, 230, 253, 255) if is_liquid else (147, 197, 253, 255),
        "chip_bg": (255, 255, 255, 22),
        "btn_hover": (255, 255, 255, 42),
        "pin_active": (125, 211, 252, 255),
        "mute_active": (253, 224, 71, 255) if is_liquid else (251, 191, 36, 255),
        "warn_text": (253, 224, 71, 255) if is_liquid else (251, 191, 36, 255),
    }


def build_button_tooltip_text(
    cmd: str,
    mode: str = "taskbar",
    compact: bool = False,
    topmost: bool = False,
    muted: bool = False,
    theme: str = "auto",
    opacity: float = 0.78,
) -> str:
    """Human-readable tooltip explanation for every icon button and footer chip."""
    if cmd == "toggle_compact":
        if mode == "taskbar":
            return "切到独立悬浮卡片（可自由拖动）"
        return "展开完整详情卡片" if compact else "切到精简胶囊模式"
    if cmd == "toggle_topmost":
        return "取消窗口置顶" if topmost else "窗口置顶（始终保持最前）"
    if cmd == "refresh":
        return "立即刷新额度数据"
    if cmd == "hide_widget":
        return "收起卡片（可从任务栏或托盘打开）"
    if cmd == "open_codex":
        return "打开 Codex 桌面应用"
    if cmd == "open_antigravity":
        return "打开 Antigravity 桌面应用"
    if cmd == "open_notion":
        return "打开 Notion 项目交接页"
    if cmd == "cycle_opacity":
        if opacity <= 0.68:
            return "透明度：轻透（点击切到半透）"
        if opacity >= 0.86:
            return "透明度：浓霜（点击切到轻透）"
        return "透明度：半透（点击切到浓霜）"
    if cmd == "cycle_theme":
        nxt = {"auto": "浅色", "light": "深色", "dark": "自动"}.get(theme, "浅色")
        cur = {"auto": "自动", "light": "浅色", "dark": "深色"}.get(theme, "自动")
        return f"主题：{cur}（点击切到{nxt}）"
    if cmd == "toggle_mute":
        return "点击恢复提醒通知" if muted else "点击暂停提醒（右键可定时静音）"
    if cmd == "agy_sel:all":
        return "卡片内并排显示全部模型池"
    if cmd.startswith("agy_sel:"):
        target = cmd.split(":", 1)[1]
        if target == "gemini":
            return "切换到 Gemini（同步到任务栏）"
        if target in ("3p", "claude"):
            return "切换到 Claude/GPT（同步到任务栏）"
        return f"切换到 {target}（同步到任务栏）"
    return ""


class FloatingWidget:
    """True per-pixel transparent frosted glass popup / floating card & compact pill."""

    def __init__(
        self,
        root: tk.Tk,
        x: int | None,
        y: int | None,
        topmost: bool,
        compact: bool,
        alpha: float,
        on_action: Callable[[str], None],
        on_move: Callable[[int, int], None],
        poll_interval_seconds: int = 15,
        preferred_monitor: str = "secondary",
        theme: str = "auto",
        taskbar_style: str = "transparent",
        mode: str = "taskbar",
        show_agy: bool = True,
        agy_active_group: str = "gemini",
        agy_card_mode: str = "selected",
    ) -> None:
        self.root = root
        self._topmost = bool(topmost)
        self._compact = bool(compact)
        self._opacity = max(0.35, min(0.96, float(alpha)))
        self._on_action = on_action
        self._on_move = on_move
        self._poll_interval = max(5, int(poll_interval_seconds))
        self._preferred_monitor = preferred_monitor or "secondary"
        self._theme = theme if theme in ("auto", "light", "dark") else "auto"
        self._taskbar_style = taskbar_style if taskbar_style in ("transparent", "glass") else "transparent"
        self._mode = mode if mode in ("taskbar", "card", "compact") else "taskbar"
        self._show_agy = bool(show_agy)
        self._agy_active_group = (agy_active_group or "gemini").strip().lower()
        self._agy_card_mode = agy_card_mode if agy_card_mode in ("selected", "all") else "selected"

        self._snapshot: QuotaSnapshot | None = None
        self._predictions: dict[str, object] = {}
        self._agy_snapshot: AgySnapshot | None = None
        self._agy_predictions: dict[str, dict[str, object]] = {}
        self._muted = False
        self._muted_label = "提醒"
        self._hit_rects: list[HitRect] = []
        self._tile_rects: list[HitRect] = []
        self._hovered_btn: str | None = None
        self._hovered_tile: int | None = None
        self._btn_hover_since: float | None = None
        self._btn_tooltip_shown = False
        self._btn_tooltip_delay = 0.18
        self._drag_start: tuple[int, int] | None = None
        self._win_origin: tuple[int, int] | None = None
        self._drag_btn: str | None = None
        self._drag_moved = False
        self._shadow_pad = 12
        self._last_render_sig: tuple[object, ...] | None = None
        self.render_count = 0

        self._x = 0
        self._y = 0
        self._w = 390
        self._h = 224

        self._tooltip = GlassTooltip(class_name="GPTQuotaCardTooltipWnd")
        self._glass = LayeredGlassWindow(
            class_name="GPTQuotaGlassCardWnd",
            title=f"{APP_NAME} v{__version__}",
            topmost=self._topmost,
            no_activate=True,
            on_left_press=self._on_press,
            on_left_move=self._on_motion,
            on_left_release=self._on_release,
            on_double_click=self._on_double_click,
            on_right_click=self._show_context_menu,
            on_hover=self._on_hover,
            cursor_hit_test=lambda lx, ly: self._hit_test(lx, ly) is not None,
        )
        self._place_initial(x, y)

    def _cancel_tooltip(self) -> None:
        self._btn_hover_since = None
        self._btn_tooltip_shown = False
        self._tooltip.hide()

    def _show_btn_tooltip_now(self) -> None:
        if not self.visible or not self._hovered_btn or self._drag_start is not None:
            return
        hr = next((item for item in self._hit_rects if item.name == self._hovered_btn), None)
        if hr is None:
            return
        text = build_button_tooltip_text(
            hr.name,
            mode=self._mode,
            compact=self._compact,
            topmost=self._topmost,
            muted=self._muted,
            theme=self._theme,
            opacity=self._opacity,
        )
        if not text:
            return
        self._btn_tooltip_shown = True
        scale = self._current_scale()
        self._tooltip.show(
            text,
            self._x + hr.x1,
            self._y + hr.y1,
            max(1, hr.x2 - hr.x1),
            light=self._is_light(),
            scale=scale,
            anchor_h=max(1, hr.y2 - hr.y1),
            center_on_anchor=True,
        )

    def poll_events(self) -> None:
        self._glass.drain_events()
        if (
            self.visible
            and self._hovered_btn is not None
            and self._drag_start is None
            and not self._btn_tooltip_shown
            and self._btn_hover_since is not None
            and (time.monotonic() - self._btn_hover_since) >= self._btn_tooltip_delay
        ):
            self._show_btn_tooltip_now()

    def _is_light(self) -> bool:
        if self._theme == "light":
            return True
        if self._theme == "dark":
            return False
        return is_system_light_taskbar()

    def _current_scale(self) -> float:
        mons = list_monitors()
        mon = find_monitor_for_rect(self._x, self._y, self._w, self._h, mons) or get_preferred_monitor(
            self._preferred_monitor, mons
        )
        if mon is None:
            return 1.0
        return max(0.9, min(2.2, get_dpi_for_monitor(mon) / 96.0))

    def _card_size(self, scale: float) -> tuple[int, int]:
        pad = int(round(self._shadow_pad * scale))
        if self._compact:
            cw = 428 if self._show_agy else 332
            return int(round(cw * scale)) + pad * 2, int(round(38 * scale)) + pad * 2
        if not self._show_agy:
            return int(round(392 * scale)) + pad * 2, int(round(212 * scale)) + pad * 2
        if self._agy_snapshot is not None and self._agy_snapshot.available and self._agy_snapshot.groups:
            if self._agy_card_mode == "all":
                n_groups = min(4, len(self._agy_snapshot.groups))
                n_rows = (n_groups + 1) // 2
                agy_h = n_rows * 78 + (n_rows - 1) * 8
            else:
                agy_h = 114
        else:
            agy_h = 56
        # top(14) + header(30) + sec1(18) + gpt(128) + gap(12) + sec2(22) + agy_h + foot(34) + bottom(12)
        base_h = 14 + 30 + 18 + 128 + 12 + 22 + agy_h + 34 + 12
        return int(round(406 * scale)) + pad * 2, int(round(base_h * scale)) + pad * 2

    def _place_initial(self, ix: int | None, iy: int | None) -> None:
        mons = list_monitors()
        target = get_preferred_monitor(self._preferred_monitor, mons)
        scale = (get_dpi_for_monitor(target) / 96.0) if target else 1.0
        w, h = self._card_size(scale)
        self._w, self._h = w, h
        if ix is not None and iy is not None:
            mon = find_monitor_for_rect(int(ix), int(iy), w, h, mons)
            if mon is not None:
                self._x, self._y = clamp_to_monitor(int(ix), int(iy), w, h, mon)
                return
        if target is not None:
            self._x, self._y = bottom_right_on_monitor(target, w, h, margin_x=16, margin_y=16)
        else:
            self._x, self._y = 24, 24

    def _hit_test(self, lx: int, ly: int) -> str | None:
        for hr in self._hit_rects:
            if hr.contains(lx, ly):
                return hr.name
        return None

    def _tile_hit_test(self, lx: int, ly: int) -> int | None:
        if self._compact:
            return None
        for idx, tr in enumerate(self._tile_rects):
            if tr.contains(lx, ly):
                return idx
        return None

    def _on_hover(self, lx: int | None, ly: int | None) -> None:
        btn = self._hit_test(lx, ly) if (lx is not None and ly is not None) else None
        tile = self._tile_hit_test(lx, ly) if (lx is not None and ly is not None and btn is None) else None
        self._glass.set_cursor_hand(btn is not None)
        if btn != self._hovered_btn:
            self._cancel_tooltip()
            if btn is not None:
                self._btn_hover_since = time.monotonic()
        if btn != self._hovered_btn or tile != self._hovered_tile:
            self._hovered_btn = btn
            self._hovered_tile = tile
            if self.visible:
                self.refresh_view(
                    self._snapshot,
                    self._muted,
                    predictions=self._predictions,
                    agy_snapshot=self._agy_snapshot,
                    agy_predictions=self._agy_predictions,
                    force=True,
                )

    def _on_press(self, lx: int, ly: int, sx: int, sy: int) -> None:
        self._cancel_tooltip()
        self._drag_btn = self._hit_test(lx, ly)
        self._drag_start = (sx, sy)
        self._win_origin = (self._x, self._y)
        self._drag_moved = False

    def _on_motion(self, _lx: int, _ly: int, sx: int, sy: int) -> None:
        if self._drag_btn is not None or not self._drag_start or not self._win_origin:
            return
        dx = sx - self._drag_start[0]
        dy = sy - self._drag_start[1]
        if abs(dx) >= 3 or abs(dy) >= 3:
            self._drag_moved = True
        if self._drag_moved:
            self._x = self._win_origin[0] + dx
            self._y = self._win_origin[1] + dy
            self._glass.move(self._x, self._y)

    def _on_release(self, lx: int, ly: int, _sx: int, _sy: int) -> None:
        if self._drag_btn is not None:
            if self._hit_test(lx, ly) == self._drag_btn:
                self._on_action(self._drag_btn)
        elif self._drag_moved:
            self.refresh_view(
                self._snapshot,
                self._muted,
                predictions=self._predictions,
                agy_snapshot=self._agy_snapshot,
                agy_predictions=self._agy_predictions,
                force=True,
            )
            self._on_move(self._x, self._y)
        self._drag_btn = None
        self._drag_start = None
        self._win_origin = None
        self._drag_moved = False

    def _on_double_click(self, lx: int, ly: int) -> None:
        if self._hit_test(lx, ly) is None:
            self._on_action("toggle_compact")

    def _show_context_menu(self, sx: int, sy: int) -> None:
        self._cancel_tooltip()
        self._on_action("show_menu")

    def set_theme(self, theme: str) -> None:
        if theme in ("auto", "light", "dark"):
            self._theme = theme
            self.refresh_view(
                self._snapshot,
                self._muted,
                predictions=self._predictions,
                agy_snapshot=self._agy_snapshot,
                agy_predictions=self._agy_predictions,
                force=True,
            )

    def set_opacity(self, opacity: float) -> None:
        self._opacity = max(0.35, min(0.96, float(opacity)))
        self.refresh_view(
            self._snapshot,
            self._muted,
            predictions=self._predictions,
            agy_snapshot=self._agy_snapshot,
            agy_predictions=self._agy_predictions,
            force=True,
        )

    def set_show_agy(self, show_agy: bool) -> None:
        self._show_agy = bool(show_agy)
        self.refresh_view(
            self._snapshot,
            self._muted,
            predictions=self._predictions,
            agy_snapshot=self._agy_snapshot,
            agy_predictions=self._agy_predictions,
            force=True,
        )

    def set_agy_view(self, active_group: str, card_mode: str | None = None) -> None:
        def selected():
            key = "all" if self._agy_card_mode == "all" else self._agy_active_group
            return next((hit for hit in self._hit_rects if hit.name == "agy_sel:"+key), None)
        previous = selected()
        self._agy_active_group = (active_group or "gemini").strip().lower()
        if card_mode in ("selected", "all"):
            self._agy_card_mode = card_mode
        self.refresh_view(
            self._snapshot,
            self._muted,
            predictions=self._predictions,
            agy_snapshot=self._agy_snapshot,
            agy_predictions=self._agy_predictions,
            force=True,
        )

        self._glass.slide(previous,selected())

    def set_taskbar_style(self, style: str) -> None:
        self._taskbar_style = style

    def position_above_rect(self, ax: int, ay: int, aw: int, ah: int) -> None:
        self._compact = False
        mons = list_monitors()
        mon = find_monitor_for_rect(ax, ay, aw, ah, mons) or get_preferred_monitor(self._preferred_monitor, mons)
        scale = (get_dpi_for_monitor(mon) / 96.0) if mon else 1.0
        w, h = self._card_size(scale)
        pad = int(round(self._shadow_pad * scale))
        x = ax + aw - (w - pad)
        y = ay - (h - pad) - int(round(10 * scale))
        if mon is not None:
            x, y = clamp_to_monitor(x, y, w, h, mon)
        self._x, self._y, self._w, self._h = x, y, w, h
        self.refresh_view(
            self._snapshot,
            self._muted,
            predictions=self._predictions,
            agy_snapshot=self._agy_snapshot,
            agy_predictions=self._agy_predictions,
            force=True,
        )

    def move_to_monitor(self, which: str) -> tuple[int, int]:
        self._preferred_monitor = which
        mons = list_monitors()
        target = get_secondary_monitor(mons) if which == "secondary" else get_primary_monitor(mons)
        if target is None:
            target = get_primary_monitor(mons)
        scale = (get_dpi_for_monitor(target) / 96.0) if target else 1.0
        w, h = self._card_size(scale)
        if target is not None:
            self._x, self._y = bottom_right_on_monitor(target, w, h, margin_x=16, margin_y=16)
        else:
            self._x, self._y = 24, 24
        self._w, self._h = w, h
        self.refresh_view(
            self._snapshot,
            self._muted,
            predictions=self._predictions,
            agy_snapshot=self._agy_snapshot,
            agy_predictions=self._agy_predictions,
            force=True,
        )
        return self._x, self._y

    def set_mode(self, mode: str) -> None:
        if mode in ("taskbar", "card", "compact"):
            self._mode = mode
            self._cancel_tooltip()

    def set_visible(self, visible: bool, force_topmost: bool | None = None) -> None:
        if not visible:
            self._cancel_tooltip()
        else:
            self.refresh_view(
                self._snapshot,
                self._muted,
                predictions=self._predictions,
                agy_snapshot=self._agy_snapshot,
                agy_predictions=self._agy_predictions,
                force=False,
            )
        top = self._topmost if force_topmost is None else bool(force_topmost)
        self._glass.set_visible(visible, topmost=top)

    @property
    def visible(self) -> bool:
        return self._glass.visible

    @property
    def rect(self) -> tuple[int, int, int, int]:
        return self._x, self._y, self._w, self._h

    def set_topmost(self, topmost: bool) -> None:
        self._topmost = bool(topmost)
        self._glass.set_topmost(self._topmost)
        self.refresh_view(
            self._snapshot,
            self._muted,
            predictions=self._predictions,
            agy_snapshot=self._agy_snapshot,
            agy_predictions=self._agy_predictions,
            force=True,
        )

    def set_compact(self, compact: bool) -> None:
        self._compact = bool(compact)
        self.refresh_view(
            self._snapshot,
            self._muted,
            predictions=self._predictions,
            agy_snapshot=self._agy_snapshot,
            agy_predictions=self._agy_predictions,
            force=True,
        )

    def set_muted(self, muted: bool, label: str | None = None) -> None:
        self._muted = bool(muted)
        if label is not None:
            self._muted_label = label
        else:
            self._muted_label = "已静音" if self._muted else "提醒"

    def destroy(self) -> None:
        self._cancel_tooltip()
        self._tooltip.destroy()
        self._glass.destroy()

    def _draw_progress_bar(
        self,
        d: ImageDraw.ImageDraw,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        pct: float | None,
        track: tuple[int, int, int, int],
        fill: tuple[int, int, int, int],
    ) -> None:
        rad = max(2, (y2 - y1) // 2)
        d.rounded_rectangle((x1, y1, x2, y2), radius=rad, fill=track)
        if pct is None or pct <= 0:
            return
        total = x2 - x1
        fw = max(y2 - y1, int(round(total * max(0.0, min(100.0, pct)) / 100.0)))
        d.rounded_rectangle((x1, y1, min(x2, x1 + fw), y2), radius=rad, fill=fill)

    def _agy_sig(self, now: float) -> tuple[object, ...]:
        if not self._show_agy:
            return ("hidden",)
        ag = self._agy_snapshot
        if ag is None or not ag.available or not ag.groups:
            return ("pending", ag.error if (ag and ag.error) else "")
        g_rows = []
        for g in ag.groups[:4]:
            gp = self._agy_predictions.get(g.id) or {}
            w_rows = []
            for key in ("primary", "secondary"):
                w = g.windows.get(key)
                if w is None:
                    w_rows.append((key, None))
                    continue
                el = bool(w.resets_at is not None and now >= w.resets_at)
                cd_s = format_duration_short(max(0.0, w.resets_at - now)) if (w.resets_at and not el) else ""
                _s, will_ex, rate, proj = _unpack_prediction(gp.get(key))
                w_rows.append((key, round(w.raw_used_percent, 1), el, cd_s, will_ex, rate, proj))
            g_rows.append((g.id, g.name, tuple(w_rows)))
        age_str = _fmt_age(now - ag.observed_ts) if ag.observed_ts else ""
        return ("ok", self._agy_active_group, self._agy_card_mode, ag.stale, age_str, tuple(g_rows))

    def _build_render_sig(self, snapshot: QuotaSnapshot | None, muted: bool, now: float, scale: float) -> tuple[object, ...]:
        light = self._is_light()
        agy_s = self._agy_sig(now)
        if snapshot is None or not snapshot.available:
            return (
                self._compact,
                self._show_agy,
                self._theme,
                light,
                material.effective_mode(),
                round(self._opacity, 2),
                round(scale, 2),
                self._topmost,
                muted,
                self._muted_label,
                self._hovered_btn,
                self._hovered_tile,
                self._x,
                self._y,
                "unavailable",
                snapshot.error if snapshot else "",
                agy_s,
            )
        rows: list[tuple[object, ...]] = []
        for key in ("primary", "secondary"):
            wdata = snapshot.windows.get(key)
            if wdata is None:
                rows.append((key, None))
                continue
            elapsed = bool(wdata.resets_at is not None and now >= wdata.resets_at)
            if elapsed:
                cd_str = f"{format_reset_time(wdata.resets_at, now)} 已过重置"
            elif wdata.resets_at:
                cd_str = f"{format_reset_time(wdata.resets_at, now)} 重置 · {format_duration_compact(max(0.0, wdata.resets_at - now))}"
            else:
                cd_str = "重置时间未知"
            secs, will_ex, rate, proj = _unpack_prediction(self._predictions.get(key))
            if elapsed:
                est_str = ""
            elif will_ex and secs is not None:
                est_str = f"ex:{format_duration_short(secs)}:{rate}"
            elif rate is not None and proj is not None:
                est_str = f"ok:{rate}:{proj}"
            else:
                est_str = ""
            rows.append((key, wdata.label, round(wdata.raw_used_percent, 1), elapsed, cd_str, est_str))
        age_str = _fmt_age(now - snapshot.observed_ts) if snapshot.observed_ts else ""
        return (
            self._compact,
            self._show_agy,
            self._theme,
            light,
            material.effective_mode(),
            round(self._opacity, 2),
            round(scale, 2),
            self._topmost,
            muted,
            self._muted_label,
            self._hovered_btn,
            self._hovered_tile,
            self._x,
            self._y,
            snapshot.plan_type,
            tuple(rows),
            age_str,
            int(snapshot.observed_ts or 0),
            agy_s,
        )

    def _bar_gradient(
        self, rem_b: float, el_b: bool, will_b: bool, light: bool, muted: bool
    ) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int]]:
        c_start, _c_mid, c_end = quota_bar_gradient(rem_b, el_b, will_b, light, muted)
        return c_start, c_end

    def render_image(self, snapshot: QuotaSnapshot | None, muted: bool, now: float, scale: float) -> tuple[Image.Image, list[HitRect], list[HitRect]]:
        light = self._is_light()
        pal = _palette(light, self._opacity)
        ss = 2
        pad = int(round(self._shadow_pad * scale))
        w, h = self._card_size(scale)
        hits: list[HitRect] = []
        tile_rects: list[HitRect] = []

        if self._compact:
            img = draw_shadow_rounded_rect(
                w,
                h,
                pad=pad,
                radius=int(round(19 * scale)),
                fill=pal["card_fill"],
                border=pal["card_border"],
                shadow_alpha=46 if light else 92,
                shadow_blur=6,
                scale=ss,
            )
            ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
            od = ImageDraw.Draw(ov)
            ix1 = (pad + int(round(14 * scale))) * ss
            cy = (h * ss) // 2

            btn_w = int(round(20 * scale))
            btn_h = int(round(22 * scale))
            cbtn_info = []
            for idx, (cmd, kind) in enumerate((("hide_widget", "close"), ("toggle_compact", "expand"))):
                bx2 = w - pad - int(round(8 * scale)) - idx * (btn_w + int(round(2 * scale)))
                bx1 = bx2 - btn_w
                by1 = (h - btn_h) // 2
                by2 = by1 + btn_h
                hits.append(HitRect(cmd, bx1, by1, bx2, by2))
                if self._hovered_btn == cmd:
                    od.rounded_rectangle(
                        (bx1 * ss, by1 * ss, bx2 * ss, by2 * ss),
                        radius=int(round(6 * scale * ss)),
                        fill=pal["btn_hover"],
                    )
                cbtn_info.append((kind, bx1, bx2))

            img = Image.alpha_composite(img, ov)
            d = ImageDraw.Draw(img)
            for kind, bx1, bx2 in cbtn_info:
                draw_fluent_icon(
                    d,
                    kind,
                    (bx1 + bx2) * ss // 2,
                    cy,
                    4.8 * scale * ss,
                    pal["muted"],
                    stroke=max(2, int(round(1.3 * scale * ss))),
                )

            p = snapshot.primary if (snapshot and snapshot.available) else None
            s = snapshot.secondary if (snapshot and snapshot.available) else None
            dot_c = _accent_rgba(
                (100.0 if (p and p.resets_at and now >= p.resets_at) else p.raw_remaining_percent) if p else None,
                bool(p and p.resets_at and now >= p.resets_at),
                light,
                muted,
            )
            dr = int(round(4 * scale * ss))
            d.ellipse((ix1 - dr // 2, cy - dr, ix1 + dr * 3 // 2, cy + dr), fill=dot_c)

            if self._show_agy:
                parts = ["GPT"]
                if p is not None:
                    el = bool(p.resets_at is not None and now >= p.resets_at)
                    parts.append("5h 重置*" if el else f"5h {_fmt_pct(p.raw_remaining_percent)}")
                if s is not None:
                    el = bool(s.resets_at is not None and now >= s.resets_at)
                    parts.append("周 重置*" if el else f"周 {_fmt_pct(s.raw_remaining_percent)}")
                if self._agy_snapshot and self._agy_snapshot.available and self._agy_snapshot.groups:
                    ag, _gi = select_agy_group(self._agy_snapshot, self._agy_active_group)
                    if ag is not None:
                        ag_bits = [f"AGY {ag.short_name}"]
                        for wk, wl in (("primary", "5h"), ("secondary", "周")):
                            wg = ag.windows.get(wk)
                            if wg is not None:
                                el_g = bool(wg.resets_at is not None and now >= wg.resets_at)
                                ag_bits.append(f"{wl} " + ("重置*" if el_g else _fmt_pct(wg.raw_remaining_percent)))
                        parts.append("｜ " + " ".join(ag_bits))
                    else:
                        parts.append("｜ AGY 待同步")
                else:
                    parts.append("｜ AGY 待同步")
                if muted:
                    parts.append("静音")
                sep_txt = " · ".join(parts).replace(" · ｜ ", "  ｜  ")
            else:
                parts = ["ChatGPT/Codex"]
                if p is not None:
                    el = bool(p.resets_at is not None and now >= p.resets_at)
                    if el:
                        parts.append(f"{p.short_label} 重置*")
                    else:
                        cd = format_duration_short(p.resets_at - now) if p.resets_at else ""
                        parts.append(f"{p.short_label} {_fmt_pct(p.raw_remaining_percent)}" + (f" ({cd})" if cd else ""))
                if s is not None:
                    el = bool(s.resets_at is not None and now >= s.resets_at)
                    parts.append(f"{s.short_label} " + ("重置*" if el else _fmt_pct(s.raw_remaining_percent)))
                if muted:
                    parts.append("静音")
                sep_txt = " · ".join(parts)
            f_txt = load_font("ui_bold", int(round((11.0 if self._show_agy else 11.5) * scale * ss)))
            d.text((ix1 + int(round(11 * scale * ss)), cy), sep_txt, font=f_txt, fill=pal["text"], anchor="lm")
            return img.resize((w, h), Image.Resampling.LANCZOS), hits, tile_rects

        # Full Fluent frosted glass card (concentric radii: outer 16, inner tile 11)
        img = draw_shadow_rounded_rect(
            w,
            h,
            pad=pad,
            radius=int(round(16 * scale)),
            fill=pal["card_fill"],
            border=pal["card_border"],
            min_glass_alpha=None if light else (162 if material.mode == "liquid" else 182),
            shadow_alpha=58 if light else 112,
            shadow_blur=8,
            scale=ss,
        )
        ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
        od = ImageDraw.Draw(ov)

        left = pad + int(round(16 * scale))
        right = w - pad - int(round(16 * scale))
        top = pad + int(round(14 * scale))

        od.line(
            ((pad + int(round(18 * scale))) * ss, (pad + 1) * ss, (w - pad - int(round(18 * scale))) * ss, (pad + 1) * ss),
            fill=(255, 255, 255, 210 if light else 76),
            width=max(1, ss // 2),
        )

        hcy = (top + int(round(11 * scale))) * ss
        p = snapshot.primary if (snapshot and snapshot.available) else None
        p_elapsed = bool(p and p.resets_at is not None and now >= p.resets_at)
        p_rem = (100.0 if p_elapsed else p.raw_remaining_percent) if p else None
        dot_c = _accent_rgba(p_rem, p_elapsed, light, muted)
        dr = int(round(4.0 * scale * ss))
        dx = left * ss + dr
        halo_r = int(round(7.0 * scale * ss))
        halo_c = (dot_c[0], dot_c[1], dot_c[2], 42 if light else 54)
        od.ellipse((dx - halo_r, hcy - halo_r, dx + halo_r, hcy + halo_r), fill=halo_c)
        od.ellipse((dx - dr, hcy - dr, dx + dr, hcy + dr), fill=dot_c)

        header_title = "AI 额度" if self._show_agy else "ChatGPT/Codex额度"
        f_title = load_font("ui_bold", int(round(13.5 * scale * ss)))
        title_x = dx + dr + int(round(7 * scale * ss))
        tb = od.textbbox((title_x, hcy), header_title, font=f_title, anchor="lm")

        plan_txt = ((snapshot.plan_type if snapshot and snapshot.plan_type else "")).upper()
        f_badge = load_font("ui_bold", int(round(9.0 * scale * ss)))
        bx1 = tb[2] + int(round(8 * scale * ss))
        bw = 0
        if plan_txt and not self._show_agy:
            bb = od.textbbox((0, 0), plan_txt, font=f_badge)
            bw = bb[2] - bb[0] + int(round(10 * scale * ss))
            bh = int(round(15 * scale * ss))
            od.rounded_rectangle((bx1, hcy - bh // 2, bx1 + bw, hcy + bh // 2), radius=int(round(5 * scale * ss)), fill=pal["badge_bg"])

        btns = [
            ("hide_widget", "hide", pal["muted"]),
            ("refresh", "refresh", pal["muted"]),
            ("toggle_topmost", "pin", pal["pin_active"] if self._topmost else pal["muted"]),
            ("toggle_compact", "compact", pal["muted"]),
        ]
        bw_px = int(round(24 * scale))
        bh_px = int(round(22 * scale))
        by1_px = top
        by2_px = by1_px + bh_px
        btn_draw_info: list[tuple[str, str, int, int, tuple[int, int, int, int]]] = []
        for idx, (cmd, kind, fg) in enumerate(btns):
            bx2_px = right - idx * (bw_px + int(round(3 * scale)))
            bx1_px = bx2_px - bw_px
            hits.append(HitRect(cmd, bx1_px, by1_px, bx2_px, by2_px))
            if self._hovered_btn == cmd:
                od.rounded_rectangle(
                    (bx1_px * ss, by1_px * ss, bx2_px * ss, by2_px * ss),
                    radius=int(round(6 * scale * ss)),
                    fill=pal["btn_hover"],
                )
            btn_draw_info.append((cmd, kind, bx1_px, bx2_px, fg))

        if self._show_agy:
            gpt_sec_y = top + int(round(30 * scale))
            tile_y = gpt_sec_y + int(round(18 * scale))
            tile_h = int(round(60 * scale))
            tile_gap = int(round(8 * scale))
        else:
            gpt_sec_y = 0
            tile_y = top + int(round(31 * scale))
            tile_h = int(round(64 * scale))
            tile_gap = int(round(8 * scale))

        is_liquid_card = (material.mode == "liquid" and material.enabled())
        tile_r_ss = int(round(11 * scale * ss))
        for idx in range(2):
            ty1 = tile_y + idx * (tile_h + tile_gap)
            ty2 = ty1 + tile_h
            tile_rects.append(HitRect(f"tile_{idx}", left, ty1, right, ty2))
            is_ht = self._hovered_tile == idx
            if is_liquid_card:
                tfill = (255, 255, 255, (140 if light else 54) if is_ht else (108 if light else 28))
                tborder = (255, 255, 255, 245 if is_ht else 218) if light else (255, 255, 255, 126 if is_ht else 78)
            elif is_ht:
                tfill = (255, 255, 255, 214 if light else 46)
                tborder = (15, 23, 42, 42) if light else (255, 255, 255, 76)
            else:
                tfill = (255, 255, 255, 182 if light else 26)
                tborder = (15, 23, 42, 16) if light else (255, 255, 255, 34)
            od.rounded_rectangle(
                (left * ss, ty1 * ss, right * ss, ty2 * ss),
                radius=tile_r_ss,
                fill=tfill,
                outline=tborder,
                width=max(1, ss // 2 if not is_ht else int(round(0.8 * ss))),
            )
            if is_liquid_card:
                ov.alpha_composite(
                    material.glass_tile_bevel((right - left) * ss, (ty2 - ty1) * ss, tile_r_ss, light=light, hovered=is_ht),
                    (left * ss, ty1 * ss),
                )

        agy_sec_y = 0
        agy_area_y = 0
        agy_area_h = 0
        agy_group_boxes: list[tuple[AgyGroup, int, int, int, int]] = []
        agy_selected_group: AgyGroup | None = None
        agy_tab_draw: list[tuple[str, str, int, int, bool, bool]] = []
        agy_plan_txt = (
            (self._agy_snapshot.plan_type or "").strip().upper()
            if (self._show_agy and self._agy_snapshot and self._agy_snapshot.available and self._agy_snapshot.plan_type)
            else ""
        )
        agy_plan_box: tuple[int, int, int, int] | None = None
        agy_has_groups = bool(self._show_agy and self._agy_snapshot and self._agy_snapshot.available and self._agy_snapshot.groups)
        agy_pending_brand: str | None = None
        sec_icon_slot_px = int(round(18 * scale))
        if self._show_agy:
            agy_sec_y = tile_y + 2 * tile_h + tile_gap + int(round(12 * scale))
            agy_area_y = agy_sec_y + int(round(22 * scale))
            f_sec_m = load_font("ui_bold", int(round(10.0 * scale * ss)))
            s2_cy_m = (agy_sec_y + int(round(9.5 * scale))) * ss
            agy_title_x_ss = (left + sec_icon_slot_px) * ss
            s2_bb_m = od.textbbox((agy_title_x_ss, s2_cy_m), "Antigravity", font=f_sec_m, anchor="lm")
            next_x_ss = s2_bb_m[2] + int(round(6 * scale * ss))
            if agy_plan_txt:
                apb_bb = od.textbbox((0, 0), agy_plan_txt, font=f_badge)
                apb_w = apb_bb[2] - apb_bb[0] + int(round(8 * scale * ss))
                apb_h = int(round(13.0 * scale * ss))
                agy_plan_box = (next_x_ss, s2_cy_m - apb_h // 2, next_x_ss + apb_w, s2_cy_m + apb_h // 2)
                od.rounded_rectangle(
                    agy_plan_box,
                    radius=int(round(4 * scale * ss)),
                    fill=pal["badge_bg"],
                )
                next_x_ss = agy_plan_box[2] + int(round(8 * scale * ss))
            else:
                next_x_ss = next_x_ss + int(round(2 * scale * ss))
            if agy_has_groups and self._agy_snapshot is not None:
                groups = self._agy_snapshot.groups[:4]
                agy_selected_group, _sg_idx = select_agy_group(self._agy_snapshot, self._agy_active_group)
                agy_pending_brand = "antigravity"
                # Fluent segmented control track housing [Gemini] [Claude] [全部]
                f_tab_m = load_font("ui_bold", int(round(8.8 * scale * ss)))
                tab_defs: list[tuple[str, str, bool]] = [
                    (f"agy_sel:{g.id}", compact_group_label(g.name, g.id), (self._agy_card_mode != "all" and agy_selected_group is not None and g.id == agy_selected_group.id))
                    for g in groups[:2]
                ]
                if len(groups) >= 2:
                    tab_defs.append(("agy_sel:all", "全部", self._agy_card_mode == "all"))
                seg_pad = int(round(2 * scale))
                seg_gap = int(round(2 * scale))
                seg_h = int(round(18 * scale))
                seg_y1 = agy_sec_y + int(round(0.5 * scale))
                seg_y2 = seg_y1 + seg_h
                tab_y1 = seg_y1 + seg_pad
                tab_y2 = seg_y2 - seg_pad
                tab_x0 = int(round(next_x_ss / ss))
                tab_widths: list[int] = []
                for _cmd, tlbl, _is_act in tab_defs:
                    tbb = od.textbbox((0, 0), tlbl, font=f_tab_m)
                    tab_widths.append(max(int(round(30 * scale)), int(round((tbb[2] - tbb[0]) / ss)) + int(round(11 * scale))))
                seg_x2 = tab_x0 + seg_pad * 2 + sum(tab_widths) + seg_gap * max(0, len(tab_widths) - 1)
                track_fill = (15, 23, 42, 18 if is_liquid_card else 14) if light else (255, 255, 255, 22 if is_liquid_card else 16)
                track_bd = (255, 255, 255, 165 if is_liquid_card else 16) if light else (255, 255, 255, 62 if is_liquid_card else 24)
                od.rounded_rectangle(
                    (tab_x0 * ss, seg_y1 * ss, seg_x2 * ss, seg_y2 * ss),
                    radius=int(round(6 * scale * ss)),
                    fill=track_fill,
                    outline=track_bd,
                    width=max(1, ss // 2),
                )
                tab_x = tab_x0 + seg_pad
                tab_active_bg = (255, 255, 255, 212 if is_liquid_card else 242) if light else (255, 255, 255, 76 if is_liquid_card else 52)
                tab_active_bd = (255, 255, 255, 235 if is_liquid_card else 24) if light else (255, 255, 255, 132 if is_liquid_card else 76)
                for (cmd, tlbl, is_act), tw_px in zip(tab_defs, tab_widths):
                    tx1, tx2 = tab_x, tab_x + tw_px
                    tab_x = tx2 + seg_gap
                    hits.append(HitRect(cmd, tx1, seg_y1, tx2, seg_y2))
                    is_hov = self._hovered_btn == cmd
                    if is_act:
                        od.rounded_rectangle(
                            (tx1 * ss, tab_y1 * ss, tx2 * ss, tab_y2 * ss),
                            radius=int(round(4.5 * scale * ss)),
                            fill=tab_active_bg,
                            outline=tab_active_bd,
                            width=max(1, ss // 2),
                        )
                        if is_liquid_card:
                            ov.alpha_composite(
                                material.glass_tile_bevel((tx2 - tx1) * ss, (tab_y2 - tab_y1) * ss,
                                                          int(round(4.5 * scale * ss)), light=light, hovered=is_hov),
                                (tx1 * ss, tab_y1 * ss),
                            )
                    elif is_hov:
                        od.rounded_rectangle(
                            (tx1 * ss, tab_y1 * ss, tx2 * ss, tab_y2 * ss),
                            radius=int(round(4.5 * scale * ss)),
                            fill=(255, 255, 255, 130) if light else (255, 255, 255, 24),
                        )
                    agy_tab_draw.append((cmd, tlbl, tx1, tx2, is_act, is_hov))

                if self._agy_card_mode == "all":
                    n_rows = (len(groups) + 1) // 2
                    g_h = int(round(78 * scale))
                    g_gap = int(round(8 * scale))
                    agy_area_h = n_rows * g_h + (n_rows - 1) * g_gap
                    total_w = right - left
                    col_w = (total_w - g_gap) // 2
                    for gi, g in enumerate(groups):
                        r_idx = gi // 2
                        c_idx = gi % 2
                        gx1 = left + c_idx * (col_w + g_gap)
                        gx2 = right if (c_idx == 1) else (gx1 + col_w)
                        if len(groups) == 1:
                            gx1, gx2 = left, right
                        gy1 = agy_area_y + r_idx * (g_h + g_gap)
                        gy2 = gy1 + g_h
                        tile_idx = 2 + gi
                        tile_rects.append(HitRect(f"agy_{gi}", gx1, gy1, gx2, gy2))
                        is_ht = self._hovered_tile == tile_idx
                        if is_liquid_card:
                            tfill = (255, 255, 255, (140 if light else 54) if is_ht else (108 if light else 28))
                            tborder = (255, 255, 255, 245 if is_ht else 218) if light else (255, 255, 255, 126 if is_ht else 78)
                        else:
                            tfill = (255, 255, 255, 214 if light else 46) if is_ht else (255, 255, 255, 182 if light else 26)
                            tborder = ((15, 23, 42, 42) if light else (255, 255, 255, 76)) if is_ht else ((15, 23, 42, 16) if light else (255, 255, 255, 34))
                        od.rounded_rectangle(
                            (gx1 * ss, gy1 * ss, gx2 * ss, gy2 * ss),
                            radius=tile_r_ss,
                            fill=tfill,
                            outline=tborder,
                            width=max(1, ss // 2 if not is_ht else int(round(0.8 * ss))),
                        )
                        if is_liquid_card:
                            ov.alpha_composite(
                                material.glass_tile_bevel((gx2 - gx1) * ss, (gy2 - gy1) * ss, tile_r_ss, light=light, hovered=is_ht),
                                (gx1 * ss, gy1 * ss),
                            )
                        agy_group_boxes.append((g, gx1, gy1, gx2, gy2))
                else:
                    agy_area_h = int(round(114 * scale))
                    tile_rects.append(HitRect("agy_single", left, agy_area_y, right, agy_area_y + agy_area_h))
                    is_ht = self._hovered_tile == 2
                    if is_liquid_card:
                        tfill = (255, 255, 255, (140 if light else 54) if is_ht else (108 if light else 28))
                        tborder = (255, 255, 255, 245 if is_ht else 218) if light else (255, 255, 255, 126 if is_ht else 78)
                    else:
                        tfill = (255, 255, 255, 214 if light else 46) if is_ht else (255, 255, 255, 182 if light else 26)
                        tborder = ((15, 23, 42, 42) if light else (255, 255, 255, 76)) if is_ht else ((15, 23, 42, 16) if light else (255, 255, 255, 34))
                    od.rounded_rectangle(
                        (left * ss, agy_area_y * ss, right * ss, (agy_area_y + agy_area_h) * ss),
                        radius=tile_r_ss,
                        fill=tfill,
                        outline=tborder,
                        width=max(1, ss // 2 if not is_ht else int(round(0.8 * ss))),
                    )
                    if is_liquid_card:
                        ov.alpha_composite(
                            material.glass_tile_bevel((right - left) * ss, agy_area_h * ss, tile_r_ss, light=light, hovered=is_ht),
                            (left * ss, agy_area_y * ss),
                        )
                    inner_div_y = (agy_area_y + int(round(57 * scale))) * ss
                    od.line(
                        ((left + int(round(12 * scale))) * ss, inner_div_y, (right - int(round(12 * scale))) * ss, inner_div_y),
                        fill=(15, 23, 42, 18) if light else (255, 255, 255, 24),
                        width=max(1, ss // 2),
                    )
            else:
                agy_area_h = int(round(56 * scale))
                od.rounded_rectangle(
                    (left * ss, agy_area_y * ss, right * ss, (agy_area_y + agy_area_h) * ss),
                    radius=int(round(11 * scale * ss)),
                    fill=(255, 255, 255, 132 if light else 20),
                    outline=(255, 255, 255, 196 if light else 32),
                    width=max(1, ss // 2),
                )

            fy = (agy_area_y + agy_area_h + int(round(18 * scale))) * ss
        else:
            fy = (tile_y + 2 * tile_h + tile_gap + int(round(17 * scale))) * ss

        # Grouped footer chips: [AGY icon] [Codex icon] | [轻透/半透/浓霜] [自动/浅色/深色] [提醒/已静音]
        theme_lbl = {"auto": "自动", "light": "浅色", "dark": "深色"}.get(self._theme, "自动")
        op_lbl = "轻透" if self._opacity <= 0.68 else ("浓霜" if self._opacity >= 0.86 else "半透")
        mute_lbl = self._muted_label or ("已静音" if muted else "提醒")
        if mute_lbl == "提醒开":
            mute_lbl = "提醒"
        mute_w = max(int(round(40 * scale)), int(round((12 + len(mute_lbl) * 9.5) * scale)))

        chip_h = int(round(20 * scale))
        chip_gap = int(round(4 * scale))
        chip_y1 = fy // ss - chip_h // 2
        chip_y2 = chip_y1 + chip_h
        chip_draw_info: list[tuple[str, str, int, int, tuple[int, int, int, int]]] = []
        cursor_x = right
        div_x: int | None = None

        right_group = [
            ("toggle_mute", mute_lbl, mute_w, pal["mute_active"] if muted else pal["muted"]),
            ("cycle_theme", theme_lbl, int(round(38 * scale)), pal["muted"]),
            ("cycle_opacity", op_lbl, int(round(38 * scale)), pal["muted"]),
        ]
        left_group = [
            ("open_codex", "", int(round(24 * scale)), pal["text"]),
        ]
        if self._show_agy:
            left_group.append(("open_antigravity", "", int(round(24 * scale)), pal["text"]))

        for group_idx, grp in enumerate((right_group, left_group)):
            if group_idx == 1:
                div_x = (cursor_x - int(round(3 * scale))) * ss
                cursor_x -= int(round(9 * scale))
            for cmd, label, cw, fg in grp:
                cx2 = cursor_x
                cx1 = cx2 - cw
                cursor_x = cx1 - chip_gap
                hits.append(HitRect(cmd, cx1, chip_y1, cx2, chip_y2))
                if self._hovered_btn == cmd:
                    bg_c = pal["btn_hover"]
                    bd_c = (255, 255, 255, 220) if (is_liquid_card and light) else ((15, 23, 42, 34) if light else (255, 255, 255, 92 if is_liquid_card else 62))
                elif cmd in ("open_codex", "open_antigravity"):
                    bg_c = (255, 255, 255, 126 if light else 34) if is_liquid_card else pal["chip_bg"]
                    bd_c = (255, 255, 255, 224 if is_liquid_card else 18) if light else (255, 255, 255, 92 if is_liquid_card else 34)
                else:
                    bg_c = (255, 255, 255, 118 if light else 32) if is_liquid_card else pal["chip_bg"]
                    bd_c = ((255, 255, 255, 206) if light else (255, 255, 255, 76)) if is_liquid_card else None
                od.rounded_rectangle(
                    (cx1 * ss, chip_y1 * ss, cx2 * ss, chip_y2 * ss),
                    radius=int(round(6 * scale * ss)),
                    fill=bg_c,
                    outline=bd_c,
                    width=max(1, ss // 2) if bd_c else 0,
                )
                if is_liquid_card:
                    ov.alpha_composite(
                        material.glass_tile_bevel((cx2 - cx1) * ss, (chip_y2 - chip_y1) * ss,
                                                  int(round(6 * scale * ss)), light=light, hovered=(self._hovered_btn == cmd)),
                        (cx1 * ss, chip_y1 * ss),
                    )
                chip_draw_info.append((cmd, label, cx1, cx2, fg))

        if div_x is not None:
            div_c = (15, 23, 42, 32) if light else (255, 255, 255, 42)
            od.line((div_x, fy - int(round(6 * scale * ss)), div_x, fy + int(round(6 * scale * ss))), fill=div_c, width=max(1, ss // 2))

        img = Image.alpha_composite(img, ov)

        # Render smooth rounded gradient progress bars for ChatGPT/Codex
        for idx, (key, _fallback_name) in enumerate((("primary", "5小时额度"), ("secondary", "7天额度"))):
            ty1 = tile_y + idx * (tile_h + tile_gap)
            inner_l = (left + int(round(12 * scale))) * ss
            inner_r = (right - int(round(12 * scale))) * ss
            bar_y1 = (ty1 + int(round((29 if self._show_agy else 31) * scale))) * ss
            bar_y2 = (ty1 + int(round((36 if self._show_agy else 39) * scale))) * ss
            wdata_b: QuotaWindow | None = snapshot.windows.get(key) if (snapshot and snapshot.available) else None
            if wdata_b is None:
                composite_gradient_pill(img, inner_l, bar_y1, inner_r, bar_y2, None, pal["track"], pal["subtle"], pal["subtle"])
            else:
                el_b = bool(wdata_b.resets_at is not None and now >= wdata_b.resets_at)
                rem_b = 100.0 if el_b else wdata_b.raw_remaining_percent
                _secs_b, will_b, _rate_b, proj_b = _unpack_prediction(self._predictions.get(key))
                c_start, c_mid, c_end = quota_bar_gradient(rem_b, el_b, will_b, light, muted)
                composite_gradient_pill(img, inner_l, bar_y1, inner_r, bar_y2, rem_b, pal["track"], c_start, c_end, color_mid=c_mid)
                if not el_b and not will_b and proj_b is not None and 1.5 < proj_b < rem_b - 1.5:
                    mk_ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
                    md = ImageDraw.Draw(mk_ov)
                    mx = inner_l + int(round((inner_r - inner_l) * max(0.0, min(100.0, proj_b)) / 100.0))
                    md.rounded_rectangle(
                        (mx - ss, bar_y1 - ss, mx + ss, bar_y2 + ss),
                        radius=ss,
                        fill=(255, 255, 255, 235),
                        outline=(15, 23, 42, 95) if light else (15, 23, 42, 165),
                        width=1,
                    )
                    img.alpha_composite(mk_ov)

        # Render gradient progress bars inside Antigravity area (either 'all' 2-col or single detailed card)
        if self._show_agy and agy_has_groups and self._agy_card_mode != "all" and agy_selected_group is not None:
            gp = self._agy_predictions.get(agy_selected_group.id) or {}
            inner_l = (left + int(round(12 * scale))) * ss
            inner_r = (right - int(round(12 * scale))) * ss
            for wi, (wkey, _fallback_name) in enumerate((("primary", "5小时额度"), ("secondary", "7天额度"))):
                row_top = agy_area_y + wi * int(round(57 * scale))
                by1 = (row_top + int(round(27 * scale))) * ss
                by2 = (row_top + int(round(33 * scale))) * ss
                wdata_g = agy_selected_group.windows.get(wkey)
                if wdata_g is None:
                    composite_gradient_pill(img, inner_l, by1, inner_r, by2, None, pal["track"], pal["subtle"], pal["subtle"])
                else:
                    el_g = bool(wdata_g.resets_at is not None and now >= wdata_g.resets_at)
                    rem_g = 100.0 if el_g else wdata_g.raw_remaining_percent
                    _sg, will_g, _rg, proj_g = _unpack_prediction(gp.get(wkey))
                    c_start, c_mid, c_end = quota_bar_gradient(rem_g, el_g, will_g, light, muted)
                    composite_gradient_pill(img, inner_l, by1, inner_r, by2, rem_g, pal["track"], c_start, c_end, color_mid=c_mid)
                    if not el_g and not will_g and proj_g is not None and 1.5 < proj_g < rem_g - 1.5:
                        mk_ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
                        md = ImageDraw.Draw(mk_ov)
                        mx = inner_l + int(round((inner_r - inner_l) * max(0.0, min(100.0, proj_g)) / 100.0))
                        md.rounded_rectangle(
                            (mx - ss, by1 - ss, mx + ss, by2 + ss),
                            radius=ss,
                            fill=(255, 255, 255, 235),
                            outline=(15, 23, 42, 95) if light else (15, 23, 42, 165),
                            width=1,
                        )
                        img.alpha_composite(mk_ov)
        else:
            for g, gx1, gy1, gx2, _gy2 in agy_group_boxes:
                gp = self._agy_predictions.get(g.id) or {}
                g_wins = [(k, lbl) for k, lbl in (("primary", "5h"), ("secondary", "周")) if g.windows.get(k) is not None]
                for wi, (wkey, _wlbl) in enumerate(g_wins):
                    wdata_g = g.windows[wkey]
                    el_g = bool(wdata_g.resets_at is not None and now >= wdata_g.resets_at)
                    rem_g = 100.0 if el_g else wdata_g.raw_remaining_percent
                    _sg, will_g, _rg, proj_g = _unpack_prediction(gp.get(wkey))
                    c_start, c_mid, c_end = quota_bar_gradient(rem_g, el_g, will_g, light, muted)
                    bar_l = (gx1 + int(round(30 * scale))) * ss
                    bar_r = (gx2 - int(round(54 * scale))) * ss
                    row_cy = gy1 + int(round((39 if wi == 0 else 60) * scale))
                    by1 = (row_cy - int(round(2.5 * scale))) * ss
                    by2 = by1 + int(round(5 * scale * ss))
                    composite_gradient_pill(img, bar_l, by1, bar_r, by2, rem_g, pal["track"], c_start, c_end, color_mid=c_mid)
                    if not el_g and not will_g and proj_g is not None and 1.5 < proj_g < rem_g - 1.5:
                        mk_ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
                        md = ImageDraw.Draw(mk_ov)
                        mx = bar_l + int(round((bar_r - bar_l) * max(0.0, min(100.0, proj_g)) / 100.0))
                        md.rounded_rectangle(
                            (mx - ss, by1 - ss, mx + ss, by2 + ss),
                            radius=ss,
                            fill=(255, 255, 255, 235),
                            outline=(15, 23, 42, 95) if light else (15, 23, 42, 165),
                            width=1,
                        )
                        img.alpha_composite(mk_ov)

        d = ImageDraw.Draw(img)
        card_tshadow = ((255, 255, 255, 205) if light else (0, 0, 0, 195)) if is_liquid_card else None

        def _wt(pos: tuple[float, float], text: str, font: object, fill: tuple[int, int, int, int], anchor: str = "lm") -> None:
            if card_tshadow is not None:
                draw_text_shadowed(d, pos, text, font, fill, card_tshadow, anchor=anchor, scale=ss)  # type: ignore[arg-type]
            else:
                d.text(pos, text, font=font, fill=fill, anchor=anchor)  # type: ignore[arg-type]

        _wt((title_x, hcy), header_title, f_title, pal["text"], "lm")
        if plan_txt and not self._show_agy:
            _wt((bx1 + bw // 2, hcy), plan_txt, f_badge, pal["badge_fg"], "mm")
            ver_x = bx1 + bw + int(round(6 * scale * ss))
        else:
            ver_x = bx1
        f_ver = load_font("num", int(round(9.0 * scale * ss)))
        _wt((ver_x, hcy), f"v{__version__}", f_ver, pal["subtle"], "lm")

        icon_lw = max(2, int(round(1.3 * scale * ss)))
        icon_r = 4.6 * scale * ss
        for _cmd, kind, bx1_px, bx2_px, fg in btn_draw_info:
            bcx = (bx1_px + bx2_px) * ss // 2
            bcy = (by1_px + by2_px) * ss // 2
            draw_fluent_icon(d, kind, bcx, bcy, icon_r, fg, stroke=icon_lw, active=(kind == "pin" and self._topmost))

        f_sec = load_font("ui_bold", int(round(10.0 * scale * ss)))
        f_sec_r = load_font("ui", int(round(9.4 * scale * ss)))
        card_logos: list[tuple[str, float, float, float, float]] = []
        if self._show_agy:
            s1_cy = (gpt_sec_y + int(round(8 * scale))) * ss
            s1_tx = (left + sec_icon_slot_px) * ss
            card_logos.append(("openai", left + 6.5 * scale, gpt_sec_y + 8 * scale, 13 * scale, 1.0))
            s1_tb = d.textbbox((s1_tx, s1_cy), "ChatGPT/Codex", font=f_sec, anchor="lm")
            _wt((s1_tx, s1_cy), "ChatGPT/Codex", f_sec, pal["muted"], "lm")
            if plan_txt:
                pb_x1 = s1_tb[2] + int(round(6 * scale * ss))
                pb_bb = d.textbbox((0, 0), plan_txt, font=f_badge)
                pb_w = pb_bb[2] - pb_bb[0] + int(round(8 * scale * ss))
                pb_h = int(round(13.0 * scale * ss))
                b_ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
                ImageDraw.Draw(b_ov).rounded_rectangle(
                    (pb_x1, s1_cy - pb_h // 2, pb_x1 + pb_w, s1_cy + pb_h // 2),
                    radius=int(round(4 * scale * ss)),
                    fill=pal["badge_bg"],
                )
                img.alpha_composite(b_ov)
                d = ImageDraw.Draw(img)
                _wt((pb_x1 + pb_w // 2, s1_cy), plan_txt, f_badge, pal["badge_fg"], "mm")
            if snapshot and snapshot.available and snapshot.observed_ts:
                _wt((right * ss, s1_cy), _fmt_age(now - snapshot.observed_ts), f_sec_r, pal["subtle"], "rm")
            else:
                _wt((right * ss, s1_cy), "暂无数据", f_sec_r, pal["subtle"], "rm")

        f_wname = load_font("ui_bold", int(round((11.2 if self._show_agy else 11.8) * scale * ss)))
        f_wpct = load_font("ui_bold", int(round((13.4 if self._show_agy else 14.0) * scale * ss)))
        f_wsub = load_font("ui", int(round((9.9 if self._show_agy else 10.3) * scale * ss)))
        f_tag = load_font("ui_bold", int(round(9.0 * scale * ss)))
        tag_bg = (245, 158, 11, 56 if is_liquid_card else 38) if light else (251, 191, 36, 56 if is_liquid_card else 46)
        tag_fg = (146, 64, 14, 255) if (light and is_liquid_card) else ((180, 83, 9, 255) if light else ((253, 224, 71, 255) if is_liquid_card else (252, 211, 77, 255)))

        for idx, (key, fallback_name) in enumerate((("primary", "5小时额度"), ("secondary", "7天额度"))):
            ty1 = tile_y + idx * (tile_h + tile_gap)
            inner_l = (left + int(round(12 * scale))) * ss
            inner_r = (right - int(round(12 * scale))) * ss
            top_line_y = (ty1 + int(round((14.5 if self._show_agy else 16) * scale))) * ss
            sub_y = (ty1 + int(round((48 if self._show_agy else 51) * scale))) * ss

            wdata: QuotaWindow | None = snapshot.windows.get(key) if (snapshot and snapshot.available) else None
            if wdata is None:
                _wt((inner_l, top_line_y), fallback_name, f_wname, pal["text"], "lm")
                _wt((inner_r, top_line_y), "--", f_wpct, pal["subtle"], "rm")
                _wt((inner_l, sub_y), "暂无数据", f_wsub, pal["muted"], "lm")
                continue

            elapsed = bool(wdata.resets_at is not None and now >= wdata.resets_at)
            rem = 100.0 if elapsed else wdata.raw_remaining_percent
            ac = _accent_rgba(rem, elapsed, light, muted)
            secs, will_ex, rate, proj = _unpack_prediction(self._predictions.get(key))

            _wt((inner_l, top_line_y), wdata.label, f_wname, pal["text"], "lm")
            pct_str = "预计100%" if elapsed else f"剩 {_fmt_pct(rem)}"
            pct_bb = d.textbbox((inner_r, top_line_y), pct_str, font=f_wpct, anchor="rm")
            _wt((inner_r, top_line_y), pct_str, f_wpct, ac, "rm")

            if (not elapsed) and will_ex and (not muted) and rem >= 30:
                tag_txt = "偏快"
                tw_bb = d.textbbox((0, 0), tag_txt, font=f_tag)
                tw = (tw_bb[2] - tw_bb[0]) + int(round(10 * scale * ss))
                th = int(round(14.0 * scale * ss))
                tx2 = pct_bb[0] - int(round(8 * scale * ss))
                tx1 = tx2 - tw
                tag_ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
                ImageDraw.Draw(tag_ov).rounded_rectangle(
                    (tx1, top_line_y - th // 2, tx2, top_line_y + th // 2),
                    radius=int(round(4 * scale * ss)),
                    fill=tag_bg,
                )
                img.alpha_composite(tag_ov)
                d = ImageDraw.Draw(img)
                _wt(((tx1 + tx2) // 2, top_line_y), tag_txt, f_tag, tag_fg, "mm")

            if elapsed:
                left_sub = "待下次同步校准"
                left_color = pal["muted"]
                right_sub = f"{format_reset_time(wdata.resets_at, now)} 已过重置"
            else:
                left_sub = f"已用 {_fmt_pct(wdata.raw_used_percent)}"
                left_color = pal["muted"]
                if wdata.raw_remaining_percent <= 0:
                    left_sub = "已用完"
                elif will_ex and secs is not None:
                    rate_s = f" · {_fmt_rate(rate)}" if rate is not None else ""
                    left_sub += f"{rate_s} · 约{format_duration_short(secs)}见底"
                    left_color = tag_fg
                elif rate is not None and proj is not None:
                    left_sub += f" · {_fmt_rate(rate)} · 预计剩{_fmt_pct(proj)}"
                    left_color = pal["badge_fg"]
                if wdata.resets_at:
                    secs_left = max(0.0, wdata.resets_at - now)
                    right_sub = f"{format_reset_time(wdata.resets_at, now)} 重置 · {format_duration_compact(secs_left)}"
                else:
                    right_sub = "重置时间未知"
            _wt((inner_l, sub_y), left_sub, f_wsub, left_color, "lm")
            _wt((inner_r, sub_y), right_sub, f_wsub, pal["muted"], "rm")

        if self._show_agy:
            s2_cy = (agy_sec_y + int(round(9.5 * scale))) * ss
            s2_tx = (left + sec_icon_slot_px) * ss
            card_logos.append((agy_pending_brand or "antigravity", left + 6.5 * scale, agy_sec_y + 9.5 * scale, 13 * scale, 1.0 if agy_has_groups else 0.45))
            _wt((s2_tx, s2_cy), "Antigravity", f_sec, pal["muted"], "lm")
            if agy_plan_txt and agy_plan_box is not None:
                _wt(
                    ((agy_plan_box[0] + agy_plan_box[2]) // 2, s2_cy),
                    agy_plan_txt,
                    f_badge,
                    pal["badge_fg"],
                    "mm",
                )
            if agy_tab_draw:
                f_tab = load_font("ui_bold", int(round(8.8 * scale * ss)))
                agy_act_fg = pal["text"]
                for _cmd, tlbl, tx1, tx2, is_act, is_hov in agy_tab_draw:
                    tc = agy_act_fg if is_act else (pal["text"] if is_hov else pal["subtle"])
                    _wt(((tx1 + tx2) * ss // 2, s2_cy), tlbl, f_tab, tc, "mm")
            if agy_has_groups and self._agy_snapshot is not None:
                if self._agy_snapshot.stale:
                    ag_status = f"较旧 ({_fmt_age(now - self._agy_snapshot.observed_ts)})"
                    st_c = tag_fg
                elif self._agy_snapshot.observed_ts:
                    ag_status = _fmt_age(now - self._agy_snapshot.observed_ts)
                    st_c = pal["subtle"]
                else:
                    ag_status = "已同步"
                    st_c = pal["subtle"]
            else:
                ag_status = "待同步"
                st_c = pal["subtle"]
            _wt((right * ss, s2_cy), ag_status, f_sec_r, st_c, "rm")

            if agy_has_groups and self._agy_card_mode != "all" and agy_selected_group is not None:
                gp = self._agy_predictions.get(agy_selected_group.id) or {}
                inner_l = (left + int(round(12 * scale))) * ss
                inner_r = (right - int(round(12 * scale))) * ss
                for wi, (wkey, fallback_name) in enumerate((("primary", "5小时额度"), ("secondary", "7天额度"))):
                    row_top = agy_area_y + wi * int(round(57 * scale))
                    top_line_y = (row_top + int(round(14 * scale))) * ss
                    sub_y = (row_top + int(round(44 * scale))) * ss
                    wg = agy_selected_group.windows.get(wkey)
                    if wg is None:
                        _wt((inner_l, top_line_y), f"{agy_selected_group.name} {fallback_name}", f_wname, pal["text"], "lm")
                        _wt((inner_r, top_line_y), "--", f_wpct, pal["subtle"], "rm")
                        _wt((inner_l, sub_y), "暂无数据", f_wsub, pal["muted"], "lm")
                        continue
                    el_g = bool(wg.resets_at is not None and now >= wg.resets_at)
                    rem_g = 100.0 if el_g else wg.raw_remaining_percent
                    ac_g = _accent_rgba(rem_g, el_g, light, muted)
                    secs_g, will_g, rate_g, proj_g = _unpack_prediction(gp.get(wkey))
                    _wt((inner_l, top_line_y), f"{agy_selected_group.name} · {wg.label}", f_wname, pal["text"], "lm")
                    pct_str = "预计100%" if el_g else f"剩 {_fmt_pct(rem_g)}"
                    pct_bb = d.textbbox((inner_r, top_line_y), pct_str, font=f_wpct, anchor="rm")
                    _wt((inner_r, top_line_y), pct_str, f_wpct, ac_g, "rm")
                    if (not el_g) and will_g and (not muted) and rem_g >= 30:
                        tag_txt = "偏快"
                        tw_bb = d.textbbox((0, 0), tag_txt, font=f_tag)
                        tw = (tw_bb[2] - tw_bb[0]) + int(round(10 * scale * ss))
                        th = int(round(13.5 * scale * ss))
                        tx2 = pct_bb[0] - int(round(8 * scale * ss))
                        tx1 = tx2 - tw
                        tag_ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
                        ImageDraw.Draw(tag_ov).rounded_rectangle(
                            (tx1, top_line_y - th // 2, tx2, top_line_y + th // 2),
                            radius=int(round(4 * scale * ss)),
                            fill=tag_bg,
                        )
                        img.alpha_composite(tag_ov)
                        d = ImageDraw.Draw(img)
                        _wt(((tx1 + tx2) // 2, top_line_y), tag_txt, f_tag, tag_fg, "mm")
                    if el_g:
                        left_sub = "待下次同步校准"
                        left_color = pal["muted"]
                        right_sub = f"{format_reset_time(wg.resets_at, now)} 已过重置"
                    else:
                        left_sub = f"已用 {_fmt_pct(wg.raw_used_percent)}"
                        left_color = pal["muted"]
                        if wg.raw_remaining_percent <= 0:
                            left_sub = "已用完"
                        elif will_g and secs_g is not None:
                            rate_s = f" · {_fmt_rate(rate_g)}" if rate_g is not None else ""
                            left_sub += f"{rate_s} · 约{format_duration_short(secs_g)}见底"
                            left_color = tag_fg
                        elif rate_g is not None and proj_g is not None:
                            left_sub += f" · {_fmt_rate(rate_g)} · 预计剩{_fmt_pct(proj_g)}"
                            left_color = pal["badge_fg"]
                        if wg.resets_at:
                            secs_left = max(0.0, wg.resets_at - now)
                            right_sub = f"{format_reset_time(wg.resets_at, now)} 重置 · {format_duration_compact(secs_left)}"
                        else:
                            right_sub = "当前满额可用" if rem_g >= 99.9 else "重置时间未知"
                    _wt((inner_l, sub_y), left_sub, f_wsub, left_color, "lm")
                    _wt((inner_r, sub_y), right_sub, f_wsub, pal["muted"], "rm")
            elif agy_has_groups and agy_group_boxes:
                f_gname = load_font("ui_bold", int(round(10.8 * scale * ss)))
                f_glbl = load_font("ui", int(round(9.4 * scale * ss)))
                f_gpct = load_font("ui_bold", int(round(10.2 * scale * ss)))
                for g, gx1, gy1, gx2, _gy2 in agy_group_boxes:
                    gp = self._agy_predictions.get(g.id) or {}
                    gl = (gx1 + int(round(10 * scale))) * ss
                    gr = (gx2 - int(round(10 * scale))) * ss
                    head_y = (gy1 + int(round(16 * scale))) * ss
                    hw = g.headline_window
                    hw_el = bool(hw and hw.resets_at is not None and now >= hw.resets_at)
                    hw_rem = (100.0 if hw_el else hw.raw_remaining_percent) if hw else None
                    g_dot = _accent_rgba(hw_rem, hw_el, light, muted)
                    gdr = int(round(3.1 * scale * ss))
                    d.ellipse((gl, head_y - gdr, gl + gdr * 2, head_y + gdr), fill=g_dot)
                    _wt((gl + gdr * 2 + int(round(5 * scale * ss)), head_y), g.name, f_gname, pal["text"], "lm")

                    any_fast = any(
                        bool((gp.get(k) is not None) and getattr(gp.get(k), "will_exhaust_before_reset", False))
                        for k in g.windows
                    )
                    if any_fast and not muted:
                        ft = "偏快"
                        fbb = d.textbbox((0, 0), ft, font=f_tag)
                        fw = (fbb[2] - fbb[0]) + int(round(8 * scale * ss))
                        fh = int(round(13 * scale * ss))
                        fx1 = gr - fw
                        t_ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
                        ImageDraw.Draw(t_ov).rounded_rectangle(
                            (fx1, head_y - fh // 2, gr, head_y + fh // 2),
                            radius=int(round(4 * scale * ss)),
                            fill=tag_bg,
                        )
                        img.alpha_composite(t_ov)
                        d = ImageDraw.Draw(img)
                        _wt(((fx1 + gr) // 2, head_y), ft, f_tag, tag_fg, "mm")
                    elif hw is not None and hw.resets_at and not hw_el:
                        _wt((gr, head_y), format_duration_short(hw.resets_at - now), f_glbl, pal["subtle"], "rm")
                    elif hw_el:
                        _wt((gr, head_y), "待校准", f_glbl, pal["subtle"], "rm")

                    g_wins = [(k, lbl) for k, lbl in (("primary", "5h"), ("secondary", "周")) if g.windows.get(k) is not None]
                    for wi, (wkey, wlbl) in enumerate(g_wins):
                        wg = g.windows[wkey]
                        el_g = bool(wg.resets_at is not None and now >= wg.resets_at)
                        rem_g = 100.0 if el_g else wg.raw_remaining_percent
                        ac_g = _accent_rgba(rem_g, el_g, light, muted)
                        row_cy = (gy1 + int(round((39 if wi == 0 else 60) * scale))) * ss
                        _wt((gl, row_cy), wlbl, f_glbl, pal["muted"], "lm")
                        p_txt = "100%*" if el_g else _fmt_pct(rem_g)
                        _wt((gr, row_cy), p_txt, f_gpct, ac_g, "rm")

                    if len(g_wins) == 1:
                        only_k, _ = g_wins[0]
                        wg = g.windows[only_k]
                        info_y = (gy1 + int(round(60 * scale))) * ss
                        el_g = bool(wg.resets_at is not None and now >= wg.resets_at)
                        if el_g:
                            info_s = "已过重置 · 待校准"
                            info_c = pal["subtle"]
                        else:
                            secs_g, will_g, rate_g, proj_g = _unpack_prediction(gp.get(only_k))
                            if will_g and secs_g is not None:
                                info_s = f"{_fmt_rate(rate_g) if rate_g else ''} · 约{format_duration_short(secs_g)}见底".lstrip(" ·")
                                info_c = tag_fg
                            elif wg.resets_at:
                                info_s = f"{format_reset_time(wg.resets_at, now)} 重置"
                                info_c = pal["muted"]
                            else:
                                info_s = "重置时间未知"
                                info_c = pal["subtle"]
                        _wt((gl, info_y), info_s, f_glbl, info_c, "lm")
            else:
                ph_t = (self._agy_snapshot.error if (self._agy_snapshot and self._agy_snapshot.error) else "待重启 Antigravity 同步")
                cy_mid = (agy_area_y + int(round(20 * scale))) * ss
                cy_sub = (agy_area_y + int(round(39 * scale))) * ss
                cx_mid = ((left + right) // 2) * ss
                _wt((cx_mid, cy_mid), ph_t, load_font("ui_bold", int(round(10.8 * scale * ss))), pal["muted"], "mm")
                _wt(
                    (cx_mid, cy_sub),
                    "重启一次 Antigravity 后自动显示各模型池实时额度",
                    load_font("ui", int(round(9.4 * scale * ss))),
                    pal["subtle"],
                    "mm",
                )

        f_foot = load_font("ui", int(round(9.8 * scale * ss)))
        if snapshot and snapshot.available and snapshot.observed_ts:
            local_tz = dt.datetime.now().astimezone().tzinfo
            obs_str = dt.datetime.fromtimestamp(snapshot.observed_ts, tz=local_tz).strftime("%H:%M")
            age_str = _fmt_age(now - snapshot.observed_ts)
            sync_txt = f"{obs_str} ({age_str}) · {self._poll_interval}s"
        elif snapshot and snapshot.error:
            sync_txt = snapshot.error[:18]
        else:
            sync_txt = "正在同步..."
        _wt((left * ss, fy), sync_txt, f_foot, pal["subtle"], "lm")

        for cmd, label, cx1, cx2, fg in chip_draw_info:
            if cmd == "open_antigravity":
                card_logos.append(("antigravity", (cx1 + cx2) / 2.0, (chip_y1 + chip_y2) / 2.0, 13.5 * scale, 1.0))
            elif cmd == "open_codex":
                card_logos.append(("openai", (cx1 + cx2) / 2.0, (chip_y1 + chip_y2) / 2.0, 13.5 * scale, 1.0))
            else:
                _wt(((cx1 + cx2) * ss // 2, fy), label, f_foot, fg, "mm")

        out = img.resize((w, h), Image.Resampling.LANCZOS)
        for brand, lx, ly, lsz, lalpha in card_logos:
            draw_brand_logo(out, brand, lx, ly, lsz, light=light, alpha=lalpha)
        return out, hits, tile_rects

    def refresh_view(
        self,
        snapshot: QuotaSnapshot | None,
        muted: bool,
        now: float | None = None,
        predictions: dict[str, object] | None = None,
        muted_label: str | None = None,
        agy_snapshot: AgySnapshot | None = None,
        agy_predictions: dict[str, dict[str, object]] | None = None,
        force: bool = False,
    ) -> bool:
        self._snapshot = snapshot
        self._muted = bool(muted)
        if muted_label is not None:
            self._muted_label = muted_label
        if predictions is not None:
            self._predictions = predictions
        if agy_snapshot is not None:
            self._agy_snapshot = agy_snapshot
        if agy_predictions is not None:
            self._agy_predictions = agy_predictions
        ts_now = now if now is not None else dt.datetime.now().timestamp()
        scale = self._current_scale()
        w, h = self._card_size(scale)
        mons = list_monitors()
        mon = find_monitor_for_rect(self._x, self._y, w, h, mons)
        if mon is not None:
            self._x, self._y = clamp_to_monitor(self._x, self._y, w, h, mon)
        sig = self._build_render_sig(snapshot, self._muted, ts_now, scale)
        if not force and sig == self._last_render_sig:
            return False
        self._last_render_sig = sig
        img, hits, tile_rects = self.render_image(snapshot, self._muted, ts_now, scale)
        self._hit_rects = hits
        self._tile_rects = tile_rects
        self._w, self._h = img.size
        self._glass.render(img, self._x, self._y, round(self._shadow_pad*scale), round((19 if self._compact else 16)*scale))
        self.render_count += 1
        return True
