"""SQLite 知识层：characters/foreshadowings/timeline/relationships。

四张表 + observation JSON 摄取 + 面向 pipeline 的高层查询 API。
"""
from domain_v9.knowledge.store import KnowledgeStore
from domain_v9.knowledge.ingest import ingest_observation
from domain_v9.knowledge.query import (
    who_alive_at,
    open_foreshadowings_before,
    timeline_of_chapter,
    relationships_of,
)

__all__ = [
    "KnowledgeStore",
    "ingest_observation",
    "who_alive_at",
    "open_foreshadowings_before",
    "timeline_of_chapter",
    "relationships_of",
]
