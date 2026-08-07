"""tests/unit/test_reflector.py — reflector 事实→TRUTH delta 模块单测。

策略：
1. TruthDelta 契约 + normalize
2. LLM 层 mock（返回合法 delta / append op / 非法 op 过滤）
3. LLM 失败降级
4. apply_delta 真的追加到 TRUTH/*.md（不覆盖）
5. 空事实短路
6. domain 层零 banned imports
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from domain.observer import FactsExtracted
from domain.reflector import (
    TRUTH_FILES,
    TruthDelta,
    apply_delta,
    delta_path,
    read_truth_snapshot,
    reflect_facts,
    save_delta,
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


def _facts_sample(chapter: int = 3) -> FactsExtracted:
    return FactsExtracted(
        chapter=chapter,
        new_characters=[{"name": "小林", "hint": "便利店店员"}],
        new_locations=[{"name": "7-Eleven", "hint": "凌晨营业"}],
        new_props=[{"name": "钥匙", "note": "陌生"}],
        time_markers=[{"label": "凌晨02:47"}],
        hooks_planted=[{"id": "unknown_key", "description": "口袋里的钥匙"}],
        hooks_resolved=[],
    )


def _mock_client(payload: dict, *, model="refl-model", latency=0.5, raw_override: str | None = None):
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


class TestTruthDelta:
    def test_default_empty(self):
        d = TruthDelta(chapter=1)
        assert d.total_ops() == 0
        assert d.files_touched() == []

    def test_files_touched(self):
        d = TruthDelta(
            chapter=1,
            updates={
                "world": [{"op": "append", "line": "- a"}],
                "characters": [],
                "plot": [{"op": "append", "line": "- b"}],
            },
        )
        assert sorted(d.files_touched()) == ["plot", "world"]
        assert d.total_ops() == 2

    def test_truth_files_constant(self):
        assert set(TRUTH_FILES) == {
            "world", "characters", "plot", "props", "rules", "timeline", "canon",
        }


class TestReflectFacts:
    def test_llm_returns_normalized_delta(self):
        payload = {
            "chapter": 3,
            "updates": {
                "world": [{"op": "append", "line": "便利店 7-Eleven（凌晨营业）"}],
                "characters": [{"op": "append", "line": "- 女店员小林"}],
                "plot": [{"op": "append", "line": "- ch3 埋钩：钥匙来历"}],
            },
            "notes": "",
        }
        client = _mock_client(payload)
        facts = _facts_sample()
        with patch("domain.reflector.get_client", return_value=client):
            d = reflect_facts(3, facts, current_truth={})
        _, kwargs = client.complete_full.call_args
        assert kwargs["role"] == "reflector"
        assert d.chapter == 3
        # 没带 "- " 的行会被自动补上
        assert d.updates["world"][0]["line"].startswith("-")
        assert d.updates["characters"][0]["line"].startswith("-")
        # 未提及的 key 也存在但为空
        assert d.updates["props"] == []

    def test_filters_non_append_ops(self):
        payload = {
            "chapter": 1,
            "updates": {
                "world": [
                    {"op": "replace", "line": "危险 op"},
                    {"op": "append", "line": "- 合法"},
                ],
            },
        }
        client = _mock_client(payload)
        with patch("domain.reflector.get_client", return_value=client):
            d = reflect_facts(1, _facts_sample(), current_truth={})
        assert d.updates["world"] == [{"op": "append", "line": "- 合法"}]

    def test_tolerates_markdown_fence(self):
        payload = {"chapter": 1, "updates": {"plot": [{"op": "append", "line": "- x"}]}}
        raw = f"```json\n{json.dumps(payload, ensure_ascii=False)}\n```"
        client = _mock_client({}, raw_override=raw)
        with patch("domain.reflector.get_client", return_value=client):
            d = reflect_facts(1, _facts_sample(), current_truth={})
        assert d.updates["plot"][0]["line"] == "- x"

    def test_empty_facts_short_circuits(self):
        empty = FactsExtracted(chapter=1)  # total() == 0
        # 没触发 LLM 也能返回空 delta
        with patch("domain.reflector.get_client") as mock_client:
            d = reflect_facts(1, empty, current_truth={})
        mock_client.assert_not_called()
        assert d.total_ops() == 0
        # updates 里所有 key 都存在但都空
        assert set(d.updates.keys()) == set(TRUTH_FILES)

    def test_llm_failure_returns_empty(self):
        client = MagicMock()
        client.complete_full.side_effect = LLMError("net down")
        with patch("domain.reflector.get_client", return_value=client):
            d = reflect_facts(1, _facts_sample(), current_truth={})
        assert d.total_ops() == 0

    def test_bad_json_returns_empty(self):
        client = _mock_client({}, raw_override="非 JSON 内容")
        with patch("domain.reflector.get_client", return_value=client):
            d = reflect_facts(1, _facts_sample(), current_truth={})
        assert d.total_ops() == 0
        assert d.model == "refl-model"


class TestApplyDelta:
    def test_creates_files_and_appends(self, tmp_path):
        delta = TruthDelta(
            chapter=3,
            updates={
                "world": [{"op": "append", "line": "- 便利店"}],
                "plot": [{"op": "append", "line": "- 埋钩"}],
            },
        )
        stats = apply_delta(tmp_path, delta)
        assert stats == {"world": 1, "plot": 1}
        world = (tmp_path / "TRUTH" / "world.md").read_text(encoding="utf-8")
        assert "## Chapter 3" in world
        assert "- 便利店" in world
        plot = (tmp_path / "TRUTH" / "plot.md").read_text(encoding="utf-8")
        assert "- 埋钩" in plot

    def test_preserves_existing_content(self, tmp_path):
        # 先手写一份 TRUTH/world.md
        truth = tmp_path / "TRUTH"
        truth.mkdir(parents=True)
        (truth / "world.md").write_text("# World\n\n- 已有条目\n", encoding="utf-8")
        delta = TruthDelta(chapter=2, updates={"world": [{"op": "append", "line": "- 新增"}]})
        apply_delta(tmp_path, delta)
        text = (truth / "world.md").read_text(encoding="utf-8")
        assert "已有条目" in text  # 老内容还在
        assert "新增" in text

    def test_same_chapter_reapply_does_not_duplicate_header(self, tmp_path):
        # 同章两次 append —— section header 只该出现一次
        delta1 = TruthDelta(chapter=1, updates={"plot": [{"op": "append", "line": "- a"}]})
        delta2 = TruthDelta(chapter=1, updates={"plot": [{"op": "append", "line": "- b"}]})
        apply_delta(tmp_path, delta1)
        apply_delta(tmp_path, delta2)
        text = (tmp_path / "TRUTH" / "plot.md").read_text(encoding="utf-8")
        assert text.count("## Chapter 1") == 1
        assert "- a" in text and "- b" in text

    def test_no_ops_does_not_touch_files(self, tmp_path):
        delta = TruthDelta(chapter=1, updates={k: [] for k in TRUTH_FILES})
        stats = apply_delta(tmp_path, delta)
        assert stats == {}


class TestSnapshotAndSave:
    def test_read_truth_snapshot(self, tmp_path):
        truth = tmp_path / "TRUTH"
        truth.mkdir(parents=True)
        (truth / "world.md").write_text("已有世界", encoding="utf-8")
        snap = read_truth_snapshot(tmp_path)
        assert snap["world"] == "已有世界"
        assert snap["characters"] == ""  # 不存在的文件返回空串

    def test_save_delta_writes_json(self, tmp_path):
        delta = TruthDelta(
            chapter=4,
            updates={"world": [{"op": "append", "line": "- x"}]},
            notes="ok",
            raw="dropped",  # raw 应该不写盘
        )
        p = save_delta(tmp_path, delta)
        assert p == delta_path(tmp_path, 4)
        data = json.loads(p.read_text(encoding="utf-8"))
        assert data["chapter"] == 4
        assert data["notes"] == "ok"
        assert "raw" not in data


class TestReflectorNoBannedImports:
    def test_no_direct_llm_lib_imports(self):
        import domain.reflector as mod
        src = Path(mod.__file__).read_text(encoding="utf-8")
        for banned in (
            "import openai", "from openai",
            "import httpx", "from httpx",
            "import requests", "from requests",
        ):
            assert banned not in src, f"domain 层不应出现 `{banned}`"

    def test_prompts_no_ai_tell_words(self):
        """prompt 里禁止 AI 味硬词。"""
        p = Path(__file__).parent.parent.parent / "prompts" / "reflector" / "deep_reflect.md"
        text = p.read_text(encoding="utf-8")
        # 允许 prompt 中说"禁止这些词"，但正文段落里不能自己用
        # 简化：允许"禁止...词"这类描述性提及，全文里出现次数应 <= 1（作为约束条款声明一次）
        for banned in ("综上所述", "值得注意的是", "换句话说"):
            # 只应出现在约束条款中，且不超过一次
            assert text.count(banned) <= 1, f"prompt AI 味词 `{banned}` 使用超限"
