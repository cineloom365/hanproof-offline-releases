"""双向转换规则加载器、专名保护与高风险多繁/多音字检测器（PRD/TDD v2.1 第 5.4 节）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional, Tuple

RULES_PATH = Path(__file__).resolve().parent / "builtin_convert_rules.json"


def load_builtin_rules(path: Path = RULES_PATH) -> Dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8"))


def filter_protected_terms(
    builtin_terms: List[Dict[str, object]],
    db_terms: Optional[List[Dict[str, object]]],
    direction: str,
    region: str,
) -> List[Dict[str, str]]:
    """合并内置与 SQLite 专名保护表（用户自定义优先，enabled=0 跳过）。"""
    merged: Dict[str, Dict[str, str]] = {}

    def _matches(entry: Dict[str, object]) -> bool:
        d = str(entry.get("direction", "all"))
        r = str(entry.get("region", "all"))
        if d not in ("all", direction):
            return False
        if r not in ("all", "general", region):
            return False
        return True

    for entry in builtin_terms:
        if not _matches(entry):
            continue
        src = str(entry.get("source_term", ""))
        if src:
            merged[src] = {
                "source_term": src,
                "target_term": str(entry.get("target_term", src)),
                "category": str(entry.get("category", "proper_noun")),
                "note": str(entry.get("note", f"专名保护：建议保留「{entry.get('target_term', src)}」")),
                "enabled": "1",
            }

    for entry in db_terms or []:
        if not _matches(entry):
            continue
        src = str(entry.get("source_term", ""))
        if not src:
            continue
        if int(entry.get("enabled", 1)) == 0:
            merged.pop(src, None)
            continue
        tgt = str(entry.get("target_term", src))
        merged[src] = {
            "source_term": src,
            "target_term": tgt,
            "category": str(entry.get("category", "custom")),
            "note": str(entry.get("note") or f"专名保护：建议保留「{tgt}」"),
            "enabled": "1",
        }

    return sorted(merged.values(), key=lambda x: len(x["source_term"]), reverse=True)


def collect_one_to_many_positions(
    src_text: str,
    rules_map: Dict[str, Dict[str, object]],
    rule: str,
    protected_spans: List[Tuple[int, int]],
    non_zh_spans: List[Tuple[int, int]],
) -> List[Dict[str, object]]:
    """简转繁：检测未被明确词组覆盖的高风险一简多繁单字（支持 1/2/3 热键秒切）。"""
    hits: List[Dict[str, object]] = []
    if not src_text or not rules_map:
        return hits

    def _blocked(s: int, e: int) -> bool:
        for bs, be in protected_spans:
            if s < be and e > bs:
                return True
        for bs, be in non_zh_spans:
            if s < be and e > bs:
                return True
        return False

    for idx, ch in enumerate(src_text):
        spec = rules_map.get(ch)
        if not spec:
            continue
        if _blocked(idx, idx + 1):
            continue
        safe_phrases = list(spec.get("safe_phrases", []))
        covered_by_safe = False
        for phrase in safe_phrases:
            if not phrase or ch not in phrase:
                continue
            p_from = max(0, idx - len(phrase) + 1)
            p_to = min(len(src_text), idx + len(phrase))
            found = src_text.find(phrase, p_from, p_to)
            if found >= 0 and found <= idx < found + len(phrase):
                covered_by_safe = True
                break
        if covered_by_safe:
            continue
        raw_cands = list(spec.get("candidates", []))
        # 按目标地区调整「里」的推荐候选顺序（台湾用「裡」，香港用「裏」）
        if ch == "里":
            if rule == "s2tw":
                cands = ["裡", "里"]
            elif rule == "s2hk":
                cands = ["裏", "里"]
            else:
                cands = ["裡", "裏", "里"]
        else:
            cands = [str(c) for c in raw_cands[:3]]
        hits.append(
            {
                "start": idx,
                "end": idx + 1,
                "original": ch,
                "candidates": cands,
                "note": f"一简多繁高风险字「{ch}」，请按语境选择（{' / '.join(cands)}）",
            }
        )
    return hits


def collect_t2s_polyphone_positions(
    src_text: str,
    poly_map: Dict[str, str],
    protected_spans: List[Tuple[int, int]],
    non_zh_spans: List[Tuple[int, int]],
) -> List[Dict[str, object]]:
    """繁转简：检测未被专名锁定的多繁归一/多音字，提示人工复核。"""
    hits: List[Dict[str, object]] = []
    if not src_text or not poly_map:
        return hits

    def _blocked(s: int, e: int) -> bool:
        for bs, be in protected_spans:
            if s < be and e > bs:
                return True
        for bs, be in non_zh_spans:
            if s < be and e > bs:
                return True
        return False

    for idx, ch in enumerate(src_text):
        note = poly_map.get(ch)
        if not note or _blocked(idx, idx + 1):
            continue
        hits.append(
            {
                "start": idx,
                "end": idx + 1,
                "original": ch,
                "note": note,
            }
        )
    return hits
