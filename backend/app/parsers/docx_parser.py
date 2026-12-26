"""Word (.docx) Run 级解析、局部替换与原生批注导出（PRD/TDD v2.1 第 3.4 节）。

严格遵守红线：
- 遍历全部正文段落与表格单元格（含嵌套表格）；
- 严禁直接赋值 paragraph.text 清空局部样式（加粗/斜体/变色/字体）；
- 批注模式（默认推荐）使用 python-docx 1.2 原生 doc.add_comment() 挂载到目标 Run 上；
- 直接替换 / 简繁导出模式仅修改命中的 Run 文本区间，完整保留其余 Run 格式。
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from docx import Document
from docx.text.paragraph import Paragraph
from docx.text.run import Run

from .cjk_isolator import detect_non_zh_spans
from .models import Block, DocumentModel


def _iter_paragraphs_recursive(container: Any) -> Iterable[Paragraph]:
    """按文档顺序遍历容器内的全部段落与表格单元格（含嵌套表格，去重合并单元格）。"""
    seen_tcs = set()
    for p in container.paragraphs:
        yield p
    for table in container.tables:
        for row in table.rows:
            for cell in row.cells:
                tc_id = id(cell._tc)
                if tc_id in seen_tcs:
                    continue
                seen_tcs.add(tc_id)
                yield from _iter_paragraphs_recursive(cell)


def _get_paragraph_runs_and_text(paragraph: Paragraph) -> Tuple[List[Run], str, List[Tuple[int, int, int]]]:
    """返回 (runs, full_text, run_spans)，其中 run_spans[i] = (run_idx, start_in_para, end_in_para)。"""
    runs = list(paragraph.runs)
    parts: List[str] = []
    spans: List[Tuple[int, int, int]] = []
    cursor = 0
    for r_idx, run in enumerate(runs):
        txt = run.text or ""
        end = cursor + len(txt)
        parts.append(txt)
        spans.append((r_idx, cursor, end))
        cursor = end
    return runs, "".join(parts), spans


def parse_docx_file(file_path: str | Path) -> DocumentModel:
    path = Path(file_path)
    doc = Document(str(path))
    blocks: List[Block] = []
    for idx, paragraph in enumerate(_iter_paragraphs_recursive(doc)):
        _runs, full_text, _spans = _get_paragraph_runs_and_text(paragraph)
        is_blank = not full_text.strip()
        non_zh = [] if is_blank else detect_non_zh_spans(full_text)
        blocks.append(
            Block(
                block_id=idx,
                type="blank" if is_blank else "paragraph",
                skip_check=is_blank,
                skip_convert=is_blank,
                raw_text=full_text,
                check_text=full_text,
                offset_map=list(range(len(full_text))),
                non_zh_spans=non_zh,
            )
        )
    return DocumentModel(
        doc_id=str(uuid.uuid4()),
        file_name=path.name,
        format="docx",
        encoding="utf-8",
        line_ending="\n",
        blocks=blocks,
    )


def _replace_span_in_runs(
    paragraph: Paragraph,
    start: int,
    end: int,
    replacement: str,
) -> bool:
    """在段落 Run 列表中精准替换 [start, end) 文本，保留各 Run 原有样式。"""
    runs, _full_text, spans = _get_paragraph_runs_and_text(paragraph)
    if start < 0 or end <= start or not runs:
        return False

    affected = [
        (r_idx, r_s, r_e)
        for (r_idx, r_s, r_e) in spans
        if r_e > start and r_s < end
    ]
    if not affected:
        return False

    # 单 Run 内部替换
    if len(affected) == 1:
        r_idx, r_s, _r_e = affected[0]
        local_s = start - r_s
        local_e = end - r_s
        orig = runs[r_idx].text
        runs[r_idx].text = orig[:local_s] + replacement + orig[local_e:]
        return True

    # 跨多个 Run：等长替换时逐字符写入各自 Run，最大程度保留局部加粗/变色
    if len(replacement) == (end - start):
        rep_cursor = 0
        for r_idx, r_s, r_e in affected:
            local_s = max(0, start - r_s)
            local_e = min(r_e - r_s, end - r_s)
            take = local_e - local_s
            orig = runs[r_idx].text
            runs[r_idx].text = orig[:local_s] + replacement[rep_cursor : rep_cursor + take] + orig[local_e:]
            rep_cursor += take
        return True

    # 非等长跨 Run 替换：新文本写入第一个受影响 Run，其余受影响片段清空
    first_idx, first_s, _first_e = affected[0]
    first_orig = runs[first_idx].text
    runs[first_idx].text = first_orig[: start - first_s] + replacement
    for r_idx, r_s, r_e in affected[1:]:
        local_e = min(r_e - r_s, end - r_s)
        orig = runs[r_idx].text
        if r_e <= end:
            runs[r_idx].text = orig[local_e:]
        else:
            runs[r_idx].text = orig[local_e:]
    return True


def _target_runs_for_span(paragraph: Paragraph, start: int, end: int) -> List[Run]:
    runs, _full_text, spans = _get_paragraph_runs_and_text(paragraph)
    matched = [runs[r_idx] for (r_idx, r_s, r_e) in spans if r_e > start and r_s < end and (runs[r_idx].text or "")]
    if matched:
        return matched
    return [r for r in runs if r.text] or runs[:1]


def export_docx_with_edits(
    source_path: str | Path,
    target_path: str | Path,
    edits_by_block: Dict[int, List[Dict[str, Any]]],
    export_mode: str = "comment",
    comment_author: str = "简校·离线版",
) -> int:
    """将审校/转换结果导出到目标 .docx 文件（绝不写入水印）。

    export_mode:
    - "comment": 将修改建议以 Word 原生批注（Comments）挂载到对应 Run 上，正文一字不改；
    - "replace" / "direct": Run 级局部替换，保留加粗/斜体/变色等排版样式。
    返回实际处理的条目数。
    """
    doc = Document(str(source_path))
    paragraphs = list(_iter_paragraphs_recursive(doc))
    processed = 0

    for block_id, items in edits_by_block.items():
        if block_id < 0 or block_id >= len(paragraphs) or not items:
            continue
        paragraph = paragraphs[block_id]

        if export_mode == "comment":
            # 正向添加批注
            ordered = sorted(items, key=lambda x: int(x.get("start", 0)))
            for item in ordered:
                start = int(item.get("start", 0))
                end = int(item.get("end", start))
                original = str(item.get("original", ""))
                suggested = str(item.get("suggested", item.get("replacement", "")))
                note = item.get("note")
                if not suggested and not note:
                    continue
                target_runs = _target_runs_for_span(paragraph, start, end)
                if not target_runs:
                    continue
                msg = f"建议修改：「{original}」→「{suggested}」"
                if note:
                    msg += f"\n说明：{note}"
                doc.add_comment(runs=target_runs, text=msg, author=comment_author, initials="校")
                processed += 1
        else:
            # 倒序替换避免偏移错位
            ordered = sorted(items, key=lambda x: int(x.get("start", 0)), reverse=True)
            for item in ordered:
                start = int(item.get("start", 0))
                end = int(item.get("end", start))
                replacement = str(item.get("replacement", item.get("suggested", "")))
                if _replace_span_in_runs(paragraph, start, end, replacement):
                    processed += 1

    out_path = Path(target_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    return processed


def export_docx_from_target_blocks(
    source_path: str | Path,
    target_path: str | Path,
    source_blocks: List[Dict[str, Any]],
    target_blocks: List[Dict[str, Any]],
) -> int:
    """简繁导出模式：逐段对比 source/target 字符变化，通过 Run 级局部替换保留全部排版。"""
    from difflib import SequenceMatcher

    edits_by_block: Dict[int, List[Dict[str, Any]]] = {}
    for src_b, tgt_b in zip(source_blocks, target_blocks):
        if src_b.get("skip_convert"):
            continue
        bid = int(src_b.get("block_id", 0))
        s_txt = str(src_b.get("raw_text", ""))
        t_txt = str(tgt_b.get("raw_text", tgt_b.get("converted_text", "")))
        if s_txt == t_txt:
            continue
        matcher = SequenceMatcher(None, s_txt, t_txt, autojunk=False)
        block_edits: List[Dict[str, Any]] = []
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                continue
            block_edits.append(
                {
                    "start": i1,
                    "end": i2,
                    "original": s_txt[i1:i2],
                    "replacement": t_txt[j1:j2],
                }
            )
        if block_edits:
            edits_by_block[bid] = block_edits

    return export_docx_with_edits(
        source_path=source_path,
        target_path=target_path,
        edits_by_block=edits_by_block,
        export_mode="replace",
    )
