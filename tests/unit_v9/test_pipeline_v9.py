"""v9 pipeline 集成测试 —— mock LLM，全流程验证。"""
from __future__ import annotations

import json

import pytest

from domain_v9 import pipeline_v9


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _mock_llm(monkeypatch):
    """屏蔽所有真 LLM 调用：editorial runner + soul infer。"""
    import domain_v9.editorial.runner as runner_mod
    import domain_v9.soul.injection as inj_mod
    from infra.llm import client as client_mod

    class _FakeClient:
        def complete_full(self, prompt, **kw):
            role = kw.get("role", "?")
            return {
                "content": f"FAKE[role={role}] " + "字" * 100,
                "model": "test-model",
                "latency_s": 0.01,
            }

    fc = _FakeClient()
    monkeypatch.setattr(runner_mod, "get_client", lambda: fc)
    monkeypatch.setattr(inj_mod, "get_client", lambda: fc)
    monkeypatch.setattr(client_mod, "get_client", lambda: fc, raising=False)


@pytest.fixture
def project_root(tmp_path):
    """造一个最小项目骨架。"""
    root = tmp_path / "test-proj"
    (root / "TRUTH").mkdir(parents=True)
    (root / "CHAPTERS").mkdir()
    (root / "RUNTIME").mkdir()
    return root


# ---------------------------------------------------------------------------
# build_soul_context
# ---------------------------------------------------------------------------
def test_build_soul_context_empty_names(project_root):
    assert pipeline_v9.build_soul_context(project_root, []) == ""


def test_build_soul_context_missing_chars_returns_empty(project_root):
    out = pipeline_v9.build_soul_context(project_root, ["不存在角色"])
    assert out == ""


def test_build_soul_context_reads_saved_souls(project_root):
    from domain_v9.soul import SoulSymbiont, WoundCore, save_soul

    save_soul(
        project_root,
        SoulSymbiont(name="陈默", wound_core=WoundCore(event="车祸", age=12)),
    )
    out = pipeline_v9.build_soul_context(project_root, ["陈默"], depth="standard")
    assert "陈默" in out
    assert "车祸" in out


# ---------------------------------------------------------------------------
# write_chapter_v9
# ---------------------------------------------------------------------------
def test_write_chapter_v9_fast_lands_files(project_root):
    result = pipeline_v9.write_chapter_v9(
        project_root,
        chapter_num=1,
        chapter_intent="第一次见面",
        target_words=3000,
        preset="fast",
    )
    # 返回结构
    assert result["chapter_num"] == 1
    assert result["preset"] == "fast"
    assert result["word_count"] > 0
    # 文件落到位
    final_path = project_root / "CHAPTERS" / "ch001_v9.md"
    trace_path = project_root / "RUNTIME" / "v9_trace" / "ch001.json"
    assert final_path.exists()
    assert trace_path.exists()
    # trace 内容
    trace = json.loads(trace_path.read_text(encoding="utf-8"))
    assert trace["chapter_num"] == 1
    assert trace["preset"] == "fast"
    assert "trace" in trace
    assert "per_role" in trace
    assert "EXEC" in trace["per_role"]
    assert "HUMAN" in trace["per_role"]


def test_write_chapter_v9_standard_has_7_roles_in_trace(project_root):
    result = pipeline_v9.write_chapter_v9(
        project_root,
        chapter_num=2,
        chapter_intent="冲突升级",
        target_words=3000,
        preset="standard",
    )
    trace = json.loads(
        (project_root / "RUNTIME" / "v9_trace" / "ch002.json").read_text(encoding="utf-8")
    )
    per_role_codes = set(trace["per_role"].keys())
    assert per_role_codes == {"IDEA", "EXEC", "CHALLENGE", "FACT", "LOGIC", "ORCHE", "HUMAN"}
    assert result["mode"]["collab"] == "B"


def test_write_chapter_v9_with_soul_context(project_root):
    from domain_v9.soul import SoulSymbiont, save_soul

    save_soul(project_root, SoulSymbiont(name="陈默"))
    result = pipeline_v9.write_chapter_v9(
        project_root,
        chapter_num=3,
        chapter_intent="内心戏",
        preset="fast",
        soul_char_names=["陈默"],
    )
    trace = json.loads(
        (project_root / "RUNTIME" / "v9_trace" / "ch003.json").read_text(encoding="utf-8")
    )
    assert trace["soul_char_names"] == ["陈默"]


# ---------------------------------------------------------------------------
# audit_chapter_v9
# ---------------------------------------------------------------------------
def test_audit_chapter_v9_missing_file_raises(project_root):
    with pytest.raises(FileNotFoundError):
        pipeline_v9.audit_chapter_v9(project_root, 99)


def test_audit_chapter_v9_e2e_with_v9_draft(project_root):
    # 先写一章 v9 稿
    pipeline_v9.write_chapter_v9(
        project_root,
        chapter_num=1,
        chapter_intent="test",
        target_words=3000,
        preset="fast",
    )
    # 再 audit（skip_llm 免掉 llm_audit 真调用）
    out = pipeline_v9.audit_chapter_v9(
        project_root,
        chapter_num=1,
        target_words=3000,
        skip_llm_audit=True,
    )
    assert out["chapter_num"] == 1
    assert out["source_file"].endswith("ch001_v9.md")
    assert out["rule_report"] is not None
    assert out["llm_report"] is None  # skip 了
    assert "metacog" in out
    meta = out["metacog"]
    assert meta["chapter"] == 1
    assert "imbalances" in meta
    assert "fix_hints" in meta
    # metacog 报告落盘
    assert (project_root / "RUNTIME" / "metacog" / "ch001.json").exists()
