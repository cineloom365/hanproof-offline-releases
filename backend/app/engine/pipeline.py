"""三阶段离线简中校对流水线（PRD/TDD v2.1 第 4.2 节与第 4.4 节预留）。

阶段 1：前置固定混淆词表（custom_typos + 内置易错成语精准命中）
阶段 2：智能按句切分 -> 批量 ONNX 模型推理（BaseCorrector）
阶段 3：后置白名单（whitelist_terms）与置信度分级（>=0.85 高置信 / 0.55~0.85 低置信 / <0.55 丢弃）
预留  ：NoOpEnhancementEngine（v1.0 不耗时、不触发）
"""

from __future__ import annotations

import inspect
import re
import time
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .base_corrector import BaseCorrector, CorrectionItem
from .diff_guard import filter_safe_refinements
from .enhancement_base import BaseEnhancementEngine, NoOpEnhancementEngine
from .idioms import (
    BUILTIN_IDIOM_TERMS,
    BUILTIN_SAFE_TERMS,
    KNOWN_IDIOM_TYPOS,
    MAX_BUILTIN_IDIOM_LEN,
    lookup_idiom_note,
)

SENTENCE_SPLIT_RE = re.compile(r"[^。！？；\n]+[。！？；\n]*")
DEFAULT_MAX_SENT_CHARS = 240
HIGH_CONF_THRESHOLD = 0.85
LOW_CONF_THRESHOLD = 0.55

# 高确定性叠词副词 + 「的」 + 动词/形容词（排除常见名词尾字）低置信度「的 → 地」建议规则
_AA_ADVERBS = (
    "匆匆|悄悄|慢慢|默默|轻轻|紧紧|缓缓|渐渐|静静|狠狠|稳稳|深深|远远|"
    "急急|偷偷|怯怯|频频|切切|迟迟|苦苦|死死|猛猛|呆呆|傻傻|乖乖|牢牢|久久|直直"
)
_NOUN_FOLLOW_CHARS = (
    "人身事物流话心声眼感样气光水风云雨雪泪爱情意梦路门房家日夜年月时刻处边中上下里外前后"
    "的子忙步客者脸手脚头眉眸神色态度味香音景界场点段篇章句词名号影的得地呢吗吧啊啦么哦呀"
)
_NOUN_FOLLOW_SET = set(_NOUN_FOLLOW_CHARS)


def _match_aa_de_suggestions(
    text: str,
    non_zh_spans: Sequence[Sequence[int]],
    claimed: Sequence[Tuple[int, int]],
    whitelist: Set[str],
) -> List[CorrectionItem]:
    items: List[CorrectionItem] = []
    for m in re.finditer(rf"(?:{_AA_ADVERBS})(的)([\u4e00-\u9fff])", text):
        de_s, de_e = m.start(1), m.end(1)
        follow = m.group(2)
        if follow in _NOUN_FOLLOW_SET:
            continue
        if _overlaps_span(de_s, de_e, non_zh_spans) or _overlaps_span(de_s, de_e, claimed):
            continue
        if _covers_whitelist(text, de_s, de_e, whitelist):
            continue
        items.append(
            CorrectionItem(
                start=de_s,
                end=de_e,
                original="的",
                suggested="地",
                confidence=0.72,
                level="low",
                category="typo",
                edit_type="replace",
                source="rule",
                auto_applicable=False,
                note="修饰动词作状语时通常写作「地」",
            )
        )
    return items


def split_sentences_with_offsets(text: str, max_chars: int = DEFAULT_MAX_SENT_CHARS) -> List[Tuple[int, int, str]]:
    """按中文句末标点切分句子并保留在块内 check_text 的字符偏移。"""
    if not text:
        return []
    chunks: List[Tuple[int, int, str]] = []
    for match in SENTENCE_SPLIT_RE.finditer(text):
        seg_start, seg_end = match.start(), match.end()
        seg_text = match.group(0)
        if len(seg_text) <= max_chars:
            if seg_text.strip():
                chunks.append((seg_start, seg_end, seg_text))
        else:
            # 超长无标点段落按逗号二次切分，最后硬切片兜底
            cursor = 0
            while cursor < len(seg_text):
                end_pos = min(cursor + max_chars, len(seg_text))
                if end_pos < len(seg_text):
                    comma_pos = max(
                        seg_text.rfind("，", cursor, end_pos),
                        seg_text.rfind(",", cursor, end_pos),
                        seg_text.rfind("、", cursor, end_pos),
                    )
                    if comma_pos > cursor + 20:
                        end_pos = comma_pos + 1
                sub = seg_text[cursor:end_pos]
                if sub.strip():
                    chunks.append((seg_start + cursor, seg_start + end_pos, sub))
                cursor = end_pos
    return chunks


def _overlaps_span(start: int, end: int, spans: Sequence[Sequence[int]]) -> bool:
    for sp in spans:
        if len(sp) != 2:
            continue
        sp_s, sp_e = int(sp[0]), int(sp[1])
        if start < sp_e and end > sp_s:
            return True
    return False


def _match_rule_dict(
    text: str,
    rules: Dict[str, str],
    non_zh_spans: Sequence[Sequence[int]],
    source: str,
    category: str,
) -> List[CorrectionItem]:
    items: List[CorrectionItem] = []
    if not rules:
        return items
    # 按词长降序匹配，减少短词抢占
    occupied: List[Tuple[int, int]] = []
    for wrong in sorted(rules.keys(), key=len, reverse=True):
        if not wrong:
            continue
        right = rules[wrong]
        if wrong == right:
            continue
        pos = 0
        while True:
            idx = text.find(wrong, pos)
            if idx < 0:
                break
            end = idx + len(wrong)
            pos = idx + 1
            if _overlaps_span(idx, end, non_zh_spans) or _overlaps_span(idx, end, occupied):
                continue
            note = lookup_idiom_note(wrong, right)
            items.append(
                CorrectionItem(
                    start=idx,
                    end=end,
                    original=wrong,
                    suggested=right,
                    confidence=1.0,
                    level="high",
                    category="idiom" if category == "idiom" else "typo",
                    edit_type="replace",
                    source=source,
                    auto_applicable=True,
                    note=note,
                )
            )
            occupied.append((idx, end))
    return items


def _covers_whitelist(text: str, start: int, end: int, whitelist: Set[str]) -> bool:
    if not whitelist:
        return False
    for term in whitelist:
        if not term:
            continue
        search_from = max(0, start - len(term) + 1)
        search_to = min(len(text), end + len(term) - 1)
        window = text[search_from:search_to]
        rel_start = window.find(term)
        while rel_start >= 0:
            abs_s = search_from + rel_start
            abs_e = abs_s + len(term)
            if start >= abs_s and end <= abs_e:
                return True
            rel_start = window.find(term, rel_start + 1)
    return False


def _covers_safe_set(text: str, start: int, end: int, terms: object, max_len: int) -> bool:
    """O(max_len^2) 子串哈希查找，供万条级正写成语防误报使用。"""
    if not terms or max_len <= 0:
        return False
    hit_len = end - start
    if hit_len > max_len:
        return False
    text_len = len(text)
    min_s = max(0, end - max_len)
    for abs_s in range(min_s, start + 1):
        max_e = min(text_len, abs_s + max_len)
        for abs_e in range(end, max_e + 1):
            if text[abs_s:abs_e] in terms:  # type: ignore[operator]
                return True
    return False


def _merge_adjacent_idiom_or_note(text: str, item: CorrectionItem) -> CorrectionItem:
    """若模型检出的单字替换恰好落在已知易错成语中，则升级提示为完整成语并附释义。"""
    for wrong, (right, note) in KNOWN_IDIOM_TYPOS.items():
        if len(wrong) != len(right):
            continue
        search_from = max(0, item.start - len(wrong) + 1)
        search_to = min(len(text), item.end + len(wrong) - 1)
        idx = text.find(wrong, search_from, search_to)
        if idx >= 0 and idx <= item.start and item.end <= idx + len(wrong):
            rel = item.start - idx
            if right[rel] == item.suggested:
                return CorrectionItem(
                    start=idx,
                    end=idx + len(wrong),
                    original=wrong,
                    suggested=right,
                    confidence=item.confidence,
                    level=item.level,
                    category="idiom",
                    edit_type="replace",
                    source=item.source,
                    auto_applicable=(item.level == "high"),
                    note=note,
                )
    return item


class SpellCheckPipeline:
    """三阶段离线检错流水线。"""

    def __init__(
        self,
        corrector: Optional[BaseCorrector] = None,
        enhancement_engine: Optional[BaseEnhancementEngine] = None,
        batch_size: int = 16,
    ) -> None:
        self.corrector = corrector
        self.enhancement_engine: BaseEnhancementEngine = enhancement_engine or NoOpEnhancementEngine()
        self.batch_size = max(1, batch_size)

    def check_blocks(
        self,
        blocks: List[Dict[str, object]],
        custom_typos: Optional[Dict[str, str]] = None,
        whitelist_terms: Optional[Sequence[str]] = None,
        max_edit_ratio: float = 0.30,
        use_enhancement: bool = False,
        enhancement_mode: str = "verify",
        cancel_event: object = None,
    ) -> Tuple[List[Dict[str, object]], int]:
        """执行三阶段检错，返回 (issues_list, elapsed_ms)。"""
        t0 = time.perf_counter()
        typo_map = dict(custom_typos or {})
        whitelist_set: Set[str] = {t.strip() for t in (whitelist_terms or []) if t and t.strip()}

        all_issues: List[Dict[str, object]] = []
        # 收集需要送入模型的句子
        batch_meta: List[Tuple[int, int, str, List[Sequence[int]], List[int], str]] = []
        batch_texts: List[str] = []
        # 记录每个 block 内已被前置规则命中的区间，避免重复报告
        block_claimed: Dict[int, List[Tuple[int, int]]] = {}

        for block in blocks:
            if block.get("skip_check"):
                continue
            block_id = int(block.get("block_id", 0))
            check_text = str(block.get("check_text", ""))
            offset_map = list(block.get("offset_map", []))
            non_zh_spans = list(block.get("non_zh_spans", []))
            if not check_text.strip():
                continue

            claimed: List[Tuple[int, int]] = []
            # 阶段 1a：用户自定义高频混淆词表
            custom_hits = _match_rule_dict(check_text, typo_map, non_zh_spans, source="custom_typo", category="typo")
            for hit in custom_hits:
                claimed.append((hit.start, hit.end))
                all_issues.append(self._serialize_issue(block_id, hit, offset_map))

            # 阶段 1b：内置已知易错成语（若用户未自定义覆盖）
            idiom_rules = {w: r for w, (r, _) in KNOWN_IDIOM_TYPOS.items()}
            idiom_hits = _match_rule_dict(check_text, idiom_rules, non_zh_spans + claimed, source="model", category="idiom")
            for hit in idiom_hits:
                if _covers_whitelist(check_text, hit.start, hit.end, whitelist_set):
                    continue
                claimed.append((hit.start, hit.end))
                all_issues.append(self._serialize_issue(block_id, hit, offset_map))

            block_claimed[block_id] = claimed

            # 准备阶段 2 句级切片
            for sent_start, _sent_end, sent_text in split_sentences_with_offsets(check_text):
                batch_meta.append((block_id, sent_start, check_text, non_zh_spans, offset_map, sent_text))
                batch_texts.append(sent_text)

        # 阶段 2：批量模型推理
        if self.corrector is not None and batch_texts:
            model_results: List[List[CorrectionItem]] = []
            for start_idx in range(0, len(batch_texts), self.batch_size):
                sub_batch = batch_texts[start_idx : start_idx + self.batch_size]
                model_results.extend(self.corrector.check_batch(sub_batch))

            # 可选：离线增强包深度校对模式（仅在显式启用且模型已加载时触发）
            if use_enhancement and enhancement_mode == "full" and self.enhancement_engine.is_available():
                candidate_indices = list(range(len(batch_texts)))
                if cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)():
                    return [], int((time.perf_counter() - t0) * 1000)
                refine_fn = self.enhancement_engine.refine_sentences
                if "cancel_event" in inspect.signature(refine_fn).parameters:
                    refined = refine_fn(batch_texts, candidate_indices, cancel_event=cancel_event)
                else:
                    refined = refine_fn(batch_texts, candidate_indices)
                if cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)():
                    return [], int((time.perf_counter() - t0) * 1000)
                for idx, extra_items in refined.items():
                    if 0 <= idx < len(model_results):
                        safe_items = filter_safe_refinements(batch_texts[idx], extra_items, max_edit_ratio)
                        model_results[idx].extend(safe_items)

            # 阶段 3：后置白名单过滤与置信度分级
            seen_keys: Set[Tuple[int, int, int]] = set()
            for (block_id, sent_start, check_text, non_zh_spans, offset_map, _sent_text), items in zip(
                batch_meta, model_results
            ):
                claimed = block_claimed.get(block_id, [])
                for raw_item in items:
                    if raw_item.confidence < LOW_CONF_THRESHOLD:
                        continue
                    abs_start = sent_start + raw_item.start
                    abs_end = sent_start + raw_item.end
                    if abs_end > len(check_text):
                        continue
                    if _overlaps_span(abs_start, abs_end, non_zh_spans):
                        continue
                    if _overlaps_span(abs_start, abs_end, claimed):
                        continue

                    # 过滤缺乏上下文性别依据的模型误报：他 <-> 她（避免「他生气的打碎玻璃」被误报为「她」）
                    if (
                        raw_item.source == "model"
                        and raw_item.original in ("他", "她")
                        and raw_item.suggested in ("他", "她")
                    ):
                        continue

                    # 过滤叠字人名/拟声词（如「莉莉」->「黎莉」）上的低置信度单字模型猜改
                    if (
                        raw_item.source == "model"
                        and len(raw_item.original) == 1
                        and raw_item.confidence < 0.90
                    ):
                        prev_ch = check_text[abs_start - 1] if abs_start > 0 else ""
                        next_ch = check_text[abs_end] if abs_end < len(check_text) else ""
                        if prev_ch == raw_item.original or next_ch == raw_item.original:
                            continue

                    # 可选：离线增强包复核模式（仅复核初筛模型疑似项，过滤误报而不影响规则命中）
                    if (
                        use_enhancement
                        and enhancement_mode == "verify"
                        and raw_item.source == "model"
                        and self.enhancement_engine.is_available()
                        and hasattr(self.enhancement_engine, "verify_candidate")
                    ):
                        if cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)():
                            return [], int((time.perf_counter() - t0) * 1000)
                        keep = self.enhancement_engine.verify_candidate(
                            _sent_text, raw_item.original, raw_item.suggested
                        )
                        if not keep:
                            continue

                    level = (
                        "high"
                        if (
                            raw_item.confidence >= HIGH_CONF_THRESHOLD
                            and raw_item.level == "high"
                            and raw_item.edit_type == "replace"
                            and raw_item.category not in ("word_order", "grammar")
                            and raw_item.auto_applicable
                        )
                        else "low"
                    )
                    auto_applicable = level == "high"
                    normalized = CorrectionItem(
                        start=abs_start,
                        end=abs_end,
                        original=raw_item.original,
                        suggested=raw_item.suggested,
                        confidence=raw_item.confidence,
                        level=level,
                        category=raw_item.category,
                        edit_type=raw_item.edit_type,
                        source=raw_item.source,
                        auto_applicable=auto_applicable,
                        note=raw_item.note or lookup_idiom_note(raw_item.original, raw_item.suggested),
                    )
                    normalized = _merge_adjacent_idiom_or_note(check_text, normalized)

                    if _covers_whitelist(check_text, normalized.start, normalized.end, whitelist_set):
                        continue
                    if normalized.source == "model" and (
                        _covers_whitelist(check_text, normalized.start, normalized.end, BUILTIN_SAFE_TERMS)
                        or _covers_safe_set(
                            check_text,
                            normalized.start,
                            normalized.end,
                            BUILTIN_IDIOM_TERMS,
                            MAX_BUILTIN_IDIOM_LEN,
                        )
                    ):
                        continue
                    dedup_key = (block_id, normalized.start, normalized.end)
                    if dedup_key in seen_keys:
                        continue
                    seen_keys.add(dedup_key)
                    claimed.append((normalized.start, normalized.end))
                    all_issues.append(self._serialize_issue(block_id, normalized, offset_map))

        # 阶段 3b：补充叠词副词「AA的 + 动词」低置信度「的 → 地」建议（不覆盖已有命中、不参与自动替换）
        for block in blocks:
            if block.get("skip_check"):
                continue
            block_id = int(block.get("block_id", 0))
            check_text = str(block.get("check_text", ""))
            offset_map = list(block.get("offset_map", []))
            non_zh_spans = list(block.get("non_zh_spans", []))
            if not check_text.strip():
                continue
            claimed = block_claimed.get(block_id, [])
            for hit in _match_aa_de_suggestions(check_text, non_zh_spans, claimed, whitelist_set):
                claimed.append((hit.start, hit.end))
                all_issues.append(self._serialize_issue(block_id, hit, offset_map))

        all_issues.sort(key=lambda x: (int(x["block_id"]), int(x["start"])))
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return all_issues, elapsed_ms

    @staticmethod
    def _serialize_issue(block_id: int, item: CorrectionItem, offset_map: List[int]) -> Dict[str, object]:
        raw_start = offset_map[item.start] if 0 <= item.start < len(offset_map) else item.start
        if item.end > 0 and item.end - 1 < len(offset_map):
            raw_end = offset_map[item.end - 1] + 1
        else:
            raw_end = raw_start + len(item.original)
        return {
            "block_id": block_id,
            "start": item.start,
            "end": item.end,
            "raw_start": raw_start,
            "raw_end": raw_end,
            "original": item.original,
            "suggested": item.suggested,
            "confidence": item.confidence,
            "level": item.level,
            "category": item.category,
            "edit_type": item.edit_type,
            "source": item.source,
            "auto_applicable": item.auto_applicable,
            "note": item.note,
        }
