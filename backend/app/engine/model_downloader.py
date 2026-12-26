"""用户主动触发的离线增强模型（.gguf）镜像下载器。

安全与体验约束：
- 默认零联网：仅在用户显式点击「下载」后发起 HTTP/HTTPS 请求；
- 支持 HTTP Range 断点续传（写入 <enh_dir>/<file_name>.part，校验通过后原子替换）；
- 仅允许 http:// 与 https:// 下载地址，校验文件名无路径穿越且扩展名为 .gguf；
- 校验前 4 字节 GGUF 魔数与可选 SHA-256（若配置中提供）；
- 魔搭社区（modelscope.cn）与本地回环地址直连不走代理，其他地址尊重系统代理设置。
"""

from __future__ import annotations

import hashlib
import shutil
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlparse

_CHUNK_SIZE = 1024 * 1024  # 1 MB
_GGUF_MAGIC = b"GGUF"
_MIN_FREE_MARGIN_BYTES = 100 * 1024 * 1024  # 预留 100 MB 缓冲


def validate_mirror_url(url: str) -> str:
    cleaned = str(url or "").strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("下载地址必须为有效的 http:// 或 https:// 链接")
    return cleaned


def validate_gguf_filename(file_name: str) -> str:
    raw = str(file_name or "").strip()
    if not raw or "/" in raw or "\\" in raw or ".." in raw:
        raise ValueError("模型文件名不合法")
    safe = Path(raw).name
    if not safe.lower().endswith(".gguf"):
        raise ValueError("仅支持 .gguf 格式的模型文件")
    return safe


def _build_opener_for_url(url: str) -> urllib.request.OpenerDirector:
    host = (urlparse(url).hostname or "").lower()
    if host in ("127.0.0.1", "localhost") or host == "modelscope.cn" or host.endswith(".modelscope.cn"):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener()


def _parse_content_range_total(header_val: Optional[str]) -> int:
    if not header_val or "/" not in header_val:
        return 0
    total_str = header_val.rsplit("/", 1)[-1].strip()
    if total_str.isdigit():
        return int(total_str)
    return 0


class ModelDownloader:
    """单任务串行 .gguf 下载管理器（线程安全）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._state: Dict[str, Any] = self._idle_state()

    @staticmethod
    def _idle_state() -> Dict[str, Any]:
        return {
            "status": "idle",  # "idle" | "downloading" | "verifying" | "done" | "cancelled" | "error"
            "model_id": "",
            "file_name": "",
            "downloaded_bytes": 0,
            "total_bytes": 0,
            "progress": 0.0,
            "speed_bps": 0,
            "error": "",
        }

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def is_busy(self) -> bool:
        with self._lock:
            return self._state["status"] in ("downloading", "verifying")

    def cancel(self) -> bool:
        with self._lock:
            if self._state["status"] not in ("downloading", "verifying"):
                return False
            self._cancel_event.set()
            return True

    def start(
        self,
        model_spec: Dict[str, Any],
        target_dir: Path,
        on_complete: Optional[Callable[[Path, str], None]] = None,
    ) -> Dict[str, Any]:
        url = validate_mirror_url(str(model_spec.get("download_url") or ""))
        file_name = validate_gguf_filename(str(model_spec.get("file_name") or ""))
        model_id = str(model_spec.get("id") or file_name)
        expected_size = int(model_spec.get("size_bytes") or 0)
        expected_sha256 = str(model_spec.get("sha256") or "").strip().lower()

        with self._lock:
            if self._state["status"] in ("downloading", "verifying"):
                raise RuntimeError("已有模型正在下载，请等待完成或先取消")
            target_dir.mkdir(parents=True, exist_ok=True)
            part_path = target_dir / f"{file_name}.part"
            existing = part_path.stat().st_size if part_path.is_file() else 0
            if expected_size > 0:
                free_bytes = shutil.disk_usage(target_dir).free
                need_bytes = max(0, expected_size - existing) + _MIN_FREE_MARGIN_BYTES
                if free_bytes < need_bytes:
                    free_gb = free_bytes / (1024 ** 3)
                    need_gb = need_bytes / (1024 ** 3)
                    raise RuntimeError(f"目标磁盘空间不足（可用 {free_gb:.2f} GB，至少需要 {need_gb:.2f} GB）")

            self._cancel_event = threading.Event()
            cancel_ev = self._cancel_event
            self._state = {
                "status": "downloading",
                "model_id": model_id,
                "file_name": file_name,
                "downloaded_bytes": existing,
                "total_bytes": expected_size,
                "progress": round((existing / expected_size) * 100.0, 1) if expected_size > 0 else 0.0,
                "speed_bps": 0,
                "error": "",
            }
            snapshot = dict(self._state)

        thread = threading.Thread(
            target=self._run_worker,
            args=(url, target_dir / file_name, part_path, expected_size, expected_sha256, cancel_ev, on_complete),
            daemon=True,
        )
        with self._lock:
            self._thread = thread
        thread.start()
        return snapshot

    def _update(self, **kwargs: Any) -> None:
        with self._lock:
            self._state.update(kwargs)

    def _run_worker(
        self,
        url: str,
        target_path: Path,
        part_path: Path,
        expected_size: int,
        expected_sha256: str,
        cancel_ev: threading.Event,
        on_complete: Optional[Callable[[Path, str], None]],
    ) -> None:
        try:
            existing = part_path.stat().st_size if part_path.is_file() else 0
            headers = {"User-Agent": "SpellCheckerApp/1.0"}
            if existing > 0:
                headers["Range"] = f"bytes={existing}-"

            opener = _build_opener_for_url(url)
            req = urllib.request.Request(url, headers=headers)
            total_bytes = expected_size
            downloaded = existing
            skip_fetch = False

            try:
                resp = opener.open(req, timeout=30)
            except urllib.error.HTTPError as exc:
                if exc.code == 416 and existing > 0:
                    skip_fetch = True
                    total_bytes = existing
                    resp = None
                elif exc.code == 416:
                    raise RuntimeError("服务器返回分片范围异常，请重试") from exc
                else:
                    raise RuntimeError(f"下载失败（HTTP {exc.code}），请检查镜像地址或稍后重试") from exc

            if not skip_fetch and resp is not None:
                with resp:
                    status = int(getattr(resp, "status", 200))
                    if status == 206:
                        mode = "ab"
                        parsed_total = _parse_content_range_total(resp.headers.get("Content-Range"))
                        if parsed_total > 0:
                            total_bytes = parsed_total
                    else:
                        mode = "wb"
                        downloaded = 0
                        cl = resp.headers.get("Content-Length")
                        if cl and cl.isdigit():
                            total_bytes = int(cl)

                    self._update(
                        downloaded_bytes=downloaded,
                        total_bytes=total_bytes,
                        progress=round((downloaded / total_bytes) * 100.0, 1) if total_bytes > 0 else 0.0,
                    )

                    last_ts = time.monotonic()
                    bytes_since_ts = 0
                    with part_path.open(mode) as fh:
                        while True:
                            if cancel_ev.is_set():
                                self._update(status="cancelled", speed_bps=0, error="")
                                return
                            chunk = resp.read(_CHUNK_SIZE)
                            if not chunk:
                                break
                            fh.write(chunk)
                            n = len(chunk)
                            downloaded += n
                            bytes_since_ts += n
                            now = time.monotonic()
                            dt = now - last_ts
                            if dt >= 0.35:
                                speed = int(bytes_since_ts / dt)
                                pct = round(min(99.9, (downloaded / total_bytes) * 100.0), 1) if total_bytes > 0 else 0.0
                                self._update(
                                    downloaded_bytes=downloaded,
                                    total_bytes=total_bytes,
                                    progress=pct,
                                    speed_bps=speed,
                                )
                                last_ts = now
                                bytes_since_ts = 0

            if cancel_ev.is_set():
                self._update(status="cancelled", speed_bps=0, error="")
                return

            if not part_path.is_file() or part_path.stat().st_size < 4:
                part_path.unlink(missing_ok=True)
                raise RuntimeError("下载文件为空或已损坏，请检查镜像地址")

            with part_path.open("rb") as fh:
                magic = fh.read(4)
            if magic != _GGUF_MAGIC:
                part_path.unlink(missing_ok=True)
                raise RuntimeError("下载的文件不是有效的 .gguf 模型（请确认镜像地址为直链）")

            self._update(
                status="verifying",
                downloaded_bytes=part_path.stat().st_size,
                total_bytes=part_path.stat().st_size,
                progress=100.0,
                speed_bps=0,
            )

            computed_sha = ""
            if expected_sha256:
                h = hashlib.sha256()
                with part_path.open("rb") as fh:
                    while True:
                        if cancel_ev.is_set():
                            self._update(status="cancelled", speed_bps=0, error="")
                            return
                        block = fh.read(_CHUNK_SIZE)
                        if not block:
                            break
                        h.update(block)
                computed_sha = h.hexdigest().lower()
                if computed_sha != expected_sha256:
                    part_path.unlink(missing_ok=True)
                    raise RuntimeError("模型文件 SHA-256 校验失败，请重试或检查镜像地址")

            part_path.replace(target_path)
            if on_complete is not None:
                on_complete(target_path, computed_sha)
            self._update(status="done", progress=100.0, speed_bps=0, error="")
        except Exception as exc:
            if cancel_ev.is_set():
                self._update(status="cancelled", speed_bps=0, error="")
                return
            self._update(status="error", speed_bps=0, error=str(exc))


class ModelImporter:
    """后台异步 .gguf 手动导入管理器（流式单遍复制 + 同步 SHA-256 + 实时进度）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._state: Dict[str, Any] = self._idle_state()

    @staticmethod
    def _idle_state() -> Dict[str, Any]:
        return {
            "status": "idle",  # "idle" | "importing" | "done" | "error"
            "stage": "",       # "copying" | "hashing"
            "file_name": "",
            "processed_bytes": 0,
            "total_bytes": 0,
            "progress": 0.0,
            "speed_bps": 0,
            "error": "",
            "pack_meta": None,
        }

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def is_busy(self) -> bool:
        with self._lock:
            return self._state["status"] == "importing"

    def _update(self, **kwargs: Any) -> None:
        with self._lock:
            self._state.update(kwargs)

    def start(self, file_name: str, total_bytes: int, work_fn: Callable[[Callable[[str, int, int, int], None]], Dict[str, Any]]) -> Dict[str, Any]:
        with self._lock:
            if self._state["status"] == "importing":
                raise RuntimeError("已有模型正在导入，请等待完成后再试")
            self._state = {
                "status": "importing",
                "stage": "copying",
                "file_name": file_name,
                "processed_bytes": 0,
                "total_bytes": total_bytes,
                "progress": 0.0,
                "speed_bps": 0,
                "error": "",
                "pack_meta": None,
            }
            snapshot = dict(self._state)

        def _on_progress(stage: str, done: int, total: int, speed: int) -> None:
            pct = round(min(99.9, (done / total) * 100.0), 1) if total > 0 else 0.0
            if done >= total and total > 0:
                pct = 99.9
            self._update(stage=stage, processed_bytes=done, total_bytes=total, progress=pct, speed_bps=speed)

        def _runner() -> None:
            try:
                meta = work_fn(_on_progress)
                self._update(
                    status="done",
                    processed_bytes=total_bytes,
                    total_bytes=total_bytes,
                    progress=100.0,
                    speed_bps=0,
                    error="",
                    pack_meta=meta,
                )
            except Exception as exc:
                self._update(status="error", speed_bps=0, error=str(exc))

        thread = threading.Thread(target=_runner, daemon=True)
        with self._lock:
            self._thread = thread
        thread.start()
        return snapshot
