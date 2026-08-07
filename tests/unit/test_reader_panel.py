"""tests/unit/test_reader_panel.py — 3 视角读者面板测试。"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from domain.reader_panel import (
    DEFAULT_PERSONAS,
    PERSONA_SPEC,
    PanelReport,
    PersonaReview,
    load_panel,
    panel_path,
    panel_review,
    save_panel,
)


SAMPLE_LLM_RETURN = {
    "content": json.dumps({
        "panel": [
            {
                "role": "editor",
                "verdict": "结构还行，语言细节欠一磨",
                "highlights": ["开场悬念立得住", "对话节奏干净"],
                "concerns": ["第三段过多形容词", "结尾钩子稍平"],
                "quotable_line": "他没回头，走廊尽头的灯灭了一盏。",
            },
            {
                "role": "savage",
                "verdict": "AI 味没洗干净，看得人翻白眼",
                "highlights": ["有一处生理描写还算真"],
                "concerns": ["'仿佛' 出现 4 次", "第二段全是心理独白"],
                "quotable_line": "他仿佛陷入了某种奇怪的思绪。",
            },
            {
                "role": "common",
                "verdict": "看得下去，但不想立刻点下一章",
                "highlights": ["主角挺有意思"],
                "concerns": ["中间那段有点无聊"],
                "quotable_line": "凌晨便利店的灯太亮了。",
            },
        ]
    }, ensure_ascii=False),
    "model": "fake-panel-model",
    "latency_s": 1.2,
}


def test_default_personas_covers_three_roles():
    assert set(DEFAULT_PERSONAS) == {"editor", "savage", "common"}
    for k in DEFAULT_PERSONAS:
        assert k in PERSONA_SPEC


def test_panel_review_parses_llm_response():
    text = "他推开门。外面雨下得很大。"
    with patch("domain.reader_panel.get_client") as m_client:
        m_client.return_value.complete_full.return_value = SAMPLE_LLM_RETURN
        report = panel_review(text, chapter_num=3)

    assert isinstance(report, PanelReport)
    assert report.chapter_num == 3
    assert report.model == "fake-panel-model"
    assert len(report.persona_reviews) == 3
    roles = [r.role for r in report.persona_reviews]
    assert roles == ["editor", "savage", "common"]

    editor = report.persona_reviews[0]
    assert isinstance(editor, PersonaReview)
    assert editor.verdict
    assert len(editor.highlights) >= 1
    assert editor.quotable_line

    call = m_client.return_value.complete_full.call_args
    assert call.kwargs["role"] == "reader_panel"


def test_panel_review_llm_error_returns_empty_report():
    from infra.llm.client import LLMError

    with patch("domain.reader_panel.get_client") as m_client:
        m_client.return_value.complete_full.side_effect = LLMError("boom")
        report = panel_review("正文", chapter_num=1)

    assert report.chapter_num == 1
    assert report.persona_reviews == []


def test_panel_review_bad_json_falls_back_gracefully():
    """LLM 返回非 JSON 时不炸，返回带 raw 的空 report。"""
    bad = {"content": "这不是 JSON 只是说明", "model": "m", "latency_s": 0.1}
    with patch("domain.reader_panel.get_client") as m_client:
        m_client.return_value.complete_full.return_value = bad
        report = panel_review("正文", chapter_num=2)

    assert report.chapter_num == 2
    assert report.persona_reviews == []
    assert report.raw == "这不是 JSON 只是说明"


def test_panel_report_summary_contains_all_roles():
    r = panel_review.__wrapped__ if hasattr(panel_review, "__wrapped__") else panel_review
    # 直接构造一个 PanelReport 测 summary()
    report = PanelReport(
        chapter_num=5,
        persona_reviews=[
            PersonaReview(role="editor", verdict="A", quotable_line="Q1"),
            PersonaReview(role="savage", verdict="B", quotable_line="Q2"),
            PersonaReview(role="common", verdict="C", quotable_line="Q3"),
        ],
    )
    s = report.summary()
    assert "第 5 章" in s
    for kw in ("专业编辑", "毒舌读者", "普通读者"):
        assert kw in s


def test_save_and_load_panel_roundtrip(tmp_path: Path):
    report = PanelReport(
        chapter_num=7,
        persona_reviews=[
            PersonaReview(
                role="editor",
                verdict="verdict-A",
                highlights=["h1", "h2"],
                concerns=["c1"],
                quotable_line="quote-A",
            ),
        ],
        model="m",
        latency_s=0.5,
    )
    p = save_panel(tmp_path, report)
    assert p.exists()
    assert p == panel_path(tmp_path, 7)
    loaded = load_panel(tmp_path, 7)
    assert loaded is not None
    assert loaded.chapter_num == 7
    assert loaded.persona_reviews[0].verdict == "verdict-A"
    assert loaded.persona_reviews[0].highlights == ["h1", "h2"]


def test_domain_reader_panel_no_direct_openai_import():
    """铁律：domain 层禁 import openai/httpx/requests。用 AST 检查。"""
    import ast
    src = (Path(__file__).resolve().parents[2]
           / "domain" / "reader_panel" / "__init__.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    banned = {"openai", "httpx", "requests"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in banned, f"违规: import {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                assert node.module.split(".")[0] not in banned, f"违规: from {node.module}"
