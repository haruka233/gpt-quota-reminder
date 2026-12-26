from __future__ import annotations

__version__ = "2.6.4"
import os
import re

APP_NAME = "GPT/AGY额度"
APP_USER_MODEL_ID = "QuotaReminder.Desktop"
GUI_MUTEX_NAME = "Local\\GPTQuotaReminder_SingleInstance_v1"
WATCHER_MUTEX_NAME = "Local\\GPTQuotaReminder_Watcher_v1"
SHORTCUT_NAME = "GPT-AGY额度.lnk"
WATCHER_SHORTCUT_NAME = "GPT-AGY额度（跟随GPT启动）.lnk"
CODEX_LAUNCH_URI = "codex://"
ANTIGRAVITY_LAUNCH_URI = "antigravity://"
NOTION_HANDOFF_PAGE_ID = os.getenv("NOTION_HANDOFF_PAGE_ID", "").strip().replace("-", "")
if not re.fullmatch(r"[a-fA-F0-9]{32}", NOTION_HANDOFF_PAGE_ID):
    NOTION_HANDOFF_PAGE_ID = ""
NOTION_HANDOFF_URL = "https://www.notion.so/" + NOTION_HANDOFF_PAGE_ID
