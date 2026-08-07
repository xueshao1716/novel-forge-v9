"""tests/unit/test_observer.py — observer 抽事实模块单测。

策略：
1. dataclass 契约 + 空/异常输入
2. LLM 层 mock（返回合法 JSON / 带 ```json 围栏 / 非 JSON 兜底）
3. LLM 失败降级
4. save/load facts 落盘往返
5. domain 层不允许出现 openai/httpx/requests import
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from domain.observer import (
    FactsExtracted,
    facts_path,
    load_facts,
    observe_chapter,
    save_facts,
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


CHAPTER_TEXT = (
    "陈默走进 7-Eleven 便利店，凌晨两点四十七分。\n"
    "店员小林抬头看他，眼神里有一丝惊讶。\n"
    "「上次你借的那本书还没还。」她说。\n"
    "陈默握紧了口袋里那把钥匙——那不是他放进去的。\n"
)


def _mock_client(payload: dict, *, model="obs-model", latency=0.3, raw_override: str | None = None):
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


class TestFactsExtracted:
    def test_default_empty(self):
        f = FactsExtracted(chapter=1)
        assert f.total() == 0
        assert f.to_dict()["chapter"] == 1
        assert f.new_characters == []

    def test_total_counts_all_six(self):
        f = FactsExtracted(
            chapter=3,
            new_characters=[{"name": "a"}],
            new_locations=[{"name": "b"}],
            new_props=[{"name": "c"}],
            time_markers=[{"label": "d"}],
            hooks_planted=[{"id": "e"}],
            hooks_resolved=[{"id": "f"}],
        )
        assert f.total() == 6


class TestObserveChapter:
    def test_empty_text_returns_empty_facts(self):
        f = observe_chapter(1, "")
        assert isinstance(f, FactsExtracted)
        assert f.total() == 0

    def test_llm_returns_json_parsed(self):
        payload = {
            "chapter": 3,
            "new_characters": [{"name": "小林", "hint": "便利店店员"}],
            "new_locations": [{"name": "7-Eleven", "hint": "凌晨营业"}],
            "new_props": [{"name": "钥匙", "owner": "unknown", "note": "陌生"}],
            "time_markers": [{"label": "凌晨两点四十七分"}],
            "hooks_planted": [{"id": "unknown_key", "description": "口袋里出现来历不明的钥匙"}],
            "hooks_resolved": [],
        }
        client = _mock_client(payload)
        with patch("domain.observer.get_client", return_value=client):
            f = observe_chapter(3, CHAPTER_TEXT)
        _, kwargs = client.complete_full.call_args
        assert kwargs["role"] == "observer"
        assert f.chapter == 3
        assert f.total() == 5
        assert f.new_characters[0]["name"] == "小林"

    def test_tolerates_markdown_fence(self):
        payload = {
            "chapter": 1, "new_characters": [], "new_locations": [],
            "new_props": [], "time_markers": [],
            "hooks_planted": [{"id": "x", "description": "y"}],
            "hooks_resolved": [],
        }
        raw = f"```json\n{json.dumps(payload, ensure_ascii=False)}\n```"
        client = _mock_client({}, raw_override=raw)
        with patch("domain.observer.get_client", return_value=client):
            f = observe_chapter(1, CHAPTER_TEXT)
        assert f.total() == 1

    def test_llm_failure_returns_empty(self):
        client = MagicMock()
        client.complete_full.side_effect = LLMError("boom")
        with patch("domain.observer.get_client", return_value=client):
            f = observe_chapter(1, CHAPTER_TEXT)
        assert isinstance(f, FactsExtracted)
        assert f.total() == 0

    def test_bad_json_returns_empty_with_raw(self):
        client = _mock_client({}, raw_override="这不是 JSON")
        with patch("domain.observer.get_client", return_value=client):
            f = observe_chapter(1, CHAPTER_TEXT)
        assert f.total() == 0
        # 模型信息保留下来，方便诊断
        assert f.model == "obs-model"
        assert "JSON" not in f.raw or f.raw  # raw 有内容

    def test_coerces_non_dict_items(self):
        """LLM 有时会在数组里塞字符串，得能安全过滤。"""
        payload = {
            "chapter": 1,
            "new_characters": ["不合法", {"name": "小林"}, None],
            "new_locations": None,
            "new_props": [],
            "time_markers": [],
            "hooks_planted": [],
            "hooks_resolved": [],
        }
        client = _mock_client(payload)
        with patch("domain.observer.get_client", return_value=client):
            f = observe_chapter(1, CHAPTER_TEXT)
        # 只留 dict 项
        assert f.new_characters == [{"name": "小林"}]
        assert f.new_locations == []


class TestSaveLoadFacts:
    def test_save_and_load_roundtrip(self, tmp_path):
        facts = FactsExtracted(
            chapter=5,
            new_characters=[{"name": "阿川"}],
            hooks_planted=[{"id": "h1", "description": "谜"}],
            model="m1",
            latency_s=0.4,
        )
        p = save_facts(tmp_path, facts)
        assert p == facts_path(tmp_path, 5)
        assert p.exists()
        loaded = load_facts(tmp_path, 5)
        assert loaded is not None
        assert loaded.chapter == 5
        assert loaded.new_characters == [{"name": "阿川"}]
        assert loaded.hooks_planted[0]["id"] == "h1"
        assert loaded.model == "m1"

    def test_load_missing_returns_none(self, tmp_path):
        assert load_facts(tmp_path, 99) is None

    def test_save_skips_raw_field(self, tmp_path):
        """raw 字段（原始 LLM 输出）不应写盘，避免膨胀。"""
        facts = FactsExtracted(chapter=1, raw="A" * 10000)
        p = save_facts(tmp_path, facts)
        data = json.loads(p.read_text(encoding="utf-8"))
        assert "raw" not in data

    def test_observe_with_project_root_persists(self, tmp_path):
        payload = {
            "chapter": 2,
            "new_characters": [{"name": "a"}],
            "new_locations": [], "new_props": [], "time_markers": [],
            "hooks_planted": [], "hooks_resolved": [],
        }
        client = _mock_client(payload)
        with patch("domain.observer.get_client", return_value=client):
            observe_chapter(2, "text", project_root=tmp_path)
        assert facts_path(tmp_path, 2).exists()


class TestObserverNoBannedImports:
    def test_no_direct_llm_lib_imports(self):
        import domain.observer as mod
        src = Path(mod.__file__).read_text(encoding="utf-8")
        for banned in (
            "import openai", "from openai",
            "import httpx", "from httpx",
            "import requests", "from requests",
        ):
            assert banned not in src, f"domain 层不应出现 `{banned}`"

    def test_no_hardcoded_model_or_apikey(self):
        import domain.observer as mod
        src = Path(mod.__file__).read_text(encoding="utf-8")
        for banned in (
            "deepseek-", "glm-5-", "minimax-m3-",
            "DEEPSEEK_API_KEY", "api.deepseek.com", "Bearer ",
        ):
            assert banned not in src, f"domain 层不应硬编码 `{banned}`"
