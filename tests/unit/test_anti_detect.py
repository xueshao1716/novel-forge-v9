"""tests/unit/test_anti_detect.py — 三级禁词扫描 + LLM 改写测试。"""
from __future__ import annotations

from unittest.mock import patch

import pytest

from domain.anti_detect import (
    AntiDetectHit,
    AntiDetectReport,
    rewrite_hits,
    scan_text,
    TIER1_BANNED,
    TIER2_SUSPICIOUS,
)


def test_scan_empty_text_passes():
    r = scan_text("")
    assert r.total_hits == 0
    assert r.passed is True


def test_scan_clean_text_passes():
    text = "他推开门。外面雨下得很大。他没带伞。"
    r = scan_text(text)
    assert r.tier1_count == 0
    assert r.passed is True


def test_scan_detects_tier1_ai_boilerplate():
    """经典 AI 味开头 —— 综上所述必须被 L1 捕获。"""
    text = "综上所述，这件事从头到尾都不简单。仿佛他早就知道结局。"
    r = scan_text(text)
    assert r.tier1_count >= 2, f"应至少命中 综上所述 + 仿佛，实际 {r.summary()}"
    words = {h.word for h in r.hits if h.tier == 1}
    assert "综上所述" in words
    assert "仿佛" in words
    assert r.passed is False, "L1 命中就应该 fail"


def test_scan_detects_tier3_filler_pattern():
    text = "他倒吸了一口凉气，心脏像是要从胸口跳出来。"
    r = scan_text(text)
    assert r.tier3_count >= 1
    tier3_words = {h.word for h in r.hits if h.tier == 3}
    # 至少匹配到一个填充模式
    assert any("倒吸了一口凉气" in w or "心脏" in w for w in tier3_words)


def test_scan_report_has_positions_and_context():
    text = "他不禁颤抖起来。"
    r = scan_text(text)
    assert r.hits
    h = r.hits[0]
    assert h.word == "不禁"
    assert h.position >= 0
    assert "不禁" in h.context


def test_scan_report_to_dict_serializable():
    """AntiDetectReport 必须能干净地转 dict（供 JSON 落盘）。"""
    import json
    r = scan_text("综上所述他不禁笑了。")
    d = r.to_dict()
    # 必要字段齐
    for k in ("tier1_count", "tier2_count", "tier3_count", "total_hits", "hits", "passed"):
        assert k in d
    # 可 JSON 序列化
    json.dumps(d, ensure_ascii=False)


def test_rewrite_hits_no_l1_l2_returns_original():
    """无 L1/L2 命中时不调 LLM，直接返回原文。"""
    text = "他推开门。外面很静。"
    r = scan_text(text)
    out = rewrite_hits(text, r)
    assert out == text


def test_rewrite_hits_calls_llm_on_l1_hits():
    """有 L1 命中时应该走 LLM，且改写内容替换原文。"""
    text = "综上所述，他不禁笑了。"
    r = scan_text(text)
    assert r.tier1_count > 0

    fake_response = {
        "content": "总之，他笑了。",
        "model": "fake-model",
        "latency_s": 0.1,
    }

    with patch("domain.anti_detect.get_client") as m_client:
        m_client.return_value.complete_full.return_value = fake_response
        out = rewrite_hits(text, r)

    assert out == "总之，他笑了。"
    m_client.return_value.complete_full.assert_called_once()
    call = m_client.return_value.complete_full.call_args
    assert call.kwargs["role"] == "anti_detect"


def test_rewrite_hits_llm_failure_falls_back_to_original():
    """LLM 抛 LLMError 时应降级返回原文。"""
    from infra.llm.client import LLMError

    text = "综上所述，他不禁颤抖。"
    r = scan_text(text)

    with patch("domain.anti_detect.get_client") as m_client:
        m_client.return_value.complete_full.side_effect = LLMError("boom")
        out = rewrite_hits(text, r)

    assert out == text


def test_domain_anti_detect_no_direct_openai_import():
    """铁律：domain 层禁 import openai/httpx/requests。用 AST 只看真实 import 语句。"""
    import ast
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2]
           / "domain" / "anti_detect" / "__init__.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    banned_mods = {"openai", "httpx", "requests"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in banned_mods, f"违规: import {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                assert node.module.split(".")[0] not in banned_mods, f"违规: from {node.module}"


def test_tier_word_lists_nonempty():
    """至少要保证禁词表不空。"""
    assert len(TIER1_BANNED) >= 10
    assert len(TIER2_SUSPICIOUS) >= 3
