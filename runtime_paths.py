"""Resolve writable files and detached launches for source and portable builds."""
import os
import sys
from pathlib import Path


def portable():
    return bool(getattr(sys, "frozen", False))


def app_directory(source_file):
    return Path(sys.executable if portable() else source_file).resolve().parent


def launch_command(app_dir, *args):
    exe = Path(sys.executable)
    if portable():
        return [str(exe), *args]
    pyw = exe.with_name("pythonw.exe")
    return [str(pyw if pyw.is_file() else exe), str((app_dir / "main.py").resolve()), *args]


def child_env():
    env = os.environ.copy()
    if portable():
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env
