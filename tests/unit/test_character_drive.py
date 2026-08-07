"""tests/unit/test_character_drive.py — 角色决策推演模块单测。

策略：
1. dataclass 契约 + as_context 序列化
2. LLM 返回合法 JSON / 围栏 / 非 JSON / LLM 失败
3. 空 active_chars / 过滤非 dict / 空 character 名
4. 落盘 & 载回往返
5. domain 层零 banned imports
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from domain.character_drive import (
    CharacterDecision,
    CharacterDecisions,
    decisions_path,
    load_decisions,
    run_character_drive,
    save_decisions,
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


def _mock_client(payload: dict, *, model="cd-model", latency=0.3, raw_override: str | None = None):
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


def _prepare_project(tmp_path: Path) -> Path:
    root = tmp_path / "bookX"
    (root / "TRUTH").mkdir(parents=True)
    (root / "CHAPTERS").mkdir(parents=True)
    (root / "RUNTIME" / "character_drives").mkdir(parents=True)
    (root / "TRUTH" / "characters.md").write_text(
        "# 人物\n\n- 陈默：程序员，疏离\n- 小林：便利店店员\n", encoding="utf-8"
    )
    (root / "TRUTH" / "world.md").write_text("# 世界观\n\n近未来都市\n", encoding="utf-8")
    (root / "CHAPTERS" / "ch002_polished.md").write_text(
        "第二章尾段：陈默无法入睡，查看登录日志...\n", encoding="utf-8"
    )
    return root


class TestDataclasses:
    def test_decision_default_empty_fields(self):
        d = CharacterDecision(character="陈默")
        assert d.character == "陈默"
        assert d.perceive == d.retrieve == d.decide == d.intent == ""

    def test_decision_as_context_bullet(self):
        d = CharacterDecision(
            character="陈默",
            perceive="灯太亮", retrieve="上周日志", decide="装认识",
            intent="套话",
        )
        text = d.as_context_bullet()
        assert "**陈默**" in text
        assert "感知：灯太亮" in text
        assert "本章意图：套话" in text

    def test_decisions_empty_as_context(self):
        assert CharacterDecisions(chapter=1).as_context() == ""

    def test_decisions_to_dict_no_raw(self):
        d = CharacterDecisions(
            chapter=3,
            decisions=[CharacterDecision(character="陈默")],
            model="m",
            latency_s=0.1,
            raw="很长的原文",
        )
        payload = d.to_dict()
        assert payload["chapter"] == 3
        assert payload["decisions"][0]["character"] == "陈默"
        assert "raw" not in payload


class TestRunCharacterDrive:
    def test_parses_decisions(self, tmp_path):
        root = _prepare_project(tmp_path)
        payload = {
            "chapter": 3,
            "decisions": [
                {
                    "character": "陈默",
                    "perceive": "凌晨便利店灯太亮",
                    "retrieve": "登录日志有空档",
                    "decide": "先装认识，套话",
                    "intent": "从店员口中确认第二个自己是否留下痕迹",
                },
                {
                    "character": "小林",
                    "perceive": "陈默眼神比平时冷",
                    "retrieve": "上周他借书没还",
                    "decide": "试探他是不是同一个人",
                    "intent": "让'陈默'露出破绽",
                },
            ],
        }
        client = _mock_client(payload)
        with patch("domain.character_drive.get_client", return_value=client):
            decisions = run_character_drive(root, 3, active_chars=["陈默", "小林"])
        _, kwargs = client.complete_full.call_args
        assert kwargs["role"] == "character_drive"
        assert decisions.chapter == 3
        assert decisions.total() == 2
        assert decisions.decisions[0].character == "陈默"
        assert decisions.decisions[0].intent.startswith("从店员")
        # 落盘
        p = decisions_path(root, 3)
        assert p.exists()

    def test_tolerates_markdown_fence(self, tmp_path):
        root = _prepare_project(tmp_path)
        payload = {"chapter": 1, "decisions": [{"character": "陈默", "intent": "查明真相"}]}
        raw = f"```json\n{json.dumps(payload, ensure_ascii=False)}\n```"
        client = _mock_client({}, raw_override=raw)
        with patch("domain.character_drive.get_client", return_value=client):
            d = run_character_drive(root, 1)
        assert d.total() == 1
        assert d.decisions[0].character == "陈默"

    def test_llm_failure_returns_empty_and_persists(self, tmp_path):
        root = _prepare_project(tmp_path)
        client = MagicMock()
        client.complete_full.side_effect = LLMError("boom")
        with patch("domain.character_drive.get_client", return_value=client):
            d = run_character_drive(root, 2)
        assert d.total() == 0
        # 落盘的空结果文件也在
        assert decisions_path(root, 2).exists()

    def test_bad_json_returns_empty_with_model(self, tmp_path):
        root = _prepare_project(tmp_path)
        client = _mock_client({}, raw_override="非 JSON")
        with patch("domain.character_drive.get_client", return_value=client):
            d = run_character_drive(root, 2)
        assert d.total() == 0
        assert d.model == "cd-model"

    def test_filters_non_dict_and_empty_names(self, tmp_path):
        root = _prepare_project(tmp_path)
        payload = {
            "chapter": 1,
            "decisions": [
                "非法字符串",
                {"character": "", "intent": "空名"},
                {"character": "陈默", "intent": "有效"},
                None,
            ],
        }
        client = _mock_client(payload)
        with patch("domain.character_drive.get_client", return_value=client):
            d = run_character_drive(root, 1)
        assert d.total() == 1
        assert d.decisions[0].character == "陈默"


class TestSaveLoadDecisions:
    def test_save_load_roundtrip(self, tmp_path):
        root = _prepare_project(tmp_path)
        decisions = CharacterDecisions(
            chapter=7,
            decisions=[
                CharacterDecision(character="陈默", intent="意图 A"),
                CharacterDecision(character="小林", intent="意图 B"),
            ],
            model="m1",
            latency_s=0.5,
        )
        p = save_decisions(root, decisions)
        assert p == decisions_path(root, 7)
        loaded = load_decisions(root, 7)
        assert loaded is not None
        assert loaded.total() == 2
        assert loaded.decisions[0].character == "陈默"
        assert loaded.decisions[0].intent == "意图 A"
        assert loaded.model == "m1"

    def test_load_missing_returns_none(self, tmp_path):
        root = _prepare_project(tmp_path)
        assert load_decisions(root, 99) is None


class TestCharacterDriveNoBannedImports:
    def test_no_direct_llm_lib_imports(self):
        import domain.character_drive as mod
        src = Path(mod.__file__).read_text(encoding="utf-8")
        for banned in (
            "import openai", "from openai",
            "import httpx", "from httpx",
            "import requests", "from requests",
            "v3_adapter",
        ):
            assert banned not in src, f"domain 层不应出现 `{banned}`"

    def test_no_hardcoded_model_or_apikey(self):
        import domain.character_drive as mod
        src = Path(mod.__file__).read_text(encoding="utf-8")
        for banned in (
            "doubao-", "minimax-", "deepseek-", "glm-5-2-",
            "DEEPSEEK_API_KEY", "api.deepseek.com", "Bearer ",
        ):
            assert banned not in src, f"domain 层不应硬编码 `{banned}`"

    def test_prompt_exists(self):
        p = Path(__file__).parent.parent.parent / "prompts" / "character_drive" / "prd.md"
        assert p.exists()
