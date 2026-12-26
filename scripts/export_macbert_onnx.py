r"""开发机一次性脚本：下载并导出量化 MacBERT4CSC ONNX 模型包。

安全与目录约定：
- 所有 Hugging Face / PyTorch 下载缓存默认强制收口至项目根目录下 cache/；
- 最终模型产物输出至 models/<model-id>/（含 model.onnx、vocab.txt、manifest.json）；
- 默认直连官方 Hugging Face（https://huggingface.co），固定 trust_remote_code=False；
- 优先使用 safetensors，校验官方 LFS SHA-256（若提供），并记录最终产物 SHA-256 至 manifest.json；
- 导出后使用内置 20 篇基准中文文章对比 FP32 与 INT8 ONNX 输出差异率（目标 < 1%）。

用法示例（先加载环境）：
    . .\scripts\env.ps1
    python .\scripts\export_macbert_onnx.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CACHE_DIR = PROJECT_ROOT / "cache" / "huggingface"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "models" / "macbert4csc-v1"
DEFAULT_MODEL_REPO = "shibing624/macbert4csc-base-chinese"

# 确保在导入 huggingface_hub / transformers 之前设置缓存路径，避免污染 C 盘用户目录
os.environ.setdefault("HF_HOME", str(DEFAULT_CACHE_DIR))
os.environ.setdefault("HUGGINGFACE_HUB_CACHE", str(DEFAULT_CACHE_DIR / "hub"))
os.environ.setdefault("TORCH_HOME", str(PROJECT_ROOT / "cache" / "torch"))


# 20 篇简化基准中文测试文章（用于 FP32 vs INT8 量化一致性回归测试）
BENCHMARK_ARTICLES: List[str] = [
    "今天天气真好，我们准备去公园散部，顺便拍几张风景照片留念。",
    "这部电映的剧情非常精彩，演员的表演也很到位，值得推荐给朋友观看。",
    "在开发桌面软件时，离线处理能有效保障用户的文档隐私安全。",
    "这篇文章介绍了如何使用本地模型进行中文错别字检测，避免上传敏感内容。",
    "请把文件另存为新版本，不要直接覆盖原始稿件，以免造成数据丢失。",
    "他在会议上提出了很好的建义，大家一致同意按照新方案推进项目进度。",
    "虚假宣传往往不径而走，消费者在购买商品前应仔细核对参数与评价。",
    "我们计划在下个月初正式发布第一个稳定版本，目前正在进行回归测试。",
    "软件界面采用清爽的蓝色主题，操作流程力求简洁直观，减少无关干扰。",
    "无论是博客作者还是出版编辑，都需要高效可靠的文字校对辅助工具。",
    "这项技术能够准确识别常见的同音字错误和形近字错误，提高审校效率。",
    "如果遇到专有名词被误报的情况，可以将其加入本地白名单以便后续过滤。",
    "安装向导支持自定义安装路径，并且升级主程序时会自动保留用户词库。",
    "在处理长文档时，系统会按标点符号智能切分句子，再批量送入推理引擎。",
    "由于没有独立显卡，默认使用中央处理器模式运行，速度已经足够满足日常需求。",
    "请确保所有源代码文件和配置文档都采用统一编码保存，避免出现乱码现象。",
    "团队成员在提交代码前需要运行单元测试，确保核心解析逻辑没有回归问题。",
    "这本书深入浅出地讲解了人工智能与自然语言处理的基本原理和应用场景。",
    "夜间加班后记得及时保存草稿并关闭电脑，保持良好的作息习惯非常重要。",
    "经过多轮优化后，程序的内存占用明显下降，启动响应速度也得到了提升。",
]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_file_sha256(path: Path, expected_sha256: Optional[str], label: str) -> str:
    actual = sha256_file(path)
    if expected_sha256:
        if actual.lower() != expected_sha256.lower():
            raise RuntimeError(
                f"SHA-256 校验失败 ({label}):\n  期望: {expected_sha256}\n  实际: {actual}"
            )
        print(f"[校验通过] {label} SHA-256 与官方元数据完全一致: {actual[:16]}...")
    else:
        print(f"[记录哈希] {label} SHA-256: {actual}")
    return actual


def resolve_repo_metadata(repo_id: str, revision: Optional[str]) -> Tuple[str, Dict[str, Optional[str]], bool]:
    """查询 Hugging Face 官方 API，获取锁定 commit SHA 与文件 LFS SHA-256。"""
    from huggingface_hub import HfApi

    api = HfApi()
    info = api.model_info(repo_id=repo_id, revision=revision, files_metadata=True)
    commit_sha = info.sha or (revision or "main")
    file_hashes: Dict[str, Optional[str]] = {}
    has_safetensors = False
    for sibling in info.siblings or []:
        rfilename = sibling.rfilename
        if rfilename == "model.safetensors":
            has_safetensors = True
        lfs_sha = None
        if getattr(sibling, "lfs", None) is not None:
            lfs_sha = getattr(sibling.lfs, "sha256", None)
        file_hashes[rfilename] = lfs_sha
    return commit_sha, file_hashes, has_safetensors


def download_model_files(
    repo_id: str,
    commit_sha: str,
    file_hashes: Dict[str, Optional[str]],
    has_safetensors: bool,
    cache_dir: Path,
) -> Path:
    from huggingface_hub import hf_hub_download

    wanted = ["config.json", "vocab.txt"]
    if "tokenizer_config.json" in file_hashes:
        wanted.append("tokenizer_config.json")
    if "special_tokens_map.json" in file_hashes:
        wanted.append("special_tokens_map.json")
    weight_file = "model.safetensors" if has_safetensors else "pytorch_model.bin"
    if weight_file not in file_hashes:
        raise RuntimeError(f"仓库 {repo_id} 中未找到权重文件 {weight_file}")
    wanted.append(weight_file)

    cache_dir.mkdir(parents=True, exist_ok=True)
    local_snapshot = cache_dir / "snapshots" / repo_id.replace("/", "__") / commit_sha
    local_snapshot.mkdir(parents=True, exist_ok=True)

    print(f"正在从官方源下载 {repo_id}@{commit_sha[:12]} ...")
    print(f"  权重格式: {weight_file} ({'safetensors 纯张量格式' if has_safetensors else 'pytorch_model.bin，加载将启用 weights_only=True'})")
    for filename in wanted:
        downloaded_path = Path(
            hf_hub_download(
                repo_id=repo_id,
                filename=filename,
                revision=commit_sha,
                cache_dir=str(cache_dir),
            )
        )
        verify_file_sha256(downloaded_path, file_hashes.get(filename), filename)
        target = local_snapshot / filename
        shutil.copy2(downloaded_path, target)

    return local_snapshot


def export_fp32_onnx(snapshot_dir: Path, fp32_path: Path, has_safetensors: bool) -> int:
    import torch
    from transformers import AutoConfig, AutoModelForMaskedLM

    config = AutoConfig.from_pretrained(str(snapshot_dir), trust_remote_code=False, local_files_only=True)
    load_kwargs = {
        "trust_remote_code": False,
        "local_files_only": True,
        "use_safetensors": has_safetensors,
    }
    if not has_safetensors:
        load_kwargs["weights_only"] = True

    try:
        model = AutoModelForMaskedLM.from_pretrained(str(snapshot_dir), **load_kwargs)
    except TypeError:
        load_kwargs.pop("weights_only", None)
        model = AutoModelForMaskedLM.from_pretrained(str(snapshot_dir), **load_kwargs)

    model.eval()

    class LogitsWrapper(torch.nn.Module):
        def __init__(self, inner: torch.nn.Module) -> None:
            super().__init__()
            self.inner = inner

        def forward(
            self,
            input_ids: torch.Tensor,
            attention_mask: torch.Tensor,
            token_type_ids: torch.Tensor,
        ) -> torch.Tensor:
            out = self.inner(
                input_ids=input_ids,
                attention_mask=attention_mask,
                token_type_ids=token_type_ids,
            )
            return out.logits

    wrapper = LogitsWrapper(model).eval()
    dummy_ids = torch.ones((1, 16), dtype=torch.long)
    dummy_mask = torch.ones((1, 16), dtype=torch.long)
    dummy_types = torch.zeros((1, 16), dtype=torch.long)

    export_kwargs = dict(
        args=(dummy_ids, dummy_mask, dummy_types),
        f=str(fp32_path),
        input_names=["input_ids", "attention_mask", "token_type_ids"],
        output_names=["logits"],
        dynamic_axes={
            "input_ids": {0: "batch_size", 1: "seq_len"},
            "attention_mask": {0: "batch_size", 1: "seq_len"},
            "token_type_ids": {0: "batch_size", 1: "seq_len"},
            "logits": {0: "batch_size", 1: "seq_len"},
        },
        opset_version=17,
        do_constant_folding=True,
    )
    # PyTorch 2.x 优先使用稳定兼容的传统 ONNX 导出路径（不额外依赖 onnxscript）
    try:
        torch.onnx.export(wrapper, dynamo=False, **export_kwargs)
    except TypeError:
        torch.onnx.export(wrapper, **export_kwargs)

    max_seq_len = int(getattr(config, "max_position_embeddings", 512))
    print(f"[导出完成] FP32 ONNX: {fp32_path} ({fp32_path.stat().st_size / 1024 / 1024:.1f} MB)")
    return max_seq_len


def quantize_int8(fp32_path: Path, int8_path: Path) -> None:
    from onnxruntime.quantization import QuantType, quantize_dynamic

    print("正在执行 INT8 动态量化（per_channel=True）...")
    quantize_dynamic(
        model_input=str(fp32_path),
        model_output=str(int8_path),
        weight_type=QuantType.QInt8,
        per_channel=True,
        op_types_to_quantize=["MatMul"],
    )
    print(f"[量化完成] INT8 ONNX: {int8_path} ({int8_path.stat().st_size / 1024 / 1024:.1f} MB)")


def evaluate_quantization_diff(
    fp32_path: Path,
    int8_path: Path,
    vocab_path: Path,
    articles: List[str],
    confidence_threshold: float = 0.55,
) -> Tuple[float, int, int]:
    """在基准文章上比较 FP32 与 INT8 模型的 token 级检出差异率。

    直接复用项目内置的 SimpleBertCharTokenizer（已与官方 onnx/tokenizer.json 逐 token 核对一致），
    规避 transformers 5.x 中 BertTokenizer(vocab_file=...) 的兼容问题。
    """
    import numpy as np
    import onnxruntime as ort

    backend_dir = str(PROJECT_ROOT / "backend")
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)
    from app.engine.macbert_onnx import SimpleBertCharTokenizer

    tokenizer = SimpleBertCharTokenizer(vocab_path)
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 4
    sess_fp32 = ort.InferenceSession(str(fp32_path), sess_options=opts, providers=["CPUExecutionProvider"])
    sess_int8 = ort.InferenceSession(str(int8_path), sess_options=opts, providers=["CPUExecutionProvider"])

    def predict(sess: ort.InferenceSession, text: str) -> List[Tuple[int, int]]:
        ids, _ = tokenizer.encode_with_spans(text, max_length=512)
        input_ids = np.array([ids], dtype=np.int64)
        inputs = {
            "input_ids": input_ids,
            "attention_mask": np.ones_like(input_ids),
            "token_type_ids": np.zeros_like(input_ids),
        }
        logits = sess.run(["logits"], inputs)[0][0]  # [seq_len, vocab]
        shifted = logits - np.max(logits, axis=-1, keepdims=True)
        exp = np.exp(shifted)
        probs = exp / np.sum(exp, axis=-1, keepdims=True)
        pred_ids = np.argmax(probs, axis=-1)
        findings: List[Tuple[int, int]] = []
        for idx in range(1, len(ids) - 1):
            if pred_ids[idx] != ids[idx] and probs[idx, pred_ids[idx]] >= confidence_threshold:
                findings.append((idx, int(pred_ids[idx])))
        return findings

    total_positions = 0
    diff_positions = 0
    for text in articles:
        fp32_f = dict(predict(sess_fp32, text))
        int8_f = dict(predict(sess_int8, text))
        total_positions += len(text)
        all_keys = set(fp32_f.keys()) | set(int8_f.keys())
        for k in all_keys:
            if fp32_f.get(k) != int8_f.get(k):
                diff_positions += 1

    diff_rate = (diff_positions / total_positions) if total_positions else 0.0
    print(
        f"[回归对比] 基准篇数: {len(articles)}, 总字数: {total_positions}, "
        f"差异位置: {diff_positions}, 差异率: {diff_rate * 100:.3f}%"
    )
    return diff_rate, diff_positions, total_positions


def build_manifest(
    output_dir: Path,
    model_id: str,
    repo_id: str,
    commit_sha: str,
    quantization: str,
    max_seq_len: int,
    regression_diff_rate: Optional[float],
    extra_meta: Optional[Dict[str, object]] = None,
) -> Path:
    files_info: Dict[str, Dict[str, object]] = {}
    for fname in ("model.onnx", "vocab.txt"):
        fpath = output_dir / fname
        files_info[fname] = {
            "sha256": sha256_file(fpath),
            "size_bytes": fpath.stat().st_size,
        }

    manifest: Dict[str, object] = {
        "model_id": model_id,
        "source_repo": repo_id,
        "source_revision": commit_sha,
        "adapter": "macbert4csc_onnx",
        "quantization": quantization,
        "min_app_version": "1.0.0",
        "max_seq_len": max_seq_len,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "regression_diff_rate": round(regression_diff_rate, 6) if regression_diff_rate is not None else None,
        "files": files_info,
    }
    if extra_meta:
        manifest.update(extra_meta)

    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[写入清单] {manifest_path}")
    return manifest_path


def load_articles(eval_file: Optional[Path]) -> List[str]:
    if eval_file and eval_file.is_file():
        lines = [line.strip() for line in eval_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        if lines:
            return lines
    return BENCHMARK_ARTICLES


def main() -> int:
    parser = argparse.ArgumentParser(description="导出并量化 MacBERT4CSC ONNX 模型包")
    parser.add_argument("--repo-id", default=DEFAULT_MODEL_REPO, help="Hugging Face 模型仓库 ID")
    parser.add_argument("--revision", default=None, help="可选：锁定特定 commit SHA / tag")
    parser.add_argument("--model-id", default="macbert4csc-v1", help="内部模型目录名与标识")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR, help="输出目录")
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR, help="下载缓存目录")
    parser.add_argument("--quantize", choices=["int8", "none"], default="int8", help="量化模式")
    parser.add_argument("--eval-file", type=Path, default=None, help="可选：自定义回归测试文本文件（每行一篇）")
    parser.add_argument("--from-onnx", type=Path, default=None, help="离线模式：直接从本地已有 FP32 model.onnx 量化打包")
    parser.add_argument("--vocab-file", type=Path, default=None, help="配合 --from-onnx 使用的本地 vocab.txt 路径")
    parser.add_argument("--skip-eval", action="store_true", help="跳过量化前后差异率回归对比")
    args = parser.parse_args()

    print(f"项目根目录: {PROJECT_ROOT}")
    print(f"缓存目录  : {args.cache_dir}")
    print(f"输出目录  : {args.output_dir}")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    vocab_dst = args.output_dir / "vocab.txt"
    diff_rate: Optional[float] = None

    if args.from_onnx is not None:
        if not args.from_onnx.is_file():
            raise FileNotFoundError(f"找不到本地 ONNX 文件: {args.from_onnx}")
        if args.vocab_file is None or not args.vocab_file.is_file():
            raise FileNotFoundError("使用 --from-onnx 时必须通过 --vocab-file 提供有效 vocab.txt")
        commit_sha = args.revision or "615e6e09ef9a69ec487bc7c641ec3a311e2c11b9"
        weight_format = "local_onnx_fp32"
        max_seq_len = 512
        shutil.copy2(args.vocab_file, vocab_dst)
        fp32_path = args.from_onnx
        print(f"使用本地 FP32 ONNX: {fp32_path} ({fp32_path.stat().st_size / 1024 / 1024:.1f} MB)")
        with tempfile.TemporaryDirectory(dir=str(PROJECT_ROOT / "cache")) as tmp_dir:
            tmp = Path(tmp_dir)
            if args.quantize == "int8":
                int8_path = tmp / "model_int8.onnx"
                quantize_int8(fp32_path, int8_path)
                if not args.skip_eval:
                    articles = load_articles(args.eval_file)
                    diff_rate, _, _ = evaluate_quantization_diff(fp32_path, int8_path, vocab_dst, articles)
                    if diff_rate >= 0.01:
                        print(
                            f"[警告] INT8 差异率 {diff_rate * 100:.2f}% >= 1%，建议改用 --quantize none（FP32）或核查语料。",
                            file=sys.stderr,
                        )
                final_model_src = int8_path
            else:
                final_model_src = fp32_path

            import onnx

            onnx_model = onnx.load(str(final_model_src))
            onnx.checker.check_model(onnx_model)
            print("[图校验通过] ONNX 模型结构完整有效")
            shutil.copy2(final_model_src, args.output_dir / "model.onnx")

        build_manifest(
            output_dir=args.output_dir,
            model_id=args.model_id,
            repo_id=args.repo_id,
            commit_sha=commit_sha,
            quantization=args.quantize,
            max_seq_len=max_seq_len,
            regression_diff_rate=diff_rate,
            extra_meta={
                "weight_format": weight_format,
                "source_fp32_onnx_sha256": sha256_file(fp32_path),
            },
        )
        print("\n导出完成！模型包已就绪：", args.output_dir)
        return 0

    commit_sha, file_hashes, has_safetensors = resolve_repo_metadata(args.repo_id, args.revision)
    print(f"已解析官方版本: {args.repo_id}@{commit_sha} (safetensors={has_safetensors})")

    snapshot_dir = download_model_files(
        repo_id=args.repo_id,
        commit_sha=commit_sha,
        file_hashes=file_hashes,
        has_safetensors=has_safetensors,
        cache_dir=args.cache_dir,
    )

    shutil.copy2(snapshot_dir / "vocab.txt", vocab_dst)

    with tempfile.TemporaryDirectory(dir=str(PROJECT_ROOT / "cache")) as tmp_dir:
        tmp = Path(tmp_dir)
        fp32_path = tmp / "model_fp32.onnx"
        max_seq_len = export_fp32_onnx(snapshot_dir, fp32_path, has_safetensors)

        if args.quantize == "int8":
            int8_path = tmp / "model_int8.onnx"
            quantize_int8(fp32_path, int8_path)
            if not args.skip_eval:
                articles = load_articles(args.eval_file)
                diff_rate, _, _ = evaluate_quantization_diff(fp32_path, int8_path, vocab_dst, articles)
                if diff_rate >= 0.01:
                    print(
                        f"[警告] INT8 差异率 {diff_rate * 100:.2f}% >= 1%，建议改用 --quantize none（FP32）或核查语料。",
                        file=sys.stderr,
                    )
            final_model_src = int8_path
        else:
            final_model_src = fp32_path

        # 校验 ONNX 图完整性
        import onnx

        onnx_model = onnx.load(str(final_model_src))
        onnx.checker.check_model(onnx_model)
        print("[图校验通过] ONNX 模型结构完整有效")

        shutil.copy2(final_model_src, args.output_dir / "model.onnx")

    build_manifest(
        output_dir=args.output_dir,
        model_id=args.model_id,
        repo_id=args.repo_id,
        commit_sha=commit_sha,
        quantization=args.quantize,
        max_seq_len=max_seq_len,
        regression_diff_rate=diff_rate,
        extra_meta={"weight_format": "safetensors" if has_safetensors else "pytorch_model.bin"},
    )
    print("\n导出完成！模型包已就绪：", args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
