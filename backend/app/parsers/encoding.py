"""TXT/MD 字符编码检测与换行符保留（PRD/TDD v2.1 第 3.2 节）。

针对短中文文本优化：优先严格尝试 utf-8-sig / utf-8，
再对 gb18030 / gbk 做严格解码与中文字符占比校验，最后交由 charset-normalizer 兜底。
（避免极短 GBK 中文样本被 charset-normalizer 误判为 cp949。）
"""

from __future__ import annotations

import codecs
from typing import Tuple

from charset_normalizer import from_bytes


def _cjk_score(text: str) -> int:
    return sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")


def detect_encoding(raw_bytes: bytes) -> str:
    if not raw_bytes:
        return "utf-8"
    if raw_bytes.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    if raw_bytes.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16"

    # 1. 严格 UTF-8（无乱码首选）
    try:
        raw_bytes.decode("utf-8", errors="strict")
        return "utf-8"
    except UnicodeDecodeError:
        pass

    # 2. 对中文文档优先探测 GBK / GB18030
    gb_encoding = None
    gb_score = 0
    for enc in ("gbk", "gb18030"):
        try:
            decoded = raw_bytes.decode(enc, errors="strict")
        except UnicodeDecodeError:
            continue
        score = _cjk_score(decoded)
        # 无替代字符且命中常用汉字时，短文本也可高置信判定为 GBK/GB18030
        if score > 0 and "\ufffd" not in decoded:
            gb_encoding = enc
            gb_score = score
            break

    # 3. 使用 charset-normalizer 交叉验证（若其命中中文编码且可严格解码）
    match = from_bytes(raw_bytes).best()
    norm_enc = match.encoding.lower() if match and match.encoding else ""
    if norm_enc in ("gb18030", "gbk", "gb2312", "big5", "big5hkscs"):
        try:
            decoded_norm = raw_bytes.decode(norm_enc, errors="strict")
            if norm_enc in ("big5", "big5hkscs") and _cjk_score(decoded_norm) > gb_score:
                return norm_enc
            if gb_encoding:
                return "gbk" if norm_enc == "gb2312" else norm_enc
            return norm_enc
        except UnicodeDecodeError:
            pass

    if gb_encoding:
        return gb_encoding
    if norm_enc:
        return norm_enc
    return "utf-8"


def detect_line_ending(text: str) -> str:
    crlf_count = text.count("\r\n")
    lf_count = text.count("\n") - crlf_count
    if crlf_count > 0 and crlf_count >= lf_count:
        return "\r\n"
    return "\n"


def decode_bytes(raw_bytes: bytes) -> Tuple[str, str, str]:
    """返回 (text, encoding, line_ending)。"""
    encoding = detect_encoding(raw_bytes)
    try:
        text = raw_bytes.decode(encoding, errors="strict")
    except (UnicodeDecodeError, LookupError):
        text = raw_bytes.decode("utf-8", errors="replace")
        encoding = "utf-8"
    line_ending = detect_line_ending(text)
    return text, encoding, line_ending


def encode_text(text: str, encoding: str, line_ending: str) -> bytes:
    """按指定编码与换行符写回字节。"""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if line_ending == "\r\n":
        normalized = normalized.replace("\n", "\r\n")
    return normalized.encode(encoding, errors="strict")
