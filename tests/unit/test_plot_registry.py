"""tests/unit/test_plot_registry.py — domain/plot 原生 CRUD 单测。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from domain import plot


@pytest.fixture(autouse=True)
def _root(monkeypatch, tmp_path):
    monkeypatch.setenv("NF_PROJECT_ROOT", str(tmp_path))
    yield


def _init(project: str = "plot_smoke") -> Path:
    from domain import project as proj
    return proj.create_project(project, genre="都市", brief="test")


class TestRegister:
    def test_register_and_get(self):
        _init()
        h = plot.register_hook("plot_smoke", "hk1", 3, "口袋里的钥匙")
        assert h.id == "hk1"
        assert h.status == plot.HookStatus.PENDING
        assert h.chapter_planted == 3
        got = plot.get_hook("plot_smoke", "hk1")
        assert got is not None and got.id == "hk1"

    def test_register_duplicate_raises(self):
        _init()
        plot.register_hook("plot_smoke", "hk1", 1, "d")
        with pytest.raises(ValueError):
            plot.register_hook("plot_smoke", "hk1", 2, "again")

    def test_register_persists_to_json(self):
        _init()
        plot.register_hook("plot_smoke", "hk1", 1, "d", tags=["mystery"])
        # STATE/plot_registry.json 存在且格式合法
        from infra import storage
        root = storage.project_path("plot_smoke")
        p = root / "STATE" / plot.REGISTRY_FILE
        assert p.exists()
        data = json.loads(p.read_text(encoding="utf-8"))
        assert data["hooks"][0]["id"] == "hk1"
        assert data["hooks"][0]["status"] == "pending"
        assert data["hooks"][0]["tags"] == ["mystery"]


class TestResolveAbandon:
    def test_resolve_marks_resolved(self):
        _init()
        plot.register_hook("plot_smoke", "hk1", 1, "d")
        h = plot.resolve_hook("plot_smoke", "hk1", 5, note="兑现在 ch5")
        assert h.status == plot.HookStatus.RESOLVED
        assert h.chapter_resolved == 5
        assert "兑现" in h.note

    def test_abandon_marks_abandoned(self):
        _init()
        plot.register_hook("plot_smoke", "hk1", 1, "d")
        h = plot.abandon_hook("plot_smoke", "hk1", reason="剧情调整")
        assert h.status == plot.HookStatus.ABANDONED
        assert "剧情调整" in h.note

    def test_resolve_missing_raises(self):
        _init()
        with pytest.raises(ValueError):
            plot.resolve_hook("plot_smoke", "nope", 3)

    def test_abandon_missing_raises(self):
        _init()
        with pytest.raises(ValueError):
            plot.abandon_hook("plot_smoke", "nope")


class TestList:
    def test_list_all_sorted(self):
        _init()
        plot.register_hook("plot_smoke", "b", 2, "b")
        plot.register_hook("plot_smoke", "a", 1, "a")
        plot.register_hook("plot_smoke", "c", 1, "c")
        got = plot.list_hooks("plot_smoke")
        # 按 (chapter_planted, id) 排
        assert [h.id for h in got] == ["a", "c", "b"]

    def test_list_filter_by_status(self):
        _init()
        plot.register_hook("plot_smoke", "a", 1, "a")
        plot.register_hook("plot_smoke", "b", 2, "b")
        plot.resolve_hook("plot_smoke", "a", 5)
        pending = plot.list_hooks("plot_smoke", status=plot.HookStatus.PENDING)
        assert [h.id for h in pending] == ["b"]
        resolved = plot.list_hooks("plot_smoke", status="resolved")
        assert [h.id for h in resolved] == ["a"]


class TestDataclass:
    def test_hook_is_open(self):
        h = plot.PlotHook(id="x", description="d", chapter_planted=1)
        assert h.is_open()
        h.status = plot.HookStatus.RESOLVED
        assert not h.is_open()

    def test_hook_age(self):
        h = plot.PlotHook(id="x", description="d", chapter_planted=3)
        assert h.age(5) == 2
        assert h.age(1) == 0  # 不倒数


class TestNoBannedImports:
    def test_domain_plot_no_http_openai(self):
        import domain.plot as mod
        src = Path(mod.__file__).read_text(encoding="utf-8")
        for banned in (
            "import openai", "from openai",
            "import httpx", "from httpx",
            "import requests", "from requests",
            "v3_adapter",
        ):
            assert banned not in src, f"domain/plot 不允许 `{banned}`"
