"""手动触发、单向只读拉取 GitHub Releases updates.json 与轻量升级包下载校验。

严格遵守红线：
- 软件启动、校对、转换、激活均绝不联网；
- 仅在用户主动点击「手动检查更新」或「立即升级」时，由后端发起只读请求；
- 不附带任何本机信息、文档内容或激活码。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from ..activation.hash_verifier import RELEASES_REPO_URL
from ..storage.config_manager import APP_VERSION

DEFAULT_RELEASES_PAGE_URL = f"{RELEASES_REPO_URL.rstrip('/')}/releases/latest"
DEFAULT_UPDATES_URL = f"{DEFAULT_RELEASES_PAGE_URL}/download/updates.json"
ALLOWED_PATCH_PREFIX = f"{RELEASES_REPO_URL.rstrip('/')}/releases/download/"
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_SAFE_VER_RE = re.compile(r"^[0-9A-Za-z._-]+$")


def _is_safe_https_url(url: Any) -> bool:
    return isinstance(url, str) and url.strip().startswith("https://")


def is_valid_sha256(digest: Any) -> bool:
    return isinstance(digest, str) and bool(_SHA256_RE.match(digest.strip()))


def is_allowed_patch_url(url: Any) -> bool:
    if not isinstance(url, str):
        return False
    u = url.strip()
    if not u or "?" in u or "#" in u or not u.lower().endswith(".exe"):
        return False
    if u.startswith(ALLOWED_PATCH_PREFIX):
        return True
    if u.startswith("http://127.0.0.1:") or u.startswith("http://127.0.0.1/"):
        return True
    return False


def get_update_temp_root() -> Path:
    return Path(tempfile.gettempdir()) / "SpellCheckerApp_update"


def _parse_version_tuple(version_str: str) -> Tuple[int, ...]:
    cleaned = version_str.strip().lstrip("vV")
    parts = []
    for seg in cleaned.split("."):
        try:
            parts.append(int(seg))
        except ValueError:
            parts.append(0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def verify_sha256(file_path: Path, expected_sha256: str) -> bool:
    h = hashlib.sha256()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower() == expected_sha256.strip().lower()


def check_for_update(custom_url: Optional[str] = None, timeout_sec: float = 8.0) -> Dict[str, Any]:
    env_url = os.environ.get("APP_UPDATES_URL", "").strip()
    url = (custom_url or env_url or DEFAULT_UPDATES_URL).strip()
    if "<owner>" in url or "<repo>" in url:
        return {
            "has_app_update": False,
            "current_version": APP_VERSION,
            "app_info": None,
            "message": "尚未配置正式 GitHub 仓库地址（当前为占位符）",
        }
    if not (url.startswith("https://") or url.startswith("http://127.0.0.1")):
        return {
            "has_app_update": False,
            "current_version": APP_VERSION,
            "app_info": None,
            "message": "仅允许通过 HTTPS 检查更新索引",
        }

    req = urllib.request.Request(url, method="GET", headers={"User-Agent": "SpellCheckerApp-Updater/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        return {
            "has_app_update": False,
            "current_version": APP_VERSION,
            "app_info": None,
            "message": f"无法读取更新索引：{exc}",
        }

    app_info = data.get("app") if isinstance(data, dict) else None
    if not isinstance(app_info, dict) or not app_info.get("version"):
        return {
            "has_app_update": False,
            "current_version": APP_VERSION,
            "app_info": None,
            "message": "更新索引格式无效",
        }

    remote_ver = str(app_info["version"]).strip()
    display_ver = remote_ver.lstrip("vV")
    has_update = _parse_version_tuple(remote_ver) > _parse_version_tuple(APP_VERSION)
    safe_app_info = dict(app_info)
    raw_dl = safe_app_info.get("download_url")
    safe_app_info["download_url"] = (
        raw_dl.strip() if _is_safe_https_url(raw_dl) else DEFAULT_RELEASES_PAGE_URL
    )
    raw_patch_url = safe_app_info.get("patch_url")
    raw_patch_sha = safe_app_info.get("patch_sha256")
    if is_allowed_patch_url(raw_patch_url) and is_valid_sha256(raw_patch_sha):
        safe_app_info["patch_url"] = str(raw_patch_url).strip()
        safe_app_info["patch_sha256"] = str(raw_patch_sha).strip().lower()
    else:
        safe_app_info.pop("patch_url", None)
        safe_app_info.pop("patch_sha256", None)

    return {
        "has_app_update": has_update,
        "current_version": APP_VERSION,
        "app_info": safe_app_info,
        "message": f"发现新版本 v{display_ver}" if has_update else "当前已是最新版本",
    }


class PatchDownloader:
    """线程安全的轻量升级包流式下载器（单遍 SHA-256 校验 + PE 头检查 + 可取消）。"""

    def __init__(self, temp_root: Optional[Path] = None) -> None:
        self._temp_root = temp_root or get_update_temp_root()
        self._lock = threading.Lock()
        self._active_task_id: Optional[str] = None
        self._active_cancel_event: Optional[threading.Event] = None
        self._state: Dict[str, Any] = {
            "status": "idle",  # idle | downloading | verifying | ready | cancelled | error
            "version": "",
            "downloaded_bytes": 0,
            "total_bytes": 0,
            "percent": 0,
            "patch_path": "",
            "error": "",
        }

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def cancel_download(self) -> Dict[str, Any]:
        with self._lock:
            if self._active_cancel_event is not None:
                self._active_cancel_event.set()
            self._active_task_id = None
            self._active_cancel_event = None
            if self._state["status"] in ("downloading", "verifying"):
                self._state["status"] = "cancelled"
                self._state["error"] = ""
            return dict(self._state)

    def start_download(self, version: str, patch_url: str, patch_sha256: str) -> Dict[str, Any]:
        clean_ver = str(version or "").strip().lstrip("vV")
        if not clean_ver or not _SAFE_VER_RE.match(clean_ver):
            raise ValueError("升级版本号格式无效")
        if not is_allowed_patch_url(patch_url):
            raise ValueError("仅允许从官方 GitHub Releases 下载升级包")
        if not is_valid_sha256(patch_sha256):
            raise ValueError("缺少有效的 SHA-256 校验值，已拒绝下载")

        expected_sha = patch_sha256.strip().lower()
        clean_url = patch_url.strip()
        task_id = uuid.uuid4().hex[:12]
        cancel_event = threading.Event()

        with self._lock:
            if self._state["status"] in ("downloading", "verifying"):
                raise RuntimeError("正在下载升级包，请勿重复操作")
            self._active_task_id = task_id
            self._active_cancel_event = cancel_event
            self._state = {
                "status": "downloading",
                "version": clean_ver,
                "downloaded_bytes": 0,
                "total_bytes": 0,
                "percent": 0,
                "patch_path": "",
                "error": "",
            }

        t = threading.Thread(
            target=self._run_worker,
            args=(task_id, cancel_event, clean_ver, clean_url, expected_sha),
            daemon=True,
        )
        t.start()
        return self.get_status()

    def _run_worker(
        self,
        task_id: str,
        cancel_event: threading.Event,
        version: str,
        url: str,
        expected_sha: str,
    ) -> None:
        target_dir = self._temp_root / version
        target_dir.mkdir(parents=True, exist_ok=True)
        # 每个任务使用独立临时文件名，防止旧线程退出前干扰新任务的 .part 文件
        part_path = target_dir / f"hanproof-offline-update.{task_id}.part"
        final_path = target_dir / "hanproof-offline-update.exe"

        def _cleanup_part() -> None:
            try:
                if part_path.exists():
                    part_path.unlink()
            except OSError:
                pass

        def _is_active() -> bool:
            return (not cancel_event.is_set()) and (self._active_task_id == task_id)

        try:
            req = urllib.request.Request(
                url, method="GET", headers={"User-Agent": "SpellCheckerApp-Updater/1.0"}
            )
            hasher = hashlib.sha256()
            downloaded = 0
            first_bytes = b""

            with urllib.request.urlopen(req, timeout=20.0) as resp:
                total_hdr = resp.headers.get("Content-Length")
                total_bytes = int(total_hdr) if total_hdr and total_hdr.isdigit() else 0
                with self._lock:
                    if not _is_active():
                        return
                    self._state["total_bytes"] = total_bytes

                aborted = False
                with part_path.open("wb") as out:
                    while True:
                        if cancel_event.is_set():
                            aborted = True
                            break
                        chunk = resp.read(512 * 1024)
                        if not chunk:
                            break
                        if cancel_event.is_set():
                            aborted = True
                            break
                        if len(first_bytes) < 2:
                            first_bytes += chunk[: 2 - len(first_bytes)]
                        out.write(chunk)
                        hasher.update(chunk)
                        downloaded += len(chunk)
                        pct = int(min(99, round((downloaded / total_bytes) * 100))) if total_bytes > 0 else 0
                        with self._lock:
                            if not _is_active():
                                aborted = True
                                break
                            self._state["downloaded_bytes"] = downloaded
                            self._state["percent"] = pct
                # 必须先关闭文件句柄，Windows 下 unlink 才会成功清理临时 .part
                if aborted:
                    _cleanup_part()
                    return

            with self._lock:
                if not _is_active():
                    _cleanup_part()
                    return
                self._state["status"] = "verifying"
                self._state["percent"] = 99

            if first_bytes != b"MZ":
                _cleanup_part()
                with self._lock:
                    if _is_active():
                        self._active_task_id = None
                        self._active_cancel_event = None
                        self._state["status"] = "error"
                        self._state["error"] = "下载的文件不是有效的 Windows 安装程序"
                return

            actual_sha = hasher.hexdigest().lower()
            if actual_sha != expected_sha:
                _cleanup_part()
                with self._lock:
                    if _is_active():
                        self._active_task_id = None
                        self._active_cancel_event = None
                        self._state["status"] = "error"
                        self._state["error"] = "SHA-256 校验失败，已删除损坏文件"
                return

            with self._lock:
                if not _is_active():
                    _cleanup_part()
                    return
                part_path.replace(final_path)
                self._active_task_id = None
                self._active_cancel_event = None
                self._state["status"] = "ready"
                self._state["percent"] = 100
                self._state["patch_path"] = str(final_path)
                self._state["error"] = ""
        except Exception as exc:
            _cleanup_part()
            with self._lock:
                if _is_active():
                    self._active_task_id = None
                    self._active_cancel_event = None
                    self._state["status"] = "error"
                    self._state["error"] = f"下载失败：{exc}"
