"""零依赖 SHA-256 加盐激活码离线校验（PRD/TDD v2.1 第 7.2 节，代码清单 7-1）。"""

from __future__ import annotations

import hashlib
from typing import Optional, Set

from .key_hashes import VALID_KEY_HASHES

SALT = "SpellChecker_v1:"
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789#@%"  # 34 字符：剔除 0/O/1/I/L，加入 #@%
DOMAIN_SUFFIX = "cineloom365.com"
# 官方说明/激活码领取与使用教程链接
ONBOARD_BLOG_URL = "https://cineloom365.com/articledetail.html?slug=hanproof-offline-chinese-typo-checker"
ABOUT_BLOG_URL = "https://cineloom365.com/articledetail.html?slug=hanproof-offline-chinese-typo-checker"
TUTORIAL_URL = "https://cineloom365.com/articledetail.html?slug=hanproof-offline-guide"
BLOG_CLAIM_URL = ABOUT_BLOG_URL
# 公开源码快照与 GitHub Releases 发行仓库（私有开发仓 hanproof-offline 保持不公开）
GITHUB_REPO_URL = "https://github.com/cineloom365/hanproof-offline-releases"
RELEASES_REPO_URL = GITHUB_REPO_URL


def normalize_key(user_input: str) -> str:
    """自动忽略首尾及中间空白字符，并统一转大写。"""
    return "".join(user_input.split()).upper()


def compute_key_hash(user_input: str) -> str:
    normalized = normalize_key(user_input)
    return hashlib.sha256((SALT + normalized).encode("utf-8")).hexdigest()


def verify_activation_key(user_input: str, hash_pool: Optional[Set[str]] = None) -> bool:
    if not user_input or not user_input.strip():
        return False
    pool = VALID_KEY_HASHES if hash_pool is None else hash_pool
    digest = compute_key_hash(user_input)
    return digest in pool
