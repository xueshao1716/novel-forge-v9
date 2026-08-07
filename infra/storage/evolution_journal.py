"""infra/storage/evolution_journal.py — 章节流水日志（audit/revise/reaudit/...）。

单文件 .jsonl 存 `<project>/RUNTIME/journal/evolution.jsonl`，
每一行一条 event，字段::

    {
        "ts":       ISO-8601 时间戳,
        "chapter":  N 或 null,
        "event":    audit|revise|reaudit|observe|reflect_truth|...,
        "payload":  任意 dict（模块自决定字段）,
    }

对外契约::

    from infra.storage.evolution_journal import (
        append_journal, read_journal, journal_stats, journal_path,
    )
    append_journal("myproj", 3, "revise", {"model": "minimax-m3", ...})
    events = read_journal("myproj", chapter_num=3, event_type="revise")
    stats = journal_stats("myproj")

infra 层，纯文件操作，零 LLM。
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Iterator

from infra.storage import now_iso, project_path

log = logging.getLogger(__name__)


_ALLOWED_EVENT_TYPES = {
    "audit",
    "revise",
    "reaudit",
    "observe",
    "reflect_truth",
    "reflect",
    "polish",
    "draft",
    "layer_evolve",
    "custom",
}


# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------
def _resolve_root(project: str | Path) -> Path:
    if isinstance(project, Path):
        return project
    return project_path(str(project))


def journal_path(project: str | Path) -> Path:
    """返回 `<project>/RUNTIME/journal/evolution.jsonl` 的绝对路径。"""
    root = _resolve_root(project)
    return root / "RUNTIME" / "journal" / "evolution.jsonl"


# ---------------------------------------------------------------------------
# 写
# ---------------------------------------------------------------------------
def append_journal(
    project: str | Path,
    chapter_num: int | None,
    event_type: str,
    payload: dict[str, Any] | None = None,
) -> Path:
    """追加一条 journal 记录，返回 journal 文件路径。

    参数:
        project: 项目名/路径
        chapter_num: 章节号（可空，非章节事件用 None）
        event_type: 事件类型字符串，见 _ALLOWED_EVENT_TYPES；未知类型会记录 warning 但仍写入
        payload: 附带数据，会 json.dumps。None 视为空 dict。

    并发注意：单进程内简单 append，多进程写同一文件不保证 line 完整（但 .jsonl
    每次写一整行 + O_APPEND 通常够用；如需强一致请上层加锁）。
    """
    if not event_type or not isinstance(event_type, str):
        raise ValueError("event_type 必须是非空字符串")
    if event_type not in _ALLOWED_EVENT_TYPES:
        log.debug("journal 未知 event_type: %s（仍写入）", event_type)

    if chapter_num is not None:
        try:
            chapter_num = int(chapter_num)
        except (TypeError, ValueError):
            raise ValueError(f"chapter_num 必须是 int 或 None，收到 {chapter_num!r}")

    record: dict[str, Any] = {
        "ts": now_iso(),
        "chapter": chapter_num,
        "event": event_type,
        "payload": dict(payload) if payload else {},
    }

    path = journal_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, default=str)
    # 用 O_APPEND 避免和其他 append 抢文件位
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, (line + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    return path


# ---------------------------------------------------------------------------
# 读
# ---------------------------------------------------------------------------
def _iter_records(path: Path) -> Iterator[dict[str, Any]]:
    if not path.exists():
        return
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                log.warning("journal 行解析失败，跳过: %s", line[:120])
                continue


def read_journal(
    project: str | Path,
    chapter_num: int | None = None,
    event_type: str | None = None,
) -> list[dict[str, Any]]:
    """按 chapter_num / event_type 过滤读 journal。都为 None 时返回全部。"""
    path = journal_path(project)
    out: list[dict[str, Any]] = []
    for rec in _iter_records(path):
        if chapter_num is not None and rec.get("chapter") != chapter_num:
            continue
        if event_type is not None and rec.get("event") != event_type:
            continue
        out.append(rec)
    return out


# ---------------------------------------------------------------------------
# 统计
# ---------------------------------------------------------------------------
def _try_float(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def journal_stats(project: str | Path) -> dict[str, Any]:
    """journal 汇总统计。

    返回 dict 结构::

        {
            "total": int,
            "by_event": {event_type: count},
            "chapters": [排序过的 chapter_num 列表（去重）],
            "score_trend": {
                "audit":   [{"chapter": N, "score": s}, ...],
                "reaudit": [{"chapter": N, "score": s}, ...],
            },
            "avg_scores": {"audit": float|None, "reaudit": float|None},
            "revision_rounds": {chapter_num: int},   # 每章 revise 次数
        }

    score 从 payload 里找 `overall_score` / `score` / `payload.overall_score`。
    """
    path = journal_path(project)
    total = 0
    by_event: dict[str, int] = {}
    chapters: set[int] = set()
    audit_scores: list[dict[str, Any]] = []
    reaudit_scores: list[dict[str, Any]] = []
    revision_rounds: dict[int, int] = {}

    for rec in _iter_records(path):
        total += 1
        ev = str(rec.get("event") or "")
        by_event[ev] = by_event.get(ev, 0) + 1
        ch = rec.get("chapter")
        if isinstance(ch, int):
            chapters.add(ch)
        payload = rec.get("payload") or {}

        score = _try_float(payload.get("overall_score") or payload.get("score"))
        if ev == "audit" and score is not None:
            audit_scores.append({"chapter": ch, "score": score})
        elif ev == "reaudit" and score is not None:
            reaudit_scores.append({"chapter": ch, "score": score})

        if ev == "revise" and isinstance(ch, int):
            revision_rounds[ch] = revision_rounds.get(ch, 0) + 1

    def _avg(items: list[dict[str, Any]]) -> float | None:
        vals = [x["score"] for x in items if isinstance(x.get("score"), (int, float))]
        return round(sum(vals) / len(vals), 2) if vals else None

    return {
        "total": total,
        "by_event": by_event,
        "chapters": sorted(chapters),
        "score_trend": {
            "audit": audit_scores,
            "reaudit": reaudit_scores,
        },
        "avg_scores": {
            "audit": _avg(audit_scores),
            "reaudit": _avg(reaudit_scores),
        },
        "revision_rounds": revision_rounds,
    }


__all__ = [
    "append_journal",
    "read_journal",
    "journal_stats",
    "journal_path",
]
