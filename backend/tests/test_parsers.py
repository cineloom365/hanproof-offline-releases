"""Phase 1 单元测试：TXT / MD 解析、编码检测、offset_map 与非中文四重隔离。"""

from __future__ import annotations

from pathlib import Path

from app.parsers.cjk_isolator import detect_non_zh_spans
from app.parsers.encoding import decode_bytes, encode_text
from app.parsers.md_parser import parse_md_file, parse_md_text, reconstruct_md
from app.parsers.models import apply_edits_via_offset_map
from app.parsers.txt_parser import parse_txt_file, parse_txt_text, reconstruct_txt


def test_encoding_utf8_bom_and_gbk_short(tmp_path: Path) -> None:
    # UTF-8
    utf8_file = tmp_path / "u8.txt"
    utf8_file.write_bytes("第一行\n第二行".encode("utf-8"))
    doc_u8 = parse_txt_file(utf8_file)
    assert doc_u8.encoding == "utf-8"
    assert doc_u8.line_ending == "\n"
    assert reconstruct_txt(doc_u8) == "第一行\n第二行"

    # UTF-8-BOM + CRLF
    bom_file = tmp_path / "bom.txt"
    bom_file.write_bytes("甲行\r\n\r\n乙行".encode("utf-8-sig"))
    doc_bom = parse_txt_file(bom_file)
    assert doc_bom.encoding == "utf-8-sig"
    assert doc_bom.line_ending == "\r\n"
    assert doc_bom.blocks[1].type == "blank"
    assert doc_bom.blocks[1].skip_check is True
    assert reconstruct_txt(doc_bom) == "甲行\r\n\r\n乙行"

    # 短 GBK 文本（避免被 charset-normalizer 误判为 cp949）
    raw_gbk = "测试文本编码检测\r\n第二段内容".encode("gbk")
    text, enc, ending = decode_bytes(raw_gbk)
    assert enc in ("gbk", "gb18030")
    assert ending == "\r\n"
    assert "测试文本编码检测" in text
    assert encode_text(text, enc, ending) == raw_gbk


def test_cjk_isolation_japanese_korean_url_noconv() -> None:
    sample = "参考東京のソフト与한국어测试 https://example.com/a <!-- noconv -->保留原字<!-- /noconv --> 结尾"
    spans = detect_non_zh_spans(sample)
    isolated = [sample[s:e] for s, e in spans]
    assert any("東京のソフト" in seg for seg in isolated)
    assert any("한국어" in seg for seg in isolated)
    assert any("https://example.com/a" in seg for seg in isolated)
    assert any("保留原字" in seg for seg in isolated)


def test_txt_preserves_blank_lines_and_indents() -> None:
    content = "  缩进段落\n\n中间有空行\n结尾"
    doc = parse_txt_text(content)
    assert len(doc.blocks) == 4
    assert doc.blocks[0].raw_text == "  缩进段落"
    assert doc.blocks[1].skip_check is True
    assert reconstruct_txt(doc) == content


def test_md_skips_frontmatter_and_code_blocks_and_preserves_syntax() -> None:
    md_src = (
        "---\n"
        "title: 离线校对工具\n"
        "tags: [中文]\n"
        "---\n"
        "# 这是**重要**标题\n"
        "\n"
        "我们在開發這款**軟體**時參考了「東京のソフト」[文件](https://example.com) 和 `code_val` <span>HTML</span>。\n"
        "\n"
        "```python\n"
        "x = '散部'\n"
        "```\n"
        "\n"
        "> 引用段落内容\n"
        "<!-- noconv -->\n"
        "多行排除不检错\n"
        "<!-- /noconv -->\n"
        "普通结尾\n"
    )
    doc = parse_md_text(md_src)
    types = [b.type for b in doc.blocks]
    assert types[0] == "frontmatter" and doc.blocks[0].skip_check is True
    assert "code_block" in types
    code_blk = next(b for b in doc.blocks if b.type == "code_block")
    assert code_blk.skip_check is True

    # 确认正文块剥离了 URL、行内代码、HTML 与 **，且 offset_map 精准回写
    para = next(b for b in doc.blocks if "軟體" in b.raw_text)
    assert "https://example.com" not in para.check_text
    assert "code_val" not in para.check_text
    assert "<span>" not in para.check_text
    assert "**" not in para.check_text
    idx = para.check_text.index("軟體")
    patched = apply_edits_via_offset_map(
        para.raw_text,
        para.offset_map,
        [{"start": idx, "end": idx + 2, "replacement": "软件"}],
    )
    assert "**软件**" in patched
    assert "[文件](https://example.com)" in patched
    assert "`code_val`" in patched
    assert "<span>HTML</span>" in patched

    # 确认跨行 noconv 被隔离
    noconv_blks = [b for b in doc.blocks if "多行排除不检错" in b.raw_text]
    assert len(noconv_blks) == 1 and noconv_blks[0].skip_check is True

    # 确认无修改重组一字不差
    assert reconstruct_md(doc) == md_src

    # 可选跳过引用块
    doc_skip_bq = parse_md_text(md_src, skip_blockquote=True)
    bq = next(b for b in doc_skip_bq.blocks if b.type == "blockquote")
    assert bq.skip_check is True


def test_md_offset_map_split_bold_preserves_asterisks() -> None:
    line = "这里有**软**体词"
    doc = parse_md_text(line)
    blk = doc.blocks[0]
    assert blk.check_text == "这里有软体词"
    idx = blk.check_text.index("软体")
    patched = apply_edits_via_offset_map(
        blk.raw_text,
        blk.offset_map,
        [{"start": idx, "end": idx + 2, "replacement": "軟件"}],
    )
    assert patched == "这里有**軟**件词"


def test_md_file_gbk_crlf_roundtrip(tmp_path: Path) -> None:
    f = tmp_path / "draft.md"
    raw = "# 标题\r\n\r\n正文段落\r\n".encode("gbk")
    f.write_bytes(raw)
    doc = parse_md_file(f)
    assert doc.encoding in ("gbk", "gb18030")
    assert doc.line_ending == "\r\n"
    assert encode_text(reconstruct_md(doc), doc.encoding, doc.line_ending) == raw
