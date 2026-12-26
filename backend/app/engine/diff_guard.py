"""防幻觉 Diff 护栏模块（PRD/TDD v2.1 第 4.4 节）。

将离线增强包返回的整句修订结果通过字符级 SequenceMatcher 拆解为：
- replace（替换）
- insert（漏字补齐，auto_applicable=False）
- delete（多字删除，auto_applicable=False）
- reorder（邻字倒置/语序调整，auto_applicable=False）

防幻觉熔断：当单句改动率 > max_edit_ratio（默认 0.30）时自动整句熔断丢弃。
"""

from __future__ import annotations

from difflib import SequenceMatcher
from typing import List

from .base_corrector import CorrectionItem, EditType, IssueCategory

DEFAULT_MAX_EDIT_RATIO = 0.30


def compute_edit_ratio(original: str, candidate: str) -> float:
    if not original and not candidate:
        return 0.0
    if not original:
        return 1.0
    similarity = SequenceMatcher(None, original, candidate, autojunk=False).ratio()
    return round(1.0 - similarity, 6)


def _is_reorder_pair(src: str, dst: str) -> bool:
    """判断两个等长片段是否为字符换位（语序倒置，如「题问」->「问题」）。"""
    return len(src) >= 2 and len(src) == len(dst) and src != dst and sorted(src) == sorted(dst)


def build_corrections_from_diff(
    original_sentence: str,
    corrected_sentence: str,
    max_edit_ratio: float = DEFAULT_MAX_EDIT_RATIO,
    source: str = "enhancement_pack",
    confidence: float = 0.88,
) -> List[CorrectionItem]:
    """将增强模型输出的修订句安全拆解为 CorrectionItem 列表；超阈值时整句熔断返回空。"""
    src = original_sentence.strip()
    dst = corrected_sentence.strip()
    if not src or not dst or src == dst:
        return []

    if compute_edit_ratio(src, dst) > max_edit_ratio:
        return []

    # 对齐至 original_sentence 的内部偏移（保留前导空白）
    lead_offset = len(original_sentence) - len(original_sentence.lstrip())
    matcher = SequenceMatcher(None, src, dst, autojunk=False)
    raw_ops = [op for op in matcher.get_opcodes() if op[0] != "equal"]
    items: List[CorrectionItem] = []
    op_idx = 0

    while op_idx < len(raw_ops):
        tag, i1, i2, j1, j2 = raw_ops[op_idx]
        # 合并紧邻的 insert + delete / delete + insert（如 SequenceMatcher 将「题问→问题」拆成插「问」+删「问」）
        if op_idx + 1 < len(raw_ops):
            n_tag, ni1, ni2, nj1, nj2 = raw_ops[op_idx + 1]
            span_s, span_e = min(i1, ni1), max(i2, ni2)
            dst_s, dst_e = min(j1, nj1), max(j2, nj2)
            if (
                {tag, n_tag} == {"insert", "delete"}
                and span_e - span_s <= 4
                and dst_e - dst_s <= 4
                and _is_reorder_pair(src[span_s:span_e], dst[dst_s:dst_e])
            ):
                items.append(
                    CorrectionItem(
                        start=lead_offset + span_s,
                        end=lead_offset + span_e,
                        original=src[span_s:span_e],
                        suggested=dst[dst_s:dst_e],
                        confidence=round(confidence, 4),
                        level="low",
                        category="word_order",
                        edit_type="reorder",
                        source=source,
                        auto_applicable=False,
                        note=f"疑似语序倒置：「{src[span_s:span_e]}」→「{dst[dst_s:dst_e]}」",
                    )
                )
                op_idx += 2
                continue
        op_idx += 1

        orig_seg = src[i1:i2]
        new_seg = dst[j1:j2]

        edit_type: EditType
        category: IssueCategory
        auto_ok: bool
        note: str

        if tag == "insert":
            edit_type = "insert"
            category = "missing"
            auto_ok = False
            note = f"疑似漏字，建议补入「{new_seg}」"
        elif tag == "delete":
            edit_type = "delete"
            category = "redundant"
            auto_ok = False
            note = f"疑似多字，建议删除「{orig_seg}」"
        elif _is_reorder_pair(orig_seg, new_seg):
            edit_type = "reorder"
            category = "word_order"
            auto_ok = False
            note = f"疑似语序倒置：「{orig_seg}」→「{new_seg}」"
        else:
            edit_type = "replace"
            category = "typo" if len(orig_seg) == len(new_seg) and len(orig_seg) <= 2 else "grammar"
            auto_ok = category == "typo" and confidence >= 0.85
            note = "增强校对建议" if category == "typo" else "增强校对语法建议"

        level = "high" if (category == "typo" and confidence >= 0.85) else "low"
        items.append(
            CorrectionItem(
                start=lead_offset + i1,
                end=lead_offset + i2,
                original=orig_seg,
                suggested=new_seg,
                confidence=round(confidence, 4),
                level=level,
                category=category,
                edit_type=edit_type,
                source=source,
                auto_applicable=auto_ok,
                note=note,
            )
        )

    return items


def filter_safe_refinements(
    original_sentence: str,
    items: List[CorrectionItem],
    max_edit_ratio: float = DEFAULT_MAX_EDIT_RATIO,
) -> List[CorrectionItem]:
    """如增强包返回项总改动字符比例超过阈值，则整句熔断丢弃。"""
    if not items:
        return []
    edited_chars = 0
    for item in items:
        edited_chars += max(len(item.original), len(item.suggested))
    if original_sentence and (edited_chars / len(original_sentence)) > max_edit_ratio:
        return []
    return items
