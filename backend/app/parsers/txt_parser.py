"""纯文本 (.txt) 解析器：按自然段切分，保留原始空白行、缩进与换行符。"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import List

from .cjk_isolator import detect_non_zh_spans
from .encoding import decode_bytes, detect_line_ending
from .models import Block, DocumentModel


def _split_lines_keep_content(text: str) -> List[str]:
    """按换行切分但移除每行末尾换行符，保留空行位置。"""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return normalized.split("\n")


def parse_txt_text(
    text: str,
    file_name: str = "clipboard.txt",
    encoding: str = "utf-8",
    line_ending: str | None = None,
) -> DocumentModel:
    ending = line_ending if line_ending in ("\n", "\r\n") else detect_line_ending(text)
    lines = _split_lines_keep_content(text)
    blocks: List[Block] = []
    for idx, line in enumerate(lines):
        is_blank = not line.strip()
        non_zh = [] if is_blank else detect_non_zh_spans(line)
        blocks.append(
            Block(
                block_id=idx,
                type="blank" if is_blank else "paragraph",
                skip_check=is_blank,
                skip_convert=is_blank,
                raw_text=line,
                check_text=line,
                offset_map=list(range(len(line))),
                non_zh_spans=non_zh,
            )
        )
    return DocumentModel(
        doc_id=str(uuid.uuid4()),
        file_name=file_name,
        format="txt",
        encoding=encoding,
        line_ending=ending,
        blocks=blocks,
    )


def parse_txt_file(file_path: str | Path) -> DocumentModel:
    path = Path(file_path)
    raw_bytes = path.read_bytes()
    text, encoding, line_ending = decode_bytes(raw_bytes)
    return parse_txt_text(text, file_name=path.name, encoding=encoding, line_ending=line_ending)


def reconstruct_txt(doc: DocumentModel) -> str:
    return doc.line_ending.join(block.raw_text for block in doc.blocks)
