"""query — 给 IDEA/EXEC/FACT/LOGIC 用的高层查询 API。"""
from __future__ import annotations

from typing import List

from domain_v9.knowledge.store import KnowledgeStore


def _rows_to_dicts(rows) -> List[dict]:
    return [dict(r) for r in rows]


def who_alive_at(store: KnowledgeStore, chapter: int) -> List[str]:
    """返回该章节仍然 alive 的角色名列表。

    条件：status='alive' AND first_chapter<=chapter
    AND (last_seen_chapter>=chapter OR last_seen_chapter IS NULL)
    first_chapter IS NULL 视为 0（未登场章节，宽松包含）。
    """
    cur = store.conn.execute(
        "SELECT name FROM characters "
        "WHERE status = 'alive' "
        "AND (first_chapter IS NULL OR first_chapter <= ?) "
        "AND (last_seen_chapter IS NULL OR last_seen_chapter >= ?)",
        (chapter, chapter),
    )
    return [r["name"] for r in cur.fetchall()]


def open_foreshadowings_before(store: KnowledgeStore, chapter: int) -> List[dict]:
    """返回 chapter 之前（含）种下、且仍 open 的伏笔。"""
    cur = store.conn.execute(
        "SELECT id, planted_chapter, description, paid_off_chapter, status "
        "FROM foreshadowings "
        "WHERE status = 'open' AND planted_chapter <= ? "
        "ORDER BY planted_chapter, id",
        (chapter,),
    )
    return _rows_to_dicts(cur.fetchall())


def timeline_of_chapter(store: KnowledgeStore, chapter: int) -> List[dict]:
    """返回该章所有 timeline 事件。"""
    cur = store.conn.execute(
        "SELECT id, chapter, event, in_story_time, location, character_ids "
        "FROM timeline WHERE chapter = ? ORDER BY id",
        (chapter,),
    )
    return _rows_to_dicts(cur.fetchall())


def relationships_of(store: KnowledgeStore, name: str) -> List[dict]:
    """返回 name 参与的所有关系（a=name OR b=name）。"""
    cur = store.conn.execute(
        "SELECT a, b, kind, since_chapter, notes FROM relationships "
        "WHERE a = ? OR b = ? "
        "ORDER BY kind, a, b",
        (name, name),
    )
    return _rows_to_dicts(cur.fetchall())
