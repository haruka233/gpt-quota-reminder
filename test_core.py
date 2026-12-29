from __future__ import annotations

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from agy_reader import AgyGroup, AgyQuotaReader, AgySnapshot, compact_group_label, friendly_group_name, select_agy_group, shorten_group_name
from codex_reader import (
    CodexQuotaReader,
    LIVE_SOURCE_LABEL,
    QuotaSnapshot,
    QuotaWindow,
    _normalize_live_rate_limits,
    format_duration,
    format_duration_compact,
    format_window_labels,
)
from glass_ui import draw_brand_logo, draw_shadow_rounded_rect, rgba_to_premultiplied_bgra, shadow_cache_size
from icon_gen import render_badge_image
from main import DEFAULT_CONFIG, _point_in_rect, actions_for_alert_kind, build_tooltip, format_mute_labels, is_muted_effective, next_opacity_preset, run_agy_export_heal_once
from monitors import MonitorInfo, bottom_right_on_monitor, clamp_to_monitor, find_monitor_for_rect, get_preferred_monitor
from notion_handoff import format_handoff_line, record_handoff
from process_watch import find_matching_processes, should_relaunch_gui
from restore_agy_export import check_export_patch, restore_export_patch
from reminder_engine import ReminderEngine, WindowPrediction, estimate_depletion_from_samples, estimate_prediction_from_samples
from taskbar_widget import build_taskbar_tooltip_sections, build_taskbar_tooltip_text
from widget import build_button_tooltip_text
from version import CODEX_LAUNCH_URI, NOTION_HANDOFF_URL, __version__


def _make_snapshot(
    primary_used: float,
    primary_resets_at: float | None,
    secondary_used: float = 15.0,
    secondary_resets_at: float | None = 2_000_000_000,
    now: float = 1_798_257_500.0,
) -> QuotaSnapshot:
    windows = {
        "primary": QuotaWindow(
            key="primary",
            label="5小时额度",
            short_label="5h",
            window_minutes=300,
            raw_used_percent=primary_used,
            raw_remaining_percent=round(max(0.0, 100.0 - primary_used), 1),
            resets_at=primary_resets_at,
            reset_elapsed=bool(primary_resets_at is not None and now >= primary_resets_at),
            display_remaining_percent=100.0 if (primary_resets_at is not None and now >= primary_resets_at) else round(max(0.0, 100.0 - primary_used), 1),
            seconds_until_reset=(primary_resets_at - now) if (primary_resets_at and now < primary_resets_at) else None,
        ),
        "secondary": QuotaWindow(
            key="secondary",
            label="7天额度",
            short_label="周",
            window_minutes=10080,
            raw_used_percent=secondary_used,
            raw_remaining_percent=round(max(0.0, 100.0 - secondary_used), 1),
            resets_at=secondary_resets_at,
            reset_elapsed=bool(secondary_resets_at is not None and now >= secondary_resets_at),
            display_remaining_percent=100.0 if (secondary_resets_at is not None and now >= secondary_resets_at) else round(max(0.0, 100.0 - secondary_used), 1),
            seconds_until_reset=(secondary_resets_at - now) if (secondary_resets_at and now < secondary_resets_at) else None,
        ),
    }
    return QuotaSnapshot(
        available=True,
        limit_id="codex",
        plan_type="plus",
        observed_ts=now - 5,
        source_file="rollout-test.jsonl",
        windows=windows,
    )


class TestCodexReader(unittest.TestCase):
    def test_ignores_null_premium_and_reads_codex_windows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sess_dir = Path(tmp) / "sessions" / "2026" / "12" / "26"
            sess_dir.mkdir(parents=True)
            rollout = sess_dir / "rollout-a.jsonl"
            lines = [
                json.dumps(
                    {
                        "timestamp": "2026-12-26T03:53:14.777Z",
                        "type": "event_msg",
                        "payload": {
                            "type": "token_count",
                            "rate_limits": {
                                "limit_id": "codex",
                                "primary": {"used_percent": 82.0, "window_minutes": 300, "resets_at": 1798259305},
                                "secondary": {"used_percent": 16.0, "window_minutes": 10080, "resets_at": 1798846105},
                                "plan_type": "plus",
                            },
                        },
                    }
                ),
                json.dumps(
                    {
                        "timestamp": "2026-12-26T03:53:15.289Z",
                        "type": "event_msg",
                        "payload": {
                            "type": "token_count",
                            "rate_limits": {
                                "limit_id": "premium",
                                "primary": None,
                                "secondary": None,
                                "plan_type": "plus",
                                "rate_limit_reached_type": "quota_exceeded",
                            },
                        },
                    }
                ),
            ]
            rollout.write_text("\n".join(lines), encoding="utf-8")

            reader = CodexQuotaReader(tmp)
            snap = reader.read_snapshot(now=1798257500.0)
            self.assertTrue(snap.available)
            self.assertEqual(snap.limit_id, "codex")
            self.assertEqual(snap.plan_type, "plus")
            self.assertIsNotNone(snap.primary)
            self.assertAlmostEqual(snap.primary.raw_remaining_percent, 18.0)
            self.assertAlmostEqual(snap.secondary.raw_remaining_percent, 84.0)
            self.assertEqual(snap.rate_limit_reached_type, "quota_exceeded")

    def test_label_formatting_and_version(self) -> None:
        self.assertEqual(format_window_labels("primary", 300), ("5小时额度", "5h"))
        self.assertEqual(format_window_labels("secondary", 10080), ("7天额度", "周"))
        self.assertEqual(format_duration(1805), "30:05")
        self.assertEqual(format_duration(90061), "1天01小时01分")
        self.assertEqual(format_duration_compact(90061), "1天1h")
        self.assertEqual(__version__, "2.8.0")

    def test_archived_sessions_scan_cached(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sess = Path(tmp) / "sessions"
            arch = Path(tmp) / "archived_sessions"
            sess.mkdir()
            arch.mkdir()
            payload = json.dumps(
                {
                    "timestamp": "2026-12-26T04:00:00Z",
                    "type": "event_msg",
                    "payload": {
                        "type": "token_count",
                        "rate_limits": {
                            "limit_id": "codex",
                            "primary": {"used_percent": 20.0, "window_minutes": 300, "resets_at": 1798270000},
                            "secondary": {"used_percent": 10.0, "window_minutes": 10080, "resets_at": 1798846105},
                            "plan_type": "plus",
                        },
                    },
                }
            )
            (sess / "r1.jsonl").write_text(payload + "\n", encoding="utf-8")
            reader = CodexQuotaReader(tmp)
            self.assertTrue(reader.read_snapshot(now=1798260000.0).available)
            self.assertEqual(reader.archived_scan_count, 1)
            self.assertTrue(reader.read_snapshot(now=1798260015.0).available)
            self.assertEqual(reader.archived_scan_count, 1)


class TestProcessWatchAndMonitors(unittest.TestCase):
    def test_exact_process_matching_ignores_reminder_app(self) -> None:
        running = {"explorer.exe", "chatgptreminder.exe", "pythonw.exe"}
        self.assertEqual(find_matching_processes(["ChatGPT.exe", "codex.exe"], running=running), [])

        running_with_gpt = {"explorer.exe", "chatgptreminder.exe", "chatgpt.exe"}
        self.assertEqual(find_matching_processes(["ChatGPT.exe", "codex.exe"], running=running_with_gpt), ["chatgpt.exe"])

    def test_secondary_monitor_negative_coords(self) -> None:
        sec = MonitorInfo(
            left=-2560,
            top=366,
            right=0,
            bottom=1806,
            work_left=-2560,
            work_top=366,
            work_right=0,
            work_bottom=1758,
            is_primary=False,
        )
        pri = MonitorInfo(
            left=0,
            top=0,
            right=2560,
            bottom=1440,
            work_left=0,
            work_top=0,
            work_right=2560,
            work_bottom=1392,
            is_primary=True,
        )
        chosen = get_preferred_monitor("secondary", [pri, sec])
        self.assertEqual(chosen, sec)
        x, y = bottom_right_on_monitor(chosen, 500, 280, margin_x=24, margin_y=24)
        self.assertEqual((x, y), (-524, 1454))
        self.assertEqual(find_monitor_for_rect(x, y, 500, 280, [pri, sec]), sec)
        self.assertEqual(clamp_to_monitor(-400, 1550, 520, 300, sec), (-520, 1458))
        self.assertEqual(get_preferred_monitor("secondary", [pri]), pri)


class TestNotionHandoffAndActions(unittest.TestCase):
    def test_toast_actions(self) -> None:
        self.assertEqual(actions_for_alert_kind("reset_done"), [("打开 Codex", CODEX_LAUNCH_URI)])
        self.assertEqual(actions_for_alert_kind("low_10"), [("打开 Notion 交接页", NOTION_HANDOFF_URL)])
        self.assertEqual(
            actions_for_alert_kind("combined"),
            [("打开 Notion 交接页", NOTION_HANDOFF_URL), ("打开 Codex", CODEX_LAUNCH_URI)],
        )

    def test_local_handoff_without_token_and_mocked_api(self) -> None:
        snap = _make_snapshot(100.0, 1_798_259_305, now=1_798_257_500.0)
        line = format_handoff_line(snap, "低额度", now=1_798_257_500.0)
        self.assertIn("5h剩0%", line)
        self.assertIn("Antigravity", line)

        with tempfile.TemporaryDirectory() as tmp:
            hp = Path(tmp) / "handoff_pending.md"
            with patch.dict("os.environ", {"NOTION_TOKEN": "", "NOTION_API_KEY": ""}, clear=False):
                ok, detail = record_handoff(hp, snap, "测试", notion_token="", now=1_798_257_500.0)
            self.assertFalse(ok)
            self.assertIn("handoff_pending.md", detail)
            self.assertTrue(hp.exists())
            self.assertIn("5h剩0%", hp.read_text(encoding="utf-8"))

            fake_resp = MagicMock()
            fake_resp.status_code = 200
            fake_resp.text = "{}"
            with patch("notion_handoff.requests.patch", return_value=fake_resp) as mock_patch:
                ok2, detail2 = record_handoff(hp, snap, "测试API", notion_page_id="abc-123", notion_token="secret_tok", now=1_798_257_500.0)
            self.assertTrue(ok2)
            self.assertIn("200", detail2)
            mock_patch.assert_called_once()


class TestReminderEngine(unittest.TestCase):
    def test_progressive_low_thresholds_and_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            eng = ReminderEngine(state_path, low_thresholds=[20, 10], reset_soon_minutes=30)
            now = 1_798_257_500.0
            ra = now + 7200

            self.assertEqual(eng.evaluate(_make_snapshot(70.0, ra, now=now), now=now), [])
            ev1 = eng.evaluate(_make_snapshot(81.0, ra, now=now), now=now)
            self.assertEqual([e.kind for e in ev1], ["low_20"])
            self.assertEqual(eng.evaluate(_make_snapshot(82.0, ra, now=now + 15), now=now + 15), [])

            ev2 = eng.evaluate(_make_snapshot(92.0, ra, now=now + 30), now=now + 30)
            self.assertEqual([e.kind for e in ev2], ["low_10"])
            self.assertEqual(eng.evaluate(_make_snapshot(95.0, ra, now=now + 45), now=now + 45), [])

            eng2 = ReminderEngine(state_path, low_thresholds=[20, 10], reset_soon_minutes=30)
            self.assertEqual(eng2.evaluate(_make_snapshot(100.0, ra, now=now + 60), now=now + 60), [])

    def test_combined_exhausted_and_reset_soon(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            eng = ReminderEngine(Path(tmp) / "state.json", low_thresholds=[20, 10], reset_soon_minutes=30)
            now = 1_798_257_500.0
            ra = now + 1700
            ev = eng.evaluate(_make_snapshot(100.0, ra, now=now), now=now)
            self.assertEqual(len(ev), 1)
            self.assertEqual(ev[0].kind, "combined")
            self.assertEqual(ev[0].level, "critical")
            self.assertEqual(eng.evaluate(_make_snapshot(100.0, ra, now=now + 15), now=now + 15), [])

    def test_reset_done_and_stale_grace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            eng = ReminderEngine(Path(tmp) / "state.json", reset_notify_grace_hours=6)
            now = 1_798_259_400.0
            reset_ts = now - 95
            ev = eng.evaluate(_make_snapshot(100.0, reset_ts, now=now), now=now)
            self.assertEqual([e.kind for e in ev], ["reset_done"])
            self.assertEqual(eng.evaluate(_make_snapshot(100.0, reset_ts, now=now + 15), now=now + 15), [])

        with tempfile.TemporaryDirectory() as tmp:
            eng = ReminderEngine(Path(tmp) / "state.json", reset_notify_grace_hours=6)
            now = 1_798_300_000.0
            ev = eng.evaluate(_make_snapshot(100.0, now - 36000, now=now), now=now)
            self.assertEqual(ev, [])

    def test_new_cycle_resets_alerts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            eng = ReminderEngine(Path(tmp) / "state.json")
            now = 1_798_257_500.0
            ev1 = eng.evaluate(_make_snapshot(85.0, now + 7200, now=now), now=now)
            self.assertEqual([e.kind for e in ev1], ["low_20"])
            ev2 = eng.evaluate(_make_snapshot(85.0, now + 25200, now=now + 100), now=now + 100)
            self.assertEqual([e.kind for e in ev2], ["low_20"])

    def test_rolling_unused_window_does_not_bloat_state_and_prunes_legacy_idle(self) -> None:
        from agy_cli_reader import parse_agy_cli_usage

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            eng = ReminderEngine(state_path, low_thresholds=[20, 10], reset_soon_minutes=30)
            base_now = 1_798_420_000.0
            for i in range(30):
                t = base_now + i * 120
                reset_iso = dt.datetime.fromtimestamp(t + 18000, tz=dt.timezone.utc).isoformat().replace("+00:00", "Z")
                payload = {
                    "status": "SUCCESS",
                    "command": {
                        "name": "usage",
                        "data": {
                            "groups": [
                                {
                                    "name": "Gemini Models",
                                    "buckets": [
                                        {"id": "gemini-5h", "window": "5h", "remaining_fraction": 1.0, "reset_time": reset_iso}
                                    ],
                                }
                            ]
                        },
                    },
                }
                snap, err = parse_agy_cli_usage(payload, observed_ts=t)
                self.assertIsNone(err)
                self.assertEqual(eng.evaluate_agy(snap, now=t), [])
            self.assertEqual(eng.state["windows"], {})
            self.assertFalse(state_path.exists())

            # Once consumption begins, the anchored cycle IS tracked
            used_now = base_now + 30 * 120
            used_reset = int(used_now + 18000)
            used_reset_iso = dt.datetime.fromtimestamp(used_reset, tz=dt.timezone.utc).isoformat().replace("+00:00", "Z")
            used_payload = {
                "status": "SUCCESS",
                "command": {
                    "name": "usage",
                    "data": {
                        "groups": [
                            {
                                "name": "Gemini Models",
                                "buckets": [
                                    {"id": "gemini-5h", "window": "5h", "remaining_fraction": 0.993, "reset_time": used_reset_iso}
                                ],
                            }
                        ]
                    },
                },
            }
            used_snap, err = parse_agy_cli_usage(used_payload, observed_ts=used_now)
            self.assertIsNone(err)
            self.assertEqual(eng.evaluate_agy(used_snap, now=used_now), [])
            self.assertIn(f"agy:gemini:primary:{used_reset}", eng.state["windows"])

            # Unused window that triggers reset_soon IS persisted for dedup
            soon_reset = used_now + 600
            evs_soon = eng.evaluate(_make_snapshot(0.0, soon_reset, now=used_now), now=used_now)
            self.assertEqual([e.kind for e in evs_soon], ["reset_soon"])
            self.assertEqual(eng.evaluate(_make_snapshot(0.0, soon_reset, now=used_now + 30), now=used_now + 30), [])

            # Legacy idle-only entries older than 6h are pruned while active/alerted ones remain
            eng.state["windows"]["agy:gemini:primary:old_idle"] = {
                "updated_at": used_now - 7 * 3600,
                "samples": [[used_now - 7 * 3600, 0.0]],
                "last_remaining": 100.0,
            }
            eng.state["windows"]["codex:primary:old_used"] = {
                "updated_at": used_now - 7 * 3600,
                "samples": [[used_now - 7 * 3600, 12.0]],
                "last_remaining": 88.0,
            }
            eng._prune_old_entries(used_now)
            self.assertNotIn("agy:gemini:primary:old_idle", eng.state["windows"])
            self.assertIn("codex:primary:old_used", eng.state["windows"])
            self.assertIn(f"agy:gemini:primary:{used_reset}", eng.state["windows"])

    def test_icon_render(self) -> None:
        for rem, elapsed, muted in ((95, False, False), (45, False, False), (15, False, False), (0, False, False), (100, True, False), (None, False, True)):
            img = render_badge_image(rem, size=64, reset_elapsed=elapsed, muted=muted)
            self.assertEqual(img.size, (64, 64))

    def test_premultiplied_bgra(self) -> None:
        from PIL import Image

        raw = rgba_to_premultiplied_bgra(Image.new("RGBA", (1, 1), (200, 100, 50, 128)))
        self.assertEqual(tuple(raw), (25, 50, 100, 128))

    def test_shadow_cache_reuses_entries(self) -> None:
        before = shadow_cache_size()
        im1 = draw_shadow_rounded_rect(120, 60, 6, 10, (248, 250, 254, 190), (255, 255, 255, 220), 40, 4, 2)
        after_first = shadow_cache_size()
        im2 = draw_shadow_rounded_rect(120, 60, 6, 10, (248, 250, 254, 190), (255, 255, 255, 220), 40, 4, 2)
        self.assertEqual(shadow_cache_size(), after_first)
        self.assertGreaterEqual(after_first, before)
        self.assertEqual(im1.size, im2.size)
        self.assertIsNot(im1, im2)

    def test_burn_rate_prediction_and_tooltips(self) -> None:
        # 40% -> 60% in 600s => 1%/30s => remaining 40% depletes in 1200s (< 3600s reset)
        est = estimate_depletion_from_samples([[1000.0, 40.0], [1600.0, 60.0]], 60.0, 3600.0)
        self.assertIsNotNone(est)
        self.assertAlmostEqual(est, 1200.0, places=1)
        # If reset is sooner than depletion (900s < 1200s), return None
        self.assertIsNone(estimate_depletion_from_samples([[1000.0, 40.0], [1600.0, 60.0]], 60.0, 900.0))
        # Flat or single sample -> None
        self.assertIsNone(estimate_depletion_from_samples([[1000.0, 40.0]], 40.0, 3600.0))
        self.assertIsNone(estimate_depletion_from_samples([[1000.0, 40.0], [1600.0, 40.0]], 40.0, 3600.0))

        # Tray tooltip shows explicit reset-calibration wording
        elapsed_snap = _make_snapshot(100.0, 1_798_257_400.0, now=1_798_257_500.0)
        self.assertIn("预计100%(待校准)", build_tooltip(elapsed_snap, False, 1_798_257_500.0))

        # Taskbar tooltip includes prediction when present
        active_snap = _make_snapshot(60.0, 1_798_261_100.0, now=1_798_257_500.0)
        tb_tip = build_taskbar_tooltip_text(active_snap, False, 1_798_257_500.0, {"primary": 1200.0})
        self.assertIn("约20m见底", tb_tip)
        self.assertIn("左键展开", tb_tip)

        # Outside-click rect helper
        self.assertTrue(_point_in_rect(15, 25, (10, 20, 100, 50)))
        self.assertFalse(_point_in_rect(200, 25, (10, 20, 100, 50)))

    def test_event_queue_coalescing_and_order(self) -> None:
        from collections import deque
        from glass_ui import LayeredGlassWindow

        seen: list[tuple[object, ...]] = []
        win = LayeredGlassWindow.__new__(LayeredGlassWindow)
        win._events = deque(maxlen=256)
        win._on_hover = lambda x, y: seen.append(("hover", x, y))
        win._on_left_press = lambda lx, ly, sx, sy: seen.append(("press", lx, ly))
        win._on_left_move = lambda lx, ly, sx, sy: seen.append(("move", lx, ly))
        win._on_left_release = lambda lx, ly, sx, sy: seen.append(("release", lx, ly))
        win._on_double_click = None
        win._on_right_click = None

        win._enqueue_event(("hover", 1, 1))
        win._enqueue_event(("hover", 2, 2))
        win._enqueue_event(("press", 2, 2, 10, 10))
        win._enqueue_event(("move", 3, 3, 11, 11))
        win._enqueue_event(("move", 8, 8, 16, 16))
        win._enqueue_event(("release", 8, 8, 16, 16))
        win._enqueue_event(("hover", None, None))
        win._enqueue_event(("hover", None, None))

        self.assertEqual(len(win._events), 5)
        handled = win.drain_events()
        self.assertEqual(handled, 5)
        self.assertEqual(
            seen,
            [
                ("hover", 2, 2),
                ("press", 2, 2),
                ("move", 8, 8),
                ("release", 8, 8),
                ("hover", None, None),
            ],
        )

    def test_timed_mute_opacity_stats_and_auto_heal(self) -> None:
        now = 1_798_260_000.0
        self.assertFalse(is_muted_effective({"muted": False, "muted_until": 0.0}, now))
        self.assertTrue(is_muted_effective({"muted": True, "muted_until": 0.0}, now))
        self.assertTrue(is_muted_effective({"muted": False, "muted_until": now + 1800}, now))
        self.assertFalse(is_muted_effective({"muted": False, "muted_until": now - 10}, now))

        chip, menu = format_mute_labels({"muted": False, "muted_until": now + 1800}, now)
        self.assertEqual(chip, "静30m")
        self.assertIn("30m", menu)
        self.assertEqual(format_mute_labels({"muted": True}, now)[0], "已静音")
        self.assertEqual(format_mute_labels({"muted": False}, now)[0], "提醒")

        self.assertAlmostEqual(next_opacity_preset(0.62), 0.78)
        self.assertAlmostEqual(next_opacity_preset(0.78), 0.90)
        self.assertAlmostEqual(next_opacity_preset(0.90), 0.62)

        # Watcher auto-heal distinguishes unexpected exit vs manual exit & respects cooldown
        self.assertEqual(
            should_relaunch_gui(True, True, False, True, False, False, 100.0, 50.0, 15.0),
            (True, "auto_heal"),
        )
        self.assertEqual(
            should_relaunch_gui(True, True, False, True, False, True, 100.0, 50.0, 15.0),
            (False, ""),
        )
        self.assertEqual(
            should_relaunch_gui(True, True, False, True, False, False, 55.0, 50.0, 15.0),
            (False, ""),
        )

        # Stats summary from history
        with tempfile.TemporaryDirectory() as tmp:
            eng = ReminderEngine(Path(tmp) / "state.json", low_thresholds=[20, 10])
            ev_low = eng.evaluate(_make_snapshot(92.0, now + 7200, now=now), now=now)
            self.assertEqual(len(ev_low), 1)
            eng.evaluate(_make_snapshot(100.0, now - 60, now=now), now=now)
            stats = eng.get_stats(now)
            self.assertEqual(stats["today_alerts"], 2)
            self.assertIsNotNone(stats["last_low_time"])
            self.assertIsNotNone(stats["last_reset_time"])
            self.assertEqual(stats["tracked_cycles"], 3)

    def test_stale_replay_protection_and_regression_prediction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sess = Path(tmp) / "sessions"
            sess.mkdir()
            # Newer active rollout shows 23% used at 04:44Z
            active = json.dumps(
                {
                    "timestamp": "2026-12-26T04:44:14Z",
                    "type": "event_msg",
                    "payload": {
                        "type": "token_count",
                        "rate_limits": {
                            "limit_id": "codex",
                            "primary": {"used_percent": 23.0, "window_minutes": 300, "resets_at": 1798277346},
                            "secondary": {"used_percent": 19.0, "window_minutes": 10080, "resets_at": 1798846105},
                            "plan_type": "plus",
                        },
                    },
                }
            )
            # Older reopened session replays stale 12% at a LATER timestamp 04:48Z
            early = json.dumps(
                {
                    "timestamp": "2026-12-26T04:32:25Z",
                    "type": "event_msg",
                    "payload": {
                        "type": "token_count",
                        "rate_limits": {
                            "limit_id": "codex",
                            "primary": {"used_percent": 12.0, "window_minutes": 300, "resets_at": 1798277346},
                            "secondary": {"used_percent": 18.0, "window_minutes": 10080, "resets_at": 1798846105},
                            "plan_type": "plus",
                        },
                    },
                }
            )
            replay = json.dumps(
                {
                    "timestamp": "2026-12-26T04:48:21Z",
                    "type": "event_msg",
                    "payload": {
                        "type": "token_count",
                        "rate_limits": {
                            "limit_id": "codex",
                            "primary": {"used_percent": 12.0, "window_minutes": 300, "resets_at": 1798277346},
                            "secondary": {"used_percent": 18.0, "window_minutes": 10080, "resets_at": 1798846105},
                            "plan_type": "plus",
                        },
                    },
                }
            )
            (sess / "active.jsonl").write_text(active + "\n", encoding="utf-8")
            (sess / "stale.jsonl").write_text(early + "\n" + replay + "\n", encoding="utf-8")

            reader = CodexQuotaReader(tmp)
            snap = reader.read_snapshot(now=1798260600.0)
            self.assertTrue(snap.available)
            self.assertAlmostEqual(snap.primary.raw_used_percent, 23.0)
            self.assertAlmostEqual(snap.secondary.raw_used_percent, 19.0)
            # Monotonic seeded points: 12% @ 04:32:25 -> 23% @ 04:44:14 (replay 12% dropped)
            self.assertEqual(len(snap.recent_samples["primary"]), 2)

            pred = estimate_prediction_from_samples(
                snap.recent_samples["primary"],
                snap.primary.raw_used_percent,
                snap.primary.seconds_until_reset,
                window_key="primary",
                window_minutes=300,
            )
            self.assertIsNotNone(pred)
            self.assertTrue(pred.will_exhaust_before_reset)
            self.assertGreater(pred.burn_rate_per_hour, 40.0)

            tb_tip = build_taskbar_tooltip_text(snap, False, 1798260600.0, {"primary": pred})
            self.assertIn("ChatGPT/Codex", tb_tip)
            self.assertIn("见底", tb_tip)
            self.assertIn("%/h", tb_tip)

            # Safe-rate prediction projects remaining % at reset
            safe_pred = estimate_prediction_from_samples(
                [[1000.0, 10.0], [4600.0, 15.0]], 15.0, 7200.0, window_key="secondary", window_minutes=10080
            )
            self.assertIsNotNone(safe_pred)
            self.assertFalse(safe_pred.will_exhaust_before_reset)
            self.assertAlmostEqual(safe_pred.burn_rate_per_hour, 5.0, places=1)
            self.assertAlmostEqual(safe_pred.projected_remaining_at_reset, 75.0, places=1)

    def test_widget_button_tooltips(self) -> None:
        self.assertIn("独立悬浮卡片", build_button_tooltip_text("toggle_compact", mode="taskbar"))
        self.assertIn("精简胶囊", build_button_tooltip_text("toggle_compact", mode="card", compact=False))
        self.assertIn("完整详情卡片", build_button_tooltip_text("toggle_compact", mode="compact", compact=True))
        self.assertIn("置顶", build_button_tooltip_text("toggle_topmost", topmost=False))
        self.assertIn("取消", build_button_tooltip_text("toggle_topmost", topmost=True))
        self.assertIn("刷新", build_button_tooltip_text("refresh"))
        self.assertIn("收起", build_button_tooltip_text("hide_widget"))
        self.assertIn("Codex", build_button_tooltip_text("open_codex"))
        self.assertIn("Antigravity", build_button_tooltip_text("open_antigravity"))
        self.assertIn("Notion", build_button_tooltip_text("open_notion"))
        self.assertIn("轻透 →", build_button_tooltip_text("cycle_opacity", opacity=0.62).replace("（点击切到", " → "))
        self.assertIn("半透", build_button_tooltip_text("cycle_opacity", opacity=0.62))
        self.assertIn("浅色", build_button_tooltip_text("cycle_theme", theme="auto"))
        self.assertIn("恢复", build_button_tooltip_text("toggle_mute", muted=True))
        self.assertIn("定时静音", build_button_tooltip_text("toggle_mute", muted=False))


class TestAntigravityIntegration(unittest.TestCase):
    def test_agy_reader_missing_and_valid_and_cached(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "quota_snapshot.json"
            reader = AgyQuotaReader(p)
            missing = reader.read_snapshot(now=1798260000.0)
            self.assertFalse(missing.available)
            self.assertIn("待重启", missing.error or "")

            payload = {
                "version": 1,
                "source": "antigravity-pulse",
                "updatedAt": "2026-12-26T04:40:00Z",
                "updatedAtMs": 1798260000000,
                "groups": [
                    {
                        "id": "gemini",
                        "name": "Gemini",
                        "windows": {
                            "5h": {"available": True, "remaining": 0.85, "resetAt": "2026-12-26T09:00:00Z", "expired": False, "disabled": False},
                            "weekly": {"available": True, "remaining": 0.92, "resetAt": "2027-01-02T00:00:00Z", "expired": False, "disabled": False},
                        },
                    },
                    {
                        "id": "claude-gpt",
                        "name": "Claude and GPT",
                        "windows": {
                            "5h": {"available": True, "remaining": 0.18, "resetAt": "2026-12-26T07:00:00Z", "expired": False, "disabled": False},
                            "weekly": {"available": True, "remaining": 0.64, "resetAt": "2027-01-01T00:00:00Z", "expired": False, "disabled": False},
                        },
                    },
                ],
            }
            p.write_text(json.dumps(payload), encoding="utf-8")
            snap = reader.read_snapshot(now=1798260120.0)
            self.assertTrue(snap.available)
            self.assertFalse(snap.stale)
            self.assertEqual(len(snap.groups), 2)
            self.assertEqual(snap.groups[0].short_name, "Gem")
            self.assertEqual(snap.groups[1].short_name, "Cla")
            self.assertEqual(friendly_group_name("Claude and GPT"), "Claude/GPT")
            self.assertEqual(compact_group_label("Claude and GPT models"), "Claude")
            self.assertEqual(shorten_group_name("Gemini 3 Pro"), "Gem")
            g_gem, idx_gem = select_agy_group(snap, "gemini")
            self.assertEqual((g_gem.id, idx_gem), ("gemini", 0))
            g_cla, idx_cla = select_agy_group(snap, "claude-gpt")
            self.assertEqual((g_cla.id, idx_cla), ("claude-gpt", 1))
            self.assertAlmostEqual(snap.groups[0].primary.raw_remaining_percent, 85.0)
            self.assertAlmostEqual(snap.groups[1].primary.raw_remaining_percent, 18.0)

            stale_snap = reader.read_snapshot(now=1798260000.0 + 900.0)
            self.assertTrue(stale_snap.stale)

            # Corrupt file test
            p2 = Path(tmp) / "bad.json"
            p2.write_text("{not-json", encoding="utf-8")
            bad_snap = AgyQuotaReader(p2).read_snapshot(now=1798260120.0)
            self.assertFalse(bad_snap.available)

    def test_agy_alerts_dedup_predictions_and_tooltips(self) -> None:
        now = 1_798_260_000.0
        ra = now + 7200.0
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            eng = ReminderEngine(state_path, low_thresholds=[20, 10], reset_soon_minutes=30)

            def _agy(used_gem: float, used_cg: float, ts: float) -> AgySnapshot:
                def _win(key: str, lbl: str, slbl: str, mins: int, used: float) -> QuotaWindow:
                    rem = round(max(0.0, 100.0 - used), 1)
                    return QuotaWindow(
                        key=key,
                        label=lbl,
                        short_label=slbl,
                        window_minutes=mins,
                        raw_used_percent=used,
                        raw_remaining_percent=rem,
                        resets_at=ra,
                        reset_elapsed=False,
                        display_remaining_percent=rem,
                        seconds_until_reset=ra - ts,
                    )

                return AgySnapshot(
                    available=True,
                    observed_ts=ts,
                    groups=[
                        AgyGroup(id="gemini", name="Gemini", short_name="Gem", windows={"primary": _win("primary", "5小时额度", "5h", 300, used_gem)}),
                        AgyGroup(id="claude-gpt", name="Claude/GPT", short_name="Cla", windows={"primary": _win("primary", "5小时额度", "5h", 300, used_cg)}),
                    ],
                )

            evs1 = eng.evaluate_agy(_agy(10.0, 82.0, now), now=now)
            self.assertEqual(len(evs1), 1)
            self.assertEqual(evs1[0].source, "agy")
            self.assertEqual(evs1[0].kind, "low_20")
            self.assertIn("Antigravity Claude/GPT", evs1[0].title)
            self.assertIn("ChatGPT/Codex", evs1[0].message)
            self.assertEqual(actions_for_alert_kind("low_20", source="agy")[0], ("打开 Codex", CODEX_LAUNCH_URI))
            self.assertEqual(actions_for_alert_kind("reset_done", source="agy"), [("打开 Notion 交接页", NOTION_HANDOFF_URL)])

            # Duplicate check
            self.assertEqual(eng.evaluate_agy(_agy(25.0, 83.0, now + 600), now=now + 600), [])

            # Predictions computed from accumulated samples (10% -> 25% in 600s => 90%/h)
            preds = eng.get_agy_predictions_detail(_agy(25.0, 83.0, now + 600), now=now + 600)
            self.assertIn("gemini", preds)
            self.assertTrue(preds["gemini"]["primary"].will_exhaust_before_reset)

            # Tray tooltip + taskbar multi-section tooltip
            codex_snap = _make_snapshot(23.0, ra, now=now + 600)
            tray_tip = build_tooltip(codex_snap, False, now + 600, agy_snapshot=_agy(25.0, 83.0, now + 600), show_agy=True)
            self.assertLessEqual(len(tray_tip), 127)
            self.assertIn("Gem:75.0%", tray_tip)
            self.assertIn("Cla:17.0%", tray_tip)

            sections, hint = build_taskbar_tooltip_sections(
                codex_snap, _agy(25.0, 83.0, now + 600), True, False, now + 600, True, agy_predictions=preds
            )
            self.assertEqual(len(sections), 2)
            self.assertEqual(sections[0][0], "ChatGPT/Codex")
            self.assertEqual(sections[1][0], "Antigravity")
            self.assertIn("展开", hint)

            tb_txt = build_taskbar_tooltip_text(codex_snap, False, now + 600, agy_snapshot=_agy(25.0, 83.0, now + 600))
            self.assertIn("AGY Gem 剩75.0%", tb_txt)
            self.assertIn("Gemini", build_button_tooltip_text("agy_sel:gemini"))
            self.assertIn("Claude", build_button_tooltip_text("agy_sel:3p"))
            self.assertIn("全部", build_button_tooltip_text("agy_sel:all"))

    def test_long_window_prediction_guards_and_export_restore(self) -> None:
        # 7d window with only ~4 min span & 1% delta must NOT emit noisy ETA
        noisy_7d = estimate_prediction_from_samples(
            [[1000.0, 30.8], [1251.7, 31.8]], 31.8, 243000.0, window_key="secondary", window_minutes=10080
        )
        self.assertIsNone(noisy_7d)
        # 7d window with 35 min span & 2.5% delta SHOULD predict cleanly
        valid_7d = estimate_prediction_from_samples(
            [[1000.0, 30.0], [3100.0, 32.5]], 32.5, 243000.0, window_key="secondary", window_minutes=10080
        )
        self.assertIsNotNone(valid_7d)

        # restore_agy_export detects missing patch, restores idempotently with backup
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp)
            (pdir / "store.mjs").write_text(
                "import {BackgroundStatistics} from './background-statistics.mjs';\n"
                "export class MetricsStore {\n"
                "  constructor(client, { maxCachedSessions=32, identityTtlMs=DEFAULT_IDENTITY_TTL_MS } = {}) {\n"
                "    this.maxCachedSessions=maxCachedSessions;\n"
                "  }\n"
                "  quotaPending = null;\n"
                "  applyIdentity(identity) {\n"
                "    this.identity = identity;\n"
                "    return true;\n"
                "  }\n"
                "  async refreshIdentity() {\n"
                "    const email = user?.userStatus?.email;\n"
                "    const identity = email ? createHash('sha256').update(email).digest('hex') : null;\n"
                "    return this.applyIdentity(identity);\n"
                "  }\n"
                "  async refreshQuota() {\n"
                "    this.quotaPending = (async () => {\n"
                "      this.quotaAt = Date.now();\n"
                "    })().finally(() => { this.quotaPending = null; });\n"
                "    return this.quotaPending;\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            (pdir / "main.mjs").write_text(
                "const localStore = new MetricsStore(undefined,{owns});\n",
                encoding="utf-8",
            )
            ok_before, _ = check_export_patch(pdir)
            self.assertFalse(ok_before)
            ok_fix, _ = restore_export_patch(pdir)
            self.assertTrue(ok_fix)
            self.assertTrue((pdir / "store.mjs.bak").exists())
            ok_after, _ = check_export_patch(pdir)
            self.assertTrue(ok_after)
            self.assertIn("extractPlanLabel", (pdir / "store.mjs").read_text(encoding="utf-8"))
            ok_idem, msg_idem = restore_export_patch(pdir)
            self.assertTrue(ok_idem)
            self.assertIn("无需改动", msg_idem)

    def test_bundled_brand_images(self):
        import glass_ui as ui
        with tempfile.TemporaryDirectory() as tmp, patch.object(ui, "_BRAND_ICON_DIR", Path(tmp)), patch.dict("os.environ", {"LOCALAPPDATA":"", "ProgramFiles":""}):
            for name in ("openai_light", "openai_dark", "gemini_color", "claude_color", "antigravity"):
                img = ui._read_brand(name + ".png")
                self.assertGreater(img.width, 128)
                low, high = img.getextrema()[3]
                self.assertEqual(low, 0)
                self.assertGreaterEqual(high, 240)
            self.assertNotEqual(ui._read_brand("openai_light.png").tobytes(), ui._read_brand("openai_dark.png").tobytes())

    def test_brand_sources_and_fallback(self):
        import glass_ui as ui
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp, patch.object(ui, "_BRAND_ICON_DIR", Path(tmp)), patch.dict("os.environ", {"LOCALAPPDATA": tmp, "ProgramFiles": ""}):
            custom, installed, bundled = ui._brand_paths("antigravity.png")
            installed.parent.mkdir(parents=True)
            Image.new("RGBA", (32,32), "blue").save(installed)
            self.assertEqual(ui._read_brand(custom.name).getpixel((1,1)), (0,0,255,255))
            Image.new("RGBA", (32,32), "red").save(custom)
            self.assertEqual(ui._read_brand(custom.name).getpixel((1,1)), (255,0,0,255))
            custom.write_bytes(b"broken")
            installed.write_bytes(b"broken")
            self.assertGreater(ui._read_brand(custom.name).width, 128)
            with patch.object(ui, "_BUNDLED_ICONS", Path(tmp)), patch.object(ui, "_brand_raw_cache", {}):
                for brand in ("gemini","claude","openai","antigravity"):
                    self.assertIsNotNone(ui._load_brand_raw(brand, True).getbbox())

    def test_brand_icons_render(self) -> None:
        from PIL import Image

        for light in (True, False):
            for brand in ("openai", "gemini", "claude", "antigravity"):
                canvas = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
                ok = draw_brand_logo(canvas, brand, 20, 20, 21, light=light, alpha=1.0)
                self.assertTrue(ok, f"missing icon: {brand} light={light}")
                self.assertIsNotNone(canvas.getbbox(), f"empty render: {brand} light={light}")
        # Unknown brand fails gracefully without raising
        empty = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        self.assertFalse(draw_brand_logo(empty, "unknown_brand", 16, 16, 20))

    def test_agy_export_auto_heal_helper(self) -> None:
        self.assertFalse(DEFAULT_CONFIG["agy"]["auto_heal_export"])
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp)
            st, _ = run_agy_export_heal_once(pdir)
            self.assertEqual(st, "skip")
            (pdir / "store.mjs").write_text(
                "import {BackgroundStatistics} from './background-statistics.mjs';\n"
                "export class MetricsStore {\n"
                "  constructor(client, { maxCachedSessions=32, identityTtlMs=DEFAULT_IDENTITY_TTL_MS } = {}) {\n"
                "    this.maxCachedSessions=maxCachedSessions;\n"
                "  }\n"
                "  quotaPending = null;\n"
                "  applyIdentity(identity) {\n"
                "    this.identity = identity;\n"
                "    return true;\n"
                "  }\n"
                "  async refreshIdentity() {\n"
                "    const email = user?.userStatus?.email;\n"
                "    const identity = email ? createHash('sha256').update(email).digest('hex') : null;\n"
                "    return this.applyIdentity(identity);\n"
                "  }\n"
                "  async refreshQuota() {\n"
                "    this.quotaPending = (async () => {\n"
                "      this.quotaAt = Date.now();\n"
                "    })().finally(() => { this.quotaPending = null; });\n"
                "    return this.quotaPending;\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            (pdir / "main.mjs").write_text(
                "const localStore = new MetricsStore(undefined,{owns});\n",
                encoding="utf-8",
            )
            st1, _ = run_agy_export_heal_once(pdir)
            self.assertEqual(st1, "healed")
            st2, _ = run_agy_export_heal_once(pdir)
            self.assertEqual(st2, "ok")

    def test_agy_plan_type_parsing_and_tooltip_badge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            snap_file = Path(tmp) / "quota_snapshot.json"
            snap_file.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "updatedAtMs": 1_798_260_000_000,
                        "plan": "pro",
                        "groups": [
                            {
                                "id": "gemini",
                                "name": "Gemini Models",
                                "windows": {
                                    "5h": {"available": True, "remaining": 0.5, "resetAt": "2026-12-26T15:00:00Z"}
                                },
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            reader = AgyQuotaReader(snap_file)
            snap = reader.read_snapshot(now=1_798_260_005.0)
            self.assertTrue(snap.available)
            self.assertEqual(snap.plan_type, "PRO")
            codex_snap = _make_snapshot(20.0, 1_798_270_000.0, now=1_798_260_005.0)
            sections, _hint = build_taskbar_tooltip_sections(codex_snap, snap, True, False, 1_798_260_005.0, True)
            self.assertEqual(sections[1][1], "PRO")

    def test_codex_live_rate_limits_normalize_and_overlay(self) -> None:
        raw_rpc = {
            "accountId": "secret-should-be-dropped",
            "rateLimits": {
                "limitId": "codex",
                "planType": "plus",
                "primary": {"usedPercent": 29, "windowDurationMins": 300, "resetsAt": 1798277346},
                "secondary": {"usedPercent": 20, "windowDurationMins": 10080, "resetsAt": 1798846105},
                "credits": {"hasCredits": False, "unlimited": False, "balance": "0"},
            },
        }
        norm = _normalize_live_rate_limits(raw_rpc)
        self.assertIsNotNone(norm)
        assert norm is not None
        self.assertNotIn("accountId", norm)
        self.assertEqual(norm["primary"]["used_percent"], 29.0)
        self.assertEqual(norm["secondary"]["used_percent"], 20.0)

        with tempfile.TemporaryDirectory() as tmp:
            sess = Path(tmp) / "sessions" / "2026" / "12" / "26"
            sess.mkdir(parents=True)
            (sess / "rollout-old.jsonl").write_text(
                json.dumps(
                    {
                        "timestamp": "2026-12-26T04:44:14.000Z",
                        "type": "event_msg",
                        "payload": {
                            "type": "token_count",
                            "rate_limits": {
                                "limit_id": "codex",
                                "plan_type": "plus",
                                "primary": {"used_percent": 23.0, "window_minutes": 300, "resets_at": 1798277346},
                                "secondary": {"used_percent": 19.0, "window_minutes": 10080, "resets_at": 1798846105},
                            },
                        },
                    }
                ),
                encoding="utf-8",
            )
            reader = CodexQuotaReader(tmp)
            now = 1_798_266_200.0
            snap_old = reader.read_snapshot(now=now)
            self.assertAlmostEqual(snap_old.primary.raw_remaining_percent, 77.0)  # type: ignore[union-attr]
            reader.set_live_rate_limits(now - 5.0, norm)
            snap_live = reader.read_snapshot(now=now)
            self.assertEqual(snap_live.source_file, LIVE_SOURCE_LABEL)
            self.assertAlmostEqual(snap_live.primary.raw_remaining_percent, 71.0)  # type: ignore[union-attr]
            self.assertAlmostEqual(snap_live.secondary.raw_remaining_percent, 80.0)  # type: ignore[union-attr]
            self.assertGreaterEqual(len(snap_live.recent_samples["primary"]), 2)
            # Clearing live data falls back seamlessly to jsonl
            reader.set_live_rate_limits(0.0, None)
            snap_fb = reader.read_snapshot(now=now)
            self.assertAlmostEqual(snap_fb.primary.raw_remaining_percent, 77.0)  # type: ignore[union-attr]

    def test_floating_widget_render_modes_smoke(self) -> None:
        import tkinter as tk
        from widget import FloatingWidget

        root = tk.Tk()
        root.withdraw()
        try:
            now = 1_798_266_200.0
            snap = _make_snapshot(29.0, now + 10000.0, now=now)
            agy = AgySnapshot(
                available=True,
                observed_ts=now - 5.0,
                plan_type="PRO",
                groups=[
                    AgyGroup(id="gemini", name="Gemini", short_name="Gem", windows={"primary": snap.primary}),  # type: ignore[dict-item]
                    AgyGroup(id="3p", name="Claude/GPT", short_name="Cla", windows={"primary": snap.secondary}),  # type: ignore[dict-item]
                ],
            )
            for compact in (False, True):
                for cmode in ("selected", "all"):
                    w = FloatingWidget(
                        root,
                        x=0,
                        y=0,
                        topmost=False,
                        compact=compact,
                        alpha=0.84,
                        on_action=lambda _a: None,
                        on_move=lambda _x, _y: None,
                        poll_interval_seconds=15,
                        preferred_monitor="secondary",
                        theme="light",
                        taskbar_style="transparent",
                        mode="compact" if compact else "taskbar",
                        show_agy=True,
                        agy_active_group="gemini",
                        agy_card_mode=cmode,
                    )
                    w._snapshot = snap
                    w._agy_snapshot = agy
                    img, _h1, _h2 = w.render_image(snap, False, now, 1.0)
                    self.assertGreater(img.width, 50)
                    self.assertGreater(img.height, 20)
                    if not compact:
                        names = [hr.name for hr in _h1]
                        self.assertIn("open_antigravity", names)
                        self.assertIn("open_codex", names)
                        self.assertNotIn("open_notion", names)
                    w.destroy()
        finally:
            root.destroy()
            # Reclaim Tk cycles here, before threaded sync tests can run GC.
            import gc
            w = root = None
            gc.collect()



class TestSync241(unittest.TestCase):
    now = 1800000000

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.reader = CodexQuotaReader(tmp.name)
        self.dir = Path(tmp.name) / "sessions"
        self.dir.mkdir()
        self.reset = self.now + 6000

    def quota(self, used, end=None):
        return {"limit_id": "codex", "primary": {"used_percent": used, "window_minutes": 300,
                "resets_at": end or self.reset}}

    def record(self, used, age=5, end=None, weekly=False):
        from datetime import datetime, timezone
        data = self.quota(used, end)
        if weekly:
            data["secondary"] = dict(data["primary"], window_minutes=10080)
        stamp = datetime.fromtimestamp(self.now-age, timezone.utc).isoformat()
        with (self.dir / "local.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"timestamp": stamp, "payload": {"rate_limits": data}}) + "\n")

    def test_live_only(self):
        self.reader.set_live_rate_limits(self.now, self.quota(32))
        self.assertEqual(self.reader.read_snapshot(self.now).primary.raw_remaining_percent, 68)

    def test_consume_then_correct(self):
        self.record(41)
        self.reader.set_live_rate_limits(self.now-60, self.quota(32))
        self.assertEqual(self.reader.read_snapshot(self.now).primary.raw_remaining_percent, 59)
        self.reader.set_live_rate_limits(self.now, self.quota(38))
        self.assertEqual(self.reader.read_snapshot(self.now).primary.raw_remaining_percent, 62)

    def test_rollover(self):
        self.record(12)
        self.reader.set_live_rate_limits(self.now-60, self.quota(100, self.now-10))
        self.assertEqual(self.reader.read_snapshot(self.now).primary.display_remaining_percent, 88)

    def test_invalid_row(self):
        self.record("bad")
        self.record(41)
        self.assertEqual(self.reader.read_snapshot(self.now).primary.raw_remaining_percent, 59)

    def test_replay_single_session(self):
        self.record(83, age=12)
        self.record(31)
        self.assertEqual(self.reader.read_snapshot(self.now).primary.raw_remaining_percent, 17)

    def test_missing_week(self):
        self.record(90, weekly=True)
        self.reader.set_live_rate_limits(self.now, self.quota(40))
        self.assertIsNone(self.reader.read_snapshot(self.now).secondary)

    def test_failure_callback(self):
        import main
        import queue
        app = main.QuotaReminderApp.__new__(main.QuotaReminderApp)
        app.cfg = DEFAULT_CONFIG
        app._codex_live_interval = 30
        app._codex_live_running = False
        app._codex_live_last_warn_mono = -1e9
        app.reader = self.reader
        app.logger = MagicMock()
        app.actions = queue.Queue()
        app._poll_once = MagicMock()
        self.reader.set_live_rate_limits(self.now, self.quota(32))
        self.record(41)
        with patch("main.fetch_live_rate_limits", side_effect=TimeoutError):
            app._maybe_fetch_codex_live(force=True)
            app._handle_action(app.actions.get(timeout=3))
        self.assertFalse(app._codex_live_running)
        self.assertIsNone(self.reader.get_live_rate_limits())
        self.assertEqual(self.reader.read_snapshot(self.now).primary.raw_remaining_percent, 59)
        app._poll_once.assert_called_once()


class TestAgyCliSync242(unittest.TestCase):
    NOW = 1_798_269_200.0

    def _sample_cli_payload(
        self,
        gem_5h: float = 0.9799333214759827,
        gem_wk: float = 0.6206632256507874,
        gem_5h_reset: str | None = "2026-12-26T12:04:56Z",
        gem_wk_reset: str | None = "2026-12-29T01:15:54Z",
        p3_5h: float = 1,
        p3_wk: float = 1,
        p3_5h_reset: str | None = None,
        status: str = "SUCCESS",
        include_sensitive: bool = False,
    ) -> dict:
        gem_buckets = [
            {
                "id": "gemini-weekly",
                "name": "Weekly Limit Remaining",
                "window": "weekly",
                "remaining_fraction": gem_wk,
                **({"reset_time": gem_wk_reset} if gem_wk_reset else {}),
            },
            {
                "id": "gemini-5h",
                "name": "Five Hour Limit Remaining",
                "window": "5h",
                "remaining_fraction": gem_5h,
                **({"reset_time": gem_5h_reset} if gem_5h_reset else {}),
            },
        ]
        p3_buckets = [
            {"id": "3p-weekly", "name": "Weekly Limit Remaining", "window": "weekly", "remaining_fraction": p3_wk},
            {
                "id": "3p-5h",
                "name": "Five Hour Limit Remaining",
                "window": "5h",
                "remaining_fraction": p3_5h,
                **({"reset_time": p3_5h_reset} if p3_5h_reset else {}),
            },
        ]
        out: dict = {
            "conversation_id": "",
            "status": status,
            "response": "Gemini Models\tWeekly Limit Remaining\t62%\t2026-12-29T01:15:54Z",
            "duration_seconds": 0,
            "num_turns": 0,
            "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
            "command": {
                "name": "usage",
                "data": {
                    "description": "Quota is consumed proportionally to the cost of the tokens.",
                    "groups": [
                        {"name": "Gemini Models", "buckets": gem_buckets},
                        {"name": "Claude and GPT models", "buckets": p3_buckets},
                    ],
                },
            },
        }
        if include_sensitive:
            out["email"] = "secret-user@example.com"
            out["accountId"] = "acct-secret-999"
            out["token"] = "ya29.secret-token-xyz"
        return out

    def _make_pulse_snapshot(
        self,
        obs_ts: float,
        gem_5h: float = 0.85,
        gem_wk: float = 0.62,
        plan: str | None = "PRO",
        gem_5h_reset: float | None = 1_798_286_696.0,
        gem_wk_reset: float | None = 1_798_506_954.0,
        stale: bool = False,
    ) -> AgySnapshot:
        wins = {
            "primary": QuotaWindow(
                key="primary",
                label="5小时额度",
                short_label="5h",
                window_minutes=300,
                raw_used_percent=round(100.0 - gem_5h * 100.0, 1),
                raw_remaining_percent=round(gem_5h * 100.0, 1),
                resets_at=gem_5h_reset,
                reset_elapsed=False,
                display_remaining_percent=round(gem_5h * 100.0, 1),
                seconds_until_reset=(gem_5h_reset - obs_ts) if gem_5h_reset else None,
            ),
            "secondary": QuotaWindow(
                key="secondary",
                label="7天额度",
                short_label="周",
                window_minutes=10080,
                raw_used_percent=round(100.0 - gem_wk * 100.0, 1),
                raw_remaining_percent=round(gem_wk * 100.0, 1),
                resets_at=gem_wk_reset,
                reset_elapsed=False,
                display_remaining_percent=round(gem_wk * 100.0, 1),
                seconds_until_reset=(gem_wk_reset - obs_ts) if gem_wk_reset else None,
            ),
        }
        return AgySnapshot(
            available=True,
            observed_ts=obs_ts,
            stale=stale,
            plan_type=plan,
            groups=[AgyGroup(id="gemini", name="Gemini", short_name="Gem", windows=wins)],
            source_path=r"C:\fake\quota_snapshot.json",
            source="pulse",
        )

    def _make_app_stub(self, tmp_dir: str, cfg_override: dict | None = None):
        import main
        import queue

        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        if cfg_override:
            for k, v in cfg_override.items():
                if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                    cfg[k].update(v)
                else:
                    cfg[k] = v
        app = main.QuotaReminderApp.__new__(main.QuotaReminderApp)
        app.cfg = cfg
        app.logger = MagicMock()
        app.actions = queue.Queue()
        app._agy_cli_results = queue.Queue()
        app._agy_cli_running = False
        app._agy_cli_last_mono = -1e9
        app._agy_cli_last_ok_mono = -1e9
        app._agy_cli_last_snap = None
        app._agy_last_good_snap = None
        app._agy_cli_last_error = None
        app._agy_cli_last_error_kind = None
        app._agy_cli_failures = 0
        app._agy_cli_unchanged_count = 0
        app._agy_cli_last_usage_sig = None
        app._agy_cli_interval = float(cfg["agy"]["cli_interval_seconds"])
        app._agy_cli_last_warn_mono = -1e9
        app._agy_cli_warn_kind = None
        app._agy_reset_seen = set()
        app._agy_heal_checked_once = False
        app._agy_heal_running = False
        app._agy_heal_last_mono = 0.0
        app._agy_heal_notified_sig = None
        app._codex_live_running = False
        app._codex_live_last_mono = -1e9
        app._codex_live_interval = 30.0
        app._codex_initial_pending = False
        app._codex_reset_seen = set()
        app._codex_live_last_warn_mono = -1e9
        app.snapshot = None
        app.agy_snapshot = None
        app._predictions = {}
        app._agy_predictions = {}
        app.reader = CodexQuotaReader(tmp_dir)
        app.agy_reader = AgyQuotaReader(Path(tmp_dir) / "missing_snapshot.json")
        app.engine = ReminderEngine(Path(tmp_dir) / "state.json")
        app._notify = MagicMock()
        app._refresh_all_views = MagicMock()
        app._update_tray_visuals = MagicMock()
        app._check_timed_mute_expiry = MagicMock(return_value=False)
        app._maybe_fetch_codex_live = MagicMock()
        app._maybe_heal_agy_export = MagicMock()
        return app

    def test_parse_official_cli_json_precision_groups_and_no_false_plan(self) -> None:
        from agy_cli_reader import AGY_CLI_SOURCE_KEY, parse_agy_cli_usage

        snap, err = parse_agy_cli_usage(self._sample_cli_payload(include_sensitive=True), observed_ts=self.NOW)
        self.assertIsNone(err)
        self.assertIsNotNone(snap)
        assert snap is not None
        self.assertTrue(snap.available)
        self.assertEqual(snap.source, AGY_CLI_SOURCE_KEY)
        # "proportionally" in description MUST NOT be misclassified as PRO plan
        self.assertIsNone(snap.plan_type)
        self.assertEqual([g.id for g in snap.groups], ["gemini", "3p"])
        self.assertEqual(snap.groups[0].short_name, "Gem")
        self.assertEqual(snap.groups[1].short_name, "Cla")
        self.assertAlmostEqual(snap.groups[0].primary.raw_remaining_percent, 98.0)
        self.assertAlmostEqual(snap.groups[0].secondary.raw_remaining_percent, 62.1)
        self.assertAlmostEqual(snap.groups[1].primary.raw_remaining_percent, 100.0)
        self.assertAlmostEqual(snap.groups[1].secondary.raw_remaining_percent, 100.0)
        self.assertIsNone(snap.groups[1].primary.resets_at)
        self.assertIsNotNone(snap.groups[0].primary.resets_at)
        # No sensitive fields leak into snapshot repr
        repr_s = repr(snap)
        for leak in ("secret-user@example.com", "acct-secret-999", "ya29.secret-token-xyz"):
            self.assertNotIn(leak, repr_s)

    def test_boundaries_and_timestamp_formats(self) -> None:
        from agy_cli_reader import parse_agy_cli_usage, parse_reset_timestamp
        from codex_reader import format_reset_time

        snap, err = parse_agy_cli_usage(
            self._sample_cli_payload(gem_5h=0.0, gem_wk=1.0, p3_5h=0, p3_wk=1),
            observed_ts=self.NOW,
        )
        self.assertIsNone(err)
        assert snap is not None
        self.assertEqual(snap.groups[0].primary.raw_remaining_percent, 0.0)
        self.assertEqual(snap.groups[0].primary.raw_used_percent, 100.0)
        self.assertEqual(snap.groups[0].secondary.raw_remaining_percent, 100.0)
        self.assertEqual(snap.groups[0].secondary.raw_used_percent, 0.0)
        self.assertEqual(snap.groups[1].primary.raw_remaining_percent, 0.0)

        ts_iso_z = parse_reset_timestamp("2026-12-26T12:04:56Z")
        ts_iso_off = parse_reset_timestamp("2026-12-26T20:04:56+08:00")
        ts_naive = parse_reset_timestamp("2026-12-26T12:04:56")
        self.assertEqual(ts_iso_z, ts_iso_off)
        self.assertEqual(ts_iso_z, ts_naive)
        self.assertEqual(parse_reset_timestamp(int(ts_iso_z)), ts_iso_z)
        self.assertEqual(parse_reset_timestamp(int(ts_iso_z * 1000)), ts_iso_z)
        self.assertIsNone(parse_reset_timestamp(True))
        self.assertIsNone(parse_reset_timestamp(-5))
        self.assertIsNone(parse_reset_timestamp("not-a-date"))
        # format_reset_time produces local time string without raising
        self.assertTrue(bool(format_reset_time(ts_iso_z, self.NOW)))

    def test_corrupt_missing_and_invalid_structures(self) -> None:
        from agy_cli_reader import parse_agy_cli_usage

        for bad in (None, [], "hi", {}, {"status": "ERROR"}, {"status": "SUCCESS", "command": {"name": "models"}}):
            snap, err = parse_agy_cli_usage(bad, observed_ts=self.NOW)
            self.assertIsNone(snap)
            self.assertTrue(bool(err))

        payload = self._sample_cli_payload()
        payload["command"]["data"]["groups"] = [
            {
                "name": "Bad Group",
                "buckets": [
                    {"id": "x-5h", "window": "5h", "remaining_fraction": float("nan")},
                    {"id": "x-5h-b", "window": "5h", "remaining_fraction": True},
                    {"id": "x-5h-c", "window": "5h", "remaining_fraction": 1.5},
                    {"id": "x-daily", "window": "daily", "remaining_fraction": 0.5},
                    {"id": "x-wk", "window": "weekly", "remaining_fraction": 0.3, "disabled": True},
                ],
            }
        ]
        snap2, _err2 = parse_agy_cli_usage(payload, observed_ts=self.NOW)
        self.assertIsNone(snap2)

        # used_percent is converted to remaining (never mistaken for remaining)
        p_used = {
            "status": "SUCCESS",
            "command": {
                "name": "usage",
                "data": {
                    "groups": [
                        {"name": "Gemini Models", "buckets": [{"id": "gemini-5h", "window": "5h", "used_percent": 35.0}]}
                    ]
                },
            },
        }
        snap3, err3 = parse_agy_cli_usage(p_used, observed_ts=self.NOW)
        self.assertIsNone(err3)
        assert snap3 is not None
        self.assertEqual(snap3.groups[0].primary.raw_remaining_percent, 65.0)
        self.assertEqual(snap3.groups[0].primary.raw_used_percent, 35.0)

    def test_cli_missing_auth_network_timeout_and_privacy(self) -> None:
        import subprocess
        from agy_cli_reader import fetch_agy_cli_usage_result

        missing_res = fetch_agy_cli_usage_result(agy_exe=None, configured_path=r"Z:\definitely_missing\agy.exe")
        self.assertIsNone(missing_res.snapshot)
        self.assertEqual(missing_res.error_kind, "missing")

        fake_proc_auth = MagicMock()
        fake_proc_auth.returncode = 1
        fake_proc_auth.communicate.return_value = ("", "Please sign in again user@secret.com token=abc123")
        with patch("agy_cli_reader.subprocess.Popen", return_value=fake_proc_auth):
            res_auth = fetch_agy_cli_usage_result(agy_exe=__file__, timeout=5.0)
        self.assertIsNone(res_auth.snapshot)
        self.assertEqual(res_auth.error_kind, "auth")
        self.assertNotIn("user@secret.com", res_auth.error or "")
        self.assertNotIn("abc123", res_auth.error or "")

        fake_proc_net = MagicMock()
        fake_proc_net.returncode = 1
        fake_proc_net.communicate.return_value = ("", "network dial timeout unreachable")
        with patch("agy_cli_reader.subprocess.Popen", return_value=fake_proc_net):
            res_net = fetch_agy_cli_usage_result(agy_exe=__file__, timeout=5.0)
        self.assertEqual(res_net.error_kind, "network")

        fake_proc_to = MagicMock()
        fake_proc_to.poll.return_value = None
        fake_proc_to.communicate.side_effect = [subprocess.TimeoutExpired("agy", 1), ("", "")]
        with patch("agy_cli_reader.subprocess.Popen", return_value=fake_proc_to):
            res_to = fetch_agy_cli_usage_result(agy_exe=__file__, timeout=2.0)
        self.assertEqual(res_to.error_kind, "timeout")
        fake_proc_to.terminate.assert_called_once()

        fake_proc_badjson = MagicMock()
        fake_proc_badjson.returncode = 0
        fake_proc_badjson.communicate.return_value = ("{corrupt secret@mail.com", "")
        with patch("agy_cli_reader.subprocess.Popen", return_value=fake_proc_badjson):
            res_bad = fetch_agy_cli_usage_result(agy_exe=__file__, timeout=2.0)
        self.assertEqual(res_bad.error_kind, "parse")
        self.assertNotIn("secret@mail.com", res_bad.error or "")

    def test_source_priority_fallback_plan_inheritance_and_no_stale_overwrite(self) -> None:
        from agy_cli_reader import parse_agy_cli_usage
        from agy_reader import select_best_agy_snapshot

        cli_snap, _ = parse_agy_cli_usage(self._sample_cli_payload(), observed_ts=self.NOW)
        assert cli_snap is not None
        pulse_same_cycle = self._make_pulse_snapshot(self.NOW - 30, gem_5h=0.50, plan="PRO")
        pulse_other_acct = self._make_pulse_snapshot(
            self.NOW + 10,
            gem_5h=0.10,
            plan="ULTRA",
            gem_5h_reset=self.NOW + 99_999,
            gem_wk_reset=self.NOW + 500_000,
        )

        # Fresh CLI wins over pulse and inherits PRO ONLY when reset cycles match
        best1, last1 = select_best_agy_snapshot(cli_snap, pulse_same_cycle, None, now=self.NOW)
        self.assertEqual(best1.source, "agy-cli")
        self.assertEqual(best1.plan_type, "PRO")
        self.assertAlmostEqual(best1.groups[0].primary.raw_remaining_percent, 98.0)

        # Mismatched reset cycle MUST NOT inherit plan label
        best_diff, _ = select_best_agy_snapshot(cli_snap, pulse_other_acct, None, now=self.NOW)
        self.assertIsNone(best_diff.plan_type)

        # Older CLI timestamp cannot overwrite newer last_good CLI observation
        older_cli, _ = parse_agy_cli_usage(self._sample_cli_payload(gem_5h=0.20), observed_ts=self.NOW - 120)
        best_no_regress, _ = select_best_agy_snapshot(older_cli, None, last1, now=self.NOW)
        self.assertAlmostEqual(best_no_regress.groups[0].primary.raw_remaining_percent, 98.0)

        # When CLI fails, OLD pulse cannot overwrite newer CLI; keeps last_good with real old timestamp
        best_keep, _ = select_best_agy_snapshot(None, pulse_same_cycle, last1, now=self.NOW + 400, cli_error="超时")
        self.assertEqual(best_keep.source, "agy-cli")
        self.assertTrue(best_keep.stale)
        self.assertEqual(best_keep.observed_ts, self.NOW)

        # When CLI fails AND a newer same-cycle pulse exists, seamlessly falls back to pulse
        newer_pulse = self._make_pulse_snapshot(self.NOW + 60, gem_5h=0.72, plan="PRO")
        best_fb, last_fb = select_best_agy_snapshot(None, newer_pulse, last1, now=self.NOW + 70, cli_error="超时")
        self.assertEqual(best_fb.source, "pulse")
        self.assertFalse(best_fb.stale)
        self.assertAlmostEqual(best_fb.groups[0].primary.raw_remaining_percent, 72.0)

        # When CLI becomes stale (>5m old), newer pulse takes over instead of staying stuck on stale CLI
        best_stale_fb, _ = select_best_agy_snapshot(cli_snap, newer_pulse, last1, now=self.NOW + 400, cli_error="超时")
        self.assertEqual(best_stale_fb.source, "pulse")
        self.assertAlmostEqual(best_stale_fb.groups[0].primary.raw_remaining_percent, 72.0)

        # When CLI recovers later, it takes control back cleanly
        recovered_cli, _ = parse_agy_cli_usage(self._sample_cli_payload(gem_5h=0.66), observed_ts=self.NOW + 420)
        best_rec, _ = select_best_agy_snapshot(recovered_cli, newer_pulse, last_fb, now=self.NOW + 421)
        self.assertEqual(best_rec.source, "agy-cli")
        self.assertAlmostEqual(best_rec.groups[0].primary.raw_remaining_percent, 66.0)

        # Different-account snapshot within 120s must NOT mix over last_good
        best_isolated, _ = select_best_agy_snapshot(None, pulse_other_acct, last1, now=self.NOW + 20, cli_error="超时")
        self.assertEqual(best_isolated.source, "agy-cli")
        self.assertAlmostEqual(best_isolated.groups[0].primary.raw_remaining_percent, 98.0)

    def test_stale_agy_skips_alerts_and_predictions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            eng = ReminderEngine(Path(tmp) / "state.json", low_thresholds=[20, 10])
            stale_snap = self._make_pulse_snapshot(self.NOW - 1200, gem_5h=0.05, stale=True)
            self.assertEqual(eng.evaluate_agy(stale_snap, now=self.NOW), [])
            self.assertEqual(eng.get_agy_predictions_detail(stale_snap, now=self.NOW), {})

    def test_no_concurrency_storm_exception_recovery_and_isolation(self) -> None:
        import threading
        from agy_cli_reader import AgyCliResult, parse_agy_cli_usage

        with tempfile.TemporaryDirectory() as tmp:
            app = self._make_app_stub(tmp)
            started = threading.Event()
            release = threading.Event()
            call_count = 0

            def _slow_fetch(**_kwargs):
                nonlocal call_count
                call_count += 1
                started.set()
                release.wait(timeout=3.0)
                raise RuntimeError("boom")

            with patch("main.fetch_agy_cli_usage_result", side_effect=_slow_fetch):
                for _ in range(10):
                    app._maybe_fetch_agy_cli(force=True)
                self.assertTrue(started.wait(timeout=2.0))
                self.assertTrue(app._agy_cli_running)
                self.assertEqual(call_count, 1)
                release.set()
                act = app.actions.get(timeout=3.0)
                self.assertEqual(act, "agy_cli_done")
                app._handle_action(act)
                self.assertFalse(app._agy_cli_running)
                self.assertEqual(app._agy_cli_failures, 1)

            # Subsequent query works right after worker exception + auth backoff verified
            good_snap, _ = parse_agy_cli_usage(self._sample_cli_payload(gem_5h=0.77), observed_ts=self.NOW)
            app._poll_once = MagicMock()
            with patch(
                "main.fetch_agy_cli_usage_result",
                return_value=AgyCliResult(snapshot=good_snap, elapsed_s=5.1),
            ):
                app._maybe_fetch_agy_cli(force=True)
                app._handle_action(app.actions.get(timeout=3.0))
            self.assertFalse(app._agy_cli_running)
            self.assertEqual(app._agy_cli_failures, 0)
            self.assertEqual(app._agy_cli_interval, 60.0)

            with patch(
                "main.fetch_agy_cli_usage_result",
                return_value=AgyCliResult(snapshot=None, error="登录已失效", error_kind="auth"),
            ):
                app._maybe_fetch_agy_cli(force=True)
                app._handle_action(app.actions.get(timeout=3.0))
            self.assertEqual(app._agy_cli_interval, 600.0)

            # AGY disabled => zero background fetches
            app.cfg["agy"]["enabled"] = False
            with patch("main.fetch_agy_cli_usage_result") as mock_cli:
                app._maybe_fetch_agy_cli(force=True)
                mock_cli.assert_not_called()

    def test_gpt_agy_fault_isolation_and_skip_heal_when_cli_healthy(self) -> None:
        from agy_cli_reader import parse_agy_cli_usage
        import main

        with tempfile.TemporaryDirectory() as tmp:
            app = self._make_app_stub(tmp)
            app._poll_once_real = app._poll_once
            good_cli, _ = parse_agy_cli_usage(self._sample_cli_payload(gem_5h=0.88), observed_ts=dt.datetime.now().timestamp())
            app._agy_cli_last_snap = good_cli
            # GPT fails -> AGY still updates cleanly
            with patch.object(app.reader, "read_snapshot", side_effect=RuntimeError("gpt down")):
                app._poll_once()
            self.assertFalse(app.snapshot.available)
            self.assertTrue(app.agy_snapshot.available)
            self.assertAlmostEqual(app.agy_snapshot.groups[0].primary.raw_remaining_percent, 88.0)

            # AGY fails -> GPT still updates cleanly
            gpt_snap = _make_snapshot(30.0, dt.datetime.now().timestamp() + 3600, now=dt.datetime.now().timestamp())
            app._agy_cli_last_snap = None
            app._agy_last_good_snap = None
            with patch.object(app.reader, "read_snapshot", return_value=gpt_snap), patch.object(
                app.agy_reader, "read_snapshot", return_value=AgySnapshot(available=False, error="broken")
            ):
                app._poll_once()
            self.assertTrue(app.snapshot.available)
            self.assertAlmostEqual(app.snapshot.primary.raw_remaining_percent, 70.0)
            self.assertFalse(app.agy_snapshot.available)

            # Healthy official CLI skips touching third-party plugin export patch
            app._maybe_heal_agy_export = main.QuotaReminderApp._maybe_heal_agy_export.__get__(app, main.QuotaReminderApp)
            with patch("main.threading.Thread") as mock_thread:
                app._maybe_heal_agy_export(good_cli)
                mock_thread.assert_not_called()

    def test_idle_backoff_reset_calibration_and_state_privacy(self) -> None:
        from agy_cli_reader import AgyCliResult, parse_agy_cli_usage

        with tempfile.TemporaryDirectory() as tmp:
            app = self._make_app_stub(tmp)
            app._poll_once = MagicMock()
            snap_a, _ = parse_agy_cli_usage(
                self._sample_cli_payload(gem_5h=0.50, include_sensitive=True),
                observed_ts=self.NOW,
            )
            assert snap_a is not None
            # 1st observation -> 60s; 3 unchanged (<0.5%) observations -> relax to 120s
            for _ in range(4):
                with patch("main.fetch_agy_cli_usage_result", return_value=AgyCliResult(snapshot=snap_a, elapsed_s=5.0)):
                    app._maybe_fetch_agy_cli(force=True)
                    app._handle_action(app.actions.get(timeout=3.0))
            self.assertEqual(app._agy_cli_interval, 120.0)
            # Significant change (>=0.5%) drops interval right back to 60s
            snap_b, _ = parse_agy_cli_usage(self._sample_cli_payload(gem_5h=0.48), observed_ts=self.NOW + 60)
            with patch("main.fetch_agy_cli_usage_result", return_value=AgyCliResult(snapshot=snap_b, elapsed_s=5.0)):
                app._maybe_fetch_agy_cli(force=True)
                app._handle_action(app.actions.get(timeout=3.0))
            self.assertEqual(app._agy_cli_interval, 60.0)

            # Evaluate low quota into state.json and confirm zero sensitive strings written
            eng = ReminderEngine(Path(tmp) / "state.json", low_thresholds=[20, 10])
            snap_low, _ = parse_agy_cli_usage(
                self._sample_cli_payload(gem_5h=0.15, include_sensitive=True),
                observed_ts=self.NOW,
            )
            evs = eng.evaluate_agy(snap_low, now=self.NOW)
            self.assertEqual(len(evs), 1)
            raw_state = (Path(tmp) / "state.json").read_text(encoding="utf-8")
            for leak in ("secret-user@example.com", "acct-secret-999", "ya29.secret-token-xyz"):
                self.assertNotIn(leak, raw_state)

            # Reset rollover triggers active calibration once without hammering every poll
            app2 = self._make_app_stub(tmp)
            past_cli, _ = parse_agy_cli_usage(
                self._sample_cli_payload(gem_5h=0.20, gem_5h_reset="2026-12-26T00:00:00Z"),
                observed_ts=dt.datetime.now().timestamp(),
            )
            app2._agy_cli_last_snap = past_cli
            with patch.object(app2, "_maybe_fetch_agy_cli") as mock_fetch:
                app2._poll_once()
                app2._poll_once()
                force_calls = [c for c in mock_fetch.call_args_list if c.kwargs.get("force") is True]
                self.assertEqual(len(force_calls), 1)

    def test_views_consistency_with_cli_snapshot_and_group_switching(self) -> None:
        from agy_cli_reader import parse_agy_cli_usage

        snap, _ = parse_agy_cli_usage(self._sample_cli_payload(gem_5h=0.734, p3_5h=0.412), observed_ts=self.NOW)
        assert snap is not None
        snap.plan_type = "PRO"
        gpt_snap = _make_snapshot(20.0, self.NOW + 7200, now=self.NOW)

        g_gem, _ = select_agy_group(snap, "gemini")
        g_cla, _ = select_agy_group(snap, "3p")
        self.assertEqual(g_gem.id, "gemini")
        self.assertEqual(g_cla.id, "3p")

        sections, _hint = build_taskbar_tooltip_sections(gpt_snap, snap, True, False, self.NOW, True)
        self.assertEqual(sections[1][0], "Antigravity")
        self.assertEqual(sections[1][1], "PRO")
        tip = build_tooltip(gpt_snap, False, self.NOW, agy_snapshot=snap, show_agy=True)
        self.assertIn("Gem:73.4%", tip)
        self.assertIn("Cla:41.2%", tip)


class TestQuota250(unittest.TestCase):
    def test_multiple_short_windows(self):
        from reminder_engine import limit_weekly
        now = dt.datetime(2026,12,26,10).timestamp()
        snap = _make_snapshot(50, now+14400, 40, now+28800, now=now)
        preds = {"primary": WindowPrediction("primary", 50, 3600, True, 0, 5),
                 "secondary": WindowPrediction("secondary", 15, 14400, True, 0, 5)}
        limit_weekly(preds, snap.windows, now)
        pred = preds["secondary"]
        # Active 1h, wait 3h, active 2h, wait 3h, active 1h.
        self.assertEqual(pred.seconds_to_empty, 36000)
        self.assertFalse(pred.will_exhaust_before_reset)
        self.assertEqual(pred.projected_remaining_at_reset, 15)

    def test_exhausted_short_window(self):
        from reminder_engine import limit_weekly
        now = dt.datetime(2026,12,26,10).timestamp()
        snap = _make_snapshot(100, now+7200, 95, now+3600, now=now)
        preds = {"secondary": WindowPrediction("secondary", 10, 1800, True, 0, 5)}
        limit_weekly(preds, snap.windows, now)
        self.assertEqual(preds["secondary"].seconds_to_empty, 9000)
        self.assertEqual(preds["secondary"].projected_remaining_at_reset, 5)

    def test_week_exhausted(self):
        from reminder_engine import limit_weekly
        preds = {"primary": WindowPrediction("primary", 50, 3600, True, 0, 5)}
        limit_weekly(preds, _make_snapshot(50, 14400, 100, 28800, now=0).windows, 0)
        self.assertFalse(preds)

    def test_idle_rebound_and_empty(self):
        points = [[100, 30], [400, 35], [500, 34.9]]
        self.assertIsNone(estimate_prediction_from_samples(points, 100, 500))
        self.assertIsNone(estimate_prediction_from_samples(points, 35, 500, now=4000))
        self.assertIsNone(estimate_prediction_from_samples(points, 35, 0))
        pred = estimate_prediction_from_samples(points, 34.9, 500, now=700)
        self.assertEqual(pred.burn_rate_per_hour, 30)

    def test_two_times_and_empty(self):
        from taskbar_widget import TaskbarStrip
        strip = object.__new__(TaskbarStrip)
        for used, expected in [(50, ("20m", "1h00m")), (100, ("已用完", "1h00m"))]:
            w = _make_snapshot(used, 4600, now=1000).primary
            row = strip._window_to_row_state("primary", "5h", w, 1200, 1000)
            self.assertEqual(row[5], expected)
            self.assertEqual(row[6], used != 100)
            self.assertEqual(strip._window_to_row_state("primary", "5h", w, 1200, 4600)[5], ("", "待校准"))

    def test_patch_timeout_and_second_write(self):
        import subprocess
        import restore_agy_export as mod
        original_replace = Path.replace
        def fail_second(path, target):
            if path.name == "main.mjs":
                raise PermissionError("locked")
            return original_replace(path, target)

        with tempfile.TemporaryDirectory() as tmp, patch.object(mod, "_patch_store_text", return_value=("a", True, "patched")), patch.object(mod, "_patch_main_text", return_value=("b", True, "patched")):
            directory = Path(tmp)
            paths = [directory / n for n in ("store.mjs", "main.mjs")]
            for path in paths:
                path.write_bytes(b"old\r\n")
            with patch.object(mod.shutil, "which", return_value="node"), patch.object(mod.subprocess, "run", side_effect=subprocess.TimeoutExpired("node", 10)):
                ok, msg = mod.restore_export_patch(directory)
                self.assertFalse(ok)
                self.assertIn("超时", msg)
                self.assertFalse((directory / "store.mjs.bak").exists())
            with patch.object(mod, "_node_check", return_value=(True, "ok")), patch.object(Path, "replace", fail_second):
                ok, msg = mod.restore_export_patch(directory)
                self.assertFalse(ok)
                self.assertIn("已回滚", msg)
            for path in paths:
                self.assertEqual(path.read_bytes(), b"old\r\n")


class TestGlass260(unittest.TestCase):
    def test_invalid_material_fallback(self):
        import material
        with patch.object(material, "mode", "liquid"):
            material.set_mode("unknown")
            self.assertEqual(material.mode,"classic")

    def test_bevel_and_pointer_preserve_center(self):
        import material
        img = material.bevel((424,38),0,10).copy()
        material.gleam(img,0,10,(200,1))
        self.assertEqual(img.getpixel((200,19))[3],0)
        self.assertGreater(img.getpixel((200,1))[3],0)
        self.assertEqual(img.getpixel((0,0))[3],0)

    def test_gpu_fails_soft(self):
        import material
        with patch.object(material,"_disabled",True):
            self.assertIsNone(material.opening_rim(0,0,(300,220),10,16))

    def test_glass_masks_and_frosted_rim(self):
        import material
        mask = material.rounded_mask((160, 100), 12, 16)
        self.assertEqual(mask.getpixel((0, 0)), 0)
        self.assertEqual(mask.getpixel((80, 50)), 255)
        frim = material.frosted_rim((160, 100), 12, 16)
        self.assertEqual(frim.getpixel((0, 0))[3], 0)
        self.assertEqual(frim.getpixel((80, 50))[3], 0)
        self.assertGreater(frim.getpixel((80, 12))[3], 0)
        bev = material.bevel((160, 100), 12, 16)
        self.assertEqual(bev.getpixel((0, 0))[3], 0)
        self.assertEqual(bev.getpixel((80, 50))[3], 0)
        self.assertGreater(bev.getpixel((80, 12))[3], 0)
        with patch.object(material, "sample", side_effect=OSError("no dc")):
            self.assertIsNone(material.sample_backdrop(0, 0, (160, 100), 12, 16))
        sheen = material.liquid_sheen((160, 100), 12, 16, light=True)
        self.assertEqual(sheen.getpixel((0, 0))[3], 0)
        self.assertGreater(sheen.getpixel((80, 16))[3], 0)
        tbev = material.glass_tile_bevel(120, 48, 12, light=True, hovered=False)
        self.assertEqual(tbev.size, (120, 48))
        self.assertGreater(tbev.getpixel((60, 0))[3], 0)

    def test_hover_crossing_chip_keeps_detail_and_deadline(self):
        from taskbar_widget import TaskbarStrip
        bar = object.__new__(TaskbarStrip)
        bar._glass = MagicMock(_accent=False)
        bar._tooltip = MagicMock()
        bar._show_agy = True
        bar._agy_chip_rect = (217, 2, 255, 37)
        bar._last_geom = (80, 40, 424, 38)
        bar._hover_part = None
        bar._hovered = bar._tooltip_shown = False
        bar._snapshot = bar._agy_snapshot = None
        bar._predictions = bar._agy_predictions = {}
        bar._muted = False
        bar.refresh_view = MagicMock()
        bar._on_hover(210, 16)
        deadline = bar._hover_since
        bar._on_hover(221, 16)
        self.assertEqual(bar._hover_since, deadline)
        bar._tooltip_shown = True
        for x in (230, 240, 280, 230, 208):
            bar._on_hover(x, 16)
            self.assertTrue(bar._tooltip_shown)
            bar._tooltip.follow_cursor.assert_called_with(80+x)
        bar._tooltip.hide.assert_not_called()
        bar._on_hover(None, None)
        bar._tooltip.hide.assert_called_once_with(fade_out=True)

    def test_glass_opening_has_no_inset_seam_or_corner_fill(self):
        from PIL import Image
        from glass_ui import LayeredGlassWindow
        import material

        for mode in ("liquid", "frost"):
            with self.subTest(mode=mode), patch.object(material, "mode", mode):
                win = LayeredGlassWindow("QuotaGlassOpeningRegression" + mode, "Glass test")
                try:
                    win._accent = True
                    win._base = Image.new("RGBA", (240, 100))
                    win._pad, win._radius = 8, 24
                    win._show_rim = False
                    with patch.object(material, "sample", return_value=Image.new("RGB", (240, 100), "white")):
                        win._rim = material.sample_backdrop(0, 0, (240, 100), 8, 24)
                    alpha = win._compose_frame(fade=1.0).getchannel("A")
                    self.assertEqual(alpha.getpixel((8, 8)), 0)
                    self.assertEqual(alpha.getpixel((0, 0)), 0)
                    self.assertEqual([alpha.getpixel((120, y)) for y in range(13, 20)], [255] * 7)
                    self.assertIsNone(win._compose_frame(fade=0.0).getbbox())
                finally:
                    win.destroy()

    def test_tiny_liquid_highlight(self):
        import material
        self.assertIsNone(material.liquid_sheen((18, 18), 8, 12).getbbox())

    def test_live_glass_never_holds_a_background_snapshot(self):
        from glass_ui import LayeredGlassWindow
        import material
        from PIL import Image
        win = object.__new__(LayeredGlassWindow)
        win._base = Image.new("RGBA", (160,100), (25,32,45,152))
        win._accent = win._is_card = True
        win._strip = win._hiding = win._visible = win._follow_active = False
        win.hwnd = win._x = win._y = 0
        win._slide = None
        win._pad, win._radius = 8, 12
        win._system_anim_enabled = lambda: False
        win._paint = MagicMock()
        for mode in ("liquid", "frost"):
            with patch.object(material, "mode", mode), patch.object(material, "sample") as sample:
                win.set_visible(True)
                sample.assert_not_called()
                self.assertIsNone(getattr(win, "_backdrop", None))
                win.set_visible(False)

    def test_tooltip_cursor_follow_and_animation_easing(self):
        from glass_ui import GlassTooltip, draw_shadow_rounded_rect
        import material

        tip = GlassTooltip(class_name="GPTQuotaTestTipFollow")
        try:
            tip._tip_w = 300
            tip._clamp_bounds = (10, 1000)
            self.assertEqual(tip._compute_target_x(500, 424, 300, 8, False, 600), 450)
            self.assertEqual(tip._compute_target_x(500, 424, 300, 8, False, 50), 10)
            self.assertEqual(tip._compute_target_x(500, 424, 300, 8, False, 1500), 1000)
            self.assertEqual(tip._compute_target_x(500, 424, 300, 8, True, 600), 562)

            # Ease-follow converges smoothly without overshooting
            g = tip._glass
            g._visible = True
            g._x = 100
            g._follow_cur_x = 100.0
            with patch.object(g, "_system_anim_enabled", return_value=True):
                g.set_follow_target_x(400)
                self.assertTrue(g.animating)
                for step in range(40):
                    g.animate(step * 0.016)
                self.assertEqual(g._x, 400)
                self.assertFalse(g.animating)

            # Readability floor in liquid mode keeps dense tooltip text crisp
            with patch.object(material, "mode", "liquid"), patch.object(material, "enabled", return_value=True):
                im = draw_shadow_rounded_rect(120, 60, 8, 10, (250, 252, 255, 234), (255, 255, 255, 240),
                                              shadow_alpha=46, shadow_blur=5, scale=2, min_glass_alpha=202)
                self.assertGreaterEqual(im.getpixel((120, 60))[3], 202)
                # Dark liquid glass must stay smoked-obsidian (>= 198 alpha) even at light opacity
                dark_im = draw_shadow_rounded_rect(120, 60, 8, 10, (18, 22, 32, 175), (255, 255, 255, 52),
                                                   shadow_alpha=96, shadow_blur=5, scale=2)
                self.assertGreaterEqual(dark_im.getpixel((120, 60))[3], 198)
            with patch.object(material, "mode", "frost"), patch.object(material, "enabled", return_value=True):
                dark_fr = draw_shadow_rounded_rect(120, 60, 8, 10, (18, 22, 32, 175), (255, 255, 255, 52),
                                                   shadow_alpha=96, shadow_blur=5, scale=2)
                self.assertGreaterEqual(dark_fr.getpixel((120, 60))[3], 206)
        finally:
            tip.destroy()

    def test_acceptance_requires_real_reboot(self):
        import acceptance as a
        with tempfile.TemporaryDirectory() as tmp, patch.object(a,"_state",None), patch.object(a,"_path",None), patch.object(a,"boot_session",return_value="first") as boot:
            a.arm(tmp)
            a.start(tmp, True)
            self.assertFalse(a.passed("开机直启"))
            boot.return_value = "second"
            a.start(tmp, False)
            self.assertFalse(a.passed("开机直启"))
            a.start(tmp, True)
            self.assertTrue(a.passed("开机直启"))

    def test_acceptance_requires_closed_clients_and_success(self):
        import acceptance as a
        with tempfile.TemporaryDirectory() as tmp, patch.object(a,"_state",None), patch.object(a,"_path",None), patch.object(a,"boot_session",return_value="first"), patch.object(a,"list_running_process_names") as names:
            a.arm(tmp)
            for bad in (set(), {"antigravity.exe"}, {"codex.exe"}, {"chatgpt.exe"}):
                names.return_value = bad
                self.assertFalse(a.offline("GPT"))
                a.record("GPT",True,True)
                self.assertFalse(a.passed("GPT"))
            names.return_value = {"explorer.exe"}
            a.record("AGY",False,True)
            a.record("GPT",True,False)
            self.assertFalse(a.passed("AGY"))
            self.assertFalse(a.passed("GPT"))
            for k in ("GPT","AGY"):
                a.record(k,a.offline(k),True)
                self.assertTrue(a.passed(k))


class TestReopen261(unittest.TestCase):
    def test_reopen_only_hidden(self):
        from main import restore_card
        api = MagicMock()
        api.FindWindowW.side_effect = [1,2,1,2,1,2]
        def owner(h, out):
            out._obj.value = 42
        api.GetWindowThreadProcessId.side_effect = owner
        api.IsWindowVisible.side_effect = [True, False, True]
        self.assertTrue(restore_card(api))
        api.PostMessageW.assert_not_called()
        self.assertTrue(restore_card(api))
        api.PostMessageW.assert_called_once_with(1, 273, 1001, 0)
        api.GetWindowThreadProcessId.side_effect = lambda h,p: setattr(p._obj,"value",h)
        self.assertFalse(restore_card(api))
        self.assertEqual(api.PostMessageW.call_count,1)


class TestMenu262(unittest.TestCase):
    def test_native_menu(self):
        import ctypes
        from tray import menu_items, fill_menu, user32
        from main import build_about_text, build_changelog_text
        from version import __version__
        menu = user32.CreatePopupMenu()
        try:
            actions = {}
            rows = menu_items({"material_label":"经典透明","has_secondary":True,"version":__version__})
            fill_menu(menu,rows,actions)
            self.assertEqual(user32.GetMenuItemCount(ctypes.c_void_p(menu)),len(rows))
            self.assertEqual(len(actions),len(set(actions.values())))
            for cmd in ("toggle_taskbar_bars","material:classic","theme:light","opacity:2",
                        "refresh","move_secondary","toggle_autostart","show_about",
                        "check_update","show_changelog","open_diagnostics","open_releases","exit"):
                self.assertIn(cmd,actions.values())
            self.assertFalse(any(x and x[1]=="toggle_taskbar_bars" for x in rows))
            self.assertTrue(any(x and f"v{__version__}" in x[0] for x in rows))
            about = build_about_text(None, None, patch_status="正常（含套餐字段）")
            self.assertIn(f"v{__version__}", about)
            self.assertIn("正常（含套餐字段）", about)
            self.assertIn(f"{__version__}", build_changelog_text())
        finally:
            user32.DestroyMenu(menu)

    def test_night_is_soft(self):
        from reminder_engine import limit_weekly, activity_weight
        now = dt.datetime(2026,12,26,2).timestamp()
        self.assertAlmostEqual(activity_weight(now),0.1)
        snap = _make_snapshot(50,now+7200,90,now+86400,now)
        def eta(last):
            preds = {"secondary":WindowPrediction("secondary",40,900,True,0,3,last)}
            limit_weekly(preds,snap.windows,now)
            return preds["secondary"].seconds_to_empty
        self.assertAlmostEqual(eta(None),9000)
        self.assertEqual(eta(now),900)

    def test_overlap_and_midnight(self):
        from reminder_engine import limit_weekly, weighted_time
        now = dt.datetime(2026,12,26,23).timestamp()
        snap = _make_snapshot(100,now+3*3600,80,now+4*3600,now)
        preds = {"secondary":WindowPrediction("secondary",20,3600,True,0,3)}
        limit_weekly(preds,snap.windows,now)
        self.assertAlmostEqual(preds["secondary"].projected_remaining_at_reset,18)
        self.assertFalse(preds["secondary"].will_exhaust_before_reset)
        # 23:00 last use, quiet for 3h: estimated bedtime 23:30.
        # Remaining taper area plus 10% baseline across all three hours.
        self.assertAlmostEqual(weighted_time(now,now+3*3600),3600*(0.3+0.9*1.5**2/4))

    def test_flexible_rest(self):
        from reminder_engine import activity_weight, rest_window
        midnight = dt.datetime(2026,12,26).timestamp()
        h = 3600
        late = rest_window(midnight+3*h,midnight+2*h)
        early = rest_window(midnight,midnight-2*h)
        wake = rest_window(midnight+6*h,midnight+6*h)
        self.assertLess(activity_weight(midnight+9*h,late),0.2)
        self.assertEqual(activity_weight(midnight+12*h,late),1)
        self.assertEqual(activity_weight(midnight+8*h,early),1)
        self.assertEqual(activity_weight(midnight+6*h,wake),1)
        for window in (late,early,None):
            hours = sum((1-activity_weight(midnight+(i+0.5)*900,window))/0.9 for i in range(-24,72))/4
            self.assertAlmostEqual(hours,8)
        self.assertEqual(activity_weight(midnight+33*h,late),1)

    def test_no_short_window(self):
        from reminder_engine import limit_weekly
        now = dt.datetime(2026,12,26,3).timestamp()
        snap = _make_snapshot(50,now+3600,90,now+3600,now)
        preds = {"secondary":WindowPrediction("secondary",20,1800,True,0,3)}
        limit_weekly(preds,{"secondary":snap.secondary},now)
        self.assertEqual(preds["secondary"].projected_remaining_at_reset,8)


class TestNetwork264(unittest.TestCase):
    def setUp(self):
        from network_recovery import Recovery
        self.r = Recovery()
        self.running = {"GPT":False, "AGY":False}
        self.started = {"GPT":-1,"AGY":-1}
        self.probe = MagicMock(return_value=(1,1))
        p = patch("network_recovery.local_signature",self.probe)
        p.start()
        self.addCleanup(p.stop)

    def due(self, now):
        return self.r.due(now,self.running,self.started)

    def test_no_work_when_healthy(self):
        self.assertEqual(self.due(1),[])
        self.probe.assert_not_called()

    def test_change_and_throttle(self):
        self.r.result("AGY",False,0)
        self.due(0)
        self.probe.return_value = (2,1)
        self.assertEqual(self.due(3),[])
        self.assertEqual(self.due(5),["AGY"])
        self.probe.return_value = (2,2)
        self.due(6)
        self.assertEqual(self.due(9),[])
        self.assertEqual(self.due(35),["AGY"])
        self.assertEqual(self.due(70),[])

    def test_peer_recovery_and_inflight(self):
        self.r.result("AGY",False,0)
        self.r.result("GPT",False,0)
        self.r.result("GPT",True,30)
        self.running["AGY"] = True
        self.assertEqual(self.due(33),[])
        self.running["AGY"] = False
        self.assertEqual(self.due(42),["AGY"])
        self.r.result("AGY",True,49)
        self.assertFalse(self.r.failed)

    def test_regular_request_supersedes_signal(self):
        self.r.result("GPT",False,0)
        self.due(0)
        self.probe.return_value = (2,2)
        self.due(3)
        self.started["GPT"] = 4
        self.assertEqual(self.due(6),[])
        self.assertFalse(self.r.pending)

    def test_auth_failure_preserves_backoff(self):
        self.r.result("AGY",False,0)
        self.r.result("GPT",False,0)
        self.r.result("GPT",True,30)
        self.r.result("AGY",False,31,transient=False)
        self.assertEqual(self.due(35),[])
        self.assertFalse(self.r.failed)

    def test_same_guid_requires_boot_and_startup(self):
        import acceptance as a
        with tempfile.TemporaryDirectory() as tmp, patch.object(a,"_state",None), patch.object(a,"_path",None), patch.object(a,"boot_session",return_value="same"), patch.object(a,"boot_time") as boot:
            a.arm(tmp)
            t = a._state.pop("准备时间戳")
            a.write_report()
            boot.return_value = t-600
            a.start(tmp,True)
            self.assertFalse(a.passed("开机直启"))
            boot.return_value = t+600
            a.start(tmp,False)
            self.assertFalse(a.passed("开机直启"))
            a.start(tmp,True)
            self.assertTrue(a.passed("开机直启"))


class TestPortable265(unittest.TestCase):
    def test_portable_launch_and_storage(self):
        import runtime_paths as rt
        exe = Path.cwd() / "带 空格" / "GPT-AGY-Quota.exe"
        with patch.object(rt.sys,"frozen",True,create=True), patch.object(rt.sys,"executable",str(exe)):
            self.assertEqual(rt.app_directory("ignored.py"),exe.parent)
            self.assertEqual(rt.launch_command(exe.parent,"--watch-gpt"),[str(exe),"--watch-gpt"])
            self.assertEqual(rt.child_env()["PYINSTALLER_RESET_ENVIRONMENT"],"1")

    def test_source_launch(self):
        from runtime_paths import launch_command
        self.assertEqual(launch_command(Path.cwd(),"--startup")[1:],
                         [str(Path.cwd()/"main.py"),"--startup"])

    def test_shortcut_target(self):
        import autostart, runtime_paths as rt
        exe = Path.cwd()/"app space"/"GPT-AGY-Quota.exe"
        with patch.object(rt.sys,"frozen",True,create=True), patch.object(rt.sys,"executable",str(exe)), patch.object(autostart,"_run_ps_encoded",return_value=(True,"")) as run:
            autostart._create_shortcut(Path("test.lnk"),exe.parent,Path("icon.ico"),extra_args="--startup")
            script = run.call_args.args[0]
            self.assertIn(str(exe),script)
            self.assertIn("--startup",script)
            self.assertNotIn("main.py",script)
            self.assertNotIn("pythonw.exe",script)


class TestUpdater2612(unittest.TestCase):
    def test_semver_and_newer(self):
        from updater import parse_semver, is_newer_version
        self.assertEqual(parse_semver("v2.6.12"), (2, 6, 12))
        self.assertEqual(parse_semver("2.6.9"), (2, 6, 9))
        self.assertIsNone(parse_semver("invalid"))
        self.assertTrue(is_newer_version("v2.6.10", "2.6.9"))
        self.assertTrue(is_newer_version("v2.7", "2.6.99"))
        self.assertFalse(is_newer_version("v2.6.12", "2.6.12"))
        self.assertFalse(is_newer_version("v2.6.5", "2.6.12"))

    def test_check_latest_release_states_and_url_guard(self):
        import urllib.error
        from updater import check_latest_release
        from version import RELEASES_URL

        info, has_upd, err = check_latest_release(
            "2.6.12",
            fetcher=lambda _u, _t: {
                "tag_name": "v2.6.13",
                "name": "新版本",
                "html_url": "https://evil.example/fake",
                "body": "**下载 EXE**\n- 修复问题\n程序未签名",
                "published_at": "2026-12-29T00:00:00Z",
            },
        )
        self.assertIsNone(err)
        self.assertTrue(has_upd)
        self.assertEqual(info.url, RELEASES_URL)
        self.assertEqual(info.published_at, "2026-12-29")
        self.assertEqual(info.notes, "- 修复问题")

        info2, has_upd2, err2 = check_latest_release(
            "2.6.12",
            fetcher=lambda _u, _t: {"tag_name": "v2.6.12", "html_url": RELEASES_URL},
        )
        self.assertIsNone(err2)
        self.assertFalse(has_upd2)
        self.assertEqual(info2.tag, "v2.6.12")

        def _http_403(_u, _t):
            raise urllib.error.HTTPError(_u, 403, "Forbidden", {}, None)
        info3, has_upd3, err3 = check_latest_release("2.6.12", fetcher=_http_403)
        self.assertIsNone(info3)
        self.assertFalse(has_upd3)
        self.assertIn("403", err3)

        def _timeout(_u, _t):
            raise TimeoutError("timed out")
        _, _, err4 = check_latest_release("2.6.12", fetcher=_timeout)
        self.assertIn("超时", err4)


class TestConfigGlassAndUpdate277(unittest.TestCase):
    def test_invalid_config_sections_keep_defaults_and_valid_overrides(self):
        import json
        from main import CONFIG_PATH, DEFAULT_CONFIG, load_config

        payload = {"widget": None, "agy": [], "update": False, "notion": "bad",
                   "follow_gpt": {"exit_with_gpt": True}, "muted": True}
        with patch.object(type(CONFIG_PATH), "exists", return_value=True), patch.object(
            type(CONFIG_PATH), "read_text", return_value=json.dumps(payload)
        ):
            config = load_config()
        for name in ("widget", "agy", "update", "notion"):
            self.assertEqual(config[name], DEFAULT_CONFIG[name])
        self.assertTrue(config["follow_gpt"]["exit_with_gpt"])
        self.assertTrue(config["muted"])

    def test_transparency_toggle_redraws_unchanged_views(self):
        import tkinter as tk
        import material
        from taskbar_widget import TaskbarStrip
        from widget import FloatingWidget

        root = tk.Tk()
        root.withdraw()
        def noop(*args):
            pass
        views = [TaskbarStrip(root, "primary", 285, noop, noop),
                 FloatingWidget(root, 0, 0, False, False, 0.9, noop, noop)]
        try:
            now = 1798516800.0
            for mode in ("liquid", "frost"):
                with patch.object(material, "mode", mode), patch.object(
                    material, "enabled", return_value=True
                ) as enabled:
                    for view in views:
                        enabled.return_value = True
                        view.refresh_view(None, False, now=now)
                        self.assertTrue(view._glass._accent)
                        enabled.return_value = False
                        self.assertTrue(view.refresh_view(None, False, now=now))
                        self.assertFalse(view._glass._accent)
                        self.assertFalse(view.refresh_view(None, False, now=now))
                        enabled.return_value = True
                        self.assertTrue(view.refresh_view(None, False, now=now))
                        self.assertTrue(view._glass._accent)
        finally:
            for view in views:
                view.destroy()
            root.destroy()

    def test_manual_update_check_distinguishes_local_ahead_from_equal(self):
        import json
        import main

        app = MagicMock()
        app.engine.state = {}
        for tag, expected in (("v2.7.9", "高于"), ("v2.8.0", "一致")):
            with self.subTest(tag=tag), patch.object(main, "show_info_dialog_async") as dialog:
                main.QuotaReminderApp._handle_update_check_result(app, json.dumps({
                    "manual": True, "has_update": False, "info": {"tag": tag},
                }))
                self.assertIn(expected, dialog.call_args.args[1])


class TestRefreshOnDetailsOpen(unittest.TestCase):
    def test_only_opening_details_triggers_one_refresh_per_provider(self):
        from main import QuotaReminderApp

        for mode in ("taskbar", "card", "compact"):
            for visible in (False, True):
                with self.subTest(mode=mode, visible=visible):
                    app = MagicMock()
                    app.cfg = {}
                    app._mode = mode
                    app.widget.visible = visible
                    app.taskbar.anchor_rect = None
                    app._codex_live_last_ok_mono = app._agy_cli_last_ok_mono = -1e9
                    app._refresh_on_details_open.side_effect = lambda: QuotaReminderApp._refresh_on_details_open(app)
                    QuotaReminderApp._handle_action(app, "toggle_popup")
                    if visible:
                        app._maybe_fetch_codex_live.assert_not_called()
                        app._maybe_fetch_agy_cli.assert_not_called()
                    else:
                        app._maybe_fetch_codex_live.assert_called_once_with(force=True)
                        app._maybe_fetch_agy_cli.assert_called_once_with(force=True)


    def test_recent_success_is_reused_per_provider_but_manual_refresh_bypasses_it(self):
        import main

        app = MagicMock()
        app._codex_live_last_ok_mono = 95.0
        app._agy_cli_last_ok_mono = 90.0
        with patch.object(main.time, "monotonic", return_value=100.0):
            main.QuotaReminderApp._refresh_on_details_open(app)
            app._maybe_fetch_codex_live.assert_not_called()
            app._maybe_fetch_agy_cli.assert_called_once_with(force=True)
            app._agy_cli_last_ok_mono = 100.0
            app._maybe_fetch_agy_cli.reset_mock()
            for _ in range(20):
                main.QuotaReminderApp._refresh_on_details_open(app)
            app._maybe_fetch_codex_live.assert_not_called()
            app._maybe_fetch_agy_cli.assert_not_called()
            main.QuotaReminderApp._handle_action(app, "refresh")
        app._maybe_fetch_codex_live.assert_called_once_with(force=True)
        app._maybe_fetch_agy_cli.assert_called_once_with(force=True)

    def test_codex_thread_start_failure_retries_automatically_once_due(self):
        import main

        app = main.QuotaReminderApp.__new__(main.QuotaReminderApp)
        app.cfg = {}
        app.logger = MagicMock()
        app._codex_live_running = False
        app._codex_live_retry_at = None
        app._codex_live_last_mono = -1e9
        app._codex_live_interval = 30.0
        thread = MagicMock()
        thread.start.side_effect = [RuntimeError("cannot start thread"), None]
        with patch.object(main.threading, "Thread", return_value=thread), patch.object(main.time, "monotonic") as clock:
            clock.return_value = 100.0
            app._maybe_fetch_codex_live(force=True)
            self.assertFalse(app._codex_live_running)
            self.assertEqual(app._codex_live_retry_at, 105.0)
            clock.return_value = 104.0
            app._maybe_fetch_codex_live()
            self.assertEqual(thread.start.call_count, 1)
            clock.return_value = 105.0
            app._maybe_fetch_codex_live()
            self.assertTrue(app._codex_live_running)
            self.assertIsNone(app._codex_live_retry_at)
            app._maybe_fetch_codex_live(force=True)
            app._maybe_fetch_codex_live()
        self.assertEqual(thread.start.call_count, 2)


class TestWeekly2613(unittest.TestCase):
    def test_current_short_budget_without_short_prediction(self):
        import datetime as dt
        from reminder_engine import limit_weekly

        hour = 3600
        now = dt.datetime(2026, 12, 29, 12).timestamp()
        snap = _make_snapshot(90, now + 3.2 * hour, 80, now + 2 * hour, now)
        predictions = {"secondary": WindowPrediction("secondary", 20, hour, True, 0, 3, now)}
        limit_weekly(predictions, snap.windows, now, short_samples=[[now, 90]])
        weekly = predictions["secondary"]
        self.assertFalse(weekly.will_exhaust_before_reset)
        self.assertAlmostEqual(weekly.seconds_to_empty, 4 * hour)
        self.assertEqual(weekly.projected_remaining_at_reset, 16.0)

    def test_tiny_short_remaining_stabilizes_budget(self):
        from reminder_engine import limit_weekly

        now = dt.datetime(2026, 12, 28, 11, 0).timestamp()
        short_reset = now + 2 * 3600
        cycle_start = short_reset - 5 * 3600
        # 98% used over 3.0h active => true cycle budget ~ 11020s; noisy 60s ETA * 50 would wrongly collapse to 3000s.
        short_samples = [[cycle_start + 600, 10.0], [now, 98.0]]
        snap = _make_snapshot(98.0, short_reset, 50.0, now + 24 * 3600, now=now)
        preds = {
            "primary": WindowPrediction("primary", 60.0, 60.0, True, 0.0, 2, last_change=now),
            "secondary": WindowPrediction("secondary", 5.0, 10 * 3600, True, 0.0, 5, last_change=now),
        }
        limit_weekly(preds, snap.windows, now, short_samples=short_samples)
        # 3000s budget would require >= 12 cycles (~60h); stabilized ~3h budget finishes far sooner.
        self.assertIsNotNone(preds["secondary"].seconds_to_empty)
        self.assertLess(preds["secondary"].seconds_to_empty, 24 * 3600)

    def test_forced_5h_cooldown_and_ratio_cap(self):
        from reminder_engine import estimate_weekly_per_short_ratio, limit_weekly

        t0 = dt.datetime(2026, 12, 28, 8, 12).timestamp()
        t_now = t0 + 4 * 3600
        short_reset = t0 + 5 * 3600
        week_reset = t0 + 7 * 86400
        cs = [[t0 + 300 * i, round(min(100.0, i * 4.17), 1)] for i in range(25)]
        cw = [[t0 + 300 * i, round(i * 0.695, 1)] for i in range(25)]
        ratio = estimate_weekly_per_short_ratio(cs, cw, short_reset)
        self.assertIsNotNone(ratio)
        self.assertAlmostEqual(ratio, 0.167, places=2)

        with tempfile.TemporaryDirectory() as tmp:
            eng = ReminderEngine(Path(tmp) / "state.json")
            snap = _make_snapshot(100.0, short_reset, 16.7, week_reset, now=t_now)
            snap.recent_samples = {"primary": cs, "secondary": cw}
            details = eng.get_predictions_detail(snap, now=t_now)
            wpred = details["secondary"]
            # Forced 5h wait must NOT decay weekly burn_rate down from ~8.3%/h active pace
            self.assertGreaterEqual(wpred.burn_rate_per_hour, 7.5)
            # Ratio cap forces ~5 full 5h cycles + soft rest => well over 25h wall time
            self.assertIsNotNone(wpred.seconds_to_empty)
            self.assertGreater(wpred.seconds_to_empty, 25 * 3600)

    def test_rolling_5h_window_waits_for_wake(self):
        from reminder_engine import limit_weekly

        now = dt.datetime(2026, 12, 28, 22, 0).timestamp()
        short_reset = dt.datetime(2026, 12, 29, 1, 0).timestamp()
        week_reset = dt.datetime(2026, 12, 31, 22, 0).timestamp()
        # 5h exhausted; if cycle starts ticking at 01:00 mid-sleep it would expire at 06:00,
        # whereas rolling window waits until wake (~07:30) and preserves full availability.
        snap = _make_snapshot(100.0, short_reset, 60.0, week_reset, now=now)
        short_samples = [[short_reset - 5 * 3600, 10.0], [short_reset - 3 * 3600, 100.0]]
        preds = {"secondary": WindowPrediction("secondary", 10.0, 4 * 3600, True, 0.0, 4, last_change=now - 3600)}
        limit_weekly(preds, snap.windows, now, short_samples=short_samples)
        wp = preds["secondary"]
        self.assertTrue(wp.will_exhaust_before_reset)
        self.assertIsNotNone(wp.seconds_to_empty)
        # Should finish around late morning next day (~13h-16h from 22:00), not pushed an extra 5h cycle.
        self.assertLess(wp.seconds_to_empty, 17 * 3600)

    def test_elapsed_short_reset_keeps_weekly_prediction(self):
        from reminder_engine import limit_weekly

        now = dt.datetime(2026, 12, 28, 13, 15).timestamp()
        snap = _make_snapshot(100.0, now - 60, 80.0, now + 4 * 3600, now=now)
        preds = {"secondary": WindowPrediction("secondary", 10.0, 2 * 3600, True, 0.0, 4, last_change=now - 600)}
        limit_weekly(preds, snap.windows, now)
        self.assertIn("secondary", preds)
        self.assertTrue(preds["secondary"].will_exhaust_before_reset)
        self.assertAlmostEqual(preds["secondary"].seconds_to_empty, 2 * 3600, delta=60)

    def test_infer_rest_shift_multi_night(self):
        from reminder_engine import activity_weight, infer_rest_shift

        base = dt.datetime(2026, 12, 25, 12, 0).timestamp()
        # Only 1 night => fallback 0.0
        one_night = [
            [base, 10.0],
            [base + 14 * 3600, 20.0],  # 02:00
            [base + 22 * 3600, 25.0],  # 10:00
        ]
        self.assertEqual(infer_rest_shift(one_night), 0.0)
        # 2 consecutive nights sleeping 02:00 -> 10:00 => +2.0h shift
        two_nights = one_night + [
            [base + 38 * 3600, 35.0],  # next day 02:00
            [base + 46 * 3600, 40.0],  # next day 10:00
        ]
        shift = infer_rest_shift(two_nights)
        self.assertAlmostEqual(shift, 2.0, delta=0.25)
        self.assertLess(activity_weight(dt.datetime(2026, 12, 28, 9, 0).timestamp(), default_shift=shift), 0.2)
        self.assertEqual(activity_weight(dt.datetime(2026, 12, 28, 13, 0).timestamp(), default_shift=shift), 1.0)

    def test_weekly_wobble_tolerance_and_projected_floor(self):
        from reminder_engine import limit_weekly

        # 0.7% rebound on weekly window (e.g. rounding/source jitter) keeps prediction alive
        pts = [[1000.0, 70.0], [3100.0, 73.5], [5200.0, 76.7]]
        p_wobble = estimate_prediction_from_samples(
            pts, 76.0, 24 * 3600, window_key="secondary", window_minutes=10080, now=5300.0
        )
        self.assertIsNotNone(p_wobble)
        # Real drop (> 1.0%) still invalidates prediction
        p_reset = estimate_prediction_from_samples(
            pts, 70.0, 24 * 3600, window_key="secondary", window_minutes=10080, now=5300.0
        )
        self.assertIsNone(p_reset)

        # Near-boundary non-exhausting case must not display contradictory 0.0% remaining
        now = dt.datetime(2026, 12, 28, 10, 0).timestamp()
        snap = _make_snapshot(0.0, None, 99.0, now + 3600, now=now)
        preds = {"secondary": WindowPrediction("secondary", 1.0, 3610.0, True, 0.0, 3, last_change=now)}
        limit_weekly(preds, snap.windows, now)
        self.assertFalse(preds["secondary"].will_exhaust_before_reset)
        self.assertGreaterEqual(preds["secondary"].projected_remaining_at_reset, 0.1)


class TestGradient2614(unittest.TestCase):
    def test_quota_bar_gradient_and_pill_render(self):
        from PIL import Image
        from glass_ui import composite_gradient_pill, quota_bar_gradient

        for light in (True, False):
            for pct, el, will, mut in (
                (88, False, False, False),
                (82, False, True, False),
                (55, False, False, False),
                (25, False, False, False),
                (8, False, False, False),
                (70, False, False, True),
            ):
                c0, cm, c1 = quota_bar_gradient(pct, el, will, light, mut, alpha=230)
                self.assertEqual(c0[3], 230)
                self.assertEqual(cm[3], 230)
                self.assertEqual(c1[3], 230)
                self.assertNotEqual(c0[:3], c1[:3])

        canvas = Image.new("RGBA", (220, 30), (0, 0, 0, 0))
        c0, cm, c1 = quota_bar_gradient(82, False, True, False, False, alpha=255)
        composite_gradient_pill(canvas, 10, 8, 210, 22, 82, (255, 255, 255, 40), c0, c1, color_mid=cm)
        # Middle row spans start->mid->end with many distinct RGB colors
        row_colors = {canvas.getpixel((x, 15))[:3] for x in range(18, 165)}
        self.assertGreater(len(row_colors), 20)
        # Edge percentages (None, 0, 1, 100) never raise
        for edge in (None, 0.0, 1.0, 100.0):
            edge_cv = Image.new("RGBA", (120, 20), (0, 0, 0, 0))
            composite_gradient_pill(edge_cv, 4, 4, 116, 16, edge, (0, 0, 0, 40), c0, c1, color_mid=cm)

    def test_taskbar_strip_dynamic_countdown_spacing(self):
        import tkinter as tk
        from taskbar_widget import TaskbarStrip

        root = tk.Tk()
        root.withdraw()
        try:
            now = 1_800_000_000
            strip = TaskbarStrip(root, "primary", 285, lambda *_: None, lambda *_: None)
            strip._taskbar_style = "glass"
            strip._theme = "dark"
            gpt = _make_snapshot(100.0, now + 3900, 0.1, now + 86340, now)
            gem = _make_snapshot(17.9, now + 8400, 74.4, now + 79200, now)
            strip._snapshot = gpt
            strip._agy_snapshot = AgySnapshot(
                available=True,
                observed_ts=now - 5,
                plan_type="PRO",
                groups=[AgyGroup(id="gemini", name="Gemini", short_name="Gem", windows=gem.windows)],
            )
            strip._predictions = {"secondary": WindowPrediction("secondary", 2, 45240, True, 0, 8)}
            strip._agy_predictions = {
                "gemini": {
                    "primary": WindowPrediction("primary", 22, 13300, True, 0, 10),
                    "secondary": WindowPrediction("secondary", 4.2, 23000, True, 0, 10),
                }
            }
            im = strip.render_image(gpt, False, now, 848, 76, 96)
            self.assertEqual(im.size, (848, 76))
            strip.destroy()
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()

