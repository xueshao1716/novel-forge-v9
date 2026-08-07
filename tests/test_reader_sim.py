"""tests/test_reader_sim.py — 读者仿真模块单测。

三条战线：
1. 启发式纯函数（不打 LLM）
2. LLM 层 deep 模式（mock get_client 的返回）
3. LLM 失败降级到 quick 结果
"""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from domain.reader_sim import (
    BANGER_KEYWORDS,
    BEHAVIOR_WEIGHTS,
    DROP_SIGNALS,
    EMOTION_MAP,
    BangerAnalysis,
    BehaviorScores,
    ReaderReport,
    behavior_score,
    detect_bangers,
    evaluate_chapter,
)
from infra.llm import LLMError, LLMTimeoutError, reset_client
from infra.prompt_loader import clear_cache


# ---------------------------------------------------------------------------
# 环境 fixture
# ---------------------------------------------------------------------------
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


# ---------------------------------------------------------------------------
# 语料
# ---------------------------------------------------------------------------
STRONG_TEXT = (
    "陈默瞳孔一缩，脸色大变。\n"
    "「你竟然是那个人。」他浑身颤抖，冷汗直流。\n"
    "就在这时，一道剑光斩来。他动手了，秒杀对面三人。\n"
    "所有人跪下，臣服在他脚边。真相终于揭晓。\n"
    "「等我回来。」他转身，头也不回。\n"
    "夜色如墨，追杀的脚步声逼近。他必须逃，否则就是生死一线。\n"
    "眼泪滑落，他想起师父的承诺。他要报仇，为兄弟，为背叛他的人。\n"
)

WEAK_TEXT = (
    "他起床了。他洗了脸，刷了牙，吃了早饭。\n"
    "他去了公司。他打开电脑，看了邮件。\n"
    "他喝了茶，看了会儿书，休息了。\n"
    "他很平静。他在集市闲聊，日常度过。\n"
    "他继续修炼了一会儿。他吃了午饭。他又休息了。\n"
)

LONG_DROP_TEXT = (
    "他起床了。" + "无聊的一天开始了。" * 40 + "他去了公司了。\n"
    "他说道，你好。他说道，再见。他说道，谢谢。\n"
    "他不由得笑了。他忍不住哭了。他不禁想起了昨天。\n"
    "（这是个插叙）（这也是插叙）（还是插叙）\n"
    "他去了公司。他喝了茶。他睡了觉。\n"
)


# ============================================================
# 1. 启发式测试（quick 模式，不打 LLM）
# ============================================================

class TestHeuristicBehavior:
    def test_returns_5_behaviors(self):
        s = behavior_score(STRONG_TEXT, mode="quick")
        assert isinstance(s, BehaviorScores)
        assert set(s.behaviors.keys()) == {"continue", "dwell", "skip", "drop", "recommend"}
        for v in s.behaviors.values():
            assert 0.0 <= v <= 1.0

    def test_strong_text_scores_higher_than_weak(self):
        strong = behavior_score(STRONG_TEXT, mode="quick")
        weak = behavior_score(WEAK_TEXT, mode="quick")
        assert strong.final_score > weak.final_score
        # 强文本推荐/停留概率明显高于弱文本
        assert strong.behaviors["recommend"] > weak.behaviors["recommend"]

    def test_weak_text_has_drop_risk_or_low_score(self):
        weak = behavior_score(LONG_DROP_TEXT, mode="quick")
        assert weak.final_score < 60
        # 弃书信号很多→drop 概率非零，或者出现 skip/drop 建议
        has_risk_hint = (
            weak.behaviors["drop"] > 0.1
            or any("弃书" in s or "跳过" in s or "推荐" in s for s in weak.suggestions)
        )
        assert has_risk_hint

    def test_empty_text(self):
        s = behavior_score("", mode="quick")
        assert s.final_score == 0.0
        assert s.verdict == "空内容"

    def test_verdict_labels(self):
        s = behavior_score(STRONG_TEXT, mode="quick")
        assert s.verdict in {"强章节", "中等", "需要修改", "风险章节"}

    def test_quick_mode_does_not_call_llm(self):
        with patch("domain.reader_sim.get_client") as mock:
            behavior_score(STRONG_TEXT, mode="quick")
            mock.assert_not_called()


class TestHeuristicBanger:
    def test_finds_bangers_in_strong_text(self):
        b = detect_bangers(STRONG_TEXT, mode="quick", top_k=5)
        assert isinstance(b, BangerAnalysis)
        assert b.banger_count > 0
        assert b.avg_score > 0

    def test_none_in_weak_text(self):
        b = detect_bangers(WEAK_TEXT, mode="quick", top_k=5)
        # 弱文本可能有 0 个爆款，或者少数几个但 avg_score 很低
        if b.banger_count > 0:
            assert b.avg_score < 15
        # potential 一定有内容（"未检测到" / "平稳" / "中等" / "高" 都可）
        assert b.potential
        # 而且不该出现"高爆款"
        assert "高爆款" not in b.potential

    def test_top_k_respected(self):
        b = detect_bangers(STRONG_TEXT, mode="quick", top_k=2)
        assert b.banger_count <= 2

    def test_banger_fields(self):
        b = detect_bangers(STRONG_TEXT, mode="quick")
        for x in b.bangers:
            assert x.score > 0
            assert x.snippet
            assert 0 <= x.para_idx


class TestEvaluateChapter:
    def test_full_report_shape(self):
        r = evaluate_chapter(STRONG_TEXT, chapter_num=3, title="试炼", mode="quick")
        assert isinstance(r, ReaderReport)
        assert r.chapter_num == 3
        assert r.title == "试炼"
        assert r.mode == "quick"
        assert r.stats.total_chars > 0
        assert isinstance(r.behavior_scores, BehaviorScores)
        assert isinstance(r.banger_analysis, BangerAnalysis)

    def test_to_dict_serializable(self):
        r = evaluate_chapter(STRONG_TEXT, chapter_num=1, mode="quick")
        d = r.to_dict()
        # 必须能被 json 序列化（即所有嵌套都是 dict/list/primitives）
        json.dumps(d, ensure_ascii=False)

    def test_pacing_flags_early_hook(self):
        r = evaluate_chapter(STRONG_TEXT, mode="quick")
        assert r.pacing.has_early_hook is True

    def test_pacing_flags_missing_hook_in_weak(self):
        r = evaluate_chapter(WEAK_TEXT, mode="quick")
        # 弱文本的节奏评估至少不该是"正常" —— 应该有某种警示（偏平/过密/缺锚点/长度差异）
        assert r.pacing.assessment != "正常"
        # 且行为评分不应达到强章级别
        assert r.behavior_scores.final_score < 70

    def test_drop_risks_detected(self):
        r = evaluate_chapter(LONG_DROP_TEXT, mode="quick")
        risk_types = {x.type for x in r.drop_risks}
        # 至少命中"超长段落"或"废话标签"或"冗余修饰"
        assert risk_types & {"超长段落", "废话标签", "冗余修饰", "过度插叙"}


class TestConstants:
    def test_emotion_map_has_7_categories(self):
        assert set(EMOTION_MAP.keys()) == {
            "兴奋", "紧张", "感动", "愤怒", "好奇", "放松", "甜",
        }
        for kws in EMOTION_MAP.values():
            assert len(kws) > 0

    def test_drop_signals_present(self):
        labels = {label for _, label in DROP_SIGNALS}
        assert "超长段落" in labels
        assert "废话标签" in labels

    def test_behavior_weights_all_5(self):
        assert set(BEHAVIOR_WEIGHTS) == {
            "continue", "dwell", "skip", "drop", "recommend",
        }

    def test_banger_keywords_nonempty(self):
        assert len(BANGER_KEYWORDS) > 10


# ============================================================
# 2. LLM 层测试（mock get_client）
# ============================================================

def _mock_client_returning(payload: dict, *, model="mock-model", latency=0.42):
    """构造一个 mock LLMClient，complete_full 直接返回预设 JSON。"""
    client = MagicMock()
    client.complete_full.return_value = {
        "content": json.dumps(payload, ensure_ascii=False),
        "reasoning_content": "",
        "model": model,
        "finish_reason": "stop",
        "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
        "latency_s": latency,
    }
    return client


class TestLLMBehavior:
    def test_deep_mode_calls_llm_and_fills_llm_fields(self):
        payload = {
            "behaviors": {
                "continue": 0.85, "dwell": 0.6, "skip": 0.15,
                "drop": 0.05, "recommend": 0.7,
            },
            "verdict": "会一口气追完",
            "top_reasons": ["开场三段就有强钩子", "爆点密集", "台词短促"],
            "suggestions": ["结尾再多藏一层反转"],
        }
        client = _mock_client_returning(payload, model="minimax-m3-turbo")
        with patch("domain.reader_sim.get_client", return_value=client):
            s = behavior_score(STRONG_TEXT, chapter_num=5, mode="deep")

        client.complete_full.assert_called_once()
        # role 必须是 reader_behavior
        _, kwargs = client.complete_full.call_args
        assert kwargs["role"] == "reader_behavior"
        # 启发式部分仍在
        assert s.behaviors["continue"] > 0
        # LLM 补充部分被填了
        assert s.llm_behaviors["continue"] == 0.85
        assert s.llm_verdict == "会一口气追完"
        assert len(s.llm_top_reasons) == 3
        assert s.llm_model == "minimax-m3-turbo"
        assert s.llm_latency_s == 0.42

    def test_deep_mode_tolerates_markdown_wrapped_json(self):
        payload = {
            "behaviors": {"continue": 0.5, "dwell": 0.3, "skip": 0.2, "drop": 0.1, "recommend": 0.4},
            "verdict": "中等",
            "top_reasons": [], "suggestions": [],
        }
        client = MagicMock()
        client.complete_full.return_value = {
            "content": f"```json\n{json.dumps(payload, ensure_ascii=False)}\n```",
            "reasoning_content": "",
            "model": "m", "finish_reason": "stop",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            "latency_s": 0.1,
        }
        with patch("domain.reader_sim.get_client", return_value=client):
            s = behavior_score(STRONG_TEXT, mode="deep")
        assert s.llm_verdict == "中等"

    def test_deep_mode_llm_failure_falls_back_to_heuristic(self):
        client = MagicMock()
        client.complete_full.side_effect = LLMTimeoutError("boom")
        with patch("domain.reader_sim.get_client", return_value=client):
            s = behavior_score(STRONG_TEXT, mode="deep")
        # 未抛异常，启发式部分照常
        assert s.behaviors
        assert s.final_score > 0
        # LLM 部分留空
        assert s.llm_behaviors == {}
        assert s.llm_verdict == ""


class TestLLMBanger:
    def test_deep_mode_fills_reason_and_verdict(self):
        # 先做启发式，拿到候选段的 para_idx
        pre = detect_bangers(STRONG_TEXT, mode="quick")
        assert pre.banger_count > 0
        target_pi = pre.bangers[0].para_idx

        payload = {
            "bangers": [
                {"para_idx": target_pi, "score": 0.92,
                 "reason": "瞳孔特写+身份揭穿双重压", "snippet": "..."},
            ],
            "potential": "high",
            "verdict": "付费章级",
            "advice": "把台词剪到 8 字以内",
        }
        client = _mock_client_returning(payload)
        with patch("domain.reader_sim.get_client", return_value=client):
            b = detect_bangers(STRONG_TEXT, chapter_num=5, mode="deep")

        _, kwargs = client.complete_full.call_args
        assert kwargs["role"] == "reader_banger"
        assert b.llm_verdict == "付费章级"
        assert b.llm_advice
        # reason 被回填到匹配的 banger
        matched = [x for x in b.bangers if x.para_idx == target_pi]
        assert matched and matched[0].reason == "瞳孔特写+身份揭穿双重压"

    def test_deep_mode_llm_failure_falls_back(self):
        client = MagicMock()
        client.complete_full.side_effect = LLMError("net down")
        with patch("domain.reader_sim.get_client", return_value=client):
            b = detect_bangers(STRONG_TEXT, mode="deep")
        # 启发式部分依然有结果
        assert b.banger_count > 0
        assert b.llm_verdict == ""


class TestEvaluateChapterDeep:
    def test_evaluate_chapter_deep_uses_both_llm_roles(self):
        behavior_payload = {
            "behaviors": {"continue": 0.8, "dwell": 0.5, "skip": 0.1, "drop": 0.05, "recommend": 0.6},
            "verdict": "追下去",
            "top_reasons": [], "suggestions": [],
        }
        banger_payload = {
            "bangers": [], "potential": "medium",
            "verdict": "中等", "advice": "加一个反转",
        }

        client = MagicMock()
        # 两次调用，按顺序：先 behavior_score 后 detect_bangers
        client.complete_full.side_effect = [
            {"content": json.dumps(behavior_payload, ensure_ascii=False),
             "reasoning_content": "", "model": "m1", "finish_reason": "stop",
             "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
             "latency_s": 0.1},
            {"content": json.dumps(banger_payload, ensure_ascii=False),
             "reasoning_content": "", "model": "m2", "finish_reason": "stop",
             "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
             "latency_s": 0.2},
        ]
        with patch("domain.reader_sim.get_client", return_value=client):
            r = evaluate_chapter(STRONG_TEXT, chapter_num=7, mode="deep")

        assert r.mode == "deep"
        assert client.complete_full.call_count == 2
        roles_called = [c.kwargs["role"] for c in client.complete_full.call_args_list]
        assert roles_called == ["reader_behavior", "reader_banger"]
        assert r.behavior_scores.llm_verdict == "追下去"
        assert r.banger_analysis.llm_verdict == "中等"


# ============================================================
# 3. 保证 domain 层没直接依赖 openai/httpx/requests
# ============================================================

def test_no_direct_llm_lib_imports():
    """domain/reader_sim/__init__.py 只允许通过 infra 层间接使用 LLM。"""
    import domain.reader_sim as mod
    src = open(mod.__file__, encoding="utf-8").read()
    for banned in ("import openai", "from openai", "import httpx",
                   "from httpx", "import requests", "from requests"):
        assert banned not in src, f"domain 层不应出现 `{banned}`"


def test_no_hardcoded_model_or_api_key():
    import domain.reader_sim as mod
    src = open(mod.__file__, encoding="utf-8").read()
    # 不能有具体 model 名或 api key 字面量
    for banned in ("deepseek-", "glm-5-", "minimax-m3", "DEEPSEEK_API_KEY",
                   "api.deepseek.com", "Bearer "):
        assert banned not in src, f"domain 层不应硬编码 `{banned}`"
