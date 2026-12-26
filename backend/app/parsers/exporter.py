"""非破坏性多格式导出器（PRD/TDD v2.1 第 3.4 节）。

默认建议文件名后缀：
- 校对：_校对版
- 繁转简：_简体版
- 简转繁：_繁体版
导出文件中严禁包含任何「未激活」水印文字。
"""

from __future__ import annotations

import html as html_lib
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Optional

from .docx_parser import export_docx_from_target_blocks, export_docx_with_edits
from .encoding import encode_text
from .models import apply_edits_via_offset_map

SUFFIX_MAP = {
    "proofread": "_校对版",
    "comment": "_校对版",
    "replace": "_校对版",
    "t2s": "_简体版",
    "s2t": "_繁体版",
    "html": "_排版版",
}

_ALLOWED_HTML_TAGS = {
    "p", "br", "h1", "h2", "h3", "h4", "blockquote", "pre", "code",
    "strong", "b", "em", "i", "u", "s", "del", "sub", "sup",
    "span", "div", "ul", "ol", "li", "hr", "a",
}
_VOID_HTML_TAGS = {"br", "hr"}
_DROP_CONTENT_TAGS = {"script", "style", "iframe", "object", "embed", "svg", "math", "noscript"}
_ALLOWED_CSS_PROPS = {
    "color", "background-color", "font-family", "font-size", "font-weight",
    "font-style", "text-decoration", "text-align", "margin-left", "padding-left",
    "text-indent", "line-height",
}
_UNSAFE_CSS_RE = re.compile(r"(url\s*\(|expression\s*\(|@import|javascript:|vbscript:|behavior\s*:)", re.I)
_ALLOWED_HREF_RE = re.compile(r"^(https?://|mailto:|#|/(?!\/)|\.\.?/)", re.I)


def _sanitize_style(raw_style: str) -> str:
    kept: List[str] = []
    for part in raw_style.split(";"):
        if ":" not in part:
            continue
        prop, val = part.split(":", 1)
        p = prop.strip().lower()
        v = val.strip()
        if p in _ALLOWED_CSS_PROPS and v and not _UNSAFE_CSS_RE.search(v):
            kept.append(f"{p}: {v}")
    return "; ".join(kept)


class _SafeHtmlSanitizer(HTMLParser):
    """纯标准库白名单 HTML 净化器（导出前纵深防御，剔除脚本与危险协议）。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.parts: List[str] = []
        self._drop_depth = 0
        self._open_stack: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t in _DROP_CONTENT_TAGS:
            self._drop_depth += 1
            return
        if self._drop_depth > 0 or t not in _ALLOWED_HTML_TAGS:
            return
        attr_out: List[str] = []
        is_external_link = False
        for k, v in attrs:
            kl = k.lower()
            val = v or ""
            if kl == "style":
                clean_s = _sanitize_style(val)
                if clean_s:
                    attr_out.append(f'style="{html_lib.escape(clean_s, quote=True)}"')
            elif t == "a" and kl == "href":
                href = val.strip()
                if _ALLOWED_HREF_RE.match(href):
                    attr_out.append(f'href="{html_lib.escape(href, quote=True)}"')
                    if href.lower().startswith(("http://", "https://")):
                        is_external_link = True
        if is_external_link:
            attr_out.append('target="_blank" rel="noopener noreferrer"')
        joined = (" " + " ".join(attr_out)) if attr_out else ""
        if t in _VOID_HTML_TAGS:
            self.parts.append(f"<{t}{joined} />")
        else:
            self.parts.append(f"<{t}{joined}>")
            self._open_stack.append(t)

    def handle_startendtag(self, tag: str, attrs: List[tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t in _DROP_CONTENT_TAGS or self._drop_depth > 0 or t not in _VOID_HTML_TAGS:
            return
        self.handle_starttag(t, attrs)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _DROP_CONTENT_TAGS:
            if self._drop_depth > 0:
                self._drop_depth -= 1
            return
        if self._drop_depth > 0 or t not in _ALLOWED_HTML_TAGS or t in _VOID_HTML_TAGS:
            return
        if t in self._open_stack:
            while self._open_stack:
                top = self._open_stack.pop()
                self.parts.append(f"</{top}>")
                if top == t:
                    break

    def handle_data(self, data: str) -> None:
        if self._drop_depth == 0:
            self.parts.append(html_lib.escape(data, quote=False))

    def handle_entityref(self, name: str) -> None:
        if self._drop_depth == 0:
            self.parts.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._drop_depth == 0:
            self.parts.append(f"&#{name};")

    def get_html(self) -> str:
        while self._open_stack:
            self.parts.append(f"</{self._open_stack.pop()}>")
        return "".join(self.parts)


def sanitize_html_fragment(raw_html: str) -> str:
    parser = _SafeHtmlSanitizer()
    parser.feed(raw_html or "")
    parser.close()
    return parser.get_html()


def build_standalone_html(body_html: str, title: str = "排版文档") -> str:
    safe_body = sanitize_html_fragment(body_html)
    safe_title = html_lib.escape(title or "排版文档", quote=True)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="zh-CN">\n'
        "<head>\n"
        '  <meta charset="UTF-8" />\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1.0" />\n'
        f"  <title>{safe_title}</title>\n"
        "  <style>\n"
        "    body { max-width: 820px; margin: 32px auto; padding: 0 20px; color: #1f2937;\n"
        '           font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", sans-serif;\n'
        "           font-size: 15px; line-height: 1.85; }\n"
        "    p { margin: 0 0 0.8em; }\n"
        "    h1, h2, h3, h4 { margin: 1.2em 0 0.6em; line-height: 1.35; }\n"
        "    blockquote { margin: 0.8em 0; padding: 8px 14px; border-left: 3px solid #2563eb;\n"
        "                 background: #f8fafc; color: #475569; }\n"
        "    hr { border: none; border-top: 1px solid #cbd5e1; margin: 1.2em 0; }\n"
        "    a { color: #2563eb; }\n"
        "    ul, ol { padding-left: 1.6em; margin: 0.6em 0; }\n"
        "  </style>\n"
        "</head>\n"
        "<body>\n"
        f"{safe_body}\n"
        "</body>\n"
        "</html>\n"
    )


def build_default_export_path(source_path: str | Path, export_mode: str) -> Path:
    src = Path(source_path)
    suffix = SUFFIX_MAP.get(export_mode, "_校对版")
    return src.with_name(f"{src.stem}{suffix}{src.suffix}")


def export_document(
    format_name: str,
    target_path: str | Path,
    blocks: List[Dict[str, Any]],
    accepted_items: Optional[List[Dict[str, Any]]] = None,
    export_mode: str = "replace",
    source_path: Optional[str | Path] = None,
    target_encoding: str = "utf-8",
    line_ending: str = "\n",
    preserve_line_ending: bool = True,
    converted_blocks: Optional[List[Dict[str, Any]]] = None,
    html_content: Optional[str] = None,
) -> int:
    """统一导出 TXT / MD / DOCX / HTML，返回实际应用或批注的条目数。"""
    fmt = format_name.lower().lstrip(".")
    items = accepted_items or []
    out_path = Path(target_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if fmt in ("html", "htm"):
        if html_content is not None:
            body_html = html_content
        else:
            src_blocks = converted_blocks if converted_blocks is not None else blocks
            body_html = "\n".join(
                f"<p>{html_lib.escape(str(b.get('raw_text', '')), quote=False) or '<br />'}</p>"
                for b in src_blocks
            )
        doc_html = build_standalone_html(body_html, title=out_path.stem)
        ending = line_ending if preserve_line_ending and line_ending in ("\n", "\r\n") else "\n"
        out_path.write_bytes(encode_text(doc_html, "utf-8", ending))
        return 1

    if fmt == "docx":
        if not source_path:
            raise ValueError("导出 .docx 必须提供原始文件路径 source_path")
        if converted_blocks is not None:
            return export_docx_from_target_blocks(source_path, out_path, blocks, converted_blocks)
        edits_by_block: Dict[int, List[Dict[str, Any]]] = {}
        for item in items:
            bid = int(item.get("block_id", 0))
            edits_by_block.setdefault(bid, []).append(item)
        return export_docx_with_edits(
            source_path=source_path,
            target_path=out_path,
            edits_by_block=edits_by_block,
            export_mode="comment" if export_mode == "comment" else "replace",
        )

    # TXT / MD 文本导出
    ending = line_ending if preserve_line_ending and line_ending in ("\n", "\r\n") else "\n"
    modified_count = 0

    if converted_blocks is not None:
        out_lines: List[str] = []
        for src_b, tgt_b in zip(blocks, converted_blocks):
            src_raw = str(src_b.get("raw_text", ""))
            tgt_raw = str(tgt_b.get("raw_text", tgt_b.get("converted_text", src_raw)))
            if src_raw != tgt_raw:
                modified_count += 1
            out_lines.append(tgt_raw)
        content = ending.join(out_lines)
    else:
        edits_by_block = {}
        for item in items:
            bid = int(item.get("block_id", 0))
            edits_by_block.setdefault(bid, []).append(item)
        out_lines = []
        for blk in blocks:
            bid = int(blk.get("block_id", 0))
            raw_text = str(blk.get("raw_text", ""))
            offset_map = list(blk.get("offset_map", list(range(len(raw_text)))))
            block_edits = edits_by_block.get(bid, [])
            if block_edits:
                updated = apply_edits_via_offset_map(raw_text, offset_map, block_edits)
                if updated != raw_text:
                    modified_count += len(block_edits)
                out_lines.append(updated)
            else:
                out_lines.append(raw_text)
        content = ending.join(out_lines)

    raw_bytes = encode_text(content, target_encoding or "utf-8", ending)
    out_path.write_bytes(raw_bytes)
    return modified_count
