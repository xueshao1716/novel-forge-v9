"""tests/unit/test_chapter_card.py — chapter_card 生成器单测。"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from domain.chapter_card import (
    ACT_POSITIONS,
    ChapterCard,
    ChapterMeta,
    card_path,
    generate_card,
    load_card,
    save_card,
)
from domain.context import ChapterContext
from domain.intent import ChapterIntent
from infra import storage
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


def _mock_client(payload: dict, *, model="cc-m", latency=0.3, raw_override=None):
    client = MagicMock()
    content = raw_override if raw_override is not None else json.dumps(payload, ensure_ascii=False)
    client.complete_full.return_value = {
        "content": content,
        "reasoning_content": "",
        "model": model,
        "finish_reason": "stop",
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        "latency_s": latency,
    }
    return client


class TestDataclasses:
    def test_meta_defaults_and_dict(self):
        m = ChapterMeta(chapter_num=3)
        assert m.act_position == "rising"
        assert m.target_wc == 3500
        assert m.to_dict()["chapter_num"] == 3

    def test_card_validate(self):
        c = ChapterCard(meta=ChapterMeta(chapter_num=1))
        errs = c.validate()
        assert set(errs) == {"缺 conflict", "缺 payoff", "缺 settlement", "缺 hook"}
        c2 = ChapterCard(
            meta=ChapterMeta(chapter_num=1),
            conflict="a", payoff="b", settlement="c", hook="d",
        )
        assert c2.validate() == []

    def test_act_positions_constant(self):
        assert set(ACT_POSITIONS) == {"opening", "rising", "climax", "falling", "resolution"}


class TestGenerateCard:
    def test_llm_returns_json_parsed(self, tmp_path):
        proj = storage.ensure_project(str(tmp_path / "b"))
        intent = ChapterIntent(chapter=2, focus="陈默查登录", tone="疏离", predator_ratio=0.6, plant_ratio=0.5)
        ctx = ChapterContext(chapter=2, prev_summary="尾段", active_hooks=[])
        payload = {
            "conflict": "陈默 vs 第二个自己 vs 时间",
            "payoff": "小林说'你借的那本书'——",
            "settlement": "地点二被锁定",
            "hook": "口袋里那把不是他的钥匙",
        }
        client = _mock_client(payload)
        with patch("domain.chapter_card.get_client", return_value=client):
            card = generate_card(proj, 2, intent=intent, context=ctx, target_wc=3800)
        _, kwargs = client.complete_full.call_args
        assert kwargs["role"] == "chapter_card"
        assert card.meta.chapter_num == 2
        assert card.meta.target_wc == 3800
        assert card.conflict.startswith("陈默")
        assert card.payoff and card.settlement and card.hook
        assert card.validate() == []

    def test_tolerates_markdown_fence(self, tmp_path):
        proj = storage.ensure_project(str(tmp_path / "b2"))
        payload = {"conflict": "c", "payoff": "p", "settlement": "s", "hook": "h"}
        raw = "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"
        client = _mock_client({}, raw_override=raw)
        with patch("domain.chapter_card.get_client", return_value=client):
            card = generate_card(proj, 1)
        assert card.conflict == "c" and card.hook == "h"

    def test_llm_failure_returns_empty_card(self, tmp_path):
        proj = storage.ensure_project(str(tmp_path / "b3"))
        client = MagicMock()
        client.complete_full.side_effect = LLMError("boom")
        with patch("domain.chapter_card.get_client", return_value=client):
            card = generate_card(proj, 1)
        assert isinstance(card, ChapterCard)
        assert card.validate()  # 全空

    def test_infers_act_position_from_total(self, tmp_path):
        proj = storage.ensure_project(str(tmp_path / "b4"))
        client = _mock_client({"conflict": "c", "payoff": "p", "settlement": "s", "hook": "h"})
        with patch("domain.chapter_card.get_client", return_value=client):
            card1 = generate_card(proj, 1, total_chapters=100)
            card_mid = generate_card(proj, 50, total_chapters=100)
            card_end = generate_card(proj, 95, total_chapters=100)
        assert card1.meta.act_position == "opening"
        assert card_mid.meta.act_position in {"rising", "climax"}
        assert card_end.meta.act_position == "resolution"

    def test_bad_json_returns_empty_card_with_model(self, tmp_path):
        proj = storage.ensure_project(str(tmp_path / "b5"))
        client = _mock_client({}, raw_override="非 JSON")
        with patch("domain.chapter_card.get_client", return_value=client):
            card = generate_card(proj, 3)
        assert card.model == "cc-m"
        assert card.conflict == ""


class TestSaveLoad:
    def test_roundtrip(self, tmp_path):
        proj = storage.ensure_project(str(tmp_path / "b"))
        card = ChapterCard(
            meta=ChapterMeta(chapter_num=4, act_position="climax", target_wc=4200, expected_hooks_count=2),
            conflict="C", payoff="P", settlement="S", hook="H", model="m", latency_s=0.5,
        )
        p = save_card(proj, card)
        assert p == card_path(proj, 4)
        loaded = load_card(proj, 4)
        assert loaded is not None
        assert loaded.meta.chapter_num == 4
        assert loaded.meta.act_position == "climax"
        assert loaded.meta.target_wc == 4200
        assert loaded.conflict == "C"
        assert loaded.hook == "H"

    def test_load_missing(self, tmp_path):
        assert load_card(tmp_path, 99) is None


class TestCardNoBannedImports:
    def test_no_llm_lib_imports(self):
        import domain.chapter_card as mod
        src = Path(mod.__file__).read_text(encoding="utf-8")
        for banned in ("import openai", "from openai", "import httpx",
                       "from httpx", "import requests", "from requests",
                       "v3_adapter"):
            assert banned not in src, f"chapter_card 层不应出现 `{banned}`"
