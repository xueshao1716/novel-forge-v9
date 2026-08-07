"""v9 editorial 单元测试 —— 全 mock LLM。"""
from __future__ import annotations

import pytest

from domain_v9.editorial import (
    PRESETS,
    ROLES,
    CollaborationMode,
    ModeConfig,
    RoleDef,
    RoleSet,
    ValidationLevel,
    assemble_roles,
    decompose_task,
    parallel_run,
    run_editorial,
    run_role,
    select_mode,
)


# ---------------------------------------------------------------------------
# LLM mock：patch complete_full 到全局 client 上
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _mock_llm(monkeypatch):
    """所有测试自动 mock LLMClient.complete_full + get_client。禁真调用。"""
    from infra.llm import client as client_mod

    call_log: list[dict] = []

    def fake_complete_full(self, prompt, **kw):
        role = kw.get("role", "?")
        call_log.append({"role": role, "prompt_len": len(prompt), "kwargs": kw})
        return {
            "content": f"FAKE_OUTPUT[role={role}]",
            "model": "test-model",
            "latency_s": 0.01,
        }

    # 造一个不做真 auth 的假 client（只需 complete_full 方法）
    class _FakeClient:
        def complete_full(self, prompt, **kw):
            return fake_complete_full(self, prompt, **kw)

    fake_client = _FakeClient()
    # runner 里 `from infra.llm.client import get_client`——引用已绑进 runner 命名空间
    import domain_v9.editorial.runner as runner_mod
    monkeypatch.setattr(runner_mod, "get_client", lambda: fake_client)
    monkeypatch.setattr(client_mod, "get_client", lambda: fake_client, raising=False)
    monkeypatch.setattr(client_mod.LLMClient, "complete_full", fake_complete_full, raising=False)

    return call_log


# ---------------------------------------------------------------------------
# COORD 层：分解 / 选模式 / 装配
# ---------------------------------------------------------------------------
def test_decompose_task_returns_taskspec_with_complexity():
    spec = decompose_task("陈默第一次见到她", chapter_num=6, target_words=3000)
    assert spec.task_type == "NOVEL_CHAPTER"
    assert spec.complexity == "MED"
    assert spec.target_words == 3000

    assert decompose_task("x", 1, 1500).complexity == "SIMP"
    assert decompose_task("x", 1, 5000).complexity == "COMPLEX"


def test_select_mode_looks_up_preset():
    spec = decompose_task("x", 1, 3000)
    assert select_mode(spec, "fast") is PRESETS["fast"]
    assert select_mode(spec, "standard") is PRESETS["standard"]
    assert select_mode(spec, "deep") is PRESETS["deep"]


def test_select_mode_unknown_preset_raises():
    spec = decompose_task("x", 1, 3000)
    with pytest.raises(ValueError):
        select_mode(spec, "supersonic")


def test_assemble_roles_fast_only_2_roles():
    spec = decompose_task("x", 1, 3000)
    rs = assemble_roles(spec, PRESETS["fast"])
    assert isinstance(rs, RoleSet)
    assert rs.codes() == ["EXEC", "HUMAN"]
    assert rs.coord.code == "COORD"


def test_assemble_roles_standard_has_7_roles():
    spec = decompose_task("x", 1, 3000)
    rs = assemble_roles(spec, PRESETS["standard"])
    assert rs.codes() == ["IDEA", "EXEC", "CHALLENGE", "FACT", "LOGIC", "ORCHE", "HUMAN"]


def test_assemble_roles_deep_same_as_standard_for_now():
    spec = decompose_task("x", 1, 3000)
    rs_deep = assemble_roles(spec, PRESETS["deep"])
    rs_std = assemble_roles(spec, PRESETS["standard"])
    assert rs_deep.codes() == rs_std.codes()


# ---------------------------------------------------------------------------
# runner 底层
# ---------------------------------------------------------------------------
def test_run_role_returns_role_output(_mock_llm):
    out = run_role(ROLES["EXEC"], {
        "chapter_intent": "测试意图",
        "idea_content": "结构 A",
        "target_words": "3000",
        "prev_summary": "",
        "characters_ctx": "",
        "soul_context": "",
        "chapter_skeleton": "",
        "world_rules": "",
    })
    assert out.role_code == "EXEC"
    assert "FAKE_OUTPUT" in out.content
    assert out.model == "test-model"
    assert out.latency_s >= 0


def test_parallel_run_returns_all_results(_mock_llm):
    roles = [ROLES["CHALLENGE"], ROLES["FACT"], ROLES["LOGIC"]]
    # FACT/LOGIC 也要 chapter_skeleton + world_rules；CHALLENGE 不需要 skeleton/world_rules
    common_full = {
        "draft_content": "初稿",
        "chapter_intent": "意图",
        "characters_ctx": "",
        "chapter_skeleton": "",
        "world_rules": "",
    }
    common_chal = {"draft_content": "初稿", "chapter_intent": "意图", "characters_ctx": ""}
    vars_by = {"CHALLENGE": common_chal, "FACT": common_full, "LOGIC": common_full}
    outputs = parallel_run(roles, vars_by)
    assert set(outputs.keys()) == {"CHALLENGE", "FACT", "LOGIC"}
    for code, o in outputs.items():
        assert o.role_code == code
        assert "FAKE_OUTPUT" in o.content


# ---------------------------------------------------------------------------
# 主流程：fast / standard
# ---------------------------------------------------------------------------
def test_run_editorial_fast_calls_llm_at_least_2_times(_mock_llm):
    result = run_editorial(
        chapter_num=6,
        chapter_intent="第一次见面",
        target_words=3000,
        preset="fast",
    )
    assert result.chapter_num == 6
    assert set(result.per_role_outputs.keys()) == {"EXEC", "HUMAN"}
    assert "FAKE_OUTPUT" in result.final_content
    assert len(_mock_llm) >= 2  # fast 至少调 EXEC + HUMAN


def test_run_editorial_standard_covers_all_roles(_mock_llm):
    result = run_editorial(
        chapter_num=6,
        chapter_intent="第一次见面",
        target_words=3000,
        preset="standard",
    )
    keys = set(result.per_role_outputs.keys())
    # 期望：7 个角色（IDEA/EXEC/CHALLENGE/FACT/LOGIC/ORCHE/HUMAN）都留了输出
    assert keys == {"IDEA", "EXEC", "CHALLENGE", "FACT", "LOGIC", "ORCHE", "HUMAN"}
    # LLM 至少被调：3 IDEA seed + EXEC + 3 review + ORCHE + HUMAN = 9
    assert len(_mock_llm) >= 9


def test_run_editorial_trace_records_each_stage(_mock_llm):
    result = run_editorial(
        chapter_num=1,
        chapter_intent="开篇",
        target_words=3000,
        preset="standard",
    )
    trace = result.trace
    assert trace["preset"] == "standard"
    for stage_key in ("idea", "exec", "review", "orche", "human"):
        assert stage_key in trace, f"trace 缺少 stage: {stage_key}"
        assert "duration_s" in trace[stage_key]
    assert trace["total_duration_s"] >= 0


def test_run_editorial_fast_final_is_human_output(_mock_llm):
    result = run_editorial(
        chapter_num=1,
        chapter_intent="开篇",
        target_words=3000,
        preset="fast",
    )
    assert result.final_content == result.per_role_outputs["HUMAN"].content
