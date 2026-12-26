"""本地路径解析与 config.json 读写管理。

严格遵循 PRD/TDD v2.1 第 2.3 节与第 10.2 节：
- 开发期若设置了 APP_MODELS_DIR / APP_DATA_DIR（如 scripts/env.ps1），优先指向工作文件夹；
- Windows 安装版默认将全部运行数据（config.json / custom_dict.db / logs / webview）存放在安装目录的 data\\ 下（由安装包授予普通用户可写权限）；
- 仅可选大模型增强包（.gguf）支持单独指定任意磁盘位置（enhancement_dir.txt）；
- macOS 默认 ~/Library/Application Support/SpellCheckerApp/。
"""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict

APP_DIR_NAME = "SpellCheckerApp"
APP_VERSION = "1.1.0"

DEFAULT_CONFIG: Dict[str, Any] = {
    "app_settings": {
        "ui_language": "zh-CN",  # "zh-CN" | "zh-TW" | "zh-HK"
        "theme": "system",       # "system" | "light" | "dark"
        "font_size": 15,
        "default_docx_export": "comment",
        "preserve_line_ending": True,
        "warn_gbk_to_hant_utf8": True,
        "default_s2t_rule": "s2hk",   # "s2tw" | "s2hk" | "s2t"
        "default_t2s_rule": "hk2s",   # "tw2s" | "hk2s" | "t2s"
        "remember_convert_rule": False,
        "sync_scroll": True,
        "custom_data_dir": "",
    },
    "internal_engine": {
        "active_model_id": "macbert4csc-v1",
        "provider": "CPUExecutionProvider",
        "cpu_threads": 4,
        "enhancement_pack": {
            "enabled": False,
            "pack_path": "",
            "enhancement_mode": "verify",
            "max_edit_ratio": 0.30,
        },
    },
    "activation": {
        "license_key": "",
        "skip_prompt_dismissed": False,
        "activated_at": "",
    },
    "model_mirrors": [
        {
            "id": "gemma-3-4b-it",
            "name": "谷歌 Gemma 3 4B",
            "file_name": "gemma-3-4b-it-UD-Q5_K_XL.gguf",
            "size_bytes": 2836231296,
            "sha256": "e540df85f0c29966972d1ba6cd74aab44c7fc87c9df300f05656ee8d8f67c42c",
            "download_url": "https://modelscope.cn/models/unsloth/gemma-3-4b-it-GGUF/resolve/master/gemma-3-4b-it-UD-Q5_K_XL.gguf",
        },
        {
            "id": "phi-4-mini-instruct",
            "name": "微软 Phi-4-mini",
            "file_name": "Phi-4-mini-instruct-Q4_K_M.gguf",
            "size_bytes": 2491874272,
            "sha256": "88c00229914083cd112853aab84ed51b87bdf6b9ce42f532d8c85c7c63b1730a",
            "download_url": "https://modelscope.cn/models/unsloth/Phi-4-mini-instruct-GGUF/resolve/master/Phi-4-mini-instruct-Q4_K_M.gguf",
        },
        {
            "id": "qwen3-4b-instruct-2507",
            "name": "千问 Qwen3-4B",
            "file_name": "Qwen3-4B-Instruct-2507-UD-Q5_K_XL.gguf",
            "size_bytes": 2899221600,
            "sha256": "7040e21aa2b43d56735b0e4f9c89210ad21b8282f668d6897f5d1dadf71aa9f2",
            "download_url": "https://modelscope.cn/models/unsloth/Qwen3-4B-Instruct-2507-GGUF/resolve/master/Qwen3-4B-Instruct-2507-UD-Q5_K_XL.gguf",
        },
    ],
}


def get_default_base_dir() -> Path:
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        return base / APP_DIR_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / APP_DIR_NAME


def get_models_dir() -> Path:
    env_dir = os.environ.get("APP_MODELS_DIR")
    if env_dir:
        return Path(env_dir)
    return get_default_base_dir() / "models"


def get_data_dir() -> Path:
    env_dir = os.environ.get("APP_DATA_DIR")
    if env_dir:
        return Path(env_dir)
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).parent
        if (exe_dir / "models" / "macbert4csc-v1" / "model.onnx").is_file() or (exe_dir / "data").is_dir():
            return exe_dir / "data"
    return get_default_base_dir() / "data"


def get_enhancement_dir() -> Path:
    env_enh = os.environ.get("APP_ENHANCEMENT_DIR")
    if env_enh:
        return Path(env_enh)
    # 安装向导写入的自定义大模型目录配置（支持 C/D/E 盘任意路径，含安装目录内的 models\enhancement）
    if getattr(sys, "frozen", False):
        hint = Path(sys.executable).parent / "enhancement_dir.txt"
        if hint.is_file():
            try:
                raw = hint.read_text(encoding="utf-8-sig").strip()
                if raw:
                    return Path(raw)
            except OSError:
                pass
    # 仅在开发工作区/测试同时指定了 APP_MODELS_DIR 与 APP_DATA_DIR 时写入 APP_MODELS_DIR/enhancement；
    # 安装版未指定自定义路径时写入用户可写目录，避免 UAC 拒绝访问。
    if os.environ.get("APP_MODELS_DIR") and os.environ.get("APP_DATA_DIR"):
        return Path(os.environ["APP_MODELS_DIR"]) / "enhancement"
    return get_default_base_dir() / "models" / "enhancement"


def _deep_merge(defaults: Dict[str, Any], overrides: Dict[str, Any]) -> Dict[str, Any]:
    merged = copy.deepcopy(defaults)
    for k, v in overrides.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = v
    return merged


# 若日后版本更换内置模型下载地址，在此登记 "旧地址": "新地址"；
# 老用户覆盖升级后即便 config.json 里保留了旧列表，也会自动迁移至新地址与最新元数据。
LEGACY_MIRROR_URLS: Dict[str, str] = {}


def _normalize_model_mirrors(raw: Any) -> list[Dict[str, Any]]:
    if not isinstance(raw, list) or not raw:
        return copy.deepcopy(DEFAULT_CONFIG["model_mirrors"])
    default_by_id = {str(m.get("id") or ""): m for m in DEFAULT_CONFIG["model_mirrors"]}
    items = [copy.deepcopy(item) for item in raw if isinstance(item, dict)]
    if not items:
        return copy.deepcopy(DEFAULT_CONFIG["model_mirrors"])
    for item in items:
        mid = str(item.get("id") or "")
        if mid == "qwen3-4b-instruct-2507" and item.get("name") == "千问 Qwen3-4B（推荐）":
            item["name"] = "千问 Qwen3-4B"
        cur_url = str(item.get("download_url") or "")
        if cur_url in LEGACY_MIRROR_URLS:
            new_url = LEGACY_MIRROR_URLS[cur_url]
            item["download_url"] = new_url
            default_spec = default_by_id.get(mid)
            if default_spec and str(default_spec.get("download_url") or "") == new_url:
                item["size_bytes"] = default_spec["size_bytes"]
                item["sha256"] = default_spec["sha256"]
                item["file_name"] = default_spec["file_name"]
    ids = [str(item.get("id") or "") for item in items]
    if ids == ["qwen3-4b-instruct-2507", "gemma-3-4b-it", "phi-4-mini-instruct"]:
        by_id = {str(item.get("id") or ""): item for item in items}
        items = [
            by_id["gemma-3-4b-it"],
            by_id["phi-4-mini-instruct"],
            by_id["qwen3-4b-instruct-2507"],
        ]
    return items


class ConfigManager:
    """管理 data/config.json 的安全读写与默认结构补齐。"""

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = Path(data_dir) if data_dir is not None else get_data_dir()
        self.config_path = self.data_dir / "config.json"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "logs").mkdir(parents=True, exist_ok=True)

    def load(self) -> Dict[str, Any]:
        if not self.config_path.is_file():
            return copy.deepcopy(DEFAULT_CONFIG)
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return copy.deepcopy(DEFAULT_CONFIG)
            return _deep_merge(DEFAULT_CONFIG, raw)
        except (OSError, json.JSONDecodeError):
            return copy.deepcopy(DEFAULT_CONFIG)

    def save(self, config: Dict[str, Any]) -> Dict[str, Any]:
        self.ensure_dirs()
        merged = _deep_merge(DEFAULT_CONFIG, config)
        to_write = copy.deepcopy(merged)
        # 未自定义修改内置 model_mirrors 时不写死到 config.json，确保日后覆盖升级自动使用新版下载地址与列表
        if _normalize_model_mirrors(to_write.get("model_mirrors")) == DEFAULT_CONFIG["model_mirrors"]:
            to_write.pop("model_mirrors", None)
        tmp_path = self.config_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(to_write, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp_path.replace(self.config_path)
        return merged

    def get_internal_engine_config(self) -> Dict[str, Any]:
        return self.load()["internal_engine"]

    def get_app_settings(self) -> Dict[str, Any]:
        return self.load()["app_settings"]

    def update_app_settings(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        cfg = self.load()
        for key, value in patch.items():
            if key in cfg["app_settings"]:
                cfg["app_settings"][key] = value
        return self.save(cfg)["app_settings"]

    def get_model_mirrors(self) -> list[Dict[str, Any]]:
        return _normalize_model_mirrors(self.load().get("model_mirrors"))
