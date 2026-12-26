"""Phase 1 单元测试：契约接口、三阶段检错流水线、NoOp 增强包预留与 FastAPI 安全鉴权。"""

from __future__ import annotations

from typing import List

from fastapi.testclient import TestClient

from app.engine.base_corrector import BaseCorrector, CorrectionItem
from app.engine.diff_guard import filter_safe_refinements
from app.engine.enhancement_base import NoOpEnhancementEngine
from app.engine.pipeline import SpellCheckPipeline
from app.main import AppState, create_app
from app.parsers.txt_parser import parse_txt_text


class MockCorrector(BaseCorrector):
    def load(self, model_dir: str, provider: str = "CPUExecutionProvider") -> None:
        return None

    def unload(self) -> None:
        return None

    def check_batch(self, sentences: List[str]) -> List[List[CorrectionItem]]:
        outputs: List[List[CorrectionItem]] = []
        for s in sentences:
            items: List[CorrectionItem] = []
            if "散部" in s:
                idx = s.index("散部") + 1
                items.append(CorrectionItem(idx, idx + 1, "部", "步", 0.94, "high"))
            if "疑字" in s:
                idx = s.index("疑字")
                items.append(CorrectionItem(idx, idx + 1, "疑", "仪", 0.72, "low"))
            if "低分" in s:
                idx = s.index("低分")
                items.append(CorrectionItem(idx, idx + 1, "低", "底", 0.40, "low"))
            if "白名" in s:
                idx = s.index("白名")
                items.append(CorrectionItem(idx, idx + 1, "白", "百", 0.98, "high"))
            outputs.append(items)
        return outputs


def test_noop_enhancement_and_diff_guard() -> None:
    noop = NoOpEnhancementEngine()
    assert noop.is_available() is False
    assert noop.refine_sentences(["测试"], [0]) == {}

    too_many = [CorrectionItem(0, 4, "一二三四", "五六七八", 0.9, "high", category="grammar")]
    assert filter_safe_refinements("一二三四五六", too_many, max_edit_ratio=0.30) == []


def test_three_stage_pipeline() -> None:
    text = "我们去散部，顺便看看疑字、低分、白名、自定义误词、不径而走与東京の散部。"
    doc = parse_txt_text(text)
    pipeline = SpellCheckPipeline(corrector=MockCorrector(), enhancement_engine=NoOpEnhancementEngine())

    issues, elapsed_ms = pipeline.check_blocks(
        blocks=[b.to_dict() for b in doc.blocks],
        custom_typos={"自定义误词": "自定义正词"},
        whitelist_terms=["白名"],
    )
    assert elapsed_ms >= 0

    pairs = {(i["original"], i["suggested"]): i for i in issues}
    # 阶段 1：自定义混淆词命中
    assert ("自定义误词", "自定义正词") in pairs
    assert pairs[("自定义误词", "自定义正词")]["source"] == "custom_typo"
    assert pairs[("自定义误词", "自定义正词")]["level"] == "high"
    # 阶段 1b：内置成语 + 中文释义
    assert ("不径而走", "不胫而走") in pairs
    assert pairs[("不径而走", "不胫而走")]["category"] == "idiom"
    assert pairs[("不径而走", "不胫而走")]["note"]
    # 阶段 2：模型高置信与低置信
    assert ("部", "步") in pairs and pairs[("部", "步")]["level"] == "high"
    assert pairs[("部", "步")]["auto_applicable"] is True
    assert ("疑", "仪") in pairs and pairs[("疑", "仪")]["level"] == "low"
    assert pairs[("疑", "仪")]["auto_applicable"] is False
    # 阶段 3：低分丢弃与白名单抑制
    assert ("低", "底") not in pairs
    assert ("白", "百") not in pairs
    # 隔离区：日文相邻「東京の散部」不报告
    assert sum(1 for i in issues if i["original"] == "部") == 1


def test_suppresses_pronoun_flip_and_reduplicated_name_low_conf() -> None:
    class NoisyMock(BaseCorrector):
        def load(self, model_dir: str, provider: str = "CPUExecutionProvider") -> None:
            return None

        def unload(self) -> None:
            return None

        def check_batch(self, sentences: List[str]) -> List[List[CorrectionItem]]:
            res: List[List[CorrectionItem]] = []
            for s in sentences:
                items: List[CorrectionItem] = []
                if "他" in s:
                    i = s.index("他")
                    items.append(CorrectionItem(i, i + 1, "他", "她", 0.92, "high"))
                if "莉莉" in s:
                    i = s.index("莉莉")
                    items.append(CorrectionItem(i, i + 1, "莉", "黎", 0.71, "low"))
                if "的" in s:
                    i = s.index("的")
                    items.append(CorrectionItem(i, i + 1, "的", "地", 0.75, "low"))
                res.append(items)
            return res

    doc = parse_txt_text("他生气的打碎玻璃，莉莉回答说。")
    pipeline = SpellCheckPipeline(corrector=NoisyMock())
    issues, _ = pipeline.check_blocks([b.to_dict() for b in doc.blocks])
    pairs = {(i["original"], i["suggested"]) for i in issues}
    assert ("他", "她") not in pairs
    assert ("莉", "黎") not in pairs
    assert ("的", "地") in pairs


def test_expanded_idiom_library_and_builtin_safe_terms() -> None:
    from app.engine.idioms import BUILTIN_SAFE_TERMS, KNOWN_IDIOM_TYPOS

    assert len(KNOWN_IDIOM_TYPOS) >= 150
    for wrong, (right, _note) in KNOWN_IDIOM_TYPOS.items():
        assert wrong and right and wrong != right

    class DomainNoiseMock(BaseCorrector):
        def load(self, model_dir: str, provider: str = "CPUExecutionProvider") -> None:
            return None

        def unload(self) -> None:
            return None

        def check_batch(self, sentences: List[str]) -> List[List[CorrectionItem]]:
            out = []
            for s in sentences:
                items = []
                if "段前" in s:
                    i = s.index("段前")
                    items.append(CorrectionItem(i, i + 1, "段", "断", 0.98, "high"))
                out.append(items)
            return out

    assert "段前" in BUILTIN_SAFE_TERMS
    doc = parse_txt_text("可定制段前是否空格。实例：洁白无暇、黄梁美梦、美伦美奂。")
    pipeline = SpellCheckPipeline(corrector=DomainNoiseMock())
    issues, _ = pipeline.check_blocks([b.to_dict() for b in doc.blocks])
    pairs = {(i["original"], i["suggested"]) for i in issues}
    assert ("段", "断") not in pairs
    assert ("洁白无暇", "洁白无瑕") in pairs
    assert ("黄梁美梦", "黄粱美梦") in pairs
    assert ("美伦美奂", "美轮美奂") in pairs


def test_fastapi_auth_health_and_enhancement_placeholders(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("APP_MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    state = AppState()
    state.pipeline = SpellCheckPipeline(corrector=MockCorrector())
    state.engine_ready = True
    state.opencc_ready = True

    app = create_app(state=state, session_token="test-secret-token", auto_load_model=False)
    client = TestClient(app)

    # /health 免鉴权且不暴露模型代号
    r_health = client.get("/api/v1/health")
    assert r_health.status_code == 200
    body = r_health.json()
    assert body["status"] == "ok" and body["engine_ready"] is True
    assert "macbert" not in str(body).lower()

    # 其他接口缺少 Token -> 401
    assert client.post("/api/v1/doc/parse", json={"raw_content": "测试"}).status_code == 401

    headers = {"X-Local-Token": "test-secret-token"}
    # 拒绝不支持的旧版 .doc 格式
    r_parse = client.post("/api/v1/doc/parse", json={"raw_content": "今天去散部", "format": "txt"}, headers=headers)
    assert r_parse.status_code == 200
    blocks = r_parse.json()["blocks"]

    r_check = client.post("/api/v1/doc/check", json={"blocks": blocks}, headers=headers)
    assert r_check.status_code == 200
    issues = r_check.json()["issues"]
    assert any(i["original"] == "部" and i["suggested"] == "步" for i in issues)

    # 通用 .gguf 增强包接口已启用（未导入时 installed=False）
    r_enh = client.get("/api/v1/engine/enhancement/status", headers=headers)
    assert r_enh.status_code == 200 and r_enh.json()["feature_enabled"] is True
    assert r_enh.json()["installed"] is False
    r_imp = client.post("/api/v1/engine/enhancement/import", json={"pack_file_path": "nonexistent.gguf"}, headers=headers)
    assert r_imp.status_code == 404


def test_aa_adverbial_de_low_confidence_rule() -> None:
    pipe = SpellCheckPipeline(corrector=None)
    doc = parse_txt_text("他匆匆的躲开了，又看见匆匆的身影。")
    issues, _ = pipe.check_blocks([b.to_dict() for b in doc.blocks])
    # 「匆匆的躲」命中低置信度「的 → 地」建议且不自动替换；「匆匆的身影」不误报
    assert len(issues) == 1
    it = issues[0]
    assert it["original"] == "的" and it["suggested"] == "地"
    assert it["level"] == "low" and it["auto_applicable"] is False and it["source"] == "rule"


def test_builtin_idiom_dictionary_safe_protection() -> None:
    from app.engine.idioms import BUILTIN_IDIOM_TERMS, KNOWN_IDIOM_TYPOS

    assert len(BUILTIN_IDIOM_TERMS) >= 8000
    assert not (BUILTIN_IDIOM_TERMS & set(KNOWN_IDIOM_TYPOS.keys()))
    for kept in ("哀而不伤", "因地制宜", "求贤若渴", "人微言轻", "一丝不苟", "龙马精神"):
        assert kept in BUILTIN_IDIOM_TERMS
    for dropped in ("戎马控您", "酶大醉", "妇姑勃", "天下鸟鸦一般黑", "察颜观色", "金璧辉煌", "名符其实"):
        assert dropped not in BUILTIN_IDIOM_TERMS

    class IdiomFalsePositiveCorrector(BaseCorrector):
        def load(self, model_dir: str, provider: str = "CPUExecutionProvider") -> None:
            return None

        def unload(self) -> None:
            return None

        def check_batch(self, sentences: List[str]) -> List[List[CorrectionItem]]:
            out: List[List[CorrectionItem]] = []
            for s in sentences:
                items: List[CorrectionItem] = []
                if "哀而不伤" in s:
                    idx = s.index("而")
                    items.append(CorrectionItem(idx, idx + 1, "而", "也", 0.92, "high"))
                if "因地制宜" in s:
                    idx = s.index("宜")
                    items.append(CorrectionItem(idx, idx + 1, "宜", "意", 0.90, "high"))
                if "看电映" in s:
                    idx = s.index("映")
                    items.append(CorrectionItem(idx, idx + 1, "映", "影", 0.95, "high"))
                out.append(items)
            return out

    pipe = SpellCheckPipeline(corrector=IdiomFalsePositiveCorrector())
    doc = parse_txt_text("这首曲子哀而不伤，凡事因地制宜，察颜观色后去看电映。")
    issues, _ = pipe.check_blocks([b.to_dict() for b in doc.blocks])
    pairs = {(i["original"], i["suggested"]) for i in issues}
    # 正确成语的小模型误报被抑制
    assert ("而", "也") not in pairs
    assert ("宜", "意") not in pairs
    # 真实错字与已知易错成语不受影响
    assert ("察颜观色", "察言观色") in pairs
    assert ("映", "影") in pairs
