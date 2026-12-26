"""简繁混用残留扫描器（PRD/TDD v2.1 第 5.5 节与第 12.2 节）。

导出前扫描全篇非隔离正文，高亮任何残留的：
- 孤立简体字（简转繁后）
- 孤立繁体字（繁转简后）
"""

from __future__ import annotations

from typing import Any, Dict, List, Sequence

from opencc import OpenCC

# 易误判为残留的合法跨简繁通用/保护字白名单（如姓氏/干支/已选定候选字）
SHARED_SAFE_CHARS = frozenset("范姜於干里后丑复历著乾覆")


def _is_cjk(ch: str) -> bool:
    cp = ord(ch)
    return 0x4E00 <= cp <= 0x9FFF


def _in_spans(idx: int, spans: Sequence[Sequence[int]]) -> bool:
    for sp in spans:
        if len(sp) == 2 and int(sp[0]) <= idx < int(sp[1]):
            return True
    return False


class MixedScriptScanner:
    def __init__(self) -> None:
        self._s2t = OpenCC("s2t")
        self._t2s = OpenCC("t2s")
        self._s2tw = OpenCC("s2tw")
        self._s2hk = OpenCC("s2hk")

    def scan_blocks(
        self,
        blocks: List[Dict[str, Any]],
        direction: str,
        rule: str = "",
        ignored_chars: frozenset[str] = SHARED_SAFE_CHARS,
    ) -> Dict[str, Any]:
        """扫描混用残留，返回 {"mixed_count": int, "residual_items": list}。"""
        if direction not in ("s2t", "t2s"):
            return {"mixed_count": 0, "residual_items": []}

        if direction == "s2t":
            converter = self._s2tw if rule == "s2tw" else (self._s2hk if rule == "s2hk" else self._s2t)
            label = "残留简体字"
        else:
            converter = self._t2s
            label = "残留繁体字"

        residual_items: List[Dict[str, Any]] = []
        for blk in blocks:
            if blk.get("skip_convert"):
                continue
            block_id = int(blk.get("block_id", 0))
            text = str(blk.get("check_text", blk.get("raw_text", "")))
            non_zh_spans = list(blk.get("non_zh_spans", []))
            for idx, ch in enumerate(text):
                if not _is_cjk(ch) or ch in ignored_chars or _in_spans(idx, non_zh_spans):
                    continue
                converted = converter.convert(ch)
                if converted != ch and len(converted) == 1:
                    # 双向确认：避免把简繁一对多但原本已正确的字误报
                    if direction == "s2t":
                        # 仅当 t2s(s2t(ch)) == ch 且 ch != s2t(ch) 视为明确简体字
                        if self._t2s.convert(converted) == ch:
                            residual_items.append(
                                {
                                    "block_id": block_id,
                                    "start": idx,
                                    "end": idx + 1,
                                    "original": ch,
                                    "suggested": converted,
                                    "reason": label,
                                }
                            )
                    else:
                        if self._s2t.convert(converted) == ch:
                            residual_items.append(
                                {
                                    "block_id": block_id,
                                    "start": idx,
                                    "end": idx + 1,
                                    "original": ch,
                                    "suggested": converted,
                                    "reason": label,
                                }
                            )

        return {
            "mixed_count": len(residual_items),
            "residual_items": residual_items,
        }
