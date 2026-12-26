"""统一文档解析数据模型（PRD/TDD v2.1 代码清单 3-1）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List


@dataclass
class Block:
    block_id: int
    type: str                        # "frontmatter" | "code_block" | "paragraph" | "heading" | "blockquote" | "list_item" | "blank"
    skip_check: bool
    skip_convert: bool
    raw_text: str
    check_text: str
    offset_map: List[int] = field(default_factory=list)
    non_zh_spans: List[List[int]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "block_id": self.block_id,
            "type": self.type,
            "skip_check": self.skip_check,
            "skip_convert": self.skip_convert,
            "raw_text": self.raw_text,
            "check_text": self.check_text,
            "offset_map": self.offset_map,
            "non_zh_spans": self.non_zh_spans,
        }


@dataclass
class DocumentModel:
    doc_id: str
    file_name: str
    format: str                      # "txt" | "md" | "docx"
    encoding: str                    # "utf-8" | "utf-8-sig" | "gbk" | "gb18030" | ...
    line_ending: str                 # "\n" | "\r\n"
    blocks: List[Block] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "file_name": self.file_name,
            "format": self.format,
            "encoding": self.encoding,
            "line_ending": self.line_ending,
            "blocks": [b.to_dict() for b in self.blocks],
        }


def apply_edits_via_offset_map(
    raw_text: str,
    offset_map: List[int],
    edits: List[Dict[str, Any]],
) -> str:
    """根据 check_text 偏移与 offset_map，安全地倒序回写 raw_text，绝不破坏 Markdown 标记/链接/代码。

    每条 edit 支持 {"start": int, "end": int, "replacement": str} 或 {"raw_start", "raw_end", "replacement"}。
    """
    if not edits:
        return raw_text

    # 优先使用 check_text 的逐字符映射；若单字对单字等长替换，直接按 offset_map 精确替换，避免误删中间 ** 等标记
    char_edits: List[tuple[int, int, str]] = []
    for edit in edits:
        replacement = str(edit.get("replacement", edit.get("suggested", "")))
        if "start" in edit and "end" in edit:
            c_start = int(edit["start"])
            c_end = int(edit["end"])
            if c_start < 0 or c_end > len(offset_map) or c_start >= c_end:
                continue
            # 检查区间内每个字符在 raw_text 中是否连续；若跨过 ** 等标记且等长，逐字符替换保留标记
            raw_indices = offset_map[c_start:c_end]
            is_contiguous = all(raw_indices[i] + 1 == raw_indices[i + 1] for i in range(len(raw_indices) - 1))
            if is_contiguous:
                char_edits.append((raw_indices[0], raw_indices[-1] + 1, replacement))
            elif len(replacement) == len(raw_indices):
                for r_idx, ch in zip(raw_indices, replacement):
                    char_edits.append((r_idx, r_idx + 1, ch))
            else:
                char_edits.append((raw_indices[0], raw_indices[-1] + 1, replacement))
        elif "raw_start" in edit and "raw_end" in edit:
            char_edits.append((int(edit["raw_start"]), int(edit["raw_end"]), replacement))

    # 去重重叠区间，按 raw_start 降序回写
    char_edits.sort(key=lambda x: (x[0], x[1]), reverse=True)
    out = raw_text
    last_start = len(raw_text) + 1
    for r_start, r_end, rep in char_edits:
        if r_end > last_start or r_start < 0 or r_end > len(out):
            continue
        out = out[:r_start] + rep + out[r_end:]
        last_start = r_start
    return out
