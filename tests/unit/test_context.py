"""tests/unit/test_context.py — context 编译器单测。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from domain.context import (
    ChapterContext,
    compile_context,
    context_path,
    load_context,
    save_context,
)
from domain.intent import ChapterIntent
from infra import storage


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("NF_PROJECT_ROOT", str(tmp_path))
    yield


def _project(root: Path, name: str = "book") -> Path:
    return storage.ensure_project(str(root / name))


class TestChapterContext:
    def test_defaults(self):
        c = ChapterContext(chapter=1)
        assert c.chapter == 1
        assert c.active_hooks == []
        assert c.playbook_rules == ""

    def test_summary_indicators(self):
        c = ChapterContext(
            chapter=2, prev_summary="X", active_hooks=[{"id": "a"}],
            character_states=[{"name": "陈默"}], world_snippets=[{"source": "world", "text": "x"}],
            playbook_rules="R",
        )
        s = c.summary()
        assert "第2章" in s and "hooks=1" in s and "prev_summary=✓" in s and "playbook=✓" in s


class TestCompileContext:
    def test_returns_dataclass_with_chapter(self, tmp_path):
        proj = _project(tmp_path)
        ctx = compile_context(proj, 3)
        assert isinstance(ctx, ChapterContext)
        assert ctx.chapter == 3

    def test_prev_summary_from_previous_chapter(self, tmp_path):
        proj = _project(tmp_path)
        (proj / "CHAPTERS").mkdir(exist_ok=True)
        (proj / "CHAPTERS" / "ch002.md").write_text(
            "# 第二章\n\n第一段。\n\n第二段。\n\n第三段——尾段。", encoding="utf-8"
        )
        ctx = compile_context(proj, 3)
        assert "尾段" in ctx.prev_summary
        # 首章没有 prev
        ctx1 = compile_context(proj, 1)
        assert ctx1.prev_summary == ""

    def test_active_hooks_from_observations(self, tmp_path):
        proj = _project(tmp_path)
        obs = proj / "RUNTIME" / "observations"
        obs.mkdir(parents=True, exist_ok=True)
        (obs / "ch001_facts.json").write_text(json.dumps({
            "chapter": 1,
            "hooks_planted": [{"id": "h1", "description": "钥匙"}, {"id": "h2", "description": "影子"}],
            "hooks_resolved": [],
        }, ensure_ascii=False), encoding="utf-8")
        (obs / "ch002_facts.json").write_text(json.dumps({
            "chapter": 2, "hooks_planted": [],
            "hooks_resolved": [{"id": "h1"}],
        }, ensure_ascii=False), encoding="utf-8")
        ctx = compile_context(proj, 3)
        ids = [h["id"] for h in ctx.active_hooks]
        assert "h2" in ids and "h1" not in ids

    def test_intent_hooks_to_resolve_prioritized(self, tmp_path):
        proj = _project(tmp_path)
        obs = proj / "RUNTIME" / "observations"
        obs.mkdir(parents=True, exist_ok=True)
        (obs / "ch001_facts.json").write_text(json.dumps({
            "chapter": 1,
            "hooks_planted": [
                {"id": "h1", "description": "aaa"},
                {"id": "h2", "description": "bbb"},
                {"id": "h3", "description": "ccc"},
            ],
            "hooks_resolved": [],
        }, ensure_ascii=False), encoding="utf-8")
        intent = ChapterIntent(chapter=2, focus="推进 h3", hooks_to_resolve=["h3"])
        ctx = compile_context(proj, 2, intent=intent)
        # h3 排到第一位
        assert ctx.active_hooks[0]["id"] == "h3"

    def test_world_snippets_from_truth(self, tmp_path):
        proj = _project(tmp_path)
        (proj / "TRUTH" / "world.md").write_text(
            "# World\n\n- 便利店 7-Eleven\n- 陈默的公寓\n- 凌晨的城市\n", encoding="utf-8"
        )
        (proj / "TRUTH" / "rules.md").write_text(
            "- 规则一\n- 规则二\n", encoding="utf-8"
        )
        intent = ChapterIntent(chapter=1, focus="陈默在便利店查证")
        ctx = compile_context(proj, 1, intent=intent)
        sources = {s["source"] for s in ctx.world_snippets}
        assert "world" in sources
        # 命中的 world 片段应包含"便利店"
        world_snip = next(s for s in ctx.world_snippets if s["source"] == "world")
        assert "便利店" in world_snip["text"]

    def test_playbook_accumulates_prev_reflections(self, tmp_path):
        proj = _project(tmp_path)
        (proj / "RUNTIME" / "ch001_reflect.md").write_text(
            "规则A：钩子前置。", encoding="utf-8"
        )
        (proj / "RUNTIME" / "ch002_reflect.md").write_text(
            "规则B：少用副词。", encoding="utf-8"
        )
        ctx = compile_context(proj, 3)
        assert "规则A" in ctx.playbook_rules
        assert "规则B" in ctx.playbook_rules
        # 第一章不应带任何 playbook
        ctx1 = compile_context(proj, 1)
        assert ctx1.playbook_rules == ""

    def test_style_hints_include_focus_and_tone(self, tmp_path):
        proj = _project(tmp_path)
        (proj / "briefing.json").write_text(
            json.dumps({"genre": "都市悬疑"}), encoding="utf-8"
        )
        intent = ChapterIntent(chapter=2, focus="陈默追踪痕迹", tone="疏离压抑")
        ctx = compile_context(proj, 2, intent=intent)
        joined = " ".join(ctx.style_hints)
        assert "都市悬疑" in joined
        assert "疏离压抑" in joined
        assert "陈默追踪痕迹" in joined


class TestSaveLoad:
    def test_roundtrip(self, tmp_path):
        proj = _project(tmp_path)
        c = ChapterContext(
            chapter=5, prev_summary="P",
            active_hooks=[{"id": "h", "description": "d"}],
            character_states=[{"name": "X"}],
            world_snippets=[{"source": "world", "text": "t"}],
            playbook_rules="R", style_hints=["a", "b"],
        )
        p = save_context(proj, c)
        assert p == context_path(proj, 5)
        loaded = load_context(proj, 5)
        assert loaded is not None
        assert loaded.chapter == 5
        assert loaded.prev_summary == "P"
        assert loaded.active_hooks[0]["id"] == "h"
        assert loaded.playbook_rules == "R"
        assert loaded.style_hints == ["a", "b"]

    def test_load_missing(self, tmp_path):
        assert load_context(tmp_path, 99) is None


class TestContextNoBannedImports:
    def test_no_llm_or_v3_imports(self):
        import domain.context as mod
        src = Path(mod.__file__).read_text(encoding="utf-8")
        for banned in ("import openai", "from openai", "import httpx",
                       "from httpx", "import requests", "from requests",
                       "v3_adapter", "from infra.llm"):
            assert banned not in src, f"context 层不应出现 `{banned}`（不调 LLM）"
