"""统一双向简繁转换引擎（OpenCC 6 预设 + 地区词审校项 + 专名/多音字保护）。

PRD/TDD v2.1 第 5.2–5.4 节与第 6.2 节：
- 支持繁转简（tw2s / hk2s / t2s）与简转繁（s2tw / s2hk / s2t）共 6 套纯中文规则；
- 通用繁体（t2s / s2t）严格零地区词替换；
- 台湾（s2tw / tw2s）与香港（s2hk / hk2s）自动检出地区词差异并列为蓝虚线审校项；
- 专名/姓氏/多音字锁定并在审校清单中以紫点线（protected_term）明示；
- 一简多繁高风险单字（发/干/里/后/丑/复/历）支持候选列表与 1/2/3 热键秒切；
- 日韩汉字、URL、英文数字串、<!-- noconv -->、代码块与 YAML Frontmatter 绝不转换。
"""

from __future__ import annotations

import copy
import time
from typing import Any, Dict, List, Optional, Tuple

from opencc import OpenCC

from ..parsers.models import apply_edits_via_offset_map
from .ambiguity_protector import (
    collect_one_to_many_positions,
    collect_t2s_polyphone_positions,
    filter_protected_terms,
    load_builtin_rules,
)

SUPPORTED_RULES: Dict[str, Tuple[str, str, str]] = {
    # rule: (direction, region, html_lang)
    "tw2s": ("t2s", "tw", "zh-CN"),
    "hk2s": ("t2s", "hk", "zh-CN"),
    "t2s": ("t2s", "general", "zh-CN"),
    "s2tw": ("s2t", "tw", "zh-TW"),
    "s2hk": ("s2t", "hk", "zh-HK"),
    "s2t": ("s2t", "general", "zh-Hant"),
}


class BidirectionalConverter:
    def __init__(self) -> None:
        self._converters: Dict[str, OpenCC] = {
            "t2s": OpenCC("t2s"),
            "s2t": OpenCC("s2t"),
            "s2tw": OpenCC("s2tw"),
            "s2hk": OpenCC("s2hk"),
            "tw2sp": OpenCC("tw2sp"),
            "s2twp": OpenCC("s2twp"),
        }
        self._builtin = load_builtin_rules()

    def _convert_char_or_span(self, text: str, rule: str) -> str:
        if rule == "s2tw":
            return self._converters["s2tw"].convert(text)
        if rule == "s2hk":
            return self._converters["s2hk"].convert(text)
        if rule == "s2t":
            return self._converters["s2t"].convert(text)
        return self._converters["t2s"].convert(text)

    def _collect_protected_and_phrase_overrides(
        self,
        text: str,
        direction: str,
        region: str,
        db_protected_terms: Optional[List[Dict[str, Any]]],
        non_zh_spans: List[Tuple[int, int]],
    ) -> Tuple[Dict[int, Tuple[int, str, str, str]], List[Tuple[int, int]], List[Dict[str, Any]]]:
        """在文本中定位所有专名保护项与固定短语修正项。

        返回:
        - replacements: {start: (end, original, target, kind)}
        - protected_spans: [(start, end), ...]
        - review_items_raw: 尚未附加 block_id 的审校项
        """
        replacements: Dict[int, Tuple[int, str, str, str]] = {}
        protected_spans: List[Tuple[int, int]] = []
        review_items_raw: List[Dict[str, Any]] = []
        claimed: List[Tuple[int, int]] = list(non_zh_spans)

        def _overlaps(s: int, e: int) -> bool:
            return any(s < ce and e > cs for cs, ce in claimed)

        # 1. 最高优先级：专名 / 姓氏 / 多音字保护表
        builtin_prot = list(self._builtin.get("protected_terms", []))  # type: ignore[arg-type]
        prot_list = filter_protected_terms(builtin_prot, db_protected_terms, direction, region)
        for entry in prot_list:
            src = entry["source_term"]
            tgt = entry["target_term"]
            note = entry["note"]
            pos = 0
            while True:
                idx = text.find(src, pos)
                if idx < 0:
                    break
                end = idx + len(src)
                pos = idx + 1
                if _overlaps(idx, end):
                    continue
                claimed.append((idx, end))
                protected_spans.append((idx, end))
                replacements[idx] = (end, src, tgt, "protected")
                review_items_raw.append(
                    {
                        "type": "protected_term",
                        "level": "protected",
                        "color": "#805AD5",
                        "source_start": idx,
                        "source_end": end,
                        "original": src,
                        "suggested": tgt,
                        "default_applied": tgt,
                        "action_mode": "keep_original",
                        "candidates": [tgt] if tgt == src else [tgt, src],
                        "note": note,
                    }
                )

        # 2. 繁转简固定多音字短语修正（如 看著->看着、乾杯->干杯）
        if direction == "t2s":
            phrase_fixes: Dict[str, str] = dict(self._builtin.get("t2s_phrase_fixes", {}))  # type: ignore[arg-type]
            for src in sorted(phrase_fixes.keys(), key=len, reverse=True):
                tgt = phrase_fixes[src]
                pos = 0
                while True:
                    idx = text.find(src, pos)
                    if idx < 0:
                        break
                    end = idx + len(src)
                    pos = idx + 1
                    if _overlaps(idx, end):
                        continue
                    claimed.append((idx, end))
                    protected_spans.append((idx, end))
                    replacements[idx] = (end, src, tgt, "phrase_fix")

        return replacements, protected_spans, review_items_raw

    def _collect_regional_terms(
        self,
        text: str,
        rule: str,
        region: str,
        direction: str,
        regional_overrides: Optional[List[Dict[str, Any]]],
        blocked_spans: List[Tuple[int, int]],
    ) -> Tuple[Dict[int, Tuple[int, str, str, str]], List[Dict[str, Any]]]:
        """收集地区习惯用词替换项（仅 tw / hk 规则启用，t2s / s2t 严格零地区词替换）。"""
        if region == "general":
            return {}, []

        all_regional: Dict[str, Dict[str, str]] = dict(self._builtin.get("regional_terms", {}))  # type: ignore[arg-type]
        term_map: Dict[str, Tuple[str, str]] = {}
        for src, tgt in all_regional.get(rule, {}).items():
            term_map[src] = (tgt, "suggest")

        # 叠加用户在 SQLite convert_regional_overrides 中的自定义覆盖
        for ov in regional_overrides or []:
            if str(ov.get("direction")) != direction or str(ov.get("region")) != region:
                continue
            src = str(ov.get("source_term", ""))
            tgt = str(ov.get("target_term", ""))
            mode = str(ov.get("action_mode", "suggest"))
            if src:
                term_map[src] = (tgt, mode)

        claimed = list(blocked_spans)
        replacements: Dict[int, Tuple[int, str, str, str]] = {}
        review_items: List[Dict[str, Any]] = []

        def _overlaps(s: int, e: int) -> bool:
            return any(s < ce and e > cs for cs, ce in claimed)

        for src in sorted(term_map.keys(), key=len, reverse=True):
            tgt, mode = term_map[src]
            pos = 0
            while True:
                idx = text.find(src, pos)
                if idx < 0:
                    break
                end = idx + len(src)
                pos = idx + 1
                if _overlaps(idx, end):
                    continue
                claimed.append((idx, end))
                glyph_only = self._convert_char_or_span(src, rule)
                applied = glyph_only if mode == "keep_original" else tgt
                replacements[idx] = (end, src, applied, "regional")
                review_items.append(
                    {
                        "type": "regional_term",
                        "level": "regional",
                        "color": "#3182CE",
                        "source_start": idx,
                        "source_end": end,
                        "original": src,
                        "suggested": tgt,
                        "glyph_only": glyph_only,
                        "default_applied": applied,
                        "action_mode": mode,
                        "candidates": [tgt, glyph_only] if tgt != glyph_only else [tgt],
                        "note": f"地区用词：{src} → {tgt}",
                    }
                )

        return replacements, review_items

    def _transform_text_with_spans(
        self,
        text: str,
        rule: str,
        non_zh_spans: List[Tuple[int, int]],
        override_replacements: Dict[int, Tuple[int, str, str, str]],
    ) -> Tuple[str, List[Tuple[int, int, int, int]]]:
        """逐段执行转换，跳过非中文隔离段与已锁定替换段，返回 (converted_text, segment_offset_map)。

        segment_offset_map 元素为 (src_start, src_end, tgt_start, tgt_end)，供审校面板精确定位译文高亮。
        """
        n = len(text)
        skip_intervals: List[Tuple[int, int, str]] = []
        for s, e in non_zh_spans:
            if 0 <= s < e <= n:
                skip_intervals.append((s, e, text[s:e]))
        for s, (e, _orig, tgt, _kind) in override_replacements.items():
            if 0 <= s < e <= n:
                skip_intervals.append((s, e, tgt))
        skip_intervals.sort(key=lambda x: x[0])

        out_parts: List[str] = []
        seg_map: List[Tuple[int, int, int, int]] = []
        cursor = 0
        tgt_cursor = 0
        for s_pos, e_pos, locked_text in skip_intervals:
            if s_pos < cursor:
                continue
            if cursor < s_pos:
                plain_chunk = text[cursor:s_pos]
                converted = self._convert_char_or_span(plain_chunk, rule)
                out_parts.append(converted)
                seg_map.append((cursor, s_pos, tgt_cursor, tgt_cursor + len(converted)))
                tgt_cursor += len(converted)
            out_parts.append(locked_text)
            seg_map.append((s_pos, e_pos, tgt_cursor, tgt_cursor + len(locked_text)))
            tgt_cursor += len(locked_text)
            cursor = e_pos

        if cursor < n:
            plain_chunk = text[cursor:n]
            converted = self._convert_char_or_span(plain_chunk, rule)
            out_parts.append(converted)
            seg_map.append((cursor, n, tgt_cursor, tgt_cursor + len(converted)))

        return "".join(out_parts), seg_map

    @staticmethod
    def _map_source_to_target(
        src_start: int,
        src_end: int,
        seg_map: List[Tuple[int, int, int, int]],
    ) -> Tuple[int, int]:
        lo, hi = 0, len(seg_map) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            s1, s2, t1, t2 = seg_map[mid]
            if src_start < s1:
                hi = mid - 1
            elif src_start >= s2:
                lo = mid + 1
            else:
                if src_end <= s2 and (s2 - s1) == (t2 - t1):
                    delta = src_start - s1
                    return t1 + delta, t1 + delta + (src_end - src_start)
                return t1, t2
        return src_start, src_end

    def convert_blocks(
        self,
        blocks: List[Dict[str, Any]],
        direction: str,
        rule: str,
        regional_terms_mode: str = "suggest",
        skip_blockquote: bool = False,
        check_quotes: bool = False,
        db_protected_terms: Optional[List[Dict[str, Any]]] = None,
        db_regional_overrides: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        if rule not in SUPPORTED_RULES:
            raise ValueError(f"不支持的转换规则: {rule}")
        rule_dir, region, html_lang = SUPPORTED_RULES[rule]
        if direction not in ("t2s", "s2t"):
            direction = rule_dir

        source_blocks = copy.deepcopy(blocks)
        target_blocks: List[Dict[str, Any]] = []
        review_items: List[Dict[str, Any]] = []

        for blk in source_blocks:
            block_id = int(blk.get("block_id", 0))
            btype = str(blk.get("type", "paragraph"))
            raw_text = str(blk.get("raw_text", ""))
            check_text = str(blk.get("check_text", raw_text))
            offset_map = list(blk.get("offset_map", list(range(len(raw_text)))))
            skip_convert = bool(blk.get("skip_convert", False)) or (skip_blockquote and btype == "blockquote")

            tgt_blk = copy.deepcopy(blk)
            if skip_convert or not check_text:
                target_blocks.append(tgt_blk)
                continue

            non_zh_spans: List[Tuple[int, int]] = [
                (int(sp[0]), int(sp[1])) for sp in blk.get("non_zh_spans", []) if len(sp) == 2
            ]

            prot_repl, prot_spans, prot_reviews = self._collect_protected_and_phrase_overrides(
                check_text, direction, region, db_protected_terms, non_zh_spans
            )

            blocked_for_regional = non_zh_spans + prot_spans
            if regional_terms_mode == "keep_original":
                reg_repl: Dict[int, Tuple[int, str, str, str]] = {}
                reg_reviews: List[Dict[str, Any]] = []
            else:
                reg_repl, reg_reviews = self._collect_regional_terms(
                    check_text,
                    rule,
                    region,
                    direction,
                    db_regional_overrides,
                    blocked_for_regional,
                )
                # 若调用方请求全部 auto，则覆盖默认 suggest
                if regional_terms_mode == "auto":
                    for item in reg_reviews:
                        item["action_mode"] = "auto"

            merged_repl = {}
            merged_repl.update(prot_repl)
            merged_repl.update(reg_repl)

            converted_check, seg_map = self._transform_text_with_spans(
                check_text, rule, non_zh_spans, merged_repl
            )

            # 若不勾选引号内转换，可额外保留（当前默认 check_quotes=True/False 统一按配置透传）
            _ = check_quotes

            # 精准映射回 raw_text（保留 Markdown 粗体/链接/代码/HTML）
            if converted_check != check_text:
                if len(converted_check) == len(check_text):
                    # 等长逐字替换，最大限度保留 ** 等中间符号
                    edits = [
                        {"start": i, "end": i + 1, "replacement": converted_check[i]}
                        for i in range(len(check_text))
                        if converted_check[i] != check_text[i]
                    ]
                    new_raw = apply_edits_via_offset_map(raw_text, offset_map, edits)
                else:
                    # 存在不等长地区词替换：按段倒序回写
                    edits = []
                    for s1, s2, t1, t2 in seg_map:
                        if check_text[s1:s2] != converted_check[t1:t2]:
                            edits.append({"start": s1, "end": s2, "replacement": converted_check[t1:t2]})
                    new_raw = apply_edits_via_offset_map(raw_text, offset_map, edits)
            else:
                new_raw = raw_text

            tgt_blk["check_text"] = converted_check
            tgt_blk["raw_text"] = new_raw
            target_blocks.append(tgt_blk)

            # 汇总审校项：专名保护（紫点线）
            for item in prot_reviews:
                t1, t2 = self._map_source_to_target(item["source_start"], item["source_end"], seg_map)
                review_items.append(
                    {
                        "block_id": block_id,
                        "type": item["type"],
                        "level": item["level"],
                        "color": item["color"],
                        "source_start": item["source_start"],
                        "source_end": item["source_end"],
                        "target_start": t1,
                        "target_end": t2,
                        "original": item["original"],
                        "suggested": item["suggested"],
                        "default_applied": item["default_applied"],
                        "action_mode": item["action_mode"],
                        "candidates": item["candidates"],
                        "note": item["note"],
                    }
                )

            # 汇总审校项：地区用词变动（蓝虚线）
            for item in reg_reviews:
                t1, t2 = self._map_source_to_target(item["source_start"], item["source_end"], seg_map)
                review_items.append(
                    {
                        "block_id": block_id,
                        "type": item["type"],
                        "level": item["level"],
                        "color": item["color"],
                        "source_start": item["source_start"],
                        "source_end": item["source_end"],
                        "target_start": t1,
                        "target_end": t2,
                        "original": item["original"],
                        "suggested": item["suggested"],
                        "glyph_only": item["glyph_only"],
                        "default_applied": item["default_applied"],
                        "action_mode": item["action_mode"],
                        "candidates": item["candidates"],
                        "note": item["note"],
                    }
                )

            # 汇总审校项：简转繁一简多繁（紫点线 + 1/2/3 秒切） / 繁转简多繁归一（橙实线）
            extra_blocked = blocked_for_regional + [(s, e) for s, (e, _, _, _) in reg_repl.items()]
            if direction == "s2t":
                one_to_many_map: Dict[str, Dict[str, object]] = dict(self._builtin.get("s2t_one_to_many", {}))  # type: ignore[arg-type]
                otm_hits = collect_one_to_many_positions(check_text, one_to_many_map, rule, prot_spans, extra_blocked)
                for h in otm_hits:
                    s1, s2 = int(h["start"]), int(h["end"])
                    t1, t2 = self._map_source_to_target(s1, s2, seg_map)
                    cur_ch = converted_check[t1:t2]
                    cands = list(h["candidates"])
                    if cur_ch and cur_ch not in cands:
                        cands.insert(0, cur_ch)
                    review_items.append(
                        {
                            "block_id": block_id,
                            "type": "one_to_many",
                            "level": "protected",
                            "color": "#805AD5",
                            "source_start": s1,
                            "source_end": s2,
                            "target_start": t1,
                            "target_end": t2,
                            "original": h["original"],
                            "suggested": cur_ch or cands[0],
                            "default_applied": cur_ch or cands[0],
                            "action_mode": "suggest",
                            "candidates": cands[:3],
                            "note": h["note"],
                        }
                    )
            else:
                poly_map: Dict[str, str] = dict(self._builtin.get("t2s_multi_to_one", {}))  # type: ignore[arg-type]
                poly_hits = collect_t2s_polyphone_positions(check_text, poly_map, prot_spans, extra_blocked)
                for h in poly_hits:
                    s1, s2 = int(h["start"]), int(h["end"])
                    t1, t2 = self._map_source_to_target(s1, s2, seg_map)
                    cur_ch = converted_check[t1:t2]
                    review_items.append(
                        {
                            "block_id": block_id,
                            "type": "multi_to_one",
                            "level": "polyphone",
                            "color": "#F59E0B",
                            "source_start": s1,
                            "source_end": s2,
                            "target_start": t1,
                            "target_end": t2,
                            "original": h["original"],
                            "suggested": cur_ch,
                            "default_applied": cur_ch,
                            "action_mode": "suggest",
                            "candidates": [cur_ch, h["original"]] if cur_ch != h["original"] else [cur_ch],
                            "note": h["note"],
                        }
                    )

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "source_blocks": source_blocks,
            "target_blocks": target_blocks,
            "html_lang": html_lang,
            "review_items": review_items,
            "elapsed_ms": elapsed_ms,
        }
