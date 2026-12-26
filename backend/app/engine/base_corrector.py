"""可插拔纠错引擎抽象基类与统一数据契约（PRD/TDD v2.1 代码清单 4-1）。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import List, Literal, Optional

EditType = Literal["replace", "insert", "delete", "reorder"]
IssueCategory = Literal["typo", "idiom", "missing", "redundant", "word_order", "grammar"]


@dataclass
class CorrectionItem:
    start: int
    end: int
    original: str
    suggested: str
    confidence: float
    level: Literal["high", "low"]
    category: IssueCategory = "typo"
    edit_type: EditType = "replace"       # v1.0 仅输出 replace；预留给后续增强包（漏字/多字/语序）
    source: str = "model"                 # "model" | "custom_typo" | "enhancement_pack"
    auto_applicable: bool = True          # 病句/语序/低置信度强制为 False，禁止参与一键替换
    note: Optional[str] = None            # 成语释义或简短中文说明


class BaseCorrector(ABC):
    @abstractmethod
    def load(self, model_dir: str, provider: str = "CPUExecutionProvider") -> None: ...

    @abstractmethod
    def check_batch(self, sentences: List[str]) -> List[List[CorrectionItem]]: ...

    @abstractmethod
    def unload(self) -> None: ...
