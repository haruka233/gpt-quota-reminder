from __future__ import annotations

import base64
import html
import os
import subprocess
import threading
from pathlib import Path
from typing import Callable, Sequence

from version import APP_USER_MODEL_ID, SHORTCUT_NAME

FALLBACK_AUMID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"


def _sound_uri(level: str) -> str:
    if level == "critical":
        return "ms-winsoundevent:Notification.Reminder"
    if level == "warning":
        return "ms-winsoundevent:Notification.IM"
    return "ms-winsoundevent:Notification.Default"


def _decode_bytes(data: bytes | None) -> str:
    if not data:
        return ""
    for enc in ("utf-8", "gbk", "mbcs"):
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", errors="replace")


def _build_toast_ps(
    title: str,
    message: str,
    level: str,
    sound_enabled: bool,
    icon_path: Path | None,
    aumid: str,
    actions: Sequence[tuple[str, str]] | None = None,
) -> str:
    esc_title = html.escape(title)
    esc_msg = html.escape(message)
    audio_xml = (
        f'<audio src="{_sound_uri(level)}" />'
        if sound_enabled
        else '<audio silent="true" />'
    )
    image_xml = ""
    if icon_path and icon_path.exists():
        uri = icon_path.resolve().as_uri()
        image_xml = f'<image placement="appLogoOverride" hint-crop="circle" src="{html.escape(uri)}" />'

    actions_xml = ""
    if actions:
        items = []
        for label, uri in actions:
            if label and uri:
                items.append(
                    f"<action content='{html.escape(label, quote=True)}' "
                    f"activationType='protocol' "
                    f"arguments='{html.escape(uri, quote=True)}' />"
                )
        if items:
            actions_xml = f"<actions>{''.join(items)}</actions>"

    toast_xml = (
        f"<toast>"
        f"<visual><binding template='ToastGeneric'>"
        f"{image_xml}"
        f"<text>{esc_title}</text>"
        f"<text>{esc_msg}</text>"
        f"</binding></visual>"
        f"{actions_xml}"
        f"{audio_xml}"
        f"</toast>"
    )
    ps_xml = toast_xml.replace("'", "''")
    ps_aumid = aumid.replace("'", "''")
    return (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null; "
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null; "
        "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument; "
        f"$xml.LoadXml('{ps_xml}'); "
        "$toast = New-Object Windows.UI.Notifications.ToastNotification $xml; "
        f"$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{ps_aumid}'); "
        "$notifier.Show($toast);"
    )


def _has_registered_shortcut() -> bool:
    start_menu = Path(os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs"))
    return (start_menu / SHORTCUT_NAME).exists()


def send_toast_sync(
    title: str,
    message: str,
    level: str = "info",
    sound_enabled: bool = True,
    icon_path: Path | None = None,
    actions: Sequence[tuple[str, str]] | None = None,
    timeout: float = 10.0,
) -> tuple[bool, str]:
    aumid = APP_USER_MODEL_ID if _has_registered_shortcut() else FALLBACK_AUMID
    script = _build_toast_ps(title, message, level, sound_enabled, icon_path, aumid, actions=actions)
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-WindowStyle",
                "Hidden",
                "-ExecutionPolicy",
                "Bypass",
                "-EncodedCommand",
                encoded,
            ],
            capture_output=True,
            timeout=timeout,
            creationflags=creationflags,
        )
        if proc.returncode == 0:
            return True, f"toast sent via {aumid}"
        err1 = _decode_bytes(proc.stderr).strip() or _decode_bytes(proc.stdout).strip()
        if aumid != FALLBACK_AUMID:
            script2 = _build_toast_ps(title, message, level, sound_enabled, icon_path, FALLBACK_AUMID, actions=actions)
            enc2 = base64.b64encode(script2.encode("utf-16-le")).decode("ascii")
            proc2 = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-WindowStyle",
                    "Hidden",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-EncodedCommand",
                    enc2,
                ],
                capture_output=True,
                timeout=timeout,
                creationflags=creationflags,
            )
            if proc2.returncode == 0:
                return True, "toast sent via fallback AUMID"
            err2 = _decode_bytes(proc2.stderr).strip() or _decode_bytes(proc2.stdout).strip()
            return False, err2 or err1
        return False, err1
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def send_toast_async(
    title: str,
    message: str,
    level: str = "info",
    sound_enabled: bool = True,
    icon_path: Path | None = None,
    actions: Sequence[tuple[str, str]] | None = None,
    on_done: Callable[[bool, str], None] | None = None,
) -> None:
    def _worker() -> None:
        ok, detail = send_toast_sync(title, message, level, sound_enabled, icon_path, actions=actions)
        if on_done is not None:
            try:
                on_done(ok, detail)
            except Exception:
                pass

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
