"""KnowledgeStore — SQLite 知识库句柄，负责建表、CRUD、context manager。"""
from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Iterable, Optional, Union

logger = logging.getLogger(__name__)

_SCHEMA_PATH = Path(__file__).parent / "schema.sql"


class KnowledgeStore:
    """SQLite-backed 知识库。

    表结构见 schema.sql；连接使用 sqlite3.Row 以便按列名访问。
    """

    def __init__(self, db_path: Union[str, Path]):
        self.db_path = Path(db_path)
        # 允许内存库和常规路径
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self._init_schema()

    def _init_schema(self) -> None:
        schema_sql = _SCHEMA_PATH.read_text(encoding="utf-8")
        self.conn.executescript(schema_sql)
        self.conn.commit()

    # ---------- context manager ----------
    def __enter__(self) -> "KnowledgeStore":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        try:
            self.conn.commit()
        except sqlite3.ProgrammingError:
            pass
        self.conn.close()

    # ---------- characters ----------
    def upsert_character(
        self,
        name: str,
        first_chapter: Optional[int] = None,
        last_seen_chapter: Optional[int] = None,
        soul_json: Optional[str] = None,
        status: Optional[str] = None,
    ) -> None:
        """若不存在则 INSERT；存在则只更新非 None 的字段（保留旧的 first_chapter 等）。"""
        cur = self.conn.execute(
            "SELECT name FROM characters WHERE name = ?", (name,)
        )
        row = cur.fetchone()
        if row is None:
            self.conn.execute(
                "INSERT INTO characters(name, first_chapter, last_seen_chapter, soul_json, status)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    name,
                    first_chapter,
                    last_seen_chapter,
                    soul_json,
                    status if status is not None else "alive",
                ),
            )
        else:
            fields: list[str] = []
            values: list = []
            if first_chapter is not None:
                fields.append("first_chapter = ?")
                values.append(first_chapter)
            if last_seen_chapter is not None:
                fields.append("last_seen_chapter = ?")
                values.append(last_seen_chapter)
            if soul_json is not None:
                fields.append("soul_json = ?")
                values.append(soul_json)
            if status is not None:
                fields.append("status = ?")
                values.append(status)
            if fields:
                values.append(name)
                self.conn.execute(
                    f"UPDATE characters SET {', '.join(fields)} WHERE name = ?",
                    values,
                )
        self.conn.commit()

    # ---------- foreshadowings ----------
    def add_foreshadowing(self, planted_chapter: int, description: str) -> int:
        cur = self.conn.execute(
            "INSERT INTO foreshadowings(planted_chapter, description, status)"
            " VALUES (?, ?, 'open')",
            (planted_chapter, description),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def pay_off_foreshadowing(self, id_: int, paid_off_chapter: int) -> None:
        self.conn.execute(
            "UPDATE foreshadowings SET status = 'paid', paid_off_chapter = ? WHERE id = ?",
            (paid_off_chapter, id_),
        )
        self.conn.commit()

    def abandon_foreshadowing(self, id_: int) -> None:
        self.conn.execute(
            "UPDATE foreshadowings SET status = 'abandoned' WHERE id = ?",
            (id_,),
        )
        self.conn.commit()

    # ---------- timeline ----------
    def add_timeline_event(
        self,
        chapter: int,
        event: str,
        in_story_time: Optional[str] = None,
        location: Optional[str] = None,
        character_ids: Optional[Iterable[str]] = None,
    ) -> int:
        chars_str = ",".join(character_ids) if character_ids else ""
        cur = self.conn.execute(
            "INSERT INTO timeline(chapter, event, in_story_time, location, character_ids)"
            " VALUES (?, ?, ?, ?, ?)",
            (chapter, event, in_story_time, location, chars_str),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    # ---------- relationships ----------
    def add_relationship(
        self,
        a: str,
        b: str,
        kind: str,
        since_chapter: Optional[int] = None,
        notes: str = "",
    ) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO relationships(a, b, kind, since_chapter, notes)"
            " VALUES (?, ?, ?, ?, ?)",
            (a, b, kind, since_chapter, notes),
        )
        self.conn.commit()
