"""ingest — 从 observation JSON 抽事实进 KnowledgeStore。

宽容解析：字段缺失就 skip + log warn，不抛。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Union

from domain_v9.knowledge.store import KnowledgeStore

logger = logging.getLogger(__name__)


def _empty_stats() -> dict:
    return {
        "characters": 0,
        "events": 0,
        "foreshadowings": 0,
        "payoffs": 0,
        "relationships": 0,
    }


def ingest_observation(
    store: KnowledgeStore,
    project_path: Union[str, Path],
    chapter_num: int,
) -> dict:
    """读 {project}/RUNTIME/observations/ch{N:03d}.json → 分派到 4 张表。

    返回：每类实体新写入的条目数。
    """
    stats = _empty_stats()
    project_path = Path(project_path)
    obs_file = project_path / "RUNTIME" / "observations" / f"ch{chapter_num:03d}.json"
    if not obs_file.exists():
        logger.warning("observation file not found: %s", obs_file)
        return stats

    try:
        data = json.loads(obs_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        logger.warning("failed to load observation %s: %s", obs_file, e)
        return stats

    if not isinstance(data, dict):
        logger.warning("observation %s is not a dict; got %s", obs_file, type(data).__name__)
        return stats

    # ---- characters ----
    for item in data.get("characters") or []:
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("mentioned_as")
        if not name:
            logger.warning("character entry missing name: %r", item)
            continue
        status = item.get("alive_status") or item.get("status")
        store.upsert_character(
            name=name,
            first_chapter=chapter_num,
            last_seen_chapter=chapter_num,
            status=status,
        )
        stats["characters"] += 1

    # ---- events → timeline ----
    for item in data.get("events") or []:
        if not isinstance(item, dict):
            continue
        what = item.get("what") or item.get("event")
        if not what:
            logger.warning("event entry missing 'what': %r", item)
            continue
        who = item.get("who") or []
        if isinstance(who, str):
            who = [who]
        elif not isinstance(who, list):
            who = []
        store.add_timeline_event(
            chapter=chapter_num,
            event=what,
            in_story_time=item.get("time_in_story"),
            location=item.get("location"),
            character_ids=[str(w) for w in who if w],
        )
        stats["events"] += 1

    # ---- foreshadowings ----
    for item in data.get("foreshadowings") or []:
        if not isinstance(item, dict):
            continue
        desc = item.get("description") or item.get("plant")
        if not desc:
            logger.warning("foreshadowing entry missing description: %r", item)
            continue
        store.add_foreshadowing(planted_chapter=chapter_num, description=desc)
        stats["foreshadowings"] += 1

    # ---- payoffs ----
    for item in data.get("payoffs") or []:
        if not isinstance(item, dict):
            continue
        about_id = item.get("about_id")
        if about_id is None:
            logger.warning("payoff missing about_id, skip: %r", item)
            continue
        try:
            store.pay_off_foreshadowing(int(about_id), chapter_num)
            stats["payoffs"] += 1
        except (ValueError, TypeError) as e:
            logger.warning("payoff about_id not int %r: %s", about_id, e)

    # ---- relationships ----
    for item in data.get("relationships") or []:
        if not isinstance(item, dict):
            continue
        a = item.get("a")
        b = item.get("b")
        kind = item.get("kind")
        if not (a and b and kind):
            logger.warning("relationship missing a/b/kind: %r", item)
            continue
        store.add_relationship(
            a=a,
            b=b,
            kind=kind,
            since_chapter=chapter_num if item.get("new") else None,
            notes=item.get("notes", ""),
        )
        stats["relationships"] += 1

    return stats
