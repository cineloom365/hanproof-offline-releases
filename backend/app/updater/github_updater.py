"""手动触发、单向只读拉取 GitHub Releases updates.json（PRD/TDD v2.1 第 9.1 节）。

严格遵守红线：
- 软件启动、校对、转换、激活均绝不联网；
- 仅在用户主动点击「检查更新」时，由后端发起一次无状态只读 GET 请求；
- 不附带任何本机信息、文档内容或激活码。
"""

from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from ..activation.hash_verifier import RELEASES_REPO_URL
from ..storage.config_manager import APP_VERSION

DEFAULT_RELEASES_PAGE_URL = f"{RELEASES_REPO_URL.rstrip('/')}/releases/latest"
DEFAULT_UPDATES_URL = f"{DEFAULT_RELEASES_PAGE_URL}/download/updates.json"


def _is_safe_https_url(url: Any) -> bool:
    return isinstance(url, str) and url.strip().startswith("https://")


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
    url = (custom_url or DEFAULT_UPDATES_URL).strip()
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
    return {
        "has_app_update": has_update,
        "current_version": APP_VERSION,
        "app_info": safe_app_info,
        "message": f"发现新版本 v{display_ver}" if has_update else "当前已是最新版本",
    }
