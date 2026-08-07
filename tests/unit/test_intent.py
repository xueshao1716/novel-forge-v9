"""tests/unit/test_intent.py — intent 编译器单测。"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from domain.intent import (
    ChapterIntent,
    compile_intent,
    intent_path,
    load_intent,
    save_intent,
)
from infra.llm import LLMError, reset_client
from infra.prompt_loader import clear_cache


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://fake.example/v1")
    monkeypatch.setenv("LLM_MODEL", "test-default-model")
    monkeypatch.setenv("LLM_MAX_RETRIES", "1")
    monkeypatch.setenv("LLM_TIMEOUT", "5")
    monkeypatch.setenv("NF_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("LLM_LOG_COST", "0")
    reset_client()
    clear_cache()
    yield
    reset_client()
    clear_cache()


def _mock_client(payload: dict, *, model="intent-m", latency=0.4, raw_override=None):
    client = MagicMock()
    content = raw_override if raw_override is not None else json.dumps(payload, ensure_ascii=False)
    client.complete_full.return_value = {
        "content": content,
        "reasoning_content": "",
        "model": model,
        "finish_reason": "stop",
        "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
        "latency_s": latency,
    }
    return client


def _make_project(root: Path, briefing: dict | None = None) -> Path:
    """在 tmp 里造一个最小项目骨架。"""
    from infra import storage
    p = storage.ensure_project(str(root))
    if briefing:
        (p / "briefing.json").write_text(
            json.dumps(briefing, ensure_ascii=False), encoding="utf-8"
        )
    return p


class TestChapterIntent:
    def test_defaults(self):
        it = ChapterIntent(chapter=1)
        assert it.focus == ""
        assert it.predator_ratio == 0.5
        assert it.hooks_to_plant == []
        assert it.hooks_to_resolve == []
        d = it.to_dict()
        assert d["chapter"] == 1

    def test_summary_contains_all_fields(self):
        it = ChapterIntent(chapter=3, focus="F", predator_ratio=0.6, plant_ratio=0.4, tone="T")
        s = it.summary()
        assert "第3章" in s and "focus=F" in s and "tone=T" in s


class TestCompileIntent:
    def test_llm_returns_json_parsed(self, tmp_path):
        proj = _make_project(tmp_path / "book", briefing={"genre": "都市", "brief": "打工人觉醒"})
        payload = {
            "chapter": 2,
            "focus": "陈默凌晨查登录日志",
            "predator_ratio": 0.6,
            "plant_ratio": 0.7,
            "hooks_to_plant": [{"id": "second_self", "description": "第二个自己活动的痕迹"}],
            "hooks_to_resolve": ["ch1_shadow"],
            "tone": "疏离压抑",
        }
        client = _mock_client(payload)
        with patch("domain.intent.get_client", return_value=client):
            it = compile_intent(proj, 2)
        # 校验 role 正确
        _, kwargs = client.complete_full.call_args
        assert kwargs["role"] == "intent"
        assert it.chapter == 2
        assert it.focus == "陈默凌晨查登录日志"
        assert it.predator_ratio == 0.6 and it.plant_ratio == 0.7
        assert it.hooks_to_plant[0]["id"] == "second_self"
        assert it.hooks_to_resolve == ["ch1_shadow"]
        assert it.tone == "疏离压抑"

    def test_clamps_out_of_range_ratios(self, tmp_path):
        proj = _make_project(tmp_path / "b1")
        payload = {"focus": "x", "predator_ratio": 5.0, "plant_ratio": -1.0}
        client = _mock_client(payload)
        with patch("domain.intent.get_client", return_value=client):
            it = compile_intent(proj, 1)
        assert it.predator_ratio == 1.0
        assert it.plant_ratio == 0.0

    def test_tolerates_markdown_fence(self, tmp_path):
        proj = _make_project(tmp_path / "b2")
        payload = {"focus": "F", "predator_ratio": 0.5, "plant_ratio": 0.5}
        raw = "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"
        client = _mock_client({}, raw_override=raw)
        with patch("domain.intent.get_client", return_value=client):
            it = compile_intent(proj, 1)
        assert it.focus == "F"

    def test_llm_failure_returns_defaults(self, tmp_path):
        proj = _make_project(tmp_path / "b3")
        client = MagicMock()
        client.complete_full.side_effect = LLMError("boom")
        with patch("domain.intent.get_client", return_value=client):
            it = compile_intent(proj, 1)
        assert isinstance(it, ChapterIntent)
        assert it.focus == ""

    def test_bad_json_returns_defaults_with_model(self, tmp_path):
        proj = _make_project(tmp_path / "b4")
        client = _mock_client({}, raw_override="这不是 JSON")
        with patch("domain.intent.get_client", return_value=client):
            it = compile_intent(proj, 1)
        assert it.model == "intent-m"
        assert it.focus == ""

    def test_hooks_normalized_from_strings(self, tmp_path):
        proj = _make_project(tmp_path / "b5")
        payload = {
            "focus": "F",
            "predator_ratio": 0.5, "plant_ratio": 0.5,
            "hooks_to_plant": ["stringy_hook", {"id": "h2", "description": "d2"}],
            "hooks_to_resolve": [{"id": "h_from_dict"}, "h_from_str"],
        }
        client = _mock_client(payload)
        with patch("domain.intent.get_client", return_value=client):
            it = compile_intent(proj, 3)
        ids_plant = [h["id"] for h in it.hooks_to_plant]
        assert "stringy_hook" in ids_plant and "h2" in ids_plant
        assert sorted(it.hooks_to_resolve) == ["h_from_dict", "h_from_str"]

    def test_auto_open_hooks_from_observations(self, tmp_path):
        proj = _make_project(tmp_path / "b6")
        obs = proj / "RUNTIME" / "observations"
        obs.mkdir(parents=True, exist_ok=True)
        (obs / "ch001_facts.json").write_text(json.dumps({
            "chapter": 1,
            "hooks_planted": [{"id": "h1", "description": "x"}, {"id": "h2", "description": "y"}],
            "hooks_resolved": [],
        }, ensure_ascii=False), encoding="utf-8")
        (obs / "ch002_facts.json").write_text(json.dumps({
            "chapter": 2,
            "hooks_planted": [],
            "hooks_resolved": [{"id": "h1"}],
        }, ensure_ascii=False), encoding="utf-8")
        # 拦截 LLM 检查 prompt 里含 h2 而不含 h1
        captured = {}
        client = MagicMock()

        def _side(**kw):
            captured["prompt"] = kw.get("prompt", "")
            return {
                "content": '{"focus":"x","predator_ratio":0.5,"plant_ratio":0.5}',
                "reasoning_content": "",
                "model": "m",
                "finish_reason": "stop",
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                "latency_s": 0.1,
            }
        client.complete_full.side_effect = _side
        with patch("domain.intent.get_client", return_value=client):
            compile_intent(proj, 3)
        p = captured["prompt"]
        assert "h2" in p
        # h1 已被 resolved，不应再当活跃
        assert "id=h1:" not in p


class TestSaveLoad:
    def test_save_and_load_roundtrip(self, tmp_path):
        it = ChapterIntent(
            chapter=5, focus="F", predator_ratio=0.6, plant_ratio=0.4,
            hooks_to_plant=[{"id": "h", "description": "d"}],
            hooks_to_resolve=["prev"],
            tone="T", model="m1", latency_s=0.4,
        )
        p = save_intent(tmp_path, it)
        assert p == intent_path(tmp_path, 5)
        loaded = load_intent(tmp_path, 5)
        assert loaded is not None
        assert loaded.chapter == 5
        assert loaded.focus == "F"
        assert loaded.predator_ratio == 0.6
        assert loaded.hooks_to_plant[0]["id"] == "h"
        assert loaded.hooks_to_resolve == ["prev"]

    def test_load_missing(self, tmp_path):
        assert load_intent(tmp_path, 99) is None

    def test_save_omits_raw(self, tmp_path):
        it = ChapterIntent(chapter=1, focus="F", raw="A" * 5000)
        p = save_intent(tmp_path, it)
        data = json.loads(p.read_text(encoding="utf-8"))
        assert "raw" not in data


class TestIntentNoBannedImports:
    def test_no_direct_llm_lib_imports(self):
        import domain.intent as mod
        src = Path(mod.__file__).read_text(encoding="utf-8")
        for banned in ("import openai", "from openai", "import httpx",
                       "from httpx", "import requests", "from requests",
                       "v3_adapter"):
            assert banned not in src, f"domain 层不应出现 `{banned}`"
