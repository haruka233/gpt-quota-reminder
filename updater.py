"""Lightweight GitHub Release update checker (metadata-only, never downloads or overwrites binaries)."""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any, Callable
import urllib.error
import urllib.request

from version import RELEASES_URL, REPO_URL, __version__

RELEASES_API_URL = "https://api.github.com/repos/haruka233/gpt-quota-reminder/releases/latest"
_SAFE_URL_PREFIX = REPO_URL.rstrip("/") + "/"
_SEMVER_RE = re.compile(r"^\s*v?(\d+(?:\.\d+)*)")


@dataclass(frozen=True)
class ReleaseInfo:
    tag: str
    version: str
    name: str
    url: str
    notes: str
    published_at: str


def parse_semver(raw: str | None) -> tuple[int, ...] | None:
    if not isinstance(raw, str):
        return None
    m = _SEMVER_RE.match(raw)
    if not m:
        return None
    try:
        return tuple(int(part) for part in m.group(1).split("."))
    except ValueError:
        return None


def is_newer_version(latest: str | None, current: str | None) -> bool:
    a = parse_semver(latest)
    b = parse_semver(current)
    if not a or not b:
        return False
    width = max(len(a), len(b))
    pa = a + (0,) * (width - len(a))
    pb = b + (0,) * (width - len(b))
    return pa > pb


def _summarize_notes(raw_body: str | None, max_lines: int = 6, max_chars: int = 360) -> str:
    if not isinstance(raw_body, str) or not raw_body.strip():
        return "暂无更新说明。"
    lines: list[str] = []
    for ln in raw_body.splitlines():
        s = ln.strip()
        if not s:
            continue
        if s.startswith("程序未签名") or s.startswith("**下载"):
            continue
        lines.append(s)
        if len(lines) >= max_lines:
            break
    text = "\n".join(lines) if lines else raw_body.strip()
    if len(text) > max_chars:
        text = text[: max_chars - 1].rstrip() + "…"
    return text


def _safe_release_url(raw_url: Any) -> str:
    if isinstance(raw_url, str) and raw_url.startswith(_SAFE_URL_PREFIX):
        return raw_url
    return RELEASES_URL


def _default_fetcher(url: str, timeout: float) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"GPT-AGY-Quota/{__version__}",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=max(2.0, float(timeout))) as resp:
        data = resp.read().decode("utf-8", errors="replace")
    parsed = json.loads(data)
    if not isinstance(parsed, dict):
        raise ValueError("unexpected payload type")
    return parsed


def check_latest_release(
    current_version: str = __version__,
    timeout: float = 8.0,
    fetcher: Callable[[str, float], dict[str, Any]] | None = None,
) -> tuple[ReleaseInfo | None, bool, str | None]:
    """Return (release_info, has_update, error_message). Never modifies local files."""
    fn = fetcher or _default_fetcher
    try:
        payload = fn(RELEASES_API_URL, timeout)
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            return None, False, "GitHub API 访问受限（HTTP 403），稍后再试或直接打开发布页"
        return None, False, f"检查更新失败（HTTP {exc.code}）"
    except TimeoutError:
        return None, False, "连接 GitHub 超时，请稍后再试"
    except urllib.error.URLError as exc:
        reason = str(exc.reason)
        if "timed out" in reason.lower():
            return None, False, "连接 GitHub 超时，请稍后再试"
        return None, False, "暂时无法连接 GitHub，请检查网络或代理"
    except json.JSONDecodeError:
        return None, False, "GitHub 返回格式异常"
    except Exception:
        return None, False, "检查更新时发生异常"

    tag = str(payload.get("tag_name") or "").strip()
    if not tag or parse_semver(tag) is None:
        return None, False, "未获取到有效的远端版本号"
    ver = tag.lstrip("vV")
    info = ReleaseInfo(
        tag=tag,
        version=ver,
        name=str(payload.get("name") or f"GPT / AGY 额度提醒 {tag}").strip(),
        url=_safe_release_url(payload.get("html_url")),
        notes=_summarize_notes(payload.get("body")),
        published_at=str(payload.get("published_at") or "")[:10],
    )
    has_update = is_newer_version(ver, current_version)
    return info, has_update, None
