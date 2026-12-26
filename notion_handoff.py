from __future__ import annotations

import datetime as dt
import os
from pathlib import Path

import requests

from codex_reader import QuotaSnapshot, format_reset_time
from version import NOTION_HANDOFF_PAGE_ID, NOTION_HANDOFF_URL


NOTION_API_VERSION = "2022-06-28"


def resolve_notion_token(config_token: str | None = None) -> str:
    env_tok = os.environ.get("NOTION_TOKEN") or os.environ.get("NOTION_API_KEY") or ""
    if env_tok.strip():
        return env_tok.strip()
    return (config_token or "").strip()


def format_handoff_line(snapshot: QuotaSnapshot | None, reason: str, now: float | None = None) -> str:
    ts_now = now if now is not None else dt.datetime.now().timestamp()
    local_tz = dt.datetime.now().astimezone().tzinfo
    stamp = dt.datetime.fromtimestamp(ts_now, tz=local_tz).strftime("%Y-%m-%d %H:%M")
    if snapshot is None or not snapshot.available:
        return f"[{stamp}] ChatGPT/Codex额度切换提示（{reason}）：当前未读取到窗口数据，请切回 Antigravity 继续。"
    parts: list[str] = []
    for w in (snapshot.primary, snapshot.secondary):
        if w is None:
            continue
        reset_elapsed = bool(w.resets_at is not None and ts_now >= w.resets_at)
        if reset_elapsed:
            parts.append(f"{w.short_label}预计已重置")
        else:
            pct = f"{int(w.raw_remaining_percent)}%" if abs(w.raw_remaining_percent - round(w.raw_remaining_percent)) < 0.05 else f"{w.raw_remaining_percent:.1f}%"
            parts.append(f"{w.short_label}剩{pct}（{format_reset_time(w.resets_at, ts_now)}重置）")
    summary = " / ".join(parts)
    return f"[{stamp}] ChatGPT/Codex额度切换提示（{reason}）：{summary}，建议切回 Antigravity 接力。"


def append_local_handoff(log_path: Path, line: str) -> Path:
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if not log_path.exists():
        header = (
            "# ChatGPT/Codex → Antigravity 额度切换记录\n\n"
            f"- Notion 交接页：{NOTION_HANDOFF_URL}\n"
            "- 说明：在 `config.json` 的 `notion.token` 或环境变量 `NOTION_TOKEN` 填入 Notion 内部集成密钥后，以下记录将自动同步追加到 Notion 页面。\n\n"
        )
        log_path.write_text(header, encoding="utf-8")
    with log_path.open("a", encoding="utf-8") as f:
        f.write(f"- {line}\n")
    return log_path


def append_to_notion_page(
    page_id: str,
    token: str,
    line: str,
    timeout: float = 10.0,
) -> tuple[bool, str]:
    pid = (page_id or NOTION_HANDOFF_PAGE_ID).replace("-", "").strip()
    if not pid or not token.strip():
        return False, "missing page_id or notion token"
    url = f"https://api.notion.com/v1/blocks/{pid}/children"
    headers = {
        "Authorization": f"Bearer {token.strip()}",
        "Notion-Version": NOTION_API_VERSION,
        "Content-Type": "application/json",
    }
    payload = {
        "children": [
            {
                "object": "block",
                "type": "callout",
                "callout": {
                    "icon": {"type": "emoji", "emoji": "🔁"},
                    "rich_text": [{"type": "text", "text": {"content": line}}],
                },
            }
        ]
    }
    try:
        resp = requests.patch(url, headers=headers, json=payload, timeout=timeout)
        if 200 <= resp.status_code < 300:
            return True, f"notion appended (HTTP {resp.status_code})"
        return False, f"notion HTTP {resp.status_code}"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def record_handoff(
    local_path: Path,
    snapshot: QuotaSnapshot | None,
    reason: str,
    notion_page_id: str = NOTION_HANDOFF_PAGE_ID,
    notion_token: str | None = None,
    now: float | None = None,
) -> tuple[bool, str]:
    line = format_handoff_line(snapshot, reason, now=now)
    append_local_handoff(local_path, line)
    token = resolve_notion_token(notion_token)
    if not token:
        return False, f"已写入本地 {local_path.name}（未配置 NOTION_TOKEN，未直写 Notion API）"
    return append_to_notion_page(notion_page_id, token, line)
