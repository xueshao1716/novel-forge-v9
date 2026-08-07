"""tests/unit/test_layer.py — 5 层共进化模块单测。

策略：
1. dataclass 契约 + 磁盘序列化（frontmatter 往返）
2. LLM 层 mock（init / evolve / check 各自的合法 JSON、围栏、非法 JSON、LLM 失败）
3. 演进单调性（completeness 只升不降 + last_updated_ch 正确）
4. init 不覆盖已有内容
5. check summary 阈值判定
6. domain 层零 banned imports
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from domain.layer import (
    LAYER_ORDER,
    LayerContent,
    LayerState,
    check_layers,
    evolve_layers,
    initialize_layers,
    layer_path,
    read_layer_state,
    write_layer_state,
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


def _mock_client(payload: dict, *, model="layer-model", latency=0.4, raw_override: str | None = None):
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


def _all_layers_payload(base_completeness: int = 55) -> dict:
    return {
        "voice": {"content": "# 叙事声音\n\n冷峻克制", "completeness": base_completeness},
        "world": {"content": "# 世界观\n\n近未来都市", "completeness": base_completeness + 3},
        "characters": {"content": "# 人物\n\n陈默：程序员", "completeness": base_completeness + 5},
        "outline": {"content": "# 大纲与伏笔\n\n20 章前主线", "completeness": base_completeness - 5},
        "canon": {"content": "# 禁区规则\n\n不写魔法", "completeness": base_completeness - 10},
    }


class TestLayerContentIO:
    def test_dataclass_default_empty(self):
        s = LayerState()
        for key in LAYER_ORDER:
            layer = s.get(key)
            assert layer.content == ""
            assert layer.completeness == 0
            assert layer.last_updated_ch == 0
        assert set(s.to_dict().keys()) == set(LAYER_ORDER)

    def test_get_unknown_key_raises(self):
        s = LayerState()
        with pytest.raises(KeyError):
            s.get("no_such_layer")

    def test_write_and_read_roundtrip(self, tmp_path):
        state = LayerState()
        state.set("voice", LayerContent(content="# 叙事声音\n\n低沉", completeness=45, last_updated_ch=2))
        state.set("world", LayerContent(content="# 世界观\n\n黑暗都市", completeness=60, last_updated_ch=3))
        write_layer_state(tmp_path, state)
        for key in LAYER_ORDER:
            assert layer_path(tmp_path, key).exists()

        loaded = read_layer_state(tmp_path)
        assert loaded.get("voice").content.startswith("# 叙事声音")
        assert loaded.get("voice").completeness == 45
        assert loaded.get("voice").last_updated_ch == 2
        assert loaded.get("world").completeness == 60
        # 没写的层保持默认
        assert loaded.get("canon").content == ""

    def test_read_missing_dir_returns_empty_state(self, tmp_path):
        s = read_layer_state(tmp_path / "nowhere")
        for key in LAYER_ORDER:
            assert s.get(key).content == ""


class TestInitializeLayers:
    def _project(self, tmp_path, briefing=None):
        root = tmp_path / "book1"
        (root / "LAYERS").mkdir(parents=True)
        b = briefing or {"title": "第二个自己", "genre": "都市异能", "brief": "程序员发现分身"}
        (root / "briefing.json").write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
        return root, b

    def test_cold_start_writes_all_five_layers(self, tmp_path):
        root, briefing = self._project(tmp_path)
        client = _mock_client(_all_layers_payload(base_completeness=55))
        with patch("domain.layer.get_client", return_value=client):
            state = initialize_layers(root, briefing)
        _, kwargs = client.complete_full.call_args
        assert kwargs["role"] == "layer_engine"
        for key in LAYER_ORDER:
            layer = state.get(key)
            assert layer.content
            assert 0 <= layer.completeness <= 100
            assert layer_path(root, key).exists()

    def test_does_not_overwrite_existing_layers(self, tmp_path):
        root, briefing = self._project(tmp_path)
        # 预先在磁盘上放一个已就绪的 voice
        existing = LayerState()
        existing.set("voice", LayerContent(content="# 已有\n\n很成熟", completeness=80, last_updated_ch=5))
        write_layer_state(root, existing)

        payload = _all_layers_payload()
        payload["voice"]["content"] = "# LLM 想覆盖"
        payload["voice"]["completeness"] = 30
        client = _mock_client(payload)
        with patch("domain.layer.get_client", return_value=client):
            state = initialize_layers(root, briefing)

        # voice 保留旧的，不能被覆盖
        assert state.get("voice").content.startswith("# 已有")
        assert state.get("voice").completeness == 80
        assert state.get("voice").last_updated_ch == 5
        # 其他层用 LLM 结果
        assert state.get("world").content.startswith("# 世界观")

    def test_llm_failure_falls_back_to_current(self, tmp_path):
        root, briefing = self._project(tmp_path)
        client = MagicMock()
        client.complete_full.side_effect = LLMError("boom")
        with patch("domain.layer.get_client", return_value=client):
            state = initialize_layers(root, briefing)
        # 5 层都要落盘（哪怕是空的默认层）
        for key in LAYER_ORDER:
            assert layer_path(root, key).exists()
        # 内容全空
        assert state.get("voice").content == ""

    def test_tolerates_markdown_fence(self, tmp_path):
        root, briefing = self._project(tmp_path)
        payload = _all_layers_payload()
        raw = f"```json\n{json.dumps(payload, ensure_ascii=False)}\n```"
        client = _mock_client({}, raw_override=raw)
        with patch("domain.layer.get_client", return_value=client):
            state = initialize_layers(root, briefing)
        assert state.get("voice").content.startswith("# 叙事声音")

    def test_completeness_clamped_to_range(self, tmp_path):
        root, briefing = self._project(tmp_path)
        payload = _all_layers_payload()
        payload["voice"]["completeness"] = 1500  # 越界
        payload["world"]["completeness"] = -50
        client = _mock_client(payload)
        with patch("domain.layer.get_client", return_value=client):
            state = initialize_layers(root, briefing)
        assert state.get("voice").completeness == 100
        assert state.get("world").completeness == 0


class TestEvolveLayers:
    def _project_with_state(self, tmp_path, base_completeness: int = 55) -> Path:
        root = tmp_path / "bookE"
        (root / "LAYERS").mkdir(parents=True)
        state = LayerState()
        for i, key in enumerate(LAYER_ORDER):
            state.set(
                key,
                LayerContent(
                    content=f"{key} 老版",
                    completeness=base_completeness + i,
                    last_updated_ch=0,
                ),
            )
        write_layer_state(root, state)
        return root

    def test_evolve_marks_last_updated_ch(self, tmp_path):
        root = self._project_with_state(tmp_path)
        payload = {
            "voice": {"content": "voice 老版", "completeness": 60, "changed": False},  # 无变
            "world": {"content": "world 新版 —— 加了7-Eleven", "completeness": 70, "changed": True},
            "characters": {"content": "characters 新版 —— 小林登场", "completeness": 72, "changed": True},
            "outline": {"content": "outline 老版", "completeness": 58, "changed": False},
            "canon": {"content": "canon 老版", "completeness": 65, "changed": False},
        }
        client = _mock_client(payload)
        with patch("domain.layer.get_client", return_value=client):
            state = evolve_layers(root, chapter_num=3, chapter_text="陈默走进便利店...")
        assert state.get("world").last_updated_ch == 3
        assert state.get("characters").last_updated_ch == 3
        # voice 内容没变，last_updated_ch 保持 0
        assert state.get("voice").last_updated_ch == 0
        assert state.get("world").content.endswith("加了7-Eleven")

    def test_completeness_monotonically_non_decreasing(self, tmp_path):
        # 老版 base=55, LLM 想给 30，实际必须保持 >= 老版
        root = self._project_with_state(tmp_path, base_completeness=55)
        payload = {
            "voice": {"content": "voice 老版", "completeness": 30, "changed": False},
            "world": {"content": "world 老版", "completeness": 30, "changed": False},
            "characters": {"content": "characters 老版", "completeness": 30, "changed": False},
            "outline": {"content": "outline 老版", "completeness": 30, "changed": False},
            "canon": {"content": "canon 老版", "completeness": 30, "changed": False},
        }
        client = _mock_client(payload)
        with patch("domain.layer.get_client", return_value=client):
            state = evolve_layers(root, chapter_num=1, chapter_text="正文")
        for i, key in enumerate(LAYER_ORDER):
            assert state.get(key).completeness >= 55 + i, f"{key} 掉了"

    def test_empty_chapter_text_no_llm_call(self, tmp_path):
        root = self._project_with_state(tmp_path)
        with patch("domain.layer.get_client") as mock_get:
            state = evolve_layers(root, chapter_num=2, chapter_text="  \n\n")
        mock_get.assert_not_called()
        # 状态保持不变
        assert state.get("voice").content == "voice 老版"

    def test_llm_failure_keeps_state(self, tmp_path):
        root = self._project_with_state(tmp_path)
        client = MagicMock()
        client.complete_full.side_effect = LLMError("net down")
        with patch("domain.layer.get_client", return_value=client):
            state = evolve_layers(root, chapter_num=2, chapter_text="text")
        assert state.get("voice").content == "voice 老版"

    def test_bad_json_keeps_state(self, tmp_path):
        root = self._project_with_state(tmp_path)
        client = _mock_client({}, raw_override="不是 json")
        with patch("domain.layer.get_client", return_value=client):
            state = evolve_layers(root, chapter_num=2, chapter_text="text")
        assert state.get("voice").content == "voice 老版"

    def test_missing_layer_key_uses_prev(self, tmp_path):
        root = self._project_with_state(tmp_path)
        payload = {"world": {"content": "world 更新", "completeness": 80, "changed": True}}
        client = _mock_client(payload)
        with patch("domain.layer.get_client", return_value=client):
            state = evolve_layers(root, chapter_num=4, chapter_text="text")
        assert state.get("world").content == "world 更新"
        # 其他层保留
        assert state.get("voice").content == "voice 老版"
        assert state.get("canon").last_updated_ch == 0


class TestCheckLayers:
    def _project_with_state(self, tmp_path, scores: dict[str, int]) -> Path:
        root = tmp_path / "bookC"
        (root / "LAYERS").mkdir(parents=True)
        state = LayerState()
        for key, s in scores.items():
            state.set(key, LayerContent(content=f"{key} 正文" * 30, completeness=s, last_updated_ch=1))
        write_layer_state(root, state)
        return root

    def test_check_returns_all_layers(self, tmp_path):
        root = self._project_with_state(
            tmp_path,
            {"voice": 75, "world": 72, "characters": 68, "outline": 66, "canon": 45},
        )
        payload = {
            k: {"completeness": 80, "strengths": ["扎实"], "gaps": ["还缺细节"], "suggestion": "补配角"}
            for k in LAYER_ORDER
        }
        client = _mock_client(payload)
        with patch("domain.layer.get_client", return_value=client):
            report = check_layers(root)
        for key in LAYER_ORDER:
            assert report[key]["completeness"] == 80
            assert report[key]["strengths"] == ["扎实"]
            assert report[key]["suggestion"] == "补配角"
        assert report["summary"]["average"] == 80
        assert report["summary"]["ready_for_writing"] is True

    def test_summary_ready_threshold(self, tmp_path):
        root = self._project_with_state(
            tmp_path,
            {"voice": 60, "world": 60, "characters": 60, "outline": 60, "canon": 30},
        )
        payload = {
            "voice":      {"completeness": 60, "strengths": [], "gaps": [], "suggestion": ""},
            "world":      {"completeness": 60, "strengths": [], "gaps": [], "suggestion": ""},
            "characters": {"completeness": 60, "strengths": [], "gaps": [], "suggestion": ""},
            "outline":    {"completeness": 60, "strengths": [], "gaps": [], "suggestion": ""},
            "canon":      {"completeness": 30, "strengths": [], "gaps": [], "suggestion": ""},
        }
        client = _mock_client(payload)
        with patch("domain.layer.get_client", return_value=client):
            report = check_layers(root)
        assert report["summary"]["ready_for_writing"] is False
        assert report["summary"]["min_layer"] == "canon"
        assert report["summary"]["min_score"] == 30

    def test_check_llm_failure_fallback(self, tmp_path):
        root = self._project_with_state(
            tmp_path,
            {k: 50 for k in LAYER_ORDER},
        )
        client = MagicMock()
        client.complete_full.side_effect = LLMError("bad")
        with patch("domain.layer.get_client", return_value=client):
            report = check_layers(root)
        # 走 fallback：completeness 用磁盘上的，strengths/gaps 空
        for key in LAYER_ORDER:
            assert report[key]["completeness"] == 50
            assert report[key]["strengths"] == []
        assert "summary" in report


class TestLayerNoBannedImports:
    def test_no_direct_llm_lib_imports(self):
        import domain.layer as mod
        src = Path(mod.__file__).read_text(encoding="utf-8")
        for banned in (
            "import openai", "from openai",
            "import httpx", "from httpx",
            "import requests", "from requests",
            "v3_adapter",
        ):
            assert banned not in src, f"domain 层不应出现 `{banned}`"

    def test_no_hardcoded_model_or_apikey(self):
        import domain.layer as mod
        src = Path(mod.__file__).read_text(encoding="utf-8")
        for banned in (
            "minimax-m3-", "deepseek-", "glm-5-2-",
            "DEEPSEEK_API_KEY", "api.deepseek.com", "Bearer ",
        ):
            assert banned not in src, f"domain 层不应硬编码 `{banned}`"

    def test_prompts_exist(self):
        root = Path(__file__).parent.parent.parent / "prompts" / "layer"
        assert (root / "init.md").exists()
        assert (root / "evolve.md").exists()
        assert (root / "check.md").exists()
