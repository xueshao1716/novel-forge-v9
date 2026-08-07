"""tests/unit/test_evolution_journal.py — journal 流水日志单测。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from infra.storage.evolution_journal import (
    append_journal,
    journal_path,
    journal_stats,
    read_journal,
)


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("NF_PROJECT_ROOT", str(tmp_path))
    yield


PROJECT = "smoke"


def test_append_creates_file_and_returns_path(tmp_path):
    p = append_journal(PROJECT, 1, "audit", {"overall_score": 120})
    assert p.exists()
    assert p == journal_path(PROJECT)
    lines = p.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["chapter"] == 1
    assert rec["event"] == "audit"
    assert rec["payload"]["overall_score"] == 120
    assert "ts" in rec


def test_append_appends_multiple_lines():
    append_journal(PROJECT, 1, "audit", {"overall_score": 100})
    append_journal(PROJECT, 1, "revise", {"model": "m1", "issues_addressed": 3})
    append_journal(PROJECT, 1, "reaudit", {"overall_score": 180})
    events = read_journal(PROJECT)
    assert len(events) == 3
    assert [e["event"] for e in events] == ["audit", "revise", "reaudit"]


def test_read_filter_by_chapter():
    append_journal(PROJECT, 1, "audit", {})
    append_journal(PROJECT, 2, "audit", {})
    append_journal(PROJECT, 2, "revise", {})
    ch2 = read_journal(PROJECT, chapter_num=2)
    assert len(ch2) == 2
    assert all(r["chapter"] == 2 for r in ch2)


def test_read_filter_by_event_type():
    append_journal(PROJECT, 1, "audit", {})
    append_journal(PROJECT, 2, "audit", {})
    append_journal(PROJECT, 1, "reaudit", {})
    audits = read_journal(PROJECT, event_type="audit")
    assert len(audits) == 2
    assert all(r["event"] == "audit" for r in audits)


def test_read_missing_file_returns_empty(tmp_path):
    # 全新项目，还没写过
    events = read_journal("neverwritten")
    assert events == []


def test_journal_stats_aggregates():
    append_journal(PROJECT, 1, "audit", {"overall_score": 120})
    append_journal(PROJECT, 1, "revise", {"model": "m"})
    append_journal(PROJECT, 1, "revise", {"model": "m2"})  # 第 2 轮
    append_journal(PROJECT, 1, "reaudit", {"overall_score": 180})
    append_journal(PROJECT, 2, "audit", {"overall_score": 140})
    append_journal(PROJECT, 2, "reaudit", {"overall_score": 200})

    stats = journal_stats(PROJECT)
    assert stats["total"] == 6
    assert stats["by_event"]["audit"] == 2
    assert stats["by_event"]["revise"] == 2
    assert stats["by_event"]["reaudit"] == 2
    assert stats["chapters"] == [1, 2]
    assert stats["revision_rounds"] == {1: 2}  # ch1 修订了 2 次
    assert stats["avg_scores"]["audit"] == 130.0
    assert stats["avg_scores"]["reaudit"] == 190.0
    assert stats["score_trend"]["audit"][0]["chapter"] == 1


def test_append_rejects_bad_event_type():
    with pytest.raises(ValueError):
        append_journal(PROJECT, 1, "", {})


def test_append_accepts_none_chapter():
    p = append_journal(PROJECT, None, "custom", {"note": "全局事件"})
    rec = json.loads(p.read_text(encoding="utf-8").splitlines()[-1])
    assert rec["chapter"] is None


def test_append_bad_chapter_raises():
    with pytest.raises(ValueError):
        append_journal(PROJECT, "not-int", "audit", {})


def test_infra_layer_purity():
    """infra 层不应导入 openai/domain。"""
    import infra.storage.evolution_journal as mod
    src = Path(mod.__file__).read_text(encoding="utf-8")
    for banned in ("import openai", "from openai", "from domain"):
        assert banned not in src, f"infra 层不应出现 `{banned}`"
