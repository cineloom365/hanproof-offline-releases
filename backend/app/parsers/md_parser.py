"""Markdown (.md/.markdown) 解析器：基于 markdown-it-py 与精准 offset_map。

跳过 / 隔离规则（PRD/TDD v2.1 第 3.4 节）：
1. YAML Frontmatter（文件顶部 --- ... ---） -> skip_check=True, skip_convert=True
2. 围栏代码块（``` ... ``` / ~~~ ... ~~~） -> skip_check=True, skip_convert=True
3. 行内代码（`...`）、URL/图片路径（](...)）、HTML 标签、强调标记（** / * / __ / ~~） -> 不入 check_text，靠 offset_map 精准映射回 raw_text
4. <!-- noconv --> ... <!-- /noconv --> 标记段 -> 隔离（支持跨行与行内）
5. 可选跳过引用块（> ...），默认 check 但传入 skip_blockquote=True 时跳过
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import List, Set, Tuple

from markdown_it import MarkdownIt

from .cjk_isolator import detect_non_zh_spans
from .encoding import decode_bytes, detect_line_ending
from .models import Block, DocumentModel

INLINE_CODE_RE = re.compile(r"(`+)(?!`)(.+?)(?<!`)\1")
IMAGE_LINK_URL_RE = re.compile(r"(!?\[)([^\]]*)(\]\([^)]*\))")
HTML_COMMENT_NOCONV_RE = re.compile(r"<!--\s*noconv\s*-->.*?<!--\s*/noconv\s*-->", re.DOTALL | re.IGNORECASE)
HTML_TAG_RE = re.compile(r"<!--.*?-->|</?[A-Za-z][^>]*>", re.DOTALL)
AUTOLINK_RE = re.compile(r"<https?://[^>]+>", re.IGNORECASE)
EMPHASIS_RE = re.compile(r"\*\*|__|~~|(?<!\\)\*")
HEADING_PREFIX_RE = re.compile(r"^\s{0,3}#{1,6}\s+")
BLOCKQUOTE_PREFIX_RE = re.compile(r"^\s{0,3}>\s?")
LIST_PREFIX_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+(?:\[[ xX]\]\s+)?")


def _extract_frontmatter_end(lines: List[str]) -> int:
    """若文件以 YAML Frontmatter 开头，返回结束行（不含）索引；否则返回 0。"""
    if not lines or lines[0].strip() != "---":
        return 0
    for idx in range(1, len(lines)):
        if lines[idx].strip() in ("---", "..."):
            return idx + 1
    return 0


def _collect_fenced_code_lines(lines: List[str], start_idx: int) -> List[Tuple[int, int]]:
    """借助 markdown-it-py 识别所有围栏代码块与缩进代码块行号区间 [start, end)。"""
    text = "\n".join(lines[start_idx:])
    md = MarkdownIt("commonmark")
    tokens = md.parse(text)
    ranges: List[Tuple[int, int]] = []
    for tok in tokens:
        if tok.type in ("fence", "code_block") and tok.map is not None:
            s, e = tok.map
            ranges.append((start_idx + s, start_idx + e))
    return ranges


def _build_md_check_text(raw_line: str) -> Tuple[str, List[int], List[Tuple[int, int]]]:
    """将单行 Markdown 源码剥离语法符号并构建逐字符 offset_map。

    返回 (check_text, offset_map, extra_non_zh_spans)。
    """
    n = len(raw_line)
    masked: Set[int] = set()

    # 1. 剥离行首 Markdown 块级前缀（标题、引用、列表）
    for prefix_re in (HEADING_PREFIX_RE, BLOCKQUOTE_PREFIX_RE, LIST_PREFIX_RE):
        pm = prefix_re.match(raw_line)
        if pm:
            masked.update(range(pm.start(), pm.end()))
            break

    # 2. 屏蔽 <!-- noconv -->...<!-- /noconv --> 整段
    for m in HTML_COMMENT_NOCONV_RE.finditer(raw_line):
        masked.update(range(m.start(), m.end()))

    # 3. 屏蔽 HTML 标签与自动链接
    for m in AUTOLINK_RE.finditer(raw_line):
        masked.update(range(m.start(), m.end()))
    for m in HTML_TAG_RE.finditer(raw_line):
        masked.update(range(m.start(), m.end()))

    # 4. 屏蔽行内代码（含反引号）
    for m in INLINE_CODE_RE.finditer(raw_line):
        masked.update(range(m.start(), m.end()))

    # 5. 对 [可见文字](URL) 与 ![alt](URL)：只保留可见文字，屏蔽语法与 URL
    for m in IMAGE_LINK_URL_RE.finditer(raw_line):
        masked.update(range(m.start(1), m.end(1)))
        masked.update(range(m.start(3), m.end(3)))

    # 6. 屏蔽行内强调符号（** / __ / ~~ / *），保留中间正文文字
    for m in EMPHASIS_RE.finditer(raw_line):
        # 不误删已被行内代码屏蔽的部分
        masked.update(range(m.start(), m.end()))

    check_chars: List[str] = []
    offset_map: List[int] = []
    for idx in range(n):
        if idx not in masked:
            check_chars.append(raw_line[idx])
            offset_map.append(idx)

    check_text = "".join(check_chars)
    return check_text, offset_map, []


def parse_md_text(
    text: str,
    file_name: str = "clipboard.md",
    encoding: str = "utf-8",
    line_ending: str | None = None,
    skip_blockquote: bool = False,
) -> DocumentModel:
    ending = line_ending if line_ending in ("\n", "\r\n") else detect_line_ending(text)
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")

    blocks: List[Block] = []
    block_id = 0
    cursor = 0

    # 1. YAML Frontmatter 整块保留且跳过
    fm_end = _extract_frontmatter_end(lines)
    if fm_end > 0:
        raw_fm = ending.join(lines[:fm_end])
        blocks.append(
            Block(
                block_id=block_id,
                type="frontmatter",
                skip_check=True,
                skip_convert=True,
                raw_text=raw_fm,
                check_text="",
                offset_map=[],
                non_zh_spans=[],
            )
        )
        block_id += 1
        cursor = fm_end

    # 2. 用 markdown-it-py 识别围栏/缩进代码块行区间
    code_ranges = _collect_fenced_code_lines(lines, cursor)
    code_idx = 0
    in_multiline_noconv = False

    while cursor < len(lines):
        # 若命中代码块起始
        if code_idx < len(code_ranges) and cursor == code_ranges[code_idx][0]:
            c_start, c_end = code_ranges[code_idx]
            raw_code = ending.join(lines[c_start:c_end])
            blocks.append(
                Block(
                    block_id=block_id,
                    type="code_block",
                    skip_check=True,
                    skip_convert=True,
                    raw_text=raw_code,
                    check_text="",
                    offset_map=[],
                    non_zh_spans=[],
                )
            )
            block_id += 1
            cursor = c_end
            code_idx += 1
            continue

        line = lines[cursor]
        cursor += 1

        # 多行 <!-- noconv --> 状态追踪
        stripped_lower = line.lower()
        if not in_multiline_noconv and "<!-- noconv -->" in stripped_lower and "<!-- /noconv -->" not in stripped_lower:
            in_multiline_noconv = True
            blocks.append(
                Block(
                    block_id=block_id,
                    type="noconv",
                    skip_check=True,
                    skip_convert=True,
                    raw_text=line,
                    check_text="",
                    offset_map=[],
                    non_zh_spans=[],
                )
            )
            block_id += 1
            continue
        if in_multiline_noconv:
            blocks.append(
                Block(
                    block_id=block_id,
                    type="noconv",
                    skip_check=True,
                    skip_convert=True,
                    raw_text=line,
                    check_text="",
                    offset_map=[],
                    non_zh_spans=[],
                )
            )
            block_id += 1
            if "<!-- /noconv -->" in stripped_lower:
                in_multiline_noconv = False
            continue

        if not line.strip():
            blocks.append(
                Block(
                    block_id=block_id,
                    type="blank",
                    skip_check=True,
                    skip_convert=True,
                    raw_text=line,
                    check_text="",
                    offset_map=[],
                    non_zh_spans=[],
                )
            )
            block_id += 1
            continue

        if HEADING_PREFIX_RE.match(line):
            btype = "heading"
        elif BLOCKQUOTE_PREFIX_RE.match(line):
            btype = "blockquote"
        elif LIST_PREFIX_RE.match(line):
            btype = "list_item"
        else:
            btype = "paragraph"

        check_text, offset_map, extra_spans = _build_md_check_text(line)
        is_bq_skip = skip_blockquote and btype == "blockquote"
        skip = is_bq_skip or not check_text.strip()
        non_zh = [] if skip else detect_non_zh_spans(check_text, extra_spans=extra_spans)

        blocks.append(
            Block(
                block_id=block_id,
                type=btype,
                skip_check=skip,
                skip_convert=skip,
                raw_text=line,
                check_text=check_text,
                offset_map=offset_map,
                non_zh_spans=non_zh,
            )
        )
        block_id += 1

    return DocumentModel(
        doc_id=str(uuid.uuid4()),
        file_name=file_name,
        format="md",
        encoding=encoding,
        line_ending=ending,
        blocks=blocks,
    )


def parse_md_file(file_path: str | Path, skip_blockquote: bool = False) -> DocumentModel:
    path = Path(file_path)
    raw_bytes = path.read_bytes()
    text, encoding, line_ending = decode_bytes(raw_bytes)
    return parse_md_text(
        text,
        file_name=path.name,
        encoding=encoding,
        line_ending=line_ending,
        skip_blockquote=skip_blockquote,
    )


def reconstruct_md(doc: DocumentModel) -> str:
    return doc.line_ending.join(block.raw_text for block in doc.blocks)
