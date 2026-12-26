"""Phase 1 真实 ONNX 模型端到端推理测试（依赖 models/macbert4csc-v1/ 就绪）。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.engine.macbert_onnx import MacBertOnnxCorrector
from app.engine.pipeline import SpellCheckPipeline
from app.parsers.txt_parser import parse_txt_text

MODEL_DIR = Path(os.environ.get("APP_MODELS_DIR", str(Path(__file__).resolve().parents[2] / "models"))) / "macbert4csc-v1"


@pytest.mark.skipif(not (MODEL_DIR / "model.onnx").is_file(), reason="models/macbert4csc-v1/model.onnx 尚未就绪")
def test_real_macbert_onnx_typo_detection() -> None:
    corrector = MacBertOnnxCorrector(intra_op_num_threads=4, verify_hash=True)
    corrector.load(str(MODEL_DIR), provider="CPUExecutionProvider")
    try:
        pipeline = SpellCheckPipeline(corrector=corrector)
        doc = parse_txt_text(
            "今天天气真好，我们准备去公园散部，顺便看一场电映。\n"
            "他在会议上提出了很好的建义，虚假宣传往往不径而走。"
        )
        issues, elapsed_ms = pipeline.check_blocks([b.to_dict() for b in doc.blocks])
        pairs = {(i["original"], i["suggested"]) for i in issues}
        assert ("部", "步") in pairs
        assert ("映", "影") in pairs
        assert ("义", "议") in pairs
        assert ("不径而走", "不胫而走") in pairs
        assert elapsed_ms < 5000
    finally:
        corrector.unload()
