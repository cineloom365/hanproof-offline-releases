"""简校·离线版本地 FastAPI Sidecar 服务（完整 API 契约，PRD/TDD v2.1 第 10.1 节）。

安全约束：
- 严格仅绑定 127.0.0.1；
- 除 /api/v1/health 外，当环境变量 LOCAL_SESSION_TOKEN 存在时强制校验 X-Local-Token；
- /api/v1/health 不向普通 UI 暴露模型代号；
- /api/v1/engine/enhancement/* 为 v2.1 预留占位路由，v1.0 默认返回 feature_enabled=False（变更接口 HTTP 501）；
- 默认零联网，仅在用户主动调用 POST /api/v1/update/check 时只读请求 GitHub Releases updates.json。
"""

from __future__ import annotations

import os
import secrets
import shutil
import sys
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .activation.hash_verifier import (
    ABOUT_BLOG_URL,
    BLOG_CLAIM_URL,
    GITHUB_REPO_URL,
    ONBOARD_BLOG_URL,
    TUTORIAL_URL,
    normalize_key,
    verify_activation_key,
)
from .converter.mixed_scanner import MixedScriptScanner
from .converter.opencc_bidirectional import BidirectionalConverter
from .engine.enhancement_base import BaseEnhancementEngine, EnhancementPackMeta
from .engine.llama_enhancement import (
    LlamaCppEnhancementEngine,
    copy_and_hash_gguf,
    find_llama_server_binary,
    has_valid_gguf_magic,
    list_installed_packs,
    move_file_to_trash,
    remove_pack_manifest_entry,
    sync_enhancement_manifest,
    upsert_pack_manifest,
)
from .engine.macbert_onnx import MacBertOnnxCorrector
from .engine.model_downloader import ModelDownloader, ModelImporter, validate_gguf_filename, validate_mirror_url
from .engine.pipeline import SpellCheckPipeline
from .parsers.docx_parser import parse_docx_file
from .parsers.exporter import export_document
from .parsers.md_parser import parse_md_file, parse_md_text
from .parsers.txt_parser import parse_txt_file, parse_txt_text
from .storage.config_manager import APP_VERSION, ConfigManager, get_enhancement_dir, get_models_dir
from .storage.sqlite_repo import SQLiteRepository
from .updater.github_updater import PatchDownloader, check_for_update

SUPPORTED_FORMATS = {".txt", ".md", ".markdown", ".docx"}
MAX_RECOMMENDED_BYTES = 20 * 1024 * 1024  # 20 MB


class ParseRequest(BaseModel):
    file_path: Optional[str] = None
    raw_content: Optional[str] = None
    format: Optional[str] = None
    skip_blockquote: bool = False


class CheckRequest(BaseModel):
    doc_id: Optional[str] = None
    blocks: Optional[List[Dict[str, Any]]] = None
    custom_typos: Optional[Dict[str, str]] = None
    whitelist_terms: Optional[List[str]] = None
    use_enhancement: bool = False
    enhancement_mode: str = "verify"  # "verify" | "full"
    job_id: Optional[str] = None


class CheckCancelRequest(BaseModel):
    job_id: str


class EnhancementImportRequest(BaseModel):
    pack_file_path: str


class EnhancementToggleRequest(BaseModel):
    enabled: bool
    file_name: Optional[str] = None


class EnhancementModeRequest(BaseModel):
    enhancement_mode: str  # "verify" | "full"


class EnhancementDownloadRequest(BaseModel):
    model_id: str


class ConvertRunRequest(BaseModel):
    doc_id: Optional[str] = None
    blocks: Optional[List[Dict[str, Any]]] = None
    direction: str  # "t2s" | "s2t"
    rule: str       # "tw2s" | "hk2s" | "t2s" | "s2tw" | "s2hk" | "s2t"
    regional_terms_mode: str = "suggest"  # "auto" | "suggest" | "keep_original"
    skip_blockquote: bool = False
    check_quotes: bool = False


class CheckMixedRequest(BaseModel):
    doc_id: Optional[str] = None
    current_blocks: List[Dict[str, Any]]
    direction: str
    rule: str = ""


class ExportRequest(BaseModel):
    doc_id: Optional[str] = None
    source_path: Optional[str] = None
    target_path: str
    format: Optional[str] = None
    export_mode: str = "comment"  # "comment" | "replace" | "t2s" | "s2t" | "html"
    final_blocks: Optional[List[Dict[str, Any]]] = None
    converted_blocks: Optional[List[Dict[str, Any]]] = None
    accepted_items: Optional[List[Dict[str, Any]]] = None
    target_encoding: str = "utf-8"
    line_ending: str = "\n"
    html_content: Optional[str] = None


class ActivationVerifyRequest(BaseModel):
    action: str = "verify"  # "verify" | "dismiss"
    license_key: str = ""


class SettingsUpdateRequest(BaseModel):
    ui_language: Optional[str] = None
    theme: Optional[str] = None
    font_size: Optional[int] = None
    default_docx_export: Optional[str] = None
    preserve_line_ending: Optional[bool] = None
    warn_gbk_to_hant_utf8: Optional[bool] = None
    default_s2t_rule: Optional[str] = None
    default_t2s_rule: Optional[str] = None
    remember_convert_rule: Optional[bool] = None
    sync_scroll: Optional[bool] = None


class DictItemRequest(BaseModel):
    dict_type: str  # "whitelist" | "custom_typo" | "protected" | "regional"
    term: Optional[str] = None
    category: str = "general"
    wrong_term: Optional[str] = None
    right_term: Optional[str] = None
    enabled: int = 1
    source_term: Optional[str] = None
    target_term: Optional[str] = None
    direction: str = "all"
    region: str = "all"
    action_mode: str = "suggest"


class DictImportRequest(BaseModel):
    payload: Dict[str, Any]


class DictExportFileRequest(BaseModel):
    target_path: str


class UpdateCheckRequest(BaseModel):
    custom_url: Optional[str] = None


class UpdatePatchDownloadRequest(BaseModel):
    version: str
    patch_url: str
    patch_sha256: str


class AppState:
    def __init__(
        self,
        config_manager: Optional[ConfigManager] = None,
        repo: Optional[SQLiteRepository] = None,
        hash_pool: Optional[Set[str]] = None,
    ) -> None:
        self.config_manager = config_manager or ConfigManager()
        self.repo = repo or SQLiteRepository(self.config_manager.data_dir / "custom_dict.db")
        self.corrector = MacBertOnnxCorrector()
        self.enhancement_engine: BaseEnhancementEngine = LlamaCppEnhancementEngine()
        self.patch_downloader = PatchDownloader()
        self.pipeline = SpellCheckPipeline(
            corrector=self.corrector,
            enhancement_engine=self.enhancement_engine,
        )
        self.converter: Optional[BidirectionalConverter] = None
        self.mixed_scanner: Optional[MixedScriptScanner] = None
        self.hash_pool: Optional[Set[str]] = hash_pool
        self.doc_cache: Dict[str, Dict[str, Any]] = {}
        self.engine_ready: bool = False
        self.opencc_ready: bool = False
        self.load_error: Optional[str] = None
        self.model_downloader = ModelDownloader()
        self.model_importer = ModelImporter()
        self._enh_lock = threading.Lock()
        self._enh_auto_loading: bool = False
        self._enh_load_error: Optional[str] = None
        self._cancel_lock = threading.Lock()
        self._cancel_events: Dict[str, threading.Event] = {}

    def register_check_job(self, job_id: Optional[str]) -> Optional[threading.Event]:
        if not job_id:
            return None
        ev = threading.Event()
        with self._cancel_lock:
            self._cancel_events[job_id] = ev
        return ev

    def cancel_check_job(self, job_id: str) -> bool:
        with self._cancel_lock:
            ev = self._cancel_events.get(job_id)
            if ev is not None:
                ev.set()
                return True
            return False

    def clear_check_job(self, job_id: Optional[str]) -> None:
        if not job_id:
            return
        with self._cancel_lock:
            self._cancel_events.pop(job_id, None)

    def initialize(self) -> None:
        self.config_manager.ensure_dirs()
        cfg = self.config_manager.get_internal_engine_config()
        threads = int(cfg.get("cpu_threads", 4))
        provider = str(cfg.get("provider", "CPUExecutionProvider"))
        active_id = str(cfg.get("active_model_id", "macbert4csc-v1"))

        models_dir = get_models_dir()
        target_dir = models_dir / active_id
        self.corrector.intra_op_num_threads = max(1, threads)
        if target_dir.is_dir() and (target_dir / "model.onnx").is_file():
            try:
                self.corrector.load(str(target_dir), provider=provider)
                self.engine_ready = True
                self.load_error = None
            except Exception as exc:
                self.engine_ready = False
                self.load_error = str(exc)
        else:
            self.engine_ready = False
            self.load_error = "MODEL_NOT_FOUND"

        try:
            self.converter = BidirectionalConverter()
            self.mixed_scanner = MixedScriptScanner()
            self.opencc_ready = True
        except Exception:
            self.opencc_ready = False

        try:
            self.scan_enhancement_dir_on_startup(spawn_loader=True)
        except Exception as exc:
            self._enh_load_error = str(exc)

    def ensure_converter(self) -> BidirectionalConverter:
        if self.converter is None:
            self.converter = BidirectionalConverter()
            self.opencc_ready = True
        return self.converter

    def ensure_mixed_scanner(self) -> MixedScriptScanner:
        if self.mixed_scanner is None:
            self.mixed_scanner = MixedScriptScanner()
        return self.mixed_scanner

    def load_enhancement_pack_from_dir(self, enh_dir: Path, meta: Dict[str, Any]) -> EnhancementPackMeta:
        pack_meta = EnhancementPackMeta(
            pack_id=str(meta.get("pack_id", "local-gguf")),
            version=str(meta.get("version", "1.0.0")),
            file_path=str(meta["file_path"]),
            sha256=str(meta.get("sha256", "")),
            capabilities=list(meta.get("capabilities", ["typo", "idiom", "missing", "redundant", "word_order", "grammar"])),
        )
        self.enhancement_engine.load_pack(str(enh_dir), pack_meta)
        return pack_meta

    def _start_enh_bg_load(self) -> None:
        if find_llama_server_binary() is None:
            return
        self._enh_auto_loading = True

        def _bg_load() -> None:
            try:
                self.ensure_enhancement_loaded()
            except Exception as exc:
                self._enh_load_error = str(exc)
            finally:
                self._enh_auto_loading = False

        threading.Thread(target=_bg_load, daemon=True).start()

    def activate_enhancement_file(self, enh_dir: Path, gguf_path: Path, sha256: str = "") -> Dict[str, Any]:
        meta = upsert_pack_manifest(enh_dir, gguf_path, compute_hash=False, precomputed_sha256=sha256)
        cfg = self.config_manager.load()
        pack_cfg = cfg["internal_engine"]["enhancement_pack"]
        pack_cfg["enabled"] = True
        pack_cfg["pack_path"] = str(gguf_path)
        pack_cfg["enhancement_mode"] = "verify"
        self.config_manager.save(cfg)
        self._enh_load_error = None
        self._start_enh_bg_load()
        return meta

    def scan_enhancement_dir_on_startup(self, spawn_loader: bool = True) -> Optional[Dict[str, Any]]:
        enh_dir = get_enhancement_dir()
        all_packs, new_packs = sync_enhancement_manifest(enh_dir)
        cfg = self.config_manager.load()
        pack_cfg = cfg["internal_engine"]["enhancement_pack"]

        if new_packs:
            chosen = new_packs[0]
            pack_cfg["enabled"] = True
            pack_cfg["pack_path"] = chosen["file_path"]
            pack_cfg["enhancement_mode"] = "verify"
            self.config_manager.save(cfg)
            self._enh_load_error = None
            if spawn_loader:
                self._start_enh_bg_load()
            return chosen

        saved_name = Path(str(pack_cfg.get("pack_path") or "")).name
        if bool(pack_cfg.get("enabled", False)) and (not saved_name or not any(p["file_name"] == saved_name for p in all_packs)):
            pack_cfg["enabled"] = False
            pack_cfg["pack_path"] = ""
            self.config_manager.save(cfg)
        return None

    def ensure_enhancement_loaded(self) -> bool:
        if self.enhancement_engine.is_available():
            return True
        with self._enh_lock:
            if self.enhancement_engine.is_available():
                return True
            enh_dir = get_enhancement_dir()
            packs = list_installed_packs(enh_dir)
            pack_cfg = self.config_manager.get_internal_engine_config().get("enhancement_pack", {})
            if not packs or not bool(pack_cfg.get("enabled", False)):
                return False
            saved_name = Path(str(pack_cfg.get("pack_path") or "")).name
            meta = next((p for p in packs if p["file_name"] == saved_name), None)
            if meta is None:
                return False
            if find_llama_server_binary() is None:
                raise RuntimeError("未检测到本地推理组件（请先将预编译 llama-server 放入 tools/llama/ 目录）")
            self.load_enhancement_pack_from_dir(enh_dir, meta)
            return True

    def is_activated(self) -> bool:
        cfg = self.config_manager.load()
        key = str(cfg.get("activation", {}).get("license_key", ""))
        return verify_activation_key(key, hash_pool=self.hash_pool)


def create_app(
    state: Optional[AppState] = None,
    session_token: Optional[str] = None,
    auto_load_model: bool = True,
) -> FastAPI:
    app_state = state or AppState()
    configured_token = session_token if session_token is not None else os.environ.get("LOCAL_SESSION_TOKEN", "")

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if auto_load_model and not app_state.engine_ready:
            app_state.initialize()
        yield
        app_state.corrector.unload()
        app_state.enhancement_engine.unload()

    app = FastAPI(title="SpellCheckerApp Local API", version=APP_VERSION, lifespan=lifespan)
    app.state.core = app_state

    @app.middleware("http")
    async def verify_local_token(request: Request, call_next):
        if request.method == "OPTIONS" or request.url.path == "/api/v1/health":
            return await call_next(request)
        if configured_token:
            provided = request.headers.get("X-Local-Token", "")
            if not secrets.compare_digest(provided, configured_token):
                return JSONResponse(status_code=401, content={"detail": "未授权的本地请求"})
        return await call_next(request)

    # 必须注册在 verify_local_token 之后（Starlette LIFO 成为最外层），
    # 严格仅允许 Tauri 本机窗口源与 127.0.0.1 回环源，处理 OPTIONS 预检并携带 CORS 响应头
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^(tauri://localhost|https?://tauri\.localhost|http://127\.0\.0\.1(:\d+)?|http://localhost(:\d+)?)$",
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ---------- 1. 健康探测 ----------
    @app.get("/api/v1/health")
    def health() -> Dict[str, Any]:
        return {
            "status": "ok",
            "app_version": APP_VERSION,
            "engine_ready": app_state.engine_ready,
            "opencc_ready": app_state.opencc_ready,
        }

    # ---------- 2. 离线激活 ----------
    @app.get("/api/v1/activation/status")
    def activation_status() -> Dict[str, Any]:
        cfg = app_state.config_manager.load()
        act = cfg.get("activation", {})
        is_act = verify_activation_key(str(act.get("license_key", "")), hash_pool=app_state.hash_pool)
        dismissed = bool(act.get("skip_prompt_dismissed", False))
        return {
            "is_activated": is_act,
            "skip_prompt_dismissed": dismissed,
            "should_show_modal": (not is_act) and (not dismissed),
            "blog_url": BLOG_CLAIM_URL,
            "onboard_blog_url": ONBOARD_BLOG_URL,
            "about_blog_url": ABOUT_BLOG_URL,
            "tutorial_url": TUTORIAL_URL,
            "github_url": GITHUB_REPO_URL,
        }

    @app.post("/api/v1/activation/verify")
    def activation_verify(req: ActivationVerifyRequest) -> Dict[str, Any]:
        cfg = app_state.config_manager.load()
        if req.action == "dismiss":
            cfg["activation"]["skip_prompt_dismissed"] = True
            app_state.config_manager.save(cfg)
            return {
                "success": True,
                "is_activated": verify_activation_key(
                    str(cfg["activation"].get("license_key", "")), hash_pool=app_state.hash_pool
                ),
                "message": "已跳过首次引导",
            }
        if verify_activation_key(req.license_key, hash_pool=app_state.hash_pool):
            cfg["activation"]["license_key"] = normalize_key(req.license_key)
            cfg["activation"]["skip_prompt_dismissed"] = True
            cfg["activation"]["activated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            app_state.config_manager.save(cfg)
            return {"success": True, "is_activated": True, "message": "激活成功，已去除水印"}
        return {"success": False, "is_activated": False, "message": "激活码无效，请检查后重试"}

    # ---------- 3. 设置读写 ----------
    @app.get("/api/v1/settings")
    def get_settings() -> Dict[str, Any]:
        return {"settings_obj": app_state.config_manager.get_app_settings()}

    @app.put("/api/v1/settings")
    def update_settings(req: SettingsUpdateRequest) -> Dict[str, Any]:
        patch = {k: v for k, v in req.model_dump().items() if v is not None}
        if "ui_language" in patch and patch["ui_language"] not in ("zh-CN", "zh-TW", "zh-HK"):
            raise HTTPException(status_code=400, detail="不支持的界面语言")
        if "theme" in patch and patch["theme"] not in ("system", "light", "dark"):
            raise HTTPException(status_code=400, detail="不支持的主题模式")
        if "font_size" in patch:
            patch["font_size"] = max(13, min(20, int(patch["font_size"])))
        if "default_s2t_rule" in patch and patch["default_s2t_rule"] not in ("s2tw", "s2hk", "s2t"):
            raise HTTPException(status_code=400, detail="不支持的简转繁规则")
        if "default_t2s_rule" in patch and patch["default_t2s_rule"] not in ("tw2s", "hk2s", "t2s"):
            raise HTTPException(status_code=400, detail="不支持的繁转简规则")
        updated = app_state.config_manager.update_app_settings(patch)
        return {"settings_obj": updated}

    # ---------- 4. 文档解析 ----------
    @app.post("/api/v1/doc/parse")
    def parse_doc(req: ParseRequest) -> Dict[str, Any]:
        if req.file_path:
            path = Path(req.file_path)
            if not path.is_file():
                raise HTTPException(status_code=404, detail="文件不存在")
            ext = path.suffix.lower()
            if ext not in SUPPORTED_FORMATS:
                raise HTTPException(
                    status_code=400,
                    detail="当前仅支持 .md / .docx / .txt 格式，如为旧版 .doc 请先在 Word 中另存为 .docx",
                )
            if path.stat().st_size > MAX_RECOMMENDED_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="文件超过建议上限 20 MB，请分段处理以保证流畅体验",
                )
            if ext == ".txt":
                doc = parse_txt_file(path)
            elif ext == ".docx":
                doc = parse_docx_file(path)
            else:
                doc = parse_md_file(path, skip_blockquote=req.skip_blockquote)
            data = doc.to_dict()
            app_state.doc_cache[doc.doc_id] = {"source_path": str(path), "doc": data}
            return data

        if req.raw_content is not None:
            fmt = (req.format or "txt").lower().lstrip(".")
            if fmt in ("md", "markdown"):
                doc = parse_md_text(req.raw_content, skip_blockquote=req.skip_blockquote)
            elif fmt == "txt":
                doc = parse_txt_text(req.raw_content)
            else:
                raise HTTPException(status_code=400, detail="不支持的粘贴文本格式")
            data = doc.to_dict()
            app_state.doc_cache[doc.doc_id] = {"source_path": None, "doc": data}
            return data

        raise HTTPException(status_code=400, detail="必须提供 file_path 或 raw_content")

    # ---------- 5. 三阶段简中校对 ----------
    @app.post("/api/v1/doc/check")
    def check_doc(req: CheckRequest) -> Dict[str, Any]:
        blocks = req.blocks
        if blocks is None and req.doc_id and req.doc_id in app_state.doc_cache:
            blocks = app_state.doc_cache[req.doc_id]["doc"]["blocks"]
        if blocks is None:
            raise HTTPException(status_code=400, detail="必须提供 blocks 或有效 doc_id")

        if not app_state.engine_ready and isinstance(app_state.pipeline.corrector, MacBertOnnxCorrector):
            if not app_state.pipeline.corrector.is_loaded:
                raise HTTPException(
                    status_code=503,
                    detail="未检测到本地校对模型文件（请确认 models/macbert4csc-v1/ 目录完整）",
                )

        custom_typos = req.custom_typos if req.custom_typos is not None else app_state.repo.get_enabled_custom_typo_map()
        whitelist_terms = (
            req.whitelist_terms
            if req.whitelist_terms is not None
            else [r["term"] for r in app_state.repo.list_whitelist()]
        )
        cancel_event = app_state.register_check_job(req.job_id)
        try:
            if req.use_enhancement:
                try:
                    app_state.ensure_enhancement_loaded()
                except Exception as exc:
                    raise HTTPException(status_code=500, detail=f"离线增强模型加载失败：{exc}") from exc

            if cancel_event is not None and cancel_event.is_set():
                return {"issues": [], "elapsed_ms": 0, "cancelled": True}

            max_ratio = float(
                app_state.config_manager.get_internal_engine_config()
                .get("enhancement_pack", {})
                .get("max_edit_ratio", 0.30)
            )
            issues, elapsed_ms = app_state.pipeline.check_blocks(
                blocks=blocks,
                custom_typos=custom_typos,
                whitelist_terms=whitelist_terms,
                max_edit_ratio=max_ratio,
                use_enhancement=req.use_enhancement,
                enhancement_mode=req.enhancement_mode if req.enhancement_mode in ("verify", "full") else "verify",
                cancel_event=cancel_event,
            )
            if cancel_event is not None and cancel_event.is_set():
                return {"issues": [], "elapsed_ms": elapsed_ms, "cancelled": True}
            return {"issues": issues, "elapsed_ms": elapsed_ms}
        finally:
            app_state.clear_check_job(req.job_id)

    @app.post("/api/v1/doc/check/cancel")
    def cancel_check_doc(req: CheckCancelRequest) -> Dict[str, Any]:
        return {"cancelled": app_state.cancel_check_job(req.job_id)}

    # ---------- 6. 双向简繁转换 ----------
    @app.post("/api/v1/convert/run")
    def convert_run(req: ConvertRunRequest) -> Dict[str, Any]:
        blocks = req.blocks
        if blocks is None and req.doc_id and req.doc_id in app_state.doc_cache:
            blocks = app_state.doc_cache[req.doc_id]["doc"]["blocks"]
        if blocks is None:
            raise HTTPException(status_code=400, detail="必须提供 blocks 或有效 doc_id")

        converter = app_state.ensure_converter()
        try:
            result = converter.convert_blocks(
                blocks=blocks,
                direction=req.direction,
                rule=req.rule,
                regional_terms_mode=req.regional_terms_mode,
                skip_blockquote=req.skip_blockquote,
                check_quotes=req.check_quotes,
                db_protected_terms=app_state.repo.list_protected_terms(),
                db_regional_overrides=app_state.repo.list_regional_overrides(),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return result

    # ---------- 7. 简繁混用残留扫描 ----------
    @app.post("/api/v1/convert/check-mixed")
    def check_mixed(req: CheckMixedRequest) -> Dict[str, Any]:
        scanner = app_state.ensure_mixed_scanner()
        return scanner.scan_blocks(req.current_blocks, direction=req.direction, rule=req.rule)

    # ---------- 8. 多格式非破坏性导出 ----------
    @app.post("/api/v1/doc/export")
    def export_doc(req: ExportRequest) -> Dict[str, Any]:
        cached = app_state.doc_cache.get(req.doc_id) if req.doc_id else None
        fmt = (req.format or (cached["doc"]["format"] if cached else Path(req.target_path).suffix.lstrip(".") or "txt")).lower().lstrip(".")
        blocks = req.final_blocks if req.final_blocks is not None else (cached["doc"]["blocks"] if cached else ([] if fmt in ("html", "htm") and req.html_content is not None else None))
        if blocks is None:
            raise HTTPException(status_code=400, detail="必须提供 final_blocks 或有效 doc_id")

        src_path = req.source_path or (cached["source_path"] if cached else None)
        line_ending = req.line_ending or (cached["doc"]["line_ending"] if cached else "\n")

        try:
            count = export_document(
                format_name=fmt,
                target_path=req.target_path,
                blocks=blocks,
                accepted_items=req.accepted_items,
                export_mode=req.export_mode,
                source_path=src_path,
                target_encoding=req.target_encoding,
                line_ending=line_ending,
                preserve_line_ending=bool(app_state.config_manager.get_app_settings().get("preserve_line_ending", True)),
                converted_blocks=req.converted_blocks,
                html_content=req.html_content,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except UnicodeEncodeError as exc:
            raise HTTPException(
                status_code=400,
                detail="当前目标编码无法保存全部字符，建议升级保存为通用编码（UTF-8）",
            ) from exc

        return {"success": True, "output_path": req.target_path, "modified_count": count}

    # ---------- 9. 词库与规则 CRUD / 导入导出 / 重置 ----------
    @app.get("/api/v1/dict/all")
    def dict_all(search: str = "") -> Dict[str, Any]:
        return {
            "whitelist_terms": app_state.repo.list_whitelist(search=search),
            "custom_typos": app_state.repo.list_custom_typos(search=search),
            "convert_protected_terms": app_state.repo.list_protected_terms(search=search),
            "convert_regional_overrides": app_state.repo.list_regional_overrides(),
        }

    @app.post("/api/v1/dict/item")
    def dict_upsert_item(req: DictItemRequest) -> Dict[str, Any]:
        try:
            if req.dict_type == "whitelist":
                item = app_state.repo.add_whitelist(req.term or "", req.category)
            elif req.dict_type == "custom_typo":
                item = app_state.repo.upsert_custom_typo(req.wrong_term or "", req.right_term or "", req.enabled)
            elif req.dict_type == "protected":
                item = app_state.repo.upsert_protected_term(
                    req.source_term or "",
                    req.target_term or req.source_term or "",
                    req.direction,
                    req.region,
                    req.category,
                    req.enabled,
                )
            elif req.dict_type == "regional":
                item = app_state.repo.upsert_regional_override(
                    req.source_term or "",
                    req.target_term or "",
                    req.direction,
                    req.region,
                    req.action_mode,
                )
            else:
                raise HTTPException(status_code=400, detail="未知词库类型")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"item": item}

    @app.delete("/api/v1/dict/{dict_type}/{item_id}")
    def dict_delete_item(dict_type: str, item_id: int) -> Dict[str, Any]:
        if dict_type == "whitelist":
            ok = app_state.repo.delete_whitelist(term_id=item_id)
        elif dict_type == "custom_typo":
            ok = app_state.repo.delete_custom_typo(item_id)
        elif dict_type == "protected":
            ok = app_state.repo.delete_protected_term(item_id)
        elif dict_type == "regional":
            ok = app_state.repo.delete_regional_override(item_id)
        else:
            raise HTTPException(status_code=400, detail="未知词库类型")
        if not ok:
            raise HTTPException(status_code=404, detail="词条不存在")
        return {"success": True}

    @app.get("/api/v1/dict/export")
    def dict_export() -> Dict[str, Any]:
        return app_state.repo.export_all_dicts()

    @app.post("/api/v1/dict/export-file")
    def dict_export_file(req: DictExportFileRequest) -> Dict[str, Any]:
        import json as _json
        target = Path(req.target_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        data = app_state.repo.export_all_dicts()
        target.write_text(_json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return {"success": True, "output_path": str(target)}

    @app.post("/api/v1/dict/import")
    def dict_import(req: DictImportRequest) -> Dict[str, Any]:
        counts = app_state.repo.import_all_dicts(req.payload)
        return {"success": True, "imported": counts}

    @app.post("/api/v1/dict/reset")
    def dict_reset() -> Dict[str, Any]:
        app_state.repo.reset_to_builtin_defaults()
        return {"success": True}

    # ---------- 10. 手动只读更新检查 ----------
    @app.post("/api/v1/update/check")
    def update_check(req: UpdateCheckRequest) -> Dict[str, Any]:
        return check_for_update(custom_url=req.custom_url)

    @app.post("/api/v1/update/patch/download")
    def update_patch_download(req: UpdatePatchDownloadRequest) -> Dict[str, Any]:
        try:
            return app_state.patch_downloader.start_download(
                version=req.version,
                patch_url=req.patch_url,
                patch_sha256=req.patch_sha256,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/v1/update/patch/status")
    def update_patch_status() -> Dict[str, Any]:
        return app_state.patch_downloader.get_status()

    @app.post("/api/v1/update/patch/cancel")
    def update_patch_cancel() -> Dict[str, Any]:
        return app_state.patch_downloader.cancel_download()

    # ---------- 11. 通用 .gguf 离线增强包接口（多包共存、互斥启用） ----------
    def _build_base_model_info() -> Dict[str, Any]:
        cfg = app_state.config_manager.get_internal_engine_config()
        active_id = str(cfg.get("active_model_id", "macbert4csc-v1"))
        model_dir = get_models_dir() / active_id
        onnx_path = model_dir / "model.onnx"
        size_bytes = onnx_path.stat().st_size if onnx_path.is_file() else 0
        return {
            "id": active_id,
            "name": active_id,
            "size_bytes": size_bytes,
            "ready": bool(app_state.engine_ready),
        }

    def _build_enhancement_status() -> Dict[str, Any]:
        enh_dir = get_enhancement_dir()
        raw_packs = list_installed_packs(enh_dir)
        cfg = app_state.config_manager.get_internal_engine_config()
        pack_cfg = cfg.get("enhancement_pack", {})
        cfg_enabled = bool(pack_cfg.get("enabled", False))
        saved_name = Path(str(pack_cfg.get("pack_path") or "")).name
        runtime_bin = find_llama_server_binary()
        loaded_meta = getattr(app_state.enhancement_engine, "active_meta", None)
        loaded_name = Path(loaded_meta.file_path).name if loaded_meta is not None else ""
        engine_alive = app_state.enhancement_engine.is_available()

        mode = str(pack_cfg.get("enhancement_mode", "verify"))
        if mode not in ("verify", "full"):
            mode = "verify"

        packs_out: List[Dict[str, Any]] = []
        active_pack: Optional[Dict[str, Any]] = None
        for p in raw_packs:
            is_en = cfg_enabled and bool(saved_name) and p["file_name"] == saved_name
            is_loaded = engine_alive and bool(loaded_name) and p["file_name"] == loaded_name
            entry = {
                "pack_id": p.get("pack_id"),
                "version": p.get("version"),
                "file_name": p.get("file_name"),
                "size_bytes": p.get("size_bytes", 0),
                "sha256": p.get("sha256", ""),
                "enabled": is_en,
                "runtime_loaded": is_loaded,
            }
            packs_out.append(entry)
            if is_en:
                active_pack = entry

        installed_names = {str(p.get("file_name", "")) for p in packs_out}
        mirrors_out: List[Dict[str, Any]] = []
        for m in app_state.config_manager.get_model_mirrors():
            fname = str(m.get("file_name") or "").strip()
            mirrors_out.append({
                "id": str(m.get("id") or fname),
                "name": str(m.get("name") or fname),
                "file_name": fname,
                "size_bytes": int(m.get("size_bytes") or 0),
                "sha256": str(m.get("sha256") or ""),
                "download_url": str(m.get("download_url") or ""),
                "installed": fname in installed_names,
            })

        primary = active_pack or (packs_out[0] if packs_out else None)
        return {
            "feature_enabled": True,
            "llama_runtime_found": runtime_bin is not None,
            "base_model": _build_base_model_info(),
            "packs": packs_out,
            "mirrors": mirrors_out,
            "download": app_state.model_downloader.get_status(),
            "installed": len(packs_out) > 0,
            "enabled": active_pack is not None,
            "runtime_loaded": bool(active_pack and active_pack["runtime_loaded"]),
            "loading": bool(app_state._enh_auto_loading),
            "load_error": app_state._enh_load_error,
            "enhancement_mode": mode,
            "pack_meta": {
                "pack_id": primary["pack_id"],
                "version": primary["version"],
                "file_name": primary["file_name"],
                "size_bytes": primary["size_bytes"],
                "sha256": primary["sha256"],
            } if primary else None,
        }

    @app.get("/api/v1/engine/enhancement/status")
    def enhancement_status() -> Dict[str, Any]:
        return _build_enhancement_status()

    @app.post("/api/v1/engine/enhancement/download")
    def enhancement_download(req: EnhancementDownloadRequest) -> Dict[str, Any]:
        mirrors = app_state.config_manager.get_model_mirrors()
        spec = next((m for m in mirrors if str(m.get("id")) == req.model_id), None)
        if spec is None:
            raise HTTPException(status_code=404, detail="未找到指定的模型镜像配置")
        enh_dir = get_enhancement_dir()

        def _on_done(dst_path: Path, sha256: str) -> None:
            app_state.activate_enhancement_file(enh_dir, dst_path, sha256=sha256)

        try:
            dl_state = app_state.model_downloader.start(spec, enh_dir, on_complete=_on_done)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"success": True, "download": dl_state, "status": _build_enhancement_status()}

    @app.post("/api/v1/engine/enhancement/download/cancel")
    def enhancement_download_cancel() -> Dict[str, Any]:
        ok = app_state.model_downloader.cancel()
        return {"cancelled": ok, "status": _build_enhancement_status()}

    @app.post("/api/v1/engine/enhancement/open-dir")
    def enhancement_open_dir() -> Dict[str, Any]:
        import subprocess as _sp
        enh_dir = get_enhancement_dir()
        enh_dir.mkdir(parents=True, exist_ok=True)
        try:
            if os.name == "nt":
                os.startfile(str(enh_dir))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                _sp.Popen(["open", str(enh_dir)])
            else:
                _sp.Popen(["xdg-open", str(enh_dir)])
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"无法打开增强包目录：{exc}") from exc
        return {"success": True, "path": str(enh_dir)}

    def _prepare_import_target(pack_file_path: str) -> tuple[Path, Path, Path]:
        src = Path(pack_file_path)
        if not src.is_file():
            raise HTTPException(status_code=404, detail="选择的增强包文件不存在")
        if src.suffix.lower() != ".gguf":
            raise HTTPException(status_code=400, detail="仅支持导入 .gguf 格式的离线增强包")
        if not has_valid_gguf_magic(src):
            raise HTTPException(status_code=400, detail="所选文件不是有效的 .gguf 模型（缺少 GGUF 文件头）")

        enh_dir = get_enhancement_dir()
        enh_dir.mkdir(parents=True, exist_ok=True)
        dst = enh_dir / src.name

        dl_state = app_state.model_downloader.get_status()
        if dl_state.get("status") in ("downloading", "verifying") and dl_state.get("file_name") == dst.name:
            raise HTTPException(status_code=409, detail="该模型正在下载中，请先取消下载后再手动导入")

        # 清理同名取消下载遗留的 .part 临时分片，立即释放磁盘空间
        part_path = enh_dir / f"{dst.name}.part"
        if part_path.is_file():
            try:
                part_path.unlink(missing_ok=True)
            except OSError:
                pass

        # 目标磁盘空间预检（因先写入 .importing 临时文件再原子替换，需预留完整源文件大小 + 100 MB 缓冲）
        if src.resolve() != dst.resolve():
            src_size = src.stat().st_size
            need_bytes = src_size + 100 * 1024 * 1024
            free_bytes = shutil.disk_usage(enh_dir).free
            if free_bytes < need_bytes:
                free_gb = free_bytes / (1024 ** 3)
                need_gb = need_bytes / (1024 ** 3)
                raise HTTPException(
                    status_code=400,
                    detail=f"目标磁盘空间不足（可用 {free_gb:.2f} GB，至少需要 {need_gb:.2f} GB），请清理空间或将增强包目录改到其他磁盘",
                )
        return src, dst, enh_dir

    def _run_import_core(src: Path, dst: Path, enh_dir: Path, progress_cb: Any = None) -> Dict[str, Any]:
        cfg = app_state.config_manager.load()
        saved_name = Path(str(cfg["internal_engine"]["enhancement_pack"].get("pack_path") or "")).name
        if src.resolve() != dst.resolve():
            with app_state._enh_lock:
                if saved_name == dst.name and app_state.enhancement_engine.is_available():
                    app_state.enhancement_engine.unload()
        sha = copy_and_hash_gguf(src, dst, progress_cb=progress_cb)
        meta = upsert_pack_manifest(enh_dir, dst, compute_hash=False, precomputed_sha256=sha)
        cfg = app_state.config_manager.load()
        if not bool(cfg["internal_engine"]["enhancement_pack"].get("enabled", False)):
            cfg["internal_engine"]["enhancement_pack"]["pack_path"] = str(dst)
            app_state.config_manager.save(cfg)
        return meta

    @app.post("/api/v1/engine/enhancement/import")
    def enhancement_import(req: EnhancementImportRequest) -> Dict[str, Any]:
        if app_state.model_importer.is_busy():
            raise HTTPException(status_code=409, detail="已有模型正在导入，请等待完成后再试")
        src, dst, enh_dir = _prepare_import_target(req.pack_file_path)
        try:
            meta = _run_import_core(src, dst, enh_dir)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"导入增强包失败：{exc}") from exc
        return {"success": True, "pack_meta": meta, "status": _build_enhancement_status()}

    @app.post("/api/v1/engine/enhancement/import/start")
    def enhancement_import_start(req: EnhancementImportRequest) -> Dict[str, Any]:
        if app_state.model_importer.is_busy():
            raise HTTPException(status_code=409, detail="已有模型正在导入，请等待完成后再试")
        src, dst, enh_dir = _prepare_import_target(req.pack_file_path)
        total_bytes = src.stat().st_size
        imp_state = app_state.model_importer.start(
            file_name=dst.name,
            total_bytes=total_bytes,
            work_fn=lambda cb: _run_import_core(src, dst, enh_dir, progress_cb=cb),
        )
        return {"success": True, "import": imp_state}

    @app.get("/api/v1/engine/enhancement/import/status")
    def enhancement_import_status() -> Dict[str, Any]:
        imp = app_state.model_importer.get_status()
        out: Dict[str, Any] = {"import": imp}
        if imp.get("status") == "done":
            out["status"] = _build_enhancement_status()
        return out

    @app.post("/api/v1/engine/enhancement/toggle")
    def enhancement_toggle(req: EnhancementToggleRequest) -> Dict[str, Any]:
        enh_dir = get_enhancement_dir()
        packs = list_installed_packs(enh_dir)
        cfg = app_state.config_manager.load()
        pack_cfg = cfg["internal_engine"]["enhancement_pack"]
        saved_name = Path(str(pack_cfg.get("pack_path") or "")).name

        if not req.enabled:
            target_name = Path(req.file_name).name if req.file_name else saved_name
            with app_state._enh_lock:
                if not req.file_name or target_name == saved_name:
                    app_state.enhancement_engine.unload()
                    pack_cfg["enabled"] = False
                    app_state.config_manager.save(cfg)
            return {"success": True, "status": _build_enhancement_status()}

        if not packs:
            raise HTTPException(status_code=400, detail="尚未导入 .gguf 增强包")
        want_name = Path(req.file_name).name if req.file_name else saved_name
        meta = next((p for p in packs if p["file_name"] == want_name), None) or (packs[0] if not req.file_name else None)
        if meta is None:
            raise HTTPException(status_code=404, detail="指定的增强包不存在")
        if find_llama_server_binary() is None and not app_state.enhancement_engine.is_available():
            raise HTTPException(
                status_code=400,
                detail="未检测到本地推理组件（请先将预编译 llama-server 放入 tools/llama/ 目录）",
            )
        # 互斥启用：先卸载其他已加载的大模型，再加载选中的增强包，仅保留基础小模型常驻，并默认切为深度校对模式
        with app_state._enh_lock:
            try:
                pack_meta = app_state.load_enhancement_pack_from_dir(enh_dir, meta)
            except Exception as exc:
                app_state._enh_load_error = str(exc)
                raise HTTPException(status_code=500, detail=str(exc)) from exc
            app_state._enh_load_error = None
            pack_cfg["enabled"] = True
            pack_cfg["pack_path"] = pack_meta.file_path
            pack_cfg["enhancement_mode"] = "verify"
            app_state.config_manager.save(cfg)
        return {"success": True, "status": _build_enhancement_status()}

    @app.post("/api/v1/engine/enhancement/mode")
    def enhancement_set_mode(req: EnhancementModeRequest) -> Dict[str, Any]:
        if req.enhancement_mode not in ("verify", "full"):
            raise HTTPException(status_code=400, detail="不支持的增强校对模式")
        cfg = app_state.config_manager.load()
        cfg["internal_engine"]["enhancement_pack"]["enhancement_mode"] = req.enhancement_mode
        app_state.config_manager.save(cfg)
        return {"success": True, "status": _build_enhancement_status()}

    @app.delete("/api/v1/engine/enhancement")
    def enhancement_remove(file_name: Optional[str] = None) -> Dict[str, Any]:
        enh_dir = get_enhancement_dir()
        cfg = app_state.config_manager.load()
        pack_cfg = cfg["internal_engine"]["enhancement_pack"]
        saved_name = Path(str(pack_cfg.get("pack_path") or "")).name

        if file_name:
            safe_name = Path(file_name).name
            target = enh_dir / safe_name
            with app_state._enh_lock:
                if saved_name == safe_name:
                    app_state.enhancement_engine.unload()
                    pack_cfg["enabled"] = False
                    pack_cfg["pack_path"] = ""
                    app_state.config_manager.save(cfg)
            if target.exists():
                try:
                    move_file_to_trash(target)
                except Exception as exc:
                    raise HTTPException(status_code=500, detail=str(exc)) from exc
            remove_pack_manifest_entry(enh_dir, safe_name)
            return {"success": True, "moved_to_trash": True, "status": _build_enhancement_status()}

        with app_state._enh_lock:
            app_state.enhancement_engine.unload()
        if enh_dir.is_dir():
            for f in list(enh_dir.glob("*.gguf")):
                try:
                    move_file_to_trash(f)
                except Exception as exc:
                    raise HTTPException(status_code=500, detail=str(exc)) from exc
            (enh_dir / "pack_manifest.json").unlink(missing_ok=True)
            (enh_dir / "packs_manifest.json").unlink(missing_ok=True)
        pack_cfg["enabled"] = False
        pack_cfg["pack_path"] = ""
        app_state.config_manager.save(cfg)
        return {"success": True, "moved_to_trash": True, "status": _build_enhancement_status()}

    return app


app = create_app()
