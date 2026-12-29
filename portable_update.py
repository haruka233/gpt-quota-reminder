"""Stage and supervise updates to the Windows portable executable."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import uuid

from runtime_paths import child_env
from updater import is_newer_version
from version import REPO_URL

EXE_NAME = "GPT-AGY-Quota.exe"
CHECKSUM_NAME = "SHA256SUMS.txt"
UPDATE_DIR = ".portable-update"
UPDATE_MUTEX_SUFFIX = "_portable_update"
USER_STATE_FILES = (Path("config.json"), Path("data/state.json"))
TAG_PATTERN = re.compile(r"v\d+\.\d+\.\d+")
CHECKSUM_PATTERN = re.compile(r"([a-fA-F0-9]{64})[ \t]+\*?GPT-AGY-Quota\.exe[ \t]*")
DOWNLOAD_HOSTS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}


class ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlsplit(newurl)
        if parsed.scheme != "https" or parsed.netloc not in DOWNLOAD_HOSTS:
            raise ValueError("更新下载跳转到非预期地址")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download_asset(url: str, path: Path, size_limit: int) -> None:
    opener = build_opener(ReleaseRedirect())
    deadline = time.monotonic() + 300
    received = 0
    with opener.open(Request(url, headers={"User-Agent": "GPT-AGY-Quota"}), timeout=20) as response:
        with path.open("wb") as output:
            while chunk := response.read(128 * 1024):
                received += len(chunk)
                if received > size_limit or time.monotonic() > deadline:
                    raise ValueError("更新文件过大或下载超时")
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())


def verify_executable(path: Path, expected_hash: str) -> None:
    with path.open("rb") as binary:
        if binary.read(2) != b"MZ":
            raise ValueError("更新文件不是 Windows EXE")
        binary.seek(0)
        actual = hashlib.file_digest(binary, "sha256").hexdigest()
    if actual != expected_hash:
        raise ValueError("更新 EXE 的 SHA-256 校验失败")


def stage_release(folder: Path, tag: str, current: str, download=download_asset) -> str:
    if not TAG_PATTERN.fullmatch(tag) or not is_newer_version(tag, current):
        raise ValueError("更新版本号无效或不高于当前版本")
    folder.mkdir(exist_ok=True)
    base_url = f"{REPO_URL}/releases/download/{tag}"
    checksum_path = folder / CHECKSUM_NAME
    payload = folder / "download.exe"
    try:
        download(f"{base_url}/{CHECKSUM_NAME}", checksum_path, 64 * 1024)
        matches = [match for line in checksum_path.read_text(encoding="utf-8-sig").splitlines()
                   if (match := CHECKSUM_PATTERN.fullmatch(line))]
        if len(matches) != 1:
            raise ValueError("找不到唯一的 EXE SHA-256 校验值")
        expected_hash = matches[0][1].lower()
        download(f"{base_url}/{EXE_NAME}", payload, 256 * 1024 * 1024)
        verify_executable(payload, expected_hash)
        return expected_hash
    except Exception:
        payload.unlink(missing_ok=True)
        raise


def write_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def start_helper(exe: Path, tag: str, expected_hash: str) -> tuple[subprocess.Popen, str]:
    folder = exe.parent / UPDATE_DIR
    token = uuid.uuid4().hex
    helper = folder / "apply.exe"
    shutil.copyfile(exe, helper)
    write_json(folder / "request.json", {
        "token": token, "tag": tag, "sha256": expected_hash, "exe": exe.name,
    })
    return launch(helper, "--apply-portable-update", token), token


def launch(exe: Path, *args: str) -> subprocess.Popen:
    return subprocess.Popen([str(exe), *args], cwd=exe.parent, env=child_env(),
                            creationflags=subprocess.CREATE_NO_WINDOW)


def stop_candidate(process: subprocess.Popen) -> None:
    if process.poll() is None:
        subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32" / "taskkill.exe"),
                        "/PID", str(process.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=subprocess.CREATE_NO_WINDOW, timeout=12)
        process.wait(timeout=8)


def wait_for(predicate, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.2)
    return False


def replace_file(source: Path, target: Path) -> None:
    def replace():
        try:
            os.replace(source, target)
        except PermissionError:
            return False
        return True

    if not wait_for(replace, 10):
        raise PermissionError(f"程序文件被占用：{target.name}")


def backup_installation(exe: Path, backup: Path) -> None:
    backup.mkdir()
    shutil.copyfile(exe, backup / "previous.exe")
    present = []
    for relative in USER_STATE_FILES:
        source = exe.parent / relative
        try:
            source_file = source.open("rb")
        except FileNotFoundError:
            continue
        saved = backup / relative
        with source_file:
            saved.parent.mkdir(parents=True, exist_ok=True)
            with saved.open("wb") as saved_file:
                shutil.copyfileobj(source_file, saved_file)
        present.append(relative.as_posix())
    write_json(backup / "state-files.json", {"present": present})


def restore_installation(exe: Path, backup: Path) -> None:
    present = read_json(backup / "state-files.json").get("present")
    allowed = {path.as_posix() for path in USER_STATE_FILES}
    if (not isinstance(present, list) or any(not isinstance(name, str) or name not in allowed for name in present)
            or not (backup / "previous.exe").is_file()
            or any(not (backup / name).is_file() for name in present)):
        raise OSError("更新备份不完整")
    restore = backup / "restore"
    restore.mkdir(exist_ok=True)
    for relative in USER_STATE_FILES:
        saved, target = backup / relative, exe.parent / relative
        if relative.as_posix() in present:
            staged = restore / relative
            staged.parent.mkdir(parents=True, exist_ok=True)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(saved, staged)
            replace_file(staged, target)
        else:
            # A failed first launch may create files that did not previously exist.
            target.unlink(missing_ok=True)
    staged_exe = restore / "previous.exe"
    shutil.copyfile(backup / "previous.exe", staged_exe)
    replace_file(staged_exe, exe)


def apply_staged_update(folder: Path, token: str, current: str, gui_running) -> tuple[Path, bool]:
    """Run inside the detached copy. Return target and whether the old GUI must restart."""
    request = read_json(folder / "request.json")
    name, tag, digest = (request.get(key, "") for key in ("exe", "tag", "sha256"))
    if (request.get("token") != token or not re.fullmatch(r"[a-f0-9]{32}", token)
            or not isinstance(name, str) or Path(name).name != name or not name.lower().endswith(".exe")
            or not isinstance(tag, str) or not TAG_PATTERN.fullmatch(tag) or not is_newer_version(tag, current)
            or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)):
        raise ValueError("更新交接无效")
    target = folder.parent / name
    payload = folder / "download.exe"
    backup = folder / f"backup-{token}"
    ready = folder / "ready.json"
    health = folder / "health.json"
    result = folder / "result.json"
    verify_executable(payload, digest)
    if not target.is_file():
        raise FileNotFoundError(target)
    health.unlink(missing_ok=True)
    # Acknowledge before the old GUI exits. No executable is replaced while it owns the mutex.
    write_json(ready, {"token": token})
    if not wait_for(lambda: not gui_running(), 25):
        write_json(result, {"tag": tag, "status": "failed", "detail": "旧版未退出"})
        return target, False

    candidate = None
    replaced = False
    try:
        backup_installation(target, backup)
        replace_file(payload, target)
        replaced = True
        candidate = launch(target, "--portable-update-health", token, tag)
        def candidate_finished():
            return candidate.poll() is not None or read_json(health).get("token") == token
        if (not wait_for(candidate_finished, 45) or candidate.poll() is not None
                or read_json(health).get("token") != token):
            raise RuntimeError("新版未通过启动检查")
    except Exception as exc:
        try:
            if replaced:
                if candidate is not None:
                    stop_candidate(candidate)
                restore_installation(target, backup)
        except Exception:
            write_json(result, {"tag": tag, "status": "rollback_failed", "detail": backup.name})
            raise
        write_json(result, {"tag": tag, "status": "rolled_back" if replaced else "failed", "detail": str(exc)})
        return target, True
    write_json(result, {"tag": tag, "status": "installed"})
    return target, False
