"""通用 .gguf 离线增强包与防幻觉 diff_guard 完整单元测试（100% 离线）。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import List

import pytest
from fastapi.testclient import TestClient

from app.engine.base_corrector import BaseCorrector, CorrectionItem
from app.engine.diff_guard import build_corrections_from_diff, compute_edit_ratio
from app.engine.llama_enhancement import LlamaCppEnhancementEngine, _is_punctuation_only_edit
from app.engine.pipeline import SpellCheckPipeline
from app.main import AppState, create_app
from app.parsers.txt_parser import parse_txt_text
from app.storage.config_manager import ConfigManager
from app.storage.sqlite_repo import SQLiteRepository


def test_diff_guard_four_edit_types_and_circuit_breaker() -> None:
    # 1. insert（漏字 -> auto_applicable=False）
    ins = build_corrections_from_diff("我们今天去公园散步了。", "我们今天去大公园散步了。")
    assert len(ins) == 1 and ins[0].edit_type == "insert" and ins[0].category == "missing"
    assert ins[0].auto_applicable is False

    # 2. delete（多字 -> auto_applicable=False）
    dels = build_corrections_from_diff("这个软件非常的非常稳定。", "这个软件非常稳定。")
    assert dels and any(i.edit_type == "delete" and i.auto_applicable is False for i in dels)

    # 3. reorder（邻字倒置 -> auto_applicable=False）
    reord = build_corrections_from_diff("请仔细检查这个题问所在的位置。", "请仔细检查这个问题所在的位置。")
    assert len(reord) == 1 and reord[0].edit_type == "reorder" and reord[0].category == "word_order"
    assert reord[0].auto_applicable is False

    # 4. 熔断保护（单句改动 > 30% -> 整句丢弃）
    assert compute_edit_ratio("一二三四五六", "甲乙丙丁戊己") > 0.30
    assert build_corrections_from_diff("一二三四五六", "甲乙丙丁戊己", max_edit_ratio=0.30) == []


def test_llama_engine_rejects_non_loopback_endpoint() -> None:
    eng = LlamaCppEnhancementEngine()
    with pytest.raises(ValueError):
        eng.attach_local_endpoint("https://example.com")


def test_llama_enhancement_verify_and_full_modes() -> None:
    class MockChatHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            msgs = body.get("messages", [])
            sys_msg = msgs[0]["content"]
            usr_msg = msgs[1]["content"]

            if "复核员" in sys_msg:
                # 判定「本→杰」（老本杰明）为误报，判定「映→影」为真错字
                ans = "NO" if "老本杰明" in usr_msg else "YES"
            elif "初筛员" in sys_msg:
                # 模拟两阶段初筛：标记全部句子进入精修阶段
                ans = "1,2,3"
            else:
                # 模拟深度校对（含 <think> 标签剥离测试与漏字补入）
                if "今天去公园" in usr_msg:
                    ans = "<think>检查完毕</think>我们今天去大公园散步了。"
                else:
                    ans = "NO_CHANGE"

            resp = json.dumps({"choices": [{"message": {"content": ans}}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

    server = HTTPServer(("127.0.0.1", 0), MockChatHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        eng = LlamaCppEnhancementEngine()
        eng.attach_local_endpoint(f"http://127.0.0.1:{port}", api_key="test-key")

        class FirstPassMock(BaseCorrector):
            def load(self, model_dir: str, provider: str = "CPUExecutionProvider") -> None:
                return None

            def unload(self) -> None:
                return None

            def check_batch(self, sentences: List[str]) -> List[List[CorrectionItem]]:
                out = []
                for s in sentences:
                    items = []
                    if "老本杰明" in s:
                        idx = s.index("本")
                        items.append(CorrectionItem(idx, idx + 1, "本", "杰", 0.91, "high"))
                    if "电映" in s:
                        idx = s.index("映")
                        items.append(CorrectionItem(idx, idx + 1, "映", "影", 0.95, "high"))
                    out.append(items)
                return out

        pipe = SpellCheckPipeline(corrector=FirstPassMock(), enhancement_engine=eng)
        doc = parse_txt_text("老本杰明走进房间。他去看电映。我们今天去公园散步了。")

        # 1. verify 复核模式：剔除「老本杰明」误报，保留「电映→影」真错字
        issues_v, _ = pipe.check_blocks(
            [b.to_dict() for b in doc.blocks],
            use_enhancement=True,
            enhancement_mode="verify",
        )
        pairs_v = {(i["original"], i["suggested"]) for i in issues_v}
        assert ("本", "杰") not in pairs_v
        assert ("映", "影") in pairs_v

        # 2. full 深度校对模式：额外检出漏字 insert（auto_applicable=False）
        issues_f, _ = pipe.check_blocks(
            [b.to_dict() for b in doc.blocks],
            use_enhancement=True,
            enhancement_mode="full",
        )
        assert any(i["edit_type"] == "insert" and i["suggested"] == "大" and i["auto_applicable"] is False for i in issues_f)
    finally:
        server.shutdown()
        server.server_close()


def test_enhancement_rest_api_lifecycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    models_root = tmp_path / "models"
    enh_dir = models_root / "enhancement"
    data_dir = tmp_path / "data"
    monkeypatch.setenv("APP_MODELS_DIR", str(models_root))
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))

    cfg = ConfigManager(data_dir=data_dir)
    repo = SQLiteRepository(db_path=data_dir / "custom_dict.db")
    state = AppState(config_manager=cfg, repo=repo)
    app = create_app(state=state, session_token="tok", auto_load_model=False)
    client = TestClient(app)
    headers = {"X-Local-Token": "tok"}

    # 拒绝非 .gguf 文件
    bad_file = tmp_path / "fake.bin"
    bad_file.write_bytes(b"abc")
    assert client.post("/api/v1/engine/enhancement/import", json={"pack_file_path": str(bad_file)}, headers=headers).status_code == 400

    # 导入 .gguf 并自动生成含 SHA-256 的 packs_manifest.json
    gguf_src = tmp_path / "demo-model-q4.gguf"
    gguf_src.write_bytes(b"GGUF_FAKE_TEST_WEIGHTS")
    r_imp = client.post("/api/v1/engine/enhancement/import", json={"pack_file_path": str(gguf_src)}, headers=headers)
    assert r_imp.status_code == 200
    body = r_imp.json()
    assert body["success"] is True
    assert len(body["pack_meta"]["sha256"]) == 64
    assert (enh_dir / "packs_manifest.json").is_file()
    assert (enh_dir / "demo-model-q4.gguf").is_file()

    # 导入第二个 .gguf 应共存（不删除第一个）
    gguf_src2 = tmp_path / "second-model-q4.gguf"
    gguf_src2.write_bytes(b"GGUF_SECOND_WEIGHTS")
    r_imp2 = client.post("/api/v1/engine/enhancement/import", json={"pack_file_path": str(gguf_src2)}, headers=headers)
    assert r_imp2.status_code == 200
    assert (enh_dir / "demo-model-q4.gguf").is_file()
    assert (enh_dir / "second-model-q4.gguf").is_file()

    # 互斥启用：启用第二个时第一个自动变为未启用
    monkeypatch.setattr("app.main.find_llama_server_binary", lambda: tmp_path / "llama-server.exe")
    loaded_names: List[str] = []

    class FakeMultiEngine(LlamaCppEnhancementEngine):
        def __init__(self) -> None:
            super().__init__()
            self._alive = False

        def is_available(self) -> bool:
            return self._alive

        def load_pack(self, pack_dir: str, meta) -> None:  # noqa: ANN001
            loaded_names.append(Path(meta.file_path).name)
            self._loaded_meta = meta
            self._alive = True

        def unload(self) -> None:
            self._alive = False
            self._loaded_meta = None

    state.enhancement_engine = FakeMultiEngine()
    r_en1 = client.post("/api/v1/engine/enhancement/toggle", json={"enabled": True, "file_name": "demo-model-q4.gguf"}, headers=headers)
    assert r_en1.status_code == 200
    by_name1 = {p["file_name"]: p["enabled"] for p in r_en1.json()["status"]["packs"]}
    assert by_name1 == {"demo-model-q4.gguf": True, "second-model-q4.gguf": False}

    r_en2 = client.post("/api/v1/engine/enhancement/toggle", json={"enabled": True, "file_name": "second-model-q4.gguf"}, headers=headers)
    assert r_en2.status_code == 200
    by_name2 = {p["file_name"]: p["enabled"] for p in r_en2.json()["status"]["packs"]}
    assert by_name2 == {"demo-model-q4.gguf": False, "second-model-q4.gguf": True}

    # 按文件名仅移除第一个（验证走回收站函数），第二个保持启用
    trashed_files: List[str] = []

    def _fake_trash(p: Path) -> None:
        trashed_files.append(p.name)
        p.unlink(missing_ok=True)

    monkeypatch.setattr("app.main.move_file_to_trash", _fake_trash)
    r_del1 = client.delete("/api/v1/engine/enhancement?file_name=demo-model-q4.gguf", headers=headers)
    assert r_del1.status_code == 200 and r_del1.json()["moved_to_trash"] is True
    assert trashed_files == ["demo-model-q4.gguf"]
    by_name3 = {p["file_name"]: p["enabled"] for p in r_del1.json()["status"]["packs"]}
    assert by_name3 == {"second-model-q4.gguf": True}
    assert not (enh_dir / "demo-model-q4.gguf").exists()
    assert (enh_dir / "second-model-q4.gguf").is_file()

    # 停用接口正常
    r_off = client.post("/api/v1/engine/enhancement/toggle", json={"enabled": False}, headers=headers)
    assert r_off.status_code == 200
    assert r_off.json()["status"]["enabled"] is False

    # enhancement_mode 持久化到 config.json
    r_mode = client.post("/api/v1/engine/enhancement/mode", json={"enhancement_mode": "full"}, headers=headers)
    assert r_mode.status_code == 200
    assert r_mode.json()["status"]["enhancement_mode"] == "full"
    assert cfg.get_internal_engine_config()["enhancement_pack"]["enhancement_mode"] == "full"
    assert client.post("/api/v1/engine/enhancement/mode", json={"enhancement_mode": "bad"}, headers=headers).status_code == 400

    # 无参移除清理全部 enhancement 文件
    r_del = client.delete("/api/v1/engine/enhancement", headers=headers)
    assert r_del.status_code == 200 and r_del.json()["status"]["installed"] is False
    assert not (enh_dir / "second-model-q4.gguf").exists()


def test_punctuation_only_edits_are_filtered_in_full_mode() -> None:
    assert _is_punctuation_only_edit("", "”") is True
    assert _is_punctuation_only_edit("”", "“") is True
    assert _is_punctuation_only_edit("，", "。") is True
    assert _is_punctuation_only_edit("", "条") is False
    assert _is_punctuation_only_edit("的", "地") is False

    class QuoteMutatingHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:
            resp = json.dumps({
                "choices": [{"message": {"content": "”莉莉，家里的稻草还有多少了？“哈尼的父亲说道。"}}]
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

    server = HTTPServer(("127.0.0.1", 0), QuoteMutatingHandler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        eng = LlamaCppEnhancementEngine()
        eng.attach_local_endpoint(f"http://127.0.0.1:{port}")
        res = eng.refine_sentences(["“莉莉，家里的稻草还有多少了？”哈尼的父亲说道。"], [0])
        assert res == {}
    finally:
        server.shutdown()
        server.server_close()


def test_enhancement_lazy_autoload_on_check_doc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    models_root = tmp_path / "models"
    enh_dir = models_root / "enhancement"
    enh_dir.mkdir(parents=True, exist_ok=True)
    gguf = enh_dir / "dummy.gguf"
    gguf.write_bytes(b"GGUF_FAKE")
    data_dir = tmp_path / "data"
    monkeypatch.setenv("APP_MODELS_DIR", str(models_root))
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setattr("app.main.find_llama_server_binary", lambda: tmp_path / "llama-server.exe")

    cfg = ConfigManager(data_dir=data_dir)
    c = cfg.load()
    c["internal_engine"]["enhancement_pack"]["enabled"] = True
    c["internal_engine"]["enhancement_pack"]["pack_path"] = str(gguf)
    cfg.save(c)

    repo = SQLiteRepository(db_path=data_dir / "custom_dict.db")
    state = AppState(config_manager=cfg, repo=repo)

    class DummyCorrector(BaseCorrector):
        def load(self, model_dir: str, provider: str = "CPUExecutionProvider") -> None:
            return None

        def unload(self) -> None:
            return None

        def check_batch(self, sentences: List[str]) -> List[List[CorrectionItem]]:
            return [[] for _ in sentences]

    load_calls: List[str] = []

    class LazyEnhEngine(LlamaCppEnhancementEngine):
        def __init__(self) -> None:
            super().__init__()
            self._loaded_flag = False

        def is_available(self) -> bool:
            return self._loaded_flag

        def load_pack(self, pack_dir: str, meta) -> None:  # noqa: ANN001
            load_calls.append(meta.file_path)
            self._loaded_flag = True

    state.corrector = DummyCorrector()
    state.pipeline.corrector = state.corrector
    state.engine_ready = True
    state.enhancement_engine = LazyEnhEngine()
    state.pipeline.enhancement_engine = state.enhancement_engine

    app = create_app(state=state, session_token="tok", auto_load_model=False)
    client = TestClient(app)
    headers = {"X-Local-Token": "tok"}

    r = client.post(
        "/api/v1/doc/check",
        json={"blocks": [{"block_id": 0, "type": "paragraph", "raw_text": "今天天气不错。", "check_text": "今天天气不错。"}], "use_enhancement": True, "enhancement_mode": "full"},
        headers=headers,
    )
    assert r.status_code == 200
    assert load_calls == [str(gguf)]


def test_cancel_check_doc_stops_refine_loop() -> None:
    ev = threading.Event()
    calls: List[int] = []

    class SlowEngine(LlamaCppEnhancementEngine):
        def is_available(self) -> bool:
            return True

        def _chat(self, system_prompt: str, user_prompt: str, max_tokens: int = 512) -> str:
            calls.append(len(calls))
            ev.set()
            return "NO_CHANGE"

    eng = SlowEngine()
    res = eng.refine_sentences(["第一句长度够了。", "第二句长度够了。"], [0, 1], cancel_event=ev)
    assert res == {}
    assert len(calls) == 1

    # 3 句以上先走批初筛，在初筛阶段取消也应立即退出
    ev2 = threading.Event()
    calls2: List[int] = []

    class SlowScanEngine(LlamaCppEnhancementEngine):
        def is_available(self) -> bool:
            return True

        def _chat(self, system_prompt: str, user_prompt: str, max_tokens: int = 512) -> str:
            calls2.append(len(calls2))
            ev2.set()
            return "1,2,3"

    eng2 = SlowScanEngine()
    res2 = eng2.refine_sentences(["第一句长度够了。", "第二句长度够了。", "第三句长度够了。"], [0, 1, 2], cancel_event=ev2)
    assert res2 == {}
    assert len(calls2) == 1


def test_two_stage_scan_helpers_and_lru_cache() -> None:
    from app.engine.llama_enhancement import _chunk_indexed_sentences, _is_trivial_sentence, _parse_scan_indices

    assert _is_trivial_sentence("嗯。") is True
    assert _is_trivial_sentence("好呀！") is True
    assert _is_trivial_sentence("今天天气真不错。") is False

    assert _parse_scan_indices("NONE", 4) == []
    assert _parse_scan_indices("2, 4", 4) == [1, 3]
    assert _parse_scan_indices("乱七八糟", 3) == [0, 1, 2]

    chunks = _chunk_indexed_sentences([(0, "一" * 150), (1, "二" * 150), (2, "三" * 20)], max_chars=280, max_count=4)
    assert len(chunks) == 2

    chat_calls: List[str] = []

    class CachingEngine(LlamaCppEnhancementEngine):
        def is_available(self) -> bool:
            return True

        def _chat(self, system_prompt: str, user_prompt: str, max_tokens: int = 512) -> str:
            chat_calls.append("scan" if "初筛员" in system_prompt else "rewrite")
            if "初筛员" in system_prompt:
                return "2"
            return "他们决定明天去看电影。"

    eng = CachingEngine()
    sents = ["嗯。", "今天天气非常晴朗适合出门散步。", "他们决定明天去看电映。", "一切看起来都很正常没有问题。"]
    r1 = eng.refine_sentences(sents, [0, 1, 2, 3])
    assert chat_calls == ["scan", "rewrite"]
    assert 2 in r1 and r1[2][0].original == "映" and r1[2][0].suggested == "影"

    # 第二次执行完全命中 LRU 缓存，0 次模型调用
    chat_calls.clear()
    r2 = eng.refine_sentences(sents, [0, 1, 2, 3])
    assert chat_calls == []
    assert 2 in r2 and r2[2][0].suggested == "影"


def test_get_enhancement_dir_avoids_program_files_when_installed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from app.storage.config_manager import get_default_base_dir, get_enhancement_dir

    monkeypatch.delenv("APP_ENHANCEMENT_DIR", raising=False)
    monkeypatch.setenv("APP_MODELS_DIR", r"C:\Program Files\SpellCheckerApp\models")
    monkeypatch.delenv("APP_DATA_DIR", raising=False)
    assert get_enhancement_dir() == get_default_base_dir() / "models" / "enhancement"

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    assert get_enhancement_dir() == Path(r"C:\Program Files\SpellCheckerApp\models") / "enhancement"

    custom = tmp_path / "custom_enh"
    monkeypatch.setenv("APP_ENHANCEMENT_DIR", str(custom))
    assert get_enhancement_dir() == custom

    state = AppState()
    reg_ev = state.register_check_job("job-abc")
    assert reg_ev is not None and not reg_ev.is_set()
    assert state.cancel_check_job("job-abc") is True
    assert reg_ev.is_set()
    assert state.cancel_check_job("job-missing") is False
    state.clear_check_job("job-abc")
    assert state.cancel_check_job("job-abc") is False


def test_non_auto_applicable_enhancement_items_stay_low_level() -> None:
    sent = "今天我们在学校门口看见了么言影一起走路回家的故事确实非常有趣。"
    i_lm = sent.index("了么")
    i_y = sent.index("言")
    i_yy = sent.index("影")

    class MockEnh(LlamaCppEnhancementEngine):
        def is_available(self) -> bool:
            return True

        def refine_sentences(self, sentences: List[str], candidate_indices: List[int], cancel_event=None):
            return {
                0: [
                    CorrectionItem(i_lm, i_lm + 2, "了么", "吗", 0.88, "low", category="grammar", edit_type="replace", source="enhancement_pack", auto_applicable=False),
                    CorrectionItem(i_y, i_y + 1, "言", "", 0.88, "low", category="redundant", edit_type="delete", source="enhancement_pack", auto_applicable=False),
                    CorrectionItem(i_yy, i_yy + 1, "影", "映", 0.88, "high", category="typo", edit_type="replace", source="enhancement_pack", auto_applicable=True),
                ]
            }

    class EmptyFirstPass(BaseCorrector):
        def load(self, model_dir: str, provider: str = "CPUExecutionProvider") -> None:
            return None

        def unload(self) -> None:
            return None

        def check_batch(self, sentences: List[str]) -> List[List[CorrectionItem]]:
            return [[] for _ in sentences]

    pipe = SpellCheckPipeline(corrector=EmptyFirstPass(), enhancement_engine=MockEnh())
    issues, _ = pipe.check_blocks(
        [{"block_id": 0, "type": "paragraph", "raw_text": sent, "check_text": sent}],
        use_enhancement=True,
        enhancement_mode="full",
    )
    by_orig = {i["original"]: i for i in issues}
    assert by_orig["了么"]["level"] == "low" and by_orig["了么"]["auto_applicable"] is False
    assert by_orig["言"]["level"] == "low" and by_orig["言"]["auto_applicable"] is False
    assert by_orig["影"]["level"] == "high" and by_orig["影"]["auto_applicable"] is True


def test_startup_scan_autoloads_new_gguf_and_defaults_full_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    import time

    models_root = tmp_path / "models"
    enh_dir = models_root / "enhancement"
    enh_dir.mkdir(parents=True, exist_ok=True)
    data_dir = tmp_path / "data"
    monkeypatch.setenv("APP_MODELS_DIR", str(models_root))
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setattr("app.main.find_llama_server_binary", lambda: tmp_path / "llama-server.exe")

    # 1. 空 0 字节占位文件应被忽略
    empty_gguf = enh_dir / "incomplete.gguf"
    empty_gguf.write_bytes(b"")

    # 2. 手动放入新模型 model_a.gguf，启动扫描应自动登记、启用、默认 full 模式并触发加载
    model_a = enh_dir / "model_a.gguf"
    model_a.write_bytes(b"GGUF_MODEL_A")

    cfg = ConfigManager(data_dir=data_dir)
    c = cfg.load()
    c["internal_engine"]["enhancement_pack"]["enhancement_mode"] = "full"
    cfg.save(c)

    loaded: List[str] = []

    class TrackingEngine(LlamaCppEnhancementEngine):
        def __init__(self) -> None:
            super().__init__()
            self._alive = False

        def is_available(self) -> bool:
            return self._alive

        def load_pack(self, pack_dir: str, meta) -> None:  # noqa: ANN001
            loaded.append(Path(meta.file_path).name)
            self._loaded_meta = meta
            self._alive = True

        def unload(self) -> None:
            self._alive = False
            self._loaded_meta = None

    def _make_state() -> AppState:
        st = AppState(config_manager=cfg, repo=SQLiteRepository(db_path=data_dir / "custom_dict.db"))
        st.enhancement_engine = TrackingEngine()
        return st

    st1 = _make_state()
    chosen1 = st1.scan_enhancement_dir_on_startup(spawn_loader=False)
    assert chosen1 is not None and chosen1["file_name"] == "model_a.gguf"
    p_cfg1 = cfg.get_internal_engine_config()["enhancement_pack"]
    assert p_cfg1["enabled"] is True
    assert Path(p_cfg1["pack_path"]).name == "model_a.gguf"
    assert p_cfg1["enhancement_mode"] == "verify"
    manifest = json.loads((enh_dir / "packs_manifest.json").read_text(encoding="utf-8"))
    assert "model_a.gguf" in manifest and "incomplete.gguf" not in manifest

    # 3. 用户手动停用 model_a.gguf 后重启（无新模型），应尊重停用状态不强行开启
    c2 = cfg.load()
    c2["internal_engine"]["enhancement_pack"]["enabled"] = False
    cfg.save(c2)
    st2 = _make_state()
    assert st2.scan_enhancement_dir_on_startup(spawn_loader=False) is None
    assert cfg.get_internal_engine_config()["enhancement_pack"]["enabled"] is False

    # 4. 新增 model_b.gguf 后重启，应自动切换启用 model_b、切回 full 并触发后台加载
    model_b = enh_dir / "model_b.gguf"
    model_b.write_bytes(b"GGUF_MODEL_B_LARGER")
    now = time.time()
    os.utime(model_b, (now + 5, now + 5))
    st3 = _make_state()
    chosen3 = st3.scan_enhancement_dir_on_startup(spawn_loader=True)
    assert chosen3 is not None and chosen3["file_name"] == "model_b.gguf"
    for _ in range(50):
        if not st3._enh_auto_loading and st3.enhancement_engine.is_available():
            break
        time.sleep(0.05)
    assert loaded == ["model_b.gguf"]
    p_cfg3 = cfg.get_internal_engine_config()["enhancement_pack"]
    assert p_cfg3["enabled"] is True and p_cfg3["enhancement_mode"] == "verify"
    assert Path(p_cfg3["pack_path"]).name == "model_b.gguf"

    # 5. 手动删除 model_b.gguf 后重启，应清理失效索引与 enabled 状态
    model_b.unlink()
    st4 = _make_state()
    assert st4.scan_enhancement_dir_on_startup(spawn_loader=False) is None
    assert cfg.get_internal_engine_config()["enhancement_pack"]["enabled"] is False
    manifest_after = json.loads((enh_dir / "packs_manifest.json").read_text(encoding="utf-8"))
    assert "model_b.gguf" not in manifest_after and "model_a.gguf" in manifest_after

    # 6. 同名重新放回 model_b.gguf（索引已清），应再次识别为新模型并自动加载
    model_b.write_bytes(b"GGUF_MODEL_B_RESTORED")
    st5 = _make_state()
    chosen5 = st5.scan_enhancement_dir_on_startup(spawn_loader=False)
    assert chosen5 is not None and chosen5["file_name"] == "model_b.gguf"
    assert cfg.get_internal_engine_config()["enhancement_pack"]["enabled"] is True

    # 7. toggle 启用已有模型时也应默认切回 verify 模式
    c3 = cfg.load()
    c3["internal_engine"]["enhancement_pack"]["enabled"] = False
    c3["internal_engine"]["enhancement_pack"]["enhancement_mode"] = "full"
    cfg.save(c3)
    app = create_app(state=st5, session_token="tok", auto_load_model=False)
    client = TestClient(app)
    r = client.post(
        "/api/v1/engine/enhancement/toggle",
        json={"enabled": True, "file_name": "model_a.gguf"},
        headers={"X-Local-Token": "tok"},
    )
    assert r.status_code == 200
    assert r.json()["status"]["enhancement_mode"] == "verify"
    assert cfg.get_internal_engine_config()["enhancement_pack"]["enhancement_mode"] == "verify"


def test_model_downloader_resume_verify_and_mirror_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib
    import time

    from app.engine.model_downloader import ModelDownloader, validate_gguf_filename, validate_mirror_url

    with pytest.raises(ValueError):
        validate_mirror_url("ftp://example.com/a.gguf")
    with pytest.raises(ValueError):
        validate_gguf_filename("../evil.gguf")
    with pytest.raises(ValueError):
        validate_gguf_filename("model.bin")

    payload = b"GGUF" + (b"0123456789ABCDEF" * 64)
    payload_sha = hashlib.sha256(payload).hexdigest()
    seen_ranges: List[str] = []

    class RangeHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:
            if self.path == "/bad-magic.gguf":
                data = b"HTML_ERROR_PAGE"
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            rng = self.headers.get("Range", "")
            seen_ranges.append(rng)
            if rng.startswith("bytes="):
                start = int(rng.replace("bytes=", "").split("-")[0])
                chunk = payload[start:]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{len(payload)-1}/{len(payload)}")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk)
                return

            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = HTTPServer(("127.0.0.1", 0), RangeHandler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    try:
        models_root = tmp_path / "models"
        enh_dir = models_root / "enhancement"
        enh_dir.mkdir(parents=True, exist_ok=True)
        data_dir = tmp_path / "data"
        monkeypatch.setenv("APP_MODELS_DIR", str(models_root))
        monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
        monkeypatch.setattr("app.main.find_llama_server_binary", lambda: None)

        cfg = ConfigManager(data_dir=data_dir)
        state = AppState(config_manager=cfg, repo=SQLiteRepository(db_path=data_dir / "custom_dict.db"))
        app = create_app(state=state, session_token="tok", auto_load_model=False)
        client = TestClient(app)
        headers = {"X-Local-Token": "tok"}

        # 1. 默认包含谷歌 / 千问 / 微软三个镜像配置
        st0 = client.get("/api/v1/engine/enhancement/status", headers=headers).json()
        names = [m["name"] for m in st0["mirrors"]]
        assert any("千问" in n for n in names)
        assert any("谷歌" in n for n in names)
        assert any("微软" in n for n in names)

        # 2. 用户直接修改配置文件 config.json 中的 model_mirrors，并拦截非法协议
        c_bad = cfg.load()
        c_bad["model_mirrors"] = [
            {
                "id": "bad-proto",
                "name": "非法协议",
                "file_name": "evil.gguf",
                "download_url": "file:///etc/passwd",
            }
        ]
        cfg.save(c_bad)
        bad_dl = client.post(
            "/api/v1/engine/enhancement/download",
            json={"model_id": "bad-proto"},
            headers=headers,
        )
        assert bad_dl.status_code == 400

        local_url = f"http://127.0.0.1:{port}/test-model.gguf"
        c_ok = cfg.load()
        c_ok["model_mirrors"] = [
            {
                "id": "custom-local",
                "name": "测试本地模型",
                "file_name": "test-model.gguf",
                "size_bytes": len(payload),
                "sha256": payload_sha,
                "download_url": local_url,
            }
        ]
        cfg.save(c_ok)
        assert cfg.get_model_mirrors()[0]["download_url"] == local_url

        # 3. 预置 .part 分片验证断点续传 + SHA-256 校验 + 完成后自动启用与 full 模式
        part = enh_dir / "test-model.gguf.part"
        part.write_bytes(payload[:100])
        r_dl = client.post(
            "/api/v1/engine/enhancement/download",
            json={"model_id": "custom-local"},
            headers=headers,
        )
        assert r_dl.status_code == 200
        for _ in range(50):
            s = state.model_downloader.get_status()
            if s["status"] in ("done", "error", "cancelled"):
                break
            time.sleep(0.05)
        assert state.model_downloader.get_status()["status"] == "done", state.model_downloader.get_status()
        assert seen_ranges and seen_ranges[0] == "bytes=100-"
        dst = enh_dir / "test-model.gguf"
        assert dst.is_file() and dst.read_bytes() == payload
        assert not part.exists()
        pack_cfg = cfg.get_internal_engine_config()["enhancement_pack"]
        assert pack_cfg["enabled"] is True and pack_cfg["enhancement_mode"] == "verify"

        # 4. 非 GGUF 魔数与 SHA-256 不匹配应失败并删除临时文件
        dl = ModelDownloader()
        dl.start(
            {"id": "bad", "file_name": "bad-magic.gguf", "download_url": f"http://127.0.0.1:{port}/bad-magic.gguf"},
            enh_dir,
        )
        for _ in range(50):
            if dl.get_status()["status"] in ("done", "error"):
                break
            time.sleep(0.05)
        assert dl.get_status()["status"] == "error"
        assert not (enh_dir / "bad-magic.gguf.part").exists()

        dl2 = ModelDownloader()
        dl2.start(
            {
                "id": "badsha",
                "file_name": "bad-sha.gguf",
                "sha256": "0" * 64,
                "download_url": local_url,
            },
            enh_dir,
        )
        for _ in range(50):
            if dl2.get_status()["status"] in ("done", "error"):
                break
            time.sleep(0.05)
        assert dl2.get_status()["status"] == "error"
        assert not (enh_dir / "bad-sha.gguf.part").exists()

        # 5. 移除 config.json 中的 model_mirrors 后自动回退为 3 个默认镜像
        c_rst = cfg.load()
        c_rst.pop("model_mirrors", None)
        cfg.save(c_rst)
        assert len(cfg.get_model_mirrors()) == 3
    finally:
        server.shutdown()
        server.server_close()


def test_get_data_dir_colocated_with_windows_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys
    from app.storage.config_manager import get_data_dir

    install_dir = tmp_path / "hanproof-offline"
    onnx = install_dir / "models" / "macbert4csc-v1" / "model.onnx"
    onnx.parent.mkdir(parents=True, exist_ok=True)
    onnx.write_bytes(b"fake")

    monkeypatch.delenv("APP_DATA_DIR", raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(install_dir / "spellchecker-backend.exe"))

    assert get_data_dir() == install_dir / "data"

