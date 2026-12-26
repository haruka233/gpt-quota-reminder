from __future__ import annotations

import base64
import os
import subprocess
import sys
from pathlib import Path

from version import APP_NAME, APP_USER_MODEL_ID, SHORTCUT_NAME, WATCHER_SHORTCUT_NAME, __version__


def start_menu_shortcut_path() -> Path:
    return Path(os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs")) / SHORTCUT_NAME


def startup_shortcut_path() -> Path:
    return Path(os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup")) / SHORTCUT_NAME


def watcher_startup_shortcut_path() -> Path:
    return Path(os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup")) / WATCHER_SHORTCUT_NAME


def _pythonw_path() -> Path:
    exe = Path(sys.executable)
    pw = exe.with_name("pythonw.exe")
    return pw if pw.exists() else exe


def _decode_bytes(data: bytes | None) -> str:
    if not data:
        return ""
    for enc in ("utf-8", "gbk", "mbcs"):
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", errors="replace")


def _run_ps_encoded(script: str, timeout: float = 15.0) -> tuple[bool, str]:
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
        msg = _decode_bytes(proc.stderr).strip() or _decode_bytes(proc.stdout).strip()
        return proc.returncode == 0, msg
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def _create_shortcut(
    lnk_path: Path,
    app_dir: Path,
    icon_path: Path,
    aumid: str | None = None,
    extra_args: str = "",
    description: str | None = None,
) -> tuple[bool, str]:
    pyw = _pythonw_path()
    main_py = (app_dir / "main.py").resolve()
    lnk_s = str(lnk_path).replace("'", "''")
    target_s = str(pyw).replace("'", "''")
    full_args = f'"{main_py}"' + (f" {extra_args.strip()}" if extra_args.strip() else "")
    args_s = full_args.replace("'", "''")
    cwd_s = str(app_dir.resolve()).replace("'", "''")
    icon_s = str(icon_path.resolve()).replace("'", "''")
    desc_s = (description or f"{APP_NAME} v{__version__}").replace("'", "''")

    ps = (
        f"$dir = Split-Path -Parent '{lnk_s}'; "
        "if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }; "
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut('{lnk_s}'); "
        f"$sc.TargetPath = '{target_s}'; "
        f"$sc.Arguments = '{args_s}'; "
        f"$sc.WorkingDirectory = '{cwd_s}'; "
        f"$sc.IconLocation = '{icon_s},0'; "
        f"$sc.Description = '{desc_s}'; "
        "$sc.Save();"
    )
    ok, err = _run_ps_encoded(ps)
    if not ok:
        return False, err

    if aumid:
        # Attempt to stamp System.AppUserModel.ID so Windows 11 Toast shows our friendly app name.
        aumid_s = aumid.replace('"', '""')
        lnk_cs = str(lnk_path).replace('"', '""')
        stamp_ps = rf'''
$code = @"
using System;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;

public static class ShortcutAumid {{
    [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
    class ShellLink {{}}

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")]
    interface IPropertyStore {{
        int GetCount(out uint cProps);
        int GetAt(uint iProp, out PROPERTYKEY pkey);
        int GetValue(ref PROPERTYKEY key, out PROPVARIANT pv);
        int SetValue(ref PROPERTYKEY key, ref PROPVARIANT pv);
        int Commit();
    }}

    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    struct PROPERTYKEY {{
        public Guid fmtid;
        public uint pid;
    }}

    [StructLayout(LayoutKind.Explicit)]
    struct PROPVARIANT {{
        [FieldOffset(0)] public ushort vt;
        [FieldOffset(8)] public IntPtr pwszVal;
    }}

    [DllImport("ole32.dll")]
    static extern int PropVariantClear(ref PROPVARIANT pvar);

    public static void Set(string lnkPath, string appId) {{
        var link = new ShellLink();
        var file = (IPersistFile)link;
        file.Load(lnkPath, 2); // STGM_READWRITE
        var store = (IPropertyStore)link;
        var key = new PROPERTYKEY {{
            fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"),
            pid = 5
        }};
        var pv = new PROPVARIANT {{
            vt = 31, // VT_LPWSTR
            pwszVal = Marshal.StringToCoTaskMemUni(appId)
        }};
        try {{
            Marshal.ThrowExceptionForHR(store.SetValue(ref key, ref pv));
            Marshal.ThrowExceptionForHR(store.Commit());
            file.Save(lnkPath, true);
        }} finally {{
            PropVariantClear(ref pv);
        }}
    }}
}}
"@
Add-Type -TypeDefinition $code -Language CSharp
[ShortcutAumid]::Set("{lnk_cs}", "{aumid_s}")
'''
        stamp_ok, stamp_err = _run_ps_encoded(stamp_ps, timeout=20.0)
        if not stamp_ok:
            return True, f"shortcut created (AUMID stamp skipped: {stamp_err})"
    return True, f"created {lnk_path}"


def is_autostart_enabled() -> bool:
    return startup_shortcut_path().exists()


def is_follow_gpt_enabled() -> bool:
    return watcher_startup_shortcut_path().exists()


LEGACY_SHORTCUT_NAMES = (
    "GPT Codex 额度提醒.lnk",
    "GPT Codex 额度提醒（跟随GPT启动）.lnk",
    "ChatGPT-Codex额度.lnk",
    "ChatGPT-Codex额度（跟随GPT启动）.lnk",
)


def _remove_legacy_shortcuts(folder: Path) -> None:
    for old_name in LEGACY_SHORTCUT_NAMES:
        old_path = folder / old_name
        if old_path.exists():
            try:
                old_path.unlink()
            except OSError:
                pass


def install_start_menu_shortcut(app_dir: Path, icon_path: Path) -> tuple[bool, str]:
    _remove_legacy_shortcuts(start_menu_shortcut_path().parent)
    return _create_shortcut(
        start_menu_shortcut_path(),
        app_dir,
        icon_path,
        aumid=APP_USER_MODEL_ID,
        description=f"{APP_NAME} v{__version__}",
    )


def install_autostart(app_dir: Path, icon_path: Path) -> tuple[bool, str]:
    _remove_legacy_shortcuts(startup_shortcut_path().parent)
    ok1, msg1 = install_start_menu_shortcut(app_dir, icon_path)
    ok2, msg2 = _create_shortcut(
        startup_shortcut_path(),
        app_dir,
        icon_path,
        aumid=APP_USER_MODEL_ID,
        extra_args="--startup",
        description=f"{APP_NAME} v{__version__}（开机启动）",
    )
    return (ok1 and ok2), f"start_menu={ok1} ({msg1}); startup={ok2} ({msg2})"


def uninstall_autostart() -> tuple[bool, str]:
    removed = []
    p = startup_shortcut_path()
    if p.exists():
        p.unlink()
        removed.append(str(p))
    return True, f"removed={removed}" if removed else "already disabled"


def install_follow_gpt(app_dir: Path, icon_path: Path) -> tuple[bool, str]:
    # Replace direct-boot startup shortcut if present so the two modes don't conflict.
    uninstall_autostart()
    _remove_legacy_shortcuts(watcher_startup_shortcut_path().parent)
    ok1, msg1 = install_start_menu_shortcut(app_dir, icon_path)
    ok2, msg2 = _create_shortcut(
        watcher_startup_shortcut_path(),
        app_dir,
        icon_path,
        aumid=APP_USER_MODEL_ID,
        extra_args="--watch-gpt",
        description=f"{APP_NAME} v{__version__}（跟随 GPT/Codex 启动）",
    )
    return (ok1 and ok2), f"start_menu={ok1} ({msg1}); watcher_startup={ok2} ({msg2})"


def uninstall_follow_gpt() -> tuple[bool, str]:
    removed = []
    p = watcher_startup_shortcut_path()
    if p.exists():
        p.unlink()
        removed.append(str(p))
    return True, f"removed={removed}" if removed else "already disabled"
