"""基于纯 ONNX Runtime 的 MacBERT4CSC 推理适配器。

特点：
- 运行时零 PyTorch / transformers 依赖，大幅减小 Sidecar 打包体积；
- 内置轻量中文 BERT 字符级 WordPiece 分词器，直接读取 vocab.txt；
- 加载前校验 manifest.json 中 model.onnx / vocab.txt 的 SHA-256（local_files_only，零联网）；
- 支持多版本回滚：若目标模型目录加载失败，可由上层传入 fallback_model_dir 自动回滚。
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import onnxruntime as ort

from .base_corrector import BaseCorrector, CorrectionItem

HIGH_CONFIDENCE = 0.85
LOW_CONFIDENCE = 0.55


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_cjk_char(ch: str) -> bool:
    cp = ord(ch)
    return (
        0x4E00 <= cp <= 0x9FFF
        or 0x3400 <= cp <= 0x4DBF
        or 0x20000 <= cp <= 0x2A6DF
        or 0xF900 <= cp <= 0xFAFF
    )


def _is_chinese_punct_or_cjk(ch: str) -> bool:
    return _is_cjk_char(ch)


class SimpleBertCharTokenizer:
    """面向中文字符级 CSC 模型的轻量分词器，精确保留每个 token 在原句中的字符跨度。"""

    def __init__(self, vocab_path: Path) -> None:
        self.token_to_id: Dict[str, int] = {}
        self.id_to_token: Dict[int, str] = {}
        with vocab_path.open("r", encoding="utf-8") as f:
            for idx, line in enumerate(f):
                token = line.rstrip("\r\n")
                self.token_to_id[token] = idx
                self.id_to_token[idx] = token
        self.cls_id = self.token_to_id.get("[CLS]", 101)
        self.sep_id = self.token_to_id.get("[SEP]", 102)
        self.unk_id = self.token_to_id.get("[UNK]", 100)
        self.pad_id = self.token_to_id.get("[PAD]", 0)

    @staticmethod
    def _is_punctuation(ch: str) -> bool:
        cp = ord(ch)
        if (33 <= cp <= 47) or (58 <= cp <= 64) or (91 <= cp <= 96) or (123 <= cp <= 126):
            return True
        return unicodedata.category(ch).startswith("P")

    def _basic_tokenize_with_spans(self, text: str) -> List[Tuple[str, int, int]]:
        spans: List[Tuple[str, int, int]] = []
        i = 0
        n = len(text)
        while i < n:
            ch = text[i]
            if ch.isspace() or unicodedata.category(ch).startswith("C"):
                i += 1
                continue
            if _is_cjk_char(ch) or self._is_punctuation(ch):
                spans.append((ch.lower(), i, i + 1))
                i += 1
                continue
            start = i
            while i < n:
                cur = text[i]
                if cur.isspace() or unicodedata.category(cur).startswith("C") or _is_cjk_char(cur) or self._is_punctuation(cur):
                    break
                i += 1
            spans.append((text[start:i].lower(), start, i))
        return spans

    def _wordpiece(self, token: str) -> List[str]:
        if token in self.token_to_id:
            return [token]
        if len(token) > 100:
            return ["[UNK]"]
        sub_tokens: List[str] = []
        start = 0
        while start < len(token):
            end = len(token)
            matched = None
            while start < end:
                substr = token[start:end]
                if start > 0:
                    substr = "##" + substr
                if substr in self.token_to_id:
                    matched = substr
                    break
                end -= 1
            if matched is None:
                return ["[UNK]"]
            sub_tokens.append(matched)
            start = end
        return sub_tokens

    def encode_with_spans(self, text: str, max_length: int = 512) -> Tuple[List[int], List[Tuple[int, int]]]:
        """返回 (input_ids, token_spans)，其中 token_spans[i] 为该 token 对应原文 [start, end)（CLS/SEP 为 (-1, -1)）。"""
        ids: List[int] = [self.cls_id]
        spans: List[Tuple[int, int]] = [(-1, -1)]
        limit = max_length - 1
        for tok, start, end in self._basic_tokenize_with_spans(text):
            pieces = self._wordpiece(tok)
            if len(ids) + len(pieces) > limit:
                break
            if len(pieces) == 1:
                ids.append(self.token_to_id.get(pieces[0], self.unk_id))
                spans.append((start, end))
            else:
                # 多子词英文单词统一标记为同一 span（校对层会跳过非中文单字符修改）
                for p in pieces:
                    ids.append(self.token_to_id.get(p, self.unk_id))
                    spans.append((start, end))
        ids.append(self.sep_id)
        spans.append((-1, -1))
        return ids, spans


def verify_model_manifest(model_dir: Path, verify_hash: bool = True) -> Dict[str, object]:
    manifest_path = model_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"模型目录缺少 manifest.json: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = manifest.get("files", {})
    if verify_hash and isinstance(files, dict):
        for fname, meta in files.items():
            fpath = model_dir / fname
            if not fpath.is_file():
                raise FileNotFoundError(f"模型文件缺失: {fpath}")
            expected = meta.get("sha256") if isinstance(meta, dict) else None
            if expected:
                actual = _sha256_file(fpath)
                if actual.lower() != str(expected).lower():
                    raise RuntimeError(f"模型文件 SHA-256 校验失败: {fname}")
    return manifest


class MacBertOnnxCorrector(BaseCorrector):
    """基于 ONNX Runtime CPUExecutionProvider 的中文错别字校对器。"""

    def __init__(self, intra_op_num_threads: int = 4, verify_hash: bool = True) -> None:
        self.intra_op_num_threads = max(1, int(intra_op_num_threads))
        self.verify_hash = verify_hash
        self.session: Optional[ort.InferenceSession] = None
        self.tokenizer: Optional[SimpleBertCharTokenizer] = None
        self.max_seq_len: int = 512
        self.model_id: str = ""
        self.input_names: List[str] = []

    @property
    def is_loaded(self) -> bool:
        return self.session is not None and self.tokenizer is not None

    def load(
        self,
        model_dir: str,
        provider: str = "CPUExecutionProvider",
        fallback_model_dir: Optional[str] = None,
    ) -> None:
        target = Path(model_dir)
        try:
            self._load_single(target, provider)
        except Exception:
            if fallback_model_dir and Path(fallback_model_dir) != target:
                self._load_single(Path(fallback_model_dir), provider)
            else:
                raise

    def _load_single(self, model_dir: Path, provider: str) -> None:
        manifest = verify_model_manifest(model_dir, verify_hash=self.verify_hash)
        onnx_path = model_dir / "model.onnx"
        vocab_path = model_dir / "vocab.txt"
        if not onnx_path.is_file() or not vocab_path.is_file():
            raise FileNotFoundError(f"模型目录缺少 model.onnx 或 vocab.txt: {model_dir}")

        sess_opts = ort.SessionOptions()
        sess_opts.intra_op_num_threads = self.intra_op_num_threads
        sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

        available = ort.get_available_providers()
        providers = [provider] if provider in available else ["CPUExecutionProvider"]
        if "CPUExecutionProvider" not in providers:
            providers.append("CPUExecutionProvider")

        self.session = ort.InferenceSession(str(onnx_path), sess_options=sess_opts, providers=providers)
        self.input_names = [inp.name for inp in self.session.get_inputs()]
        self.tokenizer = SimpleBertCharTokenizer(vocab_path)
        self.max_seq_len = int(manifest.get("max_seq_len", 512))
        self.model_id = str(manifest.get("model_id", model_dir.name))

    def unload(self) -> None:
        self.session = None
        self.tokenizer = None
        self.input_names = []

    def check_batch(self, sentences: List[str]) -> List[List[CorrectionItem]]:
        if not self.is_loaded or self.session is None or self.tokenizer is None:
            raise RuntimeError("纠错模型尚未加载")
        if not sentences:
            return []

        encoded_ids: List[List[int]] = []
        encoded_spans: List[List[Tuple[int, int]]] = []
        max_len = 0
        for sent in sentences:
            ids, spans = self.tokenizer.encode_with_spans(sent, max_length=self.max_seq_len)
            encoded_ids.append(ids)
            encoded_spans.append(spans)
            if len(ids) > max_len:
                max_len = len(ids)

        batch_size = len(sentences)
        pad_id = self.tokenizer.pad_id
        input_ids = np.full((batch_size, max_len), pad_id, dtype=np.int64)
        attention_mask = np.zeros((batch_size, max_len), dtype=np.int64)
        token_type_ids = np.zeros((batch_size, max_len), dtype=np.int64)

        for i, ids in enumerate(encoded_ids):
            L = len(ids)
            input_ids[i, :L] = ids
            attention_mask[i, :L] = 1

        feed = {"input_ids": input_ids, "attention_mask": attention_mask}
        if "token_type_ids" in self.input_names:
            feed["token_type_ids"] = token_type_ids

        logits = self.session.run(["logits"], feed)[0]  # [B, T, V]
        # 稳定 softmax
        shifted = logits - np.max(logits, axis=-1, keepdims=True)
        exp = np.exp(shifted)
        probs = exp / np.sum(exp, axis=-1, keepdims=True)

        results: List[List[CorrectionItem]] = []
        for i, sent in enumerate(sentences):
            items: List[CorrectionItem] = []
            spans = encoded_spans[i]
            ids = encoded_ids[i]
            for pos in range(1, len(ids) - 1):
                start, end = spans[pos]
                if start < 0 or end - start != 1:
                    continue
                orig_ch = sent[start:end]
                # 仅校对汉字，避免将英文/数字/标点误改
                if not _is_chinese_punct_or_cjk(orig_ch):
                    continue
                cur_id = ids[pos]
                pred_id = int(np.argmax(probs[i, pos]))
                if pred_id == cur_id:
                    continue
                pred_tok = self.tokenizer.id_to_token.get(pred_id, "")
                # 过滤特殊 token、子词、非单汉字建议
                if len(pred_tok) != 1 or not _is_cjk_char(pred_tok):
                    continue
                conf = float(probs[i, pos, pred_id])
                if conf < LOW_CONFIDENCE:
                    continue
                level = "high" if conf >= HIGH_CONFIDENCE else "low"
                items.append(
                    CorrectionItem(
                        start=start,
                        end=end,
                        original=orig_ch,
                        suggested=pred_tok,
                        confidence=round(conf, 4),
                        level=level,
                        category="typo",
                        edit_type="replace",
                        source="model",
                        auto_applicable=(level == "high"),
                    )
                )
            results.append(items)
        return results
