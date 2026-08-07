"""domain/state — 章节状态机（纯逻辑，无 IO）。

状态: DRAFTING → WRITTEN → REVIEWED → POLISHED → PUBLISHED
非法转换抛 IllegalTransition。
状态元数据（时间/审阅结果）通过 ChapterState.metadata 附带；持久化在 infra/storage 层。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ChapterStatus(str, Enum):
    PLANNED = "PLANNED"
    DRAFTING = "DRAFTING"
    WRITTEN = "WRITTEN"
    REVIEWED = "REVIEWED"
    POLISHED = "POLISHED"
    PUBLISHED = "PUBLISHED"
    ARCHIVED = "ARCHIVED"


LEGAL_TRANSITIONS: dict[ChapterStatus, set[ChapterStatus]] = {
    ChapterStatus.PLANNED:   {ChapterStatus.DRAFTING, ChapterStatus.ARCHIVED},
    ChapterStatus.DRAFTING:  {ChapterStatus.WRITTEN, ChapterStatus.PLANNED, ChapterStatus.ARCHIVED},
    ChapterStatus.WRITTEN:   {ChapterStatus.REVIEWED, ChapterStatus.DRAFTING, ChapterStatus.ARCHIVED},
    ChapterStatus.REVIEWED:  {ChapterStatus.POLISHED, ChapterStatus.WRITTEN, ChapterStatus.ARCHIVED},
    ChapterStatus.POLISHED:  {ChapterStatus.PUBLISHED, ChapterStatus.REVIEWED, ChapterStatus.ARCHIVED},
    ChapterStatus.PUBLISHED: {ChapterStatus.ARCHIVED},
    ChapterStatus.ARCHIVED:  set(),  # 终态
}


class IllegalTransition(Exception):
    """非法状态转换。"""


@dataclass
class ChapterState:
    chapter_id: str
    status: ChapterStatus = ChapterStatus.PLANNED
    metadata: dict[str, Any] = field(default_factory=dict)

    def transition_to(self, target: ChapterStatus) -> "ChapterState":
        """返回新的状态（不可变）。非法转换报错。"""
        allowed = LEGAL_TRANSITIONS.get(self.status, set())
        if target not in allowed:
            raise IllegalTransition(
                f"{self.chapter_id}: 不允许 {self.status.value} → {target.value}. "
                f"允许: {sorted(x.value for x in allowed)}"
            )
        return ChapterState(
            chapter_id=self.chapter_id,
            status=target,
            metadata={**self.metadata, "prev_status": self.status.value},
        )

    def can_transition_to(self, target: ChapterStatus) -> bool:
        return target in LEGAL_TRANSITIONS.get(self.status, set())

    def is_terminal(self) -> bool:
        return not LEGAL_TRANSITIONS.get(self.status)


__all__ = ["ChapterStatus", "ChapterState", "IllegalTransition", "LEGAL_TRANSITIONS"]
