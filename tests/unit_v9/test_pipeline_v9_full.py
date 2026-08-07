"""v9 全链路集成测试 —— 各步骤 mock LLM，验证 wire 通不通。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from domain_v9 import pipeline_v9


# ---------------------------------------------------------------------------
# 全局 mock：把所有 LLM 出口都拦下
# ---------------------------------------------------------------------------
class _FakeClient:
    def complete_full(self, prompt, **kw):
        role = kw.get("role", "?")
        # editorial 走 role 分派；其它模块传 prompt 名字
        return {
            "content": (
                '{"focus":"测试焦点","tone":"平静","target_wc":2500,'
                '"hooks_to_plant":[],"hooks_to_resolve":[],"growth_target":"",'
                '"conflict":"","climax":""}'
            ) if role in ("intent", "?", "compile_intent") else
            f"FAKE[{role}] " + "字" * 80,
            "model": "test-model",
            "latency_s": 0.01,
        }


@pytest.fixture(autouse=True)
def _mock_llm(monkeypatch):
    """把所有 `from infra.llm import get_client` 引用点 + 单例都 patch 掉。"""
    fc = _FakeClient()

    # 1) 拦源头
    import infra.llm as infra_llm
    import infra.llm.client as infra_llm_client
    monkeypatch.setattr(infra_llm, "get_client", lambda: fc)
    monkeypatch.setattr(infra_llm_client, "get_client", lambda: fc)
    # 重置单例避免 __init__ 校验 LLM_API_KEY
    monkeypatch.setattr(infra_llm_client, "_default_client", fc, raising=False)
    # 兜底：LLMClient 直接构造也返回 fake（防 test 顺序污染）
    monkeypatch.setenv("LLM_API_KEY", "fake-test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://fake.example.com/v1")

    # 2) 拦 domain 各 __init__ 里已经 import 好的 get_client 引用
    domain_modules = [
        "domain.intent", "domain.context", "domain.chapter_card",
        "domain.character_drive", "domain.summary", "domain.observer",
        "domain.anti_detect", "domain.reader_panel", "domain.layer",
        "domain.audit", "domain.chapter", "domain.character",
        "domain.reflect", "domain.reflector", "domain.revise",
        "domain_v9.editorial.runner", "domain_v9.soul.injection",
    ]
    for mod_name in domain_modules:
        try:
            mod = __import__(mod_name, fromlist=["get_client"])
        except ImportError:
            continue
        if hasattr(mod, "get_client"):
            monkeypatch.setattr(mod, "get_client", lambda: fc, raising=False)


@pytest.fixture
def project_root(tmp_path):
    """造最小项目骨架，含 briefing + 一份假的 layer_state。"""
    root = tmp_path / "test-proj"
    (root / "TRUTH").mkdir(parents=True)
    (root / "CHAPTERS").mkdir()
    (root / "RUNTIME").mkdir()
    (root / "briefing.json").write_text(
        json.dumps({
            "title": "测试书",
            "genre": "都市",
            "brief": "测试故事简介，一个外卖员的故事。",
            "protagonist": "陈默",
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    return root


# ---------------------------------------------------------------------------
# 前置能跑通就够——不苛求 LLM 语义正确
# ---------------------------------------------------------------------------
def test_prep_chapter_v9_returns_intent_and_paths(project_root):
    out = pipeline_v9.prep_chapter_v9(
        project_root, chapter_num=1,
        skip_summary=True,        # 第 1 章本来就不该跑 summary
        skip_character_drive=True, # character-drive 依赖已存在的 characters/*.json
    )
    assert out["chapter_num"] == 1
    assert "intent" in out["steps"]
    assert "context" in out["steps"]
    assert "card" in out["steps"]
    assert out.get("intent") is not None


# ---------------------------------------------------------------------------
# _intent_to_text
# ---------------------------------------------------------------------------
def test_intent_to_text_handles_dataclass_and_dict():
    from dataclasses import dataclass

    @dataclass
    class FakeIntent:
        focus: str = "测试"
        tone: str = "平静"
        target_wc: int = 2500
        hooks_to_plant: list = None
        hooks_to_resolve: list = None
        growth_target: str = ""
        conflict: str = ""
        climax: str = ""

    txt = pipeline_v9._intent_to_text(FakeIntent())
    assert "focus" in txt
    assert "测试" in txt

    # str 直接返回
    assert pipeline_v9._intent_to_text("原意图") == "原意图"

    # None
    assert pipeline_v9._intent_to_text(None) == ""


# ---------------------------------------------------------------------------
# _prev_summary_text
# ---------------------------------------------------------------------------
def test_prev_summary_reads_when_exists(project_root):
    summ_dir = project_root / "RUNTIME" / "summaries"
    summ_dir.mkdir(parents=True)
    (summ_dir / "upto_ch001.json").write_text(
        json.dumps({"scroll": "第一章后主角初次登场", "key_facts": ["外卖员"]}),
        encoding="utf-8",
    )
    txt = pipeline_v9._prev_summary_text(project_root, 2)
    assert "第一章后" in txt or "scroll" in txt


def test_prev_summary_ch1_returns_empty(project_root):
    assert pipeline_v9._prev_summary_text(project_root, 1) == ""


# ---------------------------------------------------------------------------
# finalize_chapter_v9
# ---------------------------------------------------------------------------
def test_finalize_chapter_v9_missing_draft_raises(project_root):
    with pytest.raises(FileNotFoundError):
        pipeline_v9.finalize_chapter_v9(project_root, 1)


def test_finalize_anti_detect_only(project_root):
    """只跑 anti-detect（不依赖 LLM 也能过）"""
    (project_root / "CHAPTERS" / "ch001_v9.md").write_text(
        "他淡淡地笑了。这是一段测试文本。" * 20,
        encoding="utf-8",
    )
    out = pipeline_v9.finalize_chapter_v9(
        project_root, 1,
        do_observe=False,
        do_anti_detect=True,
        do_panel=False,
        do_layer_evolve=False,
    )
    assert "anti-detect" in out["steps"]
    assert "anti_detect" in out
    assert "passed" in out["anti_detect"]


# ---------------------------------------------------------------------------
# run_full_pipeline_v9 —— 只跑通链路，不做语义验证
# ---------------------------------------------------------------------------
def test_run_full_pipeline_v9_wires_everything(project_root, monkeypatch):
    """全链路跑通。character_drive/layer/summary 各步骤失败不应炸掉整个 pipeline。"""
    result = pipeline_v9.run_full_pipeline_v9(
        project_root, chapter_num=1,
        target_words=1500,
        preset="fast",
        do_panel=False,
        do_llm_audit=False,
    )
    # 结构完整
    assert "report" in result
    assert "report_path" in result
    assert "prep" in result
    assert "write" in result
    assert "audit" in result
    assert "finalize" in result

    # 各步骤都跑到了
    assert Path(result["write"]["final_path"]).exists()
    assert Path(result["report_path"]).exists()

    # 报告有 chapter_num
    report = json.loads(Path(result["report_path"]).read_text(encoding="utf-8"))
    assert report["chapter_num"] == 1
    assert "final_path" in report
    assert "metacog_healthy" in report
