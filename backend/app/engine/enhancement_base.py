"""离线增强包可插拔抽象基类与 v1.0 默认 NoOp 实现（PRD/TDD v2.1 代码清单 4-2）。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Dict, List

from .base_corrector import CorrectionItem


@dataclass
class EnhancementPackMeta:
    pack_id: str
    version: str
    file_path: str
    sha256: str
    capabilities: List[str]  # ["missing", "redundant", "word_order", "grammar"]


class BaseEnhancementEngine(ABC):
    @abstractmethod
    def is_available(self) -> bool: ...

    @abstractmethod
    def load_pack(self, pack_dir: str, meta: EnhancementPackMeta) -> None: ...

    @abstractmethod
    def refine_sentences(
        self,
        sentences: List[str],
        candidate_indices: List[int],
    ) -> Dict[int, List[CorrectionItem]]: ...

    @abstractmethod
    def unload(self) -> None: ...


class NoOpEnhancementEngine(BaseEnhancementEngine):
    """v1.0 默认实现：不占用内存与耗时，保持主程序轻快运行。"""

    def is_available(self) -> bool:
        return False

    def load_pack(self, pack_dir: str, meta: EnhancementPackMeta) -> None:
        return None

    def refine_sentences(self, sentences: List[str], candidate_indices: List[int]) -> Dict[int, List[CorrectionItem]]:
        return {}

    def unload(self) -> None:
        return None
