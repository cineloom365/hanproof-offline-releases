"""零依赖 SHA-256 加盐离线激活码批量生成脚本（PRD/TDD v2.1 代码清单 7-1）。

安全红线：
- 明文激活码默认仅写入 data/plain_codes_v1.txt（已被 .gitignore 排除，严禁上传 GitHub）；
- 写入客户端 backend/app/activation/key_hashes.py 的内容仅为 SHA-256 加盐哈希集合；
- 后期扩容（--append）仅追加新哈希，严禁删旧哈希，确保已激活老用户覆盖升级后永不失效。

用法示例：
    python scripts/generate_activation_codes.py --count 200 --write-hashes
    python scripts/generate_activation_codes.py --count 50 --append --write-hashes
"""

from __future__ import annotations

import argparse
import hashlib
import secrets
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
KEY_HASHES_PATH = PROJECT_ROOT / "backend" / "app" / "activation" / "key_hashes.py"
DEFAULT_PLAIN_OUT = PROJECT_ROOT / "data" / "plain_codes_v1.txt"

SALT = "SpellChecker_v1:"
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # 31 字符：纯大写字母 + 数字，剔除易混淆字符 0/O/1/I/L
DOMAIN_SUFFIX = "cineloom365.com"


def normalize_key(key: str) -> str:
    return "".join(key.split()).upper()


def compute_hash(key: str) -> str:
    return hashlib.sha256((SALT + normalize_key(key)).encode("utf-8")).hexdigest()


def load_existing_hashes(path: Path) -> list[str]:
    if not path.is_file():
        return []
    hashes: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip().strip(",").strip('"').strip("'")
        if len(s) == 64 and all(c in "0123456789abcdefABCDEF" for c in s):
            hashes.append(s.lower())
    return hashes


def generate_codes(
    count: int,
    existing_hashes: set[str],
    length: int = 25,
    group_size: int = 5,
) -> tuple[list[str], list[str]]:
    plain_codes: list[str] = []
    hashes: list[str] = []
    seen = set(existing_hashes)
    while len(plain_codes) < count:
        raw = "".join(secrets.choice(ALPHABET) for _ in range(length))
        if group_size > 0:
            code = "-".join(raw[i : i + group_size] for i in range(0, length, group_size))
        else:
            code = raw
        h = compute_hash(code)
        if h in seen:
            continue
        seen.add(h)
        plain_codes.append(code)
        hashes.append(h)
    return plain_codes, hashes


def write_key_hashes_module(path: Path, hashes: list[str]) -> None:
    lines = [
        '"""客户端离线预埋 SHA-256 哈希集合（开源安全，不含任何明文激活码）。',
        "",
        "说明：",
        "- 明文激活码严禁上传至 GitHub 仓库；",
        "- 扩容时请使用 scripts/generate_activation_codes.py --append 仅追加新哈希。",
        '"""',
        "",
        "VALID_KEY_HASHES: set[str] = {",
    ]
    for h in hashes:
        lines.append(f'    "{h}",')
    lines.append("}")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="生成离线激活码与 SHA-256 加盐哈希池")
    parser.add_argument("--count", type=int, default=200, help="本次生成数量（默认 200）")
    parser.add_argument("--length", type=int, default=25, help="随机字符位数（默认 25）")
    parser.add_argument("--group", type=int, default=5, help="每组字符数，用横杠分隔（默认 5；0 表示不分组）")
    parser.add_argument("--plain-out", type=Path, default=DEFAULT_PLAIN_OUT, help="明文码保存路径（严禁入库）")
    parser.add_argument("--append", action="store_true", help="扩容模式：保留旧哈希并仅追加新哈希")
    parser.add_argument("--write-hashes", action="store_true", help="将哈希集合写入 backend/app/activation/key_hashes.py")
    args = parser.parse_args()

    existing = load_existing_hashes(KEY_HASHES_PATH) if args.append else []
    plain_codes, new_hashes = generate_codes(args.count, set(existing), length=args.length, group_size=args.group)

    args.plain_out.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if args.append and args.plain_out.is_file() else "w"
    with args.plain_out.open(mode, encoding="utf-8") as f:
        for code in plain_codes:
            f.write(code + "\n")
    print(f"[私密保存] 已写入 {len(plain_codes)} 条明文激活码 -> {args.plain_out}（已被 .gitignore 排除，严禁上传！）")

    if args.write_hashes:
        combined = existing + new_hashes
        write_key_hashes_module(KEY_HASHES_PATH, combined)
        print(f"[哈希更新] 已写入 {len(combined)} 条 SHA-256 哈希 -> {KEY_HASHES_PATH}")
    else:
        print(f"[预览] 共生成 {len(new_hashes)} 条哈希（未覆盖 key_hashes.py；如需写入请加 --write-hashes）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
