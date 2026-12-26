"""非中文片段四重隔离器（PRD/TDD v2.1 第 5.5 节）。

隔离规则：
1. URL / 邮箱 / 连续英文数字串；
2. 日文假名（平假名 \\u3040-\\u309F、片假名 \\u30A0-\\u30FF）及相邻日文汉字；
3. 韩文谚文（\\uAC00-\\uD7AF、\\u1100-\\u11FF、\\u3130-\\u318F）及相邻汉字；
4. 手动排除标记 <!-- noconv -->...<!-- /noconv -->。
"""

from __future__ import annotations

import re
from typing import List, Tuple

URL_RE = re.compile(r"https?://[^\s<>\"'）)】\]]+")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
ASCII_RUN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-/:+#%@]*[A-Za-z0-9]|[A-Za-z0-9]+")
NOCONV_RE = re.compile(r"<!--\s*noconv\s*-->.*?<!--\s*/noconv\s*-->", re.DOTALL | re.IGNORECASE)


def is_hiragana_or_katakana(ch: str) -> bool:
    cp = ord(ch)
    return (0x3040 <= cp <= 0x309F) or (0x30A0 <= cp <= 0x30FF) or ch in ("ー", "々", "ヶ", "ヵ")


def is_korean_hangul(ch: str) -> bool:
    cp = ord(ch)
    return (0xAC00 <= cp <= 0xD7AF) or (0x1100 <= cp <= 0x11FF) or (0x3130 <= cp <= 0x318F)


def is_cjk_ideograph(ch: str) -> bool:
    cp = ord(ch)
    return (0x4E00 <= cp <= 0x9FFF) or (0x3400 <= cp <= 0x4DBF) or (0xF900 <= cp <= 0xFAFF)


def merge_spans(spans: List[Tuple[int, int]]) -> List[List[int]]:
    if not spans:
        return []
    ordered = sorted((s, e) for s, e in spans if e > s)
    if not ordered:
        return []
    merged: List[List[int]] = [[ordered[0][0], ordered[0][1]]]
    for s, e in ordered[1:]:
        if s <= merged[-1][1]:
            if e > merged[-1][1]:
                merged[-1][1] = e
        else:
            merged.append([s, e])
    return merged


# 常见中文虚词/连接词：日韩语片段向左/向右扩张相邻汉字时遇此即止，避免误吞整句中文正文
_ZH_BOUNDARY_CHARS = frozenset("与和及跟在是了有被把将对向从到给为以这那其并而或但因所于之也都很就让看说去来用")
_MAX_ADJ_KANJI = 2


def detect_non_zh_spans(text: str, extra_spans: List[Tuple[int, int]] | None = None) -> List[List[int]]:
    """返回 check_text 中需要隔离（跳过纠错与简繁转换）的 [start, end) 区间列表。"""
    spans: List[Tuple[int, int]] = list(extra_spans or [])
    if not text:
        return []

    # 1. 手动 <!-- noconv -->...<!-- /noconv -->
    for m in NOCONV_RE.finditer(text):
        spans.append((m.start(), m.end()))

    # 2. URL、邮箱与连续英文数字串（至少 2 个 ASCII 字符，或单个英文字母）
    for m in URL_RE.finditer(text):
        spans.append((m.start(), m.end()))
    for m in EMAIL_RE.finditer(text):
        spans.append((m.start(), m.end()))
    for m in ASCII_RUN_RE.finditer(text):
        tok = m.group(0)
        if len(tok) >= 2 or tok.isalpha():
            spans.append((m.start(), m.end()))

    # 3. 日文假名 / 韩文谚文，并有限扩张吞并紧邻汉字（如「東京のソフト」，避免吞噬整段中文）
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if is_hiragana_or_katakana(ch) or is_korean_hangul(ch):
            start = i
            end = i + 1
            # 先完整覆盖连续的假名 / 谚文主干
            while end < n and (is_hiragana_or_katakana(text[end]) or is_korean_hangul(text[end])):
                end += 1
            # 仅对紧邻日文假名的汉字做有限扩张（最多 2 个，遇中文虚词停止）
            if any(is_hiragana_or_katakana(c) for c in text[start:end]):
                left_kanji = 0
                while start > 0 and left_kanji < _MAX_ADJ_KANJI:
                    prev_ch = text[start - 1]
                    if is_hiragana_or_katakana(prev_ch):
                        start -= 1
                        left_kanji = 0
                    elif is_cjk_ideograph(prev_ch) and prev_ch not in _ZH_BOUNDARY_CHARS:
                        start -= 1
                        left_kanji += 1
                    else:
                        break
                right_kanji = 0
                while end < n and right_kanji < _MAX_ADJ_KANJI:
                    next_ch = text[end]
                    if is_hiragana_or_katakana(next_ch):
                        end += 1
                        right_kanji = 0
                    elif is_cjk_ideograph(next_ch) and next_ch not in _ZH_BOUNDARY_CHARS:
                        end += 1
                        right_kanji += 1
                    else:
                        break
            spans.append((start, end))
            i = end
        else:
            i += 1

    return merge_spans(spans)
