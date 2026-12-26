"""模型无关的 llama.cpp (llama-server) 通用 .gguf 离线增强包适配器。

特点：
- 不绑定任何特定厂商：可无缝加载 Gemma 3 4B IT、Phi-4-mini、Llama 3.2、Qwen3-4B 等任意对话型 .gguf；
- 自动调用 .gguf 内置对话模板（/v1/chat/completions），无需硬编码 Prompt 标签；
- 严格仅监听 127.0.0.1 随机端口 + 随机会话 API Key，禁用代理访问，退出清理整棵进程树；
- 加载前校验 pack_manifest.json 的 SHA-256；
- 所有修订结果均经过 diff_guard 熔断保护（单句改动率 > max_edit_ratio 自动丢弃）。
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .base_corrector import CorrectionItem
from .diff_guard import DEFAULT_MAX_EDIT_RATIO, build_corrections_from_diff
from .enhancement_base import BaseEnhancementEngine, EnhancementPackMeta

SYSTEM_PROMPT_SCAN = (
    "你是中文校对初筛员。请逐条检查编号句子，找出疑似有错别字、成语误写、「的/地/得」混用、漏字、多字或邻字倒置的句子。"
    "不要管标点、引号或人名。"
    "若全部正确，只回复：NONE"
    "若有疑似错误，只回复对应的编号（英文逗号分隔，如：2,4），不要输出任何文字或解释。"
)

SYSTEM_PROMPT_PROOFREAD = (
    "你是严谨的中文出版校对助手。请只修正输入句子中确凿的错别字、常见成语误写、明显「的/地/得」混用、漏字/多字或邻字倒置。"
    "严禁修改、增删或替换任何引号、书名号或标点符号；严禁改写文风、人名、译名、专业排版术语（如段前/段后/缩进）或正确句子。"
    "若没有确凿错误，请只回复 NO_CHANGE；若有错误，请只输出修正后的完整句子，不要添加任何解释、引号或前缀。"
)

SYSTEM_PROMPT_VERIFY = (
    "你是严谨的中文出版校对复核员。请先读原句，判断原句中的「{orig}」是否本来就正确、通顺。"
    "如果原句是正常的词语、人名/译名、专业排版术语（如段前/段后/缩进）、或无依据的「他/她/它」性别代词替换，请直接回复 NO。"
    "只有当原句中的「{orig}」确属明显的错别字或成语误写时，才回复 YES。"
    "只回复 YES 或 NO，不要解释。"
)

SYSTEM_PROMPT_VERIFY_DE = (
    "你是中文语法校对员。仅判断「的/地/得」用法：定语后修饰名词用「的」，状语后修饰动词用「地」，动词/形容词后接补语用「得」。"
    "若原句中的用法明显用错且建议修正正确，只回复 YES；否则只回复 NO。不要解释。"
)

_PUNCT_ONLY_RE = re.compile(
    r"^[\s“”‘’\"'「」『』《》〈〉，。！？；：、（）()\[\]【】—…·,\.!?\;:]*$"
)
_GGUF_MAGIC = b"GGUF"
_IMPORT_CHUNK_SIZE = 1024 * 1024  # 1 MB
_MEANINGFUL_STRIP_RE = re.compile(
    r"[\s“”‘’\"'「」『』《》〈〉，。！？；：、（）()\[\]【】—…·,\.!?\;:]+"
)
_NUM_TOKEN_RE = re.compile(r"\d+")
_MAX_CACHE_ENTRIES = 1000
_SCAN_CHUNK_MAX_CHARS = 280
_SCAN_CHUNK_MAX_SENTS = 4


def _is_trivial_sentence(sentence: str) -> bool:
    """跳过极短感叹/空白（如「嗯。」「好！」），避免无意义大模型调用。"""
    return len(_MEANINGFUL_STRIP_RE.sub("", sentence or "")) < 4


def _chunk_indexed_sentences(
    items: List[Tuple[int, str]],
    max_chars: int = _SCAN_CHUNK_MAX_CHARS,
    max_count: int = _SCAN_CHUNK_MAX_SENTS,
) -> List[List[Tuple[int, str]]]:
    chunks: List[List[Tuple[int, str]]] = []
    cur: List[Tuple[int, str]] = []
    cur_len = 0
    for idx, sent in items:
        if cur and (len(cur) >= max_count or cur_len + len(sent) > max_chars):
            chunks.append(cur)
            cur = []
            cur_len = 0
        cur.append((idx, sent))
        cur_len += len(sent)
    if cur:
        chunks.append(cur)
    return chunks


def _parse_scan_indices(reply: str, chunk_size: int) -> List[int]:
    """解析批初筛返回（返回 0-based 本地索引列表）；异常输出保守返回整批以免漏检。"""
    text = (reply or "").strip().upper()
    if not text:
        return list(range(chunk_size))
    if "NONE" in text or "NO_CHANGE" in text or text == "无":
        return []
    nums = [int(m) for m in _NUM_TOKEN_RE.findall(text)]
    valid = sorted({n - 1 for n in nums if 1 <= n <= chunk_size})
    if not valid:
        return list(range(chunk_size))
    return valid


def _is_punctuation_only_edit(original: str, suggested: str) -> bool:
    """过滤模型擅自增删或替换引号、标点、空白符导致的噪音建议。"""
    return bool(_PUNCT_ONLY_RE.match(original or "")) and bool(_PUNCT_ONLY_RE.match(suggested or ""))


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def has_valid_gguf_magic(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            return f.read(4) == _GGUF_MAGIC
    except OSError:
        return False


def copy_and_hash_gguf(
    src: Path,
    dst: Path,
    progress_cb: Optional[Any] = None,
) -> str:
    """单遍流式复制并同步计算 SHA-256（写入 .importing 后原子替换，杜绝半截 .gguf）。"""
    total_bytes = src.stat().st_size
    if total_bytes < 4 or not has_valid_gguf_magic(src):
        raise ValueError("所选文件不是有效的 .gguf 模型（缺少 GGUF 文件头）")

    same_file = src.resolve() == dst.resolve()
    h = hashlib.sha256()
    processed = 0
    last_ts = time.monotonic()
    bytes_since_ts = 0
    stage = "hashing" if same_file else "copying"

    if progress_cb is not None:
        progress_cb(stage, 0, total_bytes, 0)

    if same_file:
        with src.open("rb") as fin:
            while True:
                chunk = fin.read(_IMPORT_CHUNK_SIZE)
                if not chunk:
                    break
                h.update(chunk)
                n = len(chunk)
                processed += n
                bytes_since_ts += n
                now = time.monotonic()
                dt = now - last_ts
                if progress_cb is not None and dt >= 0.25:
                    progress_cb(stage, processed, total_bytes, int(bytes_since_ts / dt))
                    last_ts = now
                    bytes_since_ts = 0
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = dst.with_name(f"{dst.name}.importing")
        try:
            with src.open("rb") as fin, tmp_path.open("wb") as fout:
                while True:
                    chunk = fin.read(_IMPORT_CHUNK_SIZE)
                    if not chunk:
                        break
                    fout.write(chunk)
                    h.update(chunk)
                    n = len(chunk)
                    processed += n
                    bytes_since_ts += n
                    now = time.monotonic()
                    dt = now - last_ts
                    if progress_cb is not None and dt >= 0.25:
                        progress_cb(stage, processed, total_bytes, int(bytes_since_ts / dt))
                        last_ts = now
                        bytes_since_ts = 0
            if processed != total_bytes:
                raise RuntimeError("模型复制不完整，请检查磁盘空间后重试")
            tmp_path.replace(dst)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    if progress_cb is not None:
        progress_cb(stage, total_bytes, total_bytes, 0)
    return h.hexdigest()


def _win32_hidden_kwargs() -> Dict[str, Any]:
    """Windows 下彻底隐藏子进程控制台窗口，避免闪烁黑框。"""
    if sys.platform != "win32":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0  # SW_HIDE
    return {
        "creationflags": 0x0800_0000,  # CREATE_NO_WINDOW
        "startupinfo": si,
    }


def move_file_to_trash(path: Path) -> None:
    """将模型文件安全移入系统回收站 / 废纸篓，避免永久误删大文件。"""
    target = path.resolve()
    if not target.exists():
        return
    if sys.platform == "win32":
        from ctypes import wintypes

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [
                ("hwnd", wintypes.HWND),
                ("wFunc", wintypes.UINT),
                ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR),
                ("fFlags", wintypes.WORD),
                ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", wintypes.LPCWSTR),
            ]

        FO_DELETE = 0x0003
        FOF_SILENT = 0x0004
        FOF_NOCONFIRMATION = 0x0010
        FOF_ALLOWUNDO = 0x0040
        FOF_NOERRORUI = 0x0400

        buf = ctypes.create_unicode_buffer(str(target) + "\0")
        op = SHFILEOPSTRUCTW()
        op.wFunc = FO_DELETE
        op.pFrom = ctypes.cast(buf, wintypes.LPCWSTR)
        op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_SILENT
        rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        if rc != 0 or op.fAnyOperationsAborted or target.exists():
            raise RuntimeError(f"无法将模型移入回收站（错误码：{rc}），请检查磁盘回收站设置")
        return
    if sys.platform == "darwin":
        trash_dir = Path.home() / ".Trash"
        trash_dir.mkdir(parents=True, exist_ok=True)
        dst = trash_dir / target.name
        if dst.exists():
            dst = trash_dir / f"{target.stem}_{int(time.time())}{target.suffix}"
        shutil.move(str(target), str(dst))
        return
    raise RuntimeError("当前平台不支持自动移入回收站，请手动删除模型文件")


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def find_llama_server_binary() -> Optional[Path]:
    """按优先级定位本机预置的 llama-server 可执行文件。"""
    env_bin = os.environ.get("APP_LLAMA_SERVER")
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin)

    exe_name = "llama-server.exe" if sys.platform == "win32" else "llama-server"
    candidates: List[Path] = []

    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).parent
        candidates.extend([exe_dir / "llama" / exe_name, exe_dir / exe_name])
    else:
        project_root = Path(__file__).resolve().parents[3]
        candidates.extend(
            [
                project_root / "tools" / "llama" / exe_name,
                project_root / "tools" / exe_name,
                project_root / "src-tauri" / "binaries" / exe_name,
            ]
        )

    for c in candidates:
        if c.is_file():
            return c

    found = shutil.which(exe_name)
    return Path(found) if found else None


def read_pack_manifest(pack_dir: Path) -> Optional[Dict[str, Any]]:
    manifest_path = pack_dir / "pack_manifest.json"
    if manifest_path.is_file():
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("file_name"):
                gguf_path = pack_dir / str(data["file_name"])
                if gguf_path.is_file():
                    data["file_path"] = str(gguf_path)
                    return data
        except (OSError, json.JSONDecodeError):
            return None

    # 兼容用户直接把单个 .gguf 放进 models/enhancement/ 目录的场景
    ggufs = sorted(pack_dir.glob("*.gguf")) if pack_dir.is_dir() else []
    if ggufs:
        first = ggufs[0]
        return {
            "pack_id": first.stem,
            "version": "local",
            "file_name": first.name,
            "file_path": str(first),
            "size_bytes": first.stat().st_size,
            "sha256": "",
            "capabilities": ["typo", "idiom", "missing", "redundant", "word_order", "grammar"],
        }
    return None


def write_pack_manifest(pack_dir: Path, gguf_path: Path, compute_hash: bool = True) -> Dict[str, Any]:
    pack_dir.mkdir(parents=True, exist_ok=True)
    sha = _sha256_file(gguf_path) if compute_hash else ""
    meta: Dict[str, Any] = {
        "pack_id": gguf_path.stem,
        "version": "1.0.0",
        "file_name": gguf_path.name,
        "size_bytes": gguf_path.stat().st_size,
        "sha256": sha,
        "capabilities": ["typo", "idiom", "missing", "redundant", "word_order", "grammar"],
    }
    manifest_path = pack_dir / "pack_manifest.json"
    manifest_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    meta["file_path"] = str(gguf_path)
    return meta


def _load_packs_manifest_map(pack_dir: Path) -> Dict[str, Dict[str, Any]]:
    """读取多增强包索引 packs_manifest.json，并自动兼容旧版单包 pack_manifest.json。"""
    entries: Dict[str, Dict[str, Any]] = {}
    multi_path = pack_dir / "packs_manifest.json"
    if multi_path.is_file():
        try:
            raw = json.loads(multi_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for fname, meta in raw.items():
                    if isinstance(meta, dict):
                        entries[str(fname)] = meta
        except (OSError, json.JSONDecodeError):
            pass

    legacy_path = pack_dir / "pack_manifest.json"
    if legacy_path.is_file():
        try:
            legacy = json.loads(legacy_path.read_text(encoding="utf-8"))
            if isinstance(legacy, dict) and legacy.get("file_name"):
                fname = str(legacy["file_name"])
                if fname not in entries:
                    entries[fname] = legacy
        except (OSError, json.JSONDecodeError):
            pass
    return entries


def list_installed_packs(pack_dir: Path) -> List[Dict[str, Any]]:
    """列出 models/enhancement/ 下全部 .gguf 增强包（保留已有 SHA-256 索引）。"""
    if not pack_dir.is_dir():
        return []
    entries = _load_packs_manifest_map(pack_dir)
    packs: List[Dict[str, Any]] = []
    for gguf in sorted(pack_dir.glob("*.gguf"), key=lambda p: p.name.lower()):
        meta = dict(entries.get(gguf.name) or {})
        size_bytes = gguf.stat().st_size
        # 文件大小改变则不再信任旧 SHA-256
        sha = str(meta.get("sha256", "")) if int(meta.get("size_bytes", size_bytes)) == size_bytes else ""
        packs.append(
            {
                "pack_id": str(meta.get("pack_id") or gguf.stem),
                "version": str(meta.get("version") or "local"),
                "file_name": gguf.name,
                "file_path": str(gguf),
                "size_bytes": size_bytes,
                "sha256": sha,
                "capabilities": list(
                    meta.get("capabilities") or ["typo", "idiom", "missing", "redundant", "word_order", "grammar"]
                ),
            }
        )
    return packs


def upsert_pack_manifest(
    pack_dir: Path,
    gguf_path: Path,
    compute_hash: bool = True,
    precomputed_sha256: Optional[str] = None,
) -> Dict[str, Any]:
    pack_dir.mkdir(parents=True, exist_ok=True)
    entries = _load_packs_manifest_map(pack_dir)
    if precomputed_sha256 is not None:
        sha = precomputed_sha256
    else:
        sha = _sha256_file(gguf_path) if compute_hash else ""
    meta: Dict[str, Any] = {
        "pack_id": gguf_path.stem,
        "version": "1.0.0",
        "file_name": gguf_path.name,
        "size_bytes": gguf_path.stat().st_size,
        "sha256": sha,
        "capabilities": ["typo", "idiom", "missing", "redundant", "word_order", "grammar"],
    }
    entries[gguf_path.name] = meta
    (pack_dir / "packs_manifest.json").write_text(
        json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    meta_out = dict(meta)
    meta_out["file_path"] = str(gguf_path)
    return meta_out


def remove_pack_manifest_entry(pack_dir: Path, file_name: str) -> None:
    multi_path = pack_dir / "packs_manifest.json"
    if multi_path.is_file():
        entries = _load_packs_manifest_map(pack_dir)
        if file_name in entries:
            entries.pop(file_name, None)
            multi_path.write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    legacy_path = pack_dir / "pack_manifest.json"
    if legacy_path.is_file():
        try:
            legacy = json.loads(legacy_path.read_text(encoding="utf-8"))
            if isinstance(legacy, dict) and str(legacy.get("file_name", "")) == file_name:
                legacy_path.unlink(missing_ok=True)
        except (OSError, json.JSONDecodeError):
            pass


def sync_enhancement_manifest(pack_dir: Path) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """启动时扫描增强模型目录，登记新增或已替换的 .gguf 并清理已不存在的索引项。

    返回 (all_packs, new_packs)；new_packs 按修改时间与文件名降序排列，便于优先加载最新模型。
    """
    if not pack_dir.is_dir():
        return [], []

    # 清理上次导入异常中断遗留的临时 .importing 文件，避免浪费磁盘空间
    for leftover in list(pack_dir.glob("*.gguf.importing")):
        leftover.unlink(missing_ok=True)

    entries = _load_packs_manifest_map(pack_dir)
    ggufs = sorted(pack_dir.glob("*.gguf"), key=lambda p: p.name.lower())
    present_names = set()
    dirty = False
    all_packs: List[Dict[str, Any]] = []
    new_with_mtime: List[Tuple[float, str, Dict[str, Any]]] = []

    for gguf in ggufs:
        try:
            st = gguf.stat()
        except OSError:
            continue
        if st.st_size < 4 or not has_valid_gguf_magic(gguf):
            continue
        present_names.add(gguf.name)
        existing = entries.get(gguf.name)
        is_new = (not isinstance(existing, dict)) or int(existing.get("size_bytes", -1)) != st.st_size
        if is_new:
            meta: Dict[str, Any] = {
                "pack_id": gguf.stem,
                "version": "local",
                "file_name": gguf.name,
                "size_bytes": st.st_size,
                "sha256": "",
                "capabilities": ["typo", "idiom", "missing", "redundant", "word_order", "grammar"],
            }
            entries[gguf.name] = meta
            dirty = True
            meta_out = dict(meta)
            meta_out["file_path"] = str(gguf)
            all_packs.append(meta_out)
            new_with_mtime.append((st.st_mtime, gguf.name.lower(), meta_out))
        else:
            meta_out = {
                "pack_id": str(existing.get("pack_id") or gguf.stem),
                "version": str(existing.get("version") or "local"),
                "file_name": gguf.name,
                "file_path": str(gguf),
                "size_bytes": st.st_size,
                "sha256": str(existing.get("sha256", "")),
                "capabilities": list(
                    existing.get("capabilities")
                    or ["typo", "idiom", "missing", "redundant", "word_order", "grammar"]
                ),
            }
            all_packs.append(meta_out)

    stale_names = [name for name in list(entries.keys()) if name not in present_names]
    for stale in stale_names:
        entries.pop(stale, None)
        dirty = True

    if dirty:
        pack_dir.mkdir(parents=True, exist_ok=True)
        (pack_dir / "packs_manifest.json").write_text(
            json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        legacy_path = pack_dir / "pack_manifest.json"
        if legacy_path.is_file():
            try:
                legacy = json.loads(legacy_path.read_text(encoding="utf-8"))
                if isinstance(legacy, dict) and str(legacy.get("file_name", "")) not in present_names:
                    legacy_path.unlink(missing_ok=True)
            except (OSError, json.JSONDecodeError):
                pass

    new_with_mtime.sort(key=lambda item: (item[0], item[1]), reverse=True)
    new_packs = [item[2] for item in new_with_mtime]
    return all_packs, new_packs


_DEVICE_LINE_RE = re.compile(
    r"^\s*((?:Vulkan|CUDA|ROCm|SYCL|Metal)\d+)\s*:\s*(.+?)\s*(?:\((\d+)\s*MiB(?:,\s*(\d+)\s*MiB\s*free)?\))?\s*$",
    re.IGNORECASE,
)
_GPU_SKIP_KEYWORDS = ("llvmpipe", "swiftshader", "microsoft basic", "software")
_GPU_DISCRETE_KEYWORDS = ("nvidia", "geforce", "rtx", "gtx", "quadro", "tesla", "radeon", "rx ", "arc ")


def detect_preferred_gpu_device(server_bin: Path) -> Optional[Tuple[str, str]]:
    """探测本机可用的 GPU 加速设备（优先 NVIDIA 独显 -> 其他独显 -> 足够显存的核显）；无则返回 None。"""
    if os.environ.get("APP_DISABLE_GPU", "").strip().lower() in ("1", "true", "yes"):
        return None
    if not (server_bin.parent / "ggml-vulkan.dll").is_file() and not (server_bin.parent / "ggml-cuda.dll").is_file():
        return None
    try:
        res = subprocess.run(
            [str(server_bin), "--list-devices"],
            cwd=str(server_bin.parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=5,
            **_win32_hidden_kwargs(),
        )
        out = (res.stdout or b"").decode("utf-8", errors="replace")
    except Exception:
        return None

    candidates: List[Tuple[int, int, str, str]] = []
    for line in out.splitlines():
        m = _DEVICE_LINE_RE.match(line)
        if not m:
            continue
        dev_id = m.group(1)
        desc = m.group(2).strip()
        desc_low = desc.lower()
        if any(bad in desc_low for bad in _GPU_SKIP_KEYWORDS):
            continue
        total_mib = int(m.group(3) or 0)
        free_mib = int(m.group(4) or total_mib)
        if free_mib > 0 and free_mib < 1024:
            continue
        is_cuda = dev_id.upper().startswith("CUDA")
        is_nvidia = "nvidia" in desc_low or "geforce" in desc_low or "rtx" in desc_low or "gtx" in desc_low
        is_discrete = any(kw in desc_low for kw in _GPU_DISCRETE_KEYWORDS)
        # 优先级：NVIDIA(CUDA/Vulkan) > 其他独显 > 大显存核显
        if is_cuda or is_nvidia:
            tier = 3
        elif is_discrete:
            tier = 2
        elif free_mib >= 1536:
            tier = 1
        else:
            continue
        candidates.append((tier, free_mib, dev_id, desc))

    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    _, _, best_id, best_desc = candidates[0]
    return best_id, best_desc


class LlamaCppEnhancementEngine(BaseEnhancementEngine):
    """通用 .gguf 离线增强包引擎（通过本地 127.0.0.1 llama-server 通信）。"""

    def __init__(
        self,
        max_edit_ratio: float = DEFAULT_MAX_EDIT_RATIO,
        threads: Optional[int] = None,
        ctx_size: int = 2048,
        timeout_sec: float = 45.0,
        verify_hash: bool = True,
    ) -> None:
        self.max_edit_ratio = max_edit_ratio
        auto_cores = max(4, min(8, (os.cpu_count() or 4) // 2)) if (os.cpu_count() or 0) >= 8 else max(1, os.cpu_count() or 4)
        self.threads = max(1, int(threads if threads is not None else auto_cores))
        self.threads_batch = max(self.threads, min(8, os.cpu_count() or self.threads))
        self.ctx_size = max(512, int(ctx_size))
        self.timeout_sec = timeout_sec
        self.verify_hash = verify_hash
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._port: Optional[int] = None
        self._api_key: str = ""
        self._external_endpoint: Optional[str] = None
        self._loaded_meta: Optional[EnhancementPackMeta] = None
        self._active_device: str = "CPU"
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._cache_lock = threading.Lock()
        self._refine_cache: "OrderedDict[Tuple[str, str], List[CorrectionItem]]" = OrderedDict()
        self._verify_cache: "OrderedDict[Tuple[str, str, str, str], bool]" = OrderedDict()

    def _cache_id(self) -> str:
        if self._loaded_meta is not None:
            return f"{self._loaded_meta.pack_id}:{self._loaded_meta.sha256[:12]}"
        return self._external_endpoint or "local"

    def _clear_caches(self) -> None:
        with self._cache_lock:
            self._refine_cache.clear()
            self._verify_cache.clear()

    def attach_local_endpoint(self, base_url: str, api_key: str = "", meta: Optional[EnhancementPackMeta] = None) -> None:
        """供单元测试或高级本地调试挂载已启动的 127.0.0.1 OpenAI 兼容端点。"""
        if not (base_url.startswith("http://127.0.0.1") or base_url.startswith("http://localhost")):
            raise ValueError("出于离线安全红线，仅允许连接 127.0.0.1 本地端点")
        self._external_endpoint = base_url.rstrip("/")
        self._api_key = api_key
        self._loaded_meta = meta
        self._clear_caches()

    def is_available(self) -> bool:
        if self._external_endpoint:
            return True
        return self._proc is not None and self._proc.poll() is None and self._port is not None

    @property
    def active_meta(self) -> Optional[EnhancementPackMeta]:
        return self._loaded_meta

    def _base_url(self) -> str:
        if self._external_endpoint:
            return self._external_endpoint
        if self._port is None:
            raise RuntimeError("增强包服务未启动")
        return f"http://127.0.0.1:{self._port}"

    def load_pack(self, pack_dir: str, meta: EnhancementPackMeta) -> None:
        self.unload()
        server_bin = find_llama_server_binary()
        if server_bin is None:
            raise FileNotFoundError(
                "未找到本地推理器 llama-server（请将预编译 llama-server 放入 tools/llama/ 目录）"
            )
        gguf_path = Path(meta.file_path)
        if not gguf_path.is_file():
            raise FileNotFoundError(f"找不到增强包模型文件: {gguf_path}")

        if self.verify_hash and meta.sha256:
            actual = _sha256_file(gguf_path)
            if actual.lower() != meta.sha256.lower():
                raise RuntimeError("增强包文件 SHA-256 校验失败，已拒绝加载")

        gpu_info = detect_preferred_gpu_device(server_bin)
        attempts: List[Tuple[str, List[str]]] = []
        if gpu_info is not None:
            dev_id, dev_desc = gpu_info
            attempts.append((f"{dev_id} ({dev_desc})", ["--device", dev_id, "--n-gpu-layers", "auto", "--fit", "on"]))
        attempts.append(("CPU", ["--device", "none", "--n-gpu-layers", "0"]))

        last_err: Optional[Exception] = None
        for idx, (label, dev_args) in enumerate(attempts):
            port = _find_free_port()
            api_key = secrets.token_hex(24)
            cmd = [
                str(server_bin),
                "--model",
                str(gguf_path),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--api-key",
                api_key,
                "--ctx-size",
                str(self.ctx_size),
                "--threads",
                str(self.threads),
                "--threads-batch",
                str(self.threads_batch),
                "--flash-attn",
                "on",
                "--parallel",
                "1",
                "--no-webui",
                *dev_args,
            ]
            kwargs: Dict[str, Any] = {
                "cwd": str(server_bin.parent),
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
            }
            kwargs.update(_win32_hidden_kwargs())

            proc = subprocess.Popen(cmd, **kwargs)
            self._proc = proc
            self._port = port
            self._api_key = api_key
            self._loaded_meta = meta
            self._active_device = label

            # 等待 /health 就绪（大模型加载通常需 3-20 秒；有 GPU 失败时自动回退 CPU 重试）
            deadline = time.time() + (45.0 if idx < len(attempts) - 1 else 60.0)
            ready = False
            while time.time() < deadline:
                if proc.poll() is not None:
                    break
                try:
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/health",
                        headers={"Authorization": f"Bearer {api_key}"},
                    )
                    with self._opener.open(req, timeout=1.5) as resp:
                        if resp.status == 200:
                            ready = True
                            break
                except Exception:
                    time.sleep(0.4)
            if ready:
                return
            exited = proc.poll() is not None
            self.unload()
            if exited:
                last_err = RuntimeError("增强包推理服务启动失败（请确认 .gguf 文件完整且内存充足）")
            else:
                last_err = TimeoutError("增强包推理服务启动超时")
        if last_err is not None:
            raise last_err
        raise RuntimeError("增强包推理服务启动失败")

    def unload(self) -> None:
        self._clear_caches()
        self._external_endpoint = None
        proc = self._proc
        self._proc = None
        self._port = None
        self._api_key = ""
        self._loaded_meta = None
        self._active_device = "CPU"
        if proc is not None and proc.poll() is None:
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    **_win32_hidden_kwargs(),
                )
            else:
                proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()

    def _chat(self, system_prompt: str, user_prompt: str, max_tokens: int = 512) -> str:
        payload = {
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.0,
            "max_tokens": max_tokens,
            "stream": False,
            "cache_prompt": True,
        }
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        req = urllib.request.Request(
            f"{self._base_url()}/v1/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with self._opener.open(req, timeout=self.timeout_sec) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        choices = data.get("choices") or []
        if not choices:
            return ""
        content = str((choices[0].get("message") or {}).get("content") or "").strip()
        # 若模型输出了 <think>...</think> 推理标签，仅剥离保留最终正文
        if "</think>" in content:
            content = content.split("</think>", 1)[1].strip()
        return content

    def verify_candidate(self, sentence: str, original: str, suggested: str) -> bool:
        """复核模式：判断初筛疑似项是否确属错别字（带 LRU 缓存）。"""
        if not self.is_available():
            return True
        ckey = (self._cache_id(), sentence.strip(), original, suggested)
        with self._cache_lock:
            if ckey in self._verify_cache:
                self._verify_cache.move_to_end(ckey)
                return self._verify_cache[ckey]
        de_chars = {"的", "地", "得"}
        if original in de_chars and suggested in de_chars:
            sys_prompt = SYSTEM_PROMPT_VERIFY_DE
        else:
            sys_prompt = SYSTEM_PROMPT_VERIFY.format(orig=original)
        user_prompt = f"原句：{sentence}\n疑似修改：「{original}」→「{suggested}」"
        try:
            ans = self._chat(sys_prompt, user_prompt, max_tokens=16).upper()
        except Exception:
            # 异常时保守保留原判断，不静默漏检
            return True
        keep = not ("NO" in ans and "YES" not in ans)
        with self._cache_lock:
            self._verify_cache[ckey] = keep
            if len(self._verify_cache) > _MAX_CACHE_ENTRIES:
                self._verify_cache.popitem(last=False)
        return keep

    def _get_cached_refine(self, sent_key: str) -> Optional[List[CorrectionItem]]:
        ckey = (self._cache_id(), sent_key)
        with self._cache_lock:
            if ckey in self._refine_cache:
                self._refine_cache.move_to_end(ckey)
                return list(self._refine_cache[ckey])
        return None

    def _set_cached_refine(self, sent_key: str, items: List[CorrectionItem]) -> None:
        ckey = (self._cache_id(), sent_key)
        with self._cache_lock:
            self._refine_cache[ckey] = list(items)
            self._refine_cache.move_to_end(ckey)
            if len(self._refine_cache) > _MAX_CACHE_ENTRIES:
                self._refine_cache.popitem(last=False)

    def refine_sentences(
        self,
        sentences: List[str],
        candidate_indices: List[int],
        cancel_event: Any = None,
    ) -> Dict[int, List[CorrectionItem]]:
        """深度校对模式：缓存命中直出 + 极短句跳过 + 两阶段「批初筛 → 精修重写」。"""
        if not self.is_available():
            return {}
        results: Dict[int, List[CorrectionItem]] = {}
        pending: List[Tuple[int, str]] = []

        for idx in candidate_indices:
            if cancel_event is not None and cancel_event.is_set():
                return results
            if idx < 0 or idx >= len(sentences):
                continue
            sent = sentences[idx]
            if _is_trivial_sentence(sent):
                continue
            cached = self._get_cached_refine(sent.strip())
            if cached is not None:
                if cached:
                    results[idx] = cached
                continue
            pending.append((idx, sent))

        if not pending:
            return results

        # 短文本（<=2 句）直接走单句精修，避免多余初筛开销
        if len(pending) <= 2:
            flagged = pending
        else:
            flagged = []
            for chunk in _chunk_indexed_sentences(pending):
                if cancel_event is not None and cancel_event.is_set():
                    return results
                usr = "\n".join(f"[{local_i}] {s}" for local_i, (_orig_i, s) in enumerate(chunk, 1))
                try:
                    scan_reply = self._chat(SYSTEM_PROMPT_SCAN, usr, max_tokens=24)
                    hit_local = _parse_scan_indices(scan_reply, len(chunk))
                except Exception:
                    hit_local = list(range(len(chunk)))
                hit_set = set(hit_local)
                for local_idx, pair in enumerate(chunk):
                    if local_idx in hit_set:
                        flagged.append(pair)
                    else:
                        self._set_cached_refine(pair[1].strip(), [])

        for idx, sent in flagged:
            if cancel_event is not None and cancel_event.is_set():
                break
            try:
                reply = self._chat(SYSTEM_PROMPT_PROOFREAD, sent, max_tokens=max(128, len(sent) * 2))
            except Exception:
                continue
            if cancel_event is not None and cancel_event.is_set():
                break
            if not reply or reply.upper().startswith("NO_CHANGE") or reply.strip() == sent.strip():
                self._set_cached_refine(sent.strip(), [])
                continue
            items = build_corrections_from_diff(
                original_sentence=sent,
                corrected_sentence=reply,
                max_edit_ratio=self.max_edit_ratio,
                source="enhancement_pack",
                confidence=0.88,
            )
            items = [it for it in items if not _is_punctuation_only_edit(it.original, it.suggested)]
            self._set_cached_refine(sent.strip(), items)
            if items:
                results[idx] = items
        return results
