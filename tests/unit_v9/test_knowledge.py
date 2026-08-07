"""tests for domain_v9.knowledge — SQLite knowledge layer."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from domain_v9.knowledge import (
    KnowledgeStore,
    ingest_observation,
    open_foreshadowings_before,
    relationships_of,
    timeline_of_chapter,
    who_alive_at,
)


@pytest.fixture
def store(tmp_path: Path) -> KnowledgeStore:
    db = tmp_path / "kb.sqlite"
    s = KnowledgeStore(db)
    yield s
    s.close()


# -----------------------------------------------------------------------------
# schema / bootstrap
# -----------------------------------------------------------------------------
def test_store_init_creates_tables(tmp_path: Path):
    db = tmp_path / "kb.sqlite"
    with KnowledgeStore(db) as store:
        rows = store.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        names = {r["name"] for r in rows}
        for expected in {"characters", "foreshadowings", "timeline", "relationships"}:
            assert expected in names, f"missing table {expected} (got {names})"


# -----------------------------------------------------------------------------
# characters
# -----------------------------------------------------------------------------
def test_upsert_character_idempotent(store: KnowledgeStore):
    store.upsert_character("阿离", first_chapter=1, last_seen_chapter=1)
    # 二次 upsert 只更新 last_seen，first_chapter 保留 1（不因传 None 而覆盖）
    store.upsert_character("阿离", last_seen_chapter=5)
    row = store.conn.execute(
        "SELECT first_chapter, last_seen_chapter, status FROM characters WHERE name = ?",
        ("阿离",),
    ).fetchone()
    assert row["first_chapter"] == 1
    assert row["last_seen_chapter"] == 5
    assert row["status"] == "alive"


# -----------------------------------------------------------------------------
# foreshadowings
# -----------------------------------------------------------------------------
def test_foreshadowing_lifecycle(store: KnowledgeStore):
    fid = store.add_foreshadowing(planted_chapter=2, description="神秘玉佩")
    assert isinstance(fid, int) and fid > 0

    before_pay = open_foreshadowings_before(store, chapter=10)
    assert any(f["id"] == fid for f in before_pay)

    store.pay_off_foreshadowing(fid, paid_off_chapter=8)
    after_pay = open_foreshadowings_before(store, chapter=10)
    assert all(f["id"] != fid for f in after_pay)

    row = store.conn.execute(
        "SELECT status, paid_off_chapter FROM foreshadowings WHERE id = ?", (fid,)
    ).fetchone()
    assert row["status"] == "paid"
    assert row["paid_off_chapter"] == 8


def test_abandon_foreshadowing(store: KnowledgeStore):
    fid = store.add_foreshadowing(planted_chapter=3, description="弃用的埋点")
    store.abandon_foreshadowing(fid)
    row = store.conn.execute(
        "SELECT status FROM foreshadowings WHERE id = ?", (fid,)
    ).fetchone()
    assert row["status"] == "abandoned"
    assert all(
        f["id"] != fid for f in open_foreshadowings_before(store, chapter=99)
    )


# -----------------------------------------------------------------------------
# timeline
# -----------------------------------------------------------------------------
def test_timeline_event_roundtrip(store: KnowledgeStore):
    store.add_timeline_event(
        chapter=4,
        event="阿离在山门前遇见谢渊",
        in_story_time="第3天上午",
        location="青云山门",
        character_ids=["阿离", "谢渊"],
    )
    events = timeline_of_chapter(store, chapter=4)
    assert len(events) == 1
    ev = events[0]
    assert ev["chapter"] == 4
    assert ev["event"] == "阿离在山门前遇见谢渊"
    assert ev["in_story_time"] == "第3天上午"
    assert ev["location"] == "青云山门"
    assert ev["character_ids"] == "阿离,谢渊"


# -----------------------------------------------------------------------------
# relationships
# -----------------------------------------------------------------------------
def test_relationship_add_then_relationships_of(store: KnowledgeStore):
    store.add_relationship("阿离", "谢渊", "ally", since_chapter=4, notes="山门相救")
    store.add_relationship("阿离", "萧漠", "enemy", since_chapter=6)
    store.add_relationship("谢渊", "萧漠", "mentor")  # 与 "阿离" 无关

    rels = relationships_of(store, "阿离")
    kinds = sorted(r["kind"] for r in rels)
    assert kinds == ["ally", "enemy"]
    ally = next(r for r in rels if r["kind"] == "ally")
    assert ally["a"] == "阿离" and ally["b"] == "谢渊"
    assert ally["notes"] == "山门相救"


# -----------------------------------------------------------------------------
# ingest_observation
# -----------------------------------------------------------------------------
def test_ingest_observation_maps_json_to_tables(tmp_path: Path):
    db = tmp_path / "kb.sqlite"
    project = tmp_path / "proj"
    obs_dir = project / "RUNTIME" / "observations"
    obs_dir.mkdir(parents=True)
    obs = {
        "characters": [
            {"name": "阿离", "alive_status": "alive"},
            {"name": "谢渊"},
            {"mentioned_as": "无脸客"},
        ],
        "events": [
            {
                "time_in_story": "第1天夜",
                "location": "破庙",
                "who": ["阿离"],
                "what": "阿离入庙避雨",
            },
            {"what": "远方传来钟声"},  # 缺 who/location，仍应入库
            {"who": ["无名"]},  # 缺 what → skip
        ],
        "foreshadowings": [
            {"description": "神秘玉佩"},
            {"plant": "屋顶的暗记"},
        ],
        "payoffs": [
            {"about_id": 999, "description": "旧账被偿"},  # 不存在的 id 也不该抛
        ],
        "relationships": [
            {"a": "阿离", "b": "谢渊", "kind": "ally", "new": True},
            {"a": "阿离", "kind": "enemy"},  # 缺 b → skip
        ],
    }
    (obs_dir / "ch001.json").write_text(
        json.dumps(obs, ensure_ascii=False), encoding="utf-8"
    )

    with KnowledgeStore(db) as store:
        stats = ingest_observation(store, project, chapter_num=1)
        assert stats == {
            "characters": 3,
            "events": 2,
            "foreshadowings": 2,
            "payoffs": 1,
            "relationships": 1,
        }

        # 校验各表实际行数
        n_char = store.conn.execute("SELECT COUNT(*) FROM characters").fetchone()[0]
        n_events = store.conn.execute("SELECT COUNT(*) FROM timeline").fetchone()[0]
        n_fore = store.conn.execute("SELECT COUNT(*) FROM foreshadowings").fetchone()[0]
        n_rel = store.conn.execute("SELECT COUNT(*) FROM relationships").fetchone()[0]
        assert n_char == 3
        assert n_events == 2
        assert n_fore == 2
        assert n_rel == 1


def test_ingest_missing_observation_returns_zero_stats(tmp_path: Path):
    """observation 文件不存在时返回全 0 dict，不抛。"""
    db = tmp_path / "kb.sqlite"
    project = tmp_path / "proj_empty"
    project.mkdir()
    with KnowledgeStore(db) as store:
        stats = ingest_observation(store, project, chapter_num=42)
    assert stats == {
        "characters": 0,
        "events": 0,
        "foreshadowings": 0,
        "payoffs": 0,
        "relationships": 0,
    }


# -----------------------------------------------------------------------------
# query API
# -----------------------------------------------------------------------------
def test_who_alive_at_filters_correctly(store: KnowledgeStore):
    # 活着且在场
    store.upsert_character("阿离", first_chapter=1, last_seen_chapter=10, status="alive")
    # 死了
    store.upsert_character("旧仇", first_chapter=1, last_seen_chapter=10, status="dead")
    # last_seen 早于目标章
    store.upsert_character("过客", first_chapter=1, last_seen_chapter=2, status="alive")
    # first_chapter 晚于目标（尚未登场）
    store.upsert_character("后来者", first_chapter=20, last_seen_chapter=25, status="alive")

    alive = who_alive_at(store, chapter=5)
    assert alive == ["阿离"]


def test_open_foreshadowings_before_excludes_paid_and_future(store: KnowledgeStore):
    f1 = store.add_foreshadowing(1, "第 1 章埋的（open）")
    f2 = store.add_foreshadowing(2, "第 2 章埋的（会被付清）")
    f3 = store.add_foreshadowing(9, "第 9 章埋的（未来）")
    store.pay_off_foreshadowing(f2, paid_off_chapter=4)

    result = open_foreshadowings_before(store, chapter=5)
    ids = {r["id"] for r in result}
    assert f1 in ids
    assert f2 not in ids  # 已付清
    assert f3 not in ids  # 未来才埋


# -----------------------------------------------------------------------------
# context manager
# -----------------------------------------------------------------------------
def test_context_manager_closes_connection(tmp_path: Path):
    db = tmp_path / "kb.sqlite"
    with KnowledgeStore(db) as store:
        store.add_foreshadowing(1, "test")
        conn = store.conn
    # 关闭后再操作应抛
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")
