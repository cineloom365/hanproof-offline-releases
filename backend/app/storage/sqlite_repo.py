"""本地 SQLite 存储层（PRD/TDD v2.1 代码清单 10-2：完整 5 张表 DDL）。

表清单：
1. whitelist_terms          — 简中校对专有名词白名单（后置过滤，消除误报）
2. custom_typos             — 自定义固定混淆词表（前置拦截，消除个人高频漏报）
3. convert_protected_terms  — 双向简繁「专名与名从主人」锁定表（最高优先级）
4. convert_regional_overrides — 双向地区用词偏好覆盖表
5. feedback_logs            — 可选本地校对反馈表（默认关闭；开启后仅存本机）
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..converter.ambiguity_protector import load_builtin_rules
from .config_manager import get_data_dir

SCHEMA_SQL = """
-- 1. 简中校对专有名词白名单表 (后置过滤，消除误报)
CREATE TABLE IF NOT EXISTS whitelist_terms (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    term        TEXT NOT NULL UNIQUE,
    category    TEXT DEFAULT 'general',  -- name / tech / place / general
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- 2. 自定义固定混淆词表 (前置拦截，消除个人高频漏报)
CREATE TABLE IF NOT EXISTS custom_typos (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    wrong_term  TEXT NOT NULL UNIQUE,
    right_term  TEXT NOT NULL,
    enabled     INTEGER DEFAULT 1,
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- 3. 双向简繁「专名与名从主人」锁定表 (最高优先级，v1.5 支持双向)
CREATE TABLE IF NOT EXISTS convert_protected_terms (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source_term TEXT NOT NULL,
    target_term TEXT NOT NULL,
    direction   TEXT DEFAULT 'all',          -- 'all' | 's2t' | 't2s'
    region      TEXT DEFAULT 'all',          -- 'all' | 'hk' | 'tw' | 'general'
    category    TEXT DEFAULT 'proper_noun',  -- surname / proper_noun / brand / classic / custom
    is_builtin  INTEGER DEFAULT 0,
    enabled     INTEGER DEFAULT 1,
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(source_term, direction, region)
);

-- 4. 双向地区用词偏好覆盖表 (控制特定词在港台↔大陆间是否替换)
CREATE TABLE IF NOT EXISTS convert_regional_overrides (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source_term TEXT NOT NULL,
    direction   TEXT NOT NULL,               -- 's2t' | 't2s'
    region      TEXT NOT NULL,               -- 'hk' | 'tw'
    target_term TEXT NOT NULL,
    action_mode TEXT DEFAULT 'suggest',      -- 'auto' | 'suggest' | 'keep_original'
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(source_term, direction, region)
);

-- 5. 可选本地校对反馈表 (默认关闭；开启后仅存本机)
CREATE TABLE IF NOT EXISTS feedback_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    context     TEXT NOT NULL,
    original    TEXT NOT NULL,
    suggested   TEXT NOT NULL,
    action      TEXT NOT NULL,
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP
);
"""


class SQLiteRepository:
    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else (get_data_dir() / "custom_dict.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def init_schema(self, seed_builtins: bool = True) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)
            if seed_builtins:
                self._seed_builtin_protected(conn)

    def _seed_builtin_protected(self, conn: sqlite3.Connection) -> None:
        rules = load_builtin_rules()
        for entry in rules.get("protected_terms", []):  # type: ignore[union-attr]
            conn.execute(
                """
                INSERT OR IGNORE INTO convert_protected_terms
                    (source_term, target_term, direction, region, category, is_builtin, enabled)
                VALUES (?, ?, ?, ?, ?, 1, 1)
                """,
                (
                    str(entry.get("source_term", "")),
                    str(entry.get("target_term", "")),
                    str(entry.get("direction", "all")),
                    str(entry.get("region", "all")),
                    str(entry.get("category", "proper_noun")),
                ),
            )

    def list_tables(self) -> List[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            return [str(r["name"]) for r in rows]

    # ---------- 1. whitelist_terms ----------
    def list_whitelist(self, search: str = "") -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if search:
                rows = conn.execute(
                    "SELECT * FROM whitelist_terms WHERE term LIKE ? ORDER BY id DESC",
                    (f"%{search}%",),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM whitelist_terms ORDER BY id DESC").fetchall()
            return [dict(r) for r in rows]

    def add_whitelist(self, term: str, category: str = "general") -> Dict[str, Any]:
        term = term.strip()
        if not term:
            raise ValueError("白名单词条不能为空")
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO whitelist_terms (term, category) VALUES (?, ?) "
                "ON CONFLICT(term) DO UPDATE SET category = excluded.category",
                (term, category or "general"),
            )
            row = conn.execute("SELECT * FROM whitelist_terms WHERE term = ?", (term,)).fetchone()
            return dict(row)

    def delete_whitelist(self, term_id: Optional[int] = None, term: Optional[str] = None) -> bool:
        with self._connect() as conn:
            if term_id is not None:
                cur = conn.execute("DELETE FROM whitelist_terms WHERE id = ?", (term_id,))
            elif term:
                cur = conn.execute("DELETE FROM whitelist_terms WHERE term = ?", (term.strip(),))
            else:
                return False
            return cur.rowcount > 0

    # ---------- 2. custom_typos ----------
    def list_custom_typos(self, search: str = "", enabled_only: bool = False) -> List[Dict[str, Any]]:
        clauses = []
        params: List[Any] = []
        if enabled_only:
            clauses.append("enabled = 1")
        if search:
            clauses.append("(wrong_term LIKE ? OR right_term LIKE ?)")
            params.extend([f"%{search}%", f"%{search}%"])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(f"SELECT * FROM custom_typos {where} ORDER BY id DESC", params).fetchall()
            return [dict(r) for r in rows]

    def get_enabled_custom_typo_map(self) -> Dict[str, str]:
        return {r["wrong_term"]: r["right_term"] for r in self.list_custom_typos(enabled_only=True)}

    def upsert_custom_typo(self, wrong_term: str, right_term: str, enabled: int = 1) -> Dict[str, Any]:
        wrong_term = wrong_term.strip()
        right_term = right_term.strip()
        if not wrong_term or not right_term:
            raise ValueError("误词与正词均不能为空")
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO custom_typos (wrong_term, right_term, enabled) VALUES (?, ?, ?) "
                "ON CONFLICT(wrong_term) DO UPDATE SET right_term = excluded.right_term, enabled = excluded.enabled",
                (wrong_term, right_term, 1 if enabled else 0),
            )
            row = conn.execute("SELECT * FROM custom_typos WHERE wrong_term = ?", (wrong_term,)).fetchone()
            return dict(row)

    def delete_custom_typo(self, item_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM custom_typos WHERE id = ?", (item_id,))
            return cur.rowcount > 0

    # ---------- 3. convert_protected_terms ----------
    def list_protected_terms(self, direction: str = "", search: str = "") -> List[Dict[str, Any]]:
        clauses = []
        params: List[Any] = []
        if direction:
            clauses.append("direction = ?")
            params.append(direction)
        if search:
            clauses.append("(source_term LIKE ? OR target_term LIKE ?)")
            params.extend([f"%{search}%", f"%{search}%"])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM convert_protected_terms {where} ORDER BY is_builtin ASC, id DESC", params
            ).fetchall()
            return [dict(r) for r in rows]

    def upsert_protected_term(
        self,
        source_term: str,
        target_term: str,
        direction: str = "all",
        region: str = "all",
        category: str = "custom",
        enabled: int = 1,
    ) -> Dict[str, Any]:
        source_term = source_term.strip()
        target_term = (target_term or source_term).strip()
        if not source_term:
            raise ValueError("原词不能为空")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO convert_protected_terms
                    (source_term, target_term, direction, region, category, is_builtin, enabled)
                VALUES (?, ?, ?, ?, ?, 0, ?)
                ON CONFLICT(source_term, direction, region) DO UPDATE SET
                    target_term = excluded.target_term,
                    category = excluded.category,
                    enabled = excluded.enabled
                """,
                (source_term, target_term, direction or "all", region or "all", category or "custom", 1 if enabled else 0),
            )
            row = conn.execute(
                "SELECT * FROM convert_protected_terms WHERE source_term = ? AND direction = ? AND region = ?",
                (source_term, direction or "all", region or "all"),
            ).fetchone()
            return dict(row)

    def delete_protected_term(self, item_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM convert_protected_terms WHERE id = ?", (item_id,))
            return cur.rowcount > 0

    # ---------- 4. convert_regional_overrides ----------
    def list_regional_overrides(self, direction: str = "", region: str = "") -> List[Dict[str, Any]]:
        clauses = []
        params: List[Any] = []
        if direction:
            clauses.append("direction = ?")
            params.append(direction)
        if region:
            clauses.append("region = ?")
            params.append(region)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(f"SELECT * FROM convert_regional_overrides {where} ORDER BY id DESC", params).fetchall()
            return [dict(r) for r in rows]

    def upsert_regional_override(
        self,
        source_term: str,
        target_term: str,
        direction: str,
        region: str,
        action_mode: str = "suggest",
    ) -> Dict[str, Any]:
        if direction not in ("s2t", "t2s"):
            raise ValueError("direction 必须为 s2t 或 t2s")
        if region not in ("hk", "tw"):
            raise ValueError("region 必须为 hk 或 tw")
        if action_mode not in ("auto", "suggest", "keep_original"):
            raise ValueError("action_mode 必须为 auto / suggest / keep_original")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO convert_regional_overrides
                    (source_term, direction, region, target_term, action_mode)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(source_term, direction, region) DO UPDATE SET
                    target_term = excluded.target_term,
                    action_mode = excluded.action_mode
                """,
                (source_term.strip(), direction, region, target_term.strip(), action_mode),
            )
            row = conn.execute(
                "SELECT * FROM convert_regional_overrides WHERE source_term = ? AND direction = ? AND region = ?",
                (source_term.strip(), direction, region),
            ).fetchone()
            return dict(row)

    def delete_regional_override(self, item_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM convert_regional_overrides WHERE id = ?", (item_id,))
            return cur.rowcount > 0

    # ---------- 批量导入导出 & 一键恢复内置默认 ----------
    def export_all_dicts(self) -> Dict[str, Any]:
        return {
            "schema_version": 1,
            "whitelist_terms": self.list_whitelist(),
            "custom_typos": self.list_custom_typos(),
            "convert_protected_terms": self.list_protected_terms(),
            "convert_regional_overrides": self.list_regional_overrides(),
        }

    def import_all_dicts(self, payload: Dict[str, Any]) -> Dict[str, int]:
        counts = {"whitelist_terms": 0, "custom_typos": 0, "convert_protected_terms": 0, "convert_regional_overrides": 0}
        for row in payload.get("whitelist_terms", []):
            if isinstance(row, dict) and row.get("term"):
                self.add_whitelist(str(row["term"]), str(row.get("category", "general")))
                counts["whitelist_terms"] += 1
        for row in payload.get("custom_typos", []):
            if isinstance(row, dict) and row.get("wrong_term") and row.get("right_term"):
                self.upsert_custom_typo(str(row["wrong_term"]), str(row["right_term"]), int(row.get("enabled", 1)))
                counts["custom_typos"] += 1
        for row in payload.get("convert_protected_terms", []):
            if isinstance(row, dict) and row.get("source_term"):
                self.upsert_protected_term(
                    str(row["source_term"]),
                    str(row.get("target_term", row["source_term"])),
                    str(row.get("direction", "all")),
                    str(row.get("region", "all")),
                    str(row.get("category", "custom")),
                    int(row.get("enabled", 1)),
                )
                counts["convert_protected_terms"] += 1
        for row in payload.get("convert_regional_overrides", []):
            if isinstance(row, dict) and row.get("source_term") and row.get("direction") and row.get("region"):
                self.upsert_regional_override(
                    str(row["source_term"]),
                    str(row.get("target_term", "")),
                    str(row["direction"]),
                    str(row["region"]),
                    str(row.get("action_mode", "suggest")),
                )
                counts["convert_regional_overrides"] += 1
        return counts

    def reset_to_builtin_defaults(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM whitelist_terms")
            conn.execute("DELETE FROM custom_typos")
            conn.execute("DELETE FROM convert_protected_terms")
            conn.execute("DELETE FROM convert_regional_overrides")
            self._seed_builtin_protected(conn)

    # ---------- 5. feedback_logs ----------
    def log_feedback(self, context: str, original: str, suggested: str, action: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO feedback_logs (context, original, suggested, action) VALUES (?, ?, ?, ?)",
                (context, original, suggested, action),
            )
